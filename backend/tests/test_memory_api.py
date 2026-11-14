# Memory API and sync rules against a local server with a throwaway database (these tests RESET the workspace).
# Uses the real embedding model. Run:
#   REACT_APP_BACKEND_URL=http://localhost:8001 AGENTOS_ALLOW_RESET=1 python -m pytest tests/test_memory_api.py -n 0
import json
import os

import pytest
import requests

API = (os.environ.get("REACT_APP_BACKEND_URL") or "").rstrip("/") + "/api"
S = requests.Session()
pytestmark = pytest.mark.skipif(os.environ.get("AGENTOS_ALLOW_RESET") != "1", reason="resets the workspace; set AGENTOS_ALLOW_RESET=1 on a dev database")


def add(content, kind="memory", project_id=None, name=None):
    r = S.post(f"{API}/resources", json={"kind": kind, "name": name or content[:60], "content": content, "project_id": project_id})
    assert r.status_code == 200, r.text
    return r.json()


def test_setup():
    assert S.post(f"{API}/workspace/reset", json={"confirm": "RESET"}).status_code == 200


def test_search_by_meaning_and_no_embedding_leaks():
    add("Our production database is PostgreSQL 16 hosted on Neon")
    add("Deployments go out every Friday through GitHub Actions")
    add("The brand colour is teal and the font is Inter")
    add("Review checklist", kind="skill", name="Review checklist")
    r = S.get(f"{API}/memory", params={"q": "which db do we use?"}).json()
    assert r["semantic"] is True and r["items"][0]["content"].startswith("Our production database")
    assert r["total"] == 3 and r["pinned_total"] == 3 and r["synced_cap"] == 50
    page = S.get(f"{API}/memory", params={"limit": 2}).json()
    assert len(page["items"]) == 2 and len(S.get(f"{API}/memory", params={"limit": 2, "skip": 2}).json()["items"]) == 1
    for body in (r, page, S.get(f"{API}/resources").json(), S.get(f"{API}/resources/bundle").json()):
        assert "embedding" not in json.dumps(body)
    assert S.get(f"{API}/memory", params={"kind": "skill"}).status_code == 400


def test_owner_memories_are_pinned_and_pin_can_be_toggled():
    m = S.get(f"{API}/memory", params={"q": "brand colour"}).json()["items"][0]
    assert m["pinned"] is True and m["mtype"] == "fact"
    assert S.patch(f"{API}/resources/{m['id']}", json={"pinned": False}).json()["pinned"] is False
    assert "brand colour" not in S.get(f"{API}/resources/bundle").json()["AGENTS.md"]
    assert S.patch(f"{API}/resources/{m['id']}", json={"pinned": True}).json()["pinned"] is True
    assert "brand colour" in S.get(f"{API}/resources/bundle").json()["AGENTS.md"]
    # editing the text re-indexes it
    S.patch(f"{API}/resources/{m['id']}", json={"content": "Invoices are sent on the first of each month"})
    assert S.get(f"{API}/memory", params={"q": "when do we bill customers"}).json()["items"][0]["id"] == m["id"]


def test_personal_import_preview_save_and_isolation():
    pasted = "# What I know\n- You are a solo founder based in Chennai\n- You prefer short written updates over calls\n1. You work in Python and React\nok\n"
    prev = S.post(f"{API}/memory/personal", json={"text": pasted}).json()
    assert prev["added"] == 0 and len(prev["items"]) == 3
    assert S.get(f"{API}/memory", params={"kind": "personal"}).json()["total"] == 0
    saved = S.post(f"{API}/memory/personal", json={"text": pasted, "save": True}).json()
    assert saved["added"] == 3
    assert S.post(f"{API}/memory/personal", json={"text": pasted, "save": True}).json()["added"] == 0  # duplicates are skipped
    personal = S.get(f"{API}/memory", params={"kind": "personal"}).json()
    assert personal["total"] == 3
    assert S.get(f"{API}/memory", params={"kind": "personal", "q": "where does the owner live"}).json()["items"][0]["content"].endswith("Chennai")
    # never in team memory search, bundles or the CLI export shape
    assert all("Chennai" not in i["content"] for i in S.get(f"{API}/memory", params={"q": "Chennai founder"}).json()["items"])
    assert "Chennai" not in json.dumps(S.get(f"{API}/resources/bundle").json())
    assert "Chennai" not in json.dumps(S.get(f"{API}/resources").json())
    one = S.post(f"{API}/resources", json={"kind": "personal", "name": "x", "content": "The owner speaks Tamil and English", "project_id": "p1"}).json()
    assert one["project_id"] is None
    assert "Tamil" not in json.dumps(S.get(f"{API}/activity").json())


def test_large_memory_does_not_hide_skills_and_sync_is_capped():
    for i in range(230):
        add(f"Meeting note {i}: item{i} was discussed with the supplier about delivery slot {i}")
    res = S.get(f"{API}/resources").json()
    assert any(r["kind"] == "skill" for r in res) and sum(r["kind"] == "memory" for r in res) == 200
    assert S.get(f"{API}/memory").json()["total"] == 233
    # switching off the 50 newest pinned memories must not empty the push: the cap applies to enabled ones
    newest = S.get(f"{API}/memory", params={"limit": 50}).json()["items"]
    for m in newest[:50]:
        S.patch(f"{API}/resources/{m['id']}", json={"enabled": False})
    bundle = S.get(f"{API}/resources/bundle").json()["AGENTS.md"]
    assert bundle.count("\n- ") == 50 and "Review checklist" in bundle
    # an old memory is still found among hundreds
    assert S.get(f"{API}/memory", params={"q": "which db do we use?"}).json()["items"][0]["content"].startswith("Our production database")


def test_zz_cleanup():
    assert S.post(f"{API}/workspace/reset", json={"confirm": "RESET"}).status_code == 200
