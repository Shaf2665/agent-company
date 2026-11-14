# Requirement-loop endpoints against a local server with a throwaway database (these tests RESET the workspace).
# Projects are created with autopilot off, so no model is called.
# Run: REACT_APP_BACKEND_URL=http://localhost:8001 AGENTOS_ALLOW_RESET=1 python -m pytest tests/test_loop_api.py -n 0
import os

import pytest
import requests

API = (os.environ.get("REACT_APP_BACKEND_URL") or "").rstrip("/") + "/api"
S = requests.Session()
VENDOR = os.environ.get("AGENTOS_TEST_VENDOR", "codex")
pytestmark = pytest.mark.skipif(os.environ.get("AGENTOS_ALLOW_RESET") != "1", reason="resets the workspace; set AGENTOS_ALLOW_RESET=1 on a dev database")
ST = {}


def agent(name, role):
    r = S.post(f"{API}/agents", json={"name": name, "vendor": VENDOR, "role": role, "plan": "Plus", "model": "default", "runtime": "cli"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_setup_company():
    assert S.post(f"{API}/workspace/reset", json={"confirm": "RESET"}).status_code == 200
    body = {"company_name": "TEST_Loop", "ceo": True, "agents": [{"name": "TEST_Ada", "vendor": VENDOR, "role": "pm", "plan": "Plus", "model": "default", "runtime": "cli"}]}
    assert S.post(f"{API}/onboarding", json=body).status_code == 200
    ST["ceo"] = S.get(f"{API}/workspace").json()["ceo_id"]
    ST["pm"], ST["dev"], ST["out"] = agent("TEST_Pia", "pm"), agent("TEST_Linus", "developer"), agent("TEST_Zed", "developer")
    ch = S.get(f"{API}/ceo/channel").json()
    assert ch["agent"]["id"] == ST["ceo"] and ch["channel_id"]


def test_requirements_project_gets_a_manager_and_team():
    p = S.post(f"{API}/projects", json={"name": "TEST_Loop project", "description": "", "mode": "requirements", "autopilot": False}).json()
    ST["pid"] = p["id"]
    assert p["mode"] == "requirements" and p["pm_id"] == ST["pm"] and p["team_ids"] == [ST["pm"]] and p["planning"] is False
    assert S.get(f"{API}/requirements", params={"project_id": p["id"]}).json() == []          # an empty description starts nothing
    p = S.patch(f"{API}/projects/{p['id']}", json={"team_ids": [ST["dev"], "not-an-agent"]}).json()
    assert p["team_ids"] == [ST["pm"], ST["dev"]]                                              # the manager stays on the team, unknown ids are dropped
    p = S.patch(f"{API}/projects/{p['id']}", json={"pm_id": ST["ceo"]}).json()
    assert p["pm_id"] == ST["ceo"] and p["team_ids"][0] == ST["ceo"] and ST["dev"] in p["team_ids"]
    S.patch(f"{API}/projects/{p['id']}", json={"pm_id": ST["pm"], "team_ids": [ST["dev"]]})


def test_tasks_need_an_active_requirement_and_stay_in_the_team():
    pid = ST["pid"]
    r = S.post(f"{API}/tasks", json={"project_id": pid, "title": "TEST_ loose task", "role": "developer"})
    assert r.status_code == 400 and "CEO chat" in r.json()["detail"]
    assert S.post(f"{API}/requirements", json={"project_id": pid, "title": "", "brief": "x"}).status_code == 400
    req = S.post(f"{API}/requirements", json={"project_id": pid, "title": "TEST_ Add payments", "brief": "Take card payments."}).json()
    ST["rid"] = req["id"]
    assert req["status"] == "active"
    second = S.post(f"{API}/requirements", json={"project_id": pid, "title": "TEST_ Add refunds", "brief": "Refund a payment."}).json()
    assert second["status"] == "queued"                                                       # one at a time per project
    t = S.post(f"{API}/tasks", json={"project_id": pid, "title": "TEST_ owner task", "role": "developer"}).json()
    assert t["requirement_id"] == req["id"] and t["round"] == 1 and t["stage_key"] == "requirement"
    assert S.patch(f"{API}/tasks/{t['id']}", json={"assignee_id": ST["out"]}).status_code == 400
    assert S.patch(f"{API}/tasks/{t['id']}", json={"assignee_id": ST["dev"]}).json()["assignee_id"] == ST["dev"]
    listed = S.get(f"{API}/requirements", params={"project_id": pid}).json()
    top = next(x for x in listed if x["id"] == req["id"])
    assert top["total"] == 1 and top["done"] == 0 and top["tasks"][0]["title"] == "TEST_ owner task" and top["project_name"] == "TEST_Loop project"
    assert S.post(f"{API}/requirements/{second['id']}/cancel").json()["status"] == "cancelled"
    assert S.post(f"{API}/requirements/{second['id']}/cancel").status_code == 404
    assert S.post(f"{API}/requirements/nope/confirm").status_code == 404


def test_cancel_drops_unstarted_tasks():
    assert S.post(f"{API}/requirements/{ST['rid']}/cancel").json()["status"] == "cancelled"
    assert S.get(f"{API}/tasks", params={"project_id": ST["pid"]}).json() == []


def test_requirements_cannot_go_to_a_staged_project_and_switch_is_one_way():
    # inserted through the API without a mode: the staged flow, exactly as before this feature
    old = S.post(f"{API}/projects", json={"name": "TEST_Staged", "description": "", "autopilot": False}).json()
    assert old["mode"] == "stages" and "pm_id" not in old
    assert S.post(f"{API}/requirements", json={"project_id": old["id"], "title": "TEST_ x"}).status_code == 400
    sw = S.patch(f"{API}/projects/{old['id']}", json={"mode": "requirements"}).json()
    assert sw["mode"] == "requirements" and sw["pm_id"] == ST["pm"] and sw["team_ids"] == [ST["pm"]]
    assert S.patch(f"{API}/projects/{old['id']}", json={"mode": "stages"}).json()["mode"] == "requirements"


def test_zz_cleanup():
    assert S.post(f"{API}/workspace/reset", json={"confirm": "RESET"}).status_code == 200
