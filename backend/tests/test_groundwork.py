# Phase 1 groundwork for native agents: stopping tasks, retry caps, restart recovery, strict review verdicts,
# the connector job reaper. Run: MONGO_URL=mongodb://localhost:27017 python -m pytest tests/test_groundwork.py -n 0
import asyncio
import os
from datetime import timedelta

import pytest

from test_loop import World, run  # noqa: F401  (World needs MONGO_URL; the module is skipped without it)

pytestmark = pytest.mark.skipif(not os.environ.get("MONGO_URL"), reason="needs MONGO_URL")


async def add_task(w, tid, title, role="developer", status="backlog", project="p1", **extra):
    await w.db.tasks.insert_one({"id": tid, "project_id": project, "title": title, "description": title, "role": role,
                                 "status": status, "stage_key": "build", "priority": 1, "assignee_id": None,
                                 "checkpoints": [], "created_at": w.engine.iso(), **extra})


async def task(w, tid):
    return await w.db.tasks.find_one({"id": tid}, {"_id": 0})


def kinds(t):
    return [c["kind"] for c in t.get("checkpoints", [])]


# ---------- Task 1: stop a running task ----------
def test_stop_a_running_task(monkeypatch, tmp_path):
    async def body(w):
        started = asyncio.Event()

        async def slow(agent, system, prompt, images=None):
            started.set()
            await asyncio.sleep(30)
            return "never"
        monkeypatch.setattr(w.engine, "agent_complete", slow)
        await add_task(w, "t1", "Slow")
        await w.engine.tick()
        await asyncio.wait_for(started.wait(), 5)
        assert "t1" in w.engine.running
        agent_id = (await task(w, "t1"))["assignee_id"]
        assert await w.engine.stop_task("t1") is True
        for _ in range(50):
            if "t1" not in w.engine.running:
                break
            await asyncio.sleep(0.05)
        t = await task(w, "t1")
        assert t["status"] == "backlog" and t["assignee_id"] is None
        assert kinds(t)[-1] == "stopped" and "error" not in kinds(t)
        assert "t1" not in w.engine.running and "t1" not in w.engine.jobs
        assert (await w.db.agents.find_one({"id": agent_id}))["status"] == "idle"
    run(body, monkeypatch, tmp_path)


def test_stop_unknown_task_is_false(monkeypatch, tmp_path):
    async def body(w):
        await add_task(w, "t1", "Idle")
        assert await w.engine.stop_task("t1") is False
        assert await w.engine.stop_task("nope") is False
    run(body, monkeypatch, tmp_path)


def test_stop_a_connector_task(monkeypatch, tmp_path):
    async def body(w):
        await w.db.agents.update_one({"id": "dev"}, {"$set": {"runtime": "connector", "connector_id": "c1", "status": "working",
                                                             "current_task_id": "t1"}})
        await add_task(w, "t1", "Remote", status="in_progress", assignee_id="dev")
        await w.db.connector_jobs.insert_one({"id": "j1", "connector_id": "c1", "task_id": "t1", "agent_id": "dev", "mode": "work",
                                              "status": "running", "created_at": w.engine.iso(), "picked_at": w.engine.iso()})
        w.engine.running.add("t1")
        assert await w.engine.stop_task("t1") is True
        t = await task(w, "t1")
        assert t["status"] == "backlog" and kinds(t)[-1] == "stopped"
        assert (await w.db.connector_jobs.find_one({"id": "j1"}))["status"] == "cancelled"
        assert (await w.db.agents.find_one({"id": "dev"}))["status"] == "idle"
        assert "t1" not in w.engine.running
    run(body, monkeypatch, tmp_path)


def test_stop_before_the_agent_starts(monkeypatch, tmp_path):
    # cancelled between the claim and execute's first line: execute never runs, so nothing inside it can clean up
    async def body(w):
        real_activity = w.engine.activity

        async def stop_at_once(kind, *a, **k):
            if kind == "assign":  # runs inside tick right after the job is created, before execute's first line
                w.engine.stopping.add("t1")
                w.engine.jobs["t1"].cancel()
            return await real_activity(kind, *a, **k)
        monkeypatch.setattr(w.engine, "activity", stop_at_once)
        await add_task(w, "t1", "Quick")
        await w.engine.tick()
        for _ in range(50):
            await asyncio.sleep(0.05)
            if "t1" not in w.engine.running:
                break
        t = await task(w, "t1")
        assert "t1" not in w.engine.running and t["status"] == "backlog" and kinds(t)[-1] == "stopped"
        assert await w.db.agents.count_documents({"status": "working"}) == 0
    run(body, monkeypatch, tmp_path)


# ---------- Task 3: retry cap everywhere, restart recovery with a trace ----------
def test_staged_task_fails_after_three_errors(monkeypatch, tmp_path):
    async def body(w):
        await w.db.projects.insert_one({"id": "p2", "name": "Staged", "description": "", "lifecycle": "sdlc", "stage_index": 0, "docs": [],
                                        "status": "active", "autopilot": True, "mode": "stages"})
        w.fail_titles.add("Broken")
        await add_task(w, "t1", "Broken", project="p2")

        async def failed():
            return (await task(w, "t1"))["status"] == "failed"
        assert await w.settle(failed, turns=120)
        assert kinds(await task(w, "t1")).count("error") == 3
    run(body, monkeypatch, tmp_path)


def test_recover_requeues_with_a_checkpoint(monkeypatch, tmp_path):
    async def body(w):
        await w.db.agents.update_one({"id": "dev"}, {"$set": {"status": "working", "current_task_id": "t1"}})
        await w.db.agents.update_one({"id": "zed"}, {"$set": {"runtime": "connector", "status": "working", "current_task_id": "t2"}})
        await add_task(w, "t1", "Local", status="in_progress", assignee_id="dev")
        await add_task(w, "t2", "Remote", status="in_progress", assignee_id="zed")
        await w.db.connector_jobs.insert_one({"id": "j2", "task_id": "t2", "agent_id": "zed", "status": "running"})
        await w.engine.recover()
        t1, t2 = await task(w, "t1"), await task(w, "t2")
        assert t1["status"] == "backlog" and t1["assignee_id"] is None
        assert kinds(t1)[-1] == "handoff" and "restarted" in t1["checkpoints"][-1]["text"]
        assert (await w.db.agents.find_one({"id": "dev"}))["status"] == "idle"
        assert t2["status"] == "in_progress" and "t2" in w.engine.running
    run(body, monkeypatch, tmp_path)


# ---------- Task 4: a review needs an explicit verdict ----------
def _reviewer(monkeypatch, w, replies):
    async def fake(agent, system, prompt, images=None):
        if "Review this deliverable" in prompt:
            return replies.pop(0)
        return "Done.\nSUMMARY: done"
    monkeypatch.setattr(w.engine, "agent_complete", fake)


def test_review_without_a_verdict_is_escalated(monkeypatch, tmp_path):
    async def body(w):
        _reviewer(monkeypatch, w, ["looks good to me", "yes, nice work"])
        await add_task(w, "t1", "Build it")

        async def blocked():
            return (await task(w, "t1"))["status"] == "done" or await w.db.approvals.count_documents({"task_id": "t1"})
        assert await w.settle(blocked, turns=120)
        assert (await task(w, "t1"))["status"] == "blocked"
        assert await w.db.approvals.count_documents({"type": "escalation", "task_id": "t1", "status": "pending"}) == 1
    run(body, monkeypatch, tmp_path)


def test_one_missing_verdict_gets_another_review(monkeypatch, tmp_path):
    async def body(w):
        _reviewer(monkeypatch, w, ["looks good", "VERDICT: APPROVE\n- fine now"])
        await add_task(w, "t1", "Build it")

        async def done():
            return (await task(w, "t1"))["status"] in ("blocked", "done")
        assert await w.settle(done, turns=120)
        t = await task(w, "t1")
        assert t["status"] == "done" and any("No verdict" in c["text"] for c in t["checkpoints"])
    run(body, monkeypatch, tmp_path)


def test_owner_decides_a_review_without_verdict(monkeypatch, tmp_path):
    async def body(w):
        await add_task(w, "t1", "Build it", status="blocked", author_id="dev")
        await add_task(w, "t2", "Build that", status="blocked", author_id="dev")
        await w.engine.resolve_no_verdict("t1", True, "fine")
        await w.engine.resolve_no_verdict("t2", False, "fix the header")
        t1, t2 = await task(w, "t1"), await task(w, "t2")
        assert t1["status"] == "done" and t1["assignee_id"] == "dev"
        assert t2["status"] == "assigned" and t2["assignee_id"] == "dev" and t2["review_rounds"] == 1
        assert "fix the header" in t2["checkpoints"][-1]["text"]
    run(body, monkeypatch, tmp_path)


# ---------- Task 5: connector job reaper and late results ----------
def test_reaper_frees_a_dead_connector_job(monkeypatch, tmp_path):
    async def body(w):
        old = w.engine.iso(w.engine.now() - timedelta(hours=2))
        await w.db.agents.update_one({"id": "zed"}, {"$set": {"runtime": "connector", "connector_id": "c1", "status": "working", "current_task_id": "t1"}})
        await add_task(w, "t1", "Remote", status="in_progress", assignee_id="zed")
        await add_task(w, "t2", "Fresh", status="in_progress", assignee_id="dev")
        await w.db.connector_jobs.insert_many([
            {"id": "j1", "connector_id": "c1", "task_id": "t1", "agent_id": "zed", "mode": "work", "status": "running", "created_at": old, "picked_at": old},
            {"id": "j2", "connector_id": "c1", "task_id": "t2", "agent_id": "dev", "mode": "work", "status": "running",
             "created_at": w.engine.iso(), "picked_at": w.engine.iso()}])
        w.engine.running.update({"t1", "t2"})
        await w.engine.reap_connector_jobs()
        assert (await w.db.connector_jobs.find_one({"id": "j1"}))["status"] == "expired"
        assert (await w.db.connector_jobs.find_one({"id": "j2"}))["status"] == "running"
        t1 = await task(w, "t1")
        assert t1["status"] == "backlog" and kinds(t1)[-1] == "error" and "no result" in t1["checkpoints"][-1]["text"]
        assert (await w.db.agents.find_one({"id": "zed"}))["status"] == "idle"
        assert "t1" not in w.engine.running and "t2" in w.engine.running
    run(body, monkeypatch, tmp_path)


def test_late_result_is_ignored(monkeypatch, tmp_path):
    async def body(w):
        live = {"status": "running", "task_id": "t1", "agent_id": "zed"}
        await add_task(w, "t1", "Remote", status="in_progress", assignee_id="zed")
        assert await w.engine.connector_job_live(live) is True
        for status in ("expired", "cancelled", "done"):
            assert await w.engine.connector_job_live({**live, "status": status}) is False
        assert await w.engine.connector_job_live({**live, "agent_id": "dev"}) is False
        await w.db.tasks.update_one({"id": "t1"}, {"$set": {"status": "backlog"}})
        assert await w.engine.connector_job_live(live) is False
    run(body, monkeypatch, tmp_path)


# ---------- review fixes ----------
def test_stop_while_finishing_keeps_the_work(monkeypatch, tmp_path):
    # finalize is the point of no return: a Stop that lands while it runs must not requeue finished work
    async def body(w):
        in_finalize = asyncio.Event()
        real_collab = w.engine.collaborate

        async def slow_collab(*a, **k):
            in_finalize.set()
            await asyncio.sleep(0.5)
            return await real_collab(*a, **k)
        monkeypatch.setattr(w.engine, "collaborate", slow_collab)
        await add_task(w, "t1", "Build it")
        await w.engine.tick()
        await asyncio.wait_for(in_finalize.wait(), 5)
        assert await w.engine.stop_task("t1") is False
        for _ in range(40):
            await asyncio.sleep(0.05)
            if "t1" not in w.engine.running:
                break
        t = await task(w, "t1")
        assert t["status"] == "review" and "stopped" not in kinds(t)
    run(body, monkeypatch, tmp_path)


def test_shutdown_cancel_is_not_an_owner_stop(monkeypatch, tmp_path):
    async def body(w):
        started = asyncio.Event()

        async def slow(agent, system, prompt, images=None):
            started.set()
            await asyncio.sleep(30)
        monkeypatch.setattr(w.engine, "agent_complete", slow)
        await add_task(w, "t1", "Slow")
        await w.engine.tick()
        await asyncio.wait_for(started.wait(), 5)
        w.engine.jobs["t1"].cancel()  # what asyncio.run does to leftover tasks at shutdown
        await asyncio.sleep(0.3)
        t = await task(w, "t1")
        assert "stopped" not in kinds(t) and t["status"] == "in_progress"  # recover() requeues it at the next start
        w.engine.running.discard("t1")
    run(body, monkeypatch, tmp_path)


def test_release_never_idles_an_agent_on_another_task(monkeypatch, tmp_path):
    async def body(w):
        await w.db.agents.update_one({"id": "dev"}, {"$set": {"status": "working", "current_task_id": "other"}})
        await w.engine.release("t1", "dev")
        assert (await w.db.agents.find_one({"id": "dev"}))["status"] == "working"
    run(body, monkeypatch, tmp_path)


def test_stop_a_connector_task_before_its_job_exists(monkeypatch, tmp_path):
    async def body(w):
        building = asyncio.Event()
        real_build = w.engine.build_prompt

        async def slow_build(*a, **k):
            building.set()
            await asyncio.sleep(0.5)
            return await real_build(*a, **k)
        monkeypatch.setattr(w.engine, "build_prompt", slow_build)
        await w.db.agents.update_many({}, {"$set": {"runtime": "connector", "connector_id": "c1"}})
        await w.db.connectors.insert_one({"id": "c1", "last_seen": w.engine.iso()})
        await add_task(w, "t1", "Remote")
        await w.engine.tick()
        await asyncio.wait_for(building.wait(), 5)
        assert await w.engine.stop_task("t1") is True
        await asyncio.sleep(1)
        assert await w.db.connector_jobs.count_documents({"task_id": "t1", "status": {"$in": ["queued", "running"]}}) == 0
        assert (await task(w, "t1"))["status"] == "backlog"
    run(body, monkeypatch, tmp_path)


def test_queued_job_on_a_busy_online_machine_is_kept(monkeypatch, tmp_path):
    async def body(w):
        old = w.engine.iso(w.engine.now() - timedelta(hours=2))
        await w.db.connectors.insert_many([{"id": "busy", "last_seen": w.engine.iso(w.engine.now() - timedelta(minutes=20))},
                                           {"id": "gone", "last_seen": old}])
        await w.db.connector_jobs.insert_many([
            {"id": "j1", "connector_id": "busy", "task_id": "t1", "agent_id": "zed", "mode": "work", "status": "queued", "created_at": old},
            {"id": "j2", "connector_id": "gone", "task_id": "t2", "agent_id": "zed", "mode": "work", "status": "queued", "created_at": old}])
        await w.engine.reap_connector_jobs()
        assert (await w.db.connector_jobs.find_one({"id": "j1"}))["status"] == "queued"
        assert (await w.db.connector_jobs.find_one({"id": "j2"}))["status"] == "expired"
    run(body, monkeypatch, tmp_path)


def test_recover_requeues_a_connector_task_without_a_job(monkeypatch, tmp_path):
    async def body(w):
        await w.db.agents.update_one({"id": "zed"}, {"$set": {"runtime": "connector", "status": "working", "current_task_id": "t3"}})
        await add_task(w, "t3", "Never sent", status="in_progress", assignee_id="zed")
        await w.engine.recover()
        assert (await task(w, "t3"))["status"] == "backlog" and "t3" not in w.engine.running
    run(body, monkeypatch, tmp_path)


def test_owner_retry_resets_the_error_count(monkeypatch, tmp_path):
    async def body(w):
        cps = [{"kind": "error"}] * 3 + [{"kind": "owner"}, {"kind": "error"}]
        assert w.engine.errors_since_owner(cps) == 1
        assert w.engine.errors_since_owner([{"kind": "error"}] * 2) == 2
    run(body, monkeypatch, tmp_path)
