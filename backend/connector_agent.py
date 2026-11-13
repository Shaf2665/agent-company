#!/usr/bin/env python3
"""AgentOS connector: runs your real coding-agent CLIs (Claude Code, Codex, Cursor, Gemini/Antigravity) on this machine.

Usage:  python3 agentos_connector.py --server https://YOUR-AGENTOS-URL --token aos_xxx --workdir ~/code/myrepo
Only the Python standard library is needed. Sign in to each CLI once on this machine before starting.
"""
import argparse
import json
import os
import platform
import shutil
import subprocess
import time
import urllib.request

CLIS = {"claude_code": ["claude"], "codex": ["codex"], "cursor": ["cursor-agent"], "antigravity": ["gemini", "antigravity"]}
DEFAULT_MODELS = {"claude_code": ["default", "opus", "sonnet", "haiku"], "codex": ["default", "gpt-5.5", "gpt-5.4"],
                  "cursor": ["default", "auto"], "antigravity": ["default", "gemini-2.5-pro", "gemini-2.5-flash"]}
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
    if vendor == "claude_code":
        return [exe, "-p", prompt, "--output-format", "text"] + (["--model", m] if m else [])
    if vendor == "codex":
        return [exe, "exec", "--skip-git-repo-check"] + (["-m", m] if m else []) + [prompt]
    if vendor == "cursor":
        return [exe, "-p", prompt, "--output-format", "text"] + (["--model", m] if m else [])
    return [exe, "-p", prompt] + (["-m", m] if m else [])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--workdir", default=os.getcwd())
    ap.add_argument("--timeout", type=int, default=1800)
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
            print(f"[agentos] running {job['vendor']} for task {job['task_id']}")
            try:
                p = subprocess.run(command(job["vendor"], cli["exe"], job.get("model"), job["prompt"]), cwd=a.workdir,
                                   capture_output=True, text=True, timeout=a.timeout)
                out, ok = (p.stdout or "") + ("\n" + p.stderr if p.returncode else ""), p.returncode == 0
            except subprocess.TimeoutExpired as e:
                out, ok = (e.stdout or "") if isinstance(e.stdout, str) else "", False
            limit = (not ok) and any(w in out.lower() for w in LIMIT_WORDS)
            post(a.server, "/connector/result", {"token": a.token, "job_id": job["id"], "ok": ok, "limit_hit": limit,
                                                 "output": out.strip() or "(no output)"})
        except Exception as e:
            print(f"[agentos] {e}")
            time.sleep(8)


if __name__ == "__main__":
    main()
