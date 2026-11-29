# The requirement loop (owner -> CEO -> project manager -> team). Needs MongoDB; uses and drops its own database.
# Run: MONGO_URL=mongodb://localhost:27017 python -m pytest tests/test_loop.py -n 0
import asyncio
import json
import os
from datetime import timedelta

import pytest

from test_memory import stub_embed

pytestmark = pytest.mark.skipif(not os.environ.get("MONGO_URL"), reason="needs MONGO_URL")
DB = "agentos_test_loop"


class World:
    """A company with a CEO, a project manager, one developer on the team and one developer outside it."""

    def __init__(self):
        self.manager_replies, self.manager_prompts, self.fail_titles, self.manager_error = [], [], set(), None

    async def start(self, monkeypatch, tmp_path):
        from motor.motor_asyncio import AsyncIOMotorClient
        from pymongo import IndexModel
        import engine
        import loop
        import memory
        monkeypatch.delenv("EMERGENT_LLM_KEY", raising=False)
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.setenv("AGENTOS_DATA_DIR", str(tmp_path))
        self.client = AsyncIOMotorClient(os.environ["MONGO_URL"])
        await self.client.drop_database(DB)
        self.db = db = self.client[DB]
        await db.resources.create_indexes([IndexModel([("content", "text"), ("name", "text")], name="text")])
        monkeypatch.setattr(memory, "embed_sync", stub_embed)
        monkeypatch.setattr(memory, "_model_failed", False)
        memory.invalidate()
        engine.init(db)
        engine.running.clear()
        engine.jobs.clear()
        engine.stopping.clear()
        self.engine, self.loop = engine, loop
        base = {"vendor": "codex", "runtime": "builtin", "model": "x", "status": "idle", "enabled": True, "quota_used": 0, "quota_limit": 10**9,
                "window_hours": 5, "reset_at": engine.iso(engine.now() + timedelta(hours=5)), "stats": {}}
        await db.agents.insert_many([{**base, "id": "ceo", "name": "Ada", "role": "pm"}, {**base, "id": "pm", "name": "Pia", "role": "pm"},
                                     {**base, "id": "dev", "name": "Linus", "role": "developer"}, {**base, "id": "zed", "name": "Zed", "role": "developer"}])
        await db.workspace.insert_one({"id": "main", "company_name": "TestCo", "ceo_id": "ceo"})
        await db.channels.insert_many([{"id": "ceo-dm", "kind": "dm", "agent_id": "ceo"}, {"id": "ch1", "kind": "project", "project_id": "p1"}])
        await db.projects.insert_one({"id": "p1", "name": "Alpha", "description": "A booking app", "lifecycle": "sdlc", "stage_index": 0, "docs": [],
                                      "status": "active", "autopilot": True, "mode": "requirements", "pm_id": "pm", "team_ids": ["pm", "dev"]})

        async def fake(agent, system, prompt, images=None):
            if "REQUIREMENT FROM THE OWNER" in prompt:
                self.manager_prompts.append(prompt)
                if self.manager_error:
                    raise RuntimeError(self.manager_error)
                reply = self.manager_replies.pop(0) if self.manager_replies else "DONE: nothing more to do"
                return reply(len(self.manager_prompts)) if callable(reply) else reply
            if "Review this deliverable" in prompt:
                return "VERDICT: APPROVE\n- fine"
            title = prompt.split("YOUR TASK: ")[1].splitlines()[0]
            if title in self.fail_titles:
                raise RuntimeError("model exploded")
            return f"Work on {title}.\nSUMMARY: finished {title} cleanly"
        monkeypatch.setattr(engine, "agent_complete", fake)
        return self

    async def req(self, title="Add online payments", status="draft"):
        return await self.loop.create_requirement("p1", title, f"The owner wants: {title}.", status)

    async def get(self, rid):
        return await self.db.requirements.find_one({"id": rid}, {"_id": 0})

    async def settle(self, until, turns=80):
        for _ in range(turns):
            await self.engine.tick()
            await asyncio.sleep(0.05)
            if await until():
                return True
        return False

    async def status_is(self, rid, status):
        return (await self.get(rid))["status"] == status

    async def stop(self):
        await asyncio.sleep(0.1)
        await self.client.drop_database(DB)


def tasks_json(*titles, role="developer"):
    return json.dumps([{"title": t, "description": f"Do {t}", "role": role} for t in titles])


def run(coro_fn, monkeypatch, tmp_path):
    async def main():
        w = await World().start(monkeypatch, tmp_path)
        try:
            await coro_fn(w)
        finally:
            await w.stop()
    asyncio.run(main())


def test_full_loop_to_final_approval(monkeypatch, tmp_path):
    async def scenario(w):
        r = await w.req()
        await w.engine.tick()
        assert w.manager_prompts == [] and await w.db.tasks.count_documents({}) == 0      # nothing starts before the owner confirms
        w.manager_replies = [tasks_json("Design the checkout", "Build the checkout"), tasks_json("Write the release note", role="pm"), "DONE: Payments are live with a checkout page."]
        await w.loop.confirm(r["id"])
        assert await w.settle(lambda: w.status_is(r["id"], "review"))
        tasks = await w.db.tasks.find({"requirement_id": r["id"]}, {"_id": 0}).to_list(50)
        assert sorted((t["title"], t["round"]) for t in tasks) == [("Build the checkout", 1), ("Design the checkout", 1), ("Write the release note", 2)]
        assert all(t["status"] == "done" for t in tasks)
        assert {t["author_id"] for t in tasks} <= {"pm", "dev"} and {t.get("reviewer_id") for t in tasks} <= {"pm", "dev", None}   # never the outsider
        assert "finished Build the checkout cleanly" in w.manager_prompts[1] and "YOUR TEAM: Pia (Project Manager), Linus (Developer)" in w.manager_prompts[0]
        assert len(w.manager_prompts) == 3 and (await w.get(r["id"]))["round"] == 2
        assert "run AT THE SAME TIME" in w.manager_prompts[0] and "text only" in w.manager_prompts[0]
        # a round-2 teammate is shown the complete round-1 work, not a short extract
        t2 = await w.db.tasks.find_one({"title": "Write the release note"}, {"_id": 0})
        p2 = await w.engine.build_prompt(t2, await w.db.projects.find_one({"id": "p1"}, {"_id": 0}), "work", {"id": "pm", "name": "Pia", "role": "pm", "runtime": "builtin"})
        assert "EARLIER WORK ON THIS REQUIREMENT" in p2 and "Work on Build the checkout." in p2 and "Work on Design the checkout." in p2
        t1 = await w.db.tasks.find_one({"title": "Build the checkout"}, {"_id": 0})
        assert "EARLIER WORK" not in await w.engine.build_prompt(t1, await w.db.projects.find_one({"id": "p1"}, {"_id": 0}), "work", {"id": "dev", "name": "Linus", "role": "developer", "runtime": "builtin"})
        await w.settle(lambda: w.db.approvals.find_one({"type": "requirement_done"}), turns=5)
        ap = await w.db.approvals.find_one({"type": "requirement_done", "requirement_id": r["id"], "status": "pending"})
        assert ap and "Payments are live" in ap["detail"]
        report = await w.db.messages.find_one({"channel_id": "ceo-dm", "sender_id": "ceo"})
        assert report and "ready for your approval" in report["text"] and report["meta"]["requirement_id"] == r["id"]
        for _ in range(3):
            await w.engine.tick()
        assert await w.db.approvals.count_documents({"type": "requirement_done"}) == 1 and len(w.manager_prompts) == 3   # nothing repeats
        # the owner asks for changes: one more round, with their note
        w.manager_replies = [tasks_json("Add a refund button"), "DONE: Refunds added."]
        await w.loop.request_changes(r["id"], "Please add a refund button")
        assert await w.settle(lambda: w.status_is(r["id"], "review"))
        assert "Please add a refund button" in w.manager_prompts[3] and (await w.get(r["id"]))["result"] == "Refunds added."
    run(scenario, monkeypatch, tmp_path)


def test_round_cap_and_runaway_guards(monkeypatch, tmp_path):
    async def scenario(w):
        r = await w.req()
        w.manager_replies = [lambda n: tasks_json(f"Step {n}", role="pm")] * 10      # a manager that never says DONE
        await w.loop.confirm(r["id"])
        assert await w.settle(lambda: w.status_is(r["id"], "review"), turns=200)
        final = await w.get(r["id"])
        assert final["round"] == 5 and await w.db.tasks.count_documents({"requirement_id": r["id"]}) == 5
        assert "This was the final round" in w.manager_prompts[-1] and "no new work" in final["result"]
    run(scenario, monkeypatch, tmp_path)


def test_malformed_and_repeated_plans_end_the_loop(monkeypatch, tmp_path):
    async def scenario(w):
        a = await w.req("First")
        w.manager_replies = ["I think we should talk about this more."]
        await w.loop.confirm(a["id"])
        assert await w.settle(lambda: w.status_is(a["id"], "review"))
        assert (await w.get(a["id"]))["result"].startswith("I think we should talk")
        await w.db.requirements.update_one({"id": a["id"]}, {"$set": {"status": "done"}})
        b = await w.req("Second")
        w.manager_replies = [tasks_json("Write the page", role="pm"), tasks_json("write the page ", role="pm")]   # repeats itself
        await w.loop.confirm(b["id"])
        assert await w.settle(lambda: w.status_is(b["id"], "review"))
        assert await w.db.tasks.count_documents({"requirement_id": b["id"]}) == 1
    run(scenario, monkeypatch, tmp_path)


def test_one_requirement_at_a_time_and_cancel(monkeypatch, tmp_path):
    async def scenario(w):
        a, b = await w.req("First"), await w.req("Second")
        w.manager_replies = [tasks_json("Task for first", role="pm"), "DONE: first done", tasks_json("Task for second", role="pm")]
        await w.loop.confirm(a["id"])
        await w.loop.confirm(a["id"])                                  # confirming twice changes nothing
        assert (await w.loop.confirm(b["id"]))["status"] == "queued"
        assert await w.settle(lambda: w.status_is(a["id"], "review"))
        assert (await w.get(b["id"]))["status"] == "queued" and len(w.manager_prompts) == 2
        await w.db.requirements.update_one({"id": a["id"]}, {"$set": {"status": "done"}})   # the owner approved it
        assert await w.settle(lambda: w.db.tasks.find_one({"requirement_id": b["id"]}))
        await w.loop.cancel(b["id"])
        for _ in range(10):
            await w.engine.tick()
            await asyncio.sleep(0.05)
        assert (await w.get(b["id"]))["status"] == "cancelled" and len(w.manager_prompts) == 3   # nothing further is planned
        assert not await w.db.tasks.find_one({"requirement_id": b["id"], "status": {"$in": ["backlog", "assigned"]}})
    run(scenario, monkeypatch, tmp_path)


def test_failed_manager_call_is_not_retried_in_a_tight_loop(monkeypatch, tmp_path):
    async def scenario(w):
        r = await w.req()
        w.manager_error = "provider down"
        await w.loop.confirm(r["id"])
        for _ in range(15):
            await w.engine.tick()
            await asyncio.sleep(0.03)
        assert len(w.manager_prompts) == 1 and "retried automatically" in (await w.get(r["id"]))["waiting"]
        # a stale claim (also what a server restart mid-call leaves behind) is picked up again
        w.manager_error = None
        w.manager_replies = ["DONE: recovered"]
        await w.db.requirements.update_one({"id": r["id"]}, {"$set": {"claim_at": w.engine.iso(w.engine.now() - timedelta(seconds=w.loop.CLAIM_STALE + 60))}})
        assert await w.settle(lambda: w.status_is(r["id"], "review"))
        assert len(w.manager_prompts) == 2
    run(scenario, monkeypatch, tmp_path)


def test_task_that_keeps_failing_ends_its_round(monkeypatch, tmp_path):
    async def scenario(w):
        r = await w.req()
        w.fail_titles = {"Impossible task"}
        w.manager_replies = [tasks_json("Impossible task", "Easy task", role="pm"), "DONE: delivered the easy part"]
        await w.loop.confirm(r["id"])
        assert await w.settle(lambda: w.status_is(r["id"], "review"), turns=200)
        bad = await w.db.tasks.find_one({"title": "Impossible task"})
        assert bad["status"] == "failed" and sum(c["kind"] == "error" for c in bad["checkpoints"]) == 3
        assert "FAILED after three attempts" in w.manager_prompts[1]
    run(scenario, monkeypatch, tmp_path)


def test_ceo_stands_in_and_staged_projects_are_untouched(monkeypatch, tmp_path):
    async def scenario(w):
        await w.db.agents.update_one({"id": "pm"}, {"$set": {"status": "cooldown"}})
        assert (await w.loop.manager_for(await w.db.projects.find_one({"id": "p1"})))["id"] == "ceo"
        await w.db.agents.update_one({"id": "ceo"}, {"$set": {"status": "cooldown"}})
        r = await w.req()
        await w.loop.confirm(r["id"])
        for _ in range(5):
            await w.engine.tick()
            await asyncio.sleep(0.03)
        assert w.manager_prompts == [] and "available" in (await w.get(r["id"]))["waiting"]      # it waits, nobody is called
        # staged flow: a finished stage still opens its gate; a requirements project never does
        await w.db.projects.insert_one({"id": "old", "name": "Legacy", "description": "x", "lifecycle": "sdlc", "stage_index": 0, "docs": [], "status": "active"})
        await w.db.tasks.insert_many([{"id": "t-old", "project_id": "old", "stage_key": "requirements", "status": "done"},
                                      {"id": "t-new", "project_id": "p1", "stage_key": "requirements", "status": "done"}])
        await w.engine.check_stage("old")
        await w.engine.check_stage("p1")
        assert [a["project_id"] async for a in w.db.approvals.find({"type": "stage_gate"})] == ["old"]
        assert w.engine.team_of({"mode": "requirements", "team_ids": ["a"]}) == ["a"] and w.engine.team_of({"team_ids": ["a"]}) is None
    run(scenario, monkeypatch, tmp_path)


def test_changes_requested_mid_round_wait_for_the_round(monkeypatch, tmp_path):
    async def scenario(w):
        r = await w.req()
        w.manager_replies = [tasks_json("Slow task", role="pm")]
        await w.loop.confirm(r["id"])
        assert await w.settle(lambda: w.db.tasks.find_one({"requirement_id": r["id"]}))
        # a pull request is declined while round 1 is still open: no second manager call, no cleared claim
        await w.db.tasks.update_many({"requirement_id": r["id"]}, {"$set": {"status": "blocked"}})
        await w.loop.request_changes(r["id"], "Use the blue theme")
        for _ in range(6):
            await w.engine.tick()
            await asyncio.sleep(0.03)
        assert len(w.manager_prompts) == 1 and (await w.get(r["id"]))["feedback"] == "Use the blue theme"
        # the round ends: now the manager sees the note, and may rework a task under its old title
        w.manager_replies = [tasks_json("Slow task", role="pm"), "DONE: themed"]
        await w.db.tasks.update_many({"requirement_id": r["id"]}, {"$set": {"status": "done"}})
        assert await w.settle(lambda: w.status_is(r["id"], "review"))
        assert "Use the blue theme" in w.manager_prompts[1] and await w.db.tasks.count_documents({"requirement_id": r["id"]}) == 2
        assert (await w.get(r["id"]))["feedback"] is None
    run(scenario, monkeypatch, tmp_path)


def test_team_changes_never_strand_a_task(monkeypatch, tmp_path):
    async def scenario(w):
        r = await w.req()
        await w.db.requirements.update_one({"id": r["id"]}, {"$set": {"status": "active", "round": 1}})
        mk = lambda tid, **kw: {"id": tid, "project_id": "p1", "requirement_id": r["id"], "round": 1, "title": tid, "description": "", "role": "developer",
                                "priority": 2, "checkpoints": [], "output": "x", "created_at": w.engine.iso(), **kw}  # noqa: E731
        await w.db.tasks.insert_many([mk("waiting-review", status="review", author_id="dev"), mk("owner-left", status="assigned", assignee_id="zed")])
        await w.db.projects.update_one({"id": "p1"}, {"$set": {"team_ids": ["dev"]}})     # the manager (the only reviewer) leaves the team
        await w.db.requirements.update_one({"id": r["id"]}, {"$set": {"needs_manager": False}})
        await w.engine.tick()
        assert (await w.db.tasks.find_one({"id": "waiting-review"}))["status"] == "done"
        left = await w.db.tasks.find_one({"id": "owner-left"})
        assert left["status"] in ("backlog", "in_progress") and left.get("assignee_id") != "zed"
        # leftovers of a cancelled requirement never start
        await asyncio.sleep(0.2)
        await w.db.requirements.update_one({"id": r["id"]}, {"$set": {"status": "cancelled"}})
        await w.db.tasks.insert_one(mk("leftover", status="backlog"))
        for _ in range(4):
            await w.engine.tick()
            await asyncio.sleep(0.03)
        assert (await w.db.tasks.find_one({"id": "leftover"}))["status"] == "backlog"
    run(scenario, monkeypatch, tmp_path)


def test_parse_ceo_reply():
    import loop
    plain = "Here is what I understood.\n\nREQUIREMENT: Add online payments | Booking App\nBRIEF: Take card payments at checkout.\nDone means a paid booking."
    assert loop.parse_ceo_reply(plain) == {"kind": "requirement", "title": "Add online payments", "target": "Booking App",
                                           "brief": "Take card payments at checkout.\nDone means a paid booking."}
    fancy = "Summary above.\n\n**REQUIREMENT:** \"Add refunds\" | **Booking App**\n- **BRIEF:** Refund a payment in one click."
    assert loop.parse_ceo_reply(fancy) == {"kind": "requirement", "title": "Add refunds", "target": "Booking App", "brief": "Refund a payment in one click."}
    project = "> NEW PROJECT: Sweet Crumb Website | @Pia\nBRIEF: One small page."
    assert loop.parse_ceo_reply(project) == {"kind": "project", "title": "Sweet Crumb Website", "target": "Pia", "brief": "One small page."}
    # no BRIEF line: the brief is what the CEO wrote back, never the owner's last message
    assert loop.parse_ceo_reply("The page gets a footer with the address.\n\nREQUIREMENT: Add a footer | Site")["brief"] == "The page gets a footer with the address."
    assert loop.parse_ceo_reply("Sure, happy to help. What colour do you want?") == {}
    assert "error" in loop.parse_ceo_reply("REQUIREMENT: Add a footer to the site")          # keyword without the project part
