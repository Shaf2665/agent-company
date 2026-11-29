"""Real subscription usage, read without spending a request: Antigravity's print-mode answers to /usage, /credits and /model
(they never start an agent turn: num_turns is 0), its model list, and the account each CLI is signed in to.
Pure module (subprocess only): no database, no engine imports."""
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone

import cli

PROBE_TIMEOUT = 30
ACCOUNT_TTL = 600
MODELS_TTL = 3600
_cache = {}
_disabled = None  # set when a read ever started a real turn: reading stops until AgentOS restarts
WINDOW_LABELS = {"5h": "5-hour", "weekly": "Weekly"}


def _iso():
    return datetime.now(timezone.utc).isoformat()


def disabled_reason():
    return _disabled or ""


def probe(command, exe=None, timeout=PROBE_TIMEOUT):
    """`agy -p /<command> --output-format json` (read-only plan mode, AI credits off). Returns the answer's `command.data`,
    or None when it is anything but a turnless answer to that command. A read that ever starts a real turn (a future agy
    treating the command as a prompt) stops all reading, so it can never repeat every few minutes."""
    global _disabled
    if _disabled:
        return None
    exe = exe or cli._which("antigravity")
    if not exe:
        return None
    argv = [exe, "-p", f"/{command}", "--output-format", "json", "--mode", "plan", "--settings", json.dumps({"useG1Credits": False})]
    try:
        with tempfile.TemporaryDirectory() as cwd:  # never inside a project: the answer must not depend on a workspace
            code, out, _ = cli._exec(argv, None, timeout, cwd)
        d = json.loads(out)
        if not isinstance(d, dict):
            return None
    except Exception:
        return None
    if isinstance(d.get("num_turns"), int) and d["num_turns"] > 0:
        _disabled = f"Reading Antigravity usage with /{command} started a real turn, so usage reading is off until AgentOS restarts."
        return None
    cmd = d.get("command")
    if code != 0 or d.get("num_turns") != 0 or not isinstance(cmd, dict) or cmd.get("name") != command or not isinstance(cmd.get("data"), dict):
        return None
    return cmd["data"]


def _pool_id(group, buckets):
    ids = [b.get("id") for b in buckets if isinstance(b, dict) and isinstance(b.get("id"), str)]
    prefixes = {i.rsplit("-", 1)[0] for i in ids if "-" in i}
    if len(prefixes) == 1:
        return prefixes.pop()
    return re.sub(r"[^a-z0-9]+", "-", str(group.get("name") or "pool").lower()).strip("-") or "pool"


def parse_usage(data, fetched_at):
    """The /usage answer as pools: one per model group, each with its 5-hour and weekly windows."""
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return []
    pools = []
    for g in groups:
        if not isinstance(g, dict):
            continue
        buckets = g.get("buckets") if isinstance(g.get("buckets"), list) else []
        desc = str(g.get("description") or "")
        models = [m.strip() for m in desc.split(":", 1)[1].split(",")] if ":" in desc else []
        windows = []
        for b in buckets:
            if not isinstance(b, dict) or b.get("disabled") or not isinstance(b.get("remaining_fraction"), (int, float)):
                continue
            reset = b.get("reset_time") if isinstance(b.get("reset_time"), str) else None
            windows.append({"key": str(b.get("id") or ""), "label": WINDOW_LABELS.get(b.get("window"), str(b.get("window") or "Limit")),
                            "window": str(b.get("window") or ""), "used_pct": max(0, min(100, round((1 - b["remaining_fraction"]) * 100))),
                            "resets_at": None if not reset or reset.startswith("1970") else reset})
        pools.append({"pool": _pool_id(g, buckets), "label": str(g.get("name") or ""), "models": [m for m in models if m],
                      "windows": windows, "fetched_at": fetched_at})
    return pools


def parse_models(text):
    """`agy models` output (id<TAB>label per line) as {id: label}."""
    out = {}
    for line in (text or "").splitlines():
        if "\t" in line:
            mid, label = line.split("\t", 1)
            if mid.strip() and label.strip():
                out[mid.strip()] = label.strip()
    return out


def pool_for_model(model, pools, labels, default_model):
    """The pool the provider puts this model in, or None when its data does not say (never a guess)."""
    if not model or model == "default":
        model = default_model
    label = labels.get(model) if model else None
    if not label:
        return None
    # groups list "Orchestrator (Carbon)" in full but "Gemini 4 Neon" without the effort level "(High)"
    for name in (label, re.sub(r"\s*\([^)]*\)\s*$", "", label).strip()):
        for p in pools:
            if name in p.get("models", []):
                return p["pool"]
    return None


def _models(exe):
    hit = _cache.get("models")
    if hit and time.time() - hit[0] < MODELS_TTL:
        return hit[1]
    try:
        _, out, _ = cli._exec([exe, "models"], None, PROBE_TIMEOUT, tempfile.gettempdir())
    except Exception:
        return hit[1] if hit else {}
    labels = parse_models(out)
    if labels:
        _cache["models"] = (time.time(), labels)
    return labels or (hit[1] if hit else {})


def antigravity():
    """Everything needed for real Antigravity usage, or None when the usage itself cannot be read."""
    exe = cli._which("antigravity")
    if not exe:
        return None
    usage = probe("usage", exe)
    if usage is None:
        return None
    fetched = _iso()
    pools = parse_usage(usage, fetched)
    if not pools or not any(p["windows"] for p in pools):  # an answer we cannot read (a changed format) is no answer
        return None
    credits = probe("credits", exe) or {}
    model = probe("model", exe) or {}
    rc = credits.get("remaining_credits")
    return {"pools": pools, "credits": rc if isinstance(rc, (int, float)) else None,
            "default_model": model.get("id") if isinstance(model.get("id"), str) else None, "labels": _models(exe), "fetched_at": fetched}


# ---------- which account each CLI is signed in to ----------
def claude_account(text):
    try:
        d = json.loads(text)
    except (ValueError, TypeError):
        return "unknown"
    return d.get("email") or d.get("orgId") or "unknown" if isinstance(d, dict) else "unknown"


def codex_account(auth):
    """Only the account id is read from Codex's auth file; its tokens are never touched beyond that."""
    tokens = auth.get("tokens") if isinstance(auth, dict) else None
    return (tokens or {}).get("account_id") or "unknown" if isinstance(tokens, dict) or tokens is None else "unknown"


def cursor_account(text):
    m = re.search(r"Logged in as\s+(\S+)", text or "")
    return m.group(1) if m else "unknown"


def _account(vendor):
    if vendor == "claude_code":
        exe = cli._which(vendor)
        if exe:
            _, out, _ = cli._exec([exe, "auth", "status"], None, 15, tempfile.gettempdir())
            return claude_account(out)
    if vendor == "codex":
        path = os.path.join(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "auth.json")
        try:
            with open(path, encoding="utf-8") as f:
                return codex_account(json.load(f))
        except (OSError, ValueError):
            return "unknown"
    if vendor == "cursor":
        exe = cli._which(vendor)
        if exe:
            code, out, err = cli._exec([exe, "status"], None, 15, tempfile.gettempdir())
            return cursor_account(out + err)
    return "unknown"


def account(vendor):
    """The signed-in account for a vendor's CLI ("unknown" when it does not say), cached for ten minutes."""
    hit = _cache.get(("account", vendor))
    if hit and time.time() - hit[0] < ACCOUNT_TTL:
        return hit[1]
    try:
        value = _account(vendor)
    except Exception:
        value = "unknown"
    _cache[("account", vendor)] = (time.time(), value)
    return value
