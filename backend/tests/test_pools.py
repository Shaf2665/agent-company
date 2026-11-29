# Quotas by vendor, account and pool; real Antigravity windows; restore only after a fresh check.
# Run: MONGO_URL=mongodb://localhost:27017 python -m pytest tests/test_pools.py -n 0
import asyncio
import copy
import json
import os
from datetime import timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("MONGO_URL"), reason="needs MONGO_URL")
DB = "agentos_test_pools"
FIX = Path(__file__).parent / "fixtures" / "cli"


def snapshot(engine, fetched=None, exhaust=None, weekly_exhausted=False):
    import usage_probe as up
    fetched = fetched or engine.iso()
    data = copy.deepcopy(json.loads((FIX / "antigravity_usage.json").read_text(encoding="utf-8"))["command"]["data"])
    for g in data["groups"]:
        for b in g["buckets"]:
            if exhaust and b["id"].startswith(exhaust + "-") and (b["window"] == "5h" or weekly_exhausted):
                b["remaining_fraction"] = 0
                b["reset_time"] = engine.iso(engine.now() + timedelta(hours=100 if b["window"] == "weekly" else 2))
    labels = up.parse_models((FIX / "antigravity_models.txt").read_text(encoding="utf-8"))
    return {"pools": up.parse_usage(data, fetched), "credits": 0, "default_model": "gemini-4-neon-high", "labels": labels, "fetched_at": fetched}


def new_read(engine):
    """As if a minute had passed: the next refresh reads again instead of reusing the last (or failed) read."""
    engine._agy_at = engine._agy_fail_at = 0.0
    engine._agy = None


def run(body, monkeypatch):
    async def main():
        from motor.motor_asyncio import AsyncIOMotorClient
        import engine
        import usage_probe
        client = AsyncIOMotorClient(os.environ["MONGO_URL"])
        await client.drop_database(DB)
        db = client[DB]
        engine.init(db)
        engine._agy, engine._agy_at, engine._agy_fail_at = None, 0.0, 0.0
        state = {"snap": snapshot(engine)}
        monkeypatch.setattr(usage_probe, "account", lambda v: "unknown")
        monkeypatch.setattr(usage_probe, "antigravity", lambda: state["snap"])
        base = {"status": "idle", "enabled": True, "stats": {}, "role": "developer", "quota_used": 0, "quota_limit": 100,
                "window_hours": 5, "reset_at": engine.iso(engine.now() + timedelta(hours=5)), "vendor": "antigravity", "runtime": "cli"}
        await db.agents.insert_many([{**base, "id": "g1", "name": "G1", "model": "gemini-4-neon-high"},
                                     {**base, "id": "t1", "name": "T1", "model": "claude-opus-5-5-high"},
                                     {**base, "id": "u1", "name": "U1", "model": "mystery-model"},
                                     {**base, "id": "d1", "name": "D1", "model": "default"}])

        async def agent(aid):
            return await db.agents.find_one({"id": aid}, {"_id": 0})
        try:
            await body(engine, db, agent, state)
        finally:
            await asyncio.sleep(0.05)
            await client.drop_database(DB)
    asyncio.run(main())


def test_each_agent_gets_its_own_pool(monkeypatch):
    async def body(engine, db, agent, state):
        await engine.refresh_antigravity(force=True)
        g, t, u, d = await agent("g1"), await agent("t1"), await agent("u1"), await agent("d1")
        assert (g["pool"], g["quota_used"], g["quota_unit"]) == ("gemini", 35, "%")
        assert (t["pool"], t["quota_used"]) == ("3p", 50)
        assert d["pool"] == "gemini"  # "default" is agy's current default model, read from /model
        assert u["pool"] is None and u["windows"] == []  # never a guessed pool
        docs = await db.cli_usage.find({"vendor": "antigravity"}, {"_id": 0}).to_list(10)
        assert sorted(x["pool"] for x in docs) == ["3p", "gemini"]
        assert all(x["account"] == "unknown" and x["source"] == "live" and x["credits"] == 0 for x in docs)
    run(body, monkeypatch)


def test_an_exhausted_pool_cools_only_its_own_agents(monkeypatch):
    async def body(engine, db, agent, state):
        state["snap"] = snapshot(engine, exhaust="3p")
        new_read(engine)
        await engine.refresh_antigravity(force=True)
        t = await agent("t1")
        assert t["status"] == "cooldown" and engine.parse(t["reset_at"]) > engine.now() + timedelta(hours=1)
        for aid in ("g1", "u1", "d1"):
            assert (await agent(aid))["status"] == "idle", aid
    run(body, monkeypatch)


def test_stale_data_cools_nobody(monkeypatch):
    async def body(engine, db, agent, state):
        state["snap"] = snapshot(engine, fetched=engine.iso(engine.now() - timedelta(minutes=20)), exhaust="3p")
        await engine.refresh_antigravity(force=True)
        assert (await agent("t1"))["status"] == "idle"
    run(body, monkeypatch)


def test_a_limit_error_on_an_agent_without_a_pool_cools_only_it(monkeypatch):
    async def body(engine, db, agent, state):
        await engine.refresh_antigravity(force=True)
        await engine.cli_usage_apply("antigravity", {"limit_hit": True}, agent=await agent("u1"))
        assert (await agent("u1"))["status"] == "cooldown"
        for aid in ("g1", "t1", "d1"):
            assert (await agent(aid))["status"] == "idle", aid
    run(body, monkeypatch)


def test_restore_waits_for_a_fresh_check_of_every_window(monkeypatch):
    async def body(engine, db, agent, state):
        await engine.refresh_antigravity(force=True)
        past = engine.iso(engine.now() - timedelta(minutes=1))
        await db.agents.update_one({"id": "t1"}, {"$set": {"status": "cooldown", "reset_at": past}})
        # the 5-hour window reset but the weekly one is still exhausted: stays in cooldown until the weekly reset
        state["snap"] = snapshot(engine, exhaust="3p", weekly_exhausted=True)
        new_read(engine)
        await engine.restore_quotas()
        t = await agent("t1")
        assert t["status"] == "cooldown" and engine.parse(t["reset_at"]) > engine.now() + timedelta(hours=50)
        # usage cannot be read: the cooldown is extended, never restored on a guess
        await db.agents.update_one({"id": "t1"}, {"$set": {"reset_at": past}})
        state["snap"] = None
        new_read(engine)
        await engine.restore_quotas()
        t = await agent("t1")
        assert t["status"] == "cooldown" and engine.now() < engine.parse(t["reset_at"]) <= engine.now() + timedelta(minutes=6)
        # fresh data with quota left in every window: back to work
        await db.agents.update_one({"id": "t1"}, {"$set": {"reset_at": past}})
        state["snap"] = snapshot(engine)
        new_read(engine)
        await engine.restore_quotas()
        assert (await agent("t1"))["status"] == "idle"
    run(body, monkeypatch)


def test_claude_restore_waits_for_the_providers_reset_times(monkeypatch):
    async def body(engine, db, agent, state):
        later = engine.iso(engine.now() + timedelta(days=2))
        await db.agents.insert_one({"id": "c1", "name": "C1", "vendor": "claude_code", "runtime": "cli", "status": "cooldown", "enabled": True,
                                    "role": "developer", "stats": {}, "window_hours": 5, "reset_at": engine.iso(engine.now() - timedelta(minutes=1))})
        await db.cli_usage.insert_one({"vendor": "claude_code", "account": "unknown", "pool": "all", "source": "live", "unit": "%",
                                       "windows": [{"key": "five_hour", "label": "5-hour", "used_pct": 20, "resets_at": engine.iso()},
                                                   {"key": "seven_day", "label": "Weekly", "used_pct": 100, "resets_at": later}]})
        await engine.restore_quotas()
        c = await agent("c1")
        assert c["status"] == "cooldown" and c["reset_at"] == later
    run(body, monkeypatch)


def test_old_records_migrate(monkeypatch):
    async def body(engine, db, agent, state):
        await db.cli_usage.insert_many([{"vendor": "antigravity", "limit": 500000, "source": "estimate", "used": 1234},
                                        {"vendor": "codex", "limit": 100, "source": "live", "used": 40}])
        await engine.migrate_usage()
        assert not await db.cli_usage.find_one({"vendor": "antigravity"})
        c = await db.cli_usage.find_one({"vendor": "codex"}, {"_id": 0})
        assert (c["pool"], c["account"], c["used"]) == ("all", "unknown", 40)
    run(body, monkeypatch)


def test_probe_failure_marks_usage_unavailable(monkeypatch):
    async def body(engine, db, agent, state):
        await engine.refresh_antigravity(force=True)
        state["snap"] = None
        new_read(engine)
        assert await engine.refresh_antigravity(force=True) is None
        docs = await db.cli_usage.find({"vendor": "antigravity"}, {"_id": 0}).to_list(10)
        assert docs and all(d["error"] == "unavailable" and d["windows"] for d in docs)  # last values kept, marked
    run(body, monkeypatch)


def test_old_one_record_per_vendor_index_is_replaced(monkeypatch):
    async def body(engine, db, agent, state):
        from pymongo import ASCENDING, IndexModel
        await db.cli_usage.create_indexes([IndexModel([("vendor", ASCENDING)], name="vendor", unique=True)])  # before pools
        await engine.migrate_usage()
        await engine.refresh_antigravity(force=True)  # two pools of one vendor must both be stored
        assert await db.cli_usage.count_documents({"vendor": "antigravity"}) == 2
    run(body, monkeypatch)


# ---------- review fixes ----------
def test_restored_claude_and_copilot_agents_get_work_again(monkeypatch):
    async def body(engine, db, agent, state):
        past = engine.iso(engine.now() - timedelta(minutes=1))
        await db.agents.delete_many({})
        base = {"status": "cooldown", "enabled": True, "role": "developer", "stats": {}, "window_hours": 5, "reset_at": past,
                "runtime": "cli", "quota_used": 100, "quota_limit": 100, "quota_soft": False}
        await db.agents.insert_many([{**base, "id": "c1", "name": "C1", "vendor": "claude_code", "quota_unit": "%"},
                                     {**base, "id": "p1", "name": "P1", "vendor": "copilot", "quota_unit": "requests"}])
        await db.cli_usage.insert_many([
            {"vendor": "claude_code", "account": "unknown", "pool": "all", "source": "live", "unit": "%", "used": 100, "limit": 100,
             "plan": "max", "window_hours": 5, "reset_at": past,
             "windows": [{"key": "five_hour", "label": "5-hour", "used_pct": 100, "resets_at": past}]},
            {"vendor": "copilot", "account": "unknown", "pool": "all", "source": "counted", "unit": "requests", "used": 300, "limit": 300,
             "plan": "Pro", "window_hours": 720, "reset_at": past, "windows": []}])
        await engine.restore_quotas()
        for aid in ("c1", "p1"):
            a = await agent(aid)
            assert a["status"] == "idle" and a["quota_used"] == 0, (aid, a["quota_used"])
        assert (await engine.choose_agent("developer"))[0] is not None
    run(body, monkeypatch)


def test_lost_model_labels_keep_known_pools(monkeypatch):
    async def body(engine, db, agent, state):
        await engine.refresh_antigravity(force=True)
        snap = snapshot(engine)
        snap["labels"], snap["default_model"] = {}, None  # agy models and /model failed this time
        state["snap"] = snap
        new_read(engine)
        await engine.refresh_antigravity(force=True)
        assert (await agent("g1"))["pool"] == "gemini" and (await agent("t1"))["pool"] == "3p" and (await agent("d1"))["pool"] == "gemini"
    run(body, monkeypatch)


def test_a_failed_read_is_not_repeated_within_a_minute(monkeypatch):
    async def body(engine, db, agent, state):
        import usage_probe
        calls = []
        monkeypatch.setattr(usage_probe, "antigravity", lambda: calls.append(1))
        assert await engine.refresh_antigravity(force=True) is None
        assert await engine.refresh_antigravity(force=True) is None
        assert await engine.refresh_antigravity() is None
        assert len(calls) == 1
    run(body, monkeypatch)


def test_a_fresh_read_is_reused_for_forced_refreshes(monkeypatch):
    async def body(engine, db, agent, state):
        import usage_probe
        calls = []
        monkeypatch.setattr(usage_probe, "antigravity", lambda: calls.append(1) or state["snap"])
        await engine.refresh_antigravity(force=True)
        await engine.refresh_antigravity(force=True)
        assert len(calls) == 1
    run(body, monkeypatch)


def test_a_hire_gets_its_pool_from_a_cached_read(monkeypatch):
    async def body(engine, db, agent, state):
        await engine.refresh_antigravity(force=True)
        await db.agents.insert_one({"id": "n1", "name": "N1", "vendor": "antigravity", "runtime": "cli", "model": "gemini-3.8-flash-low",
                                    "status": "idle", "enabled": True, "role": "developer", "stats": {}, "window_hours": 5,
                                    "reset_at": engine.iso(), "quota_used": 0, "quota_limit": 100})
        await engine.cli_usage_apply("antigravity", {})  # what hiring does
        for _ in range(40):
            await asyncio.sleep(0.05)
            if (await agent("n1")).get("pool"):
                break
        assert (await agent("n1"))["pool"] == "gemini"
    run(body, monkeypatch)


def test_the_first_known_account_keeps_the_migrated_numbers(monkeypatch):
    async def body(engine, db, agent, state):
        import usage_probe
        await db.cli_usage.insert_one({"vendor": "cursor", "limit": 50000, "source": "estimate", "used": 1234, "unit": "tokens", "windows": [],
                                       "plan": "Free", "window_hours": 24, "reset_at": engine.iso(engine.now() + timedelta(hours=3))})
        await engine.migrate_usage()
        monkeypatch.setattr(usage_probe, "account", lambda v: "me@example.com")
        await engine.cli_usage_apply("cursor", {"tokens": 6})
        docs = await db.cli_usage.find({"vendor": "cursor"}, {"_id": 0}).to_list(5)
        assert len(docs) == 1 and docs[0]["account"] == "me@example.com" and docs[0]["used"] == 1240
    run(body, monkeypatch)


def test_migration_clears_the_old_estimate_from_agents(monkeypatch):
    async def body(engine, db, agent, state):
        await db.agents.update_one({"id": "g1"}, {"$set": {"quota_limit": 500000, "quota_used": 9000, "plan": "Pro", "quota_unit": "tokens"}})
        await engine.migrate_usage()
        g = await agent("g1")
        assert (g["quota_limit"], g["quota_used"], g["quota_unit"], g["plan"]) == (100, 0, "%", "Subscription")
    run(body, monkeypatch)


def test_unconfirmed_credit_setting_hands_the_task_on(monkeypatch):
    async def body(engine, db, agent, state):
        import cli
        monkeypatch.setattr(cli, "run", lambda *a, **k: {"ok": False, "error": 'Error: --settings: unknown setting "useG1Credits"',
                                                         "limit_hit": False, "credits_unconfirmed": True, "text": ""})
        with pytest.raises(engine.QuotaError) as e:
            await engine.agent_complete(await agent("g1"), "sys", "hi")
        assert "credits" in str(e.value).lower()
    run(body, monkeypatch)
