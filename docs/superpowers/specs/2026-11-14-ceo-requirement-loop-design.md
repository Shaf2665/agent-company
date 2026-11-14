# CEO → project manager → team: the requirement loop — design

Date: 2026-11-14. Status: awaiting owner approval.

## Intent

The owner talks to one agent, the CEO, in a dedicated chat. The CEO gathers a requirement, confirms it with the owner, and hands it to the project manager of the right project. The project manager breaks it into tasks for that project's team, reads the one-line summary of each finished task, and assigns again until the requirement is met. The owner is asked only at the end.

Why: today the orchestrator pushes every project through fixed stages and asks the owner at each gate. Results go to files and chat, not back to whoever planned the work, so nobody closes the loop. The owner wants to state what they need once and get a finished result. Reference: Paperclip (tickets with parent links, agents woken by assignment, delegation down an org chart, budgets). Its users' main complaints are token burn and agents handing work back and forth, so this design caps rounds and wakes agents only on events.

## Decisions made by the owner

1. A requirement that fits no existing project → the CEO **proposes** a new project (name, brief, project manager); it starts only when the owner approves it.
2. Projects have **one project manager and a named team**. An agent can be on several projects; a project manager can manage more than one. Only a project's team works on its tasks.
3. The owner approves **only at the end** of a requirement, plus pull-request merges and escalations. No stage gates.
4. The CEO hands a requirement over only **after the owner confirms** its written summary.

## Goals

- A dedicated CEO chat as the owner's main way in.
- Requirements as the unit of work: confirmed by the owner, owned by a project manager, finished with one owner approval.
- An assign → summaries back → assign again loop run by the project manager, with a hard cap on rounds.
- Per-project manager and team; the orchestrator assigns a project's tasks only within its team.
- The reporting chain is visible: owner → CEO → project managers → teams.

## Non-goals

- Removing the staged flow from projects that already use it. They keep working as today.
- Agents hiring agents. The owner still hires; the CEO may only name an existing agent as project manager.
- Timers or scheduled wake-ups. Agents wake only when something happens.
- Sub-requirements or dependencies between requirements.

## Anti-goals

- Work starting on something the owner did not confirm.
- A loop that keeps assigning rounds without end, or a manager and a team member passing the same task back and forth.
- A project whose tasks are picked up by agents outside its team.

## Approaches

**What drives a project**

- A. *Requirements replace stages for new projects* (chosen, follows decision 3). New projects have no stage gates; the lifecycle (SDLC/ADLC) becomes a checklist the project manager is told to consider when planning.
- B. *Run the loop inside each stage.* Keeps every gate; contradicts "only at the end".
- C. *Rewrite all projects to the new model.* One model, but breaks running staged projects and the regression suite for no gain.

**Who closes the loop**

- 1. *The project manager plans each round; the CEO only routes and reports* (chosen). One planner per project keeps context small, and the CEO is not woken for every round.
- 2. *The CEO plans every round for every project.* Simpler org, but the CEO's context and usage grow with every project, the failure Paperclip users describe.

## Design

### Data

- `projects`: `mode: "requirements" | "stages"` (missing = `"stages"`), `pm_id`, `team_ids: []`.
- New collection `requirements`: `{id, project_id, title, brief, status, round, max_rounds: 5, result, created_at, confirmed_at, finished_at}` with `status` one of `draft` (written by the CEO, waiting for the owner to confirm), `queued`, `active`, `review` (finished, waiting for the owner's approval), `done`, `cancelled`.
- `tasks`: `requirement_id`, `round`.
- `approvals`: new types `project_proposal` and `requirement_done`.

### The CEO chat

- A "CEO" entry at the top of the navigation opens the CEO's direct-message channel (it already exists per agent) in a focused view. If there is no CEO, the page says so and links to AI Team.
- In this chat the CEO is instructed to: ask follow-up questions until the requirement is clear; then write it back in a few lines and end with exactly one of
  - `REQUIREMENT: <title> | <project name>` followed by a `BRIEF:` paragraph, when an existing project fits, or
  - `NEW PROJECT: <name> | <project manager's name>` followed by a `BRIEF:` paragraph, when none fits.
- `REQUIREMENT:` creates a `draft` requirement and the message shows a card with **Confirm** and **Discard**. Nothing starts until the owner presses Confirm. If the owner replies with changes instead, the CEO writes a new summary and the old draft is discarded.
- `NEW PROJECT:` creates a `project_proposal` approval (also shown as a card). Approving it creates the project in `requirements` mode with that manager and a team of the manager alone, and turns the brief into the project's first requirement, already confirmed. Declining it tells the CEO.
- The CEO is given the list of projects (name, one-line description, manager) and of agents (name, role) so it can route.

### The loop

1. **Confirm** → requirement `active`, `round = 1`. The project manager is called with the brief, the project's shared context (memory search uses the brief), the team roster with roles, and the lifecycle checklist. It replies with a JSON array of 1–5 tasks `{title, description, role}`.
2. Tasks are created with `requirement_id` and `round`. The orchestrator assigns them **within the project's team** by the existing scoring (role match, quota, load). Peer review happens among team members as today; a team of one skips it.
3. When every task of the round is done, the project manager is called again with each task's `SUMMARY:` line (falling back to the first 300 characters of the output) and any review notes. It replies either
   - `DONE: <what was delivered, in a few sentences>`, or
   - a new JSON array of tasks for the next round.
4. At `round == max_rounds` the manager is told this is the last round and must reply `DONE:` with what is finished and what is not. A reply that is neither `DONE:` nor valid tasks counts as `DONE:` with the raw text, so the loop always ends.
5. `DONE:` → requirement `review`, `result` saved. The CEO is called once to report it to the owner in the CEO chat, and a `requirement_done` approval is opened.
6. The owner **approves** → `done`. The owner **requests changes** with a note → back to `active`, the manager is called with the note and plans one more round (allowed even at the cap, once per rejection).

Rules that keep the loop from stalling or running away:

- **One requirement at a time per project.** A confirmed requirement on a project that already has an active one gets status `queued` and starts when the earlier one is done or cancelled.
- **What ends a round.** A round is over when each of its tasks is `done` or `failed`. A task that errors three times becomes `failed` (new status) instead of returning to the backlog for ever; the manager sees it as failed in the summaries. A task blocked on an escalation waits for that decision, as today.
- **No eligible team member** (everyone in cooldown or disabled): the requirement waits, and Overview says which project's team is unavailable.
- **Who drives it.** The orchestrator's existing 5-second pass checks, from the database only, whether a requirement needs its manager (just confirmed, round finished, changes requested). The manager call is claimed atomically on the requirement, and a claim older than 10 minutes is retried, so a server restart mid-call cannot strand a requirement. No model is ever called on a schedule.
- **Escalations are unchanged:** the CEO decides what it can, the rest goes to the owner. The project manager is not involved.
- **Tasks from outside the loop** in a `requirements` project: a task the owner adds by hand, a `TASK:` line in a project channel, or rework after a declined pull request joins the active requirement's current round, so it is summarised like the rest. With no active requirement it is refused with a pointer to the CEO chat. In the CEO chat itself `TASK:` and `ASSIGN:` lines do nothing; only a confirmed requirement starts work. Assigning a task by hand is limited to the project's team.
- **Pull requests before the final approval.** The `requirement_done` approval opens only when every merge approval of that requirement has been decided. A declined merge with a note becomes rework inside the requirement.
- **Cancelling.** The owner can cancel a draft, queued or active requirement from its card. Tasks not yet started are dropped, running ones finish, and nothing further is planned.

Guards against the Paperclip failure modes:

- At most 5 rounds and 5 tasks per round per requirement.
- A manager may not create a task whose title repeats an earlier task of the same requirement; such a task is dropped and noted.
- The manager is woken only by: a confirmation, a finished round, a request for changes. The CEO only by: the owner's chat message, a finished requirement, an escalation. Never on a schedule.
- If the project manager is in cooldown or disabled when it must be woken, the CEO takes that turn; if the CEO is too, the requirement waits and the owner is told in the CEO chat.

### Projects, managers and teams

- Project page: a "Team" card to pick the project manager and tick team members. The manager is always part of the team.
- New projects created from the app (a CEO proposal, the Projects page, onboarding) are created in `requirements` mode. `POST /api/projects` and `POST /api/onboarding` take `mode`; when it is omitted the project is staged, so existing API callers and the regression tests keep exercising the staged flow.
- A staged project can be switched to `requirements` mode by the owner from its page (one way; a pending stage-gate approval is closed). The CEO routes requirements only to `requirements` projects; if the owner names a staged one, the CEO says it must be switched first. Default manager: the first available agent with the Project Manager role that is not the CEO, else the CEO. Default team: the manager only, with a prompt on the project page to add members.
- A project created with a description gets that description as its first requirement, already confirmed, so "Launch company" in onboarding still starts work at once. With only a CEO, the CEO is manager and team.
- `choose_agent` takes the project and considers only `team_ids` (all agents when the list is empty, which is how staged projects behave).
- Staged projects are untouched: `start_stage`, `check_stage` and stage gates run only when `mode == "stages"`.
- The reporting chart on AI Team shows owner → CEO → each project's manager → that project's team.

### Screens

- **CEO** (new, first in the navigation): the chat, with requirement and proposal cards showing status, round "2 of 5", tasks done, and the buttons that apply.
- **Project page**: Team card; a Requirements list (status, rounds, each round's tasks with their summaries, final result). The lifecycle stepper is hidden for `requirements` projects.
- **Approvals**: `project_proposal` (Approve / Decline) and `requirement_done` (Approve / Request changes with a note).
- **Overview**: recommendations mention drafts waiting for confirmation and results waiting for approval.

## Calls made by the designer (not decided by the owner)

- The project manager, not the CEO, plans every round; the CEO routes and reports.
- Round cap 5, task cap 5 per round; a rejection allows one extra round.
- One active requirement per project; three errors fail a task; the final approval waits for the requirement's pull requests.
- The API default stays `stages`; the app creates `requirements` projects; a staged project can be switched one way.
- Staged projects keep the old flow; the two flows coexist through `projects.mode`.
- Agents are hired only by the owner.
- With no project manager available, the CEO stands in.
- The lifecycle becomes a planning checklist for `requirements` projects.

## Left to the builder

- Exact prompt wording for the CEO chat, the manager's planning and round-review calls.
- Card and Team-picker layout within `design.md` section 4.
- Whether the CEO's final report is one model call or the manager's `DONE:` text posted as is when the CEO is the manager.

## Verification

- Database tests with a stubbed model: draft → confirm → round 1 → summaries → round 2 → `DONE:` → approval → done; rejection adds a round; the cap forces `DONE:`; malformed manager replies end the loop; repeated task titles are dropped; tasks never go to an agent outside the team; a proposal creates nothing until approved; staged projects behave exactly as before.
- Live: one requirement through the CEO chat with a Codex CEO, a second agent as project manager and a third as developer, from first message to the final approval, in a browser at desktop and phone widths.
- Existing tests keep passing.
