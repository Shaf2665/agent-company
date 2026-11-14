"""The requirement loop: owner -> CEO -> project manager -> team, and back.

A requirement is confirmed by the owner, planned by the project's manager as tasks for the project's team, and re-planned
from each round's one-line summaries until the manager says DONE. The owner approves once, at the end.

Driven from the orchestrator's 5-second pass (engine.tick -> loop.tick). That pass only reads the database; a model is
called only when something happened (confirmation, a finished round, a request for changes), never on a schedule.
"""
import asyncio
import json
import logging
import os
import re
from datetime import timedelta

import engine
from catalog import ROLES, stages_for

log = logging.getLogger("agentos.loop")
MAX_ROUNDS, MAX_TASKS = 5, 5
# seconds before an unfinished (or failed) manager call may be retried: always longer than the slowest possible call
CLAIM_STALE = int(os.environ.get("AGENTOS_CLI_TIMEOUT") or 600) + 300
OPEN = ("draft", "queued", "active", "review")
P = {"_id": 0}


def db():
    return engine.db


async def manager_for(project):
    """The project's manager when it can work, else the CEO standing in, else None (the requirement waits)."""
    for aid in (project.get("pm_id"), (await engine.ceo() or {}).get("id")):
        a = await db().agents.find_one({"id": aid}, P) if aid else None
        if a and a.get("enabled") is not False and a["status"] != "cooldown":
            return a
    return None


async def create_requirement(project_id, title, brief, status="draft", source=None):
    doc = {"id": engine.uid(), "project_id": project_id, "title": title.strip()[:160], "brief": brief.strip()[:6000], "status": status,
           "round": 0, "max_rounds": MAX_ROUNDS, "needs_manager": False, "claim_at": None, "feedback": None, "result": None,
           "source": source, "created_at": engine.iso()}
    await db().requirements.insert_one(doc)
    doc.pop("_id", None)
    return doc


async def confirm(rid):
    """Owner said yes. It starts now, or queues behind the project's current requirement."""
    r = await db().requirements.find_one({"id": rid}, P)
    if not r or r["status"] != "draft":
        return r
    busy = await db().requirements.find_one({"project_id": r["project_id"], "status": {"$in": ["active", "review"]}}, P)
    upd = {"status": "queued" if busy else "active", "needs_manager": not busy, "confirmed_at": engine.iso()}
    await db().requirements.update_one({"id": rid, "status": "draft"}, {"$set": upd})
    await engine.activity("requirement", f"Owner confirmed \"{r['title']}\"" + (" (queued behind the current one)" if busy else ""), None, r["project_id"])
    return {**r, **upd}


async def cancel(rid):
    r = await db().requirements.find_one({"id": rid, "status": {"$in": list(OPEN)}}, P)
    if not r:
        return None
    await db().requirements.update_one({"id": rid}, {"$set": {"status": "cancelled", "needs_manager": False, "finished_at": engine.iso()}})
    # work not yet started is dropped; whatever is running finishes, and nothing further is planned
    await db().tasks.delete_many({"requirement_id": rid, "status": {"$in": ["backlog", "assigned"]}})
    await db().approvals.update_many({"requirement_id": rid, "status": "pending"}, {"$set": {"status": "rejected", "note": "Requirement cancelled"}})
    await engine.activity("requirement", f"Owner cancelled \"{r['title']}\"", None, r["project_id"])
    return {**r, "status": "cancelled"}


async def request_changes(rid, note):
    """The owner (or a declined pull request) wants more: the manager plans one more round, even at the round cap."""
    r = await db().requirements.find_one({"id": rid, "status": {"$in": ["review", "active"]}}, P)
    if not r:
        return None
    upd = {"extra_round": True, "feedback": (note or "The owner asked for changes.")[:2000]}
    if r["status"] == "review":  # nothing is running: the manager is woken now
        upd.update(status="active", needs_manager=True, claim_at=None, approval_id=None)
    # while a round is still running the note waits: the manager reads it when that round ends, never in the middle of one
    await db().requirements.update_one({"id": rid}, {"$set": upd})
    return r


PROTO = r"^[\s>*_#\-]*(?:{})\s*:\**\s*"


def parse_ceo_reply(text):
    """What the CEO asked for at the end of a chat message: {} (just talk), a requirement, a new project, or an error to show.
    Tolerates Markdown around the keywords, which models add no matter what they are told."""
    clean = lambda s: s.strip().strip('"*_`').strip()  # noqa: E731
    req = re.search(PROTO.format("REQUIREMENT") + r"(.+?)\s*\|\s*(.+?)\s*$", text, re.M)
    new = re.search(PROTO.format("NEW PROJECT") + r"(.+?)\s*\|\s*(.+?)\s*$", text, re.M)
    hit = req or new
    if not hit:
        if re.search(r"\b(REQUIREMENT|NEW PROJECT)\s*:", text):
            return {"error": "I wrote a requirement line I could not read back. Nothing was created; ask me to write it again."}
        return {}
    found = re.search(PROTO.format("BRIEF") + r"(.+)", text, re.M | re.S)
    # without a BRIEF line the brief is what the CEO wrote back above the keyword, never the owner's "yes, go ahead"
    brief = found.group(1) if found else text[:hit.start()]
    brief = re.split(PROTO.format("REQUIREMENT|NEW PROJECT"), brief, flags=re.M)[0].strip()
    return {"kind": "requirement" if req else "project", "title": clean(hit.group(1))[:160], "target": clean(hit.group(2)).lstrip("@")[:80],
            "brief": brief[:6000] or clean(hit.group(1))}


def parse_plan(text):
    """('done', result) or ('tasks', [...]). Anything that is neither counts as done, so the loop always ends."""
    text = (text or "").strip()
    done = re.search(r"^\s*DONE:\s*(.+)", text, re.M | re.S)
    if done:
        return "done", done.group(1).strip()[:4000]
    m = re.search(r"\[.*\]", text, re.S)
    try:
        tasks = [t for t in json.loads(m.group(0)) if isinstance(t, dict) and str(t.get("title") or "").strip()] if m else []
    except ValueError:
        tasks = []
    return ("tasks", tasks[:MAX_TASKS]) if tasks else ("done", text[:4000] or "The manager gave no result.")


def summary_of(task):
    m = re.search(r"^\s*SUMMARY:\s*(.+)$", task.get("output") or "", re.M)
    return m.group(1).strip()[:400] if m else (task.get("output") or "").strip()[:300] or "(no output)"


async def summaries(req):
    tasks = await db().tasks.find({"requirement_id": req["id"]}, P).sort("created_at", 1).to_list(200)
    lines = []
    for t in tasks:
        state = "FAILED after three attempts" if t["status"] == "failed" else t["status"]
        lines.append(f"- [round {t.get('round', 1)}] {t['title']} ({ROLES.get(t['role'], {}).get('label', t['role'])}, {state}): {summary_of(t)}")
    return tasks, "\n".join(lines) or "(no tasks yet)"


async def _plan(req):
    """One manager call: plan the next round, or declare the requirement done."""
    rid = req["id"]
    try:
        project = await db().projects.find_one({"id": req["project_id"]}, P)
        manager = await manager_for(project)
        if not manager:  # nobody can plan right now: release the claim (no model was called) and wait
            await db().requirements.update_one({"id": rid}, {"$set": {"claim_at": None, "waiting": "No project manager or CEO is available"}})
            return
        earlier, done_so_far = await summaries(req)
        last = req["round"] >= req.get("max_rounds", MAX_ROUNDS) and not req.get("extra_round")
        team = await db().agents.find({"id": {"$in": project.get("team_ids") or []}}, {"_id": 0, "name": 1, "role": 1}).to_list(50)
        roster = ", ".join(f"{a['name']} ({ROLES[a['role']]['label']})" for a in team) or "you alone"
        checklist = ", ".join(s["name"] for s in stages_for(project))
        prompt = (f"PROJECT: {project['name']}\nPROJECT BRIEF: {project['description'][:1500]}\n\n"
                  f"{await engine.shared_context(project['id'], manager, req['title'] + ' ' + req['brief'])}\n\n"
                  f"REQUIREMENT FROM THE OWNER: {req['title']}\n{req['brief']}\n\nYOUR TEAM: {roster}\n"
                  f"Typical lifecycle to keep in mind (not a script): {checklist}\n\n"
                  f"WORK SO FAR (round {req['round']} of {req.get('max_rounds', MAX_ROUNDS)}):\n{done_so_far}\n\n"
                  + (f"THE OWNER REVIEWED THE RESULT AND ASKED FOR CHANGES: {req['feedback']}\n\n" if req.get("feedback") else ""))
        if last:
            prompt += "This was the final round. Reply with a single line starting 'DONE:' saying what is finished and what is not."
        else:
            prompt += ("You are this project's manager. Decide the next step.\n"
                       f"- If the requirement is met, reply 'DONE: <what was delivered, in a few sentences>'.\n"
                       f"- Otherwise reply ONLY with a JSON array of 1-{MAX_TASKS} new tasks for your team, like "
                       '[{"title": "...", "description": "...", "role": "developer"}]. Valid roles: ' + ", ".join(ROLES) + ". "
                       "Give each task everything its owner needs; they see this project's shared context but not this conversation. "
                       "Never repeat a task that is already listed above.\n"
                       "How your team works, so plan for it:\n"
                       "- All tasks of one round run AT THE SAME TIME. Never put a task in the same round as the work it depends on: "
                       "checking, testing or reviewing something belongs in the round AFTER it was built.\n"
                       "- From the next round on, each teammate is shown the full earlier work on this requirement and the project's files.\n"
                       "- Your team works in text only. They cannot run code, open a browser, deploy or reach a server, so never ask for "
                       "screenshots, live checks or other evidence they cannot produce; ask them to judge the delivered files instead.\n"
                       "- Every finished coding task is already peer-reviewed by a teammate. Do not add rounds only to confirm what is confirmed.\n"
                       "- Reply DONE as soon as the delivered work satisfies the owner's requirement. The owner pays for every round.")
        system = await engine.system_for(manager)
        out = await engine.agent_complete(manager, system, prompt)
        await engine.record_usage(manager, engine.est_tokens(system, prompt, out), manager.get("model"), "planning", project["id"])
        kind, value = parse_plan(out)
        seen = {t["title"].strip().lower() for t in earlier}
        if kind == "tasks":
            if not req.get("feedback"):  # the owner asked for changes: reworking an earlier task under its old title is legitimate
                value = [t for t in value if str(t["title"]).strip().lower() not in seen]
            if last or not value:  # past the cap, or it only repeated itself
                kind, value = "done", "The manager proposed no new work, so the requirement was closed with what is finished above."
        cur = await db().requirements.find_one({"id": rid}, {"_id": 0, "status": 1, "feedback": 1})
        if not cur or cur["status"] != "active":  # cancelled while the manager was thinking
            return
        late = cur.get("feedback") != req.get("feedback")  # the owner asked for changes during this call: the manager has not seen them
        if late and kind == "done":
            await db().requirements.update_one({"id": rid}, {"$set": {"claim_at": None, "needs_manager": True}})
            return
        seen_note = {} if late else {"feedback": None}
        ch = await engine.project_channel(project["id"])
        if kind == "done":
            await db().requirements.update_one({"id": rid}, {"$set": {"status": "review", "result": value, "needs_manager": False, "claim_at": None,
                                                                      "waiting": None, "finished_at": engine.iso(), **seen_note}})
            await engine.post_message(ch, "agent", manager["id"], f"**{req['title']}** is finished from my side.\n\n{value[:800]}")
            await engine.activity("requirement", f"{manager['name']} finished \"{req['title']}\" after {req['round']} round(s)", manager["id"], project["id"])
            return
        rnd = req["round"] + 1
        for t in value:
            role = t.get("role") if t.get("role") in ROLES else "developer"
            doc = await engine.create_task(project["id"], "requirement", str(t["title"]), str(t.get("description") or ""), role, 2, manager["id"])
            await db().tasks.update_one({"id": doc["id"]}, {"$set": {"requirement_id": rid, "round": rnd}})
        await db().requirements.update_one({"id": rid}, {"$set": {"round": rnd, "needs_manager": False, "claim_at": None, "waiting": None,
                                                                  **({} if late else {"extra_round": False}), **seen_note}})
        await engine.post_message(ch, "agent", manager["id"], f"Round {rnd} for **{req['title']}**. I assigned {len(value)} task(s):\n"
                                  + "\n".join(f"- {t['title']} ({t.get('role', 'developer')})" for t in value))
        await engine.activity("requirement", f"{manager['name']} planned round {rnd} of \"{req['title']}\" with {len(value)} task(s)", manager["id"], project["id"])
    except Exception as e:
        # the claim is kept on purpose: the call is retried only once it is stale, never in a tight loop
        log.exception("requirement planning failed")
        await db().requirements.update_one({"id": rid}, {"$set": {"waiting": f"The manager could not plan: {str(e)[:160]}. It will be retried automatically in a few minutes."}})


async def _open_approval(req):
    """The single owner approval, once every pull request of the requirement has been decided."""
    task_ids = [t["id"] async for t in db().tasks.find({"requirement_id": req["id"]}, {"_id": 0, "id": 1})]
    if await db().approvals.find_one({"type": "merge", "status": "pending", "task_id": {"$in": task_ids}}):
        return
    ok = await db().requirements.update_one({"id": req["id"], "status": "review", "approval_id": None}, {"$set": {"approval_id": "opening"}})
    if not ok.modified_count:
        return
    aid = engine.uid()
    try:
        await db().approvals.insert_one({"id": aid, "type": "requirement_done", "project_id": req["project_id"], "requirement_id": req["id"],
                                         "title": f"Approve result: {req['title']}", "detail": (req.get("result") or "")[:3000],
                                         "requested_by": None, "status": "pending", "created_at": engine.iso()})
    except Exception:
        await db().requirements.update_one({"id": req["id"]}, {"$set": {"approval_id": None}})  # try again on the next pass
        raise
    await db().requirements.update_one({"id": req["id"]}, {"$set": {"approval_id": aid}})
    c = await engine.ceo()
    ch = await db().channels.find_one({"kind": "dm", "agent_id": c["id"]}, P) if c else None
    if ch:  # the CEO reports in the owner's chat; the text is the manager's own result, so no extra model call is spent
        p = await db().projects.find_one({"id": req["project_id"]}, {"_id": 0, "name": 1}) or {}
        await engine.post_message(ch["id"], "agent", c["id"], f"**{req['title']}** ({p.get('name', 'project')}) is finished and ready for your approval.\n\n"
                                  f"{(req.get('result') or '')[:1500]}", {"requirement_id": req["id"], "approval_id": aid})


async def tick():
    """Database-only checks; spawns a manager call only when a requirement has something new to act on."""
    reqs = await db().requirements.find({"status": {"$in": ["queued", "active", "review"]}}, P).sort("created_at", 1).to_list(500)
    busy = {r["project_id"] for r in reqs if r["status"] in ("active", "review")}
    live = {p["id"] async for p in db().projects.find({"autopilot": True, "status": "active"}, {"_id": 0, "id": 1})}
    for r in reqs:
        if r["status"] == "review":  # finished work reaches the owner even when autopilot is paused
            if not r.get("approval_id"):
                await _open_approval(r)
            continue
        if r["project_id"] not in live:  # autopilot paused (or project closed): nothing is planned or started
            continue
        if r["status"] == "queued" and r["project_id"] not in busy:  # the earlier requirement is done or cancelled
            busy.add(r["project_id"])
            await db().requirements.update_one({"id": r["id"], "status": "queued"}, {"$set": {"status": "active", "needs_manager": True}})
            r.update(status="active", needs_manager=True)
        if r["status"] != "active":
            continue
        if not r.get("needs_manager") and r["round"] > 0:
            tasks = await db().tasks.find({"requirement_id": r["id"], "round": r["round"]}, {"_id": 0, "status": 1}).to_list(100)
            if all(t["status"] in ("done", "failed") for t in tasks):  # the round is over (also when every task was removed)
                await db().requirements.update_one({"id": r["id"]}, {"$set": {"needs_manager": True}})
                r["needs_manager"] = True
        if r.get("needs_manager"):
            stale = engine.iso(engine.now() - timedelta(seconds=CLAIM_STALE))
            claimed = await db().requirements.update_one(
                {"id": r["id"], "status": "active", "needs_manager": True, "$or": [{"claim_at": None}, {"claim_at": {"$lt": stale}}]},
                {"$set": {"claim_at": engine.iso()}})
            if claimed.modified_count:
                asyncio.create_task(_plan(r))
