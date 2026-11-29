"""Runs coding-agent CLIs installed on this machine, on the user's own subscription (no API key).

Every command is read-only: the CLI answers with text and never edits files or runs commands unprompted.
Pure module: no database, no engine imports.
"""
import glob
import json
import os
import re
import shutil
import signal
import subprocess
from datetime import datetime, timezone

from catalog import VENDORS, CLI_DEFAULT_MODELS

VENDORS_CLI = ("claude_code", "codex", "copilot", "antigravity", "cursor")
LIVE = ("claude_code", "codex", "antigravity")  # real limit windows: in the run output, the session file, or agy's /usage
EXES = {"claude_code": ["claude"], "codex": ["codex"], "copilot": ["copilot"],
        "antigravity": ["agy"], "cursor": ["cursor-agent"]}  # the read-only flags below are verified for these binaries only
LIMIT_WORDS = ["usage limit", "rate limit", "limit reached", "hit your limit", "too many requests", "quota exceeded", "exceeded your",
               "resource_exhausted", "exhausted your capacity", "ai credits balance is too low", "weekly quota"]  # the last four: agy
# Model names reach the command line, and npm .cmd shims on Windows run through cmd.exe: allow plain identifiers only.
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]*$")
WINDOW_LABELS = {"five_hour": "5-hour", "seven_day": "Weekly", "seven_day_overage_included": "Weekly incl. overage"}
_cache = None


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _which(vendor):
    local = os.path.expanduser("~/.local/bin")  # Linux installers (agy, Claude Code) put themselves here; a service's PATH may lack it
    for name in EXES.get(vendor, []):
        exe = shutil.which(name) or shutil.which(name, path=local)
        if exe:
            return exe
    return None


_procs, _stopped = {}, set()  # running CLI processes by key (a task id), and keys the owner stopped


def _kill_tree(p):
    """Ends a process and its children: a .cmd shim's node child would otherwise live on and keep the pipes open."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass


def stop(key):
    """Kills the CLI process running under `key`. True when there was one."""
    p = _procs.get(key)
    if not p:
        return False
    _stopped.add(key)
    _kill_tree(p)
    return True


def _exec(argv, stdin=None, timeout=30, cwd=None, key=None):
    """Runs a command and returns (exit code, stdout, stderr). On timeout the whole process tree is killed.
    With a key, `stop(key)` can end it early."""
    p = subprocess.Popen(argv, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", cwd=cwd,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), start_new_session=os.name != "nt")
    if key:
        _procs[key] = p
    try:
        out, err = p.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try:
            p.communicate(timeout=5)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        raise
    finally:
        if key:
            _procs.pop(key, None)
    return p.returncode, out or "", err or ""


def _capture(argv, timeout=30):
    try:
        code, out, _ = _exec(argv, timeout=timeout)
        return out if code == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def codex_home():
    return os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")


def _models(vendor, exe):
    found = []
    try:
        if vendor == "codex":
            with open(os.path.join(codex_home(), "models_cache.json"), encoding="utf-8") as fh:
                found = [m["slug"] for m in json.load(fh).get("models", []) if m.get("visibility") == "list" and m.get("slug")]
        elif vendor == "copilot":
            section = _capture([exe, "help", "config"]).split("`model`:", 1)
            if len(section) == 2:
                for line in section[1].splitlines()[1:]:
                    m = re.match(r'\s*-\s*"([^"]+)"\s*$', line)
                    if not m:
                        break
                    found.append(m.group(1))
        elif vendor == "antigravity":
            found = [line.split("\t")[0].strip() for line in _capture([exe, "models"]).splitlines() if "\t" in line]
        elif vendor == "cursor":
            found = [line.split(" - ")[0].strip() for line in _capture([exe, "models"]).splitlines() if " - " in line]
    except (OSError, ValueError, KeyError, TypeError):
        found = []
    if not found and vendor == "claude_code":
        found = CLI_DEFAULT_MODELS["claude_code"]
    return ["default"] + [m for m in dict.fromkeys(found) if m and m != "default"]


def detect(refresh=False):
    """One entry per supported vendor: is its CLI installed here, and which models does it offer."""
    global _cache
    if _cache is None or refresh:
        found = []  # built fully before it is published: other threads read _cache while models are being listed
        for vendor in VENDORS_CLI:
            exe = _which(vendor)
            found.append({"vendor": vendor, "installed": bool(exe), "exe": exe, "models": _models(vendor, exe) if exe else ["default"]})
        _cache = found
    return _cache


def build(vendor, exe, model, prompt):
    """Returns (argv, stdin_text). Prompts go on stdin where the CLI accepts it: npm .cmd shims on Windows mangle long arguments."""
    m = model if model and model != "default" else None
    if vendor == "claude_code":
        # isolated from the owner's personal Claude Code setup: no user hooks or plugins (so their own memory plugins do not
        # record the company's runs), no MCP servers, no slash commands. Shared context arrives in the prompt instead.
        return [exe, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "plan", "--setting-sources", "project",
                "--strict-mcp-config", "--disable-slash-commands"] + (["--model", m] if m else []), prompt
    if vendor == "codex":
        return [exe, "exec", "--json", "--skip-git-repo-check", "-s", "read-only"] + (["-m", m] if m else []) + ["-"], prompt
    if vendor == "copilot":
        return [exe, "--output-format", "json", "-s"] + (["--model", m] if m else []), prompt
    if vendor == "antigravity":
        # the documented stdin form (one NDJSON user event): no command-line length cap, nothing for cmd.exe to parse.
        # Never --disable-slash-commands here: agy then ignores --mode plan (it warns so), which would drop read-only.
        # useG1Credits off for this session: AI credits are never spent. agy refuses unknown settings keys, so if this key
        # ever stops existing the run fails instead of silently spending credits.
        return ([exe, "--output-format", "stream-json", "--input-format", "stream-json", "--mode", "plan",
                 "--settings", json.dumps({"useG1Credits": False})] + (["--model", m] if m else []),
                json.dumps({"event": "user", "message": {"content": prompt}}) + "\n")
    if vendor == "cursor":
        return [exe, "-p", "--mode", "ask", "--trust", "--output-format", "stream-json"] + (["--model", m] if m else []), prompt
    raise ValueError(f"{vendor} cannot run as a local subscription CLI")


def _events(stdout):
    for line in (stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                yield d


def _find(obj, key):
    if isinstance(obj, dict):
        if isinstance(obj.get(key), dict):
            return obj[key]
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            r = _find(v, key)
            if r:
                return r
    return None


def _codex_limits(thread_id, home):
    """Codex writes its account limits to the session file, not to stdout."""
    files = glob.glob(os.path.join(home or codex_home(), "sessions", "*", "*", "*", f"rollout-*{thread_id}.jsonl"))
    if not thread_id or not files:
        return None, None
    try:
        with open(max(files, key=os.path.getmtime), encoding="utf-8", errors="replace") as fh:
            hits = [line for line in fh if '"rate_limits"' in line]
        rl = _find(json.loads(hits[-1]), "rate_limits") if hits else None
    except (OSError, ValueError):
        return None, None
    if not rl:
        return None, None
    windows = []
    for key in ("primary", "secondary"):
        w = rl.get(key)
        if isinstance(w, dict) and w.get("used_percent") is not None:
            mins = int(w.get("window_minutes") or 0)
            label = {300: "5-hour", 10080: "Weekly"}.get(mins) or (f"{mins // 60}-hour" if mins else key.title())
            windows.append({"key": key, "label": label, "used_pct": round(w["used_percent"]),
                            "resets_at": _iso(w["resets_at"]) if w.get("resets_at") else None})
    return windows or None, rl.get("plan_type")


def parse(vendor, stdout, codex_home=None):
    r = {"text": "", "tokens": None, "requests": None, "windows": None, "plan": None, "limit_hit": False, "error": None}
    thread_id = None
    for d in _events(stdout):
        t = d.get("type")
        if vendor == "claude_code":
            if t == "rate_limit_event":
                wins = (d.get("rate_limit_info") or {}).get("unifiedWindows") or {}
                r["windows"] = [{"key": k, "label": WINDOW_LABELS.get(k, k.replace("_", " ").capitalize()), "used_pct": round((w.get("utilization") or 0) * 100),
                                 "resets_at": _iso(w["resetsAt"]) if w.get("resetsAt") else None}
                                for k, w in wins.items() if isinstance(w, dict)] or None
                r["limit_hit"] = any(isinstance(w, dict) and (w.get("status") == "rejected" or (w.get("utilization") or 0) >= 1) for w in wins.values())
            elif t == "result":
                r["text"] = (d.get("result") or "").strip()
                u = d.get("usage") or {}
                r["tokens"] = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "output_tokens")) or None
                if d.get("is_error"):
                    r["error"] = r["text"] or "Claude Code reported an error"
        elif vendor == "codex":
            item = d.get("item") or {}
            if t == "thread.started":
                thread_id = d.get("thread_id")
            elif t == "item.completed" and item.get("type") == "agent_message":
                r["text"] = (item.get("text") or "").strip()
            elif t == "turn.completed":
                u = d.get("usage") or {}
                r["tokens"] = (u.get("input_tokens") or 0) + (u.get("output_tokens") or 0) or None
            elif t in ("turn.failed", "error"):
                r["error"] = str((d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("message") or "Codex reported an error")[:300]
        elif vendor == "copilot":
            if t == "assistant.message" and ((d.get("data") or {}).get("content") or "").strip():
                r["text"] = d["data"]["content"].strip()
            elif t == "result":
                r["requests"] = (d.get("usage") or {}).get("premiumRequests")
                if d.get("exitCode"):
                    r["error"] = "Copilot CLI reported an error"
        elif vendor == "antigravity":
            res = d.get("result") if d.get("event") == "result" else None
            if isinstance(res, dict):
                r["text"] = (res.get("response") or "").strip()
                r["tokens"] = (res.get("usage") or {}).get("total_tokens")
                if res.get("status") != "SUCCESS":
                    r["error"] = r["text"] or f"Antigravity finished with status {res.get('status')}"
        elif vendor == "cursor":
            if t == "result":
                r["text"] = (d.get("result") or "").strip()
                u = d.get("usage") or {}
                r["tokens"] = (u.get("inputTokens") or 0) + (u.get("outputTokens") or 0) or None
                if d.get("is_error"):
                    r["error"] = r["text"] or "Cursor reported an error"
    if vendor == "codex":
        r["windows"], r["plan"] = _codex_limits(thread_id, codex_home)
        r["limit_hit"] = any(w["used_pct"] >= 100 for w in r["windows"] or [])
    return r


def workdir():
    path = os.environ.get("AGENTOS_WORKDIR") or os.path.join(os.path.expanduser("~"), ".agentos", "workspace")
    os.makedirs(path, exist_ok=True)
    return path


def run(vendor, model, prompt, timeout=None, key=None, folder=None):
    """Runs one prompt through the vendor's CLI. Blocking; never raises for a CLI failure. `stop(key)` ends it early."""
    fail = {"ok": False, "text": "", "tokens": None, "requests": None, "windows": None, "plan": None, "limit_hit": False}
    if vendor not in VENDORS_CLI:
        return {**fail, "error": f"{vendor} cannot run as a local subscription CLI"}
    exe = _which(vendor)
    if not exe:
        return {**fail, "error": f"{VENDORS[vendor]['label']} CLI is not installed on this machine"}
    label = VENDORS[vendor]["label"]
    if model and model != "default" and not MODEL_RE.match(model):
        return {**fail, "error": f"'{model[:60]}' is not a valid model name"}
    timeout = timeout or int(os.environ.get("AGENTOS_CLI_TIMEOUT") or 600)
    argv, stdin = build(vendor, exe, model, prompt)
    if stdin is None and exe.lower().endswith((".cmd", ".bat")):  # a prompt must never reach cmd.exe as an argument
        return {**fail, "error": f"{label} is installed as a script wrapper, which cannot take a prompt safely"}
    cwd = workdir()
    if folder:  # a task run: the agent's own folder, emptied first (one per agent keeps the CLIs' per-folder state bounded)
        cwd = os.path.join(cwd, "runs", re.sub(r"[^A-Za-z0-9_-]", "_", folder)[:64])
        shutil.rmtree(cwd, ignore_errors=True)
        os.makedirs(cwd, exist_ok=True)
    try:
        code, out, err = _exec(argv, stdin, timeout, cwd, key=key)
    except subprocess.TimeoutExpired:
        if key in _stopped:
            _stopped.discard(key)
            return {**fail, "stopped": True, "error": "Stopped by the owner"}
        return {**fail, "error": f"{label} timed out after {timeout}s"}
    except OSError as e:
        return {**fail, "error": f"Could not start {label}: {e}"}
    if key in _stopped:
        _stopped.discard(key)
        return {**fail, "stopped": True, "error": "Stopped by the owner"}
    try:
        r = parse(vendor, out)
    except Exception:  # an output shape we have never seen must fail this one call, not the caller
        r = {**fail, "error": f"Could not read {label}'s output"}
    r["ok"] = code == 0 and not r["error"] and bool(r["text"])
    if not r["ok"]:
        r["error"] = (r["error"] or err.strip()[-300:] or out.strip()[-300:] or f"{label} returned no answer (exit {code})").strip()
        # only the CLI's own error text counts: raw JSON output is full of ids and numbers that look like "429"
        if any(w in (r["error"] + " " + err[-2000:]).lower() for w in LIMIT_WORDS):
            r["limit_hit"] = True
        if vendor == "antigravity" and "unknown setting" in err.lower():  # agy no longer knows the credits-off key
            r["credits_unconfirmed"] = True
    return r
