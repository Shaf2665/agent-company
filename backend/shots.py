import re
import sys
import time
import base64
import asyncio
import logging
import ipaddress
from urllib.parse import urlparse

import auth

log = logging.getLogger("agentos.shots")
DEVICES = {"desktop": (1280, 800, False), "mobile": (390, 844, True)}
INTERNAL = "http://127.0.0.1:8001/api/browser/project/"
_state = {"pw": None, "browser": None, "installing": False}
_lock = asyncio.Lock()


def _private_host(host):
    host = (host or "").strip("[]").lower()
    if host in ("localhost", "metadata.google.internal") or host.endswith(".internal") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
    except ValueError:
        return False


async def _install():
    proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "playwright", "install", "chromium",
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
    if proc.returncode:
        raise RuntimeError(f"Chromium install failed: {err.decode()[-200:]}")


async def _browser():
    if _state.get("failed_at") and time.time() - _state["failed_at"] < 600:
        raise RuntimeError("Headless browser unavailable on this server (retrying in a few minutes)")
    try:
        return await _launch()
    except Exception:
        _state["failed_at"] = time.time()
        raise


async def _launch():
    async with _lock:
        if _state["browser"] and _state["browser"].is_connected():
            return _state["browser"]
        from playwright.async_api import async_playwright
        if not _state["pw"]:
            _state["pw"] = await async_playwright().start()
        try:
            _state["browser"] = await _state["pw"].chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        except Exception as e:
            if "Executable doesn't exist" not in str(e):
                raise
            log.info("Chromium missing — installing once")
            await _install()
            _state["browser"] = await _state["pw"].chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        return _state["browser"]


async def screenshot(url, device="desktop", full_page=False):
    """Renders a page in headless Chromium and returns JPEG bytes. Internal hosts are blocked except AgentOS's own drive pages."""
    internal_ok = url.startswith(INTERNAL)
    if not internal_ok and (urlparse(url).scheme not in ("http", "https") or _private_host(urlparse(url).hostname)):
        raise ValueError("Only public http(s) pages can be screenshotted")
    w, h, mobile = DEVICES.get(device, DEVICES["desktop"])
    browser = await _browser()
    ctx = await browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=1, is_mobile=mobile, has_touch=mobile)
    try:
        async def guard(route):
            u = route.request.url
            if u.startswith(INTERNAL):  # only AgentOS's own address gets the key: never sent to other hosts
                await route.continue_(headers={**route.request.headers, auth.INTERNAL_HEADER: auth.INTERNAL_TOKEN})
            elif not _private_host(urlparse(u).hostname):
                await route.continue_()
            else:
                await route.abort()
        await ctx.route("**/*", guard)
        page = await ctx.new_page()
        try:
            await page.goto(url, wait_until="networkidle", timeout=25000)
        except Exception:
            await page.wait_for_timeout(1500)  # slow pages: shoot whatever rendered
        await page.wait_for_timeout(600)
        return await page.screenshot(type="jpeg", quality=60, full_page=full_page)
    finally:
        await ctx.close()


def drive_url(pid, path):
    return f"{INTERNAL}{pid}/{path.lstrip('/')}"


async def capture_for(db, task, project, urls, storage, uid, iso, by):
    """Takes up to 3 shots (first page desktop+mobile, second desktop) for the task, saves them to /screenshots and returns base64 images + labels."""
    html_paths = [p for p in re.findall(r"File:\s*`?([\w./-]+\.html?)`?", task.get("output", "") or "")][:1]
    targets = [(u, u) for u in urls[:2]] + [(drive_url(project["id"], p), f"drive:{p}") for p in html_paths]
    plan = []
    for i, (u, label) in enumerate(targets[:2]):
        plan.append((u, label, "desktop"))
        if i == 0:
            plan.append((u, label, "mobile"))
    images, notes = [], []
    for u, label, dev in plan[:3]:
        try:
            data = await asyncio.wait_for(screenshot(u, dev), 40)
        except Exception as e:
            notes.append(f"- {label} ({dev}): screenshot failed — {str(e)[:80]}")
            continue
        images.append(base64.b64encode(data).decode())
        slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40]
        name = f"{slug}-{dev}-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
        try:
            await storage.save_file(db, project["id"], "/screenshots", name, data, "image/jpeg", by, f"Screenshot of {label} ({dev}) for \"{task['title'][:50]}\"", uid, iso)
        except Exception:
            log.exception("screenshot save failed")
        notes.append(f"- Image {len(images)}: {label} — {dev} {DEVICES[dev][0]}×{DEVICES[dev][1]} (saved to /screenshots/{name})")
    return images, "\n".join(notes)
