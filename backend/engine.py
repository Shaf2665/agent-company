import os
import re
import json
import uuid
import asyncio
import logging
from datetime import datetime, timezone, timedelta
from emergentintegrations.llm.chat import LlmChat, UserMessage, TextDelta, StreamDone
from catalog import MODELS, ROLES, REVIEWED_ROLES, stages_for

log = logging.getLogger("agentos.engine")
MAX_PARALLEL = 3
CONNECTOR_ONLINE_SECS = 90

db = None
running: set = set()


def init(database):
    global db
    db = database


def now():
    return datetime.now(timezone.utc)


def iso(d=None):
    return (d or now()).isoformat()


def uid():
    return uuid.uuid4().hex[:12]


def parse(ts):
    return datetime.fromisoformat(ts) if ts else None


def chat_client(model_id, system, session):
    model_id = model_id if model_id in MODELS else "claude-sonnet-5-5"
    return LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"], session_id=session, system_message=system).with_model(
        MODELS[model_id]["provider"], model_id)


async def llm_complete(model_id, system, prompt):
    out = []
    async for ev in chat_client(model_id, system, uid()).stream_message(UserMessage(text=prompt)):
        if isinstance(ev, TextDelta):
            out.append(ev.content)
        elif isinstance(ev, StreamDone):
            break
    return "".join(out).strip()


def est_tokens(*texts):
    return max(50, sum(len(t or "") for t in texts) // 4)


async def activity(kind, text, agent_id=None, project_id=None):
    await db.activity.insert_one({"id": uid(), "kind": kind, "text": text, "agent_id": agent_id,
                                  "project_id": project_id, "created_at": iso()})


async def post_message(channel_id, sender_type, sender_id, text, meta=None):
    if not channel_id:
        return None
    doc = {"id": uid(), "channel_id": channel_id, "sender_type": sender_type, "sender_id": sender_id,
           "text": text, "meta": meta or {}, "created_at": iso()}
    await db.messages.insert_one(doc)
    doc.pop("_id", None)
    return doc


async def project_channel(project_id):
    ch = await db.channels.find_one({"project_id": project_id, "kind": "project"}, {"_id": 0, "id": 1})
    return ch["id"] if ch else None


async def company():
    ws = await db.workspace.find_one({"id": "main"}, {"_id": 0}) or {}
    return ws.get("company_name", "AgentOS")


# ---------- quotas & cooldown ----------
async def record_usage(agent, tokens, model, kind, project_id=None):
    await db.usage_events.insert_one({"id": uid(), "agent_id": agent["id"], "tokens": tokens, "model": model,
                                      "kind": kind, "project_id": project_id, "created_at": iso(),
                                      "day": now().strftime("%Y-%m-%d")})
    upd = await db.agents.find_one_and_update({"id": agent["id"]}, {"$inc": {"quota_used": tokens, "stats.tokens": tokens}},
                                              return_document=True, projection={"_id": 0})
    if upd and upd["quota_used"] >= upd["quota_limit"]:
        await cooldown(upd["id"], "usage limit reached")


async def cooldown(agent_id, reason):
    agent = await db.agents.find_one({"id": agent_id}, {"_id": 0})
    if not agent or agent["status"] == "cooldown":
        return
    reset_at = parse(agent.get("reset_at")) or now() + timedelta(hours=agent["window_hours"])
    if reset_at <= now():
        reset_at = now() + timedelta(hours=agent["window_hours"])
    await db.agents.update_one({"id": agent_id}, {"$set": {"status": "cooldown", "reset_at": iso(reset_at),
                                                           "cooldown_reason": reason, "current_task_id": None}})
    await activity("cooldown", f"{agent['name']} entered cooldown ({reason}). Resets {reset_at.strftime('%H:%M UTC')}.", agent_id)
    await handoff_tasks(agent)


async def handoff_tasks(agent):
    tasks = await db.tasks.find({"assignee_id": agent["id"], "status": {"$in": ["assigned", "in_progress", "in_review"]}},
                                {"_id": 0}).to_list(100)
    for t in tasks:
        if t["id"] in running:
            continue
        back = "review" if t["status"] == "in_review" else "backlog"
        note = {"at": iso(), "kind": "handoff", "by": agent["name"],
                "text": f"Handed off from {agent['name']} (usage limit). All prior notes and output are preserved for the next agent."}
        await db.tasks.update_one({"id": t["id"]}, {"$set": {"status": back, "assignee_id": None},
                                                     "$push": {"checkpoints": note}, "$inc": {"handoffs": 1}})
        await post_message(await project_channel(t["project_id"]), "system", None,
                           f"Handoff: \"{t['title']}\" released by {agent['name']} (cooldown). The orchestrator will reassign it with full context.")
        await activity("handoff", f"\"{t['title']}\" handed off from {agent['name']}", agent["id"], t["project_id"])


async def restore_quotas():
    for a in await db.agents.find({"reset_at": {"$lte": iso()}}, {"_id": 0}).to_list(200):
        await db.agents.update_one({"id": a["id"]}, {"$set": {
            "quota_used": 0, "reset_at": iso(now() + timedelta(hours=a["window_hours"])),
            "status": "idle" if a["status"] == "cooldown" else a["status"], "cooldown_reason": None}})
        if a["status"] == "cooldown":
            await activity("restore", f"{a['name']} quota reset — back to work.", a["id"])


# ---------- scheduling ----------
async def connector_online(cid):
    c = await db.connectors.find_one({"id": cid}, {"_id": 0, "last_seen": 1})
    return bool(c and c.get("last_seen") and (now() - parse(c["last_seen"])).total_seconds() < CONNECTOR_ONLINE_SECS)


async def choose_agent(role, exclude=(), need_idle=True):
    q = {"status": "idle"} if need_idle else {"status": {"$ne": "cooldown"}}
    agents = await db.agents.find(q, {"_id": 0}).to_list(200)
    best, best_score, best_reason = None, -1e9, ""
    for a in agents:
        if a["id"] in exclude or a.get("enabled") is False:
            continue
        if a.get("runtime") == "connector" and not await connector_online(a.get("connector_id")):
            continue
        remaining = 1 - a["quota_used"] / max(1, a["quota_limit"])
        if remaining < 0.03:
            continue
        load = await db.tasks.count_documents({"assignee_id": a["id"], "status": "assigned"})
        score, why = 0, []
        if a["role"] == role:
            score += 50
            why.append(f"role match ({ROLES[role]['label']})")
        tier = MODELS.get(a.get("model"), {}).get("tier")
        if role in ("architect", "reviewer") and tier == "heavy":
            score += 10
            why.append("strong reasoning model")
        score += remaining * 30 - load * 10 + a.get("stats", {}).get("score", 80) / 10
        why.append(f"{int(remaining * 100)}% quota left")
        if load:
            why.append(f"{load} queued")
        if score > best_score:
            best, best_score, best_reason = a, score, ", ".join(why)
    return best, best_reason


async def tick():
    await restore_quotas()
    if len(running) >= MAX_PARALLEL:
        return
    pids = [p["id"] for p in await db.projects.find({"autopilot": True, "status": "active"}, {"_id": 0, "id": 1}).to_list(100)]
    if not pids:
        return
    tasks = await db.tasks.find({"project_id": {"$in": pids}, "status": {"$in": ["assigned", "backlog", "review"]}},
                                {"_id": 0}).sort([("priority", -1), ("created_at", 1)]).to_list(30)
    for t in tasks:
        if len(running) >= MAX_PARALLEL:
            break
        if t["status"] == "assigned":
            agent = await db.agents.find_one({"id": t["assignee_id"], "status": "idle"}, {"_id": 0})
            reason, mode, new = t.get("assign_reason", "assigned"), "work", "in_progress"
        elif t["status"] == "backlog":
            agent, reason = await choose_agent(t["role"])
            mode, new = "work", "in_progress"
        else:
            agent, reason = await choose_agent("reviewer", exclude=[t.get("author_id")])
            mode, new = "review", "in_review"
        if not agent:
            continue
        claimed = await db.agents.update_one({"id": agent["id"], "status": "idle"},
                                             {"$set": {"status": "working", "current_task_id": t["id"]}})
        if not claimed.modified_count:
            continue
        ok = await db.tasks.update_one({"id": t["id"], "status": t["status"]},
                                       {"$set": {"status": new, "assignee_id": agent["id"], "assign_reason": reason,
                                                 "started_at": iso()}})
        if not ok.modified_count:
            await db.agents.update_one({"id": agent["id"]}, {"$set": {"status": "idle", "current_task_id": None}})
            continue
        running.add(t["id"])
        verb = "reviewing" if mode == "review" else "picked up"
        await activity("assign", f"{agent['name']} {verb} \"{t['title']}\" — {reason}", agent["id"], t["project_id"])
        asyncio.create_task(execute(t["id"], agent["id"], mode))


def work_system(agent, comp):
    r = ROLES[agent["role"]]
    return (f"You are {agent['name']}, the {r['label']} at {comp}, a software company staffed by AI agents. "
            f"Your duty: {r['duty']} You report to the {r['reports_to']}. Work like a senior professional. "
            "Deliver concrete, well-structured output in Markdown, under 450 words. "
            "Only if a decision truly needs the human owner (budget, credentials, scope change, irreversible action), "
            "reply with a single line starting with 'ESCALATE:' followed by your question.")


async def build_prompt(task, project, mode):
    stage = stages_for(project)[project["stage_index"]]
    docs = project.get("docs", [])[-6:]
    ctx = "\n\n".join(f"### {d['title']} (by {d['by']})\n{d['content'][:700]}" for d in docs) or "(none yet)"
    notes = "\n".join(f"- [{c['kind']}] {c.get('by', '')}: {c['text'][:800]}" for c in task.get("checkpoints", [])[-6:]) or "(none)"
    head = (f"PROJECT: {project['name']}\nBRIEF: {project['description']}\nREPO: {project.get('repo_url') or 'n/a'}\n"
            f"CURRENT STAGE: {stage['name']}\n\nSHARED TEAM CONTEXT:\n{ctx}\n\n")
    if mode == "review":
        return head + (f"Review this deliverable for task \"{task['title']}\":\n\n{task.get('output', '')[:5000]}\n\n"
                       "Start your reply with 'VERDICT: APPROVE' or 'VERDICT: CHANGES', then give at most 5 short bullets.")
    return head + (f"YOUR TASK: {task['title']}\n{task['description']}\n\nNOTES, HANDOFFS & FEEDBACK:\n{notes}\n\n"
                   "Continue from any previous progress above. Produce the deliverable now.")


async def execute(task_id, agent_id, mode):
    task = await db.tasks.find_one({"id": task_id}, {"_id": 0})
    agent = await db.agents.find_one({"id": agent_id}, {"_id": 0})
    project = await db.projects.find_one({"id": task["project_id"]}, {"_id": 0})
    try:
        prompt = await build_prompt(task, project, mode)
        system = work_system(agent, await company())
        if agent.get("runtime") == "connector":
            await db.connector_jobs.insert_one({"id": uid(), "connector_id": agent["connector_id"], "task_id": task_id,
                                                "agent_id": agent_id, "mode": mode, "vendor": agent["vendor"],
                                                "model": agent.get("model"), "prompt": system + "\n\n" + prompt,
                                                "status": "queued", "created_at": iso()})
            await activity("connector", f"Job for \"{task['title']}\" sent to {agent['name']}'s machine", agent_id, project["id"])
            return
        out = await llm_complete(agent.get("model"), system, prompt)
        await record_usage(agent, est_tokens(system, prompt, out), agent.get("model"), mode, project["id"])
        await finalize(task_id, agent_id, mode, out)
    except Exception as e:
        log.exception("task failed")
        await db.tasks.update_one({"id": task_id}, {"$set": {"status": "review" if mode == "review" else "backlog", "assignee_id": None},
                                                     "$push": {"checkpoints": {"at": iso(), "kind": "error", "by": agent["name"], "text": str(e)[:300]}}})
        await activity("error", f"{agent['name']} hit an error on \"{task['title']}\": {str(e)[:120]}", agent_id, project["id"])
    finally:
        if agent.get("runtime") != "connector":
            await release(task_id, agent_id)


async def release(task_id, agent_id):
    running.discard(task_id)
    await db.agents.update_one({"id": agent_id, "status": "working"}, {"$set": {"status": "idle", "current_task_id": None}})


async def finalize(task_id, agent_id, mode, out):
    task = await db.tasks.find_one({"id": task_id}, {"_id": 0})
    agent = await db.agents.find_one({"id": agent_id}, {"_id": 0})
    pid = task["project_id"]
    ch = await project_channel(pid)
    if mode == "work":
        if out.strip().upper().startswith("ESCALATE:"):
            q = out.strip()[9:].strip()
            await db.tasks.update_one({"id": task_id}, {"$set": {"status": "blocked"},
                                                         "$push": {"checkpoints": {"at": iso(), "kind": "escalation", "by": agent["name"], "text": q}}})
            await db.approvals.insert_one({"id": uid(), "type": "escalation", "project_id": pid, "task_id": task_id,
                                           "title": f"{agent['name']} needs your decision", "detail": q,
                                           "requested_by": agent_id, "status": "pending", "created_at": iso()})
            await post_message(ch, "agent", agent_id, f"I need a decision from the owner on \"{task['title']}\": {q}")
            await activity("escalation", f"{agent['name']} escalated \"{task['title']}\"", agent_id, pid)
            return
        needs_review = task["role"] in REVIEWED_ROLES
        status = "review" if needs_review else "done"
        await db.tasks.update_one({"id": task_id}, {"$set": {"status": status, "output": out, "author_id": agent_id,
                                                             "assignee_id": None if needs_review else agent_id,
                                                             "completed_at": iso() if status == "done" else None},
                                                     "$push": {"checkpoints": {"at": iso(), "kind": "output", "by": agent["name"], "text": out[:1500]}}})
        await db.projects.update_one({"id": pid}, {"$push": {"docs": {"id": uid(), "task_id": task_id, "stage": task["stage_key"],
                                                                       "title": task["title"], "by": agent["name"], "content": out[:6000], "at": iso()}}})
        await db.agents.update_one({"id": agent_id}, {"$inc": {"stats.tasks_done": 1}})
        tail = " Sending to peer review." if needs_review else ""
        await post_message(ch, "agent", agent_id, f"Finished **{task['title']}**.{tail}\n\n{out[:500]}{'…' if len(out) > 500 else ''}", {"task_id": task_id})
        await activity("complete", f"{agent['name']} completed \"{task['title']}\"", agent_id, pid)
    else:
        approve = "VERDICT: CHANGES" not in out.upper() or task.get("review_rounds", 0) >= 2
        author = await db.agents.find_one({"id": task.get("author_id")}, {"_id": 0, "name": 1, "id": 1}) or {}
        note = {"at": iso(), "kind": "review", "by": agent["name"], "text": out[:1500]}
        await db.agents.update_one({"id": agent_id}, {"$inc": {"stats.reviews": 1}})
        if approve:
            status = "done"
            await db.tasks.update_one({"id": task_id}, {"$set": {"status": "done", "reviewer_id": agent_id, "completed_at": iso(),
                                                                 "assignee_id": task.get("author_id")}, "$push": {"checkpoints": note}})
            await db.agents.update_one({"id": task.get("author_id")}, {"$inc": {"stats.approved": 1}})
            await post_message(ch, "agent", agent_id, f"Reviewed **{task['title']}** by {author.get('name', 'teammate')} — approved.\n\n{out[:300]}")
        else:
            status = "assigned"
            await db.tasks.update_one({"id": task_id}, {"$set": {"status": "assigned", "assignee_id": task.get("author_id"),
                                                                 "reviewer_id": agent_id, "assign_reason": "rework after review"},
                                                         "$push": {"checkpoints": note}, "$inc": {"review_rounds": 1}})
            await db.agents.update_one({"id": task.get("author_id")}, {"$inc": {"stats.rework": 1}})
            await post_message(ch, "agent", agent_id, f"Requested changes on **{task['title']}** from {author.get('name', 'author')}.\n\n{out[:400]}")
        await activity("review", f"{agent['name']} {'approved' if approve else 'requested changes on'} \"{task['title']}\"", agent_id, pid)
    if status == "done":
        await check_stage(pid)


async def check_stage(pid):
    p = await db.projects.find_one({"id": pid}, {"_id": 0})
    stages = stages_for(p)
    stage = stages[p["stage_index"]]
    tasks = await db.tasks.find({"project_id": pid, "stage_key": stage["key"]}, {"_id": 0, "status": 1}).to_list(200)
    if not tasks or any(t["status"] != "done" for t in tasks):
        return
    if await db.approvals.find_one({"project_id": pid, "status": "pending", "type": {"$in": ["stage_gate", "complete"]}}):
        return
    last = p["stage_index"] >= len(stages) - 1
    nxt = None if last else stages[p["stage_index"] + 1]["name"]
    title = f"Mark \"{p['name']}\" complete" if last else f"Approve {stage['name']} → start {nxt}"
    await db.approvals.insert_one({"id": uid(), "type": "complete" if last else "stage_gate", "project_id": pid,
                                   "stage_index": p["stage_index"], "title": title,
                                   "detail": f"All {len(tasks)} tasks in {stage['name']} are done and reviewed. Review the deliverables in the project page, then approve to continue.",
                                   "requested_by": None, "status": "pending", "created_at": iso()})
    await post_message(await project_channel(pid), "system", None, f"Stage **{stage['name']}** complete. Waiting for owner approval to continue.")
    await activity("approval", f"Stage gate opened: {title}", None, pid)


async def start_stage(pid, idx):
    p = await db.projects.find_one({"id": pid}, {"_id": 0})
    stage = stages_for(p)[idx]
    await db.projects.update_one({"id": pid}, {"$set": {"stage_index": idx, "planning": True}})
    planner, _ = await choose_agent("pm", need_idle=False)
    tasks = []
    if planner:
        system = work_system(planner, await company())
        docs = "\n".join(f"- {d['title']}: {d['content'][:300]}" for d in p.get("docs", [])[-5:]) or "(none)"
        prompt = (f"Project: {p['name']}\nBrief: {p['description']}\nPrior deliverables:\n{docs}\n\n"
                  f"We are starting stage '{stage['name']}' ({stage['explain']}).\n"
                  "Break this stage into 2-4 concrete tasks. Valid roles: pm, architect, developer, tester, reviewer, devops. "
                  'Reply ONLY with a JSON array like [{"title": "...", "description": "...", "role": "developer", "priority": 2}].')
        try:
            out = await llm_complete(planner.get("model"), system, prompt)
            await record_usage(planner, est_tokens(system, prompt, out), planner.get("model"), "planning", pid)
            m = re.search(r"\[.*\]", out, re.S)
            tasks = [t for t in json.loads(m.group(0)) if t.get("title")][:4] if m else []
        except Exception:
            log.exception("planning failed")
    if not tasks:
        tasks = [{"title": f"{stage['name']}: {p['name']}", "description": stage["explain"], "role": stage["role"]}]
    for t in tasks:
        await create_task(pid, stage["key"], t["title"], t.get("description", ""), t.get("role") if t.get("role") in ROLES else stage["role"],
                          int(t.get("priority", 2) or 2), planner["id"] if planner else None)
    await db.projects.update_one({"id": pid}, {"$set": {"planning": False}})
    by = planner["name"] if planner else "Orchestrator"
    await post_message(await project_channel(pid), "agent" if planner else "system", planner["id"] if planner else None,
                       f"Kicking off **{stage['name']}**. I created {len(tasks)} tasks:\n" + "\n".join(f"- {t['title']} ({t.get('role', stage['role'])})" for t in tasks))
    await activity("stage", f"{by} started stage {stage['name']} with {len(tasks)} tasks", planner["id"] if planner else None, pid)


async def create_task(pid, stage_key, title, description, role, priority=2, created_by=None):
    doc = {"id": uid(), "project_id": pid, "stage_key": stage_key, "title": title[:160], "description": description,
           "role": role, "priority": priority, "status": "backlog", "assignee_id": None, "author_id": None,
           "reviewer_id": None, "checkpoints": [], "handoffs": 0, "review_rounds": 0, "output": "",
           "created_by": created_by, "created_at": iso()}
    await db.tasks.insert_one(doc)
    doc.pop("_id", None)
    return doc


async def loop():
    for t in await db.tasks.find({"status": {"$in": ["in_progress", "in_review"]}}, {"_id": 0}).to_list(500):
        a = await db.agents.find_one({"id": t.get("assignee_id")}, {"_id": 0, "runtime": 1})
        if a and a.get("runtime") == "connector":
            running.add(t["id"])
            continue
        await db.tasks.update_one({"id": t["id"]}, {"$set": {"status": "review" if t["status"] == "in_review" else "backlog", "assignee_id": None}})
    await db.agents.update_many({"status": "working", "runtime": {"$ne": "connector"}}, {"$set": {"status": "idle", "current_task_id": None}})
    while True:
        try:
            await tick()
        except Exception:
            log.exception("tick failed")
        await asyncio.sleep(5)
