# Open items plan (2026-12-04)

Order is by value and by what can be verified on this machine (Windows, no public IP, no throwaway database assumed).

## Stage 0: Housekeeping (small, do first)
1. Verify `native-p3-workspaces` (run `tests/test_cli.py tests/test_graph.py` and the new phase 3 tests in a worktree), then open its PR into `main`.
2. Commit the `memory/PRD.md` snapshot.
3. Delete stale branches only after the owner agrees: remote `antigravity-linux`, `cli-sign-in`, `remote-access`, `native-p1-groundwork`, `native-p2-quotas`; local `feat/*` (check each is merged first).

## Stage 1: P1 `cli` agents edit real project files behind approval
Phase 3 already adds managed repos, task worktrees and task branches. Remaining:
- Read phase 3's design; list what is missing for "edits behind owner approval" (diff view, approve/reject, merge of the task branch).
- Keep `cli.build` read-only flags; edits must be applied by AgentOS from an agent's proposed patch, never by a permissive flag.
- Tests with a temp git repo; PRD entry and spec.

## Stage 2: P1 multi-user accounts
- Spec first (`docs/superpowers/specs/`): users, roles (owner/member), per-user sessions on top of `backend/auth.py`, which today has one scrypt password.
- Personal "About me" facts stay owner-only (`kind: "personal"`).
- Migration: the existing single password becomes the owner account.
- Tests in `test_auth.py`; Settings UI for inviting users.

## Stage 3: P2 features
- Email notifications for escalations (SMTP settings in `backend/.env`, off by default).
- Agent evaluation scoring trends (store review verdict per task, chart on the Agents page).
- Drag-and-drop Kanban (Board already has columns; add drag between them with the existing status API).
- Extra `cli` runtimes (Hermes, OpenClaw, OpenCode, Aider): only those with a verified read-only mode; research each first.

## Stage 4: Verification gaps
Can do here: more than one project at once, memory in other languages, Map tab in a browser, non-English memory, memory scale test.
Needs other environments (report, don't fake): public-IP certificates, Tailscale, reboot with linger, non-root sudo install, clean Windows machine, `agy` in Linux, real one-liners from GitHub.

## Rules for every stage
Follow `AGENTS.md`: `/api` routes, no `_id` in responses, `corepack yarn`, tests, `python scripts/update_graph.py`, dated PRD entry.
