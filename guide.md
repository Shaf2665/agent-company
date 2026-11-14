# Agent Company (AgentOS): setup and user guide

This guide gets the app running on your own computer and walks you through every feature in the order you would use it. Commands are for Windows PowerShell; on macOS and Linux use `source .venv/bin/activate` where the guide says `.venv\Scripts\activate`, and forward slashes in paths.

**In a hurry?** Start Docker Desktop, run `python install.py`, answer `y`, then go to section 4.

| Section | What it covers |
|---|---|
| 1 | What you need installed |
| 2 | Setup in one step (and by hand) |
| 3 | Starting the app each time |
| 4 | First run: the wizard |
| 5 | Using every feature |
| 6 | A ten-minute test |
| 7 | Things worth knowing |
| 8 | Troubleshooting |
| 9 | Automated tests |

---

## 1. What you need

| Need | Why | Check |
|---|---|---|
| Python 3.11 or newer | Runs the backend | `python --version` |
| Node.js 18 or newer | Runs the dashboard | `node --version` |
| Docker Desktop | Runs the MongoDB database | `docker --version` |
| One coding agent, installed and signed in | Your CEO thinks with it | see below |

Supported coding agents. Install any one, then sign in once in a terminal:

| Agent | Command to check | Sign in |
|---|---|---|
| Claude Code | `claude --version` | run `claude` once |
| Codex | `codex --version` | run `codex` once |
| GitHub Copilot CLI | `copilot --version` | `copilot login` |
| Google Antigravity | `agy --version` | run `agy` once |
| Cursor | `cursor-agent --version` | `cursor-agent login` |

On Windows, Cursor's CLI does not start while **Smart App Control** is on.

---

## 2. Setup in one step

From the project folder, run:

```powershell
python install.py
```

It checks your computer, starts the database, installs the backend and dashboard packages, creates the two settings files, and then asks **"Open the dashboard now?"**. Answer `y` (or just press Enter) and it starts everything and opens your browser. Answer `n` to stop there.

| Command | What it does |
|---|---|
| `python install.py` | Set everything up, then ask whether to open the dashboard |
| `python install.py --start` | Start the app (use this every time after the first) |
| `python install.py --check` | Only report what is installed; change nothing |
| `python install.py --no-env` | Set up, but leave the two settings files to you |

- It is safe to run again: it never overwrites an existing `.env` file and only installs what is missing.
- If something is missing (for example Docker is not running), it stops and tells you what to do.
- While the app runs, keep that window open. Press `Ctrl+C` in it to stop the backend and the dashboard. The database keeps running in Docker; stop it with `docker stop agentos-mongo`.

If the script worked, skip to section 4. Sections 2.1 to 3 below are the same steps done by hand, for when you want to see or change what happens.

### 2.1 Database

```powershell
docker run -d --name agentos-mongo -p 27017:27017 mongo:7
```

On this machine the container already exists, so `docker start agentos-mongo` is enough.

### 2.2 Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-local.txt --extra-index-url https://d33sy5i8bnduwe.cloudfront.net/simple/
```

Use `requirements-local.txt`. The larger `requirements.txt` comes from the Emergent cloud image and does not install on a normal machine.

Create the file `backend\.env` with these three lines:

```env
MONGO_URL="mongodb://localhost:27017"
DB_NAME="agentos"
CORS_ORIGINS="*"
```

Optional lines:

| Line | Effect |
|---|---|
| `EMERGENT_LLM_KEY=...` | Turns on the built-in Emergent models and cloud file storage. Without it, agents run on your coding-agent subscriptions and files are kept in `~/.agentos/files`. |
| `GITHUB_TOKEN=...` | Lets agents open pull requests, which you merge from Approvals. |
| `AGENTOS_CLI_TIMEOUT=600` | Seconds before a slow coding-agent call is stopped. |

### 2.3 Dashboard

```powershell
cd frontend
corepack yarn install
```

Create the file `frontend\.env` with one line:

```env
REACT_APP_BACKEND_URL=http://localhost:8001
```

---

## 3. Start the app (every time)

The short way: start Docker Desktop, then run `python install.py --start`. The steps by hand:

1. Start Docker Desktop, then the database:
   ```powershell
   docker start agentos-mongo
   ```
2. In a **new** terminal, start the backend:
   ```powershell
   cd backend
   .venv\Scripts\activate
   uvicorn server:app --port 8001
   ```
3. In a second terminal, start the dashboard:
   ```powershell
   cd frontend
   corepack yarn start
   ```

The dashboard opens at <http://localhost:3000>. Keep both terminals open while you use it.

Open a new terminal for the backend after installing or signing in to a coding agent. An old terminal does not see newly installed programs, and the app would report the agent as "Not found on this machine".

The first time memory is used, the backend downloads a small search model (about 100 MB). It needs internet once.

---

## 4. First run: open your company

The first page is a three-step wizard.

1. **Company**: type a name.
2. **Your CEO**: give the CEO a name, pick one of the coding agents found on your machine, and pick a model. Press **Test connection**. It sends one small message to prove the agent is signed in and shows its current usage limits. Then press **Continue**.
3. **First project**: describe what you want built and press **Launch company**, or press **Skip for now**.

Choosing a model: "Default" lets the coding agent choose, which can be its most expensive model. For testing, pick a cheaper one (for Claude Code, `haiku` or `sonnet`).

---

## 5. Using the app

### 5.1 Talk to your CEO

Open **CEO**, the first item in the menu. It is a normal chat.

- Ask anything: "What is a CNAME record?", "Give me a status report".
- Ask for work: "I need a one-page website for my bakery with our opening hours."

When you ask for work, the CEO may ask a question or two, then writes the requirement back. A card appears under its message:

| Card | What to do |
|---|---|
| **Waiting for you to confirm** | Press **Confirm** to start, or **Discard**. Reply in the chat instead if you want it changed. |
| **New project proposal** | Appears when no existing project fits. Press **Approve & create** or **Decline**. |
| **In progress** | Shows the round and how many tasks are done. **Cancel** stops it. |
| **Finished, waiting for your approval** | Press **Approve**, or type what should change and press **Request changes**. |

Nothing starts until you confirm or approve.

### 5.2 How the work gets done

1. The CEO hands your confirmed requirement to the project's **project manager**.
2. The manager splits it into up to five tasks for the project's **team**.
3. The team works. Each coding task is reviewed by a teammate.
4. When the round is finished, the manager reads each task's one-line summary and either assigns another round or declares the requirement done.
5. You approve the result once, at the end.

There is a limit of five rounds per requirement and one requirement at a time per project. A second requirement waits in a queue.

### 5.3 Build your team

A new company has only the CEO, who then acts as manager and team for every project. To add people:

1. Open **AI Team** and press **Hire agent**.
2. Give a name and a role (Project Manager, Developer, QA Tester and so on).
3. Set the runtime to **Subscription CLI on this machine** and pick the coding agent and model.
4. Open the project (from **Projects**) and use the **Team** card: choose the project manager and click the members to add.

Only a project's team picks up its tasks. With one person on the team, tasks finish without peer review.

### 5.4 Projects

Open a project from **Projects**.

| Part | What it shows |
|---|---|
| **Requirements** | Every requirement with its status, rounds and result. **New** adds one directly, without going through the CEO. |
| **Team** | The project manager and members. |
| **Tasks** tab | Every task; click one to read its output and history. |
| **Deliverables** tab | What agents produced. |
| **Map** tab | The project map (see 5.7). |
| **Autopilot** switch | Off pauses everything on this project. |

### 5.5 Approvals

**Approvals** lists everything waiting for you: finished requirements, new-project proposals, pull requests and questions an agent escalated. The same actions are available on the cards in the CEO chat.

### 5.6 Memory

Open **Shared Brain**.

- **Memory** tab: everything the company knows, with no limit. Type in the search box to find something by meaning, for example "which database do we use?". Agents add facts and a one-line record of every finished task by themselves.
- **Pin** (the pin icon): pinned memories go first into every agent's instructions and are the only ones synced into your coding agents' own files.
- **About me** tab: tells your CEO who you are.
  1. Press **Copy prompt**.
  2. Paste it into ChatGPT or Claude and copy the reply.
  3. Paste the reply into the box and press **Review facts**.
  4. Remove anything you don't want kept, then press **Save**.

  Only your CEO sees these facts.

### 5.7 Project map

Every project has a **Map** tab. It is a knowledge graph of the project's code and documents, rebuilt automatically a few seconds after any file changes. Building it uses no AI model, so it costs nothing.

Agents receive this map (each file in one line, with what it defines and what it uses) plus the content of the few files that match their task. **Open graph** shows it as an interactive picture. HTML, CSS and data files are not on the map; agents still see those directly.

### 5.8 Usage and limits

**Usage & Quotas** shows each subscription under "Subscriptions on this machine".

| Label | Meaning |
|---|---|
| **Live from CLI** | Real numbers reported by Claude Code or Codex: each limit window, percent used, and when it resets. |
| **Counted** | Copilot requests the app has used, against the plan you picked. |
| **Estimate** | Tokens the app has used on Antigravity or Cursor, against an estimated limit. An estimate never pauses an agent. |

When a subscription reaches its limit, its agents rest until the limit resets and their work goes to a teammate. **Refresh** sends one small request to read the current numbers.

### 5.9 Start over

**Settings** has a reset that deletes everything in the workspace. You have to type `RESET` to confirm.

---

## 6. A ten-minute test

Do these in order. Each one names what you should see.

1. **Wizard**: finish it with Skip. *You land on the Overview page.*
2. **CEO chat**: ask "What can you do for me?". *You get a normal answer within about 30 seconds.*
3. **About me**: save two facts, then ask the CEO "What do you know about me?". *It repeats them.*
4. **New project**: tell the CEO "I need a one-page site for a bakery called Sweet Crumb, open 8am to 6pm. No questions needed." *A New project proposal card appears.*
5. **Approve** the proposal. *The project appears under Projects with a requirement In progress.*
6. **Wait** one to three minutes on the project page. *Tasks move to done and the requirement becomes Finished, waiting for your approval.*
7. **Approve** it from the CEO chat. *The card shows Done.*
8. **Follow-up**: tell the CEO "On Sweet Crumb, change the tagline to: Baked fresh at dawn." *A requirement card for the existing project appears; confirm it and it finishes in about one round.*
9. **Memory**: open Shared Brain → Memory and search "tagline". *You find a task record about the change.*
10. **Usage**: open Usage & Quotas. *Your subscription shows its limits and "updated … ago".*

---

## 7. Things worth knowing

- **Cost.** Every agent call spends your subscription. One Codex call uses roughly 24,000 tokens, and a requirement with several tasks, reviews and rounds adds up quickly. Start with small requirements and a cheap model.
- **Agents answer in text.** Agents running on this machine cannot run code, open a browser or change files on your disk. Code they write is saved to the project's file drive (the **Files** page).
- **No login.** Anyone who can reach the app can use it, and it can start coding agents on your computer. Keep it on `localhost`.
- **Older projects.** Projects created through the API without a mode use the older staged flow, with an approval at every stage. A staged project has a **Use requirement loop** button on its page; the switch cannot be undone.
- **Where your data is kept.**

  | What | Where |
  |---|---|
  | Company, agents, projects, tasks, chat, memory | The MongoDB database (the `agentos-mongo` Docker container) |
  | Project files, the memory search model, project maps | `~/.agentos/files` (on Windows: `C:\Users\<you>\.agentos\files`) |
  | The folder coding agents run in | `~/.agentos/workspace` |
  | Your settings | `backend\.env` and `frontend\.env` |

  Removing the Docker container deletes the database. To move the data folders, set `AGENTOS_DATA_DIR` and `AGENTOS_WORKDIR` in `backend\.env`.
- **More detail.** `README.md` lists every feature and setting, including pull requests, custom API providers and running agents on another machine. `design.md` explains how the app is built.

---

## 8. Troubleshooting

| Problem | Fix |
|---|---|
| The wizard says an agent is "Not found on this machine" | Install it, sign in, restart the backend from a new terminal, press **Re-check**. |
| **Test connection** fails | Read the message shown: it is the coding agent's own error. Usually you are not signed in, or the model is not on your plan. |
| The CEO takes very long to answer | Each answer is a full coding-agent run (10 to 60 seconds). Pick a faster model on the CEO's card in AI Team. |
| A requirement stays "In progress" with no movement | Check the project's **Autopilot** switch is on, and that nobody on the team is resting (AI Team). The requirement card shows a note when it is waiting for something. |
| Nothing happens after Confirm | The project manager may be resting; the CEO stands in. If both are, work resumes when a limit resets. |
| "Search is keyword-only" in Memory | The search model could not be downloaded. Connect to the internet and restart the backend. |
| `install.py` stops with "Docker is installed but not running" | Start Docker Desktop, wait until it says it is running, then run the script again. |
| `install.py --start` says the app is not installed | Run `python install.py` once first. |
| The backend does not start: `KeyError: 'MONGO_URL'` | `backend\.env` is missing or in the wrong folder. Run `python install.py` to create it. |
| `pip install -r requirements.txt` fails | Use `requirements-local.txt`, as in section 2.2. |
| The dashboard shows a blank page or network errors | `frontend\.env` is missing, or the backend is not running on port 8001. |
| Port already in use | Another copy is still running. Close the old terminal, or stop the process using the port. |

---

## 9. Running the automated tests (optional)

```powershell
cd backend
.venv\Scripts\activate

# no database or server needed
python -m pytest tests/test_cli.py tests/test_graph.py tests/test_storage_local.py -n 0

# needs MongoDB running
$env:MONGO_URL = "mongodb://localhost:27017"
python -m pytest tests/test_memory.py tests/test_memory_engine.py tests/test_loop.py tests/test_cli_usage.py -n 0

# needs the backend running; these RESET the workspace and spend a few small Codex requests
$env:REACT_APP_BACKEND_URL = "http://localhost:8001"
$env:AGENTOS_ALLOW_RESET = "1"
python -m pytest tests/test_cli_api.py tests/test_memory_api.py tests/test_loop_api.py -n 0
```

Do not run the last group against a workspace you want to keep.
