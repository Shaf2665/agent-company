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
- P1: auth/multi-user (Emergent-managed) if shared beyond owner
- P1: let `cli` agents work in a real project folder with file edits behind owner approval (today they answer with text only)
- P2: Hermes, OpenClaw, OpenCode, Aider as local `cli` runtimes once each has a verified read-only mode
- P2: email notifications for escalations; agent evaluation scoring trends; drag-and-drop Kanban
