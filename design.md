# AgentOS — Design & Engineering Playbook

> Give this file to any coding agent (Claude Code, Codex, Cursor, Gemini/Antigravity, OpenCode, Hermes, OpenClaw…) so it builds and improves AgentOS the same way it was built. Sections 1–4 describe **what** the system is. Sections 5–8 describe **how** to work on it. Section 9 is the checklist.

---

## 1. Product vision

AgentOS is a **virtual AI software company**. The human is the **Owner**. AI coding agents are **employees** with roles (PM, Architect, Developer, QA Tester, Code Reviewer, DevOps), subscription plans, quotas and models. An optional **AI CEO** manages and delegates work.

Core promises, in priority order:
1. **Fully functional, not a mock.** Every button does real work: real LLM calls, real CLIs through the connector, real GitHub, real file storage.
2. **Beginner-friendly.** Guided onboarding, plain-language explanations on every page, sensible defaults, and minimal configuration.
3. **Shared context across agents.** One central memory, skills, plugins and MCP servers per company or project, synced to every agent and every CLI.
4. **Owner stays in control.** Stage gates, merge approvals and escalations go to an Approvals inbox. Nothing irreversible happens silently.
5. **Subscription-aware.** Quotas are tracked. When an agent hits its limit it gets an automatic cooldown, and its work is handed off without losing progress.

---

## 2. Architecture

```
React (CRA + Tailwind + shadcn/ui)  ──REST/SSE──►  FastAPI (/api/*)  ──►  MongoDB
        ▲                                             │  ├─ engine.py  (orchestrator loop, every 5s)
        │ polling (2.5–6s)                            │  ├─ LLM: Emergent key (Claude Opus/Sonnet 5.5, GPT 6 Luna)
        │                                             │  │        or custom OpenAI-compatible providers
        │                                             │  ├─ Emergent Object Storage (files, versions)
        │                                             │  └─ GitHub REST (branches, PRs, merge)
Connector (single-file Python, stdlib only) on user machines / VMs
   polls /api/connector/*  → runs real CLIs → syncs files & Shared Brain both ways
```

### Backend files (`/app/backend`)
| File | Responsibility |
|---|---|
| `server.py` | Core API: workspace/onboarding, agents, projects, tasks, chat (SSE), approvals, usage, connector job protocol |
| `engine.py` | Orchestrator: scheduling, task execution, review loop, cooldown/handoff, stage gates, collaboration (`MEMORY:`/`ASK @`), CEO triage, PR creation |
| `ext.py` | Shared Brain (resources), Shared Brain sync, files/folders/commits, custom providers, CEO API |
| `catalog.py` | Static catalogs: models, vendors and plans, roles, SDLC/ADLC stages, provider presets, CLI model defaults |
| `storage.py` | Object storage wrapper and `save_file()` (versioning plus commit record) |
| `github.py` | Token lookup, code-block extraction, create/merge/close PR |
| `shots.py` | Headless Chromium (Playwright) screenshots: shared browser, lazy install, private-host request guard, `capture_for()` attaches desktop+mobile JPEGs to agent prompts and saves them to `/screenshots` |
| `browser.py` | Agent Browser: SSRF-guarded page proxy (same-origin for inspection), project-drive page serving, page snapshots for agent vision, owner→agent UI change requests |
| `loop.py` | The requirement loop: owner → CEO → project manager → team. Requirement states, the manager's planning call, round completion, the final approval. Driven from `engine.tick`, database checks only |
| `graph.py`, `graph_build.py` | Project map: materialises a project's text files, runs Graphify in a separate process (structure only, no model), renders the map and picks the files related to a task |
| `memory.py` | Team memory: local embeddings, in-process vector index over `resources`, hybrid meaning + keyword search, personal-fact parsing. The only code that reads or writes embeddings |
| `cli.py` | Subscription CLIs on this machine (`runtime: "cli"`): detection, each vendor's read-only command, output and usage-limit parsing. Pure module, no database |
| `connector_agent.py` | Downloadable runner: CLI execution, file sync-back, Shared Brain import/export, live watch, preview, undo |

### Frontend files (`/app/frontend/src`)
- `lib/api.js`: axios instance (same origin when built with `REACT_APP_SAME_ORIGIN`, the normal install; `REACT_APP_BACKEND_URL` for the dev server), `usePoll(path, ms)`, `timeAgo`, `countdown`, `fmt`
- `lib/store.js`: global context (meta, agents, workspace, providers)
- `components/common.jsx`: StatusDot, AgentAvatar, QuotaBar, PageHeader, Card, Empty, TaskStatus, RoleTag, Stepper
- `components/Layout.jsx` (sidebar plus mobile nav) and `components/TaskSheet.jsx` (task detail drawer)
- `pages/*`: one file per screen (Overview, Projects, ProjectDetail, Board, Chat, Agents, Brain, Files, Approvals, Usage, Activity, Connectors, Providers, Settings, Onboarding)

### Data model (MongoDB, string `id` fields, `_id` never returned)
`workspace` (single doc `id:"main"`, `ceo_id`) · `agents` · `projects` (`mode` `requirements|stages`, `pm_id`, `team_ids[]`, `stage_index`, `docs[]`, `folders[]`, `auto_pr`) · `tasks` (`status`, `checkpoints[]`, `pr_*`, `requirement_id`, `round`) · `channels` / `messages` · `approvals` (`stage_gate|complete|escalation|merge|requirement_done|project_proposal`) · `activity` · `usage_events` · `resources` (`memory|skill|plugin|mcp|personal`, `project_id|null`, `source`; memories also carry `pinned`, `mtype` `fact|task` and an internal `embedding` that no API returns) · `files` (`versions[]`, `is_deleted`) · `commits` · `requirements` (`status` `draft|queued|active|review|done|cancelled`, `round`, `needs_manager`, `claim_at`, `result`) · `providers` (api_key never returned) · `cli_usage` (one per vendor: `windows[]`, `used`, `limit`, `unit`, `source` `live|counted|estimate`) · `connectors` (flags and last_* status) · `connector_jobs`

---

## 3. Core flows (the "business logic")

0. **Requirement loop (projects created in the app, `mode: "requirements"`):** the owner talks to the CEO on the CEO page. The CEO writes a requirement back and ends with `REQUIREMENT: title | project` (a draft the owner must confirm) or `NEW PROJECT: name | manager` (a proposal the owner must approve). A confirmed requirement goes to the project's manager (`loop._plan`), who replies with a JSON array of up to 5 tasks for the project's team, or `DONE: result`. All tasks of a round run in parallel within `team_ids`. When every task of the round is `done` or `failed`, the manager is called again with each task's `SUMMARY:` and plans the next round or finishes. `DONE:` opens one `requirement_done` approval once the requirement's pull requests are decided; a rejection gives the manager one more round. Caps: 5 rounds, 5 tasks per round, one active requirement per project. Nothing is called on a schedule: `loop.tick` only reads the database and wakes the manager on a confirmation, a finished round or a rejection. There are no stage gates in this mode.
1. **Lifecycle (staged projects, `mode: "stages"`, the API default):** each project follows SDLC (10 stages) or ADLC (8 stages). Starting a stage → the planner (CEO, else PM) breaks it into 2–4 tasks as JSON → tasks enter the backlog.
2. **Scheduling (`tick`, every 5s, max 3 in parallel):** pick an idle agent by score = role match + strong model for architect/reviewer roles + remaining quota − queued load + agent score. Claims are **atomic** (`update_one` with a status condition on both the agent and the task), so the same work is never picked up twice. The assignment reason is stored and shown in the UI.
3. **Execution:** the prompt = project brief + **shared context** (up to 8 pinned memories plus the 10 most relevant to the task, skills, plugins/MCP, files the agent may see) + the 3 most recent deliverables + task + checkpoints. Memory itself is uncapped; `engine.relevant_memory` decides what a prompt carries. Output is saved as a deliverable doc, a versioned file in `/deliverables`, and a chat message.
4. **Review loop:** developer/architect/devops work → a different agent reviews → `VERDICT: APPROVE` or `CHANGES` (max 2 rounds). Once approved, it opens a GitHub PR, which creates a **merge approval**.
5. **Stage gate:** when all of a stage's tasks are done, an approval opens. Owner approves → next stage. Owner rejects → a rework task is created.
6. **Quota & cooldown:** usage is estimated (chars/4), and `quota_used ≥ limit` triggers cooldown. Unfinished tasks are handed off with a checkpoint note, then restored automatically at `reset_at`.
7. **Collaboration protocol in agent output:** `MEMORY: fact` saves to shared memory, `SUMMARY: sentence` saves a searchable record of the finished task, a reply of only `RECALL: question` (task work, agents the backend runs itself, once per run) returns matching memories from every project and re-runs the agent, `ASK @Name: q` sends a peer consult, `ESCALATE: q` → CEO triage → Owner. In chat, `TASK: title | role` creates a task, and the CEO can use `ASSIGN: title | role | Agent`.
8. **Connector protocol:** heartbeat (6s) returns flags `import/export/preview/undo`. Poll returns a job (prompt, shared bundle, visible files). The result can report `limit_hit`, which triggers cooldown. Changed files go back through `/connector/upload`.
9. **Agent Browser:** pages are proxied (`/api/browser/proxy`) or served from the drive (`/api/browser/project/{pid}/{path}`) on the dashboard's origin. The React inspector reads the iframe DOM directly (selector, computed styles, live edits, console). **Send to agent** creates a task with the selector, the HTML and a before → after style diff. Agents get a `LIVE PREVIEW` snapshot (title, headings, text, colors, fonts, CSS variables) of each URL in their task and of the project `preview_url`. Code blocks in deliverables marked `File: path` are saved as real drive files, so they can be previewed. Before each work or review call, `shots.capture_for` renders up to 3 screenshots (first URL desktop+mobile, then a second URL or the agent's own HTML page) and passes them as `ImageContent` to vision models, or as `image_url` parts to custom providers, with a text-only retry.
10. **Subscription CLI runtime:** an agent with `runtime: "cli"` is run by the backend itself (`cli.run`) through the vendor's installed CLI, in a read-only mode, with the prompt on stdin. It returns text only. After each call `engine.cli_usage_apply` updates that vendor's `cli_usage` record and mirrors it onto every `cli` agent of the vendor (`quota_used`, `quota_limit`, `quota_unit`, `windows`), so scheduling and cooldown keep working per agent. Live windows and counted requests pause the vendor's agents at 100 %; an estimate never does. The first agent created in onboarding is the CEO and always uses this runtime. With a single agent, reviewed tasks finish without peer review.
11. **Shared Brain sync:**
   - Import from every CLI's native config (deduped by kind+name).
   - Export into each CLI's format, inside marked blocks, with `.agentos.bak` backups.
   - Dry-run preview before pushing, a snapshot on every push, and one-click undo.
   - Live watch: hash of local configs, debounced, propagates to other machines.

---

## 4. Visual design system

**Archetype:** premium, minimal, dark. Inspired by Linear (density, calm) and Slack (chat, channels).

| Token | Value |
|---|---|
| App background | `#0B0F17` (solid, never a dark gradient) |
| Sidebar | `#0A0D14` |
| Card / surface | `#10141D`, raised items `#121722`, popovers `#141925` |
| Borders | `border-white/[0.06–0.08]`, hover `white/14` |
| Primary accent | `sky-500` (`#3B82F6`-family), buttons `bg-sky-500 hover:bg-sky-400` |
| Status | emerald = available/done · sky = working · amber = cooldown/needs you · rose = error/blocked · violet = handoff/custom |
| Headings | **Outfit** (`.font-heading`) |
| Body | **IBM Plex Sans** |
| Mono / labels | **JetBrains Mono**: `text-[10px] font-mono uppercase tracking-widest text-slate-500` |

Rules:
- Layouts are **left-aligned**. Never center the app container. Give generous spacing (`px-5 sm:px-8 lg:px-12`, `mb-8` between sections).
- Every page opens with a `PageHeader` whose **one-sentence plain-language explanation** says what the page is for.
- Every empty state uses `Empty`: it explains what will appear and how to get started.
- Add micro-interactions: `.lift` hover, `.fade-up` / `.stagger` entrances, a pulsing dot for "working" and "live". Respect `prefers-reduced-motion`. Never use `transition: all`.
- Use lucide-react icons only, no emoji icons. Buttons are pill-shaped (`rounded-full`) for primary page actions.
- Charts use Recharts with a dark tooltip.
- Responsive: every UI change is checked at **1920×800 and 390×844**. The mobile nav is a horizontal scroll bar.
- **Every interactive or critical element has a unique kebab-case `data-testid`.**

---

## 5. Engineering rules (non-negotiable)

- All backend routes are prefixed with `/api`. The backend binds `127.0.0.1:8001`; other devices reach it only through `agentos remote on` (Caddy for a domain or IP, `tailscale serve`, or the owner's own proxy).
- **Remote access login (`backend/auth.py`, standard library only):** the login is on whenever `~/.agentos/auth.json` exists (`AGENTOS_HOME` moves it; `install.py` passes it to the backend). `remote.json` only drives the HTTPS plumbing and never switches the login. An unreadable `auth.json` locks the API. There is **no exception for 127.0.0.1**, because Caddy and Tailscale connect from there. The only public `/api` paths are:
  - `/api/` and `/api/auth/*`;
  - the token-checked `/api/connector/*`, except `/api/connector/script`;
  - project previews at `/api/browser/p/<key>/<pid>/…`, a GET whose key is an HMAC of the project id with the password's secret. The Agent Browser's sealed pages and the review screenshots load their css/js through it.

  A new route is protected by default; never add it to the public list unless it checks its own credential.

  While a password is set:
  - requests a browser makes for another site (`Sec-Fetch-Site` other than `same-origin`/`none`, or a foreign `Origin` on writes) get 403, because every `*.sslip.io` name counts as one "site" for SameSite cookies;
  - the cookie is `__Host-aos_session`;
  - CORS is off;
  - Agent Browser responses carry a CSP sandbox, so scripts and the dashboard's origin are never granted together.
- **No password set:** `/api` answers only when the `Host` header is `localhost`, `127.0.0.1` or `[::1]` (DNS rebinding), and requests a browser makes for another page (`Sec-Fetch-Site` other than `same-origin`/`none`, or a foreign `Origin` on writes) get 403, so a website the owner visits cannot read memory or personal facts. The only other pages allowed are `AGENTOS_DEV_ORIGIN` (set by `agentos start --dev`) and origins named in `CORS_ORIGINS`; `*` grants nothing. Every remote mode sets a password, so none of this blocks a real user.
- **Agent sign-in (`backend/signin.py`):** the terminal runs only the fixed commands in `signin.LOGIN`; nothing a user typed ever reaches a command line, only the running CLI's keyboard. The websocket's Origin check is always on: Origin equals Host or X-Forwarded-Host, or the browser sends `Sec-Fetch-Site: same-origin` (a proxy that rewrites Host), or it is exactly `AGENTOS_DEV_ORIGIN`, which only `agentos start --dev` sets. Never allow other localhost ports: apps the agents build run there. One session at a time, killed with its whole process tree after 10 minutes, 2 minutes with nobody attached, or when the dialog is closed. Never add flags that weaken a CLI's own sign-in or the read-only rule for agent runs.
- **Configuration comes only from env vars.** Use `MONGO_URL`, `DB_NAME` and `EMERGENT_LLM_KEY` (optional; the built-in models also need `requirements-emergent.txt`), plus `GITHUB_TOKEN`. Optional: `AGENTOS_CLI_TIMEOUT`, `AGENTOS_WORKDIR`, `AGENTOS_DATA_DIR`, `AGENTOS_HOME`. Installation and running are `install.py` (the `agentos` command): it serves the built dashboard from the backend on one port, so `/api` and the pages share an origin. Keep `install.py` standard-library only: it runs before any package is installed. Never hardcode URLs or keys, and never put defaults on required config.
- Frontend packages: **yarn only**, never npm. Python packages: `pip install x && pip freeze > requirements.txt`.
- Never return Mongo `_id` (projection `{"_id": 0}`). Timestamps are UTC ISO strings (`datetime.now(timezone.utc)`).
- Prefer **soft delete** (`is_deleted`). Hard deletes must be narrowly filtered and triggered by an explicit user action. Workspace reset requires typing `RESET`.
- Personal facts about the owner (`kind: "personal"`) go only into the system prompt of a CEO that runs on this machine. Every sharing path selects `kind == "memory"`, and bundles/CLI pushes go through `ext.shareable`; keep it that way.
- Secrets: never in chat, never logged, never returned by the API (mask as `key_hint`). Read tokens at call time (`github.token()`), so a newly added key works without a restart.
- Third-party integrations follow the provider's **official** API/CLI. When unsure of a format, look it up in the docs before implementing.
- Files the connector writes on user machines go inside **marked blocks**, with backups and an undo point. Never clobber a file that can't be parsed: skip it and report the skip.
- Keep code minimal: no speculative abstractions, no extra configurability, short comments only. Small components, one page per file, reuse `common.jsx`.
- Make concurrency safe with atomic DB claims. Never let a background failure crash the loop (log and continue).
- **Task runs can always be stopped:** every CLI run is keyed by its task id (`cli.stop`) and every run is an asyncio task in `engine.jobs` (`engine.stop_task`). Stopping puts the task back in the queue with a `stopped` checkpoint and is not an error. Each read-only CLI run gets its own temporary folder under `<workdir>/runs`.
- **Failure limits:** a task fails after 3 `error` checkpoints since the owner last moved it (`engine.errors_since_owner`), in every mode. A review counts only with an explicit `VERDICT: APPROVE|CHANGES`; one miss gets another review, two go to the owner (`escalation`, `reason: no_verdict`). A running connector job with no result after `AGENTOS_CONNECTOR_TIMEOUT` (1800, keep it equal to the connector's `--timeout`) + 300 s is expired and its task freed. A queued one is expired only once its machine has stopped checking in for that long. Late results and file uploads are ignored (`engine.connector_job_live`). Stop is final only until `finalize` starts (the job leaves `engine.jobs`); a cancellation the owner did not ask for is a shutdown and is left to `recover()`. Restarts requeue running work with a `handoff` checkpoint.
- **Antigravity's prompt goes on stdin** as one `--input-format stream-json` user event. Never add `--disable-slash-commands` (it turns plan mode off). Every Antigravity run passes `--settings {"useG1Credits": false}`; agy rejects unknown settings keys, so if the key disappears the run fails rather than spends AI credits.
- **A project's code home (`backend/workspace.py`, plain functions over the git CLI):**
  - **Where things live:** `<AGENTOS_PROJECTS_DIR or ~/.agentos/projects>/<pid>/repo`, with a worktree per task in `…/work/<task_id>` on branch `agentos/<agent>/<task>-<id6>`.
  - **Agents never commit:** AgentOS checkpoints each run, with the `AgentOS-Checkpoint` trailer.
  - **Worktree git commands name the real git folder** (`--git-dir <repo>/.git/worktrees/<task> --work-tree <wt>`, `workspace._wt`), so a rewritten `.git` file in a worktree can't steer AgentOS's git.
  - **Every git command also sets `core.fsmonitor=false` and drops inherited `GIT_*` variables.**
  - **No git hook ever runs** (every command uses `core.hooksPath` pointed at the null device and commits with `--no-verify`).
  - **Git tokens** are passed only through `GIT_CONFIG_*` environment variables for that one command, never in arguments, `.git/config` or remote URLs.
  - **File paths** an agent names go through `safe_rel`. It rejects absolute paths, drive letters, `..`, `.git` in any case or with trailing dots or spaces, `:` streams, 8.3 short names, device names and characters Windows forbids. `write_files` re-checks the resolved path, so a symlink can't reach outside or into `.git`. Pull requests through the Contents API leave protected files out (`engine.pr_files`).
  - **The guard** flags changes under `.claude/`, `.cursor/`, `.agents/`, `.codex/`, `.gemini/`, `.husky/`, `.vscode/`, `.github/workflows/`, `.mcp.json`, `.git*`, and the main repo's `.git/config` and hooks.
  - **Coding-agent CLIs** get `workspace.run_env()`: an allowlist with no AgentOS secrets.
  - **Dependencies:** `workspace.prepare()` installs them from the lockfile with install scripts off and binary-only Python packages, **only** inside an OS sandbox: bubblewrap on Linux (`--unshare-all --share-net --new-session`, credential folders hidden, the backend `.env` masked) or `sandbox-exec` on macOS (credential reads denied).
    - No sandbox (Windows): nothing is installed.
    - Repo-provided tool config (`.yarnrc*`, `.pnpmfile.cjs`, `.npmrc`, `.venv`) means nothing is installed.
  - **Changing a code home's source** needs **Reset**, which removes AgentOS's copy only.
  - **Projects without a code home** behave exactly as before.
- **Subscription quotas are per (vendor, account, pool)** (`cli_usage`, unique index `pool`):
  - **Pools come only from provider data.** Antigravity models map through `agy models` labels to the `/usage` group lists (`usage_probe.pool_for_model`); anything else has no pool and is paused only by its own limit errors. The other vendors have one pool, `all`.
  - **Antigravity usage is read with `usage_probe.antigravity()`** (`agy -p /usage|/credits|/model --output-format json`, accepted only with `num_turns == 0`): every 5 minutes, after each run, on hire, and on Refresh. Never call Antigravity's internal quota API or read its OAuth files. Probes run in plan mode with credits off; one that ever starts a real turn switches reading off until restart (`usage_probe.disabled_reason`). A failed read is reused for 60 s and a fresh one for 30 s. A run agy refuses because it doesn't know the credits key (`credits_unconfirmed`) is never retried on that agent: it raises `QuotaError` and the task goes to another agent.
  - **Restore re-checks before resuming:** numbers older than 15 minutes never pause or restore anyone. `restore_quotas` re-checks before restoring a cli agent (Antigravity: a fresh probe; Claude and Codex: the provider's own reset times) and never resets cli numbers on a clock.

---

## 6. The working loop (how every request is handled)

1. **Understand.** Restate the request privately and map it to existing code. Resolve unknown terms first (speech-to-text slips such as "PlotCode" → Claude Code; unknown tools → web search).
2. **Clarify only what matters.** Ask at most a few questions, and only for decisions that change behavior: integrations, money or messages actually moving, access, destructive actions. Pick sensible defaults for everything else and **state the assumption**. Ask once; never re-ask a question that was already answered.
3. **Research integrations.** Get the official format or playbook (SDK, CLI flags, config file locations) before writing code.
4. **Plan in one pass.** List backend, connector and frontend changes, and identify which are independent.
5. **Implement in parallel batches.** Write all independent files and edits together. It's an **upgrade, not a rebuild**: edit existing files surgically and preserve all existing behavior.
6. **Verify proportionally.**
   - Lint (`ruff --select F`) and confirm the frontend compiles.
   - Run curl against the real API.
   - Unit-run pure logic (for example connector export against a fake `HOME`).
   - Run the real connector process end to end when the protocol changed.
   - Take screenshots at desktop and mobile size for UI changes.
   - Use a full test pass for large features (skip it if the owner asks to skip testing).
7. **Clean up** any test data, temporary connectors and fake files created during verification.
8. **Document.** Update `memory/PRD.md` (what was built, dated, plus the backlog) and this file when an architectural pattern changes.
9. **Report honestly.** Say what works, what was verified and how, what was *not* verified, what is mocked or limited, and what the user must do (for example "re-download the connector"). Never claim untested things are done.

Request handling patterns:
- **Credentials:** request keys through the platform's secure secret card, never in chat. Then verify the key works (for example GitHub `/user`). Point out over-broad scopes.
- **Bugs:** reproduce → find the root cause in code and logs → minimal fix → re-verify the original scenario.
- **Ambiguous feature:** build the safest complete version with the recommended defaults. Mention the alternatives in the summary.

---

## 7. Suggestion pattern (end of every delivery)

Every completed task ends with a short summary, then **Next Action Items**: 3–4 tap-and-go picks.

Rules:
- Each pick is either **Asked-for** (already requested or on the backlog) or a **Spark** (a delightful, on-brand enhancement the user didn't ask for). Include **at least one Spark**.
- **Personalize** at least one pick to this user's latest message. Recent turns outweigh older ones.
- Format: `- **Title In Title Case (2–3 words)**: <command starting with a verb, ~12–18 plain words, benefit-led, no trailing period>`
- Never suggest: invisible chores (refactors, tests), big real-world setup that contradicts the user's choices, generic filler, or anything already built.
- Write the picks in the user's language and keep jargon out.

Example:
```
## Next Action Items
- **Undo History**: Let me pick any earlier push to roll back to, not just the most recent one
- **Choose What Syncs**: Let me choose which agents receive each skill or MCP server
```

Summary style: lead with the outcome in one or two sentences, add a few bullets on what changed for the user, flag anything not working or mocked in plain words, then list the next actions. No file-by-file recaps.

---

## 8. How to extend (recipes)

| Want to… | Do this |
|---|---|
| Add a coding agent/CLI | `catalog.py` VENDORS (+ plans, colors) and CLI_DEFAULT_MODELS. In `connector_agent.py`: `CLIS`, `command()`, `scan_local()` import and an `export_global()` writer. |
| Add a subscription CLI (local runtime) | `cli.py`: `VENDORS_CLI`, `EXES`, `build()` (a read-only command; prove it cannot write a file), `parse()`, `_models()`, and `LIVE` if it reports limit windows. Add a captured-output fixture and a parser test in `tests/test_cli.py` |
| Add a built-in model | `catalog.py` MODELS (provider, label, tier, hint) and add it to vendor `models` lists |
| Add an LLM provider preset | `catalog.py` PROVIDER_PRESETS (OpenAI-compatible base URL) |
| Add a lifecycle stage | `catalog.py` SDLC/ADLC (key, name, role, plain `explain`) |
| Add an agent protocol keyword | Parse it in `engine.finalize`/`collaborate` and document it in `work_system()`. A keyword that must not reach reviews, chat or planning (like `RECALL:`) is explained in `build_prompt`'s work-mode text instead |
| Change what files a prompt gets | `graph.render_map` (map text and related files; budget constants at the top of `graph.py`) and the file block in `engine.shared_context` |
| Change what memory a prompt gets | `engine.relevant_memory` (budget constants `MEM_PINNED`, `MEM_RELEVANT`, `MEM_CHARS`); search itself lives in `memory.search` |
| Change how a manager plans | The prompt in `loop._plan` (it must keep telling the manager that a round's tasks run in parallel and that the team works in text only; without that, live runs spent rounds chasing evidence) and the reply parser `loop.parse_plan` |
| Add an approval type | Create it in `engine`, handle it in `server.decide`, add an icon and labels in `Approvals.jsx` `TYPE` |
| Add a connector capability | A heartbeat flag in `server.heartbeat`, a handler in the connector loop, a `/connector/<x>` endpoint in `ext.py`, a status field on the connector doc, UI in `Brain.jsx` or `Connectors.jsx` |
| Give agents a new "sense" | Add the context producer (like `browser.snapshots_for`) to `engine.build_prompt` and describe it in `work_system()` |
| Add a page | `pages/X.jsx` (default export) → route in `App.js` → entry in `Layout.jsx` NAV → `PageHeader` with an explanation and an `Empty` state |

---

## 9. Definition of done (checklist)

- [ ] Works end to end with real services. Anything mocked is clearly labelled.
- [ ] Existing features are untouched (it's an upgrade, not a rebuild).
- [ ] Env-only config, `/api` prefix, no `_id` leaks, no secrets in responses or logs.
- [ ] Destructive or external actions go through owner approval, with undo or backup where possible.
- [ ] UI: page explanation, empty state, loading state, error toasts, `data-testid`s, desktop and mobile checked.
- [ ] Verified (lint, curl, logic run, screenshot, or a full test pass) and test data cleaned up.
- [ ] `memory/PRD.md` updated, plus this file if architecture changed.
- [ ] Honest summary plus Next Action Items in the format from section 7.

> Tip: upload this file in **Shared Brain → Upload config files** (or import it as a skill). Every agent in AgentOS, and every connected CLI after a push, will then follow the same playbook.
