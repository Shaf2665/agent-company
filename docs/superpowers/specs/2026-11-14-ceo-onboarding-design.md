# CEO onboarding on subscription CLIs — design

Date: 2026-11-14. Status: approved by the owner ("proceed with the design implementation").

## Intent

A new user installs the app on their own machine, opens it, and is asked for two things: a company name and their first coding agent, who becomes the CEO. The CEO runs on a coding-agent subscription the user is already signed into (Claude Code, Codex, Copilot CLI, Antigravity, Cursor, …), not on an API key. The dashboard then shows how much of each subscription is used.

Why: the people this app is for already pay for coding-agent subscriptions. Asking them for an API key, or pre-filling a team that silently bills the Emergent key, is the wrong first experience.

## Goals

1. Onboarding asks for: company name → CEO (name, provider, model) → optional first project.
2. The CEO's every action (planning, chat, escalation decisions, status reports, tasks) runs through the chosen CLI on this machine.
3. Only providers whose CLI is installed can be picked; the choice is tested before launch.
4. The dashboard shows each provider's usage limits: real numbers where the CLI reports them, labelled estimates elsewhere.
5. Copilot CLI becomes a supported provider. Antigravity's `agy` command is recognised.

## Non-goals

- An installer or launcher. `yarn start` already opens the browser, and the wizard shows while the workspace is not onboarded.
- Letting local-CLI agents edit files on disk. They return text, exactly like built-in agents; `File:` blocks are saved to the drive as today. Real file editing stays with the connector.
- Replacing Emergent object storage or the built-in Emergent models when a key is set.
- Calling vendors' private web APIs or reading their saved login tokens.
- Changing the connector's behaviour for existing vendors.

## Anti-goals

- A CEO that looks like it runs on Claude Code but bills an API key.
- A usage bar that presents a guess as a real number.
- A single-agent company that gets stuck (see "Solo company" below).

## What was verified on the owner's machine (Windows 11)

| Provider | Command | Result |
|---|---|---|
| Claude Code 2.1.322 | `claude -p --output-format stream-json --verbose [--model m]`, prompt on stdin | Works. Emits `rate_limit_event` with `rate_limit_info.unifiedWindows` (`five_hour`, `seven_day`: `utilization` 0–1, `resetsAt` epoch seconds, `status`). `result` event carries `result` text, `is_error`, `usage`. |
| Codex 0.166.0 | `codex exec --json --skip-git-repo-check -s read-only [-m m] -`, prompt on stdin | Works. stdout has `thread.started.thread_id`, `item.completed` (`agent_message.text`), `turn.completed.usage`. Limits are not on stdout; they are in the session file `~/.codex/sessions/YYYY/MM/DD/rollout-*-<thread_id>.jsonl` as `rate_limits` (`primary`/`secondary`: `used_percent`, `window_minutes`, `resets_at`; `plan_type`). |
| Copilot CLI 1.0.98 | `copilot --output-format json -s [--model m]`, prompt on stdin, no `--allow-all-tools` | Works. `assistant.message.data.content` is the reply; `result.usage.premiumRequests` is the cost. No remaining allowance reported. |
| Antigravity `agy` 1.5.9 | `agy --output-format stream-json [--model m] -p=<prompt>` | Works. Prompt must be attached to `-p=`; stdin is not accepted. `result.response` is the reply; `result.usage.total_tokens` is real. No limit info. `agy models` lists model ids. |
| Cursor `cursor-agent` 2026.11.13 | `cursor-agent -p --mode ask --trust --output-format stream-json [--model m]`, prompt on stdin | Works (after the owner turned off Smart App Control and signed in). `--trust` is required or it stops at a workspace-trust prompt. `result` event carries `result` text, `is_error`, `usage` (`inputTokens`, `outputTokens`). No limit info. `cursor-agent models` lists `id - label` lines; `cursor-agent status` reports sign-in without spending anything. |

## Approaches

**How the CEO reaches the subscription**

- A. *Backend runs the CLI directly* (chosen). The app is installed on the user's machine, so the server can start the CLI itself. Covers every CEO action through one code path.
- B. *Auto-start a connector.* Reuses the connector job queue, but CEO planning, chat and triage are synchronous calls that do not go through jobs, so those would still need another path.
- C. *Keep today's flow.* The user downloads and starts a connector by hand. Too much friction for a first run, and has the same gap as B.

**How usage limits are shown**

- 1. *Real numbers from the CLI where it reports them, estimates elsewhere* (chosen by the owner).
- 2. *Vendors' private web APIs.* Live for everyone, but relies on saved login tokens and undocumented endpoints.
- 3. *Estimates only.* Guesses even where real numbers exist.

## Design

### New agent runtime: `cli`

An agent with `runtime: "cli"` is run by the backend as a local subprocess of its vendor's CLI.

- New file `backend/cli.py` holds: detection, the per-vendor command, output parsing, limit storage.
- `engine.agent_complete` routes `runtime == "cli"` to `cli.complete(agent, system, prompt)`. The system text and prompt are joined, as the connector does.
- Chat (`server.send_message`) gets a `cli` branch that sends the full reply as one delta, like the custom-provider branch.
- Subprocess runs in a worker thread (`asyncio.to_thread(subprocess.run, …)`), UTF-8, with a timeout (default 600 s, `AGENTOS_CLI_TIMEOUT` overrides). Working directory: `AGENTOS_WORKDIR` if set, else `~/.agentos/workspace` (created on first use).
- Prompts go on stdin wherever the CLI accepts it, because npm `.cmd` shims on Windows cannot carry long or multi-line arguments. `agy` takes it as an argument (a real `.exe`); prompts longer than 30,000 characters are cut at the start of the oldest context for that vendor only.
- Screenshots are not attached for `cli` agents; the prompt notes they are saved to the drive, as it already does for connector agents.
- Text-only is enforced per vendor, not assumed:
  - Claude Code: `--permission-mode plan`.
  - Codex: `-s read-only`.
  - Copilot: no `--allow-all-tools` (tools that need permission are refused in non-interactive mode).
  - Antigravity: `--mode plan`.
  - Cursor: `--mode ask` (read-only Q&A), never `--force`.
- Hermes, OpenClaw, OpenCode and Aider are **not** offered for the `cli` runtime in this round: the connector's `command()` for them is built to edit files (`--yes-always` and similar) and they have no verified read-only mode. They remain available through a connector.
- The builder confirms each flag above actually blocks a file write (ask the CLI to create a file in a temp folder; the file must not appear) before relying on it.

### Detection and test

- `GET /api/cli/detect` → for every vendor with a CLI: `{vendor, label, installed, models}`. Models come from the CLI itself where it has a list (`agy models`, Codex `models_cache.json`), else from `CLI_DEFAULT_MODELS`. `default` is always offered and means "let the CLI choose".
- `POST /api/cli/test {vendor, model}` → runs the prompt "Reply with exactly: OK" and returns `{ok, reply, error, limits}`. It also stores the limits it saw. This is the wizard's check and the Usage page's refresh.
- `connector_agent.CLIS` gains `copilot: ["copilot"]` and `agy` at the front of Antigravity's list; `command()` gains the Copilot and `agy` forms so those vendors also work through a connector.

### Usage limits

Limits belong to the subscription, not the agent, so they are stored once per vendor in a new collection `cli_usage`: `{vendor, windows: [{key, label, used_pct, resets_at}], used, limit, unit, reset_at, plan, source, updated_at}`. Every `cli` agent mirrors its vendor's document; none keeps its own counter.

What `quota_used` / `quota_limit` hold on a `cli` agent:

- **Live-window vendors (Claude Code, Codex):** `quota_limit = 100`, `quota_used` = percent used of the fullest window, `quota_unit = "%"`, `reset_at` = that window's reset. `record_usage` does **not** add tokens to `quota_used` for these agents. Plan label: what the CLI reports (Codex: "plus"), else "Subscription".
- **Counted vendors (Copilot, Antigravity, Cursor):** one shared counter per vendor in `cli_usage` (`used`, `limit` from the chosen plan, `reset_at`). `record_usage` adds to the vendor counter and copies it onto every `cli` agent of that vendor. Changing the plan on any of them changes the vendor's limit.
- `usage_events.tokens` always holds tokens (real where reported, estimated for Copilot), so the charts, lifetime totals and "tokens today" stay in one unit. Copilot's premium requests go in a separate `requests` field.

| Provider | What is shown | Source label |
|---|---|---|
| Claude Code | 5-hour and 7-day windows, % used, reset time | Live from CLI |
| Codex | Each reported window (weekly today), % used, reset time, plan | Live from CLI |
| Copilot CLI | Premium requests used this month against the chosen plan's allowance | Counted |
| Antigravity | Real tokens used against the chosen plan's estimated limit | Estimate |
| Others | Today's token estimate | Estimate |

After every `cli` call:

- Real token counts (or premium requests for Copilot) replace the chars÷4 estimate in `record_usage`.
- For vendors with live windows, every `cli` agent on that vendor gets `quota_used`/`reset_at` derived from the fullest window, so the existing scoring, 80 % warning, cooldown and restore logic keep working unchanged. A window at 100 %, a `rejected` status, or a failed run whose output contains a limit phrase puts those agents into cooldown until that window's reset.

UI:

- `QuotaBar` shows one bar per live window when the agent's vendor has them, otherwise today's bar.
- The Usage page gets a "Subscriptions" section above the agent cards: one card per vendor in use, with its windows, source label, "updated … ago", and a Refresh button. Refresh for Claude Code and Copilot spends one small request and says so.
- The footnote on the Usage page is rewritten to say which numbers are live and which are estimates.

### Copilot as a vendor

`catalog.VENDORS["copilot"]`: label "GitHub Copilot CLI", plans as editable monthly premium-request allowances (Free 50, Pro 300, Pro+ 1500; window 720 h), `quota_unit: "requests"`. The UI reads `quota_unit` to print "requests" instead of "tokens".

### Onboarding wizard

Three steps, replacing the current four:

1. **Company** — name (unchanged).
2. **Your CEO** — name; provider cards for every CLI vendor (installed ones selectable, the rest greyed with "not found on this machine"); model select; plan select only for vendors without live limits. **Continue** runs the test; on failure the error is shown and the user stays on the step. On success the live limits are shown. If no CLI is installed, the step explains what to install and offers Re-check.
3. **First project** — as today, plus **Skip for now**.

`POST /api/onboarding` gains `ceo: bool`. When true, the first agent is created with `runtime: "cli"`, role `pm`, and `workspace.ceo_id` is set to it. The existing request shape keeps working.

The pre-filled four-agent team is removed. After launch the user hires more agents from AI Team, where the runtime selector gains "Subscription CLI on this machine".

### Solo company

Today a reviewed task (developer, architect, devops) waits for a *different* agent to review it. With only the CEO, such tasks would wait forever and no stage could finish. When no other enabled agent exists, the task is completed without peer review, with a checkpoint note saying so, and the PR step runs as it would after an approval. Once a second agent is hired, peer review applies again.

### File storage without an Emergent key

Decision: the owner said "proceed" without choosing, so the recommended option below is built. It is additive and changes nothing when a key is set.

`backend/storage.py` stores every file in Emergent object storage and needs `EMERGENT_LLM_KEY`. Without a key, deliverables, `File:` blocks and screenshots fail to save (the error is only logged), and later prompts carry no project files. A user on subscriptions only would have a CEO that works but a Files page that stays empty.

Proposed: when `EMERGENT_LLM_KEY` is not set, `storage.py` reads and writes the same paths under a local folder (`AGENTOS_DATA_DIR`, else `~/.agentos/files`). With a key set, nothing changes.

## Calls made by the designer (not decided by the owner)

- Text-only enforcement flags per vendor, and leaving Hermes, OpenClaw, OpenCode and Aider out of the local runtime for now.
- `cli` agents mirror one per-vendor usage record; live-window vendors hold a percentage instead of tokens.

- CEO role is `pm`, so the title reads "CEO (and Project Manager)".
- Local-CLI agents are text-only (no file edits), for safety and parity with built-in agents.
- Solo-company review skip, as above.
- Copilot plan allowances are editable estimates.
- Limits are stored per vendor, not per agent.
- No installer in this round.

## Left to the builder

- Exact token sum per vendor (Claude: input + cache-creation + output).
- Whether to run Claude Code without the user's hooks/plugins if they make calls slow (a bare "OK" took ~70k cached tokens on the owner's machine). Measure first.
- Component layout of the wizard step and the Subscriptions cards, within `design.md` section 4.

## Verification

- Unit tests for each output parser against captured real output (Claude, Codex, Copilot, `agy`). The raw output of the four test runs on the owner's machine is already captured; the builder trims it, removes session ids and machine paths, and commits it under `backend/tests/fixtures/cli/`.
- Local run: MongoDB in Docker, Yarn via corepack. Walk the wizard in a browser with each of the four working CLIs as CEO (detect + test), then launch once end to end with a project and once with Skip.
- Confirm in the database that no call went through the Emergent key for a `cli` agent.
- Risk: the backend imports `emergentintegrations` and Emergent storage at start. If the package cannot be installed locally, end-to-end testing is blocked and will be reported.
- Cursor and the plain-text vendors are reported as built but unverified.
