# Native agents, phase 1 (groundwork): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** fix the reliability gaps that native agents will depend on. A running task can be stopped. Runs don't share a folder. Failing tasks stop retrying. Reviews need a real verdict. Dead connector jobs are freed. Restarts leave a trace. Antigravity gets its whole prompt.

**Architecture:**
- **Stopping a task:** `cli.py` keeps the `Popen` of each run under a key (the task id), so `cli.stop(key)` can kill its process tree. `engine.py` keeps each task's asyncio task, so `stop_task(tid)` can cancel a built-in or provider run.
- **Small engine helpers:** `recover()`, `reap_connector_jobs()`, `verdict()` and `connector_job_live()` are small and tested directly.
- **Antigravity** takes its prompt on stdin through its documented `--input-format stream-json`.

**Tech Stack:** FastAPI, Motor, pytest (`MONGO_URL` for the database tests), React.

**Spec:** `docs/superpowers/specs/2026-11-28-native-agents-design.md` (phase 1 and section C, "Reliability fixes").

## Global Constraints
- `cli.build` stays read-only for every vendor. No flag from `tests/test_cli.py::FORBIDDEN` may appear.
- Staged projects, the requirement loop, connectors, chat and sign-in behave as before, except for the fixes below.
- **Stopping a task:**
  - adds a checkpoint of kind `"stopped"`;
  - never counts as an error;
  - puts work tasks back in `backlog` and review tasks back in `review`, with `assignee_id: None`.
- **Errors:** a task becomes `failed` after its third `error` checkpoint, in every mode.
- **Connector timeout:** a job with no result after `AGENTOS_CONNECTOR_TIMEOUT` (default 1800) + 300 seconds counts as expired.
- **Review verdict:** the match is `VERDICT:\s*(APPROVE|CHANGES)`, case-insensitive, first match wins.
  - The existing cap stays: CHANGES at `review_rounds >= 2` approves.
- **No verdict:** the first miss sends the task back to `review` with `verdict_misses: 1`. The second miss sets status `blocked` and creates an `escalation` approval, using the same shape as the existing ESCALATE path (engine.py:561).
- **Antigravity:** argv `[exe, "-p", "--output-format", "stream-json", "--input-format", "stream-json", "--mode", "plan"]`, plus `--model m`. The stdin is one line: `{"event":"user","message":{"content": <prompt>}}`. If a live run shows `-p` needs a value, the ledger records the corrected form.

## Review Focus
1. Stopping a task at the very moment it finishes on its own: no double release, no stray status, and the agent ends up idle.
2. Stopping a connector task: the job is cancelled, and a late result from the machine changes nothing.
3. Restart while a connector job is running: it stays running (unchanged), and the reaper frees it later.
4. Ordinary error text that happens to mention "verdict" isn't counted as a verdict. Only the `VERDICT:` form counts.
5. An Antigravity prompt with quotes, newlines and non-ASCII text arrives intact through JSON on stdin.

---

### Task 1: Stop a running task
**Files:**
- Modify: `backend/cli.py` (`_exec`, `run`, new `stop`, `_kill_tree`)
- Modify: `backend/engine.py` (`jobs`, `stop_task`, `execute`, `agent_complete`, `tick`, `release`)
- Modify: `backend/server.py` (`POST /api/tasks/{tid}/stop`)
- Modify: `frontend/src/components/TaskSheet.jsx` (Stop button, `task-stop-btn`)
- Test: `backend/tests/test_cli.py`, `backend/tests/test_groundwork.py` (new; database)

**Interfaces:**
- Produces:
  - `cli.run(vendor, model, prompt, timeout=None, key=None) -> dict`. When stopped it gives `{"ok": False, "stopped": True, "error": "Stopped by the owner"}`.
  - `cli.stop(key) -> bool`.
  - `engine.stop_task(tid) -> bool`.
  - `engine.StoppedError`.
  - `engine.jobs: dict[str, asyncio.Task]`.
  - `agent_complete(agent, system, prompt, images=None, key=None)`.

- [ ] **Step 1: Tests.**
  - `test_cli.py::test_stop_kills_a_running_exec`: in a thread, `_exec([python, "-c", "sleep 60"], None, 120, None, key="t1")`. Call `cli.stop("t1")`. The thread finishes within 10 s, and `cli.stop("nope") is False`.
  - `test_groundwork.py::test_stop_a_running_task`: reuse `World` from `test_loop.py`. The fake `agent_complete` sleeps 30 s for the title "Slow". After `tick()`, the task is in `engine.running`. Then `await engine.stop_task(tid)` returns True. After that:
    - the task is in `backlog` with `assignee_id None`;
    - its last checkpoint has kind `stopped`;
    - there is no `error` checkpoint;
    - the agent is `idle`;
    - the task is not in `running`.
  - `test_stop_unknown_task_is_false`.
- [ ] **Step 2:** run them and see them FAIL. Command: `python -m pytest tests/test_cli.py -n 0 -q -k stop`, and with `MONGO_URL`: `tests/test_groundwork.py`.
- [ ] **Step 3: Implement.**
  - **In `cli.py`:**
    - `_exec` registers `p` in `_procs[key]` and removes it in `finally`;
    - `stop(key)` adds `key` to `_stopped` and calls `_kill_tree` (taskkill on Windows, killpg on POSIX, the same code as the timeout path);
    - `run` turns a stopped key into the stopped result and discards `key` from `_stopped`.
  - **In `engine.py`:**
    - `tick` stores `jobs[tid] = asyncio.create_task(...)`, and `release` pops it;
    - `stop_task`: connector jobs are set to `cancelled`, the task is requeued with a stopped checkpoint, the agent goes idle, and `running.discard` runs. Otherwise `cli.stop(tid)` and `jobs[tid].cancel()`;
    - in `execute`, `except (asyncio.CancelledError, StoppedError)` requeues with a `stopped` checkpoint. A cli result with `stopped` raises `StoppedError` inside `agent_complete`.
  - **In `server.py`:** 404 for an unknown task, 409 "Not running" when not running, otherwise `{"ok": True}`.
  - **In `TaskSheet.jsx`:** a Stop button while the status is `in_progress` or `in_review`.
- [ ] **Step 4:** the tests pass, and so does the whole no-database suite.
- [ ] **Step 5:** commit `feat: stop a running task`.

### Task 2: A separate working folder per read-only run
**Files:** `backend/cli.py` (`run`), test `backend/tests/test_cli.py`.
- [ ] **Test `test_each_run_gets_its_own_folder`:** patch `_exec` to record `cwd`. Two `run` calls give two different folders, both under `workdir()/runs`, and both are deleted afterwards.
- [ ] **Implement** with `tempfile.TemporaryDirectory(dir=<workdir>/runs, ignore_cleanup_errors=True)`.
- [ ] Run the tests, then commit `fix: every CLI run gets its own working folder`.

### Task 3: Retry cap for every task, and restart recovery that leaves a trace
**Files:** `backend/engine.py` (`execute` except branch, new `recover()` used by `loop()`), `backend/server.py` (`connector_result` failure branch), test `test_groundwork.py`.
- [ ] **Tests:**
  - `test_staged_task_fails_after_three_errors`: a staged project (`mode: "stages"`) whose task always raises. After it is attempted 3 times, its status is `failed`.
  - `test_recover_requeues_with_a_checkpoint`: insert an `in_progress` task for a built-in agent with status `working`. `await engine.recover()` sets the task to `backlog` with a checkpoint of kind `handoff` mentioning "restarted", and the agent to `idle`. A connector agent's task stays `in_progress` and is added to `running`.
- [ ] **Implement:**
  - `back = "failed" if errors >= 3 else …` in both places;
  - an activity "gave up after 3 errors";
  - `recover()` is the body that today opens `loop()`, plus the checkpoint.
- [ ] Run the tests, then commit `fix: tasks stop retrying after three errors; restarts leave a note`.

### Task 4: A strict review verdict
**Files:** `backend/engine.py` (new `verdict(out)`, the review branch of `finalize`), test `test_groundwork.py` (plus a pure test in `test_cli.py`, or a new `test_verdict.py` with no database).
- [ ] **Tests:**
  - `verdict`:
    - `"VERDICT: APPROVE\n…"` gives approve;
    - `"verdict: changes"` gives changes;
    - `"I approve of the changes"` gives None;
    - `"The verdict is in"` gives None;
    - `"…\nVERDICT: CHANGES\n…VERDICT: APPROVE"` gives changes (the first match wins).
  - Database:
    - a reviewer replying "looks good" twice leaves the task `blocked`, with one pending `escalation` approval for that task, and never `done`;
    - one miss followed by `VERDICT: APPROVE` gives `done`.
- [ ] **Implement** as in the Global Constraints. `test_loop.py`'s fake already answers `VERDICT: APPROVE`.
- [ ] Run the tests (including `test_loop.py`), then commit `fix: a review needs an explicit verdict`.

### Task 5: Connector job reaper and result guard
**Files:** `backend/engine.py` (new `reap_connector_jobs()`, called from `tick`, and `connector_job_live(job, task)`), `backend/server.py` (`connector_result`), test `test_groundwork.py`.
- [ ] **Tests:**
  - `test_reaper_frees_a_dead_connector_job`: a `running` job with `picked_at` 2 hours old, its task `in_progress`, and the agent `working`. After `await engine.reap_connector_jobs()`:
    - the job is `expired`;
    - the task is in `backlog` with an `error` checkpoint "no result from the machine";
    - the agent is idle;
    - the task is not in `running`.
    - A fresh job is untouched.
  - `test_late_result_is_ignored`: `connector_job_live` is False for jobs that are `expired` or `cancelled`, and for a task that is no longer `in_progress`/`in_review` or not assigned to the job's agent.
- [ ] **Implement:**
  - queued jobs are timed from `created_at`, running jobs from `picked_at`;
  - when `connector_job_live` is False, `connector_result` records the output on the job and returns `{"ok": True, "ignored": True}`, with no usage, finalize or cooldown.
- [ ] Run the tests, then commit `fix: free connector jobs that never report back; ignore late results`.

### Task 6: Antigravity gets its whole prompt on stdin
**Files:** `backend/cli.py` (`build` antigravity branch, `run`'s script-wrapper refusal), test `backend/tests/test_cli.py`.
- [ ] **Tests:**
  - update `test_build_commands`, `test_build_is_read_only_and_keeps_prompt` and `test_run_refuses_a_prompt_argument_through_a_script_wrapper`: Antigravity sends the prompt on stdin, so it is allowed through `.CMD`, and the prompt is never in the argv;
  - new `test_antigravity_prompt_is_one_json_line`: `json.loads(stdin)` gives `{"event": "user", "message": {"content": NASTY}}`, a single line ending in `\n`, with nothing cut.
- [ ] **Implement:** remove the `[-30000:]` slice (and `ARG_PROMPT_MAX` if it's unused).
- [ ] **Live check:** one real `cli.run("antigravity", "default", "Reply with exactly: OK")` answers `OK` (one small request). If `-p` needs a value, adjust and record it in the ledger.
- [ ] Commit `fix: Antigravity gets its whole prompt (stdin, stream-json)`.

### Task 7: Docs and graph
- [ ] PRD entry; design.md §5 notes (stop, retry cap, verdict, reaper); README troubleshooting row for "a task is stuck on a machine that went offline".
- [ ] Run `python scripts/update_graph.py`, the full no-database suite, and the database suites with `MONGO_URL`.
- [ ] Commit `docs: phase 1 groundwork`.
