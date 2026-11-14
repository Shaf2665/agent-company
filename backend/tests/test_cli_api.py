# Subscription-CLI runtime, against a local server with a throwaway database (these tests RESET the workspace).
# They spend a few small real requests on the Codex subscription.
# Run: REACT_APP_BACKEND_URL=http://localhost:8001 AGENTOS_ALLOW_RESET=1 python -m pytest tests/test_cli_api.py -n 0
import os
import time

import pytest
import requests

API = (os.environ.get("REACT_APP_BACKEND_URL") or "").rstrip("/") + "/api"
S = requests.Session()
VENDOR = os.environ.get("AGENTOS_TEST_VENDOR", "codex")
pytestmark = pytest.mark.skipif(os.environ.get("AGENTOS_ALLOW_RESET") != "1", reason="resets the workspace; set AGENTOS_ALLOW_RESET=1 on a dev database")


def reset():
    assert S.post(f"{API}/workspace/reset", json={"confirm": "RESET"}).status_code == 200


def wait_for(fn, timeout=420, every=3):  # under uvicorn's 5s keep-alive, so the pooled connection is never reused after the server closed it
    end = time.time() + timeout
    while time.time() < end:
        got = fn()
        if got:
            return got
        time.sleep(every)
    return None


def ceo_body(**extra):
    return {"company_name": "TEST_Co", "ceo": True,
            "agents": [{"name": "TEST_Ceo", "vendor": VENDOR, "role": "pm", "plan": "Plus", "model": "default", "runtime": "cli"}], **extra}


def test_detect_lists_five_vendors():
    d = S.get(f"{API}/cli/detect").json()
    assert [c["vendor"] for c in d] == ["claude_code", "codex", "copilot", "antigravity", "cursor"]
    assert all(c["models"][0] == "default" and "exe" not in c for c in d)
    assert next(c for c in d if c["vendor"] == VENDOR)["installed"] is True
    assert next(c for c in d if c["vendor"] == "copilot")["quota_unit"] == "requests"


def test_cli_test_bad_vendor():
    assert S.post(f"{API}/cli/test", json={"vendor": "aider"}).status_code == 400


def test_cli_test_bad_model_reports_error():
    r = S.post(f"{API}/cli/test", json={"vendor": VENDOR, "model": "no-such-model"}).json()
    assert r["ok"] is False and r["error"]


def test_cli_test_ok():
    r = S.post(f"{API}/cli/test", json={"vendor": VENDOR}).json()
    assert r["ok"] is True and r["reply"] == "OK", r
    assert r["usage"]["source"] == "live" and r["usage"]["windows"] and r["usage"]["unit"] == "%"


def test_onboarding_rejects_non_cli_ceo():
    reset()
    body = ceo_body()
    body["agents"][0]["runtime"] = "builtin"
    assert S.post(f"{API}/onboarding", json=body).status_code == 400
    assert S.get(f"{API}/workspace").json().get("onboarded") is False


def test_onboarding_legacy_shape():
    reset()
    r = S.post(f"{API}/onboarding", json={"company_name": "TEST_Legacy", "agents": [
        {"name": "TEST_Ada", "vendor": "claude_code", "role": "pm", "plan": "Max", "model": "claude-sonnet-5-5", "runtime": "builtin"}]})
    assert r.status_code == 200
    a = S.get(f"{API}/agents").json()[0]
    assert a["runtime"] == "builtin" and a["quota_limit"] == 900000 and not S.get(f"{API}/workspace").json().get("ceo_id")


def test_onboarding_ceo_without_project():
    reset()
    assert S.post(f"{API}/onboarding", json=ceo_body()).status_code == 200
    ws, agents = S.get(f"{API}/workspace").json(), S.get(f"{API}/agents").json()
    assert ws["onboarded"] is True and ws["ceo_id"] == agents[0]["id"] and len(agents) == 1
    assert agents[0]["runtime"] == "cli" and agents[0]["quota_unit"] == "%" and agents[0]["quota_limit"] == 100
    assert S.get(f"{API}/projects").json() == []


def test_solo_ceo_plans_runs_and_finishes_a_reviewed_task():
    reset()
    r = S.post(f"{API}/onboarding", json=ceo_body(project={"name": "TEST_Hello", "lifecycle": "sdlc", "autopilot": True,
                                                           "description": "A single static HTML page that says hello. Keep everything tiny."})).json()
    pid = r["project"]["id"]
    assert wait_for(lambda: [t for t in S.get(f"{API}/tasks", params={"project_id": pid}).json()]), "the CEO never planned the stage"
    t = S.post(f"{API}/tasks", json={"project_id": pid, "title": "TEST_ write index.html", "role": "developer", "priority": 9,
                                     "description": "Write one tiny index.html that shows the word Hello."}).json()
    done = wait_for(lambda: (lambda x: x if x["status"] == "done" else None)(S.get(f"{API}/tasks/{t['id']}").json()))
    assert done, "the developer task never finished with a single agent"
    assert any(c["text"].startswith("Completed without peer review") for c in done["checkpoints"])
    agent = S.get(f"{API}/agents").json()[0]
    assert agent["windows"] and agent["quota_unit"] == "%" and agent["stats"]["tokens"] > 1000
    u = S.get(f"{API}/usage").json()
    assert [s["vendor"] for s in u["subscriptions"]] == [VENDOR] and u["subscriptions"][0]["windows"]
    S.patch(f"{API}/projects/{pid}", json={"autopilot": False})


def test_zz_cleanup():
    reset()
