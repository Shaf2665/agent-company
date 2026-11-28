import re
import json
from typing import Optional, List

import httpx
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import Response, FileResponse
from pydantic import BaseModel

import engine
import graph
import memory
import storage
from engine import iso, uid, activity, post_message
from catalog import PROVIDER_PRESETS, RESOURCE_KINDS, ROLES

router = APIRouter(prefix="/api")
P = {"_id": 0}
RP = {"_id": 0, "embedding": 0}  # resources: embeddings are internal to memory.py and never leave the API
MAX_UPLOAD = 25 * 1024 * 1024
SYNC_MEMORIES, SYNC_CHARS = 50, 300  # what a CLI push may carry: memory is uncapped, instruction files must not be
SHAREABLE = {"enabled": {"$ne": False}, "$or": [{"kind": {"$in": ["skill", "plugin", "mcp"]}}, {"kind": "memory", "pinned": True}]}


def db():
    return engine.db


# ---------- shared memory / skills / plugins / MCP ----------
class ResourceIn(BaseModel):
    kind: str
    name: str
    content: str = ""
    project_id: Optional[str] = None
    config: dict = {}
    enabled: bool = True


class ResourcePatch(BaseModel):
    name: Optional[str] = None
    content: Optional[str] = None
    config: Optional[dict] = None
    enabled: Optional[bool] = None
    project_id: Optional[str] = None
    pinned: Optional[bool] = None


@router.get("/resources")
async def list_resources(kind: Optional[str] = None, project_id: Optional[str] = None):
    q = {}
    if project_id:
        q["$or"] = [{"project_id": None}, {"project_id": project_id}]
    if kind:
        return await db().resources.find({**q, "kind": kind}, RP).sort("updated_at", -1).to_list(500)
    # memory is uncapped (browse and search it through /memory), so it must never crowd out skills, plugins and MCP servers
    rest = await db().resources.find({**q, "kind": {"$nin": list(memory.KINDS)}}, RP).sort("updated_at", -1).to_list(1000)  # personal facts: /memory only
    mem = await db().resources.find({**q, "kind": "memory"}, RP).sort("updated_at", -1).to_list(200)
    return sorted(rest + mem, key=lambda r: r.get("updated_at") or "", reverse=True)


@router.post("/resources")
async def create_resource(r: ResourceIn):
    if r.kind not in RESOURCE_KINDS:
        raise HTTPException(400, "Unknown resource kind")
    doc = {"id": uid(), **r.model_dump(), "created_by": "Owner", "version": 1, "created_at": iso(), "updated_at": iso()}
    if r.kind == "personal":
        doc["project_id"] = None  # facts about the owner are never scoped to, or shared with, a project
    if r.kind in memory.KINDS:
        doc.update(pinned=r.kind == "memory", mtype="fact")  # what the owner writes is pinned: always in prompts, synced to CLIs
    await db().resources.insert_one(doc)
    doc.pop("_id", None)
    if r.kind in memory.KINDS:
        await memory.embed_doc(db(), doc["id"])
    await activity("shared", "Owner added a personal fact for the CEO" if r.kind == "personal"
                   else f"Owner added {r.kind} \"{r.name}\" — now available to every agent", None, doc["project_id"])
    return doc


@router.patch("/resources/{rid}")
async def patch_resource(rid: str, body: ResourcePatch):
    upd = {k: v for k, v in body.model_dump(exclude_unset=True).items()}
    await db().resources.update_one({"id": rid}, {"$set": {**upd, "updated_at": iso()}, "$inc": {"version": 1}})
    if "content" in upd:
        await memory.embed_doc(db(), rid)
    memory.invalidate()
    return await db().resources.find_one({"id": rid}, RP)


@router.delete("/resources/{rid}")
async def delete_resource(rid: str):
    await db().resources.delete_one({"id": rid})
    memory.invalidate()
    return {"ok": True}


# ---------- memory: uncapped, searchable ----------
@router.get("/memory")
async def list_memory(q: str = "", project_id: Optional[str] = None, kind: str = "memory", skip: int = Query(0, ge=0),
                      limit: int = Query(50, ge=1, le=200)):
    """Search by meaning and keyword when q is given, otherwise a newest-first page."""
    if kind not in memory.KINDS:
        raise HTTPException(400, "Unknown memory kind")
    scope = {"kind": kind}
    if project_id and kind == "memory":
        scope["project_id"] = {"$in": [None, project_id]}
    semantic = not memory._model_failed
    if q.strip():
        items, semantic = await memory.search(db(), q, kind, [None, project_id] if project_id and kind == "memory" else None, limit)
    else:
        items = await db().resources.find(scope, RP).sort("updated_at", -1).skip(skip).limit(limit).to_list(limit)
    return {"items": items, "total": await db().resources.count_documents(scope), "semantic": semantic, "synced_cap": SYNC_MEMORIES,
            "pinned_total": await db().resources.count_documents({"kind": "memory", "project_id": None, "pinned": True, "enabled": {"$ne": False}})}


class PersonalIn(BaseModel):
    text: str
    save: bool = False


@router.post("/memory/personal")
async def personal_memory(body: PersonalIn):
    """Facts about the owner, for the CEO only. Paste a reply from ChatGPT or Claude: save=false previews the parsed facts."""
    items = memory.parse_facts(body.text[:200000])
    added = 0
    if body.save:
        for fact in items:
            added += 1 if await memory.add(db(), "personal", fact, None, "Owner") else 0
        if added:
            await activity("shared", f"Owner added {added} personal fact(s) for the CEO")
    return {"items": items, "added": added}


def shareable(res):
    """What may leave the app in a bundle or CLI push: skills, plugins, MCP servers and the newest pinned memories, trimmed.
    Personal facts and unpinned memories never do."""
    mem = sorted((r for r in res if r["kind"] == "memory" and r.get("pinned")), key=lambda r: r.get("updated_at") or "", reverse=True)
    return [r for r in res if r["kind"] in ("skill", "plugin", "mcp")] + [{**m, "content": m["content"][:SYNC_CHARS]} for m in mem[:SYNC_MEMORIES]]


def bundle_query(project_id=None):
    scope = {"$or": [{"project_id": None}, {"project_id": project_id}]} if project_id else {"project_id": None}
    return {"$and": [scope, SHAREABLE]}


def bundle_files(res):
    """Builds portable config files (AGENTS.md / CLAUDE.md / .mcp.json) so every CLI agent loads the same context."""
    res = shareable(res)
    mcp = {}
    for r in res:
        if r["kind"] == "mcp" and r.get("enabled", True):
            c = r.get("config") or {}
            if c.get("url"):
                mcp[r["name"]] = {"type": c.get("transport", "http"), "url": c["url"], **({"headers": c["headers"]} if c.get("headers") else {})}
            elif c.get("command"):
                mcp[r["name"]] = {"command": c["command"], "args": c.get("args", []), "env": c.get("env", {})}
    md = ["# Shared team context (managed by AgentOS — edit in the dashboard)", ""]
    for kind, title in [("memory", "Project memory"), ("skill", "Skills"), ("plugin", "Plugins")]:
        items = [r for r in res if r["kind"] == kind and r.get("enabled", True)]
        if items:
            md.append(f"## {title}")
            md += [f"### {r['name']}\n{r['content']}" if kind != "memory" else f"- {r['content']}" for r in items]
            md.append("")
    if mcp:
        md.append("## MCP servers\n" + "\n".join(f"- {k}" for k in mcp))
    text = "\n".join(md)
    return {"AGENTS.md": text, "CLAUDE.md": text, "GEMINI.md": text, ".mcp.json": json.dumps({"mcpServers": mcp}, indent=2),
            ".cursor/mcp.json": json.dumps({"mcpServers": mcp}, indent=2)}


@router.get("/resources/bundle")
async def resource_bundle(project_id: Optional[str] = None):
    return bundle_files(await db().resources.find(bundle_query(project_id), RP).to_list(5000))


SOURCE_LABEL = {"claude_code": "Claude Code", "codex": "Codex", "cursor": "Cursor", "antigravity": "Gemini/Antigravity",
                "opencode": "OpenCode", "hermes": "Hermes Agent", "openclaw": "OpenClaw", "import": "uploaded file"}


async def upsert_items(items, origin):
    """Merges imported memory/skills/plugins/MCP into the company-wide Shared Brain. Dedupes by kind+name (memory by text)."""
    added = updated = 0
    for it in items[:600]:
        kind = it.get("kind")
        if kind not in RESOURCE_KINDS or kind == "personal" or not (it.get("name") or it.get("content")):  # personal facts are never imported from a machine
            continue
        content = (it.get("content") or "")[:8000]
        q = {"kind": kind, "project_id": None}
        q.update({"content": content} if kind == "memory" else {"name": {"$regex": f"^{re.escape(it['name'][:120])}$", "$options": "i"}})
        cur = await db().resources.find_one(q, RP)
        if cur:
            if kind != "memory" and (cur.get("content") != content or cur.get("config") != (it.get("config") or {})):
                await db().resources.update_one({"id": cur["id"]}, {"$set": {"content": content, "config": it.get("config") or {}, "updated_at": iso()},
                                                                   "$inc": {"version": 1}})
                updated += 1
            continue
        src = it.get("source", "import")
        await db().resources.insert_one({"id": uid(), "kind": kind, "project_id": None, "name": it.get("name", content[:60])[:120],
                                         "content": content, "config": it.get("config") or {}, "enabled": True, "source": src,
                                         **({"pinned": True, "mtype": "fact"} if kind == "memory" else {}),
                                         "created_by": f"Imported from {SOURCE_LABEL.get(src, src)}{f' ({origin})' if origin else ''}",
                                         "version": 1, "created_at": iso(), "updated_at": iso()})
        added += 1
    if added:
        await memory.backfill(db())  # embeddings for the new memories
    return added, updated


async def export_bundle():
    res = shareable(await db().resources.find({"$and": [{"project_id": None, "enabled": {"$ne": False}}, SHAREABLE]}, RP).to_list(5000))
    pick = lambda k: [{"name": r["name"], "content": r["content"], "source": r.get("source")} for r in res if r["kind"] == k]  # noqa: E731
    return {"memory": pick("memory"), "skills": pick("skill"), "plugins": pick("plugin"),
            "mcp": {r["name"]: r.get("config") or {} for r in res if r["kind"] == "mcp"}}


class ConnTok(BaseModel):
    token: str
    items: list = []
    written: list = []
    propagate: bool = False
    preview: bool = False
    snapshot: str = ""
    changes: dict = {}
    files: list = []
    restored: int = 0


async def _conn(token):
    c = await db().connectors.find_one({"token": token}, P)
    if not c:
        raise HTTPException(401, "Invalid connector token")
    return c


@router.post("/connector/import")
async def connector_import(body: ConnTok):
    c = await _conn(body.token)
    added, updated = await upsert_items(body.items, c.get("machine") or c["name"])
    srcs = sorted({SOURCE_LABEL.get(i.get("source"), i.get("source")) for i in body.items if i.get("source")})
    await db().connectors.update_one({"id": c["id"]}, {"$set": {"import_requested": False,
                                                               "last_import": {"at": iso(), "found": len(body.items), "added": added, "updated": updated, "sources": srcs}}})
    if added or updated:
        live = "Live sync: " if body.propagate else ""
        await activity("shared", f"{live}Imported {added} new / {updated} updated item(s) into the Shared Brain from {', '.join(srcs)} on {c.get('machine') or c['name']}")
        if body.propagate:
            await db().connectors.update_many({"id": {"$ne": c["id"]}}, {"$set": {"export_requested": True}})
    return {"added": added, "updated": updated}


@router.post("/connector/export")
async def connector_export(body: ConnTok):
    c = await _conn(body.token)
    if not body.preview:
        await db().connectors.update_one({"id": c["id"]}, {"$set": {"export_requested": False}})
    return {"bundle": await export_bundle()}


@router.post("/connector/preview")
async def connector_preview(body: ConnTok):
    c = await _conn(body.token)
    await db().connectors.update_one({"id": c["id"]}, {"$set": {"preview_requested": False, "last_preview": {
        "at": iso(), "written": body.written, "changes": body.changes, "files": body.files[:200]}}})
    return {"ok": True}


@router.post("/connector/undone")
async def connector_undone(body: ConnTok):
    c = await _conn(body.token)
    await db().connectors.update_one({"id": c["id"]}, {"$set": {"undo_requested": False, "last_undo": {"at": iso(), "snapshot": body.snapshot, "restored": body.restored}},
                                                       "$unset": {"last_export.snapshot": ""}})
    await activity("shared", f"Undid the last Shared Brain push on {c.get('machine') or c['name']} — restored {body.restored} file(s)" if body.snapshot
                   else f"Nothing to undo on {c.get('machine') or c['name']}")
    return {"ok": True}


@router.post("/connector/exported")
async def connector_exported(body: ConnTok):
    c = await _conn(body.token)
    await db().connectors.update_one({"id": c["id"]}, {"$set": {"last_export": {"at": iso(), "written": body.written, "snapshot": body.snapshot,
                                                                             "changes": body.changes}}})
    await activity("shared", f"Shared Brain pushed to {', '.join(body.written) or 'no CLIs'} on {c.get('machine') or c['name']}")
    return {"ok": True}


class SyncIn(BaseModel):
    pull: bool = False
    push: bool = False
    preview: bool = False
    undo: bool = False
    connector_id: Optional[str] = None


@router.post("/brain/sync")
async def brain_sync(body: SyncIn):
    q = {"id": body.connector_id} if body.connector_id else {}
    upd = {}
    if body.pull:
        upd["import_requested"] = True
    if body.push:
        upd["export_requested"] = True
    if body.preview:
        upd["preview_requested"] = True
        upd["last_preview"] = None
    if body.undo:
        upd["undo_requested"] = True
    r = await db().connectors.update_many(q, {"$set": upd})
    return {"connectors": r.matched_count}


@router.get("/brain/sync-status")
async def brain_sync_status():
    cs = await db().connectors.find({}, {"_id": 0, "token": 0}).to_list(100)
    for c in cs:
        c["online"] = bool(c.get("last_seen") and (engine.now() - engine.parse(c["last_seen"])).total_seconds() < engine.CONNECTOR_ONLINE_SECS)
    counts = {k: await db().resources.count_documents({"kind": k, "project_id": None}) for k in RESOURCE_KINDS}
    return {"connectors": cs, "counts": counts}


@router.post("/resources/import-files")
async def import_files(files: List[UploadFile] = File(...)):
    from connector_agent import parse_named_file
    items = []
    for f in files[:30]:
        text = (await f.read())[:2_000_000].decode("utf-8", "ignore")
        items += parse_named_file(f.filename or "file", text)
    added, updated = await upsert_items(items, "")
    await activity("shared", f"Owner imported {added} new / {updated} updated item(s) from {len(files)} config file(s)")
    return {"found": len(items), "added": added, "updated": updated}


# ---------- files & folders ----------
class FolderIn(BaseModel):
    path: str
    agent_ids: List[str] = []


@router.get("/projects/{pid}/files")
async def list_files(pid: str):
    p = await db().projects.find_one({"id": pid}, {"_id": 0, "folders": 1})
    if p is None:
        raise HTTPException(404, "Project not found")
    files = await db().files.find({"project_id": pid, "is_deleted": False}, {"_id": 0, "text_preview": 0}).sort("folder", 1).to_list(1000)
    return {"folders": p.get("folders", []), "files": files}


@router.post("/projects/{pid}/folders")
async def upsert_folder(pid: str, body: FolderIn):
    path = storage.norm_folder(body.path)
    p = await db().projects.find_one({"id": pid}, {"_id": 0, "folders": 1}) or {}
    folders = [f for f in p.get("folders", []) if f["path"] != path] + [{"path": path, "agent_ids": body.agent_ids}]
    await db().projects.update_one({"id": pid}, {"$set": {"folders": sorted(folders, key=lambda f: f["path"])}})
    names = [a["name"] for a in await db().agents.find({"id": {"$in": body.agent_ids}}, {"_id": 0, "name": 1}).to_list(50)]
    await activity("files", f"Folder {path} {'assigned to ' + ', '.join(names) if names else 'shared with everyone'}", None, pid)
    return {"ok": True}


@router.delete("/projects/{pid}/folders")
async def remove_folder(pid: str, path: str):
    await db().projects.update_one({"id": pid}, {"$pull": {"folders": {"path": storage.norm_folder(path)}}})
    return {"ok": True}


@router.post("/projects/{pid}/files")
async def upload_file(pid: str, file: UploadFile = File(...), folder: str = Form("/"), message: str = Form("")):
    if not await db().projects.find_one({"id": pid}, {"_id": 1}):
        raise HTTPException(404, "Project not found")
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Files up to 25 MB are supported")
    name = re.sub(r"[/\\]", "_", file.filename or "file")
    fid, ver = await storage.save_file(db(), pid, folder, name, data, file.content_type or "application/octet-stream",
                                       "Owner", message or None, uid, iso)
    await activity("files", f"Owner uploaded {storage.norm_folder(folder).rstrip('/')}/{name} (v{ver})", None, pid)
    return await db().files.find_one({"id": fid}, {"_id": 0, "text_preview": 0})


async def file_bytes(fid, version=None):
    f = await db().files.find_one({"id": fid, "is_deleted": False}, P)
    if not f:
        raise HTTPException(404, "File not found")
    path = f["storage_path"]
    if version:
        v = next((x for x in f["versions"] if x["version"] == version), None)
        if not v:
            raise HTTPException(404, "Version not found")
        path = v["storage_path"]
    data, _ = await storage.get_object(path)
    return f, data


@router.get("/files/{fid}/download")
async def download_file(fid: str, version: Optional[int] = None):
    f, data = await file_bytes(fid, version)
    return Response(content=data, media_type=f["content_type"], headers={"Content-Disposition": f'inline; filename="{f["name"]}"',
                                                                       "Content-Security-Policy": "sandbox"})  # an HTML file opened here can't act as the dashboard


@router.delete("/files/{fid}")
async def delete_file(fid: str):
    f = await db().files.find_one({"id": fid}, P)
    if f:
        await db().files.update_one({"id": fid}, {"$set": {"is_deleted": True, "deleted_at": iso()}})
        await db().commits.insert_one({"id": uid(), "project_id": f["project_id"], "sha": uid()[:7], "author": "Owner",
                                       "message": f"Delete {f['folder'].rstrip('/')}/{f['name']}",
                                       "files": [{"path": f"{f['folder'].rstrip('/')}/{f['name']}", "version": f["version"], "change": "deleted"}],
                                       "created_at": iso()})
        await db().projects.update_one({"id": f["project_id"]}, {"$set": {"graph_dirty": True}})
    return {"ok": True}


# ---------- project map (knowledge graph) ----------
@router.get("/projects/{pid}/graph")
async def project_graph(pid: str):
    """What the map knows: counts, and each file with what it defines. The same text agents get is in `preview`."""
    p = await db().projects.find_one({"id": pid}, {"_id": 0, "graph": 1, "graph_dirty": 1})
    if p is None:
        raise HTTPException(404, "Project not found")
    data = graph.load(pid) or {"nodes": []}
    files = {}
    for n in data["nodes"]:
        if n["file"]:
            files.setdefault(n["file"], [])
            if not n["is_file"]:
                files[n["file"]].append(n["label"])
    text, _ = graph.render_map(data, None, "") if data["nodes"] else ("", [])
    return {"stats": p.get("graph"), "pending": bool(p.get("graph_dirty")), "files": [{"path": k, "symbols": v[:40]} for k, v in sorted(files.items())],
            "preview": text, "has_view": (graph.root(pid) / "out" / "graph.html").exists()}


@router.get("/projects/{pid}/graph/view")
async def project_graph_view(pid: str):
    html = graph.root(pid) / "out" / "graph.html"
    if not html.exists():
        raise HTTPException(404, "No graph has been built for this project yet")
    return FileResponse(html, media_type="text/html")


@router.post("/projects/{pid}/graph/rebuild")
async def project_graph_rebuild(pid: str):
    r = await db().projects.update_one({"id": pid}, {"$set": {"graph_dirty": True}})
    if not r.matched_count:
        raise HTTPException(404, "Project not found")
    return {"ok": True}


@router.get("/projects/{pid}/commits")
async def list_commits(pid: str, limit: int = Query(100, le=500)):
    return await db().commits.find({"project_id": pid}, P).sort("created_at", -1).limit(limit).to_list(limit)


# ---------- custom AI providers ----------
class ProviderIn(BaseModel):
    name: str
    preset: str = "custom"
    base_url: str
    api_key: str = ""
    models: List[str] = []


def mask(p):
    k = p.get("api_key") or ""
    return {**{x: y for x, y in p.items() if x != "api_key"}, "has_key": bool(k), "key_hint": f"…{k[-4:]}" if len(k) > 8 else ""}


@router.get("/providers/presets")
async def provider_presets():
    return PROVIDER_PRESETS


@router.get("/providers")
async def list_providers():
    return [mask(p) for p in await db().providers.find({}, P).sort("created_at", 1).to_list(100)]


async def discover(base_url, api_key):
    async with httpx.AsyncClient(timeout=20) as h:
        r = await h.get(base_url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {api_key}"} if api_key else {})
    if r.status_code != 200:
        raise HTTPException(400, f"Provider returned {r.status_code}: {r.text[:160]}")
    data = r.json()
    items = data.get("data", data if isinstance(data, list) else [])
    return sorted({(m.get("id") or m.get("name", "")).replace("models/", "") for m in items if isinstance(m, dict)} - {""})


@router.post("/providers")
async def create_provider(body: ProviderIn):
    models = body.models
    if not models:
        try:
            models = await discover(body.base_url, body.api_key)
        except HTTPException:
            models = []
    doc = {"id": uid(), **body.model_dump(), "models": models[:400], "created_at": iso()}
    await db().providers.insert_one(doc)
    await activity("provider", f"Added AI provider {body.name} with {len(models)} models")
    return mask(doc)


@router.post("/providers/{pv}/discover")
async def refresh_models(pv: str):
    p = await db().providers.find_one({"id": pv}, P)
    if not p:
        raise HTTPException(404, "Provider not found")
    models = await discover(p["base_url"], p.get("api_key", ""))
    await db().providers.update_one({"id": pv}, {"$set": {"models": models[:400]}})
    return {"models": models[:400]}


@router.post("/providers/{pv}/test")
async def test_provider(pv: str, model: Optional[str] = None):
    try:
        out = await engine.provider_complete(pv, model, "You are a test.", "Reply with the single word: OK")
        return {"ok": True, "reply": out[:100]}
    except Exception as e:
        return {"ok": False, "reply": str(e)[:200]}


@router.delete("/providers/{pv}")
async def delete_provider(pv: str):
    await db().agents.update_many({"provider_id": pv}, {"$set": {"provider_id": None, "model": "claude-sonnet-5-5"}})
    await db().providers.delete_one({"id": pv})
    return {"ok": True}


# ---------- AI CEO ----------
class CeoIn(BaseModel):
    agent_id: Optional[str] = None


@router.post("/ceo")
async def set_ceo(body: CeoIn):
    a = await db().agents.find_one({"id": body.agent_id}, P) if body.agent_id else None
    await db().workspace.update_one({"id": "main"}, {"$set": {"ceo_id": a["id"] if a else None}})
    general = await db().channels.find_one({"name": "general", "kind": "channel"}, P)
    text = f"{a['name']} has been appointed CEO. They now plan stages, delegate work and resolve escalations before they reach the owner." if a else "The CEO role is now vacant. The PM plans work again."
    await post_message(general["id"] if general else None, "system", None, text)
    await activity("ceo", text, a["id"] if a else None)
    return {"ok": True}


@router.post("/ceo/report")
async def ceo_report():
    c = await engine.ceo()
    if not c:
        raise HTTPException(400, "Appoint a CEO first")
    projects = await db().projects.find({}, {"_id": 0, "docs": 0}).to_list(50)
    lines = []
    for p in projects:
        ts = await db().tasks.find({"project_id": p["id"]}, {"_id": 0, "status": 1}).to_list(500)
        done = len([t for t in ts if t["status"] == "done"])
        lines.append(f"- {p['name']}: stage {p['stage_index'] + 1}, {done}/{len(ts)} tasks done, status {p['status']}")
    team = "\n".join(f"- {a['name']} ({ROLES[a['role']]['label']}): {a['status']}, {a['quota_used']}/{a['quota_limit']} tokens, {a['stats'].get('tasks_done', 0)} done"
                     for a in await db().agents.find({}, P).to_list(50))
    pending = await db().approvals.count_documents({"status": "pending"})
    prompt = (f"Write a crisp executive status report for the owner.\nPROJECTS:\n{chr(10).join(lines)}\nTEAM:\n{team}\n"
              f"Pending owner approvals: {pending}\nInclude: highlights, risks, staffing/quota recommendations, and 3 next actions. Under 250 words.")
    system = await engine.system_for(c)
    out = await engine.agent_complete(c, system, prompt)
    await engine.record_usage(c, engine.est_tokens(system, prompt, out), c.get("model"), "ceo")
    general = await db().channels.find_one({"name": "general", "kind": "channel"}, P)
    msg = await post_message(general["id"] if general else None, "agent", c["id"], f"**CEO status report**\n\n{out}")
    return {"report": out, "message": msg}
