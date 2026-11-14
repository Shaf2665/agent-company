# Searchable Memory Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Uncapped memory with meaning-based and keyword search, relevance-selected prompts, a CEO-only personal memory, and Claude Code runs isolated from the owner's personal config.

**Architecture:** `backend/memory.py` owns embeddings (fastembed, local), an in-process vector index over `resources`, hybrid search and fact parsing. `engine.py` selects memories per prompt through it; `ext.py` exposes search and the personal import; `Brain.jsx` gets a searchable Memory tab and an About me tab.

**Tech Stack:** FastAPI, Motor/MongoDB (text index), fastembed 0.9.1 (`BAAI/bge-small-en-v1.5`), numpy, React.

**Spec:** `docs/superpowers/specs/2026-11-14-searchable-memory-design.md`

## Global Constraints

- No API returns `embedding`. Personal memories (`kind: "personal"`) never appear in prompts of non-CEO agents, connector jobs, bundles, CLI exports or `RECALL` results.
- Search never raises when the embedding model is unavailable: keyword only, `semantic: false`.
- Prompt budget: 8 pinned + 10 relevant memories, 400 characters each; personal block 30 facts, 300 characters each; recent deliverables 3.
- CLI push: pinned memories only, newest 50, 300 characters each.
- Existing behaviour of skills, plugins, MCP, files and the sync protocol is unchanged.
- No commits unless the owner asks.

## Review Focus

1. Embedding model missing or offline on first run → search and prompts still work by keyword; nothing crashes at startup.
2. Thousands of memories → skills, plugins and MCP servers still reach prompts, bundles and the Brain page (no 500-row cut-off).
3. A stray `RECALL:` reply → never saved as a deliverable, never loops.
4. Personal facts → absent from every path except the non-connector CEO's system prompt.
5. Memories written before this change (no `pinned`, no `embedding`) → still listed, searchable after backfill, pinned by the backfill rule.

---

### Task 1: `backend/memory.py`

**Files:** Create `backend/memory.py`, `backend/tests/test_memory.py`. Modify `backend/requirements.txt` (`fastembed==0.9.1`), `backend/catalog.py` (`RESOURCE_KINDS` gains `"personal"`).

**Interfaces — produces:**

```python
def parse_facts(text: str) -> list[str]            # personal import: one fact per line, cleaned, deduped, max 200, each <= 500 chars
def embed_sync(texts: list[str], query: bool = False) -> list[list[float]] | None   # None when the model is unavailable
async def embed(texts, query=False)
def invalidate() -> None
async def add(db, kind, content, project_id=None, by="", pinned=False, mtype="fact", source=None) -> dict | None   # None when duplicate / near-duplicate (cosine >= 0.92)
async def embed_doc(db, rid) -> None                # (re)compute one document's embedding
async def search(db, query, kind="memory", project_ids=None, limit=10, exclude=()) -> tuple[list[dict], bool]
# project_ids None = every project; else a list that may contain None (company-wide). Returns (docs without embedding, semantic).
async def backfill(db) -> None                      # pinned/mtype defaults for old memories, then missing embeddings
```

- [ ] Tests with a stub embedder (word-hash vectors, monkeypatched over `embed_sync`): `parse_facts` cases (bullets `-`/`*`/`•`, `1.`/`1)`, markdown headings and code fences dropped, lines under 8 characters dropped, duplicates case-insensitively removed, 200 cap, 500-character cut); `search` ranks a paraphrase match first, respects `project_ids`, `kind`, `enabled: false` and `exclude`; keyword-only path when `embed_sync` returns `None` gives `semantic False` and still finds an exact word; `add` skips exact and near duplicates; `backfill` pins owner/imported memories and leaves agent-written ones unpinned.
- [ ] Run → fail; implement; run → pass.

### Task 2: Engine — prompt selection, SUMMARY, RECALL, personal block

**Files:** Modify `backend/engine.py`. Test: `backend/tests/test_memory_engine.py` (throwaway database, stub embedder, `agent_complete` monkeypatched).

- `shared_context(project_id, agent=None, query="")`: memory section built from 8 newest pinned + `memory.search(query, project_ids=[None, project_id], limit=10, exclude=pinned ids)`; with an empty query the 10 newest unpinned. Non-memory resources are fetched without memories so they cannot be crowded out.
- Callers pass a query: `build_prompt` (task title + description), `consult` (question), `ceo_triage` (question), `start_stage` (stage name + project description), chat (`server.send_message`, the owner's message).
- `system_for(agent)`: CEO and `runtime != "connector"` → append "ABOUT THE OWNER" with the 30 newest personal facts.
- `build_prompt` work mode: ask for a final `SUMMARY:` line; for non-connector agents also explain `RECALL:`. Recent deliverables 6 → 3.
- `collaborate`: first `SUMMARY:` line → `memory.add(mtype="task", content="<task title>: <summary>")`.
- `execute`: a work reply starting with `RECALL:` → usage recorded, checkpoint `recall`, search across all projects (`kind="memory"`), results appended, one more run; a second `RECALL:` raises, which the existing error path turns into a checkpoint and a return to backlog.
- `add_memory` delegates to `memory.add`.

- [ ] Tests: `test_prompt_budget_and_relevance` (300 memories → at most 18 in the prompt, an old relevant unpinned one present, a ninth pinned one reachable by relevance); `test_personal_only_for_local_ceo` (CEO local: present; CEO on connector: absent; non-CEO: absent); `test_summary_becomes_task_memory`; `test_recall_runs_once_more_and_excludes_personal`; `test_double_recall_returns_task_to_backlog`.
- [ ] Run → fail; implement; run → pass.

### Task 3: API and sync

**Files:** Modify `backend/ext.py`, `backend/server.py`. Test: `backend/tests/test_memory_api.py` (live local server, dev database, resets the workspace).

- `GET /api/memory?q=&project_id=&kind=&skip=&limit=` → `{items, total, pinned_total, synced_cap: 50, semantic}`.
- `POST /api/memory/personal {text, save}` → `{items, added}`.
- `create_resource`: memory → `pinned: true`, `mtype: "fact"`; memory and personal are embedded. `patch_resource` accepts `pinned` and re-embeds on content change. `delete_resource` invalidates the index.
- `list_resources`: never returns `embedding`; with no `kind`, all non-memory items plus the 200 newest memories.
- `upsert_items`: imported memories pinned; embeddings filled afterwards.
- `export_bundle`, `bundle_files` and the connector job bundle query: pinned memories only, newest 50, 300 characters; personal never selected.
- `server.py`: text index on `resources`; `memory.backfill` started at startup; `send_message` passes the owner's message as the query; reset invalidates the index.

- [ ] Tests: search endpoint finds a paraphrase and paginates; no response contains `embedding`; personal preview then save; bundle and export contain pinned memories only and no personal text; 600 memories do not hide a skill from `/resources`.
- [ ] Run → fail; implement; run → pass.

### Task 4: Claude Code isolation

**Files:** Modify `backend/cli.py` (`build`), `backend/tests/test_cli.py`.

- [ ] Update `test_build_commands`: Claude argv is `[exe, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "plan", "--setting-sources", "project", "--strict-mcp-config", "--disable-slash-commands", ("--model", m)]`. Run → fail; implement; run → pass.
- [ ] Live: one `cli.run("claude_code", "haiku", …)` → `ok`, windows present; count of Claude Mem sessions unchanged before and after.

### Task 5: Shared Brain page

**Files:** Modify `frontend/src/pages/Brain.jsx`.

- Memory tab: search input (`memory-search-input`, debounced), total and "N of M pinned memories are synced" note (`memory-sync-note`), pin toggle per item (`memory-pin-<id>`), "task" tag, Load more (`memory-load-more`), keyword-only note (`memory-keyword-only`).
- About me tab (`brain-tab-personal`, company-wide scope only): prompt text with Copy (`personal-copy-prompt`), paste box (`personal-paste-input`), Review (`personal-review-btn`) → editable list with remove buttons → Save (`personal-save-btn`); manual add; list of saved facts with delete; a note that facts are sent to the CEO's model provider, and a warning when the CEO runs on a connector.
- [ ] Implement; dev server compiles; browser check at 1280×800 and 390×844.

### Task 6: Live verification and docs

- [ ] 300 memories through the API; prompt size for one task before/after (characters); Codex CEO task ending with a `SUMMARY:` memory; a forced `RECALL:` run.
- [ ] `memory/PRD.md`, `design.md` (module table, data model, core flows, protocol keywords), `README.md` (memory, About me, first-run model download).
- [ ] Fresh-context review of the whole change; fix Critical/Important findings with tests; clean test data; stop servers.
