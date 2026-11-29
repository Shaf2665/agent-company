# Native agents, phase 2 (quotas by vendor, account and pool; real Antigravity usage): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** subscription quotas are tracked by vendor, signed-in account and model pool. Antigravity shows its real 5-hour and weekly windows per model group, with no LLM request. Cooldown and restore are pool-specific, and restore re-checks every window first. AI credits are never spent.

**Architecture:**
- A new `backend/usage_probe.py` is pure plus subprocess (no database). It reads Antigravity's zero-cost print-mode answers (`/usage`, `/credits`, `/model`, `agy models`) and each CLI's signed-in account.
- `engine.py` keeps one `cli_usage` record per (vendor, account, pool) and mirrors each record only onto that pool's agents.
- `cli.py` passes `--settings {"useG1Credits": false}` on every Antigravity run. agy rejects unknown settings keys (verified: `unknown setting "bogusKeyXyz123"`, exit 1), so the session setting is enforced or the run refuses to start.

**Spec:** `docs/superpowers/specs/2026-11-28-native-agents-design.md`, part E, plus owner refinements 1, 2, 3 and 7.

## Facts captured (fixtures in `backend/tests/fixtures/cli/`)
- **`antigravity_usage.json`** (`agy -p /usage --output-format json`, `num_turns: 0`, 0 tokens):
  - `command.data.groups[]` = `{name, description: "Models within this group: A, B, …", buckets[{id, name, window: "5h"|"weekly", remaining_fraction, reset_time}]}`;
  - bucket ids are `gemini-weekly`, `gemini-5h`, `3p-weekly` and `3p-5h`;
  - an unused bucket has `reset_time` `1970-01-01T00:00:00Z`.
- **`antigravity_credits.json`:** `command.data.remaining_credits` (0).
- **`antigravity_model.json`:** `command.data.id` is the current default model (`gemini-4-neon-high`).
- **`antigravity_models.txt`:** one `id<TAB>label` per line, such as `gemini-4-neon-high	Gemini 4 Neon (High)`. A label without its ` (…)` suffix is the name listed in the group description.
- **Git Bash caution:** in Git Bash, `/usage` passed as an argument is rewritten into a Windows path. This doesn't affect Python's `subprocess` (no shell), but manual runs need `MSYS_NO_PATHCONV=1`.

## Global Constraints
- **Probes never start an agent turn.** A probe result counts only when exit code is 0, `num_turns == 0` and `command.name` equals the command asked. Probes never pass `--disable-slash-commands`.
- **Pools come only from provider data.** Antigravity models map through `agy models` labels to the group description; anything else gets **no pool** (`None`). Claude, Codex, Copilot and Cursor have one pool, `"all"`.
- **Accounts:**
  - Claude: the `auth status` JSON `email`.
  - Codex: `~/.codex/auth.json` `tokens.account_id`. Read only that field; never log or return the tokens.
  - Cursor: `status` text "Logged in as X".
  - Copilot and Antigravity: `"unknown"`.
  - Cached for 10 minutes.
- **Freshness:** data is fresh for 15 minutes from `fetched_at`. Cooldown decisions use only fresh windows, or the CLI's own limit error.
- **Restore re-checks:**
  - Antigravity: a probe from the last 60 s, and every window of the pool below 100%.
  - Codex: windows re-read from its local session file.
  - Claude: every window it last reported at 100% has passed the reset time the provider gave.
  - Copilot and Cursor: as today.
  - An agent with no pool is restored after a backoff, and its next task attempt verifies.
  - Unavailable or stale data extends the cooldown by 5 minutes; it never restores.
- **Probe schedule:** after each Antigravity task, every 300 s while any Antigravity agent exists, and on the Usage page's Refresh (`POST /api/usage/refresh/antigravity`). Never an LLM request.
- **New `LIMIT_WORDS`:** `resource_exhausted`, `exhausted your capacity`, `ai credits balance is too low`, `weekly quota`.
- **Three separate figures:** subscription windows (`cli_usage`), token analytics (`usage_events`, unchanged), and credits (a `credits` field shown on its own).

## Review Focus
1. Moving from the old per-vendor `cli_usage` records: an existing Antigravity estimate record must not keep showing a fake limit, and existing agents must keep working.
2. An agent on `model: "default"` gets the pool of agy's current default model (from `/model`). If that probe fails, it gets no pool, and no other pool's numbers ever touch it.
3. Two Antigravity agents in different pools: exhausting `3p` must not cool down the `gemini` agent.
4. A probe that times out or returns a turn (`num_turns > 0`): no numbers are written, and the Usage page shows "unavailable" or the last values marked "as of".
5. Restore at a reset time when the weekly window is still exhausted: the agent stays in cooldown until the weekly reset.

---

### Task 1: `usage_probe.py`
**Files:** create `backend/usage_probe.py` and `backend/tests/test_usage_probe.py`.

**Interfaces:**
- **Produces:**
  - `parse_usage(data: dict, fetched_at: str) -> list[dict]`. Each entry is `{"pool", "label", "models": [names], "windows": [{"key", "label", "window", "used_pct", "resets_at" (None for 1970)}], "fetched_at"}`. The pool id is the bucket ids' shared prefix (`gemini`, `3p`).
  - `parse_models(text) -> {id: label}`.
  - `pool_for_model(model, pools, labels, default_model) -> str | None`.
  - `probe(command: str, exe=None, timeout=30) -> dict | None`, which returns `command.data`.
  - `antigravity() -> {"pools", "credits", "default_model", "labels", "fetched_at"} | None`.
  - Account parsers: `claude_account(text)`, `codex_account(auth_dict)`, `cursor_account(text)`, plus `account(vendor) -> str` (cached).
- **Tests:**
  - parse the usage fixture into two pools with the exact `used_pct` (35 and 0 for gemini; 50 and 0 for 3p) and `resets_at`, the `3p-5h` reset being None;
  - pool mapping: `gemini-4-neon-high` → gemini, `claude-opus-5-5-high` → 3p, `gpt-oss-120b-medium` → 3p, `"default"` uses the default model, an unknown id → None, and `"default"` with no default model → None;
  - `probe` refuses output with `num_turns: 1`, a non-zero exit, a wrong command name, or bad JSON (with `cli._exec` patched);
  - the credits fixture gives 0;
  - account parsers: Claude JSON with an email, the Codex account_id, the Cursor "Logged in as a@b.c" text, and garbage giving "unknown".
- [ ] Run the tests and see them FAIL. Implement (using `cli._exec` and `cli._which`, from a temporary cwd). Run them and see them PASS. Commit `feat: read Antigravity usage, credits and models without a turn`.

### Task 2: `cli.py`: credits off, Antigravity live, limit words
- **Tests:**
  - `build("antigravity", …)` includes `--settings` followed by the JSON `{"useG1Credits": false}`, and the prompt is still on stdin;
  - `"antigravity" in cli.LIVE`;
  - `run` sets `limit_hit` for an error text with `RESOURCE_EXHAUSTED` or "AI credits balance is too low".
- **Implement**, and update `test_build_commands`.
- **Live check:** one small `cli.run("antigravity", …)` succeeds with the settings flag.
- Commit `feat: Antigravity runs never spend AI credits; its limits are live`.

### Task 3: Pools in the engine (database)
**Files:** `backend/engine.py` and `backend/catalog.py`. Tests go in `backend/tests/test_pools.py` (new; `MONGO_URL`); update `tests/test_cli_usage.py` where the record now carries `pool`/`account`.

**Interfaces:**
- **Produces:**
  - `engine.apply_antigravity(snapshot)`;
  - `engine.pool_of(agent) -> (account, pool | None)`;
  - `engine.refresh_antigravity(force=False)`, which runs the probe in a thread, caches it in `engine._agy`, and applies it;
  - `cli_usage_apply(vendor, res, plan=None, agent=None)`.
  - Records are keyed `{vendor, account, pool}`. Agents get `pool` and `account` fields.
- **Tests:**
  - `apply_antigravity` writes two pool records, mirrors gemini numbers only onto the gemini agent, and gives the agent with an unknown model `pool: None` with no quota numbers;
  - an exhausted 3p pool (`remaining_fraction 0`, fresh) cools down the 3p agent only, with `reset_at` = that bucket's reset time;
  - stale data (fetched 20 minutes ago) cools down nobody;
  - an Antigravity limit error on an agent with no pool cools down only that agent;
  - restore:
    - a fresh probe with remaining quota restores the agent;
    - the weekly window still exhausted keeps it in cooldown with `reset_at` = the weekly reset;
    - the probe returning None extends the cooldown by 5 minutes;
  - migration: an old record `{vendor: "antigravity", limit: 500000, source: "estimate"}` is removed; an old Codex record gets `pool: "all", account: "unknown"`;
  - the existing `test_cli_usage` rules still hold for Codex, Copilot and Cursor.
- **Implement.**
  - Antigravity's catalog plans become `{"Subscription": [100, 5]}`. The live path needs the window hours.
  - `agent_complete` passes the agent on a limit error.
  - `record_usage` triggers `refresh_antigravity` after an Antigravity run.
  - `tick` calls `refresh_antigravity` every 300 s when Antigravity agents exist.
  - The migration runs in `recover()`.
- [ ] Run the tests and commit `feat: quotas by vendor, account and pool; real Antigravity windows`.

### Task 4: API and Usage page
- `GET /api/usage`: subscriptions become one entry per pool, with `pool_label`, `account`, `fetched_at`, `stale` (over 15 minutes), `error`, and `credits` (Antigravity).
- New `POST /api/usage/refresh/antigravity`: returns the new pools, or 503 "Antigravity usage is unavailable right now". No LLM request.
- `Usage.jsx`:
  - each card shows the vendor, the pool label, the account (the part before @, or "account unknown"), and the windows with their reset times;
  - "as of …" when stale, and "Usage unavailable" when there is an error;
  - an "AI credits: N (never spent by AgentOS)" line for Antigravity;
  - Refresh on an Antigravity card calls the new endpoint;
  - the agents list shows "pool unknown" when `pool` is null.
- **Checks:** the build is clean, plus a live check in the browser against a test backend with real Antigravity data (the probe is zero cost).
- Commit `feat: Usage page shows pools, freshness and credits`.

### Task 5: Docs and graph
- PRD entry; design.md §5 (pools, probes, credits rule); README (Usage section, troubleshooting "Antigravity usage unavailable"); spec note about the Git Bash path rewrite.
- Run `python scripts/update_graph.py`, then all the suites.
- Commit `docs: phase 2 quotas`.
