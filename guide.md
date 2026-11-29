# Agent Company (AgentOS): setup and user guide

This guide gets the app running on your own computer and walks you through every feature in the order you would use it. Commands are for Windows PowerShell; on macOS and Linux use `source .venv/bin/activate` where the guide says `.venv\Scripts\activate`, and forward slashes in paths.

**In a hurry?** Install and sign in to one coding agent, run the one-line installer from section 2, then go to section 4.

| Section | What it covers |
|---|---|
| 1 | What you need installed |
| 2 | Installing (one line on Windows or Linux) |
| 3 | Starting, stopping, updating, and opening it from other devices (a VPS) |
| 4 | First run: the wizard |
| 5 | Using every feature |
| 6 | A ten-minute test |
| 7 | Things worth knowing |
| 8 | Troubleshooting |
| 9 | Automated tests |

---

## 1. What you need

Only **one coding agent, installed and signed in**: your CEO thinks with it. The installer takes care of everything else (Python, Node.js, Git and the database).

You can also sign in after installing: the dashboard's **Usage → Agent accounts** has a **Sign in** button per agent, which works from any device, also when AgentOS runs on a VPS. The installer offers it too.

| Agent | Command to check | Sign in |
|---|---|---|
| Claude Code | `claude --version` | run `claude` once |
| Codex | `codex --version` | run `codex` once |
| GitHub Copilot CLI | `copilot --version` | `copilot login` |
| Google Antigravity | `agy --version` | run `agy` once (over SSH it prints a sign-in link) |
| Cursor | `cursor-agent --version` | `cursor-agent login` |

On Windows, Cursor's CLI does not start while **Smart App Control** is on.

**Google's agent on Linux** (for example a VPS) is the Antigravity CLI: `curl -fsSL https://antigravity.google/cli/install.sh | bash`, then run `agy` once to sign in with your Google account. Gemini CLI no longer accepts personal Google plans such as Google AI Pro, so AgentOS does not offer it.

Supported systems: Windows 10 and 11, and Linux with apt, dnf or pacman. Tested on Windows 11, Ubuntu 24.04 and Rocky Linux 9. On Arch and other systems without an official MongoDB build, start MongoDB yourself or use Docker (see Troubleshooting).

---

## 2. Install

### 2.1 One line

**Windows**: open PowerShell (Start menu → type "PowerShell") and paste:
```powershell
irm https://raw.githubusercontent.com/Shaf2665/agent-company/main/scripts/bootstrap.ps1 | iex
```

**Linux**: open a terminal and paste:
```bash
curl -fsSL https://raw.githubusercontent.com/Shaf2665/agent-company/main/scripts/bootstrap.sh | bash
```

If you already have a copy of the repository, run `install.cmd` (Windows) or `./install.sh` (Linux) inside it instead.

### 2.2 What happens

1. **Missing programs.** It lists what is missing (Python, Node.js, Git) and asks once. It installs them with winget on Windows, or with apt, dnf or pacman on Linux. Windows may ask for permission; Linux asks for your password.
2. **The code** is downloaded into `~/agent-company` (`C:\Users\<you>\agent-company` on Windows). Set `AGENTOS_DIR` first to choose another folder.
3. **The backend packages** are installed and **the dashboard is built**. This takes a few minutes the first time.
4. **MongoDB** is downloaded into `~/.agentos/mongodb`: about 30 MB on Windows and 100 MB on Linux. No Docker is needed.
5. **Questions:**
   - "Add AgentOS to the Start menu and the desktop?" Press Enter for yes.
   - "Start AgentOS automatically when you log in?" Press Enter for no.
   - "Start AgentOS now?" Press Enter for yes.
6. **Your browser opens** at <http://localhost:8001>. You can close the installer window: AgentOS keeps running in the background.

It is safe to run again. It never overwrites `backend\.env`, and it skips anything already done, so a second run takes seconds.

**Built-in Emergent models** (optional): put `EMERGENT_LLM_KEY=...` in `backend\.env`, then run `agentos install --with-emergent`.

### 2.3 Settings file

The installer creates `backend\.env`:

```env
MONGO_URL="mongodb://localhost:27017"
DB_NAME="agentos"
CORS_ORIGINS="*"
```

Optional lines:

| Line | Effect |
|---|---|
| `EMERGENT_LLM_KEY=...` | Turns on the built-in Emergent models (with `--with-emergent`) and cloud file storage. Without it, agents run on your coding-agent subscriptions and files are kept in `~/.agentos/files`. |
| `GITHUB_TOKEN=...` | Lets agents open pull requests, which you merge from Approvals. |
| `AGENTOS_CLI_TIMEOUT=600` | Seconds before a slow coding-agent call is stopped. |

After changing this file, restart AgentOS (`agentos stop`, then `agentos start`).

### 2.4 By hand

To do every step yourself, see `README.md` section 3.

---

## 3. Starting and stopping

Use the **AgentOS shortcut** on the desktop or in the Start menu (the applications menu on Linux). It starts AgentOS in the background and opens your browser. If AgentOS is already running, it just opens the browser.

Or use the `agentos` command in the project folder (`~/agent-company`, which is `C:\Users\<you>\agent-company` on Windows, unless you chose another):

```powershell
cd ~/agent-company
.\agentos status        # Windows PowerShell (in Command Prompt: agentos status)
./agentos status        # Linux
```

| Command | What it does |
|---|---|
| `agentos start` | Start and open the dashboard. The window stays open; `Ctrl+C` stops it. |
| `agentos start --background` | Start without a window |
| `agentos stop` | Stop AgentOS and its database |
| `agentos status` | Is it running, is start-on-login on, which coding agents were found, where the logs are |
| `agentos update` | Download the latest version, reinstall and rebuild only what changed, restart if it was running |
| `agentos autostart on` / `off` | Start AgentOS when you log in (Windows Startup folder; a systemd user service on Linux) |
| `agentos remote on` / `off` | Open AgentOS to your other devices with HTTPS and a password, or close it again (below) |
| `agentos password` | Set or change the owner's password; every browser is signed out |

AgentOS always runs at <http://localhost:8001>. Logs are in `~/.agentos/logs/`.

### Updating

Run `agentos update`. It downloads the latest version, reinstalls only what changed, rebuilds the dashboard if needed, and restarts AgentOS if it was running in the background. Your company, projects and memory are kept.

### Uninstalling

1. `agentos autostart off`, then `agentos stop`.
2. Delete the AgentOS shortcuts (desktop and Start menu on Windows; `~/.local/share/applications/agentos.desktop` on Linux).
3. Delete the project folder (`~/agent-company`) and `~/.agentos`. The second one holds the database, so this deletes your company's data.

Python, Node.js and Git stay installed; remove them with winget or your package manager if you no longer need them.

### Opening AgentOS from other devices (a VPS)

Run AgentOS on a server that is always on, and open it from your laptop or phone. You are the only user; other devices sign in with your password.

1. **Install AgentOS on the server** with the Linux one-liner from section 2. When it asks "Will you open AgentOS from other devices?", answer **y**. On a machine where it is already installed, run `./agentos remote on`.
2. **Say how it will be reached:**
   - **Your domain** (for example `agents.example.com`). First add a DNS **A record** pointing the domain at the server's IP.
   - **The server's public IP** (for example `203.0.113.5`). AgentOS uses the free name `203-0-113-5.sslip.io`, so you still get HTTPS without a domain.
   - **`tailscale`**: install [Tailscale](https://tailscale.com/download) on the server and on your devices, and run `tailscale up` on the server first. AgentOS is then reachable only from your own devices.
   - **`proxy`**: if you already run nginx or Cloudflare, point it at `http://127.0.0.1:8001` and serve it over HTTPS. AgentOS only adds the password.
3. **Choose a password** (at least 10 characters). It is asked twice.
4. **Allow what it asks for.** On Linux it asks for `sudo` once each to:
   - let its HTTPS program (Caddy) use ports 80 and 443;
   - open those ports in `ufw`;
   - keep AgentOS running after a reboot without anyone logging in.

   For a domain or IP, also allow ports **80 and 443** in your VPS provider's firewall (their web console).
5. **Open the address it prints** (for example `https://agents.example.com`) and sign in. The first visit can take a minute while the free certificate is issued.

Afterwards:
- `agentos status` shows the address.
- `agentos password` changes the password and signs out every browser.
- **Settings → Sign out** signs out the browser you are using.
- `agentos remote off` closes remote access again and offers to remove the password.

**Setting up a server without questions** (scripts, cloud-init):

```bash
curl -fsSL https://raw.githubusercontent.com/Shaf2665/agent-company/main/scripts/bootstrap.sh | AGENTOS_PASSWORD='a long password' bash -s -- --yes --remote agents.example.com
```

**Good to know:**
- On a **Windows** server, AgentOS starts when someone logs in. Turn on automatic sign-in if it must come back after a reboot by itself.
- The coding agents must be installed and signed in **on the server**. Install them over SSH, then sign in from the dashboard: **Usage → Agent accounts → Sign in** runs each agent's own sign-in on the server and shows it in your browser. For your Google plan that is Antigravity (`curl -fsSL https://antigravity.google/cli/install.sh | bash`, then `agy`).
- **Connector machines** reach the server at its new address. With Tailscale they must join the same tailnet.
- In the **Agent Browser**, a page can either run its scripts or be inspected, one at a time. This is so a page you open can never act with your sign-in.

The first time memory is used, the backend downloads a small search model (about 100 MB), so it needs internet once.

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
| **Git** tab | The project's **Code home** (below), plus GitHub branches, commits and the pull-request switch. |
| **Autopilot** switch | Off pauses everything on this project. |

**Code home: give the project its own repository.** Open the project's **Git** tab, choose where the code comes from, and press **Set up**:

- **GitHub repository:** its address, such as `https://github.com/you/site`. A private repository needs `GITHUB_TOKEN` in `backend/.env`; the token is used only for the download and never written into the repository.
- **Folder on this machine:** the path of a git repository you already have. AgentOS works on its own copy, so your folder isn't touched.
- **New repository from the project's files:** starts one from the project drive.

To use another source later, press **Reset** on the card. It removes only AgentOS's copy and its task branches; your original is untouched. After that, each task gets its own branch, and every agent run is saved on it as a checkpoint. In the task, **Undo last run** removes the latest checkpoint. A red note lists protected files the run changed (agent settings, git hooks, CI): check them before merging. Nothing reaches your original repository until you approve the merge.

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
| **Live from CLI** | Real numbers from the coding agent: each limit window, percent used, and when it resets. Claude Code and Codex report them after every run. Antigravity's are read from its own usage answer, one card per model pool (Gemini models; Claude and GPT models), without spending a request. |
| **Counted** | Copilot requests the app has used, against the plan you picked. |
| **Estimate** | Tokens the app has used on Cursor, against an estimated limit. An estimate never pauses an agent. |

When a pool reaches its limit, only the agents on that pool rest; their work goes to a teammate. They come back only after a fresh check shows every window in their pool has quota left. Each card names the signed-in account when the CLI reports it. Old numbers are marked "as of", and numbers that can't be read are marked "unavailable" rather than guessed. Antigravity's AI credits appear on their own line: AgentOS turns credit overages off for its runs and never spends them. **Refresh** reads Antigravity's numbers for free. For the others it sends one small request.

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
  | Company, agents, projects, tasks, chat, memory | The MongoDB database in `~/.agentos/mongodb/data` (or the database you pointed `MONGO_URL` at) |
  | Project files, the memory search model, project maps | `~/.agentos/files` (on Windows: `C:\Users\<you>\.agentos\files`) |
  | The folder coding agents run in | `~/.agentos/workspace` |
  | Your settings | `backend\.env` |
  | MongoDB program, logs, process files | `~/.agentos/mongodb`, `~/.agentos/logs`, `~/.agentos/run` |

  Deleting `~/.agentos/mongodb/data` deletes the database. To move the data folders, set `AGENTOS_DATA_DIR` and `AGENTOS_WORKDIR` in `backend\.env`.
- **More detail.** `README.md` lists every feature and setting, including pull requests, custom API providers and running agents on another machine. `design.md` explains how the app is built.

---

## 8. Troubleshooting

| Problem | Fix |
|---|---|
| The wizard says an agent is "Not found on this machine" | Install it, then `agentos stop` and `agentos start`, and press **Re-check**. |
| **Test connection** fails | Read the message shown: it is the coding agent's own error. Usually you are not signed in (press **Sign in** next to the agent), or the model is not on your plan. |
| Codex sign-in fails with a device code error | Switch on "device code login" in ChatGPT's security settings, then sign in again. |
| The CEO takes very long to answer | Each answer is a full coding-agent run (10 to 60 seconds). Pick a faster model on the CEO's card in AI Team. |
| A requirement stays "In progress" with no movement | Check the project's **Autopilot** switch is on, and that nobody on the team is resting (AI Team). The requirement card shows a note when it is waiting for something. |
| Nothing happens after Confirm | The project manager may be resting; the CEO stands in. If both are, work resumes when a limit resets. |
| "Search is keyword-only" in Memory | The search model could not be downloaded. Connect to the internet and restart the backend. |
| The installer says winget is not available | Install "App Installer" from the Microsoft Store, or install Python, Node.js and Git yourself, then run it again. |
| The installer says "Close this window, open a new one" | Windows installed Python but this window cannot see it yet. Do as it says and run the one-liner again. |
| "MongoDB could not be set up automatically" | Your Linux has no official MongoDB build (for example Arch). Start MongoDB yourself on port 27017, or install Docker and run `agentos install --docker`. |
| MongoDB does not start on Windows | The installer runs Microsoft's Visual C++ runtime installer when needed. Allow it when Windows asks, then `agentos start`. Details: `~/.agentos/logs/mongod.log`. |
| "Port 8001 is used by another program" | Close that program, or stop an older copy with `agentos stop`. |
| `agentos start` says AgentOS is not installed | Run `agentos install` once first. |
| The shortcut does nothing | Run `agentos start` in the project folder to see the message, and check `~/.agentos/logs/backend.log`. |
| The backend does not start: `KeyError: 'MONGO_URL'` | `backend\.env` is missing. Run `agentos install` to create it. |
| `pip install -r requirements.txt` fails | Use `requirements-local.txt` (README section 3). |
| The dashboard shows a blank page or network errors | `frontend\.env` is missing, or the backend is not running on port 8001. |
| Port already in use | Another copy is still running. Close the old terminal, or stop the process using the port. |
| Remote access: a certificate error, or the address does not load | The domain must point at this server, and ports 80 and 443 must be open, also in your VPS provider's firewall. Details: `~/.agentos/logs/caddy.log`. |
| Forgot the remote password | Run `agentos password` on the server. |
| After signing in you are back on the sign-in page | Open the `https://` address that `agentos status` shows: the sign-in only works over HTTPS. |
| Tailscale: "serve" fails or mentions HTTPS | Enable HTTPS for your tailnet with the link Tailscale prints, then run `agentos remote on` again. |
| The server rebooted and AgentOS did not come back (Linux) | Run `sudo loginctl enable-linger $USER` once, then `agentos autostart on`. |

---

## 9. Running the automated tests (optional)

```powershell
cd backend
.venv\Scripts\activate

# no database or server needed
python -m pytest tests/test_install.py tests/test_auth.py tests/test_cli.py tests/test_graph.py tests/test_storage_local.py tests/test_signin.py tests/test_verdict.py tests/test_usage_probe.py tests/test_workspace.py -n 0

# needs MongoDB running
$env:MONGO_URL = "mongodb://localhost:27017"
python -m pytest tests/test_memory.py tests/test_memory_engine.py tests/test_loop.py tests/test_cli_usage.py tests/test_groundwork.py tests/test_pools.py tests/test_code_home.py -n 0

# needs the backend running; these RESET the workspace and spend a few small Codex requests
$env:REACT_APP_BACKEND_URL = "http://localhost:8001"
$env:AGENTOS_ALLOW_RESET = "1"
python -m pytest tests/test_cli_api.py tests/test_memory_api.py tests/test_loop_api.py -n 0
```

Do not run the last group against a workspace you want to keep.
