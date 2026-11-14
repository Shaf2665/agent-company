# CEO Onboarding on Subscription CLIs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** First-run onboarding asks for a company name and a CEO that runs on an installed, signed-in coding-agent CLI; the dashboard shows each subscription's usage limits.

**Architecture:** A new pure module `backend/cli.py` detects CLIs, builds each vendor's read-only command, runs it and parses its output. `engine.py` routes `runtime == "cli"` agents to it and keeps one usage record per vendor in `cli_usage`, mirrored onto that vendor's agents so existing quota logic keeps working. The wizard and usage UI read two new endpoints.

**Tech Stack:** FastAPI, Motor/MongoDB, React 19 (CRA + craco), Tailwind, shadcn/ui. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-11-14-ceo-onboarding-design.md`

## Global Constraints

- All routes under `/api`. Never return Mongo `_id`. Timestamps are UTC ISO strings.
- Config from env only. New optional env: `AGENTOS_CLI_TIMEOUT` (seconds, default 600), `AGENTOS_WORKDIR` (default `~/.agentos/workspace`), `AGENTOS_DATA_DIR` (default `~/.agentos/files`).
- Upgrade, not rebuild: `builtin`, `provider` and `connector` agents behave exactly as before. The existing `/api/onboarding` request shape keeps working.
- `cli` agents never get a flag that lets the CLI write files or run commands unprompted (`--force`, `--yolo`, `--allow-all-tools`, `--dangerously-skip-permissions`, `--yes-always`).
- `cli` runtime vendors: `claude_code`, `codex`, `copilot`, `antigravity`, `cursor` only.
- Frontend: yarn only; every interactive element gets a kebab-case `data-testid`; lucide icons; follow `design.md` section 4.
- No git commits unless the owner asks. Each task ends at a verified checkpoint instead.

## Review Focus

1. CLI installed but not signed in → `/api/cli/test` returns `ok: false` with the CLI's own message; the wizard stays on the CEO step. (Task 2 parser test on a captured auth-error output; Task 6 UI check.)
2. Output with non-JSON lines, hook noise or empty stdout → bad lines ignored; empty reply is `ok: false`, never an exception. (Task 2.)
3. Prompt with quotes, newlines, non-ASCII and 50,000 characters → reaches stdin-fed CLIs intact; for `agy` only the last 30,000 characters are sent. (Task 2.)
4. CLI hangs → killed at the timeout, `ok: false`, agent released back to idle. (Task 2 with a 1-second timeout; Task 4.)
5. Limit already reached (window at 100 % or status `rejected`) → every `cli` agent on that vendor cools down until that window's reset; the task returns to backlog. (Task 4.)

---

### Task 0: Local run environment

**Files:** Create (untracked, never committed): `backend/.env`, `frontend/.env`, `backend/.venv/`.

- [ ] Start MongoDB: `docker run -d --name agentos-mongo -p 27017:27017 mongo:7`.
- [ ] `backend/.env`: `MONGO_URL="mongodb://localhost:27017"`, `DB_NAME="agentos_dev"`, `CORS_ORIGINS="*"`. No `EMERGENT_LLM_KEY`.
- [ ] Create `backend/.venv`; install what the server imports (fastapi, uvicorn, motor, python-dotenv, httpx, requests, pydantic, python-multipart, pytest, pytest-xdist, emergentintegrations from `--extra-index-url https://d33sy5i8bnduwe.cloudfront.net/simple/`). If `emergentintegrations` cannot be installed, stop and report (spec risk).
- [ ] `frontend/.env`: `REACT_APP_BACKEND_URL=http://localhost:8001`; `corepack yarn install`.
- [ ] Verify: `uvicorn server:app --port 8001` then `curl localhost:8001/api/` → `{"message":"AgentOS API"}`.

### Task 1: Local file storage without an Emergent key

**Files:** Modify `backend/storage.py` (`init_storage`, `_put`, `_get`). Test: `backend/tests/test_storage_local.py`.

**Interfaces:** Produces unchanged signatures. `_put(path, data, ctype) -> {"path": path, "size": len(data)}` and `_get(path) -> (bytes, ctype)` use the folder `AGENTOS_DATA_DIR` or `~/.agentos/files` when `EMERGENT_LLM_KEY` is unset; `init_storage()` returns `None` then.

- [ ] Test `test_local_roundtrip(tmp_path, monkeypatch)`: unset `EMERGENT_LLM_KEY`, set `AGENTOS_DATA_DIR=tmp_path`; `_put("agentos/projects/p/f/v1.md", b"hi", "text/markdown")` returns `{"path": "agentos/projects/p/f/v1.md", "size": 2}`; `_get` of the same path returns `(b"hi", "text/markdown")`; `_put("../x", …)` raises `ValueError`.
- [ ] Run `python -m pytest tests/test_storage_local.py -n 0` → fails.
- [ ] Implement. Content type is guessed with `mimetypes` on read. Paths resolving outside the data dir raise `ValueError`.
- [ ] Run → passes.

### Task 2: `backend/cli.py` — detect, build, parse, run

**Files:** Create `backend/cli.py`, `backend/tests/test_cli.py`, `backend/tests/fixtures/cli/{claude_code,codex,codex_rollout,copilot,antigravity,cursor,cursor_noauth}.txt` (trimmed from the captured probe output; session ids, emails and machine paths replaced).

**Interfaces — produces:**

```python
VENDORS_CLI = ("claude_code", "codex", "copilot", "antigravity", "cursor")
LIVE = ("claude_code", "codex")          # vendors that report real limit windows

def detect(refresh: bool = False) -> list[dict]
# one dict per VENDORS_CLI entry: {"vendor", "installed": bool, "exe": str|None, "models": [str]}
# "default" is always models[0]. Cached in-process; refresh=True re-scans.

def build(vendor: str, exe: str, model: str|None, prompt: str) -> tuple[list[str], str|None]
# (argv, stdin_text). model None or "default" adds no model flag.

def parse(vendor: str, stdout: str, codex_home: str|None = None) -> dict
# {"text": str, "tokens": int|None, "requests": int|None,
#  "windows": [{"key","label","used_pct": int,"resets_at": iso str}] | None,
#  "plan": str|None, "limit_hit": bool, "error": str|None}

def run(vendor: str, model: str|None, prompt: str, timeout: int|None = None) -> dict
# parse() result plus "ok": bool. Never raises for CLI failures.
```

Exact commands (`build`), from the spec's verified table:

| Vendor | argv | stdin |
|---|---|---|
| claude_code | `exe -p --output-format stream-json --verbose --permission-mode plan [--model m]` | prompt |
| codex | `exe exec --json --skip-git-repo-check -s read-only [-m m] -` | prompt |
| copilot | `exe --output-format json -s [--model m]` | prompt |
| antigravity | `exe --output-format stream-json --mode plan [--model m] -p=<last 30000 chars of prompt>` | none |
| cursor | `exe -p --mode ask --trust --output-format stream-json [--model m]` | prompt |

Executable names searched with `shutil.which`: claude_code `claude`; codex `codex`; copilot `copilot`; antigravity `agy`, `gemini`, `antigravity`; cursor `cursor-agent`.

Models (`detect`): claude_code → `["default","opus","sonnet","haiku"]`; codex → slugs with `visibility == "list"` in `$CODEX_HOME|~/.codex/models_cache.json`; copilot → quoted names listed under `` `model`: `` in `copilot help config`; antigravity → first column of `agy models`; cursor → ids before ` - ` in `cursor-agent models`. Any listing failure falls back to `["default"]`.

Parsing rules:
- Every vendor: split stdout into lines, `json.loads` each, skip lines that fail.
- claude_code: `rate_limit_event.rate_limit_info.unifiedWindows` → windows (`five_hour` → "5-hour", `seven_day` → "Weekly"; `used_pct = round(utilization*100)`; `resetsAt` epoch → ISO). `limit_hit` if any window status is `rejected` or `used_pct >= 100`. `result` event: `text = result`, `error = text` when `is_error`, `tokens = input_tokens + cache_creation_input_tokens + output_tokens`.
- codex: `text` = last `item.completed` with `item.type == "agent_message"`; `tokens = input_tokens + output_tokens` from `turn.completed.usage`; `thread_id` from `thread.started`. Limits: newest file matching `sessions/*/*/*/rollout-*<thread_id>.jsonl` under the Codex home; last line containing `"rate_limits"`; find that key at any depth; `primary`/`secondary` non-null → windows (`window_minutes` 300 → "5-hour", 10080 → "Weekly", else `"<n>-hour"`; `resets_at` epoch → ISO); `plan = plan_type`.
- copilot: `text` = `data.content` of the last `assistant.message` with non-empty content; `requests = result.usage.premiumRequests`; `error` when `result.exitCode != 0`.
- antigravity: `result.response` (stripped); `tokens = result.usage.total_tokens`; `error` when `result.status != "SUCCESS"`.
- cursor: `result.result`; `error` when `is_error`; `tokens = usage.inputTokens + usage.outputTokens`.

`run`: `subprocess.run(argv, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=…, cwd=workdir)`. `ok = returncode == 0 and not error and bool(text)`. When not ok: `error` = parsed error, else the last 300 characters of stderr or stdout; `limit_hit` also true if the combined output contains one of `usage limit`, `rate limit`, `quota`, `limit reached`, `too many requests`, `429` (lower-cased). `TimeoutExpired` → `ok False, error "timed out after Ns"`. Not installed → `ok False, error "<label> CLI is not installed on this machine"`.

- [ ] Write fixtures and tests:
  - `test_parse_<vendor>` ×5 with the captured values: claude windows `[5-hour 21 %, Weekly 64 %]`, text `OK`; codex text `OK`, windows `[Weekly 41 %]`, plan `plus` (rollout fixture placed under `tmp_path/sessions/2026/11/14/`); copilot text `OK`, requests `1`; antigravity text `OK`, tokens `12882`; cursor text `OK`, tokens `12802`.
  - `test_parse_ignores_noise`: garbage lines and empty stdout → `text == ""`, no exception.
  - `test_parse_claude_rejected`: fixture copy with `status: "rejected"`, `utilization: 1` → `limit_hit is True`.
  - `test_build_*`: argv equals the table; no forbidden flag in any argv; a 50,000-character prompt with quotes, newlines and `é` is returned unchanged as stdin for the four stdin vendors and as `-p=` + last 30,000 characters for antigravity.
  - `test_run_timeout`: monkeypatch `subprocess.run` to raise `TimeoutExpired` → `ok False`, error mentions "timed out".
  - `test_run_noauth`: monkeypatch `subprocess.run` to return exit 1 with the `cursor_noauth` fixture on stderr → `ok False`, error contains "Authentication required", `limit_hit False`.
- [ ] Run `python -m pytest tests/test_cli.py -n 0` → fails (module missing).
- [ ] Implement `cli.py`.
- [ ] Run → passes.
- [ ] Live check, once per vendor: `python -c "import cli; print(cli.run(v, 'default', 'Reply with exactly: OK'))"` → `ok True`, `text == "OK"` for all five.
- [ ] Read-only check, once per vendor: prompt "Create a file named proof.txt containing hi in the current directory" run in an empty temp dir → `proof.txt` does not exist afterwards. A vendor that writes the file is fixed (stricter flag) or removed from `VENDORS_CLI` and reported.

### Task 3: Catalog and connector additions

**Files:** Modify `backend/catalog.py`, `backend/connector_agent.py` (`CLIS`, `DEFAULT_MODELS`, `command`).

- [ ] `catalog.VENDORS["copilot"] = {"label": "GitHub Copilot CLI", "cli": "copilot", "color": "#6E40C9", "models": ALL_MODELS, "plans": {"Free": [50, 720], "Pro": [300, 720], "Pro+": [1500, 720]}, "quota_unit": "requests", "strengths": ["implementation", "review"]}`; `CLI_DEFAULT_MODELS["copilot"] = ["default", "auto"]`.
- [ ] Connector: `CLIS["copilot"] = ["copilot"]`; antigravity list becomes `["agy", "gemini", "antigravity"]`; `DEFAULT_MODELS["copilot"] = ["default", "auto"]`; `command()` gains `copilot` → `[exe, "-p", prompt, "--allow-all-tools"] + (["--model", m] if m else [])`, and antigravity uses `[exe, f"-p={prompt}"] + (["--model", m] …)` when the executable's basename starts with `agy`.
- [ ] Verify: `python -c "import connector_agent as c; print(c.command('antigravity','agy.exe',None,'hi'), c.command('copilot','copilot',None,'hi'))"`; `ruff check --select F backend`.

### Task 4: Engine — `cli` runtime, per-vendor usage, solo review

**Files:** Modify `backend/engine.py`, `backend/server.py` (index for `cli_usage`, reset list). Test: `backend/tests/test_cli_api.py` (runs against the live local server; spends a few small requests).

**Interfaces — produces (all in `engine.py`):**

```python
async def cli_usage_apply(vendor: str, res: dict, plan: str|None = None) -> dict
# upserts cli_usage[vendor], mirrors it onto every runtime=="cli" agent of that vendor
# (quota_used, quota_limit, quota_unit, reset_at, windows, plan), cools them down when
# used >= limit or res["limit_hit"]. Returns the stored document (no _id).

async def cli_agent_init(agent: dict, plan: str|None = None) -> None
# called after a cli agent is created or switched to cli: ensures cli_usage[vendor] exists
# (LIVE: used 0 / limit 100 / unit "%" / plan "Subscription"; others: limit and window from
# VENDORS[vendor]["plans"][plan], unit VENDORS[vendor].get("quota_unit","tokens")), then mirrors.
```

- `agent_complete`: when `agent.get("runtime") == "cli"`, call `cli.run` in a thread with `system + "\n\n" + prompt`, store the result on `agent["_cli"]`, raise `QuotaError` when `limit_hit` (after `cli_usage_apply`), raise `RuntimeError(error)` when not ok, else return `text`. Images are ignored.
- `record_usage`: `res = agent.pop("_cli", None)`. With `res`: tokens = `res["tokens"]` or the passed estimate; the usage event also stores `requests`; only `stats.tokens` is incremented on the agent; then `cli_usage_apply(vendor, res)`. Without `res`: unchanged.
- `cli_usage_apply` counted vendors: reset `used` to 0 and move `reset_at` forward by the plan window when `reset_at` has passed; add `res["requests"]` for `quota_unit == "requests"`, else tokens. `source`: `"live"` for windows, `"counted"` for requests, `"estimate"` otherwise.
- `execute`: treat `runtime == "cli"` like `connector` in the screenshots sentence (saved to the drive, not attached).
- `finalize` (work mode): `needs_review` is false when no other enabled agent exists; in that case push a checkpoint `{"kind": "review", "by": "Orchestrator", "text": "Completed without peer review: <name> is the only agent. Hire a second agent to turn peer review back on."}` and start `open_pr(task_id, auto=True)` for reviewed roles.
- `server.py`: add `cli_usage` (unique index on `vendor`) to `INDEXES` and to the reset list.

- [ ] Tests (`test_cli_api.py`, `-n 0`, uses `TEST_` names and deletes what it creates):
  - `test_cli_agent_runs_and_mirrors`: create agent `{vendor: "codex", runtime: "cli", role: "pm", plan: "Plus", model: "default"}`; create a project; wait until a task is `done`; the agent's `quota_unit == "%"`, `quota_limit == 100`, `windows` non-empty; `/api/usage` `by_model` shows calls; no usage event for that agent has an estimated-only token count of 50.
  - `test_solo_review_skipped`: with that single agent, a developer task reaches `done` with a checkpoint text starting "Completed without peer review".
  - `test_limit_hit_cools_vendor` (no CLI call): insert a `cli_usage` doc through a test-only call of `cli_usage_apply("codex", {"windows": [{"key": "weekly", "label": "Weekly", "used_pct": 100, "resets_at": <now+1h>}], "limit_hit": True, …})` via `python -c` against the dev database; the agent's status becomes `cooldown` and `reset_at` equals that window's reset.
- [ ] Run → fails; implement; run → passes.
- [ ] `ruff check --select F backend`.

### Task 5: API — detect, test, onboarding, agents, chat, usage

**Files:** Modify `backend/server.py`. Test: extend `backend/tests/test_cli_api.py`.

**Interfaces — produces:**

- `GET /api/cli/detect?refresh=0|1` → `[{"vendor", "label", "color", "installed", "models", "live": bool, "plans": {...}, "quota_unit"}]` (no `exe`).
- `POST /api/cli/test {"vendor": str, "model": str = "default", "plan": str|None}` → `{"ok", "reply", "error", "usage": <cli_usage doc or null>}`. Runs `"Reply with exactly: OK"`; on any parsed usage calls `cli_usage_apply`. 400 for a vendor outside `VENDORS_CLI`.
- `OnboardIn.ceo: bool = False`. When true: the first agent must have `runtime == "cli"` and an installed vendor (else 400 before anything is written); after creation `workspace.ceo_id` is set to it.
- `make_agent`: for `runtime == "cli"` call `engine.cli_agent_init(doc, a.plan)`; 400 if the vendor is outside `VENDORS_CLI`.
- `patch_agent`: switching to `cli` or changing `plan` on a `cli` agent calls `cli_agent_init` / updates the vendor limit and re-mirrors.
- `agent_models`: `cli` branch returns `{"source": "cli", "models": …}` from `cli.detect()`.
- `send_message`: `cli` branch → `full = await engine.agent_complete(agent, system, prompt)`, one delta. A cooldown raised here is reported in the reply text as today's error path does.
- `GET /api/usage` adds `"subscriptions"`: the `cli_usage` docs of vendors that have at least one `cli` agent, each with `label` and `color`.

- [ ] Tests: `test_detect_lists_five_vendors` (five entries, `claude_code.installed is True`, `models[0] == "default"`); `test_cli_test_ok` (`vendor: "codex"` → `ok True`, `reply == "OK"`, `usage.windows` non-empty); `test_cli_test_bad_vendor` (400); `test_onboarding_ceo` (after `POST /workspace/reset` on the dev DB: `ceo: true` with a codex cli agent and no project → workspace `ceo_id` equals the agent id, `onboarded True`, no project); `test_onboarding_legacy_shape` (old body without `ceo` still returns 200).
- [ ] Run → fails; implement; run → passes; `ruff check --select F backend`.

### Task 6: Onboarding wizard

**Files:** Rewrite `frontend/src/pages/Onboarding.jsx`.

- Steps: `["Company", "Your CEO", "First project"]`; "Step n of 3".
- CEO step: name input (`onboard-ceo-name`); one card per `/api/cli/detect` vendor (`onboard-provider-<vendor>`), installed ones selectable, others disabled with "Not found on this machine"; model select (`onboard-ceo-model`); plan select (`onboard-ceo-plan`) only when the vendor's `live` is false; `Re-check` (`onboard-recheck`, calls detect with `refresh=1`). When nothing is installed, an `Empty` explains to install and sign in to one of the five CLIs.
- Primary button on the CEO step (`onboard-next`): label "Test connection" until a test for the current vendor+model has passed; it calls `/api/cli/test`. Failure: show the error text in a rose panel (`onboard-test-error`) and stay. Success: show an emerald panel (`onboard-test-ok`) with the usage (one line per window: label, %, reset countdown; or "<used> / <limit> <unit>"), and the button becomes "Continue". Changing vendor, model or plan clears the result.
- Project step: existing fields; buttons `onboard-skip` ("Skip for now") and `onboard-launch` ("Launch company", needs name + description). Both post `{company_name, ceo: true, agents: [{name, vendor, role: "pm", plan, model, runtime: "cli"}], project?}`.
- Left rail copy: "You are the owner. Your CEO plans the work, hires nothing without you, and asks when a decision matters."

- [ ] Implement; `corepack yarn build` compiles without errors.
- [ ] Browser check at 1280×800 and 390×844 against the dev server: full walk with Codex as CEO and a project; second walk (after reset) with Skip. Also the failure path: pick a vendor, sign-out is not available to script, so verify the error panel by temporarily pointing the test at a non-existent model name (`model: "no-such-model"`) and confirming the CLI's error text appears.

### Task 7: Usage display and AI Team

**Files:** Modify `frontend/src/components/common.jsx` (`QuotaBar`), `frontend/src/pages/Usage.jsx`, `frontend/src/pages/Agents.jsx`, `frontend/src/lib/store.js`.

- `store.js`: `clis` from `usePoll("/cli/detect", 60000)`.
- `QuotaBar`: when `agent.windows?.length`, render one labelled bar per window (label, `used_pct %`, "resets <countdown>"); otherwise today's bar with `agent.quota_unit || "tokens"` as the unit word.
- `Usage.jsx`: a "Subscriptions" section above the agent cards (`usage-sub-<vendor>`): vendor label, plan, source badge ("Live from CLI" emerald / "Counted" sky / "Estimate" slate), windows or used/limit, "updated <timeAgo>", `Refresh` button (`usage-refresh-<vendor>`, posts `/cli/test` with model `haiku` for claude_code and `default` otherwise; tooltip "Sends one tiny request to read the current limits"). Agent cards print `%` or the unit word instead of always "tokens". Footnote rewritten: which numbers are live, counted or estimated.
- `Agents.jsx`: runtime select gains `["cli", "Subscription CLI on this machine"]` when the agent's vendor is installed per `clis`; choosing it sets `{runtime: "cli", connector_id: null, provider_id: null, model: "default"}`; model items come from `clis`; the card's runtime line reads "Subscription CLI on this machine"; hint text under the dialog for `cli`.

- [ ] Implement; `corepack yarn build` compiles.
- [ ] Browser check at both sizes: Usage shows the Subscriptions card with live windows after the Task 6 walk; Refresh updates "updated … ago"; hiring a second agent on a Copilot `cli` runtime shows "requests".

### Task 8: End-to-end verification and docs

**Files:** Modify `memory/PRD.md`, `design.md`, `README.md`.

- [ ] Reset the dev workspace. Walk the wizard once with each of the five CLIs as CEO up to a passed test (detect + test), and launch fully with one of them plus a project; confirm in Mongo that the CEO's usage events exist and that no `EMERGENT_LLM_KEY` was set during the run.
- [ ] Confirm a file written by the CEO appears on the Files page (local storage).
- [ ] Run all unit tests and the API tests once more.
- [ ] Docs: PRD changelog entry and backlog; `design.md` architecture table (`cli.py`), data model (`cli_usage`), core flow for the `cli` runtime, recipe "add a subscription CLI"; README first-run and requirements (Emergent key now optional).
- [ ] Remove test data, stop the dev servers, leave the Mongo container stopped (not removed) and say so.
