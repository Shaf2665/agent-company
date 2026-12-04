import os
import time
import re
import json
import uuid
import asyncio
import logging
from datetime import datetime, timezone, timedelta
import httpx
from catalog import MODELS, ROLES, REVIEWED_ROLES, VENDORS, stages_for
import storage
import github
import cli
import usage_probe
import workspace
import memory
import notify

log = logging.getLogger("agentos.engine")
MAX_PARALLEL = 3
CONNECTOR_ONLINE_SECS = 90
CONNECTOR_JOB_SECS = int(os.environ.get("AGENTOS_CONNECTOR_TIMEOUT") or 1800) + 300  # a job with no result after this is given up

db = None
running: set = set()
jobs: dict = {}  # task id -> the asyncio task running it, so the owner can stop it (removed once finalize starts)
stopping: set = set()  # task ids the owner stopped; any other cancellation is a shutdown
FRESH_SECS = 900  # provider usage older than this is shown "as of" and never pauses or restores anyone
PROBE_EVERY = 300  # seconds between Antigravity usage reads while Antigravity agents exist (no request is spent)
_agy = None  # the last Antigravity usage snapshot (usage_probe.antigravity)
_agy_at = 0.0
_agy_lock = asyncio.Lock()
_agy_fail_at = 0.0
_probe_due = 0.0


def errors_since_owner(checkpoints):
    """Errors since the owner last touched the task: moving a failed task back to the backlog gives it three fresh tries."""
    n = 0
    for c in checkpoints or []:
        n = 0 if c.get("kind") == "owner" else n + (c.get("kind") == "error")
    return n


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


def emergent():
    """The built-in Emergent models are an optional extra: most installs run agents on subscription CLIs or own API keys."""
    try:
        from emergentintegrations.llm import chat
    except ImportError:
        raise RuntimeError("Built-in models need the Emergent extra. Install it with: agentos install --with-emergent") from None
    if not os.environ.get("EMERGENT_LLM_KEY"):
        raise RuntimeError("Built-in models need EMERGENT_LLM_KEY in backend/.env")
    return chat


def chat_client(model_id, system, session):
    model_id = model_id if model_id in MODELS else "claude-sonnet-5-5"
    return emergent().LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"], session_id=session, system_message=system).with_model(
        MODELS[model_id]["provider"], model_id)


async def stream_builtin(model_id, system, prompt, images=None):
    """Yields the text of a built-in model's reply as it streams."""
    c = emergent()
    msg = c.UserMessage(text=prompt, file_contents=[c.ImageContent(image_base64=b) for b in images]) if images else c.UserMessage(text=prompt)
    async for ev in chat_client(model_id, system, uid()).stream_message(msg):
        if isinstance(ev, c.TextDelta):
            yield ev.content
        elif isinstance(ev, c.StreamDone):
            break


async def provider_complete(provider_id, model, system, prompt, images=None):
    pv = await db.providers.find_one({"id": provider_id}, {"_id": 0})
    if not pv:
        raise RuntimeError("Custom provider not found")
    model = model if model and model != "default" else (pv.get("models") or [""])[0]
    headers = {"Authorization": f"Bearer {pv.get('api_key', '')}", "HTTP-Referer": "https://agentos.app", "X-Title": "AgentOS"}
    content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}} for b in images or []]
    async with httpx.AsyncClient(timeout=180) as h:
        r = await h.post(pv["base_url"].rstrip("/") + "/chat/completions", headers=headers,
                         json={"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content if images else prompt}]})
        if images and r.status_code == 400:  # model without vision: retry text-only
            r = await h.post(pv["base_url"].rstrip("/") + "/chat/completions", headers=headers,
                             json={"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
    if r.status_code == 429 or "rate limit" in r.text.lower()[:300]:
        raise QuotaError(f"{pv['name']} rate/usage limit: {r.text[:150]}")
    if r.status_code >= 400:
        raise RuntimeError(f"{pv['name']} error {r.status_code}: {r.text[:200]}")
    return (r.json()["choices"][0]["message"].get("content") or "").strip()


class StoppedError(Exception):
    """The owner stopped the task."""


class QuotaError(Exception):
    pass


async def agent_complete(agent, system, prompt, images=None):
    if agent.get("runtime") == "cli":  # the vendor's own CLI on this machine, on the owner's subscription (text only, no images)
        res = await asyncio.to_thread(cli.run, agent["vendor"], agent.get("model"), system + "\n\n" + prompt, None, agent.get("_key"),
                                    agent["id"] if agent.get("_key") else None)
        if not res["ok"]:
            if res.get("stopped"):
                raise StoppedError(res["error"])
            if res.get("credits_unconfirmed"):  # refuse rather than risk spending AI credits; another agent takes the task
                raise QuotaError("Antigravity could not confirm that AI credits are off for this run, so it was not started. "
                                 "The task goes to another agent; update agy or check its settings.")
            if res["limit_hit"]:
                await cli_usage_apply(agent["vendor"], res, agent=agent)
                raise QuotaError(res["error"])
            raise RuntimeError(res["error"])
        agent["_cli"] = res  # real usage, picked up by record_usage
        return res["text"]
    if agent.get("provider_id"):
        return await provider_complete(agent["provider_id"], agent.get("model"), system, prompt, images)
    return await llm_complete(agent.get("model"), system, prompt, images)


async def llm_complete(model_id, system, prompt, images=None):
    return "".join([t async for t in stream_builtin(model_id, system, prompt, images)]).strip()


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
    res = agent.pop("_cli", None)
    tokens = (res or {}).get("tokens") or tokens
    await db.usage_events.insert_one({"id": uid(), "agent_id": agent["id"], "tokens": tokens, "model": model,
                                      "kind": kind, "project_id": project_id, "created_at": iso(),
                                      "day": now().strftime("%Y-%m-%d"), **({"requests": res["requests"]} if res and res.get("requests") is not None else {})})
    if agent.get("runtime") == "cli":  # subscription CLI: the quota is the vendor's, shared by every agent on it
        await db.agents.update_one({"id": agent["id"]}, {"$inc": {"stats.tokens": tokens}})
        if res:
            await cli_usage_apply(agent["vendor"], {**res, "tokens": tokens}, agent=agent)
        return
    upd = await db.agents.find_one_and_update({"id": agent["id"]}, {"$inc": {"quota_used": tokens, "stats.tokens": tokens}},
                                              return_document=True, projection={"_id": 0})
    if upd and upd["quota_used"] >= upd["quota_limit"]:
        await cooldown(upd["id"], "usage limit reached")


_usage_lock = asyncio.Lock()  # the app is one process; this keeps concurrent tasks from losing each other's counts


async def cli_usage_apply(vendor, res, plan=None, agent=None):
    """One usage record per subscription pool (vendor, signed-in account, pool), mirrored onto that pool's cli agents.
    Antigravity's records come from its own /usage answer (refresh_antigravity), never from counting."""
    if vendor == "antigravity":
        return await _antigravity_result(res, agent)
    async with _usage_lock:
        return await _cli_usage_apply(vendor, res, plan)


async def _account(vendor):
    """The signed-in account. A failed check reuses the last known one rather than splitting one subscription in two;
    a different account signed in means the old numbers no longer apply."""
    acct = await asyncio.to_thread(usage_probe.account, vendor)
    if acct == "unknown":
        last = await db.cli_usage.find_one({"vendor": vendor, "account": {"$nin": ["unknown", None]}}, {"_id": 0, "account": 1},
                                           sort=[("updated_at", -1)])
        return (last or {}).get("account", "unknown")
    # records made before the account was known (migrated ones) become this account's, keeping their numbers
    for u in await db.cli_usage.find({"vendor": vendor, "account": {"$in": ["unknown", None]}}, {"_id": 0, "pool": 1}).to_list(20):
        if await db.cli_usage.find_one({"vendor": vendor, "account": acct, "pool": u.get("pool")}, {"_id": 0, "pool": 1}):
            await db.cli_usage.delete_one({"vendor": vendor, "account": {"$in": ["unknown", None]}, "pool": u.get("pool")})
        else:
            await db.cli_usage.update_one({"vendor": vendor, "account": {"$in": ["unknown", None]}, "pool": u.get("pool")}, {"$set": {"account": acct}})
    await db.cli_usage.delete_many({"vendor": vendor, "account": {"$ne": acct}})  # a different account signed in: its numbers no longer apply
    return acct


async def _cli_usage_apply(vendor, res, plan):
    v = VENDORS[vendor]
    account = await _account(vendor)
    key = {"vendor": vendor, "account": account, "pool": "all"}
    doc = await db.cli_usage.find_one(key, {"_id": 0})
    live = vendor in cli.LIVE
    if not doc or (plan and not live and plan in v["plans"] and plan != doc.get("plan")):
        if live:
            hours = list(v["plans"].values())[0][1]
            doc = {"vendor": vendor, "windows": [], "used": 0, "limit": 100, "unit": "%", "plan": "Subscription", "source": "live",
                   "window_hours": hours, "reset_at": iso(now() + timedelta(hours=hours))}
        else:
            name = plan if plan in v["plans"] else list(v["plans"])[0]
            limit, hours = v["plans"][name]
            unit = v.get("quota_unit", "tokens")
            doc = {"vendor": vendor, "windows": [], "used": (doc or {}).get("used", 0), "limit": limit, "unit": unit, "plan": name,
                   "source": "counted" if unit == "requests" else "estimate", "window_hours": hours,
                   "reset_at": (doc or {}).get("reset_at") or iso(now() + timedelta(hours=hours))}
    if res.get("windows"):
        top = max(res["windows"], key=lambda w: w["used_pct"])
        doc.update(windows=res["windows"], used=top["used_pct"], plan=res.get("plan") or doc["plan"],
                   reset_at=top.get("resets_at") or iso(now() + timedelta(hours=doc["window_hours"])))
    elif parse(doc["reset_at"]) <= now():  # the window has rolled over since we last heard from the CLI
        doc.update(used=0, windows=[], reset_at=iso(now() + timedelta(hours=doc["window_hours"])))
    if not live:
        doc["used"] += (res.get("requests") if doc["unit"] == "requests" else res.get("tokens")) or 0
    doc.update(key, updated_at=iso())
    await db.cli_usage.update_one(key, {"$set": doc}, upsert=True)
    q = {"runtime": "cli", "vendor": vendor}
    await db.agents.update_many(q, {"$set": {"pool": "all", "account": account,
                                             "quota_used": doc["used"], "quota_limit": doc["limit"], "quota_unit": doc["unit"],
                                             "reset_at": doc["reset_at"], "window_hours": doc["window_hours"],
                                             "windows": doc["windows"], "plan": doc["plan"],
                                             "quota_soft": doc["source"] == "estimate"}})
    # an estimated limit is a guess, so it never pauses anyone: only the CLI saying "limit reached" does
    # a call with no new information (hiring, editing, changing plan) only mirrors; it never pauses anyone
    fresh = any(res.get(k) for k in ("windows", "requests", "tokens", "limit_hit"))
    if fresh and ((doc["used"] >= doc["limit"] and doc["source"] != "estimate") or res.get("limit_hit")):
        for a in await db.agents.find({**q, "status": {"$ne": "cooldown"}}, {"_id": 0, "id": 1}).to_list(200):
            await cooldown(a["id"], "subscription limit reached")
    return doc


async def _antigravity_result(res, agent):
    """After an Antigravity run: read its usage again (no request is spent). A limit error the provider's numbers do not
    explain (the agent has no known pool, or its pool is not exhausted) pauses only that agent, briefly."""
    if res.get("limit_hit"):
        await refresh_antigravity(force=True)
        a = await db.agents.find_one({"id": agent["id"]}, {"_id": 0, "id": 1, "status": 1}) if agent else None
        if a and a["status"] != "cooldown":
            await db.agents.update_one({"id": a["id"]}, {"$set": {"reset_at": iso(now() + timedelta(minutes=5))}})
            await cooldown(a["id"], "Antigravity reported a usage limit")
    else:  # after a run, a hire or an edit: read it again so numbers and pools are current (a fresh read is reused for 60 s)
        _keep(asyncio.create_task(refresh_antigravity(force=bool(res.get("tokens")))))


async def refresh_antigravity(force=False):
    """Reads Antigravity's real usage (agy -p /usage, no turn) and applies it. None when it cannot be read: the records keep
    their last values, marked unavailable, and nothing is paused or restored on them."""
    global _agy, _agy_at, _agy_fail_at
    async with _agy_lock:
        age = time.time() - _agy_at
        if _agy and (age < 30 or (not force and age < 60)):  # a read this recent is reused, but still applied (a hire, an edit)
            async with _usage_lock:
                await apply_antigravity(_agy)
            return _agy
        if time.time() - _agy_fail_at < 60:  # a failed read is not retried at once (restores and runs all ask for one)
            return None
        snap = await asyncio.to_thread(usage_probe.antigravity)
        if snap is None:
            _agy, _agy_at, _agy_fail_at = None, 0.0, time.time()
            await db.cli_usage.update_many({"vendor": "antigravity"}, {"$set": {"error": "unavailable"}})
            if usage_probe.disabled_reason() and not await db.activity.find_one({"kind": "usage_probe_off"}, {"_id": 0, "id": 1}):
                await activity("usage_probe_off", usage_probe.disabled_reason())
            return None
        _agy, _agy_at, _agy_fail_at = snap, time.time(), 0.0
        async with _usage_lock:
            await apply_antigravity(snap)
        return snap


def _exhausted(windows):
    return [w for w in windows or [] if (w.get("used_pct") or 0) >= 100]


def _latest_reset(windows, fallback_hours=5):
    resets = [w["resets_at"] for w in windows if w.get("resets_at")]
    return max(resets, key=parse) if resets else iso(now() + timedelta(hours=fallback_hours))


async def apply_antigravity(snap):
    account = await _account("antigravity")
    fresh = (now() - parse(snap["fetched_at"])).total_seconds() < FRESH_SECS
    docs = {}
    for p in snap["pools"]:
        ws = p["windows"]
        resets = [w["resets_at"] for w in ws if w.get("resets_at")]
        doc = {"vendor": "antigravity", "account": account, "pool": p["pool"], "pool_label": p["label"], "models": p["models"],
               "windows": ws, "used": max((w["used_pct"] for w in ws), default=0), "limit": 100, "unit": "%", "plan": "Subscription",
               "source": "live", "window_hours": 5, "reset_at": min(resets, key=parse) if resets else iso(now() + timedelta(hours=5)),
               "fetched_at": snap["fetched_at"], "credits": snap.get("credits"), "error": None, "updated_at": iso()}
        await db.cli_usage.update_one({"vendor": "antigravity", "account": account, "pool": p["pool"]}, {"$set": doc}, upsert=True)
        docs[p["pool"]] = doc
    await db.cli_usage.delete_many({"vendor": "antigravity", "$or": [{"pool": {"$nin": list(docs)}}, {"account": {"$ne": account}}]})
    for a in await db.agents.find({"runtime": "cli", "vendor": "antigravity"}, {"_id": 0}).to_list(200):
        pool = usage_probe.pool_for_model(a.get("model"), snap["pools"], snap.get("labels") or {}, snap.get("default_model"))
        partial = not snap.get("labels") or (a.get("model") in (None, "", "default") and not snap.get("default_model"))
        if pool is None and partial and a.get("pool") in docs:
            pool = a["pool"]  # this read lacked the model list or the default model: keep the pool we knew, never drop to none
        d = docs.get(pool)
        if not d:  # the provider does not say which pool this model draws from: no numbers, never another pool's
            await db.agents.update_one({"id": a["id"]}, {"$set": {"pool": None, "account": account, "windows": [], "quota_used": 0,
                                                                  "quota_limit": 100, "quota_unit": "%", "quota_soft": True, "plan": "Subscription"}})
            continue
        upd = {"pool": pool, "account": account, "windows": d["windows"], "quota_used": d["used"], "quota_limit": 100,
               "quota_unit": "%", "plan": "Subscription", "quota_soft": False, "window_hours": 5}
        if a["status"] != "cooldown":
            upd["reset_at"] = d["reset_at"]
        out = _exhausted(d["windows"])
        if fresh and out and a["status"] != "cooldown":
            upd["reset_at"] = _latest_reset(out)
        await db.agents.update_one({"id": a["id"]}, {"$set": upd})
        if fresh and out and a["status"] != "cooldown":
            await cooldown(a["id"], f"{d['pool_label'] or pool} limit reached")


async def migrate_usage():
    """Usage records from before pools: Antigravity's estimate goes (its real numbers replace it), the rest become pool "all"."""
    if "vendor" in await db.cli_usage.index_information():  # one record per vendor: pools need one per (vendor, account, pool)
        await db.cli_usage.drop_index("vendor")
    await db.cli_usage.delete_many({"vendor": "antigravity", "pool": {"$exists": False}})
    await db.cli_usage.update_many({"pool": {"$exists": False}}, {"$set": {"pool": "all", "account": "unknown"}})
    # Antigravity agents drop the old token estimate until the first real read places them in a pool
    await db.agents.update_many({"runtime": "cli", "vendor": "antigravity", "pool": {"$exists": False}},
                                {"$set": {"pool": None, "windows": [], "quota_used": 0, "quota_limit": 100, "quota_unit": "%",
                                          "plan": "Subscription", "quota_soft": True}})


async def _still_limited(a):
    """(True, until, why) while any window that applies to this agent is still used up, judged on fresh provider data."""
    if a["vendor"] == "antigravity":
        if await refresh_antigravity() is None:
            return True, iso(now() + timedelta(minutes=5)), "Antigravity usage unavailable; checking again shortly"
        a = await db.agents.find_one({"id": a["id"]}, {"_id": 0}) or a
        if not a.get("pool"):
            return False, None, None  # no pool to check: its next task attempt tells
        doc = await db.cli_usage.find_one({"vendor": "antigravity", "pool": a["pool"]}, {"_id": 0}) or {}
    elif a["vendor"] in ("claude_code", "codex"):
        # no zero-cost check exists: wait until every window it last reported as used up has passed its reset time
        doc = await db.cli_usage.find_one({"vendor": a["vendor"], "pool": "all"}, {"_id": 0}, sort=[("updated_at", -1)]) or {}
        doc = {**doc, "windows": [w for w in doc.get("windows") or [] if w.get("resets_at") and parse(w["resets_at"]) > now()]}
    else:
        return False, None, None
    out = _exhausted(doc.get("windows"))
    if not out:
        return False, None, None
    until = max(parse(_latest_reset(out)), now() + timedelta(minutes=5))  # a reset already past but still at 0: check again later
    return True, iso(until), f"{doc.get('pool_label') or 'Subscription'} limit still reached"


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
        if a.get("runtime") == "cli":  # its numbers come from the provider, never from a clock
            if a["status"] != "cooldown":
                continue
            limited, until, why = await _still_limited(a)
            if limited:
                await db.agents.update_one({"id": a["id"]}, {"$set": {"reset_at": until, "cooldown_reason": why}})
                continue
            await db.agents.update_one({"id": a["id"]}, {"$set": {"status": "idle", "cooldown_reason": None,
                                                                  "reset_at": iso(now() + timedelta(hours=a.get("window_hours") or 5))}})
            if a["vendor"] != "antigravity":  # roll its record over and mirror it, or the scheduler still sees 100%
                async with _usage_lock:
                    await _cli_usage_apply(a["vendor"], {}, None)
            await activity("restore", f"{a['name']} has quota again (checked with the provider) — back to work.", a["id"])
            continue
        await db.agents.update_one({"id": a["id"]}, {"$set": {
            "quota_used": 0, "reset_at": iso(now() + timedelta(hours=a["window_hours"])),
            "status": "idle" if a["status"] == "cooldown" else a["status"], "cooldown_reason": None}})
        if a["status"] == "cooldown":
            await activity("restore", f"{a['name']} quota reset — back to work.", a["id"])


# ---------- scheduling ----------
async def connector_online(cid):
    c = await db.connectors.find_one({"id": cid}, {"_id": 0, "last_seen": 1})
    return bool(c and c.get("last_seen") and (now() - parse(c["last_seen"])).total_seconds() < CONNECTOR_ONLINE_SECS)


def team_of(project):
    """The agents allowed to work on a project: its team in requirements mode, everyone (None) in the staged flow."""
    return (project.get("team_ids") or None) if project and project.get("mode") == "requirements" else None


async def choose_agent(role, exclude=(), need_idle=True, team=None):
    q = {"status": "idle"} if need_idle else {"status": {"$ne": "cooldown"}}
    agents = await db.agents.find(q, {"_id": 0}).to_list(200)
    best, best_score, best_reason = None, -1e9, ""
    for a in agents:
        if a["id"] in exclude or a.get("enabled") is False or (team and a["id"] not in team):
            continue
        if a.get("runtime") == "connector" and not await connector_online(a.get("connector_id")):
            continue
        remaining = max(0, 1 - a["quota_used"] / max(1, a["quota_limit"]))
        if remaining < 0.03 and not a.get("quota_soft"):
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
    global _probe_due
    if time.time() >= _probe_due:
        _probe_due = time.time() + PROBE_EVERY
        if await db.agents.find_one({"runtime": "cli", "vendor": "antigravity"}, {"_id": 0, "id": 1}):
            _keep(asyncio.create_task(refresh_antigravity(force=True)))
    await restore_quotas()
    import loop as req_loop  # imported here: loop.py imports this module
    import graph
    await reap_connector_jobs()
    await req_loop.tick()
    await graph.tick(db)  # rebuilds the map of projects whose files changed; never calls a model
    if len(running) >= MAX_PARALLEL:
        return
    projects = {p["id"]: p for p in await db.projects.find({"autopilot": True, "status": "active"},
                                                           {"_id": 0, "id": 1, "mode": 1, "team_ids": 1}).to_list(100)}
    pids = list(projects)
    if not pids:
        return
    tasks = await db.tasks.find({"project_id": {"$in": pids}, "status": {"$in": ["assigned", "backlog", "review"]}},
                                {"_id": 0}).sort([("priority", -1), ("created_at", 1)]).to_list(30)
    active_reqs = {r["id"] async for r in db.requirements.find({"status": "active"}, {"_id": 0, "id": 1})}
    for t in tasks:
        if len(running) >= MAX_PARALLEL:
            break
        if t.get("requirement_id") and t["requirement_id"] not in active_reqs:
            continue  # its requirement was cancelled or is finished: leftovers never start again
        team = team_of(projects[t["project_id"]])
        if team and t["status"] == "assigned" and (t["assignee_id"] not in team or not await db.agents.find_one(
                {"id": t["assignee_id"], "enabled": {"$ne": False}}, {"_id": 0, "id": 1})):
            # its owner left the team or the company: back to the pool instead of waiting for them for ever
            await db.tasks.update_one({"id": t["id"], "status": "assigned"}, {"$set": {"status": "backlog", "assignee_id": None}})
            continue
        if team and t["status"] == "review" and not await db.agents.count_documents(
                {"id": {"$in": team, "$ne": t.get("author_id")}, "enabled": {"$ne": False}}):
            # nobody else on the team can review it any more: finish it rather than block the round
            await db.tasks.update_one({"id": t["id"], "status": "review"}, {"$set": {"status": "done", "completed_at": iso(), "assignee_id": t.get("author_id")},
                                      "$push": {"checkpoints": {"at": iso(), "kind": "review", "by": "Orchestrator",
                                                                "text": "Completed without peer review: nobody else on this project's team can review it."}}})
            continue
        if t["status"] == "assigned":
            agent = await db.agents.find_one({"id": t["assignee_id"], "status": "idle"}, {"_id": 0})
            reason, mode, new = t.get("assign_reason", "assigned"), "work", "in_progress"
        elif t["status"] == "backlog":
            agent, reason = await choose_agent(t["role"], team=team)
            mode, new = "work", "in_progress"
        else:
            agent, reason = await choose_agent("reviewer", exclude=[t.get("author_id")], team=team)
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
        job = jobs[t["id"]] = asyncio.create_task(execute(t["id"], agent["id"], mode))
        # stopped before execute's first line ran: nothing inside it can clean up, so do it here
        job.add_done_callback(lambda j, tid=t["id"], aid=agent["id"], m=mode: j.cancelled() and tid in stopping and _keep(asyncio.create_task(_stopped_early(tid, aid, m))))
        verb = "reviewing" if mode == "review" else "picked up"
        await activity("assign", f"{agent['name']} {verb} \"{t['title']}\" — {reason}", agent["id"], t["project_id"])


async def ceo():
    ws = await db.workspace.find_one({"id": "main"}, {"_id": 0, "ceo_id": 1}) or {}
    return await db.agents.find_one({"id": ws.get("ceo_id")}, {"_id": 0}) if ws.get("ceo_id") else None


def work_system(agent, comp, is_ceo=False):
    r = ROLES[agent["role"]]
    title = f"CEO (and {r['label']})" if is_ceo else r["label"]
    boss = "the human owner" if is_ceo else ("the CEO" if comp.endswith("*") else f"the {r['reports_to']}")
    return (f"You are {agent['name']}, the {title} at {comp.rstrip('*')}, a software company staffed by AI agents. "
            f"Your duty: {r['duty']} You report to {boss}. Work like a senior professional. "
            "Deliver concrete, well-structured output in Markdown, under 450 words. "
            "When you write code, put each file in its own fenced block directly preceded by a line 'File: path/to/file.ext' (repo-relative) — these become commits. "
            "Collaboration tools (put each on its own line at the END of your reply): "
            "'MEMORY: <fact>' saves a durable fact/decision to the team's shared project memory; "
            "'ASK @Name: <question>' asks a teammate, whose answer is shared with the whole team. "
            "Follow the shared SKILLS and use the shared PLUGINS/MCP tools listed in context. "
            "Any live URL in your task is opened in the team's Agent Browser for you; its LIVE PREVIEW (structure, text, colors, fonts) is in your context. "
            "Files you output are saved to the project drive, so HTML/CSS you write can be previewed live by the owner. "
            "Only if a decision truly needs the human owner (budget, credentials, scope change, irreversible action), "
            "reply with a single line starting with 'ESCALATE:' followed by your question.")


async def system_for(agent):
    c = await ceo()
    comp = await company()
    is_ceo = bool(c and c["id"] == agent["id"])
    system = work_system(agent, comp + ("*" if c and not is_ceo else ""), is_ceo)
    # Personal facts about the owner are for the CEO only, and never leave this machine through a connector job.
    if is_ceo and agent.get("runtime") != "connector":
        facts = await db.resources.find({"kind": "personal", "enabled": {"$ne": False}}, {"_id": 0, "content": 1}).sort("updated_at", -1).to_list(30)
        if facts:
            system += ("\n\nABOUT THE OWNER (private; use it to serve them better, never quote it to teammates or put it in deliverables):\n"
                       + "\n".join(f"- {f['content'][:300]}" for f in facts))
    return system


MEM_PINNED, MEM_RELEVANT, MEM_CHARS = 8, 10, 400
RECALL_RE = re.compile(r"^\s*RECALL:\s*(\S.*)$", re.M)  # a recall request on any line, not only the first
VERDICT_RE = re.compile(r"^[\s>#*_`-]*VERDICT[\s*_`]*:[\s*_`]*(APPROVE|CHANGES)", re.I | re.M)  # at a line start, markdown allowed


def verdict(out):
    """'approve', 'changes', or None when the reviewer gave no explicit verdict (never read as approval)."""
    m = VERDICT_RE.search(out or "")
    return m.group(1).lower() if m else None


async def relevant_memory(project_id, query):
    """Pinned memories first, then the ones most relevant to the query. Memory is uncapped; the prompt is not."""
    scope = {"kind": "memory", "enabled": {"$ne": False}, "project_id": {"$in": [None, project_id]}}
    proj = {"_id": 0, "embedding": 0}
    pinned = await db.resources.find({**scope, "pinned": True}, proj).sort("updated_at", -1).to_list(MEM_PINNED)
    seen = [m["id"] for m in pinned]
    rest, _ = await memory.search(db, query, project_ids=[None, project_id], limit=MEM_RELEVANT, exclude=seen)
    if not rest:  # no query, or nothing matched: fall back to the newest
        rest = await db.resources.find({**scope, "id": {"$nin": seen}}, proj).sort("updated_at", -1).to_list(MEM_RELEVANT)
    return pinned + rest


async def shared_context(project_id, agent=None, query=""):
    q = {"enabled": {"$ne": False}, "kind": {"$in": ["skill", "plugin", "mcp"]}, "$or": [{"project_id": None}, {"project_id": project_id}]}
    res = await db.resources.find(q, {"_id": 0}).sort("updated_at", -1).to_list(200)
    mem = await relevant_memory(project_id, query)
    skills = [r for r in res if r["kind"] == "skill"][:8]
    tools = [r for r in res if r["kind"] in ("plugin", "mcp")]
    parts = []
    if mem:
        parts.append("SHARED MEMORY (team-wide, authoritative; the most relevant of everything the company knows):\n"
                     + "\n".join(f"- {m['content'][:MEM_CHARS]}" for m in mem))
    if skills:
        parts.append("SHARED SKILLS (follow these):\n" + "\n".join(f"## {s['name']}\n{s['content'][:700]}" for s in skills))
    if tools:
        parts.append("SHARED PLUGINS & MCP SERVERS:\n" + "\n".join(f"- [{t['kind']}] {t['name']}: {t.get('content', '')[:160]}" for t in tools))
    files = await db.files.find({"project_id": project_id, "is_deleted": False}, {"_id": 0, "versions": 0}).sort("updated_at", -1).to_list(200)
    if agent and files:
        p = await db.projects.find_one({"id": project_id}, {"_id": 0, "folders": 1}) or {}
        mine = [f["path"] for f in p.get("folders", []) if agent["id"] in f.get("agent_ids", [])]
        locked = [f["path"] for f in p.get("folders", []) if f.get("agent_ids") and agent["id"] not in f["agent_ids"]]
        visible = [f for f in files if not any(f["folder"].startswith(x) for x in locked)]
        if mine:
            visible.sort(key=lambda f: not any(f["folder"].startswith(x) for x in mine))
        import graph
        rel = lambda f: f"{f['folder'].strip('/')}/{f['name']}".lstrip("/")  # noqa: E731
        mapped, related = graph.project_map(project_id, {rel(f) for f in visible}, query)
        if mapped:
            # Every file is on the map in one line. Only the files this task needs are shown with their content,
            # plus the ones the map cannot describe (HTML, CSS, data files).
            on_map = {n["file"] for n in graph.load(project_id)["nodes"]}
            parts.append(mapped)
            visible = [f for f in visible if rel(f) in related] + [f for f in visible if rel(f) not in on_map]
        budget, lines = (2000 if mapped else 3500), []
        for f in visible[:40]:
            path = f"{f['folder'].rstrip('/')}/{f['name']}"
            snippet = ""
            if f.get("text_preview") and budget > 0:
                size = min(1200 if mapped and rel(f) in related else 900, budget)
                snippet = "\n```\n" + f["text_preview"][:size] + "\n```"
                budget -= size
            lines.append(f"- {path} (v{f['version']}, by {f.get('updated_by')}){snippet}")
        if mine:
            parts.append("YOUR ASSIGNED FOLDERS: " + ", ".join(mine))
        if lines:
            parts.append(("FILES FOR THIS TASK (the most related ones, and files the map cannot describe):\n" if mapped else "SHARED PROJECT FILES:\n")
                         + "\n".join(lines))
    return "\n\n".join(parts)


async def build_prompt(task, project, mode, agent=None):
    stage = stages_for(project)[project["stage_index"]]
    req = await db.requirements.find_one({"id": task.get("requirement_id")}, {"_id": 0, "title": 1}) if task.get("requirement_id") else None
    where = f"CURRENT REQUIREMENT: {req['title']}" if req else f"CURRENT STAGE: {stage['name']}"
    earlier = ""
    if req and mode == "work":
        # teammates build on each other: the full work of earlier rounds, not a 700-character extract of it
        prev = await db.tasks.find({"requirement_id": task["requirement_id"], "status": "done", "round": {"$lt": task.get("round", 1)}},
                                   {"_id": 0, "title": 1, "output": 1, "round": 1}).sort("completed_at", -1).to_list(3)
        if prev:
            earlier = "EARLIER WORK ON THIS REQUIREMENT (complete, newest first):\n" + "\n\n".join(
                f"### {t['title']} (round {t['round']})\n{(t.get('output') or '')[:3500]}" for t in prev) + "\n\n"
    shared = await shared_context(project["id"], agent, f"{task['title']}\n{task.get('description', '')}")
    if mode == "work":
        from browser import snapshots_for
        live = await snapshots_for(task, project)
        shared += f"\n\n{live}" if live else ""
    team = ", ".join(f"@{a['name']} ({ROLES[a['role']]['label']})" for a in await db.agents.find({}, {"_id": 0, "name": 1, "role": 1}).to_list(50))
    docs = project.get("docs", [])[-3:]  # older relevant work reaches the prompt through memory search, not by pasting it all
    ctx = "\n\n".join(f"### {d['title']} (by {d['by']})\n{d['content'][:700]}" for d in docs) or "(none yet)"
    notes = "\n".join(f"- [{c['kind']}] {c.get('by', '')}: {c['text'][:800]}" for c in task.get("checkpoints", [])[-6:]) or "(none)"
    head = (f"PROJECT: {project['name']}\nBRIEF: {project['description']}\nREPO: {project.get('repo_url') or 'n/a'}\n"
            f"{where}\nTEAM: {team}\n\n{shared}\n\nRECENT DELIVERABLES:\n{ctx}\n\n")
    if mode == "review":
        return head + (f"Review this deliverable for task \"{task['title']}\":\n\n{task.get('output', '')[:5000]}\n\n"
                       "Start your reply with 'VERDICT: APPROVE' or 'VERDICT: CHANGES', then give at most 5 short bullets.")
    return head + earlier + (f"YOUR TASK: {task['title']}\n{task['description']}\n\nNOTES, HANDOFFS & FEEDBACK:\n{notes}\n\n"
                   "Continue from any previous progress above. Produce the deliverable now. "
                   "End with a line 'SUMMARY: <one sentence: what you delivered and the key decision>'; it becomes the team's lasting record of this task."
                   + ("" if not agent or agent.get("runtime") == "connector" else
                      " If you need an earlier decision or past work that is not shown above, reply with ONLY the line "
                      "'RECALL: <your question>' and you will get the matching memories from every project, once."))


async def execute(task_id, agent_id, mode):
    task = await db.tasks.find_one({"id": task_id}, {"_id": 0})
    agent = await db.agents.find_one({"id": agent_id}, {"_id": 0})
    project = await db.projects.find_one({"id": task["project_id"]}, {"_id": 0})
    agent["_key"] = task_id  # lets stop_task end the CLI process
    shutdown = False
    try:
        prompt = await build_prompt(task, project, mode, agent)
        system = await system_for(agent)
        images = []
        from browser import task_urls
        urls = task_urls(task, project)
        if urls or "File:" in (task.get("output") or ""):
            import shots
            images, notes = await shots.capture_for(db, task, project, urls, storage, uid, iso, agent["name"])
            if notes:
                prompt += (f"\n\nSCREENSHOTS of the live pages (real headless-browser renders{', attached as images in this order' if images and agent.get('runtime') not in ('connector', 'cli') else ', saved in the project drive under .agentos/files/screenshots'}):\n{notes}\n"
                           "Use them to judge layout, spacing, alignment, typography, color contrast, visual polish and mobile responsiveness. Point out concrete visual issues.")
                await db.tasks.update_one({"id": task_id}, {"$push": {"checkpoints": {"at": iso(), "kind": "vision", "by": agent["name"], "text": notes}}})
        if agent.get("runtime") == "connector":
            await db.connector_jobs.insert_one({"id": uid(), "connector_id": agent["connector_id"], "task_id": task_id,
                                                "agent_id": agent_id, "mode": mode, "vendor": agent["vendor"],
                                                "model": agent.get("model"), "prompt": system + "\n\n" + prompt,
                                                "project_id": project["id"], "status": "queued", "created_at": iso()})
            await activity("connector", f"Job for \"{task['title']}\" sent to {agent['name']}'s machine", agent_id, project["id"])
            return
        out = await agent_complete(agent, system, prompt, images)
        recall = RECALL_RE.search(out) if mode == "work" else None
        if recall:
            question = recall.group(1).strip()[:500]
            await record_usage(agent, est_tokens(system, prompt, out), agent.get("model"), "recall", project["id"])
            found, _ = await memory.search(db, question, limit=8)  # every project; kind "memory" only, so never personal facts
            names = {p["id"]: p["name"] for p in await db.projects.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(200)}
            lines = "\n".join(f"- [{names.get(m.get('project_id'), 'company-wide')}] {m['content'][:MEM_CHARS]}" for m in found) or "(nothing found)"
            await db.tasks.update_one({"id": task_id}, {"$push": {"checkpoints": {"at": iso(), "kind": "recall", "by": agent["name"],
                                                                                  "text": f"Recalled: {question}\n{lines}"[:1500]}}})
            prompt += f"\n\nRECALL RESULTS for \"{question}\":\n{lines}\n\nNow produce the deliverable. Do not reply with RECALL again."
            out = await agent_complete(agent, system, prompt, images)
            if RECALL_RE.search(out):  # never saved as a deliverable
                await record_usage(agent, est_tokens(system, prompt, out), agent.get("model"), "recall", project["id"])
                raise RuntimeError("asked to recall twice instead of producing the deliverable")
        await record_usage(agent, est_tokens(system, prompt, out) + 1100 * len(images), agent.get("model"), mode, project["id"])
        jobs.pop(task_id, None)  # the point of no return: from here on a Stop cannot undo finished work
        await finalize(task_id, agent_id, mode, out)
    except StoppedError:
        await requeue_stopped(task_id, mode)
    except asyncio.CancelledError:
        if task_id not in stopping:  # shutting down: recover() requeues it at the next start
            shutdown = True
            raise
        await requeue_stopped(task_id, mode)
    except QuotaError as e:
        await db.tasks.update_one({"id": task_id}, {"$set": {"status": "review" if mode == "review" else "backlog", "assignee_id": None},
                                                     "$push": {"checkpoints": {"at": iso(), "kind": "handoff", "by": agent["name"], "text": str(e)[:300]}}})
        await cooldown(agent_id, "provider rate limit")
    except Exception as e:
        log.exception("task failed")
        errors = errors_since_owner(task.get("checkpoints")) + 1
        # a task that keeps failing is given up on instead of burning quota every few seconds (and its round can end)
        back = "failed" if errors >= 3 else "review" if mode == "review" else "backlog"
        await db.tasks.update_one({"id": task_id}, {"$set": {"status": back, "assignee_id": None},
                                                     "$push": {"checkpoints": {"at": iso(), "kind": "error", "by": agent["name"], "text": str(e)[:300]}}})
        await activity("error", f"{agent['name']} hit an error on \"{task['title']}\": {str(e)[:120]}"
                       + (" Gave up after 3 errors: change the task and move it back to the backlog to retry." if back == "failed" else ""), agent_id, project["id"])
    finally:
        if agent.get("runtime") != "connector" and not shutdown:
            await asyncio.shield(release(task_id, agent_id))  # a stop arriving right now must not leave the slot taken


_background = set()


def _keep(t):
    """Holds a reference to a fire-and-forget task so it is not garbage-collected mid-way."""
    _background.add(t)
    t.add_done_callback(_background.discard)
    return t


async def requeue_stopped(task_id, mode):
    # only while still running: a task that already finished, failed or moved on is left as it is
    await db.connector_jobs.update_many({"task_id": task_id, "status": {"$in": ["queued", "running"]}}, {"$set": {"status": "cancelled", "finished_at": iso()}})
    await db.tasks.update_one({"id": task_id, "status": {"$in": ["in_progress", "in_review"]}},
                              {"$set": {"status": "review" if mode == "review" else "backlog", "assignee_id": None},
                                                 "$push": {"checkpoints": {"at": iso(), "kind": "stopped", "by": "Owner",
                                                                           "text": "Stopped by the owner. It went back to the queue."}}})


async def _stopped_early(task_id, agent_id, mode):
    await requeue_stopped(task_id, mode)
    await release(task_id, agent_id)


async def stop_task(task_id):
    """Stops the agent working on a task: kills its CLI process (or cancels the model call, or the machine's job) and puts the
    task back in the queue. Not an error: it does not count towards giving up on the task. False when nothing is running it."""
    if task_id not in running:
        return False
    t = await db.tasks.find_one({"id": task_id}, {"_id": 0, "assignee_id": 1, "status": 1})
    agent = await db.agents.find_one({"id": (t or {}).get("assignee_id")}, {"_id": 0, "id": 1, "runtime": 1}) or {}
    if agent.get("runtime") == "connector":
        stopping.add(task_id)
        job = jobs.get(task_id)
        if job and not job.done():
            job.cancel()  # still preparing the job: it must not reach the machine
        await requeue_stopped(task_id, "review" if t["status"] == "in_review" else "work")
        await release(task_id, agent["id"])
        return True
    job = jobs.get(task_id)
    if not job or job.done():
        return False  # already finishing: its result is being saved
    stopping.add(task_id)
    await asyncio.to_thread(cli.stop, task_id)
    job.cancel()
    return True


async def connector_job_live(job):
    """True while a connector's result may still change the task: the job is still open and the task still waits on that agent."""
    if job.get("status") not in ("queued", "running"):
        return False
    t = await db.tasks.find_one({"id": job["task_id"]}, {"_id": 0, "status": 1, "assignee_id": 1})
    return bool(t) and t["status"] in ("in_progress", "in_review") and t.get("assignee_id") == job["agent_id"]


async def reap_connector_jobs():
    """A machine that went offline mid-job never reports back: free its task, agent and slot instead of holding them for ever."""
    limit = iso(now() - timedelta(seconds=CONNECTOR_JOB_SECS))
    stale = await db.connector_jobs.find({"$or": [{"status": "running", "picked_at": {"$lt": limit}},
                                                  {"status": "queued", "created_at": {"$lt": limit}}]}, {"_id": 0}).to_list(100)
    for job in stale:
        if job["status"] == "queued":  # a busy machine runs one job at a time: wait while it still checks in
            c = await db.connectors.find_one({"id": job["connector_id"]}, {"_id": 0, "last_seen": 1}) or {}
            if c.get("last_seen") and c["last_seen"] >= limit:
                continue
        claimed = await db.connector_jobs.update_one({"id": job["id"], "status": job["status"]}, {"$set": {"status": "expired", "finished_at": iso()}})
        if not claimed.modified_count:
            continue
        t = await db.tasks.find_one({"id": job["task_id"]}, {"_id": 0, "status": 1, "assignee_id": 1, "checkpoints": 1, "title": 1, "project_id": 1})
        if t and t["status"] in ("in_progress", "in_review") and t.get("assignee_id") == job["agent_id"]:
            errors = errors_since_owner(t.get("checkpoints")) + 1
            back = "failed" if errors >= 3 else "review" if t["status"] == "in_review" else "backlog"
            await db.tasks.update_one({"id": job["task_id"]}, {"$set": {"status": back, "assignee_id": None},
                                                               "$push": {"checkpoints": {"at": iso(), "kind": "error", "by": "Orchestrator",
                                                                                         "text": "Got no result from the machine (it may have gone offline). Back in the queue."}}})
            await activity("error", f"No result from the machine for '{t['title']}'; it went back to the queue", job["agent_id"], t["project_id"])
        await db.agents.update_one({"id": job["agent_id"], "status": "working", "current_task_id": job["task_id"]},
                                   {"$set": {"status": "idle", "current_task_id": None}})
        running.discard(job["task_id"])


async def release(task_id, agent_id):
    jobs.pop(task_id, None)
    stopping.discard(task_id)
    running.discard(task_id)
    # only if it is still on this task: by now it may have been given another one
    await db.agents.update_one({"id": agent_id, "status": "working", "current_task_id": task_id}, {"$set": {"status": "idle", "current_task_id": None}})


def weekly_scores(events, now=None, weeks=8):
    """Review results by week, oldest first, for the last `weeks` weeks: [{week_start, reviews, approved, first_pass,
    approval_rate}]. The rate is None for a week with no reviews. `events` carry `at` (ISO), `approved`, `first_pass`."""
    now = now or datetime.now(timezone.utc)
    start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(weeks=weeks - 1)
    rows = [{"week_start": (start + timedelta(weeks=i)).date().isoformat(), "reviews": 0, "approved": 0, "first_pass": 0} for i in range(weeks)]
    for e in events:
        try:
            idx = int((parse(e["at"]) - start).total_seconds() // (7 * 86400))
        except (KeyError, ValueError, TypeError):
            continue
        if 0 <= idx < weeks:
            rows[idx]["reviews"] += 1
            rows[idx]["approved"] += 1 if e.get("approved") else 0
            rows[idx]["first_pass"] += 1 if e.get("first_pass") else 0
    for r in rows:
        r["approval_rate"] = round(100 * r["approved"] / r["reviews"]) if r["reviews"] else None
    return rows


async def finalize(task_id, agent_id, mode, out):
    task = await db.tasks.find_one({"id": task_id}, {"_id": 0})
    agent = await db.agents.find_one({"id": agent_id}, {"_id": 0})
    pid = task["project_id"]
    ch = await project_channel(pid)
    if mode == "work":
        if out.strip().upper().startswith("ESCALATE:"):
            q = out.strip()[9:].strip()
            if await ceo_triage(task, agent, q, ch):
                return
            await db.tasks.update_one({"id": task_id}, {"$set": {"status": "blocked"},
                                                         "$push": {"checkpoints": {"at": iso(), "kind": "escalation", "by": agent["name"], "text": q}}})
            await db.approvals.insert_one({"id": uid(), "type": "escalation", "project_id": pid, "task_id": task_id,
                                           "title": f"{agent['name']} needs your decision", "detail": q,
                                           "requested_by": agent_id, "status": "pending", "created_at": iso()})
            await post_message(ch, "agent", agent_id, f"I need a decision from the owner on \"{task['title']}\": {q}")
            await activity("escalation", f"{agent['name']} escalated \"{task['title']}\"", agent_id, pid)
            return
        # a one-agent company has nobody to peer-review: finish the task instead of waiting forever
        team = team_of(await db.projects.find_one({"id": pid}, {"_id": 0, "mode": 1, "team_ids": 1}))
        solo = not await db.agents.count_documents({"id": {"$ne": agent_id, **({"$in": team} if team else {})}, "enabled": {"$ne": False}})
        needs_review = task["role"] in REVIEWED_ROLES and not solo
        status = "review" if needs_review else "done"
        await db.tasks.update_one({"id": task_id}, {"$set": {"status": status, "output": out, "author_id": agent_id,
                                                             "assignee_id": None if needs_review else agent_id,
                                                             "completed_at": iso() if status == "done" else None},
                                                     "$push": {"checkpoints": {"at": iso(), "kind": "output", "by": agent["name"], "text": out[:1500]}}})
        await db.projects.update_one({"id": pid}, {"$push": {"docs": {"id": uid(), "task_id": task_id, "stage": task["stage_key"],
                                                                       "title": task["title"], "by": agent["name"], "content": out[:6000], "at": iso()}}})
        await db.agents.update_one({"id": agent_id}, {"$inc": {"stats.tasks_done": 1}})
        if solo and task["role"] in REVIEWED_ROLES:
            await db.tasks.update_one({"id": task_id}, {"$push": {"checkpoints": {
                "at": iso(), "kind": "review", "by": "Orchestrator",
                "text": f"Completed without peer review: {agent['name']} is the only agent. Hire a second agent to turn peer review back on."}}})
        await collaborate(task, agent, out, ch)
        try:
            safe = re.sub(r"[^a-z0-9]+", "-", task["title"].lower()).strip("-")[:60] or "deliverable"
            await storage.save_file(db, pid, f"/deliverables/{task['stage_key']}", f"{safe}.md", out.encode(), "text/markdown",
                                    agent["name"], f"{agent['name']}: {task['title']}", uid, iso)
            code = {k: v for k, v in github.extract_files(out, "").items() if k}
            for path, content in list(code.items())[:15]:
                folder, name = ("/" + path.rsplit("/", 1)[0], path.rsplit("/", 1)[1]) if "/" in path else ("/", path)
                ctype = "text/html" if name.endswith((".html", ".htm")) else "text/css" if name.endswith(".css") else "text/plain"
                await storage.save_file(db, pid, folder, name, content.encode(), ctype, agent["name"], f"{agent['name']}: {path} ({task['title'][:50]})", uid, iso)
        except Exception:
            log.exception("deliverable save failed")
        await commit_task_work(task, agent, out)
        if solo and task["role"] in REVIEWED_ROLES:  # after the work is on its branch, so the merge approval sees it
            asyncio.create_task(open_pr(task_id, auto=True))
        tail = " Sending to peer review." if needs_review else ""
        await post_message(ch, "agent", agent_id, f"Finished **{task['title']}**.{tail}\n\n{out[:500]}{'…' if len(out) > 500 else ''}", {"task_id": task_id})
        await activity("complete", f"{agent['name']} completed \"{task['title']}\"", agent_id, pid)
    else:
        v = verdict(out)
        if v is None:  # no explicit verdict: ask for another review once, then the owner decides
            note = {"at": iso(), "kind": "review", "by": agent["name"], "text": f"No verdict given, so this review does not count:\n{out[:800]}"}
            if not task.get("verdict_misses"):
                await db.tasks.update_one({"id": task_id}, {"$set": {"status": "review", "assignee_id": None, "verdict_misses": 1},
                                                             "$push": {"checkpoints": note}})
                await activity("review", f"{agent['name']}'s review of \"{task['title']}\" gave no verdict; asking for another review", agent_id, pid)
            else:
                q = f"Two reviews of \"{task['title']}\" gave no verdict (APPROVE or CHANGES). Check the work and decide."
                await db.tasks.update_one({"id": task_id}, {"$set": {"status": "blocked", "verdict_misses": 0},
                                                             "$push": {"checkpoints": {"$each": [note, {"at": iso(), "kind": "escalation", "by": "Orchestrator", "text": q}]}}})
                await db.approvals.insert_one({"id": uid(), "type": "escalation", "reason": "no_verdict", "project_id": pid, "task_id": task_id,
                                               "title": f"Review of \"{task['title'][:60]}\" needs your decision",
                                               "detail": q + " Approve to accept the work as it is; decline (with a note) to send it back to its author.",
                                               "requested_by": agent_id, "status": "pending", "created_at": iso()})
                await activity("escalation", q, agent_id, pid)
            return
        approve = v == "approve" or task.get("review_rounds", 0) >= 2
        await db.tasks.update_one({"id": task_id}, {"$set": {"verdict_misses": 0}})
        author = await db.agents.find_one({"id": task.get("author_id")}, {"_id": 0, "name": 1, "id": 1}) or {}
        note = {"at": iso(), "kind": "review", "by": agent["name"], "text": out[:1500]}
        await db.agents.update_one({"id": agent_id}, {"$inc": {"stats.reviews": 1}})
        if task.get("author_id"):  # one record per verdict: the data behind the agents' score trends
            await db.evals.insert_one({"id": uid(), "agent_id": task["author_id"], "reviewer_id": agent_id, "task_id": task_id,
                                       "project_id": pid, "verdict": v, "approved": v == "approve",
                                       "first_pass": v == "approve" and not task.get("review_rounds", 0), "at": iso()})
        if approve:
            status = "done"
            await db.tasks.update_one({"id": task_id}, {"$set": {"status": "done", "reviewer_id": agent_id, "completed_at": iso(),
                                                                 "assignee_id": task.get("author_id")}, "$push": {"checkpoints": note}})
            await db.agents.update_one({"id": task.get("author_id")}, {"$inc": {"stats.approved": 1}})
            await post_message(ch, "agent", agent_id, f"Reviewed **{task['title']}** by {author.get('name', 'teammate')} — approved.\n\n{out[:300]}")
            if task["role"] in REVIEWED_ROLES:
                asyncio.create_task(open_pr(task_id, auto=True))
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


def pr_files(output, fallback_path):
    """The files a pull request carries, and the protected ones left out (agent config, hooks, CI, git files): those
    could run with the repository's secrets as soon as the branch exists, before the owner approves anything."""
    files = github.extract_files(output, fallback_path)
    _, protected = workspace.split_protected([p for p in files if p != fallback_path])
    return {k: v for k, v in files.items() if k not in protected}, protected


async def merge_approved(ap):
    """Carries out an approved branch merge. Returns (ok, note). If the branch moved since the review, nothing is merged,
    the approval is marked superseded and a fresh one is opened for the new commit."""
    task = await db.tasks.find_one({"id": ap["task_id"]}, {"_id": 0}) or {}
    p = await db.projects.find_one({"id": ap["project_id"]}, {"_id": 0, "docs": 0}) or {}
    code = p.get("code") or {}
    pid, branch, base = p["id"], ap["branch"], ap["base_branch"]
    try:
        merged, note = await asyncio.to_thread(workspace.merge_branch, pid, branch, ap["head_sha"], base, code.get("source"),
                                               code.get("origin"), f"AgentOS: {task.get('title', 'change')[:80]}")
    except workspace.MergeConflict:
        await db.approvals.update_one({"id": ap["id"]}, {"$set": {"status": "superseded", "decided_at": iso()}})
        await request_merge(ap["task_id"])
        return False, "The base branch changed and no longer merges cleanly. The author was asked to resolve it."
    except workspace.WorkspaceError as e:
        if "changed after it was reviewed" in str(e):
            await db.approvals.update_one({"id": ap["id"]}, {"$set": {"status": "superseded", "decided_at": iso()}})
            await db.tasks.update_one({"id": ap["task_id"]}, {"$set": {"merge_state": None}, "$push": {"checkpoints": {
                "at": iso(), "kind": "git", "by": "Orchestrator", "text": "The branch changed after it was reviewed, so the approval was dropped."}}})
            await request_merge(ap["task_id"])
            return False, "The branch changed after it was reviewed. A new approval was opened for the new commit."
        return False, str(e)[:250]
    await db.tasks.update_one({"id": ap["task_id"]}, {"$set": {"merge_state": "merged", "merge_sha": merged, "pr_state": "merged"},
                                                      "$unset": {"worktree": ""},
                                                      "$push": {"checkpoints": {"at": iso(), "kind": "git", "by": "Owner", "text": note}}})
    await asyncio.to_thread(workspace.remove_worktree, pid, ap["task_id"])
    await activity("git", f"Merged \"{task.get('title', '')}\" into {base}. {note}", None, pid)
    return True, note


async def request_merge(task_id):
    """Opens the owner's merge approval for a task's branch in the project's own repository. The approval records the
    exact reviewed commit; if the branch moves afterwards it no longer applies. The base is merged into the branch first,
    so a conflict goes back to the author instead of to the owner. Returns the approval id, or None."""
    task = await db.tasks.find_one({"id": task_id}, {"_id": 0})
    p = await db.projects.find_one({"id": task["project_id"]}, {"_id": 0, "docs": 0})
    code = p.get("code") or {}
    pid, branch, base = p["id"], task.get("branch"), code.get("base_branch")
    if not (code.get("ready") and branch and task.get("git_checkpoints")):
        return None
    author = await db.agents.find_one({"id": task.get("author_id")}, {"_id": 0}) or {"name": "agent"}
    reviewer = await db.agents.find_one({"id": task.get("reviewer_id")}, {"_id": 0, "name": 1}) or {}

    def work():
        wt = workspace.ensure_worktree(pid, task_id, branch, base)
        head = workspace.sync_base(wt, base)
        stat, _ = workspace.branch_diff(pid, branch, base)
        return head, workspace.base_head(pid, base), stat
    try:
        head, base_sha, stat = await asyncio.to_thread(work)
    except workspace.MergeConflict:
        await db.tasks.update_one({"id": task_id}, {"$push": {"checkpoints": {"at": iso(), "kind": "git", "by": "Orchestrator",
                                  "text": f"The branch conflicts with {base}. A task to resolve the conflicts was created."}}})
        await create_task(pid, task.get("stage_key", "development"), f"Resolve conflicts: {task['title'][:90]}",
                          f"Branch `{branch}` no longer merges cleanly into `{base}`. Redo the change on top of the current {base}.",
                          task.get("role", "developer"), 3, "orchestrator")
        return None
    except Exception as e:
        await db.tasks.update_one({"id": task_id}, {"$push": {"checkpoints": {"at": iso(), "kind": "git", "by": "Orchestrator",
                                  "text": f"Could not prepare the merge: {str(e)[:300]}"}}})
        return None
    await db.approvals.update_many({"type": "merge", "task_id": task_id, "status": "pending"},
                                   {"$set": {"status": "superseded", "decided_at": iso()}})
    flags = task.get("guard_flags") or []
    apid = uid()
    await db.approvals.insert_one({
        "id": apid, "type": "merge", "project_id": pid, "task_id": task_id,
        "title": f"Merge {branch.split('/')[-1][:50]} into {base}: {task['title'][:70]}",
        "detail": (f"{author['name']} finished this on branch `{branch}`"
                   + (f" and {reviewer['name']} approved it" if reviewer.get("name") else "")
                   + f". {len(stat)} file(s) changed (+{sum(s['added'] for s in stat)} / -{sum(s['deleted'] for s in stat)}). "
                   f"Approving merges exactly commit {head[:8]}; if the branch changes first, this approval stops applying."
                   + (f" Protected files changed: {', '.join(flags[:6])}. You must confirm you looked at them." if flags else "")),
        "branch": branch, "head_sha": head, "base_sha": base_sha, "base_branch": base, "files": stat, "guard_flags": flags,
        "requested_by": task.get("author_id"), "status": "pending", "created_at": iso()})
    await db.tasks.update_one({"id": task_id}, {"$set": {"merge_state": "pending", "merge_head": head}})
    ch = await project_channel(pid)
    await post_message(ch, "agent", task.get("author_id"), f"**{task['title']}** is ready on branch `{branch}`. Waiting for your merge approval.")
    await activity("git", f"Merge approval opened for \"{task['title']}\" ({branch})", task.get("author_id"), pid)
    return apid


async def open_pr(task_id, auto=False):
    task = await db.tasks.find_one({"id": task_id}, {"_id": 0})
    p = await db.projects.find_one({"id": task["project_id"]}, {"_id": 0, "docs": 0})
    if (p.get("code") or {}).get("ready") and (p["code"].get("source") in ("local", "new")) and task.get("branch"):
        return await request_merge(task_id)
    if auto and (p.get("auto_pr") is False or not github.token() or not github.parse_repo(p.get("repo_url"))):
        return None
    author = await db.agents.find_one({"id": task.get("author_id")}, {"_id": 0}) or {"name": "agent"}
    reviewer = await db.agents.find_one({"id": task.get("reviewer_id")}, {"_id": 0, "name": 1}) or {}
    slug = re.sub(r"[^a-z0-9]+", "-", task["title"].lower()).strip("-")[:40] or "task"
    branch = f"agentos/{re.sub(r'[^a-z0-9]+', '-', author['name'].lower())}/{slug}-{task_id[:6]}"
    files, left_out = pr_files(task.get("output", ""), f".agentos/deliverables/{task['stage_key']}/{slug}.md")
    reviews = "\n".join(f"- **{c['by']}**: {c['text'][:300]}" for c in task.get("checkpoints", []) if c["kind"] == "review")
    body = (f"Created by **{author['name']}** ({ROLES.get(author.get('role'), {}).get('label', 'agent')}) via AgentOS.\n\n"
            f"**Task:** {task['title']}\n\n{task['description'][:800]}\n\n**Peer review** ({reviewer.get('name', 'n/a')}):\n{reviews or '- n/a'}\n\n"
            f"Files: {', '.join(files)}"
            + (f"\n\nLeft out (protected; add them yourself if you want them): {', '.join(left_out)}" if left_out else ""))
    ch = await project_channel(p["id"])
    try:
        url, num = await github.create_pr(p["repo_url"], branch, f"[AgentOS] {task['title'][:80]}", body, files)
    except Exception as e:
        await db.tasks.update_one({"id": task_id}, {"$set": {"pr_error": str(e)[:200]}})
        await activity("git", f"PR for \"{task['title']}\" failed: {str(e)[:120]}", task.get("author_id"), p["id"])
        if not auto:
            raise
        return None
    await db.tasks.update_one({"id": task_id}, {"$set": {"pr_url": url, "pr_number": num, "pr_branch": branch, "pr_error": None, "pr_state": "open"}})
    if not await db.approvals.find_one({"type": "merge", "task_id": task_id, "status": "pending"}):
        await db.approvals.insert_one({"id": uid(), "type": "merge", "project_id": p["id"], "task_id": task_id,
                                       "title": f"Merge PR #{num}: {task['title'][:80]}",
                                       "detail": f"{author['name']} opened this pull request on `{branch}` after {reviewer.get('name', 'peer')} approved the work. "
                                                 f"Files: {', '.join(list(files)[:8])}. Approve to squash-merge it into the default branch.",
                                       "pr_url": url, "pr_number": num, "requested_by": task.get("author_id"), "status": "pending", "created_at": iso()})
    await post_message(ch, "agent", task.get("author_id"), f"Opened PR #{num} for **{task['title']}** on branch `{branch}`: {url}")
    await activity("git", f"{author['name']} opened PR #{num} for \"{task['title']}\"", task.get("author_id"), p["id"])
    return url


async def add_memory(project_id, content, by):
    return await memory.add(db, "memory", content, project_id, by)


async def collaborate(task, agent, out, ch):
    pid = task["project_id"]
    summary = re.search(r"^\s*SUMMARY:\s*(.+)$", out, re.M)
    if summary:  # the lasting, searchable record of this task
        await memory.add(db, "memory", f"{task['title']}: {summary.group(1).strip()}", pid, agent["name"], mtype="task")
    for fact in re.findall(r"^\s*MEMORY:\s*(.+)$", out, re.M)[:5]:
        if await add_memory(pid, fact, agent["name"]):  # None when the team already knows it
            await activity("memory", f"{agent['name']} added to shared memory: {fact[:80]}", agent["id"], pid)
    for name, q in re.findall(r"^\s*ASK\s+@([\w-]+):\s*(.+)$", out, re.M)[:2]:
        asyncio.create_task(consult(task, agent, name, q, ch))


async def consult(task, asker, name, question, ch):
    peer = await db.agents.find_one({"name": {"$regex": f"^{re.escape(name)}$", "$options": "i"}, "status": {"$ne": "cooldown"}}, {"_id": 0})
    if not peer or peer["id"] == asker["id"]:
        return
    team = team_of(await db.projects.find_one({"id": task["project_id"]}, {"_id": 0, "mode": 1, "team_ids": 1}))
    if team and peer["id"] not in team:  # a project's questions stay inside its team
        return
    try:
        p = await db.projects.find_one({"id": task["project_id"]}, {"_id": 0})
        prompt = (f"Project: {p['name']} — {p['description'][:400]}\n\n{await shared_context(p['id'], peer, question)}\n\n"
                  f"Your teammate {asker['name']} is working on \"{task['title']}\" and asks you: {question}\nAnswer briefly (under 150 words).")
        system = await system_for(peer)
        ans = await agent_complete(peer, system, prompt)
        await record_usage(peer, est_tokens(system, prompt, ans), peer.get("model"), "consult", p["id"])
        await db.tasks.update_one({"id": task["id"]}, {"$push": {"checkpoints": {"at": iso(), "kind": "consult", "by": peer["name"],
                                                                               "text": f"Q from {asker['name']}: {question}\nA: {ans}"}}})
        await post_message(ch, "agent", peer["id"], f"@{asker['name']} re \"{task['title']}\": {ans}")
        await activity("collab", f"{peer['name']} answered {asker['name']}'s question", peer["id"], p["id"])
        for fact in re.findall(r"^\s*MEMORY:\s*(.+)$", ans, re.M)[:3]:
            await add_memory(p["id"], fact, peer["name"])
    except Exception:
        log.exception("consult failed")


async def ceo_triage(task, agent, question, ch):
    c = await ceo()
    if not c or c["id"] == agent["id"] or c["status"] == "cooldown":
        return False
    try:
        prompt = (f"{agent['name']} escalated a question on task \"{task['title']}\": {question}\n\n"
                  f"{await shared_context(task['project_id'], c, question)}\n\nAs CEO, decide it yourself if it is within your authority "
                  "(technical choices, priorities, sequencing, assumptions). Reply 'DECISION: <decision and reasoning>'. "
                  "Only if it needs the human owner (money, credentials, legal, irreversible, major scope) reply 'OWNER: <refined question>'.")
        system = await system_for(c)
        out = await agent_complete(c, system, prompt)
        await record_usage(c, est_tokens(system, prompt, out), c.get("model"), "ceo", task["project_id"])
    except Exception:
        log.exception("ceo triage failed")
        return False
    if "DECISION:" not in out.upper()[:40]:
        return False
    decision = out.split(":", 1)[1].strip()
    await db.tasks.update_one({"id": task["id"]}, {"$set": {"status": "backlog", "assignee_id": None},
                                                   "$push": {"checkpoints": {"at": iso(), "kind": "owner", "by": f"{c['name']} (CEO)",
                                                                             "text": f"CEO decision: {decision[:800]}. Proceed without escalating again."}}})
    await add_memory(task["project_id"], f"CEO decision on '{task['title']}': {decision[:300]}", c["name"])
    await post_message(ch, "agent", c["id"], f"@{agent['name']} I decided your question on **{task['title']}**: {decision[:500]}")
    await activity("ceo", f"CEO {c['name']} resolved an escalation from {agent['name']}", c["id"], task["project_id"])
    return True


async def resolve_no_verdict(task_id, approved, note=None):
    """The owner decides a review that got no verdict: approve accepts the work, decline sends it back to its author."""
    t = await db.tasks.find_one({"id": task_id}, {"_id": 0}) or {}
    cp = {"at": iso(), "kind": "review", "by": "Owner", "text": f"Owner {'approved' if approved else 'asked for changes'}: {note or 'no notes'}"}
    if approved:
        await db.tasks.update_one({"id": task_id}, {"$set": {"status": "done", "completed_at": iso(), "assignee_id": t.get("author_id")},
                                                    "$push": {"checkpoints": cp}})
        if t.get("role") in REVIEWED_ROLES:
            asyncio.create_task(open_pr(task_id, auto=True))
        await check_stage(t["project_id"])
    else:
        await db.tasks.update_one({"id": task_id}, {"$set": {"status": "assigned", "assignee_id": t.get("author_id"), "assign_reason": "rework after owner review"},
                                                    "$push": {"checkpoints": cp}, "$inc": {"review_rounds": 1}})


# ---------- a project's real repository ----------
SEED_SKIP = ("/deliverables", "/screenshots")


async def _drive_seed(pid):
    """The project's text files from the drive (latest versions), to start a new repository with."""
    seed = {}
    for f in await db.files.find({"project_id": pid, "is_deleted": {"$ne": True}}, {"_id": 0}).to_list(500):
        folder = (f.get("folder") or "/").rstrip("/")
        if folder.startswith(SEED_SKIP) or not storage.is_text(f["name"]) or (f.get("size") or 0) > 1_000_000:
            continue
        try:
            data, _ = await storage.get_object(f["storage_path"])
        except Exception:
            continue
        seed[f"{folder}/{f['name']}".lstrip("/")] = data.decode("utf-8", "replace")
    return seed


async def setup_code(pid, source, origin=None, base_branch=None):
    """Gives a project its own repository (GitHub clone, a folder on this machine, or new from the project's files)."""
    origin = workspace.scrub_url(origin) or None  # a token pasted into the address is never stored or shown
    p = await db.projects.find_one({"id": pid}, {"_id": 0, "code": 1}) or {}
    old = p.get("code") or {}
    if old.get("ready") and (old.get("source"), old.get("origin")) != (source, origin):
        raise ValueError(f"This project already has a code home ({old.get('source')}). Reset it first to use another one.")
    seed = await _drive_seed(pid) if source == "new" else None
    token = github.token() if source == "github" else None
    code = {"source": source, "origin": origin, "base_branch": base_branch}
    try:
        r = await asyncio.to_thread(workspace.ensure_repo, pid, source, origin, base_branch, seed, token)
        code.update(base_branch=r["base_branch"], repo_path=r["repo_path"], ready=True, error=None)
    except workspace.WorkspaceError as e:
        code.update(ready=False, error=str(e)[:400])
    await db.projects.update_one({"id": pid}, {"$set": {"code": code}})
    await activity("git", f"Code home {'ready' if code['ready'] else 'failed'}: {source}" + (f" ({code['error'][:120]})" if code.get("error") else ""), None, pid)
    return code


async def commit_task_work(task, agent, out):
    """Writes an agent's File: blocks into the task's own worktree and checkpoints them on the task's branch."""
    p = await db.projects.find_one({"id": task["project_id"]}, {"_id": 0, "code": 1})
    code = (p or {}).get("code") or {}
    files = {k: v for k, v in github.extract_files(out, "").items() if k}
    if not code.get("ready") or not files:
        return
    pid, tid = task["project_id"], task["id"]
    branch = task.get("branch") or workspace.branch_name(agent["name"], task["title"], tid)
    base = code["base_branch"]
    run_no = len(task.get("git_checkpoints") or []) + 1
    message = f"{agent['name']}: {task['title'][:60]} (run {run_no})"

    def work():
        before = workspace.main_repo_hashes(pid)
        wt = workspace.ensure_worktree(pid, tid, branch, base)
        written = workspace.write_files(wt, files)
        sha = workspace.checkpoint(wt, agent["name"], message)
        return wt, written, sha, workspace.guard(wt, base, before, pid)
    try:
        wt, written, sha, flags = await asyncio.to_thread(work)
    except Exception as e:  # never fails or reopens the task: the work is still in its output and the drive
        await db.tasks.update_one({"id": tid}, {"$push": {"checkpoints": {"at": iso(), "kind": "git", "by": "Orchestrator",
                                                                          "text": f"Could not save the work to the repository: {str(e)[:300]}"}}})
        return
    upd = {"$set": {"branch": branch, "worktree": wt, "guard_flags": flags}}
    if sha:
        upd["$push"] = {"git_checkpoints": {"sha": sha, "message": message, "by": agent["name"], "at": iso(), "files": written}}
    await db.tasks.update_one({"id": tid}, upd)
    if flags:
        await activity("guard", f"{agent['name']} changed protected files in \"{task['title']}\": {', '.join(flags[:5])}", agent["id"], pid)


async def reset_code(pid):
    """Removes AgentOS's copy of the project's code and forgets its branches. The owner's original is untouched."""
    if any(t["id"] in running for t in await db.tasks.find({"project_id": pid}, {"_id": 0, "id": 1}).to_list(1000)):
        return False
    await asyncio.to_thread(workspace.reset_repo, pid)
    await db.projects.update_one({"id": pid}, {"$unset": {"code": ""}})
    await db.tasks.update_many({"project_id": pid}, {"$unset": {"branch": "", "worktree": "", "git_checkpoints": "", "guard_flags": ""}})
    await activity("git", "Code home reset: AgentOS's copy of the project was removed", None, pid)
    return True


async def undo_task(tid):
    """Drops the task's last checkpoint (its last run). False when there is nothing to undo or an agent is on it."""
    t = await db.tasks.find_one({"id": tid}, {"_id": 0})
    if not t or tid in running or not t.get("worktree") or not t.get("git_checkpoints"):
        return False
    p = await db.projects.find_one({"id": t["project_id"]}, {"_id": 0, "code": 1})
    base = ((p or {}).get("code") or {}).get("base_branch") or "main"

    def work():
        head = workspace.undo_last(t["worktree"], base)
        if head is None:
            return None, None
        # the branch's flags are re-read; a change to the main repository's .git stays flagged (undo does not revert it)
        now_hashes = workspace.main_repo_hashes(t["project_id"])
        kept = [f for f in t.get("guard_flags") or [] if f.startswith(".git/")]
        return head, sorted(set(workspace.guard(t["worktree"], base, now_hashes, t["project_id"]) + kept))
    try:
        head, flags = await asyncio.to_thread(work)
    except workspace.WorkspaceError:
        return False
    if head is None:
        return False
    await db.tasks.update_one({"id": tid}, {"$set": {"guard_flags": flags}, "$pop": {"git_checkpoints": 1},
                                            "$push": {"checkpoints": {"at": iso(), "kind": "owner", "by": "Owner",
                                                                      "text": f"Undid the last run ({t['git_checkpoints'][-1]['message']})."}}})
    return True


async def check_stage(pid):
    p = await db.projects.find_one({"id": pid}, {"_id": 0})
    if p.get("mode") == "requirements":  # no stage gates: the requirement loop decides what happens next
        return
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
    c = await ceo()
    planner = c if c and c["status"] != "cooldown" else (await choose_agent("pm", need_idle=False))[0]
    tasks = []
    if planner:
        system = await system_for(planner)
        docs = "\n".join(f"- {d['title']}: {d['content'][:300]}" for d in p.get("docs", [])[-5:]) or "(none)"
        prompt = (f"Project: {p['name']}\nBrief: {p['description']}\nPrior deliverables:\n{docs}\n\n"
                  f"We are starting stage '{stage['name']}' ({stage['explain']}).\n"
                  "Break this stage into 2-4 concrete tasks. Valid roles: pm, architect, developer, tester, reviewer, devops. "
                  'Reply ONLY with a JSON array like [{"title": "...", "description": "...", "role": "developer", "priority": 2}].')
        try:
            prompt = prompt.replace("Prior deliverables:", f"{await shared_context(pid, None, stage['name'] + ' ' + p['description'])}\n\nPrior deliverables:")
            out = await agent_complete(planner, system, prompt)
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


async def recover():
    """At startup: work that was running when AgentOS stopped goes back to the queue, with a note saying why.
    Jobs on connector machines keep running there and report back."""
    try:
        await migrate_usage()
    except Exception:  # never let a migration problem stop the scheduler
        log.exception("usage migration failed")
    for t in await db.tasks.find({"status": {"$in": ["in_progress", "in_review"]}}, {"_id": 0}).to_list(500):
        a = await db.agents.find_one({"id": t.get("assignee_id")}, {"_id": 0, "runtime": 1, "name": 1})
        if a and a.get("runtime") == "connector" and await db.connector_jobs.find_one(
                {"task_id": t["id"], "status": {"$in": ["queued", "running"]}}, {"_id": 0, "id": 1}):
            running.add(t["id"])  # still on the machine: it reports back, or the reaper frees it
            continue
        await db.tasks.update_one({"id": t["id"]}, {"$set": {"status": "review" if t["status"] == "in_review" else "backlog", "assignee_id": None},
                                                    "$push": {"checkpoints": {"at": iso(), "kind": "handoff", "by": "Orchestrator",
                                                                              "text": f"AgentOS restarted while {(a or {}).get('name', 'an agent')} was working on this. It went back to the queue."}}})
    await db.agents.update_many({"status": "working", "runtime": {"$ne": "connector"}}, {"$set": {"status": "idle", "current_task_id": None}})


async def loop():
    await recover()
    last_mail = 0
    while True:
        try:
            await tick()
        except Exception:
            log.exception("tick failed")
        if time.time() - last_mail > 30:
            last_mail = time.time()
            try:
                await notify.notify_pending(db)
            except Exception:
                log.exception("notifications failed")
        await asyncio.sleep(5)
