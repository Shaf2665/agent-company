# Native agents in real workspaces + real Antigravity usage: design and phased plan

## Context
**Today agents only answer in text:**
- **How they run:** AgentOS runs every subscription CLI read-only (`cli.build`), in one shared empty folder (`~/.agentos/workspace`).
- **What they see:** a prompt holding the project map and three files.
- **How code comes back:** as whole-file `File:` text blocks. AgentOS saves those to the project drive and, only with GitHub configured, turns them into a pull request.

**What the owner wants instead:**
- Agents use their full native abilities in an isolated workspace: explore the codebase, edit, build, test, lint, run security checks, review each other's real diffs, resolve conflicts, and keep progress across reviews, handoffs and quota limits.
- The owner approves only the merge into the original project, not each edit or test run.
- Antigravity usage becomes real: provider-reported 5-hour and weekly windows per model pool, reset times, and AI credits kept separate. No estimates, and no LLM requests spent just to read usage.

**Decisions taken with the owner:**
1. **Unsandboxed CLIs, owner decides per agent.** A CLI with an operating-system sandbox on this machine gets write access automatically. Any other (Claude Code and Cursor on native Windows) stays read-only until the owner turns it on for that agent, after a warning.
2. **Where the code lives, a managed repo plus the owner's origin.** AgentOS keeps its own git clone per project (from GitHub, from a local folder, or a new repo), with one worktree and branch per task.
3. **Network, package registries only.** Domain allowlists are used where a CLI supports them; elsewhere network is off, and AgentOS prepares dependencies before the agent starts.
4. **Antigravity AI credits, never spent.** An exhausted pool cools down until its reset time and the work is handed off. The credit balance is shown for information only.

**Owner refinements after the first review (binding):**
1. **Quotas are tracked by vendor, signed-in account and model pool.**
2. **No assumed pools.** An unknown model is never put into a guessed quota pool.
3. **Restoring from cooldown means re-checking.** Before an agent comes back, every quota window that applies to it is read again.
4. **Isolation is enforced up front** (workspace, network, credentials), not just checked after a run.
5. **Dependencies install inside a restricted environment.**
6. **Approval is tied to one commit.** A merge approval covers the exact reviewed commit, and any later change invalidates it.
7. **Antigravity credits are checked before every run.** AI credit overages must be confirmed off before an Antigravity run starts.
8. **Native execution switches on last,** once all the security and approval controls it depends on are in place.
9. **Delivery:** phase by phase, one pull request each, with full tests, a security review and regression checks. Keep every existing feature and avoid needless complexity.

## Findings that shape the design
**The engine** (map of `backend/engine.py`, `loop.py`, `cli.py`, `connector_agent.py`, `server.py`):
- **Where it all runs:** `tick` (engine.py:290) claims a task and agent atomically; `execute` (486) calls `agent_complete` (96), which calls `cli.run` (cli.py:245) in `cli.workdir()`. That one folder is shared by every run, the CEO chat, planning and sign-in.
- **Reviewers never see the code.** `finalize` (549) stores `output` and copies `File:` blocks to the drive. The reviewer sees only `output[:5000]`, and anything without the literal "VERDICT: CHANGES" counts as approval.
- **Merging goes through GitHub only.** `open_pr` (624) commits to GitHub through the Contents API, and the `merge` approval (server.py:881) squash-merges there. There is no local repository anywhere.
- **Quota handling is per vendor:**
  - `cli_usage_apply` (165) keeps one usage record per vendor;
  - `cooldown` (211) and `handoff_tasks` (224) move tasks back to the backlog, and only the checkpoint text survives;
  - `restore_quotas` zeroes `quota_used` but never touches `cli_usage`.
- **Problems this feature depends on fixing:**
  - a running task can't be stopped (409 while running, and `to_thread` can't be cancelled);
  - nothing frees a task whose connector died, so its parallel slot is held for good;
  - staged tasks retry forever on errors;
  - a restart loses the work of a running task without a trace;
  - Antigravity drops the start of long prompts (`[-30000:]`);
  - `--setting-sources project` would load a repository's own `.claude` hooks once Claude runs in a real repo.

**The CLIs** (official docs plus local `--help`; versions claude 2.1.322, codex 0.166, copilot 1.0.112, cursor 2026.11.13, agy 1.5.19):

| CLI | Autonomous mode | OS sandbox for shell commands | Resume |
|---|---|---|---|
| Claude Code | `--permission-mode acceptEdits --permission-prompts none --restricted --tools …`. Settings passed with `--settings`: `disableAllHooks`, sandbox `failIfUnavailable`, block writes outside the working directory, deny `git push/remote/config` | Linux (bubblewrap) and macOS (Seatbelt). **None on native Windows** | `--session-id <uuid>`, then `--resume` |
| Codex | `codex -s workspace-write -C <wt> exec --json -c approval_policy="never" -c sandbox_workspace_write.network_access=false` | Linux, macOS and native Windows. `.git` stays read-only | `codex exec resume <thread_id>` |
| Copilot | `-p --sandbox --allow-all-tools --no-ask-user --deny-tool 'shell(git push)'… --session-id <uuid>`. Deny rules beat every allow | macOS, Linux, and Windows 11 25H2 with KB5124010 or later. Refuses to run commands when the sandbox is unavailable | `--session-id` |
| Cursor | `-p --trust --workspace <wt> --sandbox enabled --force` | macOS, and Linux with kernel 6.2+. **Windows only via WSL2.** Whether `--force` still sandboxes is unverified | `--resume <chatId>` |
| Antigravity | `--mode accept-edits --sandbox`, plus session-only `--settings` with `toolPermission: proceed-in-sandbox`, deny rules, and credits off | Linux, macOS, and Windows 11 24H2 with the Aug 2026 update. **Without a sandbox, `--sandbox` silently does nothing,** so the init event must be checked | `--conversation <id>` |

- **File-edit tools are never OS-sandboxed in any CLI.** Only shell commands are; the CLIs keep their own edit tools inside the workspace themselves.
- **The worktree's `.git` is a pointer to the main repo.** Sandboxed CLIs can't commit, so AgentOS commits from outside the agent.

**Antigravity usage:**
- **The command:** `agy -p "/usage" --output-format json` answers "without starting an agent turn, spending quota, or leaving a conversation behind" (official changelog, agy 1.1.11+). Under JSON output its timestamps are UTC.
- **Pools:**
  - each model group has its own pools: Gemini (Flash and Pro), and Claude + GPT;
  - "the models in a group share a weekly limit and a five-hour limit";
  - Free and Plus plans refresh weekly only.
- **Credits:** `/credits` gives the balance; credits are used only when `useG1Credits` is true.
- **Not usable:** the status line is for the interactive screen only, and the internal quota API (`retrieveUserQuotaSummary`) must not be called directly.
- **Unknowns:**
  - **Payload shape:** the exact JSON is undocumented. It has to be captured once, which spends nothing.
  - **App and CLI:** whether the desktop app and the CLI share a quota is not documented. It is likely, since both use the same account.
  - **Two accounts:** this machine has used two Google accounts.

## Architecture
New modules each do one job and reuse what exists: `cli._exec` for tree-killing, the `cli_usage` records, `cooldown`/`handoff_tasks`, `storage`, the `github.py` REST calls, and `graph.py`.

### A. Project code home: `backend/workspace.py` (new)
- **The record:** `project.code = {source: "github"|"local"|"new", origin, base_branch, repo_path}`.
  - The repo lives in `~/.agentos/projects/<pid>/repo` (root from env `AGENTOS_PROJECTS_DIR`).
  - Set up from a new **Code** tab on the project page: link the GitHub `repo_url`, pick a folder on the AgentOS machine (cloned with `git clone <path>`), or start a new repo seeded from the project drive.
- **One workspace per task:** `ensure_worktree(task)` runs `git worktree add <projects>/<pid>/work/<task_id> -b agentos/<agent>/<slug>-<id6> <base>`.
  - It is reused on rework, review fixes and handoff, so progress survives.
  - Git commands on one project's repo are serialized with a per-project lock; separate worktrees let agents run side by side.
- **A checkpoint commit after every run.** AgentOS, not the agent, runs `git add -A && git commit` with the agent and run in the message. That gives:
  - **progress** that survives a crash, a handoff or a quota stop;
  - **rollback**: "Undo last run" resets the branch to the previous checkpoint;
  - **a diff** for review and approval: `git diff base...branch`.
- **Isolation enforced before a run starts** (`workspace.run_env(task)` builds it, and the run refuses to start if any part is missing):
  - **Workspace:** the CLI's own flags confine edits to the worktree (Claude `--restricted` with writes blocked outside the working directory, Copilot's path check, Codex `workspace-write`, Antigravity's workspace sandbox). On "os" machines, shell commands run in the OS sandbox, and the run is aborted if the init event or smoke test shows it isn't active. Repository-provided agent config is never loaded: Claude `--restricted`, Copilot untrusted folder, and for Antigravity and Cursor flags or session settings that ignore project hooks and plugins. A CLI that cannot ignore project config does not qualify for native mode.
  - **Network:** off by default. Package registries only where the CLI enforces a domain allowlist.
  - **Credentials:**
    - the CLI gets an environment allowlist: PATH, HOME/USERPROFILE, locale, temp, plus that CLI's own auth variables. AgentOS secrets (`GITHUB_TOKEN`, `EMERGENT_LLM_KEY`, provider keys, `MONGO_URL`) are never passed;
    - reads of `~/.ssh`, `~/.aws`, `~/.agentos` and AgentOS's `.env` are denied where the sandbox supports deny lists (Claude `filesystem.denyRead`, Copilot `--disallow-temp-dir` and its path policy, Codex and Antigravity sandbox scope);
    - the worktree's git remote carries no credentials. Pushing happens only in AgentOS's own process, with the token passed through `GIT_ASKPASS` for that one command.
  - **Protected paths:** `.git` is read-only inside the sandbox where the CLI supports it (Codex does this already; Claude and Antigravity get deny rules).
- **Guard check after every run,** as the second layer behind the up-front isolation. It flags any change to `.claude/ .mcp.json .cursor/ .agents/ .codex/ .gemini/ .git* .husky/ .github/workflows/` and to the main repo's `.git/config` and `.git/hooks` (hashed before and after).
  - A flagged task cannot be approved until the owner looks at the flagged files and confirms. The approval shows them.
- **Preparing dependencies inside a restricted environment:** `prepare(worktree)` runs once per worktree.
  - **Restrictions:** the same environment allowlist, writes only inside the worktree and the package cache, and lifecycle scripts off (`npm ci --ignore-scripts`, `pip install --only-binary=:all:` where possible). It uses a detected command or the project's "Setup command".
  - **Where it runs:** inside an OS sandbox: bubblewrap on Linux, `sandbox-exec` on macOS, and on Windows the sandbox runner of a CLI that has one (Codex's, if its command proves usable in phase 3).
  - **No sandbox available:** prepare is skipped and the task notes it. Agents then run without new dependencies rather than install them unsandboxed.
- **Cleanup:** worktrees are removed after a merge or rejection. Branches are kept until merged.

### B. Native execution in `backend/cli.py`
- `build(…)` stays exactly as it is: the read-only mode for chat, planning, the CEO and non-native agents.
- **New `build_native(vendor, exe, model, prompt, workdir, session)`** returns the argv in the table above.
  - It returns `None` for a vendor that has no safe native form on this machine.
  - **Never:** `--dangerously-skip-permissions`, `--yolo`, `--allow-all` or `--force` without a sandbox. Never `--setting-sources project`. Never `--trust-folder`.
  - **Do not add `--disable-slash-commands` to Antigravity runs.** Verified in phase 1: with it, agy warns "--mode plan has no effect while slash command expansion is disabled", so it would drop read-only plan mode. Prompts never start with "/", because they begin with the system prompt. The usage probe must not use it either.
- **`sandbox_status(vendor) -> "os" | "rules" | "none"`** is worked out at detection from platform checks (OS build, kernel, `bwrap`, WSL), plus a one-time harmless smoke run per vendor that confirms a write outside the workspace is refused. The result is shown on Agent accounts.
- **Per-agent `native` switch:**
  - on by default when the status is "os";
  - off for "rules", and the owner turns it on with a warning;
  - never available for "none".
  - Antigravity runs are aborted when the init event reports no sandbox and the owner hasn't enabled unsandboxed runs for that agent.
- **`run_native(...)`:**
  - uses `Popen` so the process can be stopped (`stop(task_id)` kills its tree);
  - keeps the agent's session id on the task, so rework and review fixes resume the same conversation;
  - reads the same usage events as today, plus `permission_denials`;
  - has its own timeout `AGENTOS_NATIVE_TIMEOUT` (default 1800 s);
  - starts in the worktree.
- **The prompt for native agents:**
  - **gives:** the worktree, the task, the branch, the project map and Shared Brain as orientation, and the test or lint commands to run;
  - **asks:** "do not commit or push; end with SUMMARY: and what you verified";
  - **drops:** `File:` blocks and the 450-word cap.
  - Shared Brain files are passed in the prompt, never written into the worktree; the connector's overwrite problem stays out of repos.
- **Antigravity prompt length:** long prompts go through a prompt file passed by path instead of `[-30000:]`, or failing that the start is kept.

### C. Engine changes (`engine.py`, `loop.py`)
- **`execute`:** a native agent with code configured gets `ensure_worktree`, then `prepare`, `run_native`, the checkpoint commit and the guard check. Non-native agents keep today's path unchanged.
- **Review runs on the real diff.** The reviewer works in a detached review worktree at the branch head, on its own native mode or read-only if not native, so it can run the tests. It gets `git diff --stat` and the diff, and must start with `VERDICT: APPROVE` or `VERDICT: CHANGES`.
  - A missing verdict is retried once, then escalated; it is never treated as approval.
  - The review worktree is thrown away afterwards.
- **Rework** resumes the author's own worktree and CLI session with the reviewer's notes.
- **Conflicts:** before the merge approval opens, AgentOS merges the base into the branch inside the worktree.
  - On a conflict, a "Resolve conflicts" task goes to the author (native), then back to review.
- **The requirement loop:** the manager sees each task's summary plus its diffstat. The "text only" sentence goes away for native teams.
- **Stopping:** a Stop button on a running task, `POST /api/tasks/{id}/stop`. It kills the process tree, commits a "stopped" checkpoint, and puts the task back in the backlog.
- **Reliability fixes this needs:**
  - on restart, running native tasks get a "partial (restart)" checkpoint, and the worktree is kept;
  - a reaper frees connector jobs with no result after their timeout + 5 min;
  - staged tasks fail after 3 errors, like requirement tasks.
- **The project map and Agent Browser preview** read the repo's base branch when a project has code. The drive keeps deliverable notes and uploads.

### D. Merge approval (`server.py decide`, `github.py`, `workspace.py`)
- **What the approval shows:** changed files with +/- counts, a per-file diff viewer in the dashboard, test results reported by the agents, guard warnings, and the reviewer's verdict.
- **The approval is tied to one commit.**
  - It records the reviewed head SHA and the base SHA when it opens.
  - Approving checks that the branch head still equals that SHA, then merges exactly that commit (`git merge <sha>`, or GitHub's merge API with its `sha` parameter, which refuses if the head moved).
  - Any new commit on the branch marks the approval invalid ("changed after review"), and the task goes back to review.
- **What approving does, by source:**
  - **github:** push the branch with git over HTTPS using the stored token (instead of the Contents API), then the existing PR create and squash merge, then fetch;
  - **local:** push the branch to the owner's folder, then fast-forward its base branch only if that working copy is clean and on the base branch. Otherwise the branch is left there and the approval says so;
  - **new:** merge into the managed repo's base branch.
- **Rejecting with a note** reuses the existing rework path, on the same branch and worktree.
- **After merging:** "Revert" opens a revert-commit task, which goes through the same approval.

### E. Quotas: pools, live Antigravity usage, workspace-preserving handoff
- **Usage records keyed by vendor, account and pool.** Today's `cli_usage` record is per vendor; it becomes `{vendor, account, pool, windows[{key,label,used_pct,resets_at}], fetched_at, source, credits}`.
  - **The account** comes from the CLI's own status: Claude's `auth status` JSON, Codex's `login status`, Antigravity's probe payload or email, Cursor's `status` text. When a CLI doesn't report one, it is `"unknown"` and shown as such.
  - **Pools** come only from the provider's own data: the bucket IDs in the probe payload, and for Claude and Codex the window names they report. A model whose pool the provider doesn't identify gets **no pool**.
    - Such an agent is never cooled down or restored on another pool's numbers. Only its own CLI limit errors cool it down.
    - The Usage page shows it as "pool unknown".
  - Old vendor records migrate on startup to `account: "unknown"`. The fake Antigravity plans (`catalog.py`) go away.
- **`backend/usage_probe.py` (new):**
  - **Usage:** `agy -p "/usage" --output-format json`, run from a temp directory as the same user. It is accepted only with exit code 0 and `num_turns == 0`.
  - **Credits:** `/credits` the same way.
  - **When:** after each Antigravity task, every 5 minutes while Antigravity agents are active, and on the Usage page's Refresh. Refresh no longer sends an LLM request for vendors that have a probe.
- **Parsing:** `used_pct = round((1 - remaining_fraction) * 100)`, and `resets_at = reset_time` (UTC). Disabled buckets are skipped. The parser is written against a captured fixture.
- **Stale and unavailable data:**
  - each window carries `fetched_at`;
  - older than 15 minutes shows "as of …";
  - a failed probe shows "unavailable" and never an estimate;
  - cooldown acts only on fresh windows or the CLI's own limit errors.
- **Limit errors:** `LIMIT_WORDS` gains Antigravity's own wording: `RESOURCE_EXHAUSTED`, "exhausted your capacity", "AI credits balance is too low", "weekly quota".
- **Credits never spent, checked before every run:**
  - AgentOS's Antigravity runs pass session settings that turn credit overages off (`useG1Credits: false`; the exact key is confirmed when the fixture is captured);
  - before each Antigravity task, AgentOS confirms overages are off for that run, through the payload or init event that reports the effective setting (the mechanism is chosen in phase 2 from the captured output);
  - if it can't be confirmed, the run doesn't start: the task goes to another eligible agent and the owner sees why.
  - Credits show as a separate number on the Usage page.
- **Three separate figures:**
  - subscription windows (the provider's own);
  - token analytics (`usage_events`, unchanged);
  - paid credits (balance only).
  - Usage the provider reports is never added on top of AgentOS's own count, so nothing is counted twice.
- **Pool-specific cooldown:** only agents on the same account and pool cool down.
- **Restoring means re-checking:**
  - `restore_quotas` no longer restores on the clock alone;
  - when a cooldown's `resets_at` passes, AgentOS reads usage again (the probe, or the next status read for live vendors);
  - the agent is restored only if **every** window that applies to its pool (5-hour and weekly) shows remaining quota;
  - if the data is unavailable or stale, the cooldown is extended and re-checked with backoff, never restored on a guess;
  - an agent without a pool is restored only once its own CLI accepts a request: the next task attempt, whose limit error simply keeps it cooled down.
  - This also fixes today's mismatch between `quota_used` and `cli_usage`.
- **Handoff keeps the workspace:**
  - a quota stop mid-run commits a "partial (quota)" checkpoint;
  - the task returns to the backlog with its branch, worktree, checkpoint log and last summary;
  - the next eligible agent (another pool, or another vendor) continues in the same worktree;
  - the same vendor resumes the CLI session; any other vendor gets a handoff note with the checkpoint log and the diff.
- **Account and app:**
  - the probe records the signed-in account when the payload has it, and an account change resets that vendor's pools;
  - whether the app and the CLI share quota is checked by hand once (read `/usage`, use the app, read again). The design is right either way, because it always reads the provider's figures.

## Phases
Each phase is its own PR. Each one gets tests that fail first, the full regression suite, a fresh security review, and a fix pass before it ships. **Native write access stays off until phase 5.**

1. **Groundwork:**
   - stop a running task (process tracking and tree kill);
   - a separate working folder per run for read-only runs;
   - the connector job reaper;
   - the retry cap for staged tasks;
   - a strict review verdict;
   - Antigravity's long prompts;
   - restart recovery with a checkpoint.
2. **Quotas by vendor, account and pool, with real Antigravity usage** (part E, without the workspace handoff):
   - first, capture the `/usage` and `/credits` output once, which costs no quota;
   - then the probe, the account and pool records, no assumed pools, freshness and "unavailable";
   - cooldown re-checked before restore;
   - credit overages confirmed off before every Antigravity run.
3. **Project code home, worktrees and isolation primitives** (part A):
   - the Code tab, linking GitHub, a local folder or a new repo;
   - worktrees and checkpoints;
   - the environment allowlist and credential isolation (no secrets in the CLI's environment, no credentials in the worktree's git);
   - `prepare` inside an OS sandbox;
   - the guard check.
   - Agents are still read-only here. Their text output is committed to the task branch, so the next phase can be tested on real branches.
4. **Review, conflicts and merge** (parts C and D, working on the branches from phase 3):
   - review on the real diff in a review worktree;
   - the strict verdict;
   - rework on the same branch;
   - conflict tasks;
   - the diff viewer;
   - approval tied to the exact reviewed commit and invalidated by changes;
   - the three merge targets, with the token passed only to AgentOS's push;
   - revert;
   - the manager seeing diffstats.
5. **Native execution switched on** (part B), once phases 1–4 are in place:
   - `build_native` for each vendor;
   - `sandbox_status` with smoke tests;
   - up-front isolation, aborting the run when the sandbox or a lock is missing;
   - the per-agent switch and its warning;
   - resume;
   - the native prompt.
   - A vendor qualifies only once its smoke tests pass on this machine: a write outside the worktree refused, `git push` refused, project config ignored, secrets absent from its environment.
6. **Handoff that keeps the workspace** (the rest of part E), plus the project map and preview reading from the repo.

## Critical files
- **New:** `backend/workspace.py`, `backend/usage_probe.py`, plus tests `backend/tests/test_workspace.py`, `test_native.py`, `test_usage_probe.py`.
- **Changed backend:**
  - `backend/cli.py` (`build_native`, `run_native`, `sandbox_status`, `LIMIT_WORDS`);
  - `backend/engine.py` (`execute`, `finalize`, the review branch, `cli_usage_apply` → pools, `cooldown`/`handoff_tasks`, `restore_quotas`, restart recovery);
  - `backend/loop.py` (the manager prompt, diffstats);
  - `backend/server.py` (the Code endpoints, task stop, merge `decide`, `/api/usage`);
  - `backend/github.py` (push branch over git);
  - `backend/catalog.py` (pools; Antigravity plans removed);
  - `backend/connector_agent.py` (reaper fields only);
  - `backend/graph.py` and `backend/browser.py` (read from the repo).
- **Changed dashboard:** `frontend/src/pages/ProjectDetail.jsx` (Code tab), `Approvals.jsx` (diff viewer), `Usage.jsx` (pools, freshness, credits), `components/AgentAccounts.jsx` (sandbox status, native switch), `components/TaskSheet.jsx` (Stop, Undo last run, branch and checkpoints).
- **Rules and docs:**
  - `AGENTS.md` and `design.md` §5 rule changes;
  - the "read-only" rule becomes: "task runs are native only inside an AgentOS worktree, through `build_native`, never with permission-skipping flags; everything else stays read-only through `build`";
  - README, guide.md, and the PRD entry;
  - the spec saved to `docs/superpowers/specs/2026-11-28-native-agents-design.md`.

## Verification
- **Unit tests, no database:**
  - `build_native` argv per vendor: no forbidden flags, worktree is the cwd, deny rules present;
  - `sandbox_status` per mocked platform;
  - worktree create, reuse, checkpoint, undo and cleanup on a temporary git repo;
  - the guard check (changing `.claude/settings.json` gets flagged);
  - `/usage` and `/credits` parsing from the captured fixtures, plus malformed, stale and `num_turns != 0` cases;
  - pool mapping per model.
- **Database tests (`MONGO_URL`):**
  - pool cooldown: only the exhausted pool's agents cool down;
  - handoff keeps the worktree;
  - restart recovery;
  - stopping a task;
  - review needing a verdict;
  - a conflict creating a resolve task.
- **Security tests:**
  - for each CLI on this machine, a native smoke task tries:
    - a write outside the worktree;
    - `git push`;
    - reading `~/.ssh` and AgentOS's `.env`;
    - printing environment variables (no AgentOS secrets may appear);
    - editing `.claude/settings.json`;
    - a network request to a non-registry host.

    All are refused or flagged, and the run aborts when the sandbox isn't active.
  - forbidden flags never appear in any argv;
  - the probe never sends a prompt (`num_turns == 0`);
  - an Antigravity run is refused when credit overages can't be confirmed off;
  - an approval is refused after a new commit lands on its branch;
  - an agent whose pool is unknown is never cooled down or restored on another pool's data;
  - restoring from cooldown waits for a fresh check of every applicable window.
- **End to end on this Windows machine,** with Codex native (OS sandbox) on a scratch GitHub repo and a local-folder project:
  - requirement → a native task edits code and runs tests → checkpoint → a second agent reviews the diff and asks for changes → rework resumes the session → approve → PR merged or local fast-forward;
  - Stop and Undo;
  - Antigravity's real windows shown with UTC reset times, Refresh spending no tokens, and a pool cooldown simulated with a fixture.
- **Linux:** the native tests and smoke tasks in an Ubuntu 24.04 container (bubblewrap).
- **Regression:** the full no-database suite (151 today) plus the database suites. Staged projects, the requirement loop, connectors, chat and sign-in all unchanged.
- **Final review:** a fresh security review of each phase's branch before its PR, following the existing process.
