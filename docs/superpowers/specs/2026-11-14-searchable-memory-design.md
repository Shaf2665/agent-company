# Unlimited, searchable memory — design

Date: 2026-11-14. Status: awaiting owner approval.

## Intent

Agents should remember everything the company has learned and find the right piece when they need it, across tasks, sessions and projects. The owner should also be able to tell the CEO about themselves once, by importing what ChatGPT or Claude already remembers.

Why: today every prompt gets the 25 newest memories cut to 300 characters. Anything older is never seen again, there is no search, and memory is pasted into prompts whether or not it is relevant, which wastes tokens.

## Goals

1. Memory has no cap. Nothing is dropped for being old.
2. Memory is searchable by meaning and by keyword, by agents and by the owner.
3. Each prompt carries only the memories relevant to that task, so prompts get smaller as memory grows, not bigger.
4. A personal "About me" memory, imported by pasting a reply from ChatGPT or Claude, that only the CEO sees.
5. The CEO's Claude Code runs no longer load the owner's personal plugins and hooks (approved by the owner).
6. Existing Shared Brain features keep working: the page, import from CLIs, preview, push, undo, live sync.

## Non-goals

- A second database. Memory stays in MongoDB `resources` (owner chose this).
- Bundling the Claude Mem plugin, or reading its store.
- The per-project knowledge graph (Graphify). That is the next, separate piece of work.
- Changing how skills, plugins and MCP servers are stored or synced.
- A vector database server. Search runs in the backend process.

## Anti-goals

- Personal memory reaching any agent other than the CEO, any CLI config file, or any connector.
- Memory search that silently returns nothing when the embedding model is unavailable.
- CLI instruction files (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`) growing without bound.

## What was checked on the owner's machine

- `fastembed` 0.9.1 installs on Python 3.13 / Windows and runs `BAAI/bge-small-en-v1.5` (384 dimensions, one-time download, loads in about 8 s, embeds 5 texts in 0.02 s). A test query "which db do we use?" ranked "Database is PostgreSQL 16 on Neon" first.
- `claude -p … --setting-sources project --strict-mcp-config --disable-slash-commands` still answers on the subscription and still reports limit windows, with 0 hook events, 0 MCP servers and 27 tools (was 205). `--bare` is not usable: it drops subscription sign-in ("Credit balance is too low").

## Approaches

**Where memory lives**

- A. *Extend the existing MongoDB memory* (chosen by the owner). No migration; the Shared Brain page and CLI sync keep reading the same records.
- B. *A separate SQLite database.* Same search, but memory would live in two places and the page, sync and import would all need rewiring.
- C. *Bundle Claude Mem.* Needs Bun, Node and its own vector database on every user's machine, and only records CLI sessions.

**How meaning-based search runs**

- 1. *Local embedding model + in-process search* (chosen). No key, no extra service. Vectors are stored on each memory; search compares the query against all of them in memory.
- 2. *A provider's embedding API.* Needs an API key, which this product is moving away from.
- 3. *Keyword search only.* No download, but "which db do we use?" would not find "PostgreSQL".

## Design

### Data

Memories stay documents in `resources` with `kind: "memory"`. New fields:

- `pinned: bool` — always included in prompts and pushed to CLI config files.
- `mtype: "fact" | "task"` — `task` marks an automatic one-line record of finished work.
- `embedding: [384 floats]` — never returned by any API.

Personal memories are a separate kind, `kind: "personal"`. Every existing code path that shares memory (prompts, bundles, CLI export, connector jobs) selects `kind == "memory"`, so personal items are excluded by construction rather than by a filter someone could forget.

Backfill at startup, once: existing memories get `pinned: true` when the owner wrote them or they were imported from a CLI config, `false` when an agent wrote them, and `mtype: "fact"`. Missing embeddings are computed in the background.

A MongoDB text index on `content` and `name` provides keyword search.

### New module `backend/memory.py`

Owns embedding, the in-memory vector index and search. Nothing else computes or reads embeddings.

- Embeddings: `fastembed`, model `BAAI/bge-small-en-v1.5`, loaded lazily in a worker thread, model files cached under `AGENTOS_DATA_DIR/models` (default `~/.agentos/files/models`).
- Index: all memory vectors loaded into one array per process, refreshed when a memory is added, edited or deleted. Search is a brute-force cosine comparison. Known ceiling: comfortable to roughly 100,000 memories; beyond that, move to a vector index.
- Search is hybrid: the top results by meaning and the top results by keyword are merged by rank. If the embedding model cannot be loaded (no internet on first run, package missing), search falls back to keyword only and says so (`semantic: false`); it never fails.
- Adding a memory skips it when the same scope already holds identical text or a near-identical one (cosine ≥ 0.92).

### What goes into a prompt

`engine.shared_context` replaces "25 newest, 300 characters each" with:

- up to 8 pinned memories (newest first), then
- up to 10 more, the most relevant to the task title and description, chosen from **every** other memory: unpinned ones and pinned ones beyond the first 8,

from the company scope plus the current project, each cut to 400 characters. Skills, plugins, MCP and files are unchanged.

"Recent deliverables" drops from the last 6 documents to the last 3, because relevant older work now arrives through memory search.

### How memory is written

- `MEMORY: <fact>` lines, CEO decisions and peer answers: as today, saved as unpinned facts.
- New: agents are told to end each deliverable with `SUMMARY: <one sentence: what was delivered and the key decision>`. It is saved as an unpinned `task` memory for the project. This is the cross-session record; it costs no extra model call.
- Owner-added memories are pinned by default; the owner can unpin.

### Agents asking for more: `RECALL:`

An agent may reply with only `RECALL: <question>`. The engine searches all memory (every project, labelled with its project name; never personal), appends the top 8 results to the prompt and runs the agent once more.

- Scope: task work only, for agents the backend runs itself (built-in, custom provider, local CLI). Not for reviews, chat, planning, consults or CEO triage, and not for connector agents, whose runs finish later on another machine.
- The instruction is therefore added to the work prompt of those agents only, not to the shared system prompt, so no other path is ever told about it.
- At most one recall per task run. If the second reply is again a `RECALL:` line, the run is treated as failed: a checkpoint note is added and the task returns to the backlog. A `RECALL:` line is never saved as a deliverable.

### Personal memory ("About me")

- A new "About me" tab on Shared Brain (company-wide scope only) shows a fixed prompt with a Copy button, a paste box, and a manual add form.
- The prompt asks the assistant to list what it remembers about the user, one plain fact per line.
- Pasting and pressing Review sends the text to the backend, which splits it into facts: strips bullets and numbering, drops headings, code fences, blank and very short lines, cuts each to 500 characters, removes duplicates, keeps at most 200. The owner removes any they don't want, then saves.
- The CEO's system prompt gets a block "About the owner" with up to 30 personal facts (the newest when there are more). No other agent gets it. It is not pushed to CLI files and not returned by `RECALL`.
- A CEO that runs through a connector gets no personal facts: a connector job's prompt is sent to another machine. The block is added in one place (`engine.system_for`) and only when the agent is the CEO and its runtime is not `connector`. The About me tab says so when the current CEO is a connector agent.
- The tab states plainly that these facts are sent to the CEO's model provider as part of its prompt.

### CLI sync

`export_bundle` and `bundle_files` include only pinned memories, and at most the 50 newest, each cut to 300 characters. Agent-written facts and task records stay in the app and are reached through search. Imports from CLI configs are pinned, so today's cross-CLI behaviour (a bullet in `CLAUDE.md` reaching Codex) is unchanged up to that cap. The Memory tab shows "N of M pinned memories are synced to your coding agents" when the cap is exceeded, so nothing is left out silently.

### API

- `GET /api/memory?q=&project_id=&kind=memory|personal&skip=&limit=` → `{items, total, semantic}`. With `q` it is a search; without, a newest-first page.
- `POST /api/memory/personal {text, save}` → `{items, added}`. `save: false` only parses.
- `PATCH /api/resources/{id}` accepts `pinned`. Editing content re-embeds.
- `GET /api/resources` no longer returns `embedding`, and when no `kind` is given it returns all non-memory items plus the 200 newest memories, so a large memory can never crowd out skills and MCP servers.

### Shared Brain page

- Memory tab: a search box ("Search by meaning or keyword"), the total count, a pin toggle on each item, a small "task" tag on task records, and Load more. A note appears when search is keyword-only.
- About me tab, as above.
- The "Copy AGENTS.md" button and the sync preview reflect pinned memories only.

### Claude Code isolation

`cli.build` for Claude Code adds `--setting-sources project --strict-mcp-config --disable-slash-commands`. This applies to every Claude Code agent the backend runs locally and to the connection test, not only the CEO. Claude Code agents on a connector are unchanged.

What local Claude Code agents lose, stated plainly:

- The owner's personal hooks, plugins and slash commands (the point of the change). The owner's Claude Mem plugin stops recording the app's runs.
- MCP server connections. These agents are text-only by design, and the shared MCP servers are still listed by name in their prompt, but they cannot call them.
- The full text of skills in `~/.claude/CLAUDE.md` and `~/.claude/skills`. They get what every built-in agent gets: up to 8 shared skills, 700 characters each, in the prompt.

## Calls made by the designer (not decided by the owner)

- Personal memory is a separate kind, not a flag on memory.
- Prompt budget: 8 pinned + 10 relevant, 400 characters each; recent deliverables 6 → 3.
- `SUMMARY:` task records and the `RECALL:` protocol (my suggestions; strike either if unwanted).
- Agent-written memories are no longer pushed into CLI config files; only pinned ones are.
- English embedding model. Other languages still work through keyword search but rank worse by meaning.
- Near-duplicate threshold 0.92.

## Left to the builder

- Exact rank-merge formula for hybrid search.
- Whether Codex has an equivalent "ignore my personal config" flag; add it only if it exists and is verified.
- Layout details of the Memory and About me tabs, within `design.md` section 4.

## Verification

- Unit tests: fact parsing for the personal import (bullets, numbering, headings, code fences, duplicates, 200 cap); hybrid ranking with a stub embedder; keyword-only fallback; near-duplicate skip.
- Database tests on a throwaway database: backfill rules; prompt selection (pinned first, then relevant, never personal for a non-CEO agent, personal present for the CEO); export contains pinned only; `RECALL` returns other projects' memories but never personal.
- Live: add 300 memories, confirm a prompt contains at most 18 and that an old relevant one is found; measure prompt size before and after on the same task; one Codex CEO task that uses `RECALL:`; confirm in the Claude Mem database that an app run on Claude Code records no new session.
- Browser: Memory tab search, pin, load more; About me copy, paste, review, save; desktop and phone widths.
