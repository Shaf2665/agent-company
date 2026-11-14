# CEO Requirement Loop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner chats with the CEO; a confirmed requirement goes to a project's manager, who runs an assign → summaries → assign-again loop with the project's team until one final owner approval.

**Architecture:** `backend/loop.py` owns the requirement state machine and is driven from the orchestrator's existing 5-second pass (database checks only; model calls happen only on events). `engine.py` scopes assignment to a project's team and skips stage logic for `requirements` projects. `server.py` adds the CEO-chat protocol, requirement endpoints and two approval types. Frontend: a CEO chat page, a Team card and Requirements list on the project page.

**Tech Stack:** FastAPI, Motor/MongoDB, React. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-11-14-ceo-requirement-loop-design.md` plus the owner's addition: the CEO chat is also a general chatbot (any question, history, no 150-word cap).

## Global Constraints

- Staged projects (`mode` missing or `"stages"`) behave exactly as before; `POST /api/projects` and `/api/onboarding` default to staged when `mode` is omitted.
- Nothing starts without the owner's confirmation (requirement) or approval (new project).
- Caps: 5 rounds, 5 tasks per round, one extra round per rejection; three errors fail a task; one active requirement per project.
- No model call on a schedule. A failed manager call is retried only after 10 minutes.
- A `requirements` project's tasks are assigned only within `team_ids`.
- No commits unless the owner asks.

## Review Focus

1. Manager reply that is neither `DONE:` nor valid tasks, or tasks that all repeat earlier titles → the loop ends in `review`, it never spins.
2. Manager or model failing repeatedly → no hot retry loop; at most one call per 10 minutes per requirement.
3. Server restart while a manager call is in flight → the requirement resumes.
4. Owner confirming twice, or confirming while another requirement is active → one active, the other queued, no duplicate rounds.
5. A task picked up by an agent outside the team; a hand-added task with no active requirement.

---

### Task 1: `backend/loop.py` and engine hooks
Files: create `backend/loop.py`, `backend/tests/test_loop.py`; modify `backend/engine.py` (`choose_agent(team=)`, `tick`, `check_stage`, error path → `failed` after 3 errors for requirement tasks).
Produces: `create_requirement`, `confirm`, `cancel`, `request_changes`, `tick`, `parse_plan`, `manager_for`, `summaries`.
- [ ] Tests (throwaway DB, stubbed `engine.agent_complete`): full two-round run to `review` → approval opened after merges are decided; rejection adds a round; cap forces `DONE`; malformed reply and all-duplicate tasks end the loop; queued second requirement; stale claim retried, fresh claim not; team-only assignment; staged project untouched.

### Task 2: API
Files: modify `backend/server.py`, `backend/ext.py`; `backend/tests/test_loop_api.py` (live local server).
- `ProjectIn/ProjectPatch`: `mode`, `pm_id`, `team_ids`; `make_project` for `requirements` mode (default manager/team, first requirement from the description).
- `GET /api/requirements`, `POST /api/requirements`, `POST /api/requirements/{id}/confirm|cancel`, `GET /api/ceo/channel`.
- `send_message`: in the CEO's direct channel, chatbot prompt + `REQUIREMENT:` / `NEW PROJECT:` protocol; `TASK:`/`ASSIGN:` rules for `requirements` projects.
- `decide`: `requirement_done`, `project_proposal`; declined merge → `request_changes`. `create_task` / `patch_task` rules. Overview recommendations.

### Task 3: Frontend
Files: create `frontend/src/pages/Ceo.jsx`; modify `App.js`, `Layout.jsx`, `ProjectDetail.jsx`, `Projects.jsx`, `Approvals.jsx`, `Agents.jsx` (org chart), `Onboarding.jsx` (mode).

### Task 4: Live verification, docs, review
- Codex CEO + a second and third agent: chat → draft → confirm → rounds → final approval, in a browser at both widths. PRD, design.md, README. Fresh-context review; fix findings with tests; clean up.
