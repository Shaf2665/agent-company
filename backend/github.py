import os
import re
import base64
import logging
from pathlib import Path

import httpx
from dotenv import dotenv_values

log = logging.getLogger("agentos.github")
ENV = Path(__file__).parent / ".env"
API = "https://api.github.com"


def token():
    return os.environ.get("GITHUB_TOKEN") or dotenv_values(ENV).get("GITHUB_TOKEN") or ""


def parse_repo(url):
    m = re.search(r"github\.com[/:]([^/]+)/([^/.\s]+)", url or "")
    return (m.group(1), m.group(2)) if m else None


def extract_files(output, fallback_path):
    """Pulls code files out of an agent deliverable: fenced blocks preceded by a path (`src/x.py`, File: src/x.py) or with path= in the fence."""
    files = {}
    pattern = re.compile(r"(?:^|\n)(?:[#*\s]*(?:File|Path)?:?\s*`?([\w./-]+\.[\w]+)`?\**\s*\n)?```([\w+-]*)(?:[ \t]+(?:path|file)=([\w./-]+))?\n(.*?)```", re.S)
    for m in pattern.finditer(output):
        path = (m.group(3) or m.group(1) or "").strip().lstrip("./")
        if path and ".." not in path and "." in path.split("/")[-1]:
            files[path] = m.group(4)
    files[fallback_path] = output
    return files


async def create_pr(repo_url, branch, title, body, files):
    """Creates a branch from the default branch, commits files and opens a pull request. Returns PR url."""
    tok = token()
    repo = parse_repo(repo_url)
    if not tok:
        raise RuntimeError("Add a GitHub token to enable pull requests")
    if not repo:
        raise RuntimeError("Project has no GitHub repository URL")
    base = f"{API}/repos/{repo[0]}/{repo[1]}"
    headers = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    async with httpx.AsyncClient(timeout=30, headers=headers) as h:
        info = await h.get(base)
        if info.status_code != 200:
            raise RuntimeError(f"GitHub repo not accessible ({info.status_code})")
        default = info.json()["default_branch"]
        ref = await h.get(f"{base}/git/ref/heads/{default}")
        if ref.status_code != 200:
            raise RuntimeError("Repository is empty — push an initial commit first")
        sha = ref.json()["object"]["sha"]
        r = await h.post(f"{base}/git/refs", json={"ref": f"refs/heads/{branch}", "sha": sha})
        if r.status_code not in (201, 422):
            raise RuntimeError(f"Branch create failed ({r.status_code}): {r.text[:150]}")
        for path, content in list(files.items())[:20]:
            existing = await h.get(f"{base}/contents/{path}", params={"ref": branch})
            payload = {"message": f"{title}: {path}", "branch": branch, "content": base64.b64encode(content.encode()).decode()}
            if existing.status_code == 200:
                payload["sha"] = existing.json()["sha"]
            w = await h.put(f"{base}/contents/{path}", json=payload)
            if w.status_code not in (200, 201):
                raise RuntimeError(f"Commit of {path} failed ({w.status_code}): {w.text[:150]}")
        pr = await h.post(f"{base}/pulls", json={"title": title, "head": branch, "base": default, "body": body})
        if pr.status_code == 422 and "already exists" in pr.text:
            lst = await h.get(f"{base}/pulls", params={"head": f"{repo[0]}:{branch}", "state": "open"})
            return lst.json()[0]["html_url"], lst.json()[0]["number"]
        if pr.status_code != 201:
            raise RuntimeError(f"PR create failed ({pr.status_code}): {pr.text[:150]}")
        return pr.json()["html_url"], pr.json()["number"]
