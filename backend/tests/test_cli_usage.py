# Per-subscription usage record and cooldown rules. Needs MongoDB; uses and drops its own database.
# Run: MONGO_URL=mongodb://localhost:27017 python -m pytest tests/test_cli_usage.py -n 0
import asyncio
import os
from datetime import timedelta

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("MONGO_URL"), reason="needs MONGO_URL")
DB = "agentos_test_cli_usage"


async def scenario():
    from motor.motor_asyncio import AsyncIOMotorClient
    import engine
    client = AsyncIOMotorClient(os.environ["MONGO_URL"])
    await client.drop_database(DB)
    db = client[DB]
    engine.init(db)
    base = {"status": "idle", "enabled": True, "stats": {}, "role": "developer", "quota_used": 0, "quota_limit": 100, "window_hours": 5, "reset_at": engine.iso()}
    await db.agents.insert_many([
        {**base, "id": "a1", "name": "A1", "vendor": "codex", "runtime": "cli"},
        {**base, "id": "a2", "name": "A2", "vendor": "codex", "runtime": "cli"},
        {**base, "id": "b1", "name": "B1", "vendor": "codex", "runtime": "builtin", "quota_limit": 300000},
        {**base, "id": "c1", "name": "C1", "vendor": "copilot", "runtime": "cli"},
        {**base, "id": "d1", "name": "D1", "vendor": "cursor", "runtime": "cli"},
    ])

    async def agent(aid):
        return await db.agents.find_one({"id": aid}, {"_id": 0})

    # a full live window cools down every cli agent on that subscription until that window resets
    reset = engine.iso(engine.now() + timedelta(hours=1))
    await engine.cli_usage_apply("codex", {"windows": [{"key": "primary", "label": "Weekly", "used_pct": 100, "resets_at": reset},
                                                        {"key": "secondary", "label": "5-hour", "used_pct": 30, "resets_at": engine.iso()}], "plan": "plus"})
    a1, a2, b1 = await agent("a1"), await agent("a2"), await agent("b1")
    assert a1["status"] == a2["status"] == "cooldown"
    assert (a1["reset_at"], a1["quota_used"], a1["quota_unit"], a1["plan"]) == (reset, 100, "%", "plus")
    assert b1["status"] == "idle" and b1["quota_limit"] == 300000  # a built-in agent of the same vendor is untouched
    assert (await agent("c1"))["status"] == "idle"

    # a limit phrase with no window data still cools the subscription down
    await db.agents.update_one({"id": "a1"}, {"$set": {"status": "idle"}})
    await engine.cli_usage_apply("codex", {"limit_hit": True, "windows": None})
    assert (await agent("a1"))["status"] == "cooldown"

    # hiring or editing (no new information) never pauses anyone, even while the record still says 100%
    await db.agents.update_many({"vendor": "codex", "runtime": "cli"}, {"$set": {"status": "idle"}})
    await engine.cli_usage_apply("codex", {}, "Plus")
    assert (await agent("a1"))["status"] == "idle" and (await agent("a1"))["quota_used"] == 100

    # once the window's reset time has passed, a stale 100% is dropped instead of being mirrored back
    await db.cli_usage.update_one({"vendor": "codex"}, {"$set": {"reset_at": engine.iso(engine.now() - timedelta(minutes=1))}})
    await engine.cli_usage_apply("codex", {})
    a1 = await agent("a1")
    assert a1["quota_used"] == 0 and a1["windows"] == [] and a1["status"] == "idle" and engine.parse(a1["reset_at"]) > engine.now()

    # two tasks finishing at once do not lose each other's counts
    await engine.cli_usage_apply("copilot", {}, "Pro+")
    await asyncio.gather(*[engine.cli_usage_apply("copilot", {"requests": 1}) for _ in range(20)])
    assert (await agent("c1"))["quota_used"] == 20
    await db.cli_usage.delete_one({"vendor": "copilot"})

    # counted vendor: requests add up against the chosen plan, and reaching the allowance pauses the agent
    await engine.cli_usage_apply("copilot", {}, "Pro")
    for _ in range(3):
        await engine.cli_usage_apply("copilot", {"requests": 1, "tokens": 900})
    c = await agent("c1")
    assert (c["quota_used"], c["quota_limit"], c["quota_unit"], c["plan"], c["status"]) == (3, 300, "requests", "Pro", "idle")
    await engine.cli_usage_apply("copilot", {}, "Free")
    assert ((await agent("c1"))["quota_used"], (await agent("c1"))["quota_limit"]) == (3, 50)
    await engine.cli_usage_apply("copilot", {"requests": 47})
    assert (await agent("c1"))["status"] == "cooldown"

    # estimated vendor: going past the guessed limit never pauses the agent, a real limit error does
    await engine.cli_usage_apply("cursor", {"tokens": 90000}, "Free")
    d = await agent("d1")
    assert (d["quota_used"], d["quota_limit"], d["quota_soft"], d["status"]) == (90000, 50000, True, "idle")
    assert (await engine.choose_agent("developer", exclude=["a1", "a2", "b1"]))[0]["id"] == "d1"
    await engine.cli_usage_apply("cursor", {"limit_hit": True})
    assert (await agent("d1"))["status"] == "cooldown"

    # record_usage on a cli agent never adds tokens to the percentage
    await db.agents.update_one({"id": "a2"}, {"$set": {"status": "idle", "quota_used": 10}})
    await engine.record_usage({"id": "a2", "vendor": "codex", "runtime": "cli"}, 5000, "default", "chat")
    a2 = await agent("a2")
    assert a2["quota_used"] == 10 and a2["stats"]["tokens"] == 5000
    await client.drop_database(DB)


def test_cli_usage_rules(monkeypatch):
    import usage_probe
    monkeypatch.setattr(usage_probe, "account", lambda v: "unknown")  # no real CLI is asked who is signed in
    asyncio.run(scenario())
