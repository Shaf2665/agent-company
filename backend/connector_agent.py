#!/usr/bin/env python3
"""AgentOS connector: runs your real coding-agent CLIs (Claude Code, Codex, Cursor, Gemini/Antigravity) on this machine.

Usage:  python3 agentos_connector.py --server https://YOUR-AGENTOS-URL --token aos_xxx --workdir ~/code/myrepo
Only the Python standard library is needed. Sign in to each CLI once on this machine before starting.
"""
import argparse
import hashlib
import json
import os
import platform
import shlex
import urllib.parse
import shutil
import subprocess
import time
import urllib.request

CLIS = {"claude_code": ["claude"], "codex": ["codex"], "cursor": ["cursor-agent"], "antigravity": ["agy"],
        "copilot": ["copilot"], "hermes": ["hermes"], "openclaw": ["openclaw"], "opencode": ["opencode"], "aider": ["aider"]}
DEFAULT_MODELS = {"claude_code": ["default", "opus", "sonnet", "haiku"], "codex": ["default", "gpt-5.5", "gpt-5.4"],
                  "cursor": ["default", "auto"], "antigravity": ["default"],
                  "copilot": ["default", "auto"],
                  "hermes": ["default"], "openclaw": ["default"], "opencode": ["default"], "aider": ["default", "sonnet", "gpt-5"]}
LIMIT_WORDS = ["usage limit", "rate limit", "quota", "limit reached", "too many requests", "429"]
HOME = os.path.expanduser("~")
MARK_START, MARK_END = "<!-- agentos:start -->", "<!-- agentos:end -->"
TOML_START, TOML_END = "# >>> agentos mcp servers >>>", "# <<< agentos mcp servers <<<"


# ---------- shared-brain import (read existing agent configs) ----------
def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def _json(path):
    text = _read(path)
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


def strip_block(text, start=MARK_START, end=MARK_END):
    while start in text and end in text:
        a, b = text.index(start), text.index(end) + len(end)
        text = text[:a] + text[b:]
    return text


def frontmatter(text):
    meta = {}
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            for line in parts[1].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"').strip("'")
            text = parts[2]
    return meta, text.strip()


def parse_instructions(text, source, label):
    """CLAUDE.md / AGENTS.md / GEMINI.md: bullet lines become memory, the rest becomes one instructions skill."""
    text = strip_block(text or "").strip()
    items, rest = [], []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(("- ", "* ")) and len(s) > 4:
            items.append({"kind": "memory", "name": s[2:62], "content": s[2:].strip(), "source": source})
        else:
            rest.append(line)
    body = "\n".join(rest).strip()
    if len(body) > 40:
        items.append({"kind": "skill", "name": f"{label} instructions", "content": body[:8000], "source": source})
    return items[:150]


def parse_skill(text, fallback, source):
    meta, body = frontmatter(text or "")
    name = meta.get("name") or fallback
    desc = meta.get("description", "")
    return {"kind": "skill", "name": name, "content": (f"{desc}\n\n{body}" if desc else body)[:8000], "source": source}


def norm_mcp(name, c, source):
    c = c or {}
    if c.get("type") in ("local",) or isinstance(c.get("command"), list):  # opencode format
        cmd = c.get("command") or []
        cfg = {"command": cmd[0] if cmd else "", "args": cmd[1:], "env": c.get("environment") or {}}
    elif c.get("url") or c.get("httpUrl") or c.get("serverUrl"):
        cfg = {"transport": "sse" if c.get("type") == "sse" else "http", "url": c.get("url") or c.get("httpUrl") or c.get("serverUrl"),
               "headers": c.get("headers") or {}}
    else:
        cfg = {"command": c.get("command", ""), "args": c.get("args") or [], "env": c.get("env") or {}}
    desc = cfg.get("url") or " ".join([cfg.get("command", "")] + [str(x) for x in cfg.get("args", [])])
    return {"kind": "mcp", "name": name, "content": f"MCP server ({desc[:120]})", "config": cfg, "source": source}


def parse_mcp_json(data, source):
    data = data or {}
    servers = data.get("mcpServers") or data.get("mcp_servers") or data.get("mcp") or {}
    if isinstance(servers.get("servers"), dict):  # openclaw: {"mcp": {"servers": {...}}}
        servers = servers["servers"]
    return [norm_mcp(n, c, source) for n, c in servers.items() if isinstance(c, dict)]


def parse_codex_toml(text, source="codex"):
    try:
        import tomllib
        data = tomllib.loads(text or "")
    except Exception:
        return []
    return [norm_mcp(n, c, source) for n, c in (data.get("mcp_servers") or {}).items() if isinstance(c, dict)]


def parse_named_file(filename, text):
    """Parses one uploaded config file by its name (used by the dashboard's 'Import files')."""
    low = os.path.basename(filename).lower()
    if low.endswith(".toml"):
        return parse_codex_toml(text, "codex")
    if low.endswith(".json"):
        try:
            data = json.loads(text)
        except ValueError:
            return []
        if low == "installed_plugins.json":
            return [{"kind": "plugin", "name": k.split("@")[0], "content": f"Claude Code plugin {k}", "source": "claude_code"} for k in (data.get("plugins") or {})]
        src = "opencode" if "mcp" in data and "mcpServers" not in data else "claude_code" if low in (".claude.json", "claude.json") else "import"
        return parse_mcp_json(data, src)
    if low == "skill.md" or (low.endswith(".md") and text.startswith("---")):
        return [parse_skill(text, os.path.splitext(os.path.basename(filename))[0], "import")]
    if low.endswith((".md", ".txt", ".mdc")):
        label = {"claude.md": "Claude Code", "agents.md": "AGENTS.md", "gemini.md": "Gemini", "memory.md": "Hermes"}.get(low, os.path.basename(filename))
        return parse_instructions(text, "import", label)
    return []


def scan_local():
    items = []
    c = os.path.join(HOME, ".claude")
    items += parse_instructions(_read(os.path.join(c, "CLAUDE.md")), "claude_code", "Claude Code")
    for base, src in [(os.path.join(c, "skills"), "claude_code")]:
        if os.path.isdir(base):
            for d in sorted(os.listdir(base)):
                t = _read(os.path.join(base, d, "SKILL.md"))
                if t and not d.startswith("agentos-"):
                    items.append(parse_skill(t, d, src))
    cmds = os.path.join(c, "commands")
    if os.path.isdir(cmds):
        for f in sorted(os.listdir(cmds)):
            if f.endswith(".md"):
                it = parse_skill(_read(os.path.join(cmds, f)), "/" + f[:-3], "claude_code")
                it["name"] = "/" + f[:-3]
                items.append(it)
    plugins = (_json(os.path.join(c, "plugins", "installed_plugins.json")) or {}).get("plugins") or {}
    for key, installs in plugins.items():
        inst = (installs[0] if isinstance(installs, list) and installs else installs) or {}
        path = inst.get("installPath", "") if isinstance(inst, dict) else ""
        meta = _json(os.path.join(path, ".claude-plugin", "plugin.json")) or {}
        items.append({"kind": "plugin", "name": key.split("@")[0], "content": meta.get("description") or f"Claude Code plugin {key}",
                      "config": {"id": key, "version": meta.get("version")}, "source": "claude_code"})
        sk = os.path.join(path, "skills")
        if path and os.path.isdir(sk):
            for d in sorted(os.listdir(sk)):
                t = _read(os.path.join(sk, d, "SKILL.md"))
                if t:
                    items.append(parse_skill(t, d, "claude_code"))
    items += parse_mcp_json(_json(os.path.join(HOME, ".claude.json")), "claude_code")
    items += parse_instructions(_read(os.path.join(HOME, ".codex", "AGENTS.md")), "codex", "Codex")
    items += parse_codex_toml(strip_block(_read(os.path.join(HOME, ".codex", "config.toml")) or "", TOML_START, TOML_END))
    items += parse_mcp_json(_json(os.path.join(HOME, ".cursor", "mcp.json")), "cursor")
    items += parse_instructions(_read(os.path.join(HOME, ".gemini", "GEMINI.md")), "antigravity", "Gemini")
    items += parse_mcp_json(_json(os.path.join(HOME, ".gemini", "settings.json")), "antigravity")
    oc = os.path.join(HOME, ".config", "opencode")
    items += parse_instructions(_read(os.path.join(oc, "AGENTS.md")), "opencode", "OpenCode")
    items += parse_mcp_json(_json(os.path.join(oc, "opencode.json")), "opencode")
    h = os.path.join(HOME, ".hermes")
    items += parse_instructions(_read(os.path.join(h, "memories", "MEMORY.md")), "hermes", "Hermes")
    items += _skill_tree(os.path.join(h, "skills"), "hermes")
    try:
        import yaml
        hcfg = yaml.safe_load(strip_block(_read(os.path.join(h, "config.yaml")) or "", TOML_START, TOML_END)) or {}
        items += [norm_mcp(n, c, "hermes") for n, c in (hcfg.get("mcp_servers") or {}).items() if isinstance(c, dict)]
    except Exception:
        pass
    o = os.path.join(HOME, ".openclaw")
    items += parse_instructions(_read(os.path.join(o, "workspace", "AGENTS.md")), "openclaw", "OpenClaw")
    items += _skill_tree(os.path.join(o, "skills"), "openclaw")
    items += [norm_mcp(n, c, "openclaw") for n, c in (((_json(os.path.join(o, "openclaw.json")) or {}).get("mcp") or {}).get("servers") or {}).items() if isinstance(c, dict)]
    return items


def _skill_tree(base, source, depth=2):
    """Finds */SKILL.md (also category/name/SKILL.md) excluding skills AgentOS wrote itself."""
    found = []
    if not os.path.isdir(base):
        return found
    for d, dirs, files in os.walk(base):
        rel = os.path.relpath(d, base)
        if rel.count(os.sep) >= depth or os.path.basename(d).startswith("agentos-"):
            dirs[:] = []
            continue
        if "SKILL.md" in files and rel != ".":
            found.append(parse_skill(_read(os.path.join(d, "SKILL.md")), os.path.basename(d), source))
    return found


# ---------- shared-brain export (write into every CLI's global config) ----------
SNAP_DIR = os.path.join(HOME, ".agentos", "snapshots")


class Plan:
    """Records every file change. dry=True previews without touching disk; otherwise writes and keeps originals for undo."""

    def __init__(self, dry=False):
        self.dry, self.touched, self.changes = dry, {}, {}

    def note(self, agent, key, name):
        lst = self.changes.setdefault(agent, {}).setdefault(key, [])
        if name not in lst:
            lst.append(name)

    def write(self, path, text):
        old = _read(path)
        if old == text:
            return False
        if path not in self.touched:
            self.touched[path] = old
        if not self.dry:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if old is not None and not os.path.exists(path + ".agentos.bak"):
                shutil.copy2(path, path + ".agentos.bak")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        return True

    def save_snapshot(self):
        if self.dry or not self.touched:
            return ""
        sid = time.strftime("%Y%m%d-%H%M%S")
        d = os.path.join(SNAP_DIR, sid)
        os.makedirs(d, exist_ok=True)
        manifest = {}
        for i, (path, old) in enumerate(self.touched.items()):
            manifest[path] = {"existed": old is not None, "file": f"{i}.orig"}
            if old is not None:
                with open(os.path.join(d, f"{i}.orig"), "w", encoding="utf-8") as fh:
                    fh.write(old)
        with open(os.path.join(d, "manifest.json"), "w") as fh:
            json.dump(manifest, fh, indent=2)
        return sid


def undo_last():
    """Restores every file touched by the most recent push (new files are removed)."""
    if not os.path.isdir(SNAP_DIR):
        return "", 0
    snaps = sorted(x for x in os.listdir(SNAP_DIR) if not x.endswith(".undone"))
    if not snaps:
        return "", 0
    sid = snaps[-1]
    d = os.path.join(SNAP_DIR, sid)
    manifest = _json(os.path.join(d, "manifest.json")) or {}
    for path, m in manifest.items():
        if m["existed"]:
            shutil.copy2(os.path.join(d, m["file"]), path)
        elif os.path.exists(path):
            os.remove(path)
            parent = os.path.dirname(path)
            if os.path.basename(parent).startswith("agentos-") and not os.listdir(parent):
                os.rmdir(parent)
    os.rename(d, d + ".undone")
    return sid, len(manifest)


def upsert_block(plan, path, body, start=MARK_START, end=MARK_END):
    old = strip_block(_read(path) or "", start, end).rstrip()
    return plan.write(path, (old + "\n\n" if old else "") + f"{start}\n{body}\n{end}\n")


def merge_mcp(plan, agent, path, keys, servers, loader=None):
    """Merges MCP servers into a JSON config at the nested key path; never clobbers a file it can't parse."""
    text = _read(path)
    try:
        data = (loader or json.loads)(text) if text else {}
    except Exception:
        plan.note(agent, "skipped", f"{os.path.basename(path)} (couldn't parse — add MCP servers manually)")
        return
    node = data
    for k in keys[:-1]:
        node = node.setdefault(k, {})
    cur = node.get(keys[-1]) or {}
    for n, c in servers.items():
        if n not in cur:
            plan.note(agent, "mcp_add", n)
        elif cur[n] != c:
            plan.note(agent, "mcp_update", n)
    node[keys[-1]] = {**cur, **servers}
    plan.write(path, json.dumps(data, indent=2))


def _mcp_for(target, cfg):
    return {k: v for k, v in _mcp_raw(target, cfg).items() if v not in ({}, [], None)}


def _mcp_raw(target, cfg):
    url, headers = cfg.get("url"), cfg.get("headers") or {}
    if target == "claude":
        return {"type": cfg.get("transport", "http"), "url": url, "headers": headers} if url else {"type": "stdio", "command": cfg["command"], "args": cfg.get("args", []), "env": cfg.get("env", {})}
    if target == "gemini":
        return {"httpUrl": url, "headers": headers} if url else {"command": cfg["command"], "args": cfg.get("args", []), "env": cfg.get("env", {})}
    if target == "opencode":
        return {"type": "remote", "url": url, "headers": headers, "enabled": True} if url else {"type": "local", "command": [cfg["command"], *cfg.get("args", [])], "environment": cfg.get("env", {}), "enabled": True}
    if target == "openclaw":
        return {"url": url, "transport": cfg.get("transport", "sse"), "headers": headers} if url else {"command": cfg["command"], "args": cfg.get("args", []), "transport": "stdio", "env": cfg.get("env", {})}
    return {"url": url, "headers": headers} if url else {"command": cfg["command"], "args": cfg.get("args", []), "env": cfg.get("env", {})}


def _md(bundle, vendor, with_skills, limit=None):
    mem = [m["content"] for m in bundle.get("memory", []) if m.get("source") != vendor]
    out = ["# Shared team context from AgentOS (edit it in the dashboard)"]
    if mem:
        out += ["", "## Memory"] + [f"- {m}" for m in mem]
    if bundle.get("plugins"):
        out += ["", "## Team plugins"] + [f"- {p['name']}: {p['content'][:200]}" for p in bundle["plugins"]]
    if with_skills:
        for s in bundle.get("skills", []):
            if s.get("source") != vendor:
                out += ["", f"## Skill: {s['name']}", s["content"]]
    text = "\n".join(out)
    return text[:limit] if limit else text


def _slug(name):
    return "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")[:50] or "skill"


def write_skills(plan, agent, base, bundle, vendor):
    for s in bundle.get("skills", []):
        if s.get("source") == vendor or s["name"].startswith("/"):
            continue
        slug = f"agentos-{_slug(s['name'])}"
        path = os.path.join(base, slug, "SKILL.md")
        existed = os.path.exists(path)
        if plan.write(path, f"---\nname: {slug}\ndescription: {s['name']} (shared via AgentOS)\n---\n\n{s['content']}\n"):
            plan.note(agent, "skills_update" if existed else "skills_add", s["name"])


def _memory_note(plan, agent, changed, bundle, vendor):
    n = len([m for m in bundle.get("memory", []) if m.get("source") != vendor])
    if changed and n:
        plan.note(agent, "memory", f"{n} shared memory item(s)")


def _hermes_mcp(plan, agent, path, servers):
    text = _read(path) or ""
    try:
        import yaml
    except ImportError:
        yaml = None
    if yaml:
        try:
            data = yaml.safe_load(text) or {}
        except Exception:
            return plan.note(agent, "skipped", "config.yaml (couldn't parse)")
        cur = data.get("mcp_servers") or {}
        for n, c in servers.items():
            plan.note(agent, "mcp_add" if n not in cur else "mcp_update" if cur[n] != c else "mcp_same", n)
        data["mcp_servers"] = {**cur, **servers}
        return plan.write(path, yaml.safe_dump(data, sort_keys=False))
    body = strip_block(text, TOML_START, TOML_END)
    if any(ln.startswith("mcp_servers:") for ln in body.splitlines()):
        return plan.note(agent, "skipped", "config.yaml already has mcp_servers — pip install pyyaml to merge")
    for n in servers:
        plan.note(agent, "mcp_add", n)
    block = "mcp_servers:\n" + "\n".join(f"  {json.dumps(n)}: {json.dumps(c)}" for n, c in servers.items())
    plan.write(path, body.rstrip() + ("\n\n" if body.strip() else "") + f"{TOML_START}\n{block}\n{TOML_END}\n")


def export_global(bundle, dry=False):
    """Writes the merged Shared Brain into the native global config of every CLI found on this machine.
    Returns (agents written, plan). dry=True only previews."""
    plan = Plan(dry)
    mcp = {n: c for n, c in (bundle.get("mcp") or {}).items() if c.get("url") or c.get("command")}
    written = []
    has = lambda exe, d: shutil.which(exe) or os.path.isdir(os.path.join(HOME, d))  # noqa: E731
    if has("claude", ".claude"):
        c = os.path.join(HOME, ".claude")
        _memory_note(plan, "Claude Code", upsert_block(plan, os.path.join(c, "CLAUDE.md"), _md(bundle, "claude_code", False)), bundle, "claude_code")
        write_skills(plan, "Claude Code", os.path.join(c, "skills"), bundle, "claude_code")
        merge_mcp(plan, "Claude Code", os.path.join(HOME, ".claude.json"), ["mcpServers"], {n: _mcp_for("claude", c2) for n, c2 in mcp.items()})
        written.append("Claude Code")
    if has("codex", ".codex"):
        _memory_note(plan, "Codex", upsert_block(plan, os.path.join(HOME, ".codex", "AGENTS.md"), _md(bundle, "codex", True)), bundle, "codex")
        path = os.path.join(HOME, ".codex", "config.toml")
        old = strip_block(_read(path) or "", TOML_START, TOML_END).rstrip()
        existing = {i["name"] for i in parse_codex_toml(old)}  # never duplicate a table the user already defined
        ours = {i["name"] for i in parse_codex_toml(_read(path) or "")} - existing
        lines = []
        for n, c2 in mcp.items():
            if n in existing:
                continue
            if n not in ours:
                plan.note("Codex", "mcp_add", n)
            lines.append(f"[mcp_servers.{json.dumps(n)}]")
            if c2.get("url"):
                lines.append(f"url = {json.dumps(c2['url'])}")
            else:
                lines += [f"command = {json.dumps(c2['command'])}", f"args = {json.dumps(c2.get('args', []))}"]
                if c2.get("env"):
                    lines.append("env = { " + ", ".join(f"{json.dumps(k)} = {json.dumps(str(v))}" for k, v in c2["env"].items()) + " }")
            lines.append("")
        plan.write(path, (old + "\n\n" if old else "") + f"{TOML_START}\n" + "\n".join(lines) + f"\n{TOML_END}\n")
        written.append("Codex")
    if has("cursor-agent", ".cursor"):
        merge_mcp(plan, "Cursor", os.path.join(HOME, ".cursor", "mcp.json"), ["mcpServers"], {n: _mcp_for("cursor", c2) for n, c2 in mcp.items()})
        written.append("Cursor")
    if has("gemini", ".gemini"):
        _memory_note(plan, "Gemini / Antigravity", upsert_block(plan, os.path.join(HOME, ".gemini", "GEMINI.md"), _md(bundle, "antigravity", True)), bundle, "antigravity")
        merge_mcp(plan, "Gemini / Antigravity", os.path.join(HOME, ".gemini", "settings.json"), ["mcpServers"], {n: _mcp_for("gemini", c2) for n, c2 in mcp.items()})
        written.append("Gemini / Antigravity")
    if has("opencode", os.path.join(".config", "opencode")):
        oc = os.path.join(HOME, ".config", "opencode")
        _memory_note(plan, "OpenCode", upsert_block(plan, os.path.join(oc, "AGENTS.md"), _md(bundle, "opencode", True)), bundle, "opencode")
        merge_mcp(plan, "OpenCode", os.path.join(oc, "opencode.json"), ["mcp"], {n: _mcp_for("opencode", c2) for n, c2 in mcp.items()})
        written.append("OpenCode")
    if has("hermes", ".hermes"):
        h = os.path.join(HOME, ".hermes")
        # Hermes caps MEMORY.md at ~800 tokens, so only memory goes there; skills get their own SKILL.md files
        _memory_note(plan, "Hermes Agent", upsert_block(plan, os.path.join(h, "memories", "MEMORY.md"), _md({"memory": bundle.get("memory", [])}, "hermes", False, 2800)), bundle, "hermes")
        write_skills(plan, "Hermes Agent", os.path.join(h, "skills"), bundle, "hermes")
        if mcp:
            _hermes_mcp(plan, "Hermes Agent", os.path.join(h, "config.yaml"), {n: _mcp_for("hermes", c2) for n, c2 in mcp.items()})
        written.append("Hermes Agent")
    if has("openclaw", ".openclaw"):
        o = os.path.join(HOME, ".openclaw")
        _memory_note(plan, "OpenClaw", upsert_block(plan, os.path.join(o, "workspace", "AGENTS.md"), _md(bundle, "openclaw", False)), bundle, "openclaw")
        write_skills(plan, "OpenClaw", os.path.join(o, "skills"), bundle, "openclaw")
        if mcp:
            merge_mcp(plan, "OpenClaw", os.path.join(o, "openclaw.json"), ["mcp", "servers"], {n: _mcp_for("openclaw", c2) for n, c2 in mcp.items()})
        written.append("OpenClaw")
    for agent in plan.changes.values():
        agent.pop("mcp_same", None)
    plan.changes = {k: v for k, v in plan.changes.items() if v}
    return written, plan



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
    if vendor == "copilot":
        return [exe, "-p", prompt, "--allow-all-tools"] + (["--model", m] if m else [])
    if vendor == "antigravity":  # AI credits off for this session: never spent (agy rejects the run if the key is unknown)
        return [exe, "--settings", json.dumps({"useG1Credits": False}), "-p=" + prompt] + (["--model", m] if m else [])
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
    ap.add_argument("--no-import", action="store_true", help="don't read local agent configs into the Shared Brain")
    ap.add_argument("--no-watch", action="store_true", help="don't live-watch local agent configs for changes")
    ap.add_argument("--auto-sync", action="store_true", help="every 15 min: import local configs and push the Shared Brain to all CLIs")
    a = ap.parse_args()
    clis = detect()
    print(f"[agentos] detected CLIs: {[c['vendor'] for c in clis] or 'none'}; workdir={a.workdir}")
    last_hb, last_auto = 0, 0

    def brain_sig():
        try:
            return hashlib.sha1(json.dumps(scan_local(), sort_keys=True, default=str).encode()).hexdigest()
        except Exception:
            return ""

    def do_import(propagate=False):
        items = scan_local()
        r = post(a.server, "/connector/import", {"token": a.token, "items": items, "propagate": propagate})
        print(f"[agentos] shared brain import: {r.get('added', 0)} added, {r.get('updated', 0)} updated from {len(items)} local items")
        return r.get("added", 0) + r.get("updated", 0)

    def do_export():
        bundle = post(a.server, "/connector/export", {"token": a.token}).get("bundle") or {}
        written, plan = export_global(bundle)
        sid = plan.save_snapshot()
        post(a.server, "/connector/exported", {"token": a.token, "written": written, "snapshot": sid, "changes": plan.changes})
        print(f"[agentos] shared brain pushed to: {', '.join(written) or 'no CLIs found'}" + (f" (undo point {sid})" if sid else " (already up to date)"))

    def do_preview():
        bundle = post(a.server, "/connector/export", {"token": a.token, "preview": True}).get("bundle") or {}
        written, plan = export_global(bundle, dry=True)
        post(a.server, "/connector/preview", {"token": a.token, "written": written, "changes": plan.changes,
                                             "files": sorted(plan.touched)})

    def do_undo():
        sid, n = undo_last()
        post(a.server, "/connector/undone", {"token": a.token, "snapshot": sid, "restored": n})
        print(f"[agentos] undo {sid or '(nothing to undo)'}: restored {n} file(s)")

    if not a.no_import:
        try:
            do_import()
        except Exception as e:
            print(f"[agentos] import failed: {e}")
    last_sig, pending_sig, last_watch = brain_sig(), None, time.time()
    while True:
        try:
            if time.time() - last_hb > 6:
                hb = post(a.server, "/connector/heartbeat", {"token": a.token, "machine": platform.node(), "watching": not a.no_watch,
                                                            "clis": [{"vendor": c["vendor"], "models": c["models"]} for c in clis]})
                last_hb = time.time()
                auto = a.auto_sync and time.time() - last_auto > 900
                if hb.get("import") or auto:
                    do_import()
                if hb.get("preview"):
                    do_preview()
                if hb.get("export") or auto:
                    do_export()
                    last_sig = brain_sig()
                if hb.get("undo"):
                    do_undo()
                    last_sig = brain_sig()
                if auto:
                    last_auto = time.time()
            if not a.no_watch and time.time() - last_watch > 3:
                last_watch = time.time()
                sig = brain_sig()
                if sig != last_sig:
                    if pending_sig == sig:  # unchanged for one more check: the edit has settled
                        print("[agentos] change detected in a local agent config — syncing")
                        if do_import(propagate=True):
                            do_export()
                        last_sig, pending_sig = brain_sig(), None
                    else:
                        pending_sig = sig
            job = post(a.server, "/connector/poll", {"token": a.token}).get("job")
            if not job:
                time.sleep(3)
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
