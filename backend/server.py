import asyncio
import json
import re
import os
import logging
import secrets as pysecrets
from contextlib import suppress
from datetime import timedelta
from pathlib import Path
from typing import List, Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, APIRouter, HTTPException, Query, UploadFile, File, Form
from fastapi.responses import StreamingResponse, PlainTextResponse, Response
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel
from pymongo import ASCENDING, DESCENDING, IndexModel

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

import auth  # noqa: E402
import signin  # noqa: E402
import engine  # noqa: E402
import cli  # noqa: E402
import memory  # noqa: E402
import loop  # noqa: E402
import github  # noqa: E402
import workspace  # noqa: E402
import storage as store  # noqa: E402
from engine import iso, uid, now, parse, activity, post_message, project_channel  # noqa: E402
from catalog import MODELS, VENDORS, ROLES, SDLC, ADLC, CLI_DEFAULT_MODELS, stages_for  # noqa: E402

client = AsyncIOMotorClient(os.environ['MONGO_URL'])
db = client[os.environ['DB_NAME']]
engine.init(db)

INDEXES = {
    "agents": [IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "projects": [IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "tasks": [IndexModel([("id", ASCENDING)], name="id", unique=True),
              IndexModel([("project_id", ASCENDING), ("status", ASCENDING)], name="proj_status"),
              IndexModel([("assignee_id", ASCENDING)], name="assignee")],
    "channels": [IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "messages": [IndexModel([("channel_id", ASCENDING), ("created_at", DESCENDING)], name="ch_time")],
    "approvals": [IndexModel([("id", ASCENDING)], name="id", unique=True), IndexModel([("status", ASCENDING)], name="status")],
    "activity": [IndexModel([("created_at", DESCENDING)], name="time")],
    "usage_events": [IndexModel([("agent_id", ASCENDING), ("day", ASCENDING)], name="agent_day")],
    "connectors": [IndexModel([("token", ASCENDING)], name="token", unique=True)],
    "connector_jobs": [IndexModel([("connector_id", ASCENDING), ("status", ASCENDING)], name="conn_status")],
    "resources": [IndexModel([("id", ASCENDING)], name="id", unique=True), IndexModel([("project_id", ASCENDING), ("kind", ASCENDING)], name="proj_kind"),
                  IndexModel([("content", "text"), ("name", "text")], name="text")],
    "files": [IndexModel([("id", ASCENDING)], name="id", unique=True), IndexModel([("project_id", ASCENDING), ("folder", ASCENDING)], name="proj_folder")],
    "commits": [IndexModel([("project_id", ASCENDING), ("created_at", DESCENDING)], name="proj_time")],
    "providers": [IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "cli_usage": [IndexModel([("vendor", ASCENDING), ("account", ASCENDING), ("pool", ASCENDING)], name="pool", unique=True)],
    "requirements": [IndexModel([("id", ASCENDING)], name="id", unique=True), IndexModel([("project_id", ASCENDING), ("status", ASCENDING)], name="proj_status")],
}


async def ensure_indexes():
    for col, models in INDEXES.items():
        for m in models:
            try:
                await db[col].create_indexes([m])
            except Exception as exc:
                logging.getLogger(__name__).error("index %s: %s", col, exc)


AUTH = auth.shared()  # the owner's password for remote access (agentos remote on)
app = FastAPI(**auth.docs_kwargs(AUTH))
api = APIRouter(prefix="/api")
P = {"_id": 0}


# ---------- models ----------
class AgentIn(BaseModel):
    name: str
    vendor: str
    role: str
    plan: str
    model: Optional[str] = None
    runtime: str = "builtin"
    connector_id: Optional[str] = None
    provider_id: Optional[str] = None
    quota_limit: Optional[int] = None
    window_hours: Optional[int] = None


class AgentPatch(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    plan: Optional[str] = None
    model: Optional[str] = None
    runtime: Optional[str] = None
    connector_id: Optional[str] = None
    provider_id: Optional[str] = None
    quota_limit: Optional[int] = None
    window_hours: Optional[int] = None
    enabled: Optional[bool] = None


class ProjectIn(BaseModel):
    name: str
    description: str
    lifecycle: str = "sdlc"
    repo_url: Optional[str] = ""
    autopilot: bool = True
    mode: Optional[str] = None  # "requirements" = CEO -> project manager -> team loop; omitted = the staged flow
    pm_id: Optional[str] = None
    team_ids: Optional[List[str]] = None


class ProjectPatch(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    repo_url: Optional[str] = None
    autopilot: Optional[bool] = None
    auto_pr: Optional[bool] = None
    preview_url: Optional[str] = None
    mode: Optional[str] = None  # only "requirements": a staged project can be switched, never back
    pm_id: Optional[str] = None
    team_ids: Optional[List[str]] = None


class RequirementIn(BaseModel):
    project_id: str
    title: str
    brief: str = ""


class TaskIn(BaseModel):
    project_id: str
    title: str
    description: str = ""
    role: str = "developer"
    priority: int = 2


class TaskPatch(BaseModel):
    status: Optional[str] = None
    assignee_id: Optional[str] = None
    priority: Optional[int] = None
    note: Optional[str] = None


class OnboardIn(BaseModel):
    company_name: str
    agents: List[AgentIn]
    project: Optional[ProjectIn] = None
    ceo: bool = False  # the first agent becomes CEO and must run on a subscription CLI installed on this machine


class SendIn(BaseModel):
    text: str


class ChannelIn(BaseModel):
    name: str


class DecideIn(BaseModel):
    decision: str
    note: str = ""
    confirm_flags: bool = False


class ConnectorIn(BaseModel):
    name: str


class HeartbeatIn(BaseModel):
    token: str
    machine: str = ""
    clis: list = []
    watching: bool = False


class PollIn(BaseModel):
    token: str


class ResultIn(BaseModel):
    token: str
    job_id: str
    output: str
    ok: bool = True
    limit_hit: bool = False


# ---------- meta & workspace ----------
@api.get("/")
async def root():
    return {"message": "AgentOS API"}


@api.get("/meta")
async def meta():
    return {"models": MODELS, "vendors": VENDORS, "roles": ROLES, "sdlc": SDLC, "adlc": ADLC, "cli_models": CLI_DEFAULT_MODELS}


@api.get("/workspace")
async def workspace():
    ws = await db.workspace.find_one({"id": "main"}, P)
    return ws or {"id": "main", "onboarded": False}


class ResetIn(BaseModel):
    confirm: str


@api.post("/workspace/reset")
async def reset_workspace(body: ResetIn):
    if body.confirm != "RESET":
        raise HTTPException(400, "Type RESET to confirm")
    for c in ["workspace", "agents", "projects", "tasks", "channels", "messages", "approvals", "activity",
              "usage_events", "connectors", "connector_jobs", "resources", "files", "commits", "providers", "cli_usage", "requirements", "evals"]:
        await db[c].delete_many({})
    memory.invalidate()
    engine.running.clear()
    return {"ok": True}


def token_plan(v, plan):
    """Token quota for agents that do not run on the vendor's own CLI. Copilot's plans count requests, so use a plain token estimate."""
    return [300000, 24] if v.get("quota_unit") else plan


async def make_agent(a: AgentIn):
    v = VENDORS.get(a.vendor)
    if not v or a.role not in ROLES:
        raise HTTPException(400, "Unknown vendor or role")
    is_cli = a.runtime == "cli"
    if is_cli and a.vendor not in cli.VENDORS_CLI:
        raise HTTPException(400, f"{v['label']} cannot run as a subscription CLI on this machine yet")
    plan = token_plan(v, v["plans"].get(a.plan) or list(v["plans"].values())[0])
    doc = {"id": uid(), "name": a.name, "vendor": a.vendor, "role": a.role, "plan": a.plan,
           "model": a.model or ("default" if is_cli else v["models"][0]), "runtime": a.runtime, "connector_id": a.connector_id, "provider_id": a.provider_id,
           "quota_limit": a.quota_limit or plan[0], "window_hours": a.window_hours or plan[1], "quota_used": 0,
           "reset_at": iso(now() + timedelta(hours=a.window_hours or plan[1])), "status": "idle", "enabled": True,
           "current_task_id": None, "stats": {"tasks_done": 0, "reviews": 0, "approved": 0, "rework": 0, "tokens": 0, "score": 80},
           "created_at": iso()}
    await db.agents.insert_one(doc)
    await db.channels.insert_one({"id": uid(), "name": a.name, "kind": "dm", "agent_id": doc["id"], "created_at": iso()})
    if is_cli:  # quota comes from the subscription's shared usage record, not from this agent's plan
        await engine.cli_usage_apply(a.vendor, {}, a.plan)
        return await db.agents.find_one({"id": doc["id"]}, P)
    doc.pop("_id", None)
    return doc


async def default_manager():
    """A project manager that is not the CEO if there is one, else the CEO."""
    ceo = await engine.ceo()
    pms = await db.agents.find({"role": "pm", "enabled": {"$ne": False}}, P).sort("created_at", 1).to_list(50)
    pick = next((a for a in pms if not ceo or a["id"] != ceo["id"]), None) or ceo or (pms[0] if pms else None)
    return pick["id"] if pick else None


async def team_fields(pm_id, team_ids):
    """Manager and team for a requirements project: only real agents, and the manager is always on the team."""
    known = {a["id"] async for a in db.agents.find({}, {"_id": 0, "id": 1})}
    pm = pm_id if pm_id in known else await default_manager()
    team = [x for x in dict.fromkeys(([pm] if pm else []) + list(team_ids or [])) if x in known]
    return {"pm_id": pm, "team_ids": team}


async def make_project(p: ProjectIn):
    loop_mode = p.mode == "requirements"
    doc = {"id": uid(), "name": p.name, "description": p.description, "lifecycle": p.lifecycle, "repo_url": p.repo_url or "",
           "autopilot": p.autopilot, "status": "active", "stage_index": 0, "docs": [], "planning": not loop_mode, "created_at": iso(),
           "mode": "requirements" if loop_mode else "stages", **(await team_fields(p.pm_id, p.team_ids) if loop_mode else {})}
    await db.projects.insert_one(doc)
    slug = re.sub(r"[^a-z0-9]+", "-", p.name.lower()).strip("-")[:30] or "project"
    await db.channels.insert_one({"id": uid(), "name": slug, "kind": "project", "project_id": doc["id"], "created_at": iso()})
    await activity("project", f"Project \"{p.name}\" created ({'requirement loop' if loop_mode else p.lifecycle.upper()})", None, doc["id"])
    if loop_mode:  # the description is the first requirement, already confirmed by whoever created the project
        if p.description.strip():
            first = await loop.create_requirement(doc["id"], p.name, p.description)
            await loop.confirm(first["id"])
    else:
        asyncio.create_task(engine.start_stage(doc["id"], 0))
    doc.pop("_id", None)
    return doc


@api.post("/onboarding")
async def onboarding(body: OnboardIn):
    if body.ceo:
        first = body.agents[0] if body.agents else None
        if not first or first.runtime != "cli" or first.vendor not in cli.VENDORS_CLI:
            raise HTTPException(400, "The CEO must run on a coding-agent CLI installed on this machine")
        found = next((c for c in await asyncio.to_thread(cli.detect) if c["vendor"] == first.vendor), None)
        if not found or not found["installed"]:
            raise HTTPException(400, f"{VENDORS[first.vendor]['label']} was not found on this machine")
    await db.workspace.update_one({"id": "main"}, {"$set": {"id": "main", "company_name": body.company_name, "onboarded": True,
                                                           "created_at": iso()}}, upsert=True)
    if not await db.channels.find_one({"name": "general", "kind": "channel"}):
        await db.channels.insert_one({"id": uid(), "name": "general", "kind": "channel", "created_at": iso()})
    made = [await make_agent(a) for a in body.agents]
    if body.ceo:
        await db.workspace.update_one({"id": "main"}, {"$set": {"ceo_id": made[0]["id"]}})
        await activity("ceo", f"{made[0]['name']} is the CEO, running on {VENDORS[made[0]['vendor']]['label']}", made[0]["id"])
    project = await make_project(body.project) if body.project else None
    await activity("workspace", f"{body.company_name} is open for business with {len(body.agents)} AI employees")
    return {"ok": True, "project": project}


def recommendations(agents, tasks, approvals, projects):
    recs = []
    if approvals:
        recs.append({"kind": "approval", "text": f"{len(approvals)} decision(s) waiting for you", "link": "/approvals"})
    roles = {a["role"] for a in agents}
    for r in ["pm", "developer", "reviewer"]:
        if r not in roles:
            recs.append({"kind": "team", "text": f"Hire a {ROLES[r]['label']} — some work needs this role", "link": "/agents"})
    cool = [a for a in agents if a["status"] == "cooldown"]
    if cool and len(cool) == len(agents):
        recs.append({"kind": "quota", "text": "All agents are cooling down. Work resumes automatically at the next reset", "link": "/usage"})
    for a in agents:
        if a["status"] != "cooldown" and not a.get("quota_soft") and a["quota_used"] / max(1, a["quota_limit"]) > 0.8:
            recs.append({"kind": "quota", "text": f"{a['name']} has used over 80% of its quota", "link": "/usage"})
    for p in projects:
        if not p.get("autopilot") and p["status"] == "active":
            recs.append({"kind": "autopilot", "text": f"Autopilot is paused on \"{p['name']}\"", "link": f"/projects/{p['id']}"})
    blocked = [t for t in tasks if t["status"] == "blocked"]
    if blocked:
        recs.append({"kind": "blocked", "text": f"{len(blocked)} task(s) blocked on your input", "link": "/approvals"})
    if not projects:
        recs.append({"kind": "project", "text": "Start your first project — the team will plan it for you", "link": "/projects"})
    return recs[:6]


@api.get("/overview")
async def overview():
    agents = await db.agents.find({}, P).to_list(200)
    tasks = await db.tasks.find({}, {"_id": 0, "status": 1, "project_id": 1, "id": 1}).to_list(5000)
    approvals = await db.approvals.find({"status": "pending"}, P).to_list(100)
    projects = await db.projects.find({}, {"_id": 0, "docs": 0}).to_list(100)
    by_status = {}
    for t in tasks:
        by_status[t["status"]] = by_status.get(t["status"], 0) + 1
    today = now().strftime("%Y-%m-%d")
    tok = await db.usage_events.aggregate([{"$match": {"day": today}}, {"$group": {"_id": None, "t": {"$sum": "$tokens"}}}]).to_list(1)
    for p in projects:
        pt = [t for t in tasks if t["project_id"] == p["id"]]
        p["task_total"], p["task_done"] = len(pt), len([t for t in pt if t["status"] == "done"])
        p["stage_name"] = stages_for(p)[p["stage_index"]]["name"]
        p["stage_count"] = len(stages_for(p))
    recs = recommendations(agents, tasks, approvals, projects)
    drafts = await db.requirements.count_documents({"status": "draft"})
    if drafts:
        recs.insert(0, {"kind": "approval", "text": f"{drafts} requirement(s) from your CEO are waiting for you to confirm", "link": "/ceo"})
    for r in await db.requirements.find({"status": "active", "waiting": {"$nin": [None, ""]}}, P).to_list(5):
        recs.append({"kind": "blocked", "text": f"\"{r['title']}\" is waiting: {r['waiting']}", "link": f"/projects/{r['project_id']}"})
    return {"agents": agents, "tasks_by_status": by_status, "approvals": approvals, "projects": projects,
            "tokens_today": tok[0]["t"] if tok else 0, "running": len(engine.running),
            "recommendations": recs[:7]}


# ---------- agents ----------
@api.get("/agents")
async def list_agents():
    return await db.agents.find({}, P).sort("created_at", 1).to_list(200)


@api.get("/scores")
async def all_scores(weeks: int = Query(8, ge=2, le=26)):
    """Each agent's review results by week (approval rate and first-pass approvals): the trend behind its score."""
    since = (now() - timedelta(weeks=weeks)).isoformat()
    events = await db.evals.find({"at": {"$gte": since}}, {"_id": 0}).to_list(20000)
    by = {}
    for e in events:
        by.setdefault(e["agent_id"], []).append(e)
    return {a["id"]: engine.weekly_scores(by.get(a["id"], []), weeks=weeks)
            for a in await db.agents.find({}, {"_id": 0, "id": 1}).to_list(200)}


@api.post("/agents")
async def create_agent(a: AgentIn):
    doc = await make_agent(a)
    await activity("hire", f"Hired {a.name} as {ROLES[a.role]['label']} ({VENDORS[a.vendor]['label']} {a.plan})", doc["id"])
    return doc


@api.patch("/agents/{aid}")
async def patch_agent(aid: str, body: AgentPatch):
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    if body.runtime:
        upd["provider_id"] = body.provider_id if body.runtime == "provider" else None
        if body.runtime != "connector":
            upd["connector_id"] = None
    agent = await db.agents.find_one({"id": aid}, P)
    if not agent:
        raise HTTPException(404, "Agent not found")
    to_cli = (body.runtime or agent.get("runtime")) == "cli"
    if to_cli and agent["vendor"] not in cli.VENDORS_CLI:
        raise HTTPException(400, f"{VENDORS[agent['vendor']]['label']} cannot run as a subscription CLI on this machine yet")
    if agent.get("runtime") == "cli" and not to_cli:  # back to a per-agent token quota
        name = upd.get("plan") if upd.get("plan") in VENDORS[agent["vendor"]]["plans"] else list(VENDORS[agent["vendor"]]["plans"])[0]
        limit, hours = token_plan(VENDORS[agent["vendor"]], VENDORS[agent["vendor"]]["plans"][name])
        upd.update(plan=name, quota_limit=limit, window_hours=hours, quota_used=0, quota_unit="tokens", windows=[], quota_soft=False,
                   reset_at=iso(now() + timedelta(hours=hours)))
    if "plan" in upd and "quota_limit" not in upd:
        plan = VENDORS[agent["vendor"]]["plans"].get(upd["plan"])
        if plan:
            upd["quota_limit"], upd["window_hours"] = token_plan(VENDORS[agent["vendor"]], plan)
    if upd:
        await db.agents.update_one({"id": aid}, {"$set": upd})
    if to_cli:
        await engine.cli_usage_apply(agent["vendor"], {}, upd.get("plan"))
    if "model" in upd:
        await activity("config", f"{agent['name']} now uses model {upd['model']}", aid)
    if upd.get("enabled") is False:
        await engine.handoff_tasks(agent)
    return await db.agents.find_one({"id": aid}, P)


@api.delete("/agents/{aid}")
async def delete_agent(aid: str):
    agent = await db.agents.find_one({"id": aid}, P)
    if agent:
        await engine.handoff_tasks(agent)
        await db.agents.delete_one({"id": aid})
        await db.channels.delete_many({"agent_id": aid})
    return {"ok": True}


@api.get("/agents/{aid}/models")
async def agent_models(aid: str):
    a = await db.agents.find_one({"id": aid}, P)
    if not a:
        raise HTTPException(404, "Agent not found")
    if a.get("provider_id"):
        pv = await db.providers.find_one({"id": a["provider_id"]}, P) or {}
        return {"source": pv.get("name", "provider"), "models": [{"id": m, "label": m} for m in pv.get("models", [])] or [{"id": "default", "label": "default"}]}
    if a.get("runtime") == "cli":
        found = next((c for c in await asyncio.to_thread(cli.detect) if c["vendor"] == a["vendor"]), None) or {}
        return {"source": "CLI on this machine", "models": [{"id": m, "label": m} for m in found.get("models") or ["default"]]}
    if a.get("runtime") == "connector":
        c = await db.connectors.find_one({"id": a.get("connector_id")}, P) or {}
        found = next((x for x in c.get("clis", []) if x.get("vendor") == a["vendor"]), None)
        ids = (found or {}).get("models") or CLI_DEFAULT_MODELS.get(a["vendor"], ["default"])
        return {"source": "connector" if found else "defaults", "models": [{"id": m, "label": m} for m in ids]}
    return {"source": "built-in", "models": [{"id": m, **MODELS[m]} for m in VENDORS[a["vendor"]]["models"]]}


@api.post("/agents/{aid}/simulate-limit")
async def simulate_limit(aid: str):
    a = await db.agents.find_one({"id": aid}, P)
    if not a:
        raise HTTPException(404, "Agent not found")
    await db.agents.update_one({"id": aid}, {"$set": {"quota_used": a["quota_limit"], "reset_at": iso(now() + timedelta(minutes=2))}})
    await engine.cooldown(aid, "usage limit reached (simulated)")
    return await db.agents.find_one({"id": aid}, P)


@api.post("/agents/{aid}/restore")
async def restore_agent(aid: str):
    a = await db.agents.find_one({"id": aid}, P)
    if not a:
        raise HTTPException(404, "Agent not found")
    await db.agents.update_one({"id": aid}, {"$set": {"status": "idle", "quota_used": 0, "cooldown_reason": None,
                                                      "reset_at": iso(now() + timedelta(hours=a["window_hours"]))}})
    await activity("restore", f"{a['name']} restored manually by owner", aid)
    return await db.agents.find_one({"id": aid}, P)


# ---------- projects ----------
@api.get("/projects")
async def list_projects():
    return (await overview())["projects"]


@api.post("/projects")
async def create_project(p: ProjectIn):
    return await make_project(p)


@api.get("/projects/{pid}")
async def get_project(pid: str):
    p = await db.projects.find_one({"id": pid}, P)
    if not p:
        raise HTTPException(404, "Project not found")
    p["stages"] = stages_for(p)
    p["tasks"] = await db.tasks.find({"project_id": pid}, P).sort("created_at", 1).to_list(500)
    p["approvals"] = await db.approvals.find({"project_id": pid, "status": "pending"}, P).to_list(50)
    p["channel_id"] = await project_channel(pid)
    return p


@api.patch("/projects/{pid}")
async def patch_project(pid: str, body: ProjectPatch):
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    cur = await db.projects.find_one({"id": pid}, P)
    if not cur:
        raise HTTPException(404, "Project not found")
    if upd.pop("mode", None) == "requirements" and cur.get("mode") != "requirements":
        # one-way switch from the staged flow: stage gates no longer apply
        upd.update(mode="requirements", planning=False)
        await db.approvals.update_many({"project_id": pid, "status": "pending", "type": {"$in": ["stage_gate", "complete"]}},
                                       {"$set": {"status": "rejected", "note": "Project switched to the requirement loop", "decided_at": iso()}})
        await activity("project", "Project switched to the requirement loop (no more stage gates)", None, pid)
    if (upd.get("mode") or cur.get("mode")) == "requirements" and ({"mode", "pm_id", "team_ids"} & set(upd)):
        upd.update(await team_fields(upd.get("pm_id") or cur.get("pm_id"), upd.get("team_ids") if "team_ids" in upd else cur.get("team_ids")))
    if upd:
        await db.projects.update_one({"id": pid}, {"$set": upd})
    if "autopilot" in upd:
        await activity("autopilot", f"Autopilot {'on' if upd['autopilot'] else 'paused'}", None, pid)
    return await get_project(pid)


@api.delete("/projects/{pid}")
async def delete_project(pid: str):
    for c in ["tasks", "approvals"]:
        await db[c].delete_many({"project_id": pid})
    await db.requirements.update_many({"project_id": pid, "status": {"$in": list(loop.OPEN)}}, {"$set": {"status": "cancelled", "finished_at": iso()}})
    await db.channels.delete_many({"project_id": pid})
    await db.projects.delete_one({"id": pid})
    return {"ok": True}


@api.get("/projects/{pid}/git")
async def project_git(pid: str):
    p = await db.projects.find_one({"id": pid}, P)
    m = re.search(r"github\.com[/:]([^/]+)/([^/.\s]+)", (p or {}).get("repo_url", ""))
    if not m:
        return {"connected": False, "reason": "Add a GitHub repository URL to this project to see branches and commits."}
    owner, repo = m.group(1), m.group(2)
    headers = {"Accept": "application/vnd.github+json"}
    if github.token():
        headers["Authorization"] = f"Bearer {github.token()}"
    base = f"https://api.github.com/repos/{owner}/{repo}"
    async with httpx.AsyncClient(timeout=10, headers=headers) as h:
        r = await h.get(base)
        if r.status_code != 200:
            return {"connected": False, "reason": f"GitHub returned {r.status_code}. Private repos need a GitHub token."}
        info = r.json()
        br, cm, pr = await asyncio.gather(h.get(f"{base}/branches?per_page=10"), h.get(f"{base}/commits?per_page=8"),
                                          h.get(f"{base}/pulls?per_page=5"))
    return {"connected": True, "authenticated": bool(github.token()), "repo": info["full_name"],
            "default_branch": info.get("default_branch"), "stars": info.get("stargazers_count"),
            "branches": [b["name"] for b in br.json()] if br.status_code == 200 else [],
            "commits": [{"sha": c["sha"][:7], "message": c["commit"]["message"].split("\n")[0], "author": c["commit"]["author"]["name"],
                         "date": c["commit"]["author"]["date"]} for c in cm.json()] if cm.status_code == 200 else [],
            "pulls": [{"number": x["number"], "title": x["title"], "user": x["user"]["login"]} for x in pr.json()] if pr.status_code == 200 else []}


# ---------- tasks ----------
@api.get("/tasks")
async def list_tasks(project_id: Optional[str] = None):
    q = {"project_id": project_id} if project_id else {}
    return await db.tasks.find(q, P).sort("created_at", -1).to_list(1000)


async def requirement_fields(project):
    """In a requirements project a task added outside the loop joins the active requirement's current round, so it is
    summarised to the manager like every other task. Returns None for staged projects."""
    if project.get("mode") != "requirements":
        return None
    r = await db.requirements.find_one({"project_id": project["id"], "status": "active"}, P)
    if not r:
        raise HTTPException(400, "This project has no active requirement. Tell the CEO what you need in the CEO chat first.")
    return {"requirement_id": r["id"], "round": max(1, r["round"])}


@api.post("/tasks")
async def create_task(t: TaskIn):
    p = await db.projects.find_one({"id": t.project_id}, P)
    if not p:
        raise HTTPException(404, "Project not found")
    join = await requirement_fields(p)
    doc = await engine.create_task(t.project_id, "requirement" if join else stages_for(p)[p["stage_index"]]["key"], t.title, t.description, t.role, t.priority, "owner")
    if join:
        await db.tasks.update_one({"id": doc["id"]}, {"$set": join})
        doc.update(join)
    await activity("task", f"Owner created task \"{t.title}\"", None, t.project_id)
    return doc


@api.get("/tasks/{tid}")
async def get_task(tid: str):
    t = await db.tasks.find_one({"id": tid}, P)
    if not t:
        raise HTTPException(404, "Task not found")
    return t


class CodeIn(BaseModel):
    source: str
    origin: Optional[str] = None
    base_branch: Optional[str] = None


@api.get("/projects/{pid}/code")
async def project_code(pid: str):
    p = await db.projects.find_one({"id": pid}, {"_id": 0, "code": 1, "repo_url": 1})
    if not p:
        raise HTTPException(404, "Project not found")
    return {"code": p.get("code"), "repo_url": p.get("repo_url")}


@api.post("/projects/{pid}/code")
async def set_project_code(pid: str, body: CodeIn):
    """Gives the project its own repository: agents' work then goes to a branch per task."""
    if body.source not in ("github", "local", "new"):
        raise HTTPException(400, "Choose GitHub, a folder on this machine, or a new repository")
    if not await db.projects.find_one({"id": pid}, {"_id": 0, "id": 1}):
        raise HTTPException(404, "Project not found")
    try:
        return await engine.setup_code(pid, body.source, (body.origin or "").strip() or None, (body.base_branch or "").strip() or None)
    except ValueError as e:
        raise HTTPException(409, str(e))


@api.post("/projects/{pid}/code/reset")
async def reset_project_code(pid: str):
    """Removes AgentOS's copy of the project's code (the original is untouched), so another source can be set up."""
    if not await engine.reset_code(pid):
        raise HTTPException(409, "An agent is working on this project; stop it first")
    return {"ok": True}


@api.get("/tasks/{tid}/diff")
async def task_diff(tid: str):
    """What the task's branch changes against its base: per-file counts and the diff text."""
    t = await db.tasks.find_one({"id": tid}, P)
    if not t:
        raise HTTPException(404, "Task not found")
    p = await db.projects.find_one({"id": t["project_id"]}, {"_id": 0, "code": 1}) or {}
    base = (p.get("code") or {}).get("base_branch")
    if not t.get("branch") or not base:
        raise HTTPException(404, "This task has no branch")
    try:
        files, text = await asyncio.to_thread(workspace.branch_diff, t["project_id"], t["branch"], base)
    except workspace.WorkspaceError as e:
        raise HTTPException(409, str(e)[:250])
    return {"branch": t["branch"], "base": base, "files": files, "diff": text, "head": await asyncio.to_thread(workspace.branch_head, t["project_id"], t["branch"])}


@api.post("/tasks/{tid}/undo")
async def undo_task(tid: str):
    """Drops the task's last run from its branch."""
    if not await engine.undo_task(tid):
        raise HTTPException(409, "Nothing to undo (or an agent is working on it)")
    return {"ok": True}


@api.post("/tasks/{tid}/stop")
async def stop_task(tid: str):
    """Stops the agent working on this task; the task goes back to the queue (not counted as an error)."""
    if not await db.tasks.find_one({"id": tid}, {"_id": 0, "id": 1}):
        raise HTTPException(404, "Task not found")
    if not await engine.stop_task(tid):
        raise HTTPException(409, "No agent is working on this task")
    t = await db.tasks.find_one({"id": tid}, {"_id": 0, "title": 1, "project_id": 1})
    await activity("stop", f"Owner stopped the agent working on \"{t['title']}\"", None, t["project_id"])
    return {"ok": True}


@api.patch("/tasks/{tid}")
async def patch_task(tid: str, body: TaskPatch):
    t = await db.tasks.find_one({"id": tid}, P)
    if not t:
        raise HTTPException(404, "Task not found")
    if tid in engine.running:
        raise HTTPException(409, "An agent is working on this task right now")
    upd, push = {}, None
    team = engine.team_of(await db.projects.find_one({"id": t["project_id"]}, {"_id": 0, "mode": 1, "team_ids": 1}))
    if body.assignee_id and team and body.assignee_id not in team:
        raise HTTPException(400, "That agent is not on this project's team. Add them on the project page first.")
    if body.assignee_id:
        upd.update({"assignee_id": body.assignee_id, "status": "assigned", "assign_reason": "assigned by owner"})
    if body.status:
        upd["status"] = body.status
        if body.status == "backlog":
            upd["assignee_id"] = None
    if body.priority is not None:
        upd["priority"] = body.priority
    if body.note or body.status or body.assignee_id:  # an owner move also restarts the error count (engine.errors_since_owner)
        push = {"checkpoints": {"at": iso(), "kind": "owner", "by": "Owner",
                                "text": body.note or f"Owner moved it to {upd.get('status', 'another agent')}."}}
    op = {"$set": upd}
    if push:
        op["$push"] = push
    await db.tasks.update_one({"id": tid}, op)
    if upd.get("status") == "done":
        await engine.check_stage(t["project_id"])
    return await db.tasks.find_one({"id": tid}, P)


@api.post("/tasks/{tid}/pr")
async def task_pr(tid: str):
    t = await db.tasks.find_one({"id": tid}, P)
    if not t or not t.get("output"):
        raise HTTPException(400, "Task has no deliverable yet")
    try:
        url = await engine.open_pr(tid)
    except Exception as e:
        raise HTTPException(400, str(e)[:200])
    return {"pr_url": url}


@api.get("/github/status")
async def github_status():
    return {"has_token": bool(github.token())}


# ---------- chat ----------
@api.get("/channels")
async def list_channels():
    return await db.channels.find({}, P).sort("created_at", 1).to_list(500)


@api.post("/channels")
async def create_channel(body: ChannelIn):
    doc = {"id": uid(), "name": re.sub(r"[^a-z0-9-]+", "-", body.name.lower()).strip("-"), "kind": "channel", "created_at": iso()}
    await db.channels.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.get("/channels/{cid}/messages")
async def channel_messages(cid: str, limit: int = Query(100, le=300)):
    msgs = await db.messages.find({"channel_id": cid}, P).sort("created_at", -1).limit(limit).to_list(limit)
    return list(reversed(msgs))


async def pick_responder(ch, text):
    agents = await db.agents.find({"enabled": {"$ne": False}}, P).to_list(200)
    if ch["kind"] == "dm":
        return next((a for a in agents if a["id"] == ch["agent_id"]), None)
    low = text.lower()
    for a in agents:
        if "@" + a["name"].lower().replace(" ", "") in low.replace(" ", "") or f"@{a['name'].lower()}" in low:
            return a
    active = [a for a in agents if a["status"] != "cooldown"]
    ceo = await engine.ceo()
    if ceo and ceo["status"] != "cooldown" and ch["kind"] == "channel":
        return ceo
    return next((a for a in active if a["role"] == "pm"), active[0] if active else None)


def sse(obj):
    return f"data: {json.dumps(obj)}\n\n"


async def ceo_chat_prompt(team):
    projects = await db.projects.find({"status": "active"}, {"_id": 0, "docs": 0}).sort("created_at", 1).to_list(100)
    names = {a["id"]: a["name"] for a in await db.agents.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(200)}
    lines = []
    for p in projects:
        if p.get("mode") == "requirements":
            cur = await db.requirements.find_one({"project_id": p["id"], "status": {"$in": ["active", "review"]}}, {"_id": 0, "title": 1, "status": 1, "round": 1})
            state = f"working on \"{cur['title']}\" ({cur['status']}, round {cur['round']})" if cur else "idle"
            lines.append(f"- {p['name']} (open for requirements; manager {names.get(p.get('pm_id'), 'none')}; {state}): {p['description'][:200]}")
        else:
            lines.append(f"- {p['name']} (staged project, NOT open for requirements until the owner switches it on its project page): {p['description'][:120]}")
    return ("\nYou are talking privately with the owner. You are their general assistant as well as their CEO: answer any question fully "
            "and naturally, like a capable chat assistant, using Markdown where it helps. No length limit, but do not pad.\n\n"
            "COMPANY PROJECTS:\n" + ("\n".join(lines) or "(none yet)") + f"\n\nAGENTS: {team}\n\n"
            "When the owner wants work done:\n"
            "1. If something important is unclear, ask short follow-up questions first.\n"
            "2. When it is clear, write the requirement back in a few lines so they can confirm it, and end your message with exactly:\n"
            "REQUIREMENT: <short title> | <exact name of a project that is open for requirements>\n"
            "BRIEF: <everything that project's manager needs: the goal, the scope, what done means>\n"
            "3. If no open project fits, propose a new project instead, ending with exactly:\n"
            "NEW PROJECT: <project name> | <name of an existing agent who should manage it>\n"
            "BRIEF: <what the project is for and its first requirement>\n"
            "Use at most one of these per message. Work starts only after the owner presses Confirm (or approves the new project), "
            "so never say that work has started. Do not write TASK: or ASSIGN: lines in this chat.")


async def ceo_chat_actions(cid, text, owner_text):
    """Turns the CEO's REQUIREMENT / NEW PROJECT line into a draft requirement or a project proposal. Neither starts any work."""
    ask = loop.parse_ceo_reply(text)
    if ask.get("error"):
        return {"route_error": ask["error"]}
    brief = ask.get("brief") or owner_text[:6000]
    if ask.get("kind") == "requirement":
        name = ask["target"]
        p = await db.projects.find_one({"name": {"$regex": f"^{re.escape(name)}$", "$options": "i"}, "mode": "requirements", "status": "active"}, P)
        if not p:
            return {"route_error": f"There is no project called \"{name}\" that is open for requirements."}
        # a new summary replaces the draft the owner did not confirm
        await db.requirements.update_many({"status": "draft", "source": cid}, {"$set": {"status": "cancelled", "finished_at": iso()}})
        r = await loop.create_requirement(p["id"], ask["title"], brief, "draft", source=cid)
        return {"requirement_id": r["id"]}
    if ask.get("kind") == "project":
        name, who = ask["title"][:80], ask["target"]
        pm = await db.agents.find_one({"name": {"$regex": f"^{re.escape(who)}$", "$options": "i"}}, P)
        await db.approvals.update_many({"type": "project_proposal", "status": "pending", "source": cid},
                                       {"$set": {"status": "rejected", "note": "Replaced by a newer proposal", "decided_at": iso()}})
        aid = uid()
        await db.approvals.insert_one({"id": aid, "type": "project_proposal", "project_id": None, "source": cid, "title": f"Create project \"{name}\"",
                                       "detail": brief[:3000], "proposal": {"name": name, "brief": brief, "pm_id": pm["id"] if pm else None,
                                                                            "pm_name": pm["name"] if pm else None},
                                       "requested_by": None, "status": "pending", "created_at": iso()})
        return {"approval_id": aid}
    return {}


@api.post("/channels/{cid}/send")
async def send_message(cid: str, body: SendIn):
    ch = await db.channels.find_one({"id": cid}, P)
    if not ch:
        raise HTTPException(404, "Channel not found")
    user_msg = await post_message(cid, "user", "owner", body.text)
    agent = await pick_responder(ch, body.text)

    async def gen():
        yield sse({"type": "user", "message": user_msg})
        if not agent:
            yield sse({"type": "done", "message": None})
            return
        if agent["status"] == "cooldown":
            m = await post_message(cid, "system", None, f"{agent['name']} is in cooldown until {parse(agent['reset_at']).strftime('%H:%M UTC')}. Mention another teammate with @name.")
            yield sse({"type": "done", "message": m})
            return
        yield sse({"type": "start", "agent_id": agent["id"]})
        project = await db.projects.find_one({"id": ch.get("project_id")}, P) if ch.get("project_id") else \
            await db.projects.find_one({"status": "active"}, P, sort=[("created_at", -1)])
        hist = await channel_messages(cid, 14)
        names = {a["id"]: a["name"] for a in await db.agents.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(200)}
        transcript = "\n".join(f"{'Owner' if m['sender_type'] == 'user' else names.get(m['sender_id'], 'System')}: {m['text'][:600]}" for m in hist)
        team = ", ".join(f"{a['name']} ({ROLES[a['role']]['label']}, {a['status']})" for a in await db.agents.find({}, P).to_list(50))
        ctx = ""
        if project:
            st = stages_for(project)[project["stage_index"]]["name"]
            open_t = await db.tasks.find({"project_id": project["id"], "status": {"$ne": "done"}}, {"_id": 0, "title": 1, "status": 1}).to_list(15)
            ctx = (f"Active project: {project['name']} — {project['description'][:400]}. Stage: {st}. Open tasks: "
                   + "; ".join(f"{t['title']} [{t['status']}]" for t in open_t))
        ws = await db.workspace.find_one({"id": "main"}, P) or {}
        is_ceo = ws.get("ceo_id") == agent["id"]
        ceo_chat = is_ceo and ch["kind"] == "dm"  # the owner's private chat with the CEO
        if ceo_chat:
            project = None  # this chat is about the whole company; work starts only through a confirmed requirement
            hist = await channel_messages(cid, 30)
            transcript = "\n".join(f"{'Owner' if m['sender_type'] == 'user' else names.get(m['sender_id'], 'System')}: {m['text'][:2000]}" for m in hist)
        shared = await engine.shared_context(project["id"] if project else None, agent, body.text) if project or ceo_chat else ""
        system = (await engine.system_for(agent)) + f"\n\n{shared}\n" + (
            "\nAs CEO you may delegate directly with lines 'ASSIGN: <title> | <role> | <AgentName>'." if is_ceo else "") + (
            f"\nYou are chatting with the owner in #{ch['name']}. Team: {team}. {ctx}\n"
            "Reply conversationally and briefly (under 150 words). If the owner asks for new work, add lines exactly like "
            "'TASK: <title> | <role>' (roles: pm, architect, developer, tester, reviewer, devops) and they will be created automatically.")
        if ceo_chat:
            system = (await engine.system_for(agent)) + f"\n\n{shared}\n" + await ceo_chat_prompt(team)
        prompt = f"Conversation so far:\n{transcript}\n\nReply as {agent['name']}."
        buf = []
        try:
            if agent.get("provider_id") or agent.get("runtime") == "cli":
                full = await engine.agent_complete(agent, system, prompt)
                buf.append(full)
                yield sse({"type": "delta", "text": full})
            else:
                async for piece in engine.stream_builtin(agent.get("model"), system, prompt):
                    buf.append(piece)
                    yield sse({"type": "delta", "text": piece})
        except Exception as e:
            buf.append(f"(I couldn't respond: {str(e)[:120]})")
        text = "".join(buf).strip()
        created, meta = [], {}
        if ceo_chat:
            meta = await ceo_chat_actions(cid, text, body.text)
        join = None
        if project and project.get("mode") == "requirements" and ch["kind"] != "project":
            project = None  # only the project's own channel may add tasks to its requirement; elsewhere work starts with the CEO
        if project and project.get("mode") == "requirements":
            try:
                join = await requirement_fields(project)
            except HTTPException:
                project = None  # no active requirement: chat lines cannot start work here
        if project:
            for title, role in re.findall(r"TASK:\s*(.+?)\s*\|\s*(\w+)", text):
                t = await engine.create_task(project["id"], "requirement" if join else stages_for(project)[project["stage_index"]]["key"], title,
                                             f"Requested by owner in chat: {body.text[:300]}", role if role in ROLES else "developer", 3, agent["id"])
                if join:
                    await db.tasks.update_one({"id": t["id"]}, {"$set": join})
                created.append(t["title"])
            for title, role, who in re.findall(r"ASSIGN:\s*(.+?)\s*\|\s*(\w+)\s*\|\s*@?([\w-]+)", text):
                target = await db.agents.find_one({"name": {"$regex": f"^{re.escape(who)}$", "$options": "i"}}, P)
                t = await engine.create_task(project["id"], "requirement" if join else stages_for(project)[project["stage_index"]]["key"], title,
                                             f"Delegated by {agent['name']}: {body.text[:300]}", role if role in ROLES else "developer", 3, agent["id"])
                if join:
                    await db.tasks.update_one({"id": t["id"]}, {"$set": join})
                    target = target if target and target["id"] in (engine.team_of(project) or [target["id"]]) else None
                if target:
                    await db.tasks.update_one({"id": t["id"]}, {"$set": {"status": "assigned", "assignee_id": target["id"], "assign_reason": f"delegated by {agent['name']}"}})
                created.append(f"{title} → {who}")
            for fact in re.findall(r"^\s*MEMORY:\s*(.+)$", text, re.M)[:3]:
                await engine.add_memory(project["id"], fact, agent["name"])
            if created:
                await activity("task", f"{agent['name']} created {len(created)} task(s) from chat", agent["id"], project["id"])
        msg = await post_message(cid, "agent", agent["id"], text, {"created_tasks": created, **meta})
        await engine.record_usage(agent, engine.est_tokens(system, prompt, text), agent.get("model"), "chat")
        yield sse({"type": "done", "message": msg})

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- requirements (owner -> CEO -> project manager -> team) ----------
@api.get("/requirements")
async def list_requirements(project_id: Optional[str] = None, status: Optional[str] = None):
    q = {k: v for k, v in {"project_id": project_id, "status": status}.items() if v}
    reqs = await db.requirements.find(q, P).sort("created_at", -1).to_list(200)
    names = {p["id"]: p["name"] for p in await db.projects.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(500)}
    for r in reqs:
        tasks = await db.tasks.find({"requirement_id": r["id"]}, P).sort("created_at", 1).to_list(200)
        r["tasks"] = [{"id": t["id"], "title": t["title"], "status": t["status"], "role": t["role"], "round": t.get("round", 1),
                       "assignee_id": t.get("assignee_id") or t.get("author_id"),
                       "summary": loop.summary_of(t) if t["status"] in ("done", "failed") else ""} for t in tasks]
        r["total"], r["done"] = len(tasks), len([t for t in tasks if t["status"] == "done"])
        r["project_name"] = names.get(r["project_id"], "")
    return reqs


@api.post("/requirements")
async def add_requirement(body: RequirementIn):
    """The owner writes a requirement directly on a project page: it needs no further confirmation."""
    p = await db.projects.find_one({"id": body.project_id}, P)
    if not p or p.get("mode") != "requirements":
        raise HTTPException(400, "Requirements can only be added to a project that uses the requirement loop")
    if not body.title.strip():
        raise HTTPException(400, "Give the requirement a title")
    r = await loop.create_requirement(p["id"], body.title, body.brief or body.title)
    return await loop.confirm(r["id"])


@api.post("/requirements/{rid}/confirm")
async def confirm_requirement(rid: str):
    r = await loop.confirm(rid)
    if not r:
        raise HTTPException(404, "Requirement not found")
    return r


@api.post("/requirements/{rid}/cancel")
async def cancel_requirement(rid: str):
    r = await loop.cancel(rid)
    if not r:
        raise HTTPException(404, "Requirement not found or already finished")
    return r


@api.get("/ceo/channel")
async def ceo_channel():
    c = await engine.ceo()
    ch = await db.channels.find_one({"kind": "dm", "agent_id": c["id"]}, P) if c else None
    return {"agent": c, "channel_id": ch["id"] if ch else None}


# ---------- approvals ----------
@api.get("/approvals")
async def list_approvals(status: str = "pending"):
    q = {} if status == "all" else {"status": status}
    return await db.approvals.find(q, P).sort("created_at", -1).to_list(200)


@api.post("/approvals/{apid}/decide")
async def decide(apid: str, body: DecideIn):
    ap = await db.approvals.find_one({"id": apid, "status": "pending"}, P)
    if not ap:
        raise HTTPException(404, "Approval not found or already decided")
    approved = body.decision == "approve"
    if ap["type"] == "requirement_done" and not approved and not body.note.strip():
        raise HTTPException(400, "Say what should change, so the project manager knows what to plan")
    if ap["type"] == "merge" and ap.get("head_sha"):  # a branch in the project's own repository, tied to one commit
        task = await db.tasks.find_one({"id": ap["task_id"]}, P) or {}
        if approved:
            if ap.get("guard_flags") and not body.confirm_flags:
                raise HTTPException(400, "This change touches protected files (" + ", ".join(ap["guard_flags"][:5]) + "). Look at them and confirm.")
            ok, note = await engine.merge_approved(ap)
            if not ok:
                raise HTTPException(409, note)
            await db.approvals.update_one({"id": apid}, {"$set": {"status": "approved", "note": note, "decided_at": iso()}})
            await post_message(await project_channel(ap["project_id"]), "system", None, f"Merged into {ap['base_branch']}. {note}")
            await activity("decision", f"Owner merged: {ap['title']}", None, ap["project_id"])
            return {"ok": True, "note": note}
        await db.tasks.update_one({"id": ap["task_id"]}, {"$set": {"merge_state": "declined"},
                                  "$push": {"checkpoints": {"at": iso(), "kind": "owner", "by": "Owner", "text": f"Declined the merge. {body.note}".strip()}}})
        if body.note and task.get("requirement_id"):
            why = f"The merge of \"{task.get('title', '')}\" was declined: {body.note}"
            if not await loop.request_changes(task["requirement_id"], why):
                again = await loop.create_requirement(ap["project_id"], f"Rework: {task.get('title', '')[:120]}", why)
                await loop.confirm(again["id"])
        elif body.note:
            await engine.create_task(ap["project_id"], task.get("stage_key", "development"), f"Rework after declined merge: {task.get('title', '')[:100]}",
                                     f"The owner declined merging branch {ap['branch']}. Feedback: {body.note}", task.get("role", "developer"), 3, "owner")
        await db.approvals.update_one({"id": apid}, {"$set": {"status": "rejected", "note": body.note, "decided_at": iso()}})
        await activity("decision", f"Owner declined: {ap['title']}", None, ap["project_id"])
        return {"ok": True}
    if ap["type"] == "merge":
        task = await db.tasks.find_one({"id": ap["task_id"]}, P) or {}
        proj = await db.projects.find_one({"id": ap["project_id"]}, {"_id": 0, "repo_url": 1}) or {}
        try:
            if approved:
                sha = await github.merge_pr(proj.get("repo_url"), ap["pr_number"], task.get("title", "AgentOS change"), task.get("pr_branch"))
                await db.tasks.update_one({"id": ap["task_id"]}, {"$set": {"pr_state": "merged", "merge_sha": sha}})
            else:
                await github.close_pr(proj.get("repo_url"), ap["pr_number"], f"Closed by the owner via AgentOS. {body.note}".strip())
                await db.tasks.update_one({"id": ap["task_id"]}, {"$set": {"pr_state": "closed"}})
        except Exception as e:
            raise HTTPException(400, str(e)[:250])
        if not approved and body.note and task.get("requirement_id"):  # rework stays inside the requirement: its manager plans it
            why = f"Pull request #{ap['pr_number']} for \"{task.get('title', '')}\" was declined: {body.note}"
            if not await loop.request_changes(task["requirement_id"], why):
                # that requirement is already closed: the owner's feedback becomes a new one (it is their own request)
                again = await loop.create_requirement(ap["project_id"], f"Rework: {task.get('title', '')[:120]}", why)
                await loop.confirm(again["id"])
        elif not approved and body.note:
            await engine.create_task(ap["project_id"], task.get("stage_key", "development"), f"Rework after closed PR: {task.get('title', '')[:100]}",
                                     f"The owner closed PR #{ap['pr_number']}. Feedback: {body.note}", task.get("role", "developer"), 3, "owner")
    await db.approvals.update_one({"id": apid}, {"$set": {"status": "approved" if approved else "rejected", "note": body.note, "decided_at": iso()}})
    if ap["type"] == "requirement_done":
        if approved:
            await db.requirements.update_one({"id": ap["requirement_id"], "status": "review"}, {"$set": {"status": "done", "finished_at": iso()}})
        else:
            await loop.request_changes(ap["requirement_id"], body.note)
    if ap["type"] == "project_proposal":
        prop, general = ap.get("proposal") or {}, ap.get("source")
        if approved:
            made = await make_project(ProjectIn(name=prop.get("name") or "New project", description=prop.get("brief") or "", mode="requirements", pm_id=prop.get("pm_id")))
            await db.approvals.update_one({"id": apid}, {"$set": {"project_id": made["id"]}})
            pm = await db.agents.find_one({"id": made.get("pm_id")}, {"_id": 0, "name": 1}) or {}
            await post_message(general, "system", None, f"Project **{made['name']}** is created. {pm.get('name', 'The CEO')} is its project manager and has the first requirement.")
        else:
            await post_message(general, "system", None, f"You declined the proposal \"{prop.get('name')}\"." + (f" Note: {body.note}" if body.note else ""))
        await activity("decision", f"Owner {'approved' if approved else 'declined'}: {ap['title']}")
        return {"ok": True}
    p = await db.projects.find_one({"id": ap["project_id"]}, P)
    ch = await project_channel(ap["project_id"])
    if ap["type"] == "stage_gate":
        if approved:
            asyncio.create_task(engine.start_stage(p["id"], p["stage_index"] + 1))
        else:
            st = stages_for(p)[p["stage_index"]]
            await engine.create_task(p["id"], st["key"], f"Rework {st['name']} per owner feedback",
                                     body.note or "Owner requested changes.", st["role"], 3, "owner")
    elif ap["type"] == "complete" and approved:
        await db.projects.update_one({"id": p["id"]}, {"$set": {"status": "completed", "completed_at": iso()}})
    elif ap["type"] == "escalation" and ap.get("reason") == "no_verdict":  # the owner stands in for a reviewer who gave no verdict
        await engine.resolve_no_verdict(ap["task_id"], approved, body.note)
    elif ap["type"] == "escalation":
        await db.tasks.update_one({"id": ap["task_id"]}, {"$set": {"status": "backlog", "assignee_id": None},
                                                          "$push": {"checkpoints": {"at": iso(), "kind": "owner", "by": "Owner",
                                                                                    "text": f"Owner decision ({'approved' if approved else 'declined'}): {body.note or 'no extra notes'}. Do not escalate again; proceed."}}})
    await post_message(ch, "user", "owner", f"{'Approved' if approved else 'Declined'}: {ap['title']}" + (f" — {body.note}" if body.note else ""))
    if ap["type"] == "merge" and ap.get("head_sha"):  # a branch in the project's own repository, tied to one commit
        task = await db.tasks.find_one({"id": ap["task_id"]}, P) or {}
        if approved:
            if ap.get("guard_flags") and not body.confirm_flags:
                raise HTTPException(400, "This change touches protected files (" + ", ".join(ap["guard_flags"][:5]) + "). Look at them and confirm.")
            ok, note = await engine.merge_approved(ap)
            if not ok:
                raise HTTPException(409, note)
            await db.approvals.update_one({"id": apid}, {"$set": {"status": "approved", "note": note, "decided_at": iso()}})
            await post_message(await project_channel(ap["project_id"]), "system", None, f"Merged into {ap['base_branch']}. {note}")
            await activity("decision", f"Owner merged: {ap['title']}", None, ap["project_id"])
            return {"ok": True, "note": note}
        await db.tasks.update_one({"id": ap["task_id"]}, {"$set": {"merge_state": "declined"},
                                  "$push": {"checkpoints": {"at": iso(), "kind": "owner", "by": "Owner", "text": f"Declined the merge. {body.note}".strip()}}})
        if body.note and task.get("requirement_id"):
            why = f"The merge of \"{task.get('title', '')}\" was declined: {body.note}"
            if not await loop.request_changes(task["requirement_id"], why):
                again = await loop.create_requirement(ap["project_id"], f"Rework: {task.get('title', '')[:120]}", why)
                await loop.confirm(again["id"])
        elif body.note:
            await engine.create_task(ap["project_id"], task.get("stage_key", "development"), f"Rework after declined merge: {task.get('title', '')[:100]}",
                                     f"The owner declined merging branch {ap['branch']}. Feedback: {body.note}", task.get("role", "developer"), 3, "owner")
        await db.approvals.update_one({"id": apid}, {"$set": {"status": "rejected", "note": body.note, "decided_at": iso()}})
        await activity("decision", f"Owner declined: {ap['title']}", None, ap["project_id"])
        return {"ok": True}
    if ap["type"] == "merge":
        await post_message(ch, "system", None, f"PR #{ap['pr_number']} {'merged into the default branch' if approved else 'closed'}.")
    await activity("decision", f"Owner {'merged' if approved and ap['type'] == 'merge' else 'approved' if approved else 'declined'}: {ap['title']}", None, ap["project_id"])
    return {"ok": True}


# ---------- activity & usage ----------
@api.get("/activity")
async def list_activity(limit: int = Query(80, le=300), project_id: Optional[str] = None):
    q = {"project_id": project_id} if project_id else {}
    return await db.activity.find(q, P).sort("created_at", -1).limit(limit).to_list(limit)


@api.post("/usage/refresh/antigravity")
async def refresh_antigravity_usage():
    """Reads Antigravity's real usage now (agy -p /usage: no turn, no quota spent)."""
    snap = await engine.refresh_antigravity(force=True)
    if snap is None:
        raise HTTPException(503, "Antigravity usage is unavailable right now")
    return {"pools": snap["pools"], "credits": snap.get("credits"), "fetched_at": snap["fetched_at"]}


@api.get("/usage")
async def usage():
    agents = await db.agents.find({}, P).to_list(200)
    days = [(now() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6, -1, -1)]
    rows = await db.usage_events.aggregate([{"$match": {"day": {"$in": days}}},
                                            {"$group": {"_id": {"day": "$day", "agent": "$agent_id"}, "t": {"$sum": "$tokens"}}}]).to_list(2000)
    series = []
    for d in days:
        row = {"day": d[5:]}
        for a in agents:
            row[a["name"]] = next((r["t"] for r in rows if r["_id"]["day"] == d and r["_id"]["agent"] == a["id"]), 0)
        series.append(row)
    by_model = await db.usage_events.aggregate([{"$group": {"_id": "$model", "t": {"$sum": "$tokens"}, "calls": {"$sum": 1}}}]).to_list(50)
    by_kind = await db.usage_events.aggregate([{"$group": {"_id": "$kind", "t": {"$sum": "$tokens"}}}]).to_list(20)
    vendors = {a["vendor"] for a in agents if a.get("runtime") == "cli"}
    subs = [{**u, "label": VENDORS[u["vendor"]]["label"], "color": VENDORS[u["vendor"]]["color"],
             "stale": bool(u.get("fetched_at")) and (now() - parse(u["fetched_at"])).total_seconds() > engine.FRESH_SECS}
            for u in await db.cli_usage.find({"vendor": {"$in": list(vendors)}}, P).sort([("vendor", 1), ("pool", 1)]).to_list(50)]
    if "antigravity" in vendors and not any(s["vendor"] == "antigravity" for s in subs):  # never read yet: say so, with a Refresh
        v = VENDORS["antigravity"]
        subs.append({"vendor": "antigravity", "pool": None, "account": "unknown", "windows": [], "source": "live", "unit": "%",
                     "error": "unavailable", "label": v["label"], "color": v["color"], "stale": False})
    return {"agents": agents, "subscriptions": subs, "series": series, "by_model": [{"model": r["_id"], "tokens": r["t"], "calls": r["calls"]} for r in by_model],
            "by_kind": [{"kind": r["_id"], "tokens": r["t"]} for r in by_kind]}


@api.get("/orchestrator")
async def orchestrator():
    return {"running": list(engine.running), "max_parallel": engine.MAX_PARALLEL}


# ---------- subscription CLIs on this machine ----------
class CliTestIn(BaseModel):
    vendor: str
    model: str = "default"
    plan: Optional[str] = None


@api.get("/cli/detect")
async def cli_detect(refresh: bool = False):
    found = await asyncio.to_thread(cli.detect, refresh)
    return [{"vendor": c["vendor"], "installed": c["installed"], "models": c["models"], "live": c["vendor"] in cli.LIVE,
             "label": VENDORS[c["vendor"]]["label"], "color": VENDORS[c["vendor"]]["color"], "plans": VENDORS[c["vendor"]]["plans"],
             "quota_unit": VENDORS[c["vendor"]].get("quota_unit", "tokens")} for c in found]


@api.post("/cli/test")
async def cli_test(body: CliTestIn):
    """One tiny real request: proves the CLI is installed and signed in, and reads the subscription's current limits."""
    if body.vendor not in cli.VENDORS_CLI:
        raise HTTPException(400, "Unknown subscription CLI")
    res = await asyncio.to_thread(cli.run, body.vendor, body.model, "Reply with exactly: OK", 180)
    usage = await engine.cli_usage_apply(body.vendor, res, body.plan) if res["ok"] or res["limit_hit"] else None
    return {"ok": res["ok"], "reply": res["text"], "error": res["error"], "usage": usage}


# ---------- connectors ----------
@api.get("/connectors")
async def list_connectors():
    cs = await db.connectors.find({}, P).to_list(100)
    for c in cs:
        c["online"] = bool(c.get("last_seen") and (now() - parse(c["last_seen"])).total_seconds() < engine.CONNECTOR_ONLINE_SECS)
        c["jobs_done"] = await db.connector_jobs.count_documents({"connector_id": c["id"], "status": "done"})
    return cs


@api.post("/connectors")
async def create_connector(body: ConnectorIn):
    doc = {"id": uid(), "name": body.name, "token": "aos_" + pysecrets.token_urlsafe(24), "machine": "", "clis": [],
           "last_seen": None, "created_at": iso()}
    await db.connectors.insert_one(doc)
    doc.pop("_id", None)
    await activity("connector", f"Connector \"{body.name}\" created")
    return doc


@api.delete("/connectors/{cid}")
async def delete_connector(cid: str):
    await db.connectors.delete_one({"id": cid})
    return {"ok": True}


@api.get("/connector/script", response_class=PlainTextResponse)
async def connector_script():
    return (ROOT_DIR / "connector_agent.py").read_text()


async def conn_by_token(token):
    c = await db.connectors.find_one({"token": token}, P)
    if not c:
        raise HTTPException(401, "Invalid connector token")
    return c


@api.post("/connector/heartbeat")
async def heartbeat(body: HeartbeatIn):
    c = await conn_by_token(body.token)
    first = not c.get("last_seen")
    await db.connectors.update_one({"id": c["id"]}, {"$set": {"last_seen": iso(), "machine": body.machine, "clis": body.clis, "watching": body.watching, "import_requested": False}})
    if first:
        await activity("connector", f"Connector \"{c['name']}\" came online from {body.machine} with {len(body.clis)} CLI(s)")
    return {"ok": True, "import": bool(c.get("import_requested")), "export": bool(c.get("export_requested")),
            "preview": bool(c.get("preview_requested")), "undo": bool(c.get("undo_requested"))}


@api.post("/connector/poll")
async def poll(body: PollIn):
    c = await conn_by_token(body.token)
    await db.connectors.update_one({"id": c["id"]}, {"$set": {"last_seen": iso()}})
    job = await db.connector_jobs.find_one_and_update({"connector_id": c["id"], "status": "queued"},
                                                      {"$set": {"status": "running", "picked_at": iso()}},
                                                      projection=P, sort=[("created_at", 1)])
    if job and job.get("project_id"):
        from ext import bundle_files, bundle_query
        res = await db.resources.find(bundle_query(job["project_id"]), {"_id": 0, "embedding": 0}).to_list(5000)
        job["bundle"] = bundle_files(res)
        p = await db.projects.find_one({"id": job["project_id"]}, {"_id": 0, "folders": 1}) or {}
        locked = [f["path"] for f in p.get("folders", []) if f.get("agent_ids") and job["agent_id"] not in f["agent_ids"]]
        files = await db.files.find({"project_id": job["project_id"], "is_deleted": False}, {"_id": 0, "id": 1, "folder": 1, "name": 1, "version": 1}).to_list(500)
        job["files"] = [f for f in files if not any(f["folder"].startswith(x) for x in locked)]
    return {"job": job}


@api.post("/connector/upload")
async def connector_upload(token: str = Form(...), job_id: str = Form(...), path: str = Form(...), file: UploadFile = File(...)):
    c = await conn_by_token(token)
    job = await db.connector_jobs.find_one({"id": job_id, "connector_id": c["id"]}, P)
    if not job or not job.get("project_id"):
        raise HTTPException(404, "Job not found")
    if not await engine.connector_job_live(job):  # stopped or given up on: its files must not land in the drive either
        return {"ok": True, "ignored": True}
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "File too large to sync")
    agent = await db.agents.find_one({"id": job["agent_id"]}, P) or {"name": c["name"]}
    task = await db.tasks.find_one({"id": job["task_id"]}, {"_id": 0, "title": 1}) or {}
    rel = path.replace("\\", "/").lstrip("/")
    folder, name = ("/" + rel.rsplit("/", 1)[0]) if "/" in rel else "/", rel.rsplit("/", 1)[-1]
    if ".." in rel or not name:
        raise HTTPException(400, "Invalid path")
    fid, ver = await store.save_file(db, job["project_id"], folder, name, data, file.content_type or "application/octet-stream",
                                     agent["name"], f"{agent['name']} synced from {c.get('machine') or c['name']}: {task.get('title', '')[:60]}", uid, iso)
    await db.connector_jobs.update_one({"id": job_id}, {"$push": {"synced": {"path": rel, "version": ver}}})
    return {"ok": True, "file_id": fid, "version": ver}


@api.get("/connector/files/{fid}")
async def connector_file(fid: str, token: str):
    await conn_by_token(token)
    from ext import file_bytes
    f, data = await file_bytes(fid)
    return Response(content=data, media_type=f["content_type"])


@api.post("/connector/result")
async def connector_result(body: ResultIn):
    c = await conn_by_token(body.token)
    job = await db.connector_jobs.find_one({"id": body.job_id, "connector_id": c["id"]}, P)
    if not job:
        raise HTTPException(404, "Job not found")
    if not await engine.connector_job_live(job):  # stopped by the owner or given up on: a late result changes nothing
        await db.connector_jobs.update_one({"id": job["id"]}, {"$set": {"late_output": body.output[:20000], "late_at": iso()}})
        return {"ok": True, "ignored": True}
    await db.connector_jobs.update_one({"id": job["id"]}, {"$set": {"status": "done" if body.ok else "failed", "output": body.output[:20000], "finished_at": iso()}})
    agent = await db.agents.find_one({"id": job["agent_id"]}, P)
    engine.running.discard(job["task_id"])
    await db.agents.update_one({"id": agent["id"], "status": "working"}, {"$set": {"status": "idle", "current_task_id": None}})
    await engine.record_usage(agent, engine.est_tokens(job["prompt"], body.output), agent.get("model"), job["mode"])
    synced = (await db.connector_jobs.find_one({"id": job["id"]}, {"_id": 0, "synced": 1}) or {}).get("synced", [])
    if synced:
        await activity("files", f"{agent['name']} synced {len(synced)} changed file(s) back to the shared drive", agent["id"], job.get("project_id"))
    if body.limit_hit:
        await db.tasks.update_one({"id": job["task_id"]}, {"$push": {"checkpoints": {"at": iso(), "kind": "partial", "by": agent["name"], "text": body.output[:1500]}}})
        await engine.cooldown(agent["id"], "CLI reported usage limit")
    elif body.ok:
        await engine.finalize(job["task_id"], agent["id"], job["mode"], body.output)
    else:
        failing = await db.tasks.find_one({"id": job["task_id"]}, {"_id": 0, "requirement_id": 1, "checkpoints": 1}) or {}
        errors = engine.errors_since_owner(failing.get("checkpoints")) + 1
        gave_up = errors >= 3  # same rule as for agents the backend runs itself
        await db.tasks.update_one({"id": job["task_id"]}, {"$set": {"status": "failed" if gave_up else "review" if job["mode"] == "review" else "backlog", "assignee_id": None},
                                                           "$push": {"checkpoints": {"at": iso(), "kind": "error", "by": agent["name"], "text": body.output[:500]}}})
    return {"ok": True}


app.include_router(api)
app.include_router(auth.routes(AUTH))
app.include_router(signin.router())  # agent sign-in: GET /api/cli/auth, WS /api/cli/signin/{vendor}
from ext import router as ext_router  # noqa: E402
app.include_router(ext_router)
from browser import router as browser_router  # noqa: E402
app.include_router(browser_router)

# The dashboard, when it has been built (agentos install does this): served by this same process on the same port.
DASHBOARD = ROOT_DIR.parent / "frontend" / "build"
if (DASHBOARD / "index.html").exists():
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    app.mount("/static", StaticFiles(directory=DASHBOARD / "static"), name="static")

    @app.get("/{path:path}", include_in_schema=False)
    async def dashboard(path: str):
        if path.startswith("api/") or path == "api":
            raise HTTPException(404, "Not found")
        f = (DASHBOARD / path).resolve()
        if path and f.is_file() and str(f).startswith(str(DASHBOARD.resolve())):
            return FileResponse(f)
        # every dashboard route is handled by the page itself; never cached, so an update shows up on the next load
        return FileResponse(DASHBOARD / "index.html", headers={"Cache-Control": "no-cache"})
auth.protect(app, AUTH, {"allow_credentials": True, "allow_origins": os.environ.get('CORS_ORIGINS', '*').split(','),
                         "allow_methods": ["*"], "allow_headers": ["*"]})
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')


@app.on_event("startup")
async def startup():
    app.state.index_task = asyncio.create_task(ensure_indexes())
    try:
        import storage
        await asyncio.to_thread(storage.init_storage)
    except Exception as e:
        logging.getLogger(__name__).error("storage init failed: %s", e)
    app.state.loop_task = asyncio.create_task(engine.loop())
    app.state.memory_task = asyncio.create_task(memory.backfill(db))  # defaults and embeddings for memories that lack them


@app.on_event("shutdown")
async def shutdown():
    for t in (app.state.index_task, app.state.loop_task):
        t.cancel()
        with suppress(asyncio.CancelledError):
            await t
    client.close()
