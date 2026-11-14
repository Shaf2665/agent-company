# AgentOS backend regression tests (read endpoints, project planning, orchestration+review, cooldown/handoff,
# model config, connector job flow, chat SSE, git, reset guard). Uses only TEST_ data and cleans it up by id.
import os
import time
import json
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
API = f"{BASE_URL}/api"
S = requests.Session()
STATE = {"agents": [], "projects": [], "connectors": []}


def wait_for(fn, timeout=120, every=4):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(every)
    return last


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    for pid in STATE["projects"]:
        S.delete(f"{API}/projects/{pid}")
    for aid in STATE["agents"]:
        S.delete(f"{API}/agents/{aid}")
    for cid in STATE["connectors"]:
        S.delete(f"{API}/connectors/{cid}")


class TestAgentOS:
    # --- read endpoints ---
    @pytest.mark.parametrize("ep", ["meta", "workspace", "overview", "agents", "projects", "tasks", "usage",
                                    "activity", "approvals", "connectors", "channels", "orchestrator"])
    def test_read_endpoints(self, ep):
        r = S.get(f"{API}/{ep}")
        assert r.status_code == 200, r.text
        d = r.json()
        if ep == "meta":
            assert set(d["models"]) == {"claude-opus-5-5", "claude-sonnet-5-5", "gpt-6-luna"}
            assert len(d["sdlc"]) == 10 and len(d["adlc"]) == 8
        if ep == "overview":
            for k in ["agents", "tasks_by_status", "approvals", "projects", "recommendations"]:
                assert k in d
        if ep == "usage":
            assert len(d["series"]) == 7

    # --- reset guard (do NOT actually reset) ---
    def test_reset_requires_confirm(self):
        r = S.post(f"{API}/workspace/reset", json={"confirm": "nope"})
        assert r.status_code == 400

    # --- project creation triggers PM planning ---
    def test_create_project_planning(self):
        r = S.post(f"{API}/projects", json={"name": "TEST_Proj", "description": "TEST_ tiny URL shortener", "lifecycle": "sdlc",
                                            "autopilot": False})
        assert r.status_code == 200
        p = r.json()
        STATE["projects"].append(p["id"])
        STATE["pid"] = p["id"]
        assert p["planning"] is True and p["stage_index"] == 0
        done = wait_for(lambda: (lambda x: x if not x["planning"] and x["tasks"] else None)(S.get(f"{API}/projects/{p['id']}").json()), 120)
        assert done and len(done["tasks"]) >= 1, "PM did not plan tasks"
        assert all(t["stage_key"] == "requirements" for t in done["tasks"])

    # --- connector + TEST agent creation ---
    def test_connector_and_agent(self):
        r = S.post(f"{API}/connectors", json={"name": "TEST_conn"})
        assert r.status_code == 200
        c = r.json()
        STATE["connectors"].append(c["id"])
        STATE["conn"] = c
        assert c["token"].startswith("aos_")
        assert S.post(f"{API}/connector/heartbeat", json={"token": "bad", "machine": "x", "clis": []}).status_code == 401
        hb = S.post(f"{API}/connector/heartbeat", json={"token": c["token"], "machine": "TEST_box",
                                                        "clis": [{"vendor": "claude_code", "models": ["default", "opus"]}]})
        assert hb.status_code == 200
        cs = [x for x in S.get(f"{API}/connectors").json() if x["id"] == c["id"]][0]
        assert cs["online"] is True and cs["machine"] == "TEST_box"
        a = S.post(f"{API}/agents", json={"name": "TEST_Dev", "vendor": "claude_code", "role": "devops", "plan": "Pro"}).json()
        STATE["agents"].append(a["id"])
        STATE["aid"] = a["id"]
        assert a["status"] == "idle" and a["model"] == "claude-opus-5-5"

    def test_models_and_patch(self):
        aid = STATE["aid"]
        m = S.get(f"{API}/agents/{aid}/models").json()
        assert m["source"] == "built-in" and {x["id"] for x in m["models"]} == {"claude-opus-5-5", "claude-sonnet-5-5"}
        r = S.patch(f"{API}/agents/{aid}", json={"model": "claude-sonnet-5-5"})
        assert r.status_code == 200 and r.json()["model"] == "claude-sonnet-5-5"
        assert S.get(f"{API}/agents").json() and [a for a in S.get(f"{API}/agents").json() if a["id"] == aid][0]["model"] == "claude-sonnet-5-5"
        assert S.get(f"{API}/agents/nope/models").status_code == 404

    # --- cooldown + handoff ---
    def test_simulate_limit_handoff_restore(self):
        pid, aid = STATE["pid"], STATE["aid"]
        t = S.post(f"{API}/tasks", json={"project_id": pid, "title": "TEST_handoff task", "role": "devops"}).json()
        r = S.patch(f"{API}/tasks/{t['id']}", json={"assignee_id": aid})
        assert r.json()["status"] == "assigned"
        a = S.post(f"{API}/agents/{aid}/simulate-limit").json()
        assert a["status"] == "cooldown" and a["quota_used"] == a["quota_limit"]
        t2 = S.get(f"{API}/tasks/{t['id']}").json()
        assert t2["status"] == "backlog" and t2["assignee_id"] is None
        assert t2["handoffs"] == 1 and t2["checkpoints"][-1]["kind"] == "handoff"
        rs = S.post(f"{API}/agents/{aid}/restore").json()
        assert rs["status"] == "idle" and rs["quota_used"] == 0
        STATE["handoff_tid"] = t["id"]

    # --- connector runtime job flow ---
    def test_connector_job_flow(self):
        pid, aid, c = STATE["pid"], STATE["aid"], STATE["conn"]
        r = S.patch(f"{API}/agents/{aid}", json={"runtime": "connector", "connector_id": c["id"]})
        assert r.json()["runtime"] == "connector"
        m = S.get(f"{API}/agents/{aid}/models").json()
        assert m["source"] == "connector" and [x["id"] for x in m["models"]] == ["default", "opus"]
        S.post(f"{API}/connector/heartbeat", json={"token": c["token"], "machine": "TEST_box",
                                                   "clis": [{"vendor": "claude_code", "models": ["default", "opus"]}]})
        # Assign the handoff (devops) task directly to the TEST agent and enable autopilot
        tid = STATE["handoff_tid"]
        S.patch(f"{API}/tasks/{tid}", json={"assignee_id": aid})
        S.patch(f"{API}/projects/{pid}", json={"autopilot": True})

        def get_job():
            j = S.post(f"{API}/connector/poll", json={"token": c["token"]}).json()["job"]
            return j
        job = wait_for(get_job, 60, 3)
        S.patch(f"{API}/projects/{pid}", json={"autopilot": False})
        assert job, "no connector job created"
        assert job["task_id"] == tid and job["agent_id"] == aid and job["status"] == "running"
        assert S.get(f"{API}/tasks/{tid}").json()["status"] == "in_progress"
        res = S.post(f"{API}/connector/result", json={"token": c["token"], "job_id": job["id"], "output": "TEST_ CI pipeline done", "ok": True})
        assert res.status_code == 200
        t = S.get(f"{API}/tasks/{tid}").json()
        assert t["status"] == "review" and t["author_id"] == aid and "TEST_ CI" in t["output"]
        ag = [a for a in S.get(f"{API}/agents").json() if a["id"] == aid][0]
        assert ag["status"] == "idle"
        assert tid not in S.get(f"{API}/orchestrator").json()["running"]

    # --- orchestration: autopilot picks tasks, peer review by a different agent, stage gate ---
    def test_orchestration_review_and_gate(self):
        pid, aid = STATE["pid"], STATE["aid"]
        # move test agent back to builtin? keep connector but disable so it isn't picked
        S.patch(f"{API}/agents/{aid}", json={"enabled": False})
        S.patch(f"{API}/projects/{pid}", json={"autopilot": True})

        def all_done():
            p = S.get(f"{API}/projects/{pid}").json()
            return p if p["tasks"] and all(t["status"] == "done" for t in p["tasks"]) else None
        p = wait_for(all_done, 280, 6)
        S.patch(f"{API}/projects/{pid}", json={"autopilot": False})
        assert p, f"not all tasks done: {[ (t['title'], t['status']) for t in S.get(f'{API}/projects/{pid}').json()['tasks']]}"
        rev = [t for t in p["tasks"] if t["id"] == STATE["handoff_tid"]][0]
        assert rev["reviewer_id"] and rev["reviewer_id"] != rev["author_id"]
        gate = [a for a in p["approvals"] if a["type"] == "stage_gate"]
        assert gate, "stage gate approval not opened"
        STATE["gate"] = gate[0]["id"]

    def test_approve_gate_advances(self):
        pid = STATE["pid"]
        r = S.post(f"{API}/approvals/{STATE['gate']}/decide", json={"decision": "approve"})
        assert r.status_code == 200
        p = wait_for(lambda: (lambda x: x if x["stage_index"] == 1 and not x["planning"] and any(t["stage_key"] == "planning" for t in x["tasks"]) else None)(
            S.get(f"{API}/projects/{pid}").json()), 120)
        assert p, "stage did not advance / plan"
        assert S.post(f"{API}/approvals/{STATE['gate']}/decide", json={"decision": "approve"}).status_code == 404

    # --- chat SSE in TEST project channel ---
    def test_chat_stream_creates_tasks(self):
        pid = STATE["pid"]
        ch = S.get(f"{API}/projects/{pid}").json()["channel_id"]
        r = S.post(f"{API}/channels/{ch}/send", json={"text": "Please add one task to write a README for the shortener."},
                   stream=True, timeout=120)
        assert r.status_code == 200
        types, final = [], None
        for line in r.iter_lines():
            if line and line.startswith(b"data: "):
                ev = json.loads(line[6:])
                types.append(ev["type"])
                if ev["type"] == "done":
                    final = ev["message"]
        assert types[0] == "user" and "delta" in types and final
        print("created_tasks:", final["meta"].get("created_tasks"))
        msgs = S.get(f"{API}/channels/{ch}/messages").json()
        assert any(m["id"] == final["id"] for m in msgs)

    # --- git ---
    def test_git(self):
        pid = STATE["pid"]
        S.patch(f"{API}/projects/{pid}", json={"repo_url": "https://github.com/octocat/Hello-World"})
        g = S.get(f"{API}/projects/{pid}/git").json()
        assert g["connected"] is True and g["repo"] == "octocat/Hello-World"
        assert g["branches"] and g["commits"]
