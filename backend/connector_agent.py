#!/usr/bin/env python3
"""AgentOS connector: runs your real coding-agent CLIs (Claude Code, Codex, Cursor, Gemini/Antigravity) on this machine.

Usage:  python3 agentos_connector.py --server https://YOUR-AGENTOS-URL --token aos_xxx --workdir ~/code/myrepo
Only the Python standard library is needed. Sign in to each CLI once on this machine before starting.
"""
import argparse
import json
import os
import platform
import shlex
import urllib.parse
import shutil
import subprocess
import time
import urllib.request

CLIS = {"claude_code": ["claude"], "codex": ["codex"], "cursor": ["cursor-agent"], "antigravity": ["gemini", "antigravity"],
        "hermes": ["hermes"], "openclaw": ["openclaw"], "opencode": ["opencode"], "aider": ["aider"]}
DEFAULT_MODELS = {"claude_code": ["default", "opus", "sonnet", "haiku"], "codex": ["default", "gpt-5.5", "gpt-5.4"],
                  "cursor": ["default", "auto"], "antigravity": ["default", "gemini-2.5-pro", "gemini-2.5-flash"],
                  "hermes": ["default"], "openclaw": ["default"], "opencode": ["default"], "aider": ["default", "sonnet", "gpt-5"]}
LIMIT_WORDS = ["usage limit", "rate limit", "quota", "limit reached", "too many requests", "429"]


def post(server, path, body):
    req = urllib.request.Request(server.rstrip("/") + "/api" + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "{}")


def detect():
    found = []
    for vendor, names in CLIS.items():
        for n in names:
            exe = shutil.which(n)
            if exe:
                env_models = os.environ.get(f"AGENTOS_MODELS_{vendor.upper()}")
                models = env_models.split(",") if env_models else DEFAULT_MODELS[vendor]
                found.append({"vendor": vendor, "exe": exe, "models": models})
                break
    return found


def command(vendor, exe, model, prompt):
    m = model if model and model != "default" else None
    tpl = os.environ.get(f"AGENTOS_CMD_{vendor.upper()}")  # e.g. 'mycli run --model {model} {prompt}'
    if tpl:
        return [x.replace("{prompt}", prompt).replace("{model}", m or "") for x in shlex.split(tpl)]
    if vendor == "hermes":
        return [exe, "chat", "-q", prompt] + (["-m", m] if m else [])
    if vendor == "openclaw":
        return [exe, "agent", "--local", "--message", prompt]
    if vendor == "opencode":
        return [exe, "run"] + (["-m", m] if m else []) + [prompt]
    if vendor == "aider":
        return [exe, "--message", prompt, "--yes-always", "--no-pretty"] + (["--model", m] if m else [])
    if vendor == "claude_code":
        return [exe, "-p", prompt, "--output-format", "text"] + (["--model", m] if m else [])
    if vendor == "codex":
        return [exe, "exec", "--skip-git-repo-check"] + (["-m", m] if m else []) + [prompt]
    if vendor == "cursor":
        return [exe, "-p", prompt, "--output-format", "text"] + (["--model", m] if m else [])
    return [exe, "-p", prompt] + (["-m", m] if m else [])


SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build", ".cache", ".idea", ".vscode"}
BUNDLE = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", ".mcp.json", ".cursor/mcp.json"}
MAX_SYNC_BYTES = 10 * 1024 * 1024


def snapshot(root):
    snap = {}
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            full = os.path.join(d, f)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if rel in BUNDLE or (rel.startswith(".agentos/") and rel.endswith(".v")):
                continue
            try:
                st = os.stat(full)
            except OSError:
                continue
            snap[rel] = (st.st_size, st.st_mtime_ns)
            if len(snap) > 20000:
                return snap
    return snap


def drive_path(rel):
    # files pulled from the shared drive go back to their original folder; everything else lands in /workspace
    return rel[len(".agentos/files/"):] if rel.startswith(".agentos/files/") else "workspace/" + rel


def upload(server, token, job_id, path, full):
    boundary = "----agentos" + str(int(time.time() * 1000))
    with open(full, "rb") as fh:
        data = fh.read()
    parts = []
    for k, v in {"token": token, "job_id": job_id, "path": path}.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{os.path.basename(full)}"\r\n'
                 f'Content-Type: application/octet-stream\r\n\r\n'.encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(server.rstrip("/") + "/api/connector/upload", data=b"".join(parts), method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode() or "{}")


def sync_back(server, token, workdir, job, before):
    after = snapshot(workdir)
    changed = [rel for rel, sig in after.items() if before.get(rel) != sig and sig[0] <= MAX_SYNC_BYTES][:50]
    for rel in changed:
        try:
            upload(server, token, job["id"], drive_path(rel), os.path.join(workdir, rel))
            if rel.startswith(".agentos/files/"):
                stamp = os.path.join(workdir, rel) + ".v"
                if os.path.exists(stamp):
                    os.remove(stamp)
        except Exception as e:
            print(f"[agentos] sync-back failed for {rel}: {e}")
    if changed:
        print(f"[agentos] synced {len(changed)} changed file(s) back to the shared drive")


def sync(server, token, workdir, job):
    """Writes the shared memory/skills/MCP bundle and the project's shared files so every CLI sees the same context."""
    for rel, text in (job.get("bundle") or {}).items():
        path = os.path.join(workdir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    cache = os.path.join(workdir, ".agentos", "files")
    for f in job.get("files") or []:
        dest = os.path.join(cache, f["folder"].strip("/"), f["name"])
        stamp = dest + ".v"
        if os.path.exists(stamp) and open(stamp).read() == str(f["version"]):
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        url = server.rstrip("/") + f"/api/connector/files/{f['id']}?token=" + urllib.parse.quote(token)
        with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as out:
            out.write(r.read())
        with open(stamp, "w") as fh:
            fh.write(str(f["version"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--workdir", default=os.getcwd())
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--no-sync-back", action="store_true", help="don't upload files changed by agents")
    a = ap.parse_args()
    clis = detect()
    print(f"[agentos] detected CLIs: {[c['vendor'] for c in clis] or 'none'}; workdir={a.workdir}")
    last_hb = 0
    while True:
        try:
            if time.time() - last_hb > 20:
                post(a.server, "/connector/heartbeat", {"token": a.token, "machine": platform.node(),
                                                       "clis": [{"vendor": c["vendor"], "models": c["models"]} for c in clis]})
                last_hb = time.time()
            job = post(a.server, "/connector/poll", {"token": a.token}).get("job")
            if not job:
                time.sleep(4)
                continue
            cli = next((c for c in clis if c["vendor"] == job["vendor"]), None)
            if not cli:
                post(a.server, "/connector/result", {"token": a.token, "job_id": job["id"], "ok": False,
                                                     "output": f"CLI for {job['vendor']} is not installed on this machine"})
                continue
            sync(a.server, a.token, a.workdir, job)
            before = snapshot(a.workdir)
            print(f"[agentos] running {job['vendor']} for task {job['task_id']}")
            try:
                p = subprocess.run(command(job["vendor"], cli["exe"], job.get("model"), job["prompt"]), cwd=a.workdir,
                                   capture_output=True, text=True, timeout=a.timeout)
                out, ok = (p.stdout or "") + ("\n" + p.stderr if p.returncode else ""), p.returncode == 0
            except subprocess.TimeoutExpired as e:
                out, ok = (e.stdout or "") if isinstance(e.stdout, str) else "", False
            limit = (not ok) and any(w in out.lower() for w in LIMIT_WORDS)
            if not a.no_sync_back:
                sync_back(a.server, a.token, a.workdir, job, before)
            post(a.server, "/connector/result", {"token": a.token, "job_id": job["id"], "ok": ok, "limit_hit": limit,
                                                 "output": out.strip() or "(no output)"})
        except Exception as e:
            print(f"[agentos] {e}")
            time.sleep(8)


if __name__ == "__main__":
    main()
