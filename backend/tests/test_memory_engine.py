# How memory reaches prompts, and the SUMMARY / RECALL protocol. Needs MongoDB; uses and drops its own database.
# Run: MONGO_URL=mongodb://localhost:27017 python -m pytest tests/test_memory_engine.py -n 0
import asyncio
import os

import pytest

from test_memory import stub_embed

pytestmark = pytest.mark.skipif(not os.environ.get("MONGO_URL"), reason="needs MONGO_URL")
DB = "agentos_test_memory_engine"


async def setup(monkeypatch, tmp_path):
    from motor.motor_asyncio import AsyncIOMotorClient
    from pymongo import IndexModel
    import engine
    import memory
    monkeypatch.delenv("EMERGENT_LLM_KEY", raising=False)
    monkeypatch.setenv("AGENTOS_DATA_DIR", str(tmp_path))
    client = AsyncIOMotorClient(os.environ["MONGO_URL"])
    await client.drop_database(DB)
    db = client[DB]
    await db.resources.create_indexes([IndexModel([("content", "text"), ("name", "text")], name="text")])
    monkeypatch.setattr(memory, "embed_sync", stub_embed)
    monkeypatch.setattr(memory, "_model_failed", False)
    memory.invalidate()
    engine.init(db)
    engine.running.clear()
    agent = {"id": "ceo", "name": "Ada", "vendor": "codex", "role": "pm", "runtime": "builtin", "model": "x", "status": "working",
             "enabled": True, "quota_used": 0, "quota_limit": 10**9, "window_hours": 5, "reset_at": engine.iso(), "stats": {}}
    await db.agents.insert_one(dict(agent))
    await db.workspace.insert_one({"id": "main", "company_name": "TestCo", "ceo_id": "ceo"})
    await db.projects.insert_one({"id": "p1", "name": "Alpha", "description": "A booking app", "lifecycle": "sdlc", "stage_index": 0,
                                  "docs": [{"title": f"Doc {i}", "by": "Ada", "content": f"content {i}"} for i in range(6)], "status": "active"})
    await db.projects.insert_one({"id": "p2", "name": "Beta", "description": "Another product", "lifecycle": "sdlc", "stage_index": 0, "docs": []})
    await db.channels.insert_one({"id": "ch1", "kind": "project", "project_id": "p1"})
    return client, db, engine, memory


async def make_task(db, engine, title="Choose the payment gateway", role="pm"):
    t = await engine.create_task("p1", "requirements", title, "Decide which payment gateway the booking app should use.", role)
    await db.tasks.update_one({"id": t["id"]}, {"$set": {"status": "in_progress", "assignee_id": "ceo"}})
    await db.agents.update_one({"id": "ceo"}, {"$set": {"current_task_id": t["id"]}})  # claimed, as tick does
    return t["id"]


def test_prompt_budget_and_relevance(monkeypatch, tmp_path):
    async def run():
        client, db, engine, memory = await setup(monkeypatch, tmp_path)
        await memory.add(db, "memory", "Payment gateway rule from long ago: always prefer Stripe over Paddle", "p1", "Ada")
        for i in range(300):
            await memory.add(db, "memory", f"Unrelated note number {i} concerning office plant watering schedule item{i}", None, "Ada")
        for i in range(12):
            await memory.add(db, "memory", f"House rule {i}: keep pull requests small and focused rule{i}", None, "Owner", pinned=True)
        await memory.add(db, "memory", "Pinned long ago: the payment gateway must support refunds", None, "Owner", pinned=True)
        await db.resources.update_one({"content": {"$regex": "^Pinned long ago"}}, {"$set": {"updated_at": "2020-01-01T00:00:00+00:00"}})
        await memory.add(db, "memory", "Beta project secret: uses a different payment gateway called Adyen", "p2", "Ada")
        await memory.add(db, "personal", "The owner's payment gateway preference is private", None, "Owner")
        await db.resources.insert_one({"id": "sk1", "kind": "skill", "project_id": None, "name": "Review checklist", "content": "Check tests", "enabled": True,
                                       "updated_at": "2019-01-01T00:00:00+00:00"})
        task = await db.tasks.find_one({"id": await make_task(db, engine)}, {"_id": 0})
        project = await db.projects.find_one({"id": "p1"}, {"_id": 0})
        dev = {"id": "dev", "name": "Linus", "role": "developer", "runtime": "builtin"}
        prompt = await engine.build_prompt(task, project, "work", dev)
        block = prompt.split("SHARED MEMORY")[1].split("\n\n")[0]
        lines = [x for x in block.splitlines() if x.startswith("- ")]
        assert len(lines) <= 18
        assert sum("House rule" in x for x in lines) >= 8                       # the 8 newest pinned (more may arrive by relevance)
        assert any("always prefer Stripe over Paddle" in x for x in lines)      # old, unpinned, relevant
        assert any("must support refunds" in x for x in lines)                  # pinned beyond the first 8, found by relevance
        assert "Adyen" not in prompt and "is private" not in prompt             # other project, personal
        assert "Review checklist" in prompt                                     # 300+ memories do not crowd out skills
        assert "Doc 5" in prompt and "Doc 3" in prompt and "Doc 2" not in prompt  # recent deliverables: 3
        assert "SUMMARY:" in prompt and "RECALL:" in prompt
        assert "RECALL:" not in await engine.build_prompt(task, project, "work", {**dev, "runtime": "connector"})
        assert "RECALL:" not in await engine.build_prompt(task, project, "review", dev)
        await client.drop_database(DB)
    asyncio.run(run())


def test_personal_only_for_local_ceo(monkeypatch, tmp_path):
    async def run():
        client, db, engine, memory = await setup(monkeypatch, tmp_path)
        await memory.add(db, "personal", "The owner is a solo founder who prefers short updates", None, "Owner")
        ceo = await db.agents.find_one({"id": "ceo"}, {"_id": 0})
        assert "solo founder" in await engine.system_for(ceo)
        assert "solo founder" not in await engine.system_for({**ceo, "runtime": "connector"})
        assert "solo founder" not in await engine.system_for({**ceo, "id": "dev", "name": "Linus", "role": "developer"})
        assert "solo founder" in await engine.system_for({**ceo, "runtime": "cli"})
        await client.drop_database(DB)
    asyncio.run(run())


def test_summary_becomes_task_memory(monkeypatch, tmp_path):
    async def run():
        client, db, engine, memory = await setup(monkeypatch, tmp_path)

        async def fake(agent, system, prompt, images=None):
            return "Here is the decision.\n\nMEMORY: Refunds are handled by the gateway\nSUMMARY: Chose Stripe because it supports refunds and subscriptions"
        monkeypatch.setattr(engine, "agent_complete", fake)
        tid = await make_task(db, engine)
        await engine.execute(tid, "ceo", "work")
        mems = {m["content"]: m async for m in db.resources.find({"kind": "memory"}, {"_id": 0, "embedding": 0})}
        rec = mems["Choose the payment gateway: Chose Stripe because it supports refunds and subscriptions"]
        assert (rec["mtype"], rec["pinned"], rec["project_id"], rec["created_by"]) == ("task", False, "p1", "Ada")
        assert mems["Refunds are handled by the gateway"]["mtype"] == "fact"
        assert (await db.tasks.find_one({"id": tid}))["status"] == "done"
        await client.drop_database(DB)
    asyncio.run(run())


def test_recall_runs_once_more_and_excludes_personal(monkeypatch, tmp_path):
    async def run():
        client, db, engine, memory = await setup(monkeypatch, tmp_path)
        await memory.add(db, "memory", "Beta decided to use Adyen as its payment gateway", "p2", "Ada")
        await memory.add(db, "personal", "The owner's private payment gateway opinion", None, "Owner")
        prompts = []

        async def fake(agent, system, prompt, images=None):
            prompts.append(prompt)
            # the request is not on the first line, and is followed by chatter: only that line is the question
            return "I need more context first.\nRECALL: which payment gateway did other projects choose\nThanks." if len(prompts) == 1 else "Use Adyen too.\nSUMMARY: Reused Beta's gateway choice"
        monkeypatch.setattr(engine, "agent_complete", fake)
        tid = await make_task(db, engine)
        await engine.execute(tid, "ceo", "work")
        assert len(prompts) == 2
        assert 'RECALL RESULTS for "which payment gateway did other projects choose"' in prompts[1]
        tail = prompts[1].split("RECALL RESULTS")[1]
        assert "[Beta] Beta decided to use Adyen" in tail and "private" not in tail
        task = await db.tasks.find_one({"id": tid}, {"_id": 0})
        assert task["status"] == "done" and task["output"].startswith("Use Adyen too.")
        assert [c["kind"] for c in task["checkpoints"]][:1] == ["recall"]
        assert await db.usage_events.count_documents({"kind": "recall"}) == 1
        await client.drop_database(DB)
    asyncio.run(run())


def test_double_recall_returns_task_to_backlog(monkeypatch, tmp_path):
    async def run():
        client, db, engine, memory = await setup(monkeypatch, tmp_path)

        async def fake(agent, system, prompt, images=None):
            return "RECALL: something"
        monkeypatch.setattr(engine, "agent_complete", fake)
        tid = await make_task(db, engine)
        await engine.execute(tid, "ceo", "work")
        task = await db.tasks.find_one({"id": tid}, {"_id": 0})
        assert task["status"] == "backlog" and task["output"] == "" and task["checkpoints"][-1]["kind"] == "error"
        assert await db.usage_events.count_documents({"kind": "recall"}) == 2  # both calls are accounted for
        assert not await db.projects.find_one({"id": "p1", "docs.task_id": tid})
        assert (await db.agents.find_one({"id": "ceo"}))["status"] == "idle"
        await client.drop_database(DB)
    asyncio.run(run())
