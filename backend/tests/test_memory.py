# memory.py: fact parsing (pure) and search/add/backfill (needs MongoDB; uses and drops its own database).
# Run: MONGO_URL=mongodb://localhost:27017 python -m pytest tests/test_memory.py -n 0
import asyncio
import os
import re
import zlib

import pytest
import memory

DB = "agentos_test_memory"
needs_mongo = pytest.mark.skipif(not os.environ.get("MONGO_URL"), reason="needs MONGO_URL")


def stub_embed(texts, query=False):
    """Deterministic stand-in for the real model: texts that share words get similar vectors."""
    out = []
    for t in texts:
        v = [0.0] * 512
        for w in re.findall(r"[a-z0-9]+", t.lower()):
            v[zlib.crc32(w.encode()) % 512] += 1.0
        out.append(v)
    return out


def test_parse_facts():
    text = """# About you
Here is what I remember:
- You are a solo founder building developer tools
* You prefer short, direct status updates
• You work mostly in Python and React
1. Your company is based in Chennai
2) You dislike long meetings
**Work:**
ok
```
- this is code, not a fact
```
- you are a SOLO founder building developer tools
---
- **Favourite stack:** FastAPI with MongoDB
"""
    assert memory.parse_facts(text) == [
        "Here is what I remember:"[:0] or "You are a solo founder building developer tools",
        "You prefer short, direct status updates",
        "You work mostly in Python and React",
        "Your company is based in Chennai",
        "You dislike long meetings",
        "Favourite stack: FastAPI with MongoDB",
    ]
    assert len(memory.parse_facts("\n".join(f"- fact number {i} about the owner" for i in range(300)))) == 200
    assert len(memory.parse_facts("- " + "x" * 900)[0]) == 500
    assert memory.parse_facts("") == [] and memory.parse_facts(None) == []


async def fresh(monkeypatch, embedder=stub_embed):
    from motor.motor_asyncio import AsyncIOMotorClient
    from pymongo import IndexModel
    client = AsyncIOMotorClient(os.environ["MONGO_URL"])
    await client.drop_database(DB)
    db = client[DB]
    await db.resources.create_indexes([IndexModel([("content", "text"), ("name", "text")], name="text")])
    monkeypatch.setattr(memory, "embed_sync", embedder)
    monkeypatch.setattr(memory, "_model_failed", False)
    memory.invalidate()
    return client, db


@needs_mongo
def test_search_add_and_scope(monkeypatch):
    async def run():
        client, db = await fresh(monkeypatch)
        await memory.add(db, "memory", "The database is PostgreSQL 16 hosted on Neon", None, "Owner", pinned=True)
        await memory.add(db, "memory", "Deploys happen on Fridays through GitHub Actions", None, "Ada")
        await memory.add(db, "memory", "Project Alpha uses the Stripe payments API", "alpha", "Ada")
        await memory.add(db, "memory", "Project Beta uses the Paddle payments API", "beta", "Ada")
        await memory.add(db, "personal", "The owner likes the database to be boring", None, "Owner")
        off = await memory.add(db, "memory", "Old database note that was switched off", None, "Ada")
        await db.resources.update_one({"id": off["id"]}, {"$set": {"enabled": False}})
        memory.invalidate()

        items, semantic = await memory.search(db, "PostgreSQL database", project_ids=[None, "alpha"])
        assert semantic is True and items[0]["content"].startswith("The database is PostgreSQL")
        assert all("embedding" not in i and i["kind"] == "memory" and i.get("enabled") is not False for i in items)

        pay, _ = await memory.search(db, "payments API", project_ids=[None, "alpha"])
        assert [i["project_id"] for i in pay if "payments" in i["content"]] == ["alpha"]
        everywhere, _ = await memory.search(db, "payments API")
        assert {i["project_id"] for i in everywhere if "payments" in i["content"]} == {"alpha", "beta"}

        skip, _ = await memory.search(db, "database", exclude=[items[0]["id"]])
        assert items[0]["id"] not in [i["id"] for i in skip]
        personal, _ = await memory.search(db, "database", kind="personal")
        assert [i["content"] for i in personal] == ["The owner likes the database to be boring"]
        assert (await memory.search(db, "   "))[0] == []

        # duplicates: identical text, and the same words in the same scope
        assert await memory.add(db, "memory", "The database is PostgreSQL 16 hosted on Neon", None, "Ada") is None
        assert await memory.add(db, "memory", "the database is postgresql 16 hosted on neon!", None, "Ada") is None
        assert await memory.add(db, "memory", "The database is PostgreSQL 16 hosted on Neon", "alpha", "Ada") is not None
        assert await memory.add(db, "memory", "   ", None, "Ada") is None
        # a correction that shares most words with an existing memory is a different fact and must be kept
        assert await memory.add(db, "memory", "The database is PostgreSQL 17 hosted on Neon", None, "Ada") is not None
        # task text full of quotes and dashes still matches by keyword
        hit, _ = await memory.search(db, 'Implement the "Sign up" button - use the Stripe payments API', project_ids=["alpha"])
        assert any("Stripe" in i["content"] for i in hit)
        await client.drop_database(DB)
    asyncio.run(run())


@needs_mongo
def test_keyword_only_when_model_is_unavailable(monkeypatch):
    async def run():
        client, db = await fresh(monkeypatch, embedder=lambda texts, query=False: None)
        doc = await memory.add(db, "memory", "Releases are tagged with semantic versions", None, "Ada")
        assert doc and "embedding" not in doc
        items, semantic = await memory.search(db, "semantic versions")
        assert semantic is False and [i["id"] for i in items] == [doc["id"]]
        await client.drop_database(DB)
    asyncio.run(run())


@needs_mongo
def test_backfill_defaults_and_embeddings(monkeypatch):
    async def run():
        client, db = await fresh(monkeypatch)
        base = {"kind": "memory", "project_id": None, "enabled": True}
        await db.resources.insert_many([
            {**base, "id": "own", "content": "Owner wrote this rule about testing", "created_by": "Owner"},
            {**base, "id": "imp", "content": "Imported bullet about linting", "created_by": "Imported from Claude Code", "source": "claude_code"},
            {**base, "id": "agt", "content": "Agent noted the cache uses Redis", "created_by": "Ada"},
            {"kind": "skill", "id": "sk", "project_id": None, "name": "Review", "content": "Checklist", "created_by": "Owner"},
        ])
        await memory.backfill(db)
        d = {x["id"]: x async for x in db.resources.find({}, {"_id": 0})}
        assert (d["own"]["pinned"], d["imp"]["pinned"], d["agt"]["pinned"]) == (True, True, False)
        assert all(d[k]["mtype"] == "fact" and len(d[k]["embedding"]) == 512 for k in ("own", "imp", "agt"))
        assert "pinned" not in d["sk"] and "embedding" not in d["sk"]
        assert (await memory.search(db, "redis cache"))[0][0]["id"] == "agt"
        await client.drop_database(DB)
    asyncio.run(run())
