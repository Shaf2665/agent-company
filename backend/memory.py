"""Team memory: uncapped, searchable by meaning and by keyword.

Memories are documents in `resources` (kind "memory", or "personal" for facts about the owner). This module is the only
place that computes or reads embeddings. Search works without the embedding model too: it falls back to keyword only.
"""
import asyncio
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timezone

log = logging.getLogger("agentos.memory")
MODEL = "BAAI/bge-small-en-v1.5"  # 384 dimensions, English; other languages still match by keyword
KINDS = ("memory", "personal")
# Measured with the real model: rewordings of one fact score 0.98+, while different facts that share most words
# ("PostgreSQL 15" vs "16", "note 58" vs "note 59") score 0.91-0.95. Anything lower than this must be kept.
NEAR_DUPLICATE = 0.97
CANDIDATES = 30  # per ranking (meaning, keyword) before the two are merged
_model = None
_model_failed = False
_model_lock = threading.Lock()
_gen = 0  # bumped by every write, so a slow index build never overwrites a newer one
_index = None  # ponytail: one in-process matrix rebuilt after every write; fine to ~100k memories, then use a vector index


def _iso():
    return datetime.now(timezone.utc).isoformat()


def data_dir():
    return os.environ.get("AGENTOS_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".agentos", "files")


def embed_sync(texts, query=False):
    """Vectors for texts, or None when the model is unavailable (not installed, or no internet for the first download)."""
    global _model, _model_failed
    if _model_failed or not texts:
        return None if _model_failed else []
    with _model_lock:
        if _model is None:
            try:
                from fastembed import TextEmbedding
                _model = TextEmbedding(MODEL, cache_dir=os.path.join(data_dir(), "models"))
            except Exception as e:
                _model_failed = True
                log.warning("embedding model unavailable, memory search is keyword-only: %s", e)
                return None
        try:
            vecs = _model.query_embed(texts) if query else _model.embed(texts)
            return [[float(x) for x in v] for v in vecs]
        except Exception as e:
            log.warning("embedding failed: %s", e)
            return None


async def embed(texts, query=False):
    return await asyncio.to_thread(embed_sync, texts, query)


def invalidate():
    global _index, _gen
    _gen += 1
    _index = None


def _unit(rows):
    import numpy as np
    m = np.asarray(rows, dtype="float32").reshape(len(rows), -1)
    return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)


async def _get_index(db):
    global _index
    while _index is None:
        gen = _gen
        docs = await db.resources.find({"kind": {"$in": list(KINDS)}, "embedding": {"$exists": True, "$ne": None}},
                                       {"_id": 0, "id": 1, "kind": 1, "project_id": 1, "enabled": 1, "embedding": 1}).to_list(None)
        dim = len(docs[0]["embedding"]) if docs else 0
        docs = [d for d in docs if len(d["embedding"]) == dim]
        built = {"meta": [(d["id"], d["kind"], d.get("project_id"), d.get("enabled") is not False) for d in docs],
                 "mat": _unit([d["embedding"] for d in docs]) if docs else None}
        if gen == _gen:  # nothing was written while we were reading
            _index = built
            return built
    return _index


def _in_scope(kind, project_id, enabled, want_kind, project_ids):
    return enabled and kind == want_kind and (project_ids is None or project_id in project_ids)


async def _nearest(db, vector, kind, project_ids, exclude=()):
    """[(id, cosine)] best first, limited to the kind and project scope."""
    idx = await _get_index(db)
    if idx["mat"] is None or len(vector) != idx["mat"].shape[1]:
        return []
    scores = idx["mat"] @ _unit([vector])[0]
    out = []
    for i in scores.argsort()[::-1]:
        rid, k, pid, enabled = idx["meta"][i]
        if rid not in exclude and _in_scope(k, pid, enabled, kind, project_ids):
            out.append((rid, float(scores[i])))
            if len(out) >= CANDIDATES:
                break
    return out


async def search(db, query, kind="memory", project_ids=None, limit=10, exclude=()):
    """Hybrid search. Returns (documents without their embedding, semantic) where semantic says meaning-based search ran."""
    query = (query or "").strip()[:2000]
    if not query:
        return [], not _model_failed
    exclude = set(exclude)
    ranks = {}
    qv = await embed([query], query=True)
    semantic = bool(qv)
    if semantic:
        for r, (rid, _) in enumerate(await _nearest(db, qv[0], kind, project_ids, exclude)):
            ranks[rid] = ranks.get(rid, 0) + 1 / (60 + r)
    # plain words only: in Mongo text search a quoted phrase becomes mandatory and "-word" excludes, which task text does by accident
    words = re.sub(r'["\-]+', " ", query)
    q = {"$text": {"$search": words}, "kind": kind, "enabled": {"$ne": False}}
    if project_ids is not None:
        q["project_id"] = {"$in": list(project_ids)}
    try:
        cur = db.resources.find(q, {"_id": 0, "id": 1, "score": {"$meta": "textScore"}}).sort([("score", {"$meta": "textScore"})]).limit(CANDIDATES)
        for r, d in enumerate([d for d in await cur.to_list(CANDIDATES) if d["id"] not in exclude]):
            ranks[d["id"]] = ranks.get(d["id"], 0) + 1 / (60 + r)
    except Exception as e:  # the text index is created at startup; a search must not fail if it is not there yet
        log.warning("keyword search unavailable: %s", e)
    top = sorted(ranks, key=ranks.get, reverse=True)[:limit]
    docs = {d["id"]: d for d in await db.resources.find({"id": {"$in": top}}, {"_id": 0, "embedding": 0}).to_list(len(top) or 1)}
    return [docs[i] for i in top if i in docs], semantic


async def add(db, kind, content, project_id=None, by="", pinned=False, mtype="fact", source=None):
    """Stores one memory. Returns the document, or None when the same scope already holds it (identical or near-identical)."""
    content = (content or "").strip()[:500]
    if not content or await db.resources.find_one({"kind": kind, "project_id": project_id, "content": content}, {"_id": 0, "id": 1}):
        return None
    vec = (await embed([content]) or [None])[0]
    if vec:
        near = await _nearest(db, vec, kind, [project_id])
        if near and near[0][1] >= NEAR_DUPLICATE:
            return None
    doc = {"id": uuid.uuid4().hex[:12], "kind": kind, "project_id": project_id, "name": content[:60], "content": content, "config": {},
           "enabled": True, "created_by": by, "pinned": bool(pinned), "mtype": mtype, "embedding": vec, "version": 1,
           "created_at": _iso(), "updated_at": _iso(), **({"source": source} if source else {})}
    await db.resources.insert_one(doc)
    invalidate()
    doc.pop("_id", None)
    doc.pop("embedding", None)
    return doc


async def embed_doc(db, rid):
    d = await db.resources.find_one({"id": rid, "kind": {"$in": list(KINDS)}}, {"_id": 0, "content": 1})
    if d:
        vec = (await embed([d.get("content") or ""]) or [None])[0]
        await db.resources.update_one({"id": rid}, {"$set": {"embedding": vec}})
        invalidate()


async def backfill(db):
    """Run once at startup: defaults for memories written before search existed, then any missing embeddings."""
    try:
        old = {"kind": "memory", "pinned": {"$exists": False}}
        # the owner's own memories and ones imported from a CLI config stay pinned (they were always shared); agents' are not
        await db.resources.update_many({**old, "$or": [{"created_by": "Owner"}, {"source": {"$exists": True, "$ne": None}}]},
                                       {"$set": {"pinned": True, "mtype": "fact"}})
        await db.resources.update_many(old, {"$set": {"pinned": False, "mtype": "fact"}})
        while True:
            docs = await db.resources.find({"kind": {"$in": list(KINDS)}, "embedding": {"$in": [None]}}, {"_id": 0, "id": 1, "content": 1}).to_list(64)
            if not docs:
                break
            vecs = await embed([d.get("content") or "" for d in docs])
            if not vecs:
                break  # model unavailable: keyword search still works, embeddings are filled on a later start
            for d, v in zip(docs, vecs):
                await db.resources.update_one({"id": d["id"]}, {"$set": {"embedding": v}})
        invalidate()
    except Exception:
        log.exception("memory backfill failed")


_BULLET = re.compile(r"^\s*(?:[-*•–—]+|\d{1,3}[.)])\s+")


def parse_facts(text):
    """Turns a pasted reply (from ChatGPT, Claude, ...) into clean one-line facts."""
    facts, seen, fenced = [], set(), False
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("```"):
            fenced = not fenced
            continue
        if fenced or not s or s.startswith("#") or set(s) <= set("-=_*~ "):
            continue
        s = _BULLET.sub("", s)
        s = re.sub(r"\*\*(.+?)\*\*", r"\1", s).strip().strip("*_`").strip()[:500]
        if len(s) < 8 or s.endswith(":"):  # too short to be a fact, or a heading such as "Work:"
            continue
        key = re.sub(r"\W+", " ", s.lower()).strip()
        if key and key not in seen:
            seen.add(key)
            facts.append(s)
        if len(facts) >= 200:
            break
    return facts
