import re
import json
from typing import Optional, List

import httpx
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import Response
from pydantic import BaseModel

import engine
import storage
from engine import iso, uid, activity, post_message
from catalog import PROVIDER_PRESETS, RESOURCE_KINDS, ROLES

router = APIRouter(prefix="/api")
P = {"_id": 0}
MAX_UPLOAD = 25 * 1024 * 1024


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


@router.get("/resources")
async def list_resources(kind: Optional[str] = None, project_id: Optional[str] = None):
    q = {}
    if kind:
        q["kind"] = kind
    if project_id:
        q["$or"] = [{"project_id": None}, {"project_id": project_id}]
    return await db().resources.find(q, P).sort("updated_at", -1).to_list(500)


@router.post("/resources")
async def create_resource(r: ResourceIn):
    if r.kind not in RESOURCE_KINDS:
        raise HTTPException(400, "Unknown resource kind")
    doc = {"id": uid(), **r.model_dump(), "created_by": "Owner", "version": 1, "created_at": iso(), "updated_at": iso()}
    await db().resources.insert_one(doc)
    doc.pop("_id", None)
    await activity("shared", f"Owner added {r.kind} \"{r.name}\" — now available to every agent", None, r.project_id)
    return doc


@router.patch("/resources/{rid}")
async def patch_resource(rid: str, body: ResourcePatch):
    upd = {k: v for k, v in body.model_dump(exclude_unset=True).items()}
    await db().resources.update_one({"id": rid}, {"$set": {**upd, "updated_at": iso()}, "$inc": {"version": 1}})
    return await db().resources.find_one({"id": rid}, P)


@router.delete("/resources/{rid}")
async def delete_resource(rid: str):
    await db().resources.delete_one({"id": rid})
    return {"ok": True}


def bundle_files(res):
    """Builds portable config files (AGENTS.md / CLAUDE.md / .mcp.json) so every CLI agent loads the same context."""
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
    q = {"$or": [{"project_id": None}, {"project_id": project_id}]} if project_id else {"project_id": None}
    return bundle_files(await db().resources.find(q, P).to_list(500))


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
    return Response(content=data, media_type=f["content_type"], headers={"Content-Disposition": f'inline; filename="{f["name"]}"'})


@router.delete("/files/{fid}")
async def delete_file(fid: str):
    f = await db().files.find_one({"id": fid}, P)
    if f:
        await db().files.update_one({"id": fid}, {"$set": {"is_deleted": True, "deleted_at": iso()}})
        await db().commits.insert_one({"id": uid(), "project_id": f["project_id"], "sha": uid()[:7], "author": "Owner",
                                       "message": f"Delete {f['folder'].rstrip('/')}/{f['name']}",
                                       "files": [{"path": f"{f['folder'].rstrip('/')}/{f['name']}", "version": f["version"], "change": "deleted"}],
                                       "created_at": iso()})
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
