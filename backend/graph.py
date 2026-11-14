"""Project map: a knowledge graph of each project's files (built by Graphify), so agents read a compact map of the whole
project plus the few files that matter for their task, instead of extracts of whatever was saved last.

The graph is rebuilt in the background whenever a project's files change. It is structural only (functions, classes,
imports, calls, document headings): building it never calls a model.
"""
import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import storage

log = logging.getLogger("agentos.graph")
MAX_FILE_BYTES = 400_000
MAP_FILES, MAP_SYMBOLS, MAP_CHARS, RELATED = 60, 6, 1500, 3  # the map plus the related files must stay smaller than pasting extracts
_building = set()
_cache = {}  # project id -> (mtime, parsed graph.json)


def root(pid):
    base = os.environ.get("AGENTOS_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".agentos", "files")
    return Path(base) / "graphs" / re.sub(r"[^A-Za-z0-9_-]", "", pid)


def load(pid):
    """The built graph, or None when the project has no graph yet."""
    f = root(pid) / "out" / "graph.json"
    try:
        mtime = f.stat().st_mtime
    except OSError:
        return None
    if _cache.get(pid, (None,))[0] != mtime:
        try:
            _cache[pid] = (mtime, json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return None
    return _cache[pid][1]


def _run_builder(src, out):
    p = subprocess.run([sys.executable, str(Path(__file__).with_name("graph_build.py")), str(src), str(out)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or "graph build failed").strip()[-300:])
    return json.loads((p.stdout or "").strip().splitlines()[-1])


async def refresh(db, pid):
    """Copies the project's current text files into a folder and builds the graph from it."""
    if pid in _building:
        return
    _building.add(pid)
    try:
        await db.projects.update_one({"id": pid}, {"$set": {"graph_dirty": False}})  # a save during the build marks it dirty again
        files = await db.files.find({"project_id": pid, "is_deleted": False}, {"_id": 0, "versions": 0, "text_preview": 0}).to_list(2000)
        src, out = root(pid) / "src", root(pid) / "out"
        shutil.rmtree(src, ignore_errors=True)
        src.mkdir(parents=True, exist_ok=True)
        for f in files:
            folder = (f.get("folder") or "/").strip("/")
            if not storage.is_text(f["name"]) or f.get("size", 0) > MAX_FILE_BYTES or folder.startswith("screenshots"):
                continue
            target = (src / folder / f["name"]).resolve()
            if not str(target).startswith(str(src.resolve()) + os.sep):
                continue
            try:
                data, _ = await storage.get_object(f["storage_path"])
            except Exception:
                continue  # a file that cannot be read is simply not on the map
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        stats = await asyncio.to_thread(_run_builder, src, out)
        from engine import iso
        await db.projects.update_one({"id": pid}, {"$set": {"graph": {**stats, "built_at": iso(), "error": None}}})
    except Exception as e:
        log.exception("graph build failed")
        await db.projects.update_one({"id": pid}, {"$set": {"graph.error": str(e)[:300]}})
    finally:
        _building.discard(pid)


async def tick(db):
    """Called from the orchestrator's pass: rebuild the graph of projects whose files changed. No model is involved."""
    async for p in db.projects.find({"graph_dirty": True}, {"_id": 0, "id": 1}).limit(3):
        if p["id"] not in _building:
            asyncio.create_task(refresh(db, p["id"]))


def render_map(data, visible, query):
    """(map text, [paths most related to the query]) for the files an agent may see. `visible` is a set of paths or None."""
    files, uses = {}, {}
    file_of = {n["id"]: n["file"] for n in data["nodes"]}
    for n in data["nodes"]:
        if n["file"] and (visible is None or n["file"] in visible):
            files.setdefault(n["file"], [])
            if not n["is_file"] and not n["label"].startswith("."):  # methods are implied by their class
                files[n["file"]].append(n["label"])
    for e in data["edges"]:
        a, b = file_of.get(e["s"]), file_of.get(e["t"])
        if a and b and a != b and a in files and b in files and e["rel"] in ("imports", "imports_from", "calls"):
            uses.setdefault(a, set()).add(b)
    if not files:
        return "", []
    words = {w for w in re.findall(r"[a-z0-9_]{3,}", (query or "").lower())}
    score = {f: sum(w in (f + " " + " ".join(labels)).lower() for w in words) for f, labels in files.items()}
    ranked = [f for f in sorted(files, key=lambda f: (-score[f], f)) if score[f] > 0]
    related = ranked[:RELATED - 1]
    for f in list(related):  # what the best matches depend on is usually needed too
        related += [u for u in sorted(uses.get(f, ())) if u not in related]
    related = related[:RELATED]
    lines = []
    for f in sorted(files)[:MAP_FILES]:
        labels = files[f][:MAP_SYMBOLS]
        more = f" (+{len(files[f]) - MAP_SYMBOLS} more)" if len(files[f]) > MAP_SYMBOLS else ""
        dep = f" -> uses {', '.join(sorted(uses[f])[:4])}" if uses.get(f) else ""
        lines.append(f"- {f}: {', '.join(labels) or 'no named symbols'}{more}{dep}")
    hidden = f"\n(+{len(files) - MAP_FILES} more files not listed)" if len(files) > MAP_FILES else ""
    text = ("PROJECT MAP (every code and document file with what it defines and what it uses; built automatically, always current):\n"
            + "\n".join(lines))[:MAP_CHARS] + hidden
    return text, related


def project_map(pid, visible, query):
    data = load(pid)
    return render_map(data, visible, query) if data and data.get("nodes") else ("", [])
