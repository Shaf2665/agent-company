# Native agents, phase 3 (project code home, worktrees, isolation primitives): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:**
- Each project can have a real git repository that AgentOS manages, cloned from GitHub, cloned from a folder on this machine, or started new from the project drive.
- Each work task gets its own worktree and branch. Every agent run leaves a checkpoint commit that can be undone.
- A guard check flags changes to agent config, hooks and git internals.
- Phase 5 will use the isolation primitives built here: an environment allowlist and git credentials kept out of worktrees.
- Dependency preparation runs in a restricted environment.
- Agents stay **read-only**. Their `File:` blocks are written into the task's worktree and committed, so phase 4 can review real branches.

**Architecture:**
- A new `backend/workspace.py`: plain functions over the `git` CLI (subprocess, no shell), with no database. `engine.py` calls it through `asyncio.to_thread`.
- `project.code` holds the configuration, and the task holds its branch, worktree and git checkpoints.
- The Git tab gets a "Code home" card, and the task sheet shows the branch, its checkpoints, "Undo last run" and guard warnings.

**Spec:** `docs/superpowers/specs/2026-11-28-native-agents-design.md`, part A and phase 3, plus refinements 4 (up-front isolation) and 5 (restricted dependency installs).

## Global Constraints
- **Repo home:** `<AGENTOS_PROJECTS_DIR or ~/.agentos/projects>/<pid>/repo`. Worktrees go in `<…>/<pid>/work/<task_id>`, and branches are named `agentos/<agent-slug>/<task-slug40>-<task_id[:6]>`.
- **`project.code`** = `{source: "github"|"local"|"new", origin, base_branch, repo_path, ready, error}`.
  - **github:** clone `https://github.com/<owner>/<repo>.git`. The token is passed only through environment config for that one command (`GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=http.https://github.com/.extraheader`, `GIT_CONFIG_VALUE_0=AUTHORIZATION: basic <base64(x-access-token:TOKEN)>`). It never appears in arguments, `.git/config` or remote URLs.
  - **local:** `git clone <path>`; the path must be an existing git repo.
  - **new:** `git init -b main`, writing the project's drive text files from their latest versions, then one commit.
- **Git identity:** every AgentOS commit uses `-c user.name=<agent name> -c user.email=agentos@localhost`. The owner's git config is never needed.
- **Checkpoints:** after a run, AgentOS (never the agent) runs `git add -A` and commits `"<agent>: <task title> (run N)"` if anything changed. Undo resets the branch to the previous checkpoint only when the last commit is an AgentOS checkpoint above the base.
- **The guard** flags any changed path under `.claude/`, `.mcp.json`, `.cursor/`, `.agents/`, `.codex/`, `.gemini/`, `.git*` (`.gitignore`, `.gitattributes`, `.github/workflows/`), `.husky/` and `.vscode/`. It also flags a change to the main repo's `.git/config` or `.git/hooks/*` (hashed before and after the run). Flags are stored on the task (`guard_flags`).
- **`run_env(extra)`** is an environment allowlist: `PATH`, `PATHEXT`, `SYSTEMROOT`, `WINDIR`, `COMSPEC`, `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `TEMP`, `TMP`, `TMPDIR`, `LANG`, `LC_*`, `TERM`, `XDG_*`, `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `NO_COLOR`, plus `extra`. Nothing else is passed: no `GITHUB_TOKEN`, `EMERGENT_LLM_KEY`, `MONGO_URL`, provider keys, `AGENTOS_*` secrets or `GIT_CONFIG_*`.
- **`prepare(worktree)`** detects the package manager from its lockfile:
  - `package-lock.json` → `npm ci --ignore-scripts`; `yarn.lock` → `yarn install --frozen-lockfile --ignore-scripts`; `pnpm-lock.yaml` → `pnpm install --frozen-lockfile --ignore-scripts`;
  - `requirements.txt` → `python -m venv .venv`, then `.venv pip install --only-binary=:all: -r requirements.txt`.
  - It runs with `run_env()`, a 900 s timeout, inside `bwrap` on Linux when available (root read-only, worktree and cache writable, network shared) or `sandbox-exec` on macOS. Elsewhere it runs execution-free (scripts off, binary-only).
  - It never runs `setup.py`, postinstall scripts or project code. It returns `{ran, ok, command, note}`.
- Existing flows are unchanged when a project has no `code`: drive files, GitHub PRs through the Contents API, staged projects.

## Review Focus
1. **Agent-controlled paths:** a `File:` path that escapes the worktree (`../`, absolute, a drive letter, `.git/…`) must never be written.
2. **Concurrency:** two tasks of one project creating worktrees at once must not corrupt the repo, so git calls on one repo are serialized.
3. **Crash recovery:** a worktree folder deleted by hand, or a crash between `git worktree add` and the commit, must lead to the next run re-creating or repairing it (`git worktree prune`).
4. **Token safety:** the token is never written into `.git/config`, a remote URL, an error message or the API, including when a clone fails (git echoes URLs in errors).
5. **Windows paths:** paths with spaces, as in this machine's `C:\Users\Mohammed Shafiq`, work for repo, worktree and prepare.

---

### Task 1: `workspace.py`: repo, worktree, checkpoint, undo, guard, run_env
**Files:** create `backend/workspace.py` and `backend/tests/test_workspace.py` (no database; temporary git repos).

**Interfaces:**
- **Produces:**
  - `projects_root()`, `repo_path(pid)` and `worktree_path(pid, tid)`;
  - `branch_name(agent_name, title, tid)`;
  - `ensure_repo(pid, source, origin=None, base_branch=None, seed=None, token=None) -> {"repo_path", "base_branch"}`, which raises `WorkspaceError` with a token-free message;
  - `ensure_worktree(pid, tid, branch, base) -> path`, which reuses or repairs;
  - `write_files(worktree, files: dict[str, str]) -> list[str]`, which refuses unsafe paths;
  - `checkpoint(worktree, author, message) -> sha | None`;
  - `undo_last(worktree, base) -> sha | None`;
  - `diff_stat(worktree, base) -> list[{"path", "added", "deleted"}]`;
  - `main_repo_hashes(pid) -> dict` and `guard(worktree, base, before_hashes, pid) -> list[str]`;
  - `remove_worktree(pid, tid)`;
  - `run_env(extra=None) -> dict`;
  - `safe_rel(path) -> str | None`.
- **Tests**, one per behaviour:
  - a new repo from seed files has one commit with those files, on base branch `main`;
  - a clone from a local repo works, and its `origin` points at the path;
  - a GitHub clone passes the token only in `GIT_CONFIG_*` environment variables. `_git` is patched and records argv and env: the token is absent from argv, and the remote URL has no credentials;
  - a failed clone's error message contains no token;
  - a worktree is created on a new branch from the base, and reused on a second call;
  - a worktree folder deleted by hand is re-created (prune);
  - `write_files` refuses `../x`, `/etc/x`, `C:/x` and `.git/config`, and writes `src/a.py`;
  - `checkpoint` returns a sha when something changed and None when nothing did;
  - undo goes back one checkpoint and never below the base;
  - `diff_stat` lists the changed files with their counts;
  - the guard flags `.claude/settings.json` and a changed main `.git/config`, and passes ordinary files;
  - `run_env` drops `GITHUB_TOKEN`, `MONGO_URL` and `EMERGENT_LLM_KEY` and keeps `PATH`;
  - paths with spaces work (`tmp_path / "a b"`).
- [ ] Run the tests and see them FAIL. Implement. Run them and see them PASS. Commit `feat: managed project repos, task worktrees and checkpoints`.

### Task 2: `prepare()` in a restricted environment
- **Tests:** the command detected per lockfile, with scripts off and binary-only; `bwrap` wrapping on Linux when available (patch `sys.platform` and `shutil.which`); `sandbox-exec` on macOS; Windows runs without a wrapper but with `run_env`; no lockfile gives `ran: False`; a missing tool gives `ok: False` with a note, not an exception.
- **Implement** in `workspace.py`.
- **Live check:** `prepare` on a tiny real `package-lock.json` project with `npm ci --ignore-scripts`.
- Commit `feat: prepare dependencies without running project code`.

### Task 3: Engine and API
**Files:** `backend/engine.py`, `backend/server.py`, plus tests in `backend/tests/test_code_home.py` (database).
- **API:**
  - `GET /api/projects/{pid}/code`;
  - `POST /api/projects/{pid}/code {source, origin?, base_branch?}`: runs `ensure_repo` in a thread and stores `project.code` (`ready` / `error`);
  - `POST /api/tasks/{tid}/undo`.
- **Engine:** in `finalize` (work mode), when the project has `code.ready` and the role writes code:
  - `ensure_worktree`, then `write_files` for the `File:` blocks, `checkpoint` and `guard`;
  - push `{sha, message, at, by}` to `task.git_checkpoints`, and set `task.branch`, `task.worktree` and `task.guard_flags`;
  - git errors become a task checkpoint, never a crash.
- **Tests:**
  - a project with code from a local temporary repo: a developer task's output with `File: src/app.py` gives a worktree file and one commit on the task branch, recorded on the task;
  - a second run (rework) adds a second checkpoint on the same branch;
  - undo removes the last checkpoint;
  - a `File: .claude/settings.json` block is written and flagged in `guard_flags`;
  - a `File: ../escape.txt` block is not written;
  - a project without code behaves exactly as before.
- Commit `feat: tasks write to their own branch in the project's repo`.

### Task 4: Dashboard
- **Git tab "Code home" card:** a source picker (GitHub repo / folder on this machine / new repo from project files), origin and base branch fields, and Set up. It shows the status (ready / error / path) and the next step, including the GitHub-token note for private repos.
- **TaskSheet:** the branch, the checkpoints list (sha, message, time), an "Undo last run" button (`task-undo-btn`), and guard warnings in red (`task-guard-flags`).
- **Checks:** a clean build, plus a browser check against a test backend with a local repo.
- Commit `feat: code home and task branches in the dashboard`.

### Task 5: Docs and graph
- PRD entry; design.md §5 (code home, worktrees, checkpoints, guard, `run_env`, `prepare` rules); README and guide (setting up a project's code); `python scripts/update_graph.py`; all suites.
- Commit `docs: phase 3 workspaces`.
