# AgentOS Dashboard — PRD

## Original problem statement
AgentOS: a virtual AI software company where the owner manages coding agents (Claude Code, Codex, Cursor, Antigravity, …) as employees with roles. The app covers orchestration (by capability, availability, workload and quota), usage limits with cooldown and handoff, per-agent model config, SDLC and ADLC workflows, approvals, Slack-like chat, a Kanban board, analytics, Git, activity logs, real CLI integrations, and a premium dark UI.
Upgrade 2: native Hermes Agent, OpenClaw and other agents; agent collaboration; shared memory, skills, plugins and MCP servers (top priority); file and media storage with folder assignment and shared history; custom AI providers (OpenRouter, free tiers); AI CEO; per-agent provider and model selection; portability.

## Architecture
- Backend: FastAPI. Files: `server.py` (core API), `engine.py` (orchestrator loop, LLM, collaboration, CEO), `ext.py` (resources, files, providers, CEO API), `storage.py` (Emergent Object Storage), `catalog.py` (vendors, models, roles, stages, provider presets), `connector_agent.py` (downloadable runner for local machines and VMs).
- LLMs: Emergent key covers Claude Opus 5.5, Claude Sonnet 5.5 and GPT 6 Luna. Custom providers use any OpenAI-compatible `/chat/completions` endpoint.
- Frontend: React + shadcn. Pages: Overview, Projects, ProjectDetail, Board, Chat, Agents, Shared Brain, Files, Approvals, Usage, Activity, Connectors, AI Providers, Settings, Onboarding.
- There is no login (single-owner workspace).

## Implemented
- 2026-11 MVP: onboarding wizard; orchestrator (atomic task claims, max 3 in parallel, explained assignment reasons); peer review loop; stage gates and approvals; escalations; cooldown and handoff with checkpoints; quota reset; SSE team chat with tasks created from chat; Kanban; usage charts; GitHub read (public repos, or with GITHUB_TOKEN); connector for real CLIs.
- 2026-11 Upgrade:
  - Shared Brain (memory, skills, plugins, MCP), scoped company-wide or per project and injected into every prompt. Connectors write AGENTS.md, CLAUDE.md, GEMINI.md, .mcp.json and .cursor/mcp.json into the workdir.
  - Agents add shared memory with `MEMORY:` lines and consult teammates with `ASK @Name:`.
  - Files: object storage, folders assigned to agents, versioning, commit history, image previews. Deliverables are saved automatically to /deliverables.
  - Custom providers: presets, model discovery, connection test, keys masked in responses.
  - AI CEO: plans stages, answers in #general, delegates with `ASSIGN:`, triages escalations before they reach the owner, and writes status reports.
  - New vendors: Hermes, OpenClaw, OpenCode, Aider, API agent. Each CLI command can be overridden with `AGENTOS_CMD_<VENDOR>`.

## Backlog
- DONE 2026-11: Agent PRs (github.py: branch agentos/<agent>/<task> + commits of `File: path` code blocks + PR, auto on approved dev/architect/devops tasks, per-project auto_pr toggle, manual "Open PR" in task sheet; needs GITHUB_TOKEN in backend/.env)
- DONE 2026-11: Drag-and-drop Kanban (native HTML5 DnD → PATCH /tasks/{id})
- DONE 2026-11: Two-way file sync (connector snapshots workdir before/after each job, uploads changed files ≤10MB via /api/connector/upload; drive files return to their folder, others go to /workspace; --no-sync-back flag)
- DONE 2026-11: Merge approvals (each agent PR creates a "merge" approval; approve = squash-merge + delete branch, close = close PR with comment + optional rework task; failures keep approval pending)
- DONE 2026-11: Agent config sync (connector scan_local imports ~/.claude CLAUDE.md/skills/commands/plugins/.claude.json MCP, ~/.codex AGENTS.md+config.toml, ~/.cursor/mcp.json, ~/.gemini GEMINI.md+settings.json, ~/.config/opencode → /api/connector/import (dedupe kind+name); export_global writes merged Shared Brain into each CLI's native global config in marked blocks with .agentos.bak backups; Brain page Sync panel (import / push / sync everywhere via heartbeat flags), config-file upload import, source badges; --auto-sync / --no-import flags)
- DONE 2026-11: Live Sync Watch (connector hashes scan_local() every 3s, debounced; on change → import with propagate=True → local export + export_requested on other connectors; self-writes ignored by re-hashing after export/undo; --no-watch), Hermes (~/.hermes skills/memories/MEMORY.md/config.yaml mcp_servers) & OpenClaw (~/.openclaw skills, workspace/AGENTS.md, openclaw.json mcp.servers) import+export, Sync Preview (dry-run Plan → /connector/preview → dialog per machine/agent) & one-click Undo (snapshots in ~/.agentos/snapshots, /connector/undone)
- DONE 2026-11: Agent Browser (browser.py proxy + project page serving + snapshots; Browser.jsx/Inspector.jsx DevTools-like inspector, live style/CSS edits, console capture, device widths, send-to-agent tasks, project preview_url) and README setup guide
- DONE 2026-11: Real screenshots for agents (shots.py Playwright Chromium; desktop+mobile JPEGs attached to work/review prompts via ImageContent; saved to /screenshots; Browser Screenshot dialog; GET /api/browser/screenshot)
- DONE 2026-11-14: CEO onboarding on subscription CLIs (design: docs/superpowers/specs/2026-11-14-ceo-onboarding-design.md)
  - New agent runtime `cli`: the backend runs the vendor's CLI installed on this machine, read-only, on the owner's subscription (cli.py: detect/build/parse/run). Vendors: Claude Code, Codex, GitHub Copilot CLI (new vendor), Antigravity (`agy`), Cursor. All five verified on Windows 11: answer a prompt and refuse to write a file.
  - Onboarding is now Company → Your CEO (name, installed CLI, model, connection test) → First project (optional, Skip). The pre-filled four-agent team is gone. `POST /api/onboarding` takes `ceo: true`; the old body still works.
  - Usage limits per subscription in `cli_usage`, mirrored onto that vendor's `cli` agents: Claude Code and Codex show the real windows the CLI reports ("Live from CLI"); Copilot counts premium requests against the chosen plan ("Counted"); Antigravity and Cursor show real tokens against an estimated plan limit ("Estimate", never pauses the agent). Endpoints `GET /api/cli/detect`, `POST /api/cli/test`; Usage page "Subscriptions" section with Refresh.
  - A one-agent company completes developer/architect/devops tasks without peer review (noted on the task); review returns when a second agent is hired.
  - Without `EMERGENT_LLM_KEY`, files are stored under `AGENTOS_DATA_DIR` (default `~/.agentos/files`).
  - Not verified: macOS/Linux; the existing regression suite `test_agentos_api.py` (needs an Emergent key); Copilot and Antigravity through a connector (commands added from their help text).
- DONE 2026-11-14: Unlimited, searchable memory (design: docs/superpowers/specs/2026-11-14-searchable-memory-design.md)
  - memory.py: local embeddings (fastembed, BAAI/bge-small-en-v1.5, one-time download), in-process vector index over `resources`, hybrid meaning + keyword search, keyword-only fallback when the model is unavailable, near-duplicate skip.
  - Prompts carry 8 pinned memories plus the 10 most relevant to the task (was: the 25 newest); recent deliverables 6 → 3.
  - Agents end each deliverable with `SUMMARY:` (saved as a searchable task record) and may reply `RECALL: <question>` once per task run to search every project's memory.
  - Personal memory ("About me" tab): paste a reply from ChatGPT or Claude, review, save. Stored as kind `personal`; only a CEO that runs on this machine receives it.
  - Shared Brain Memory tab: search, pin, load more. CLI push carries only pinned memories (newest 50, 300 characters each).
  - Claude Code agents run locally without the owner's personal hooks, plugins, MCP servers and slash commands (a call dropped from 40k–85k tokens to about 6k).
  - Not verified: memory in languages other than English; behaviour above a few thousand memories (tested with 300).
- DONE 2026-11-14: CEO chat and the requirement loop (design: docs/superpowers/specs/2026-11-14-ceo-requirement-loop-design.md)
  - CEO page: a chatbot-style private chat with the CEO (any question, 30-message history, personal facts). When the owner wants work, the CEO writes the requirement back and ends with `REQUIREMENT: title | project` or `NEW PROJECT: name | manager`; the owner confirms a card (or approves the proposal) before anything starts.
  - loop.py: requirements (`draft|queued|active|review|done|cancelled`). The project manager plans a round of up to 5 tasks for the project's team, is called again with each task's summary when the round ends, and replies with more tasks or `DONE:`. Caps: 5 rounds, one extra per rejection, three errors fail a task, one active requirement per project, a failed manager call retried after 10 minutes. Driven by the orchestrator's 5-second pass, database checks only.
  - Projects have `mode` (`requirements` for projects created in the app, `stages` when the API omits it), `pm_id` and `team_ids`; tasks are assigned only within the team. One owner approval at the end (`requirement_done`), opened after the requirement's pull requests are decided. Staged projects are unchanged and can be switched one way.
  - Live result on Codex: a one-line page change went plan → build → peer review → DONE → approval in 86 seconds and one round. Before the manager was told that a round's tasks run at the same time and that the team works in text only, a first run burned four rounds chasing evidence nobody could produce.
  - Not verified: more than one project running at once; a CEO or manager on a provider other than Codex; long requirements near the round cap with real models.
- DONE 2026-11-14: Project map (Graphify) for every project
  - graph.py + graph_build.py: when a project's files change, the orchestrator rebuilds a knowledge graph of its code and documents with Graphify (`graphifyy`, structure only: functions, classes, imports, calls, headings; no model call). Built in a separate process into `AGENTOS_DATA_DIR/graphs/<project>/`.
  - Prompts: a PROJECT MAP block (one line per file: what it defines, what it uses) plus the content of the three files most related to the task and of files the map cannot describe (HTML, CSS, data). Before, agents got extracts of the four newest files, whatever they were.
  - Project page Map tab: counts, file list, Rebuild, interactive graph. Endpoints `GET /api/projects/{id}/graph`, `/graph/view`, `POST /graph/rebuild`.
  - Measured on a 46-file sample: the map was built in about 5 seconds; the shared context grew from about 2,100 to about 3,700 characters, but now contains the files the task is about (it contained none of them before). It is a relevance gain, not a token saving.
  - guide.md (setup and user guide) and backend/requirements-local.txt (the dependency set that installs outside the Emergent image).
  - Not verified: the Map tab in a browser (compiles; checked through the API only); projects with thousands of files.
- DONE 2026-11-28: Easy installation
  - One-line installers: scripts/bootstrap.ps1 (Windows, winget) and scripts/bootstrap.sh (apt, dnf, pacman; NodeSource for old Node; python3.11/3.12 side packages on Ubuntu 22.04 and RHEL 9), plus install.cmd / install.sh in a clone. They ask once, install Python, Node.js and Git, clone to ~/agent-company and run install.py.
  - install.py is now the `agentos` command (agentos.cmd / ./agentos): install, start [--background] [--dev], stop, status, update, autostart on|off. Repeat runs skip finished work (hashes of requirements and dashboard sources).
  - One program, one port: the dashboard is built once (REACT_APP_SAME_ORIGIN) and served by FastAPI at :8001 with an SPA fallback; Node is not needed at runtime. `--dev` keeps the :3000 dev server.
  - Portable MongoDB instead of Docker: picks the build from downloads.mongodb.org/current.json (8.0 line first, exact distro release first). On Windows only mongod.exe is fetched from the 800 MB zip with HTTP range requests (30 MB); Linux downloads the ~100 MB tgz and checks its SHA-256. Visual C++ runtime installed from the same zip if mongod does not run. --docker keeps the container path; a MongoDB already on 27017 is used as is.
  - emergentintegrations moved to requirements-emergent.txt and imported lazily (engine.emergent / stream_builtin): the default install needs no private package index.
  - Shortcuts (Start menu + desktop, .desktop file) and start on login (Windows Startup folder; systemd user service with the user's PATH, or XDG autostart).
  - Verified on this Windows machine: full install (2 min 39 s fresh, 13 s repeat), install.cmd/agentos.cmd, background start, stop, status, update, autostart on/off, dev mode, the dashboard and deep links served from :8001, 106 tests. Verified in clean Ubuntu 24.04 and Rocky Linux 9 containers (as root, no systemd, no desktop): install.sh from nothing (apt/dnf, NodeSource Node 22, python3.12 side package on Rocky), MongoDB download and checksum, start, stop, restart, repeat install. Fixed on the way: root without sudo, curl vs curl-minimal on RHEL, /dev/tty in containers.
  - Not verified: the real one-liners (they fetch main from GitHub), a non-root user with sudo, prompts through curl | bash, systemd start on login and the Linux desktop shortcut, the winget path in bootstrap.ps1, the Visual C++ runtime install, a clean Windows machine. The Windows MongoDB download is checked by zip CRC only (one file is fetched by range, so the archive's SHA-256 cannot be checked).
- DONE 2026-11-28: Remote access (run AgentOS on a VPS, open it from anywhere). Design: docs/superpowers/specs/2026-11-28-remote-access-design.md
  - `agentos remote on|off` and `agentos password`. Targets: a domain (Caddy downloaded from GitHub releases, SHA-512 checked, free certificates), a public IP (as `a-b-c-d.sslip.io`), `tailscale` (`tailscale serve`), or `proxy` (the owner's own nginx/Cloudflare). Unattended: `--yes --remote <target>` with `AGENTOS_PASSWORD`; it refuses without a password.
  - backend/auth.py (standard library only): scrypt password hash in ~/.agentos/auth.json and an HMAC-signed 30-day cookie (HttpOnly, Secure, SameSite=Strict). Throttling: 5 free tries per address, then 1 min doubling to 1 h, plus a global 100 failures per hour. A raw ASGI middleware protects every /api route while a password exists, with no 127.0.0.1 exception. Public: /api/, /api/auth/*, and the token-checked /api/connector/* (not /api/connector/script).
  - While a password is set:
    - CORS is off, and /docs and /openapi.json are off;
    - cross-site browser requests get 403 (Sec-Fetch-Site / Origin): sslip.io names all count as one "site", so SameSite alone is not enough;
    - the cookie is `__Host-aos_session`;
    - file downloads carry `CSP: sandbox`, and Agent Browser pages carry a CSP sandbox, so scripts and the dashboard's origin are never granted together (Inspect works with scripts off, and allows no forms);
    - project previews use a keyed address (`/api/browser/p/<hmac key>/<pid>/…`), so sealed pages and the review screenshots load their css/js and module scripts.
  - Dashboard: sign-in page, 401 → sign-in, Settings → Sign out, Browser switches made exclusive in remote mode.
  - Linux: autostart plus `loginctl enable-linger` so it survives a reboot; setcap for ports 80/443; ufw rule. Windows: starts at login (documented).
  - Also: a failed package download is retried once during install.
  - Verified:
    - 32 new unit tests (98 total without a database).
    - In a real browser: sign-in, wrong password, sign out, the toggles, and an iframe asking for allow-same-origin + allow-scripts being sealed by the header.
    - Windows `remote on/off` in proxy mode.
    - A clean Ubuntu 24.04 container: unattended install with `--remote <ip>`, Caddy download/checksum/start, Caddy routing for the sslip name, 401/200 by cookie, stop, remote off.
  - Not verified: a real certificate being issued (no machine with a public IP was available), Tailscale mode, the reboot with linger, a non-root sudo user.
- DONE 2026-11-28: Native agents, phase 1 (groundwork). Design: docs/superpowers/specs/2026-11-28-native-agents-design.md
  - Stop a running task (task sheet button, `POST /api/tasks/{id}/stop`). It kills the CLI's process tree, cancels a model call, or cancels the machine's job. The task goes back to the queue and it doesn't count as an error.
  - Task runs use one folder per agent, emptied before each run; chat and planning keep the shared work folder. Tasks fail after 3 errors in every mode (staged tasks used to retry forever). Moving a failed task back to the backlog gives it 3 fresh tries, and failed tasks show on the Board under Needs you.
  - Stopping can't undo finished work: once an agent's result is being saved, Stop answers that nothing is running. A shutdown isn't treated as a stop.
  - A review needs an explicit `VERDICT: APPROVE` or `CHANGES`. Anything else used to count as approval. One miss gets another review; two go to the owner, who accepts the work or sends it back.
  - Connector jobs with no result after the timeout are freed, and late results are ignored. A restart leaves a note on the requeued tasks.
  - Antigravity gets its whole prompt (stdin, stream-json); it used to keep only the last 30,000 characters. Found on the way: `--disable-slash-commands` turns agy's plan mode off.
- DONE 2026-11-28: One-click sign-in for coding agents: Usage → Agent accounts shows each installed agent's sign-in status and opens its own sign-in in a terminal inside the dashboard (xterm.js over a websocket, a pseudo-terminal on the machine), from any device. The installer offers sign-in too. Also: without a password the API answers only on localhost (DNS rebinding fix) and refuses requests other websites make from the owner's browser (CORS_ORIGINS="*" had let any site read memory and personal facts). Design: docs/superpowers/specs/2026-11-28-cli-sign-in-design.md
- DONE 2026-11-28: Antigravity on Linux (design: docs/superpowers/specs/2026-11-28-antigravity-linux-design.md)
  - Gemini CLI was planned as a provider for Linux. It was dropped: since 2026-06-18 Google refuses Gemini CLI for personal plans (Code Assist for individuals, Google AI Pro/Ultra), and a test with the owner's Google AI Pro account got "This client is no longer supported".
  - Antigravity's own CLI (`agy`) runs on Linux, so it is the Google provider everywhere. Install with `curl -fsSL https://antigravity.google/cli/install.sh | bash` (into ~/.local/bin, SHA-512 checked).
  - cli._which also looks in ~/.local/bin (a systemd service's PATH may lack it). The catalog names `agy`. The connector no longer treats `gemini` as Antigravity. Fallback models are `default` only (the live list comes from `agy models`).
  - The installer hint on Linux is the install command. README and guide explain signing in over SSH.
  - Verified: 107 unit tests, real detection (28 live models), and a real read-only Antigravity run on Windows. Not verified: `agy` in a Linux container (running the install script was not allowed in this session).
- P1: multi-user accounts (the single-owner login exists since 2026-11-28)
- P1: let `cli` agents work in a real project folder with file edits behind owner approval (today they answer with text only)
- P2: Hermes, OpenClaw, OpenCode, Aider as local `cli` runtimes once each has a verified read-only mode
- P2: email notifications for escalations; agent evaluation scoring trends; drag-and-drop Kanban
