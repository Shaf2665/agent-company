import re
import socket
import asyncio
import ipaddress
from html import unescape
from html.parser import HTMLParser
from collections import Counter
from typing import Optional
from urllib.parse import urlparse, urljoin

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response, HTMLResponse
from pydantic import BaseModel

import auth
import engine
import storage
from engine import activity, post_message, project_channel
from catalog import stages_for

router = APIRouter(prefix="/api/browser")
MAX_BYTES = 6 * 1024 * 1024
UA = "Mozilla/5.0 (AgentOS Browser) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"

BRIDGE = """<script data-agentos>(function(){document.addEventListener('click',function(e){if(window.__aosInspect)return;var a=e.target.closest&&e.target.closest('a[href]');
if(a&&a.href&&!a.href.startsWith('javascript')&&a.target!=='_blank'){e.preventDefault();parent.postMessage({type:'aos-nav',url:a.href},'*');}},true);})();</script>"""


def db():
    return engine.db


async def assert_public(url):
    """Blocks requests to private/loopback hosts so the proxy can't reach internal services."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise HTTPException(400, "Only http(s) URLs are supported")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(p.hostname, None)
    except socket.gaierror:
        raise HTTPException(400, f"Can't resolve {p.hostname}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise HTTPException(400, "Local/private addresses can't be opened from the server. Use a public URL or a tunnel (e.g. ngrok, cloudflared).")


async def fetch(url):
    await assert_public(url)
    async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as h:
        r = await h.get(url)
    await assert_public(str(r.url))
    return r


def inject(html, base):
    html = re.sub(r"<meta[^>]+http-equiv=[\"']?content-security-policy[^>]*>", "", html, flags=re.I)
    tag = f'<base href="{base}">' if base else ""
    if re.search(r"<head[^>]*>", html, re.I):
        return re.sub(r"(<head[^>]*>)", lambda m: m.group(1) + tag + BRIDGE, html, count=1, flags=re.I)
    return tag + BRIDGE + html


# With a password set, pages shown here must never run scripts with the dashboard's origin: they could call /api with the
# owner's cookie. The browser enforces this header whatever the iframe asks for: scripts in a sealed origin of their own,
# or the same origin (for the inspector) with no scripts.
SANDBOX_SEALED = "sandbox allow-scripts allow-forms allow-popups allow-modals"
SANDBOX_INSPECT = "sandbox allow-same-origin"


def _csp(inspect):
    return {"Content-Security-Policy": SANDBOX_INSPECT if inspect else SANDBOX_SEALED} if auth.shared().required() else {}


@router.get("/proxy")
async def proxy(url: str = Query(...), inspect: int = 0):
    r = await fetch(url)
    data = r.content[:MAX_BYTES]
    ctype = r.headers.get("content-type", "application/octet-stream")
    if "text/html" in ctype:
        html = data.decode(r.encoding or "utf-8", "ignore")
        return HTMLResponse(inject(html, str(r.url)), status_code=r.status_code, headers={"X-AgentOS-Final-Url": str(r.url), **_csp(inspect)})
    return Response(content=data, media_type=ctype, status_code=r.status_code, headers=_csp(inspect))


def preview_base(pid):
    """The address agent-built pages are opened from. Its key lets a sealed page load its own css/js/images (they carry no cookie)."""
    return f"/api/browser/p/{auth.shared().preview_key(pid)}/{pid}/"


@router.get("/p/{key}/{pid}/{path:path}")
async def project_preview(key: str, pid: str, path: str, inspect: int = 0):
    res = await project_file(pid, path, inspect)  # the key was checked by auth.AuthMiddleware
    if auth.shared().required():
        res.headers["Access-Control-Allow-Origin"] = "*"  # module scripts from a sealed (opaque-origin) page need it
    return res


@router.get("/project/{pid}/{path:path}")
async def project_file(pid: str, path: str, inspect: int = 0):
    """Serves the latest version of a project drive file by path so relative links (css/js/images) resolve."""
    path = path.strip("/") or "index.html"
    folder, name = ("/" + path.rsplit("/", 1)[0], path.rsplit("/", 1)[1]) if "/" in path else ("/", path)
    f = await db().files.find_one({"project_id": pid, "folder": folder, "name": name, "is_deleted": False}, {"_id": 0})
    if not f:
        raise HTTPException(404, f"{path} not found in the project drive")
    data, _ = await storage.get_object(f["storage_path"])
    ctype = f.get("content_type") or "application/octet-stream"
    low = name.lower()
    for ext, ct in ((".html", "text/html"), (".htm", "text/html"), (".css", "text/css"), (".js", "application/javascript"), (".svg", "image/svg+xml")):
        if low.endswith(ext):
            ctype = ct
    if ctype == "text/html":
        return HTMLResponse(inject(data.decode("utf-8", "ignore"), ""), headers=_csp(inspect))
    return Response(content=data, media_type=ctype, headers=_csp(inspect))


@router.get("/pages")
async def project_pages(project_id: str):
    p = await db().projects.find_one({"id": project_id}, {"_id": 0, "preview_url": 1})
    files = await db().files.find({"project_id": project_id, "is_deleted": False, "name": {"$regex": r"\.html?$", "$options": "i"}},
                                  {"_id": 0, "folder": 1, "name": 1, "updated_by": 1, "version": 1}).to_list(100)
    return {"preview_url": (p or {}).get("preview_url", ""), "base": preview_base(project_id),
            "files": [{"path": f"{f['folder'].rstrip('/')}/{f['name']}".lstrip("/"), "by": f.get("updated_by"), "version": f["version"]} for f in files]}


# ---------- agent vision: compact page snapshot ----------
class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip, self.text, self.heads, self.links, self.css, self._h, self.title = 0, [], [], [], [], None, ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self.skip += 1
        if tag in ("h1", "h2", "h3"):
            self._h = [tag, ""]
        if tag == "title":
            self._in_title = True
        if tag == "a" and a.get("href") and len(self.links) < 25:
            self.links.append(a["href"])
        if tag == "link" and "stylesheet" in (a.get("rel") or "") and a.get("href"):
            self.css.append(a["href"])
        if a.get("style"):
            self.css.append("inline:" + a["style"])

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self.skip:
            self.skip -= 1
        if self._h and tag == self._h[0]:
            self.heads.append(f"{tag.upper()}: {self._h[1].strip()[:100]}")
            self._h = None
        if tag == "title":
            self._in_title = False

    def handle_data(self, d):
        if self._in_title:
            self.title += d
        if self.skip:
            return
        if self._h is not None:
            self._h[1] += d
        if d.strip():
            self.text.append(d.strip())


def _design_tokens(css):
    colors = Counter(c.lower() for c in re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|rgba?\([^)]+\)", css))
    fonts = Counter(f.strip().strip("'\"") for f in re.findall(r"font-family\s*:\s*([^;}{]+)", css))
    sizes = Counter(re.findall(r"font-size\s*:\s*([\d.]+(?:px|rem|em))", css))
    variables = re.findall(r"(--[\w-]+)\s*:\s*([^;}{]+)", css)[:20]
    return colors.most_common(10), fonts.most_common(4), sizes.most_common(6), variables


async def snapshot(url, html=None, base_css=""):
    if html is None:
        r = await fetch(url)
        html = r.text[:MAX_BYTES]
        url = str(r.url)
    p = _Text()
    p.feed(html)
    css = base_css + "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S | re.I))
    css += "\n".join(x[7:] for x in p.css if x.startswith("inline:"))
    sheets = [x for x in p.css if not x.startswith("inline:")][:2]
    if url.startswith("http"):
        for href in sheets:
            try:
                css += (await fetch(urljoin(url, href))).text[:300000]
            except Exception:
                pass
    colors, fonts, sizes, variables = _design_tokens(css)
    text = unescape(" ".join(p.text))
    return (f"LIVE PREVIEW of {url}\nTitle: {p.title.strip()[:120]}\nHeadings: {' | '.join(p.heads[:12]) or 'none'}\n"
            f"Visible text (start): {text[:1200]}\n"
            f"Design tokens — colors: {', '.join(f'{c}×{n}' for c, n in colors) or 'n/a'}; fonts: {', '.join(f for f, _ in fonts) or 'n/a'}; "
            f"font sizes: {', '.join(s for s, _ in sizes) or 'n/a'}; css variables: {', '.join(f'{k}={v.strip()[:30]}' for k, v in variables) or 'none'}\n"
            f"Links: {', '.join(p.links[:12])}")


URL_RE = re.compile(r"https?://[^\s)\"'<>\]]+")


def task_urls(task, project):
    urls = []
    for src in [project.get("preview_url") or "", task.get("description", ""), *[c.get("text", "") for c in task.get("checkpoints", [])[-4:]]]:
        for u in URL_RE.findall(src):
            u = u.rstrip(".,;:`")
            if u not in urls and "github.com" not in u and "/api/browser/" not in u:
                urls.append(u)
    return urls


async def snapshots_for(task, project):
    urls = task_urls(task, project)
    out = []
    for u in urls[:2]:
        try:
            out.append(await asyncio.wait_for(snapshot(u), 25))
        except Exception as e:
            out.append(f"LIVE PREVIEW of {u}: unavailable ({str(e)[:80]})")
    return "\n\n".join(out)


@router.get("/screenshot")
async def screenshot_api(url: Optional[str] = None, project_id: Optional[str] = None, path: Optional[str] = None, device: str = "desktop", full: bool = False):
    import shots
    target = shots.drive_url(project_id, path) if project_id and path else url
    if not target:
        raise HTTPException(400, "url or project_id+path required")
    if not target.startswith(shots.INTERNAL):
        await assert_public(target)
    try:
        data = await shots.screenshot(target, device, full)
    except Exception as e:
        raise HTTPException(400, f"Screenshot failed: {str(e)[:200]}")
    return Response(content=data, media_type="image/jpeg")


@router.get("/snapshot")
async def snapshot_api(url: str):
    return {"snapshot": await snapshot(url)}


# ---------- owner → agent: send a visual change request ----------
class AnnotateIn(BaseModel):
    project_id: str
    url: str
    selector: str
    element_html: str = ""
    styles: dict = {}
    changes: dict = {}
    custom_css: str = ""
    note: str = ""
    agent_id: Optional[str] = None


@router.post("/annotate")
async def annotate(body: AnnotateIn):
    p = await db().projects.find_one({"id": body.project_id}, {"_id": 0})
    if not p:
        raise HTTPException(404, "Project not found")
    diff = "\n".join(f"  {k}: {body.styles.get(k, '?')} → {v}" for k, v in body.changes.items()) or "  (no inline edits)"
    desc = (f"The owner reviewed the live page {body.url} in the Agent Browser and wants this element changed.\n\n"
            f"Element selector: `{body.selector}`\nElement HTML: ```html\n{body.element_html[:1200]}\n```\n"
            f"Style edits the owner previewed (current → wanted):\n{diff}\n"
            + (f"Extra CSS the owner tried:\n```css\n{body.custom_css[:1500]}\n```\n" if body.custom_css.strip() else "")
            + f"\nOwner's note: {body.note or 'Make it look like the preview.'}\n\n"
            "Update the source code so the real app matches. Output each changed file with a 'File: path' line.")
    title = f"UI change: {body.note[:60] or body.selector[:60]}"
    t = await engine.create_task(p["id"], stages_for(p)[p["stage_index"]]["key"], title, desc, "developer", 3, "owner")
    if body.agent_id:
        await db().tasks.update_one({"id": t["id"]}, {"$set": {"status": "assigned", "assignee_id": body.agent_id, "assign_reason": "picked by owner in Agent Browser"}})
    await post_message(await project_channel(p["id"]), "user", "owner", f"Visual change request from the Agent Browser: **{title}** on `{body.selector}`")
    await activity("browser", f"Owner sent a UI change request from the Agent Browser: {title}", body.agent_id, p["id"])
    return t
