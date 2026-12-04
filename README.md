# AgentOS — your AI software company

AgentOS (working name: Agent Company) is a dashboard for running a team of AI coding agents like a real software company. You are the owner. You talk to one agent, your **CEO**. It turns what you ask for into requirements and hands each one to a project's manager, who assigns the project's team, reads back their results and assigns again until the work is done. You approve once, at the end.

Agents run on the coding-agent subscriptions you already have (Claude Code, Codex, GitHub Copilot CLI, Google Antigravity, Cursor), so no API key is required. Custom API providers, the built-in Emergent models and remote machines through a connector are also supported.

- **New here?** [`guide.md`](./guide.md) is the step-by-step setup and user guide.
- **Working on the code?** [`design.md`](./design.md) describes the architecture, the design system and how to extend it.

---

## Quick start

You need at least one coding agent installed and signed in (Claude Code, Codex, GitHub Copilot CLI, Google Antigravity or Cursor). The installer takes care of everything else.

**Windows** (PowerShell):
```powershell
irm https://raw.githubusercontent.com/Shaf2665/agent-company/main/scripts/bootstrap.ps1 | iex
```

**Linux** (tested on Ubuntu 24.04 and Rocky Linux 9; other apt, dnf and pacman systems should work):
```bash
curl -fsSL https://raw.githubusercontent.com/Shaf2665/agent-company/main/scripts/bootstrap.sh | bash
```

Already cloned the repository? Run `install.cmd` (Windows) or `./install.sh` (Linux) in it.

The installer:
1. installs Python, Node.js and Git if they are missing, after asking once;
2. downloads the code into `~/agent-company`;
3. installs the backend packages and builds the dashboard;
4. downloads MongoDB (no Docker needed);
5. offers a desktop shortcut and start on login;
6. starts AgentOS at <http://localhost:8001>.

Day to day, use the **AgentOS shortcut**, or the `agentos` command in the project folder (`~/agent-company` unless you chose another). Type it as `.\agentos start` in Windows PowerShell, `agentos start` in Command Prompt, and `./agentos start` on Linux.

| Command | What it does |
|---|---|
| `agentos start` | Start and open the dashboard; add `--background` to run without a window |
| `agentos stop` | Stop it |
| `agentos status` | What is running, and which coding agents were found |
| `agentos update` | Get the latest version; reinstall and rebuild only what changed |
| `agentos autostart on` / `off` | Start AgentOS when you log in |
| `agentos remote on` / `off` | Open AgentOS to your other devices with HTTPS and a password, or close it again ([below](#run-it-on-a-vps-open-it-from-anywhere)) |
| `agentos password` | Set or change the owner's password (signs out every browser) |
| `agentos install` | Run the setup again (safe to repeat) |

**Uninstall:** run `agentos autostart off` and `agentos stop`, delete the AgentOS shortcuts, then delete the project folder and `~/.agentos` (which holds the database).

Used AgentOS before with Docker? Your data is in the `agentos-mongo` container: start Docker and add `--docker` to keep using it.

### Run it on a VPS (open it from anywhere)

AgentOS can run on a server that is always on, and you open the dashboard from your laptop or phone. Turn it on during install, or later:

```bash
./agentos remote on
```

It asks where AgentOS will be reached and sets a password. Other devices must sign in with that password; on the server itself nothing else changes. Choose one:

| You type | What you get |
|---|---|
| a domain, e.g. `agents.example.com` | HTTPS with a free certificate that renews itself (AgentOS downloads [Caddy](https://caddyserver.com) to do this). Point the domain's DNS A record at the server first. |
| the server's public IP, e.g. `203.0.113.5` | The same, using the free name `203-0-113-5.sslip.io`, so you get real HTTPS without buying a domain |
| `tailscale` | Reachable only from your own devices on your [Tailscale](https://tailscale.com) network, with HTTPS from Tailscale. Nothing is opened to the internet |
| `proxy` | You already run nginx, Cloudflare or similar: AgentOS adds the password and you point your proxy at `http://127.0.0.1:8001` (serve it over HTTPS) |

For a domain or IP, also allow ports 80 and 443 in your VPS provider's firewall. On Linux the installer asks once for `sudo` to let Caddy use those ports, to open them in `ufw`, and to start AgentOS after a reboot without anyone logging in.

**Unattended setup** (cloud-init, scripts): `AGENTOS_PASSWORD='a long password' ./agentos install --yes --remote agents.example.com`. Without a password it refuses to turn remote access on.

`agentos password` changes the password and signs out every browser. `agentos remote off` closes remote access again and offers to remove the password.

---

## Features at a glance
| Area | What you get |
|---|---|
| **CEO chat** | Talk to your CEO like a chat assistant. Say what you need: it asks what is unclear, writes the requirement back for you to confirm, and hands it to the right project's manager. If no project fits, it proposes a new one for your approval. Nothing starts before you confirm. |
| **Requirement loop** | Each project has a project manager and a team. The manager breaks a requirement into up to five tasks, reads the team's one-line summaries when a round finishes, and assigns again or declares it done. Five rounds at most, one requirement at a time per project, one owner approval at the end. |
| **Onboarding** | A three-step wizard: company name, your CEO (name, coding agent, model, with a live connection test), and an optional first project. |
| **Subscription CLIs** | Agents run through the coding agent installed on this machine, in a read-only mode, on your own subscription. Supported: Claude Code, Codex, GitHub Copilot CLI, Google Antigravity (`agy`), Cursor. |
| **Agent accounts** | Usage → Agent accounts shows which coding agents are signed in. **Sign in** opens a terminal in the dashboard that runs the agent's own sign-in on the AgentOS machine, so you can sign in from any device, also on a VPS. |
| **Usage & limits** | Claude Code and Codex report their real limit windows and reset times. Antigravity's real 5-hour and weekly windows are read per model pool (Gemini, and Claude + GPT) from its own usage answer, without spending a request; AI credits are shown separately and never spent. Copilot requests are counted against your plan. Cursor shows an estimate. Quotas are tracked per vendor, signed-in account and pool: only the agents on a pool that ran out pause, and they come back only after a fresh check shows quota left. An agent that reaches a real limit rests until it resets and its work moves to a teammate. |
| **Memory** | No limit, searchable by meaning and keyword. Each agent gets the pinned memories plus the ones most relevant to its task, leaves a one-line record of every finished task, and can recall older work from any project. |
| **About me** | Paste what ChatGPT or Claude remembers about you. Only your CEO sees it. |
| **Project map** | Every project gets a knowledge graph of its code and documents (built with Graphify), rebuilt automatically when files change, at no model cost. Agents get the map plus the files their task needs. |
| **Orchestrator** | Assigns tasks within a project's team by role, model strength, remaining quota and workload. Runs up to 3 tasks in parallel and peer-reviews every coding task when the team has more than one member. |
| **Approvals** | Finished requirements, new-project proposals, pull requests and questions agents escalate, in one inbox and on cards in the CEO chat. |
| **Shared Brain** | Company-wide or per-project memory, skills, plugins and MCP servers. It imports from and pushes to each CLI's own config, with live sync, a preview before each push and undo. Only pinned memories are pushed. |
| **Team Chat** | Channels, project rooms and direct messages with every agent. |
| **Files** | A shared project drive with versions and change history. Stored on this machine in `~/.agentos/files`, or in Emergent Object Storage when an Emergent key is set. |
| **Code home** | A project can have its own git repository: cloned from GitHub, cloned from a folder on this machine, or started from the project's files. Every task works on its own branch, every agent run is a checkpoint you can undo, and changes to agent settings, git hooks or CI are flagged. |
| **Git** | Shows repo branches and commits. Approved coding tasks get their own branch and pull request, which you merge from Approvals. Needs a GitHub token. |
| **Agent Browser** | Live preview of a site with a DevTools-style inspector and "Send to agent". |
| **Providers** | Bring your own keys: OpenRouter, Groq, Google AI Studio, Mistral, DeepSeek, Together, OpenAI, Ollama or any OpenAI-compatible API. |
| **Connectors** | Run coding-agent CLIs on another laptop or a VM through a single-file Python connector. Agents on a connector can edit files there. |
| **Staged projects** | The original flow, with SDLC (10 stages) or ADLC (8 stages) and an approval at every stage. Used when a project is created through the API without `mode`; such a project can be switched to the requirement loop from its page. |

---

## 1. Requirements
The installer installs or downloads all of these except the coding agent.
- **Python 3.11+** and **Node.js 18+** (Node is only used to build the dashboard during installation and updates)
- **Git**, to download and update the code
- **MongoDB**: the installer downloads the official server into `~/.agentos/mongodb` and starts it on port 27017. A MongoDB already running on that port is used instead, and `--docker` runs it in Docker.
- At least one **coding agent installed and signed in** on the machine that runs the backend: Claude Code (`claude`), Codex (`codex`), GitHub Copilot CLI (`copilot`), Google Antigravity (`agy`) or Cursor (`cursor-agent`). Your CEO runs on it. On Linux, install Antigravity with `curl -fsSL https://antigravity.google/cli/install.sh | bash` and run `agy` once to sign in (over SSH it prints a sign-in link). Gemini CLI no longer works with personal Google plans (Google moved Google AI Pro and Ultra to Antigravity in June 2026), so use Antigravity for your Google subscription.
- Optional: the **built-in Emergent models**: add `EMERGENT_LLM_KEY` to `backend/.env` and run `agentos install --with-emergent`
- Optional: a **GitHub token** for pull requests and merging

## 2. Configuration

The installer creates `backend/.env`:

`backend/.env`
```env
MONGO_URL="mongodb://localhost:27017"
DB_NAME="agentos"
CORS_ORIGINS="*"
EMERGENT_LLM_KEY=sk-emergent-...   # optional: built-in models and cloud file storage
GITHUB_TOKEN=ghp_...               # optional: pull requests and merge approvals
```

| Optional backend setting | Effect |
|---|---|
| `AGENTOS_CLI_TIMEOUT` | Seconds before a coding-agent call is stopped (default 600) |
| `AGENTOS_WORKDIR` | Folder the coding agents run in (default `~/.agentos/workspace`) |
| `AGENTOS_DATA_DIR` | Where files, the memory search model and project maps are kept (default `~/.agentos/files`) |
| `AGENTOS_HOME` | Where the installer keeps MongoDB, logs and process files (default `~/.agentos`) |
| `NOTIFY_SMTP_HOST`, `NOTIFY_TO` | Turn on email for approvals that need you (escalations, merges, finished requirements, project proposals). `NOTIFY_TO` takes one or more addresses, comma-separated |
| `NOTIFY_SMTP_PORT`, `NOTIFY_SMTP_USER`, `NOTIFY_SMTP_PASSWORD`, `NOTIFY_FROM` | The mail account (port 587 by default) |
| `NOTIFY_SMTP_SECURITY` | `starttls` (default), `ssl` or `none` |
| `NOTIFY_APP_URL` | Your AgentOS address, added to the mail as a link to Approvals |

> Settings are read from these files only; nothing is hardcoded. For GitHub, a **fine-grained token** limited to your repos with *Contents* and *Pull requests* set to read & write is enough.

## 3. Install and run by hand

What the installer does, step by step, for people who want to see or change it:

```bash
# Database: any MongoDB on port 27017, for example
docker run -d --name agentos-mongo -p 27017:27017 mongo:7

# Backend
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-local.txt
# optional, built-in Emergent models:
# pip install -r requirements-emergent.txt --extra-index-url https://d33sy5i8bnduwe.cloudfront.net/simple/

# Dashboard, built once and served by the backend
cd ../frontend
corepack yarn install
REACT_APP_SAME_ORIGIN=true corepack yarn build     # PowerShell: $env:REACT_APP_SAME_ORIGIN="true"; corepack yarn build

# Run: one program on one port
cd ../backend
uvicorn server:app --port 8001                     # open http://localhost:8001
```

- **Dependencies:** use `requirements-local.txt`. `requirements.txt` is the full freeze of the Emergent cloud image and does not resolve on a normal machine.
- **Routes:** every backend route lives under `/api` (for example `http://localhost:8001/api/workspace`). When `frontend/build` exists, the backend serves the dashboard on the same port, so the Agent Browser inspector works without extra setup.
- **Editing the dashboard:** `agentos start --dev` runs the backend plus the dashboard's development server with live reload at <http://localhost:3000>.
- **First use of memory:** the backend downloads a small search model (about 100 MB).

## 4. First run
1. The **onboarding wizard** asks for a company name, then for your **CEO**: a name, one of the coding agents found on this machine, and a model. **Test connection** sends one small message to confirm the agent is signed in and shows its current usage limits.
2. Describe your first project and click **Launch company**, or choose **Skip for now**. A described project becomes the first requirement and work starts at once.
3. Open **CEO** to talk to your CEO and give it requirements. Confirm the card it shows to start the work.
4. Hire more agents in **AI Team** (runtime "Subscription CLI on this machine"), then add them to a project's team on the project page. While a project's team is one agent, tasks finish without peer review.
5. Approve finished requirements in the CEO chat or in **Approvals**.

Agents on a subscription CLI answer with text and never change files on your disk. What they write is saved to the project's file drive.

[`guide.md`](./guide.md) walks through every screen and includes a ten-minute test.

## 5. Agents on another machine (optional)
1. On that machine, install the CLIs you use and sign in once: `claude`, `codex`, `copilot`, `cursor-agent`, `agy`, `opencode`, `aider`, `hermes`, `openclaw`.
2. In **Connectors**, create a connector, download `agentos_connector.py` and run the command shown:
   ```bash
   python3 agentos_connector.py --server https://YOUR-AGENTOS-URL --token aos_xxx --workdir ~/code/my-repo
   ```
   It only needs Python 3.11 (`pip install pyyaml` is optional and helps merge MCP servers into Hermes's config).
3. In **AI Team → Edit**, set an agent to run as **"Real CLI on <machine>"**.

Connector options:
| Flag | Effect |
|---|---|
| `--no-sync-back` | Don't upload files the agent changed back to the project drive |
| `--no-import` | Don't import local CLI memory, skills, plugins and MCP servers on start |
| `--no-watch` | Turn off live sync (watching local agent configs for changes) |
| `--auto-sync` | Import and push the Shared Brain every 15 minutes |
| `--timeout 1800` | Maximum time per job in seconds |
| `AGENTOS_CMD_<VENDOR>` env | Override a CLI command, e.g. `AGENTOS_CMD_HERMES='hermes chat -q {prompt}'` |
| `AGENTOS_MODELS_<VENDOR>` env | Comma-separated model list reported to the dashboard |

Shared Brain pushes write into each CLI's native config inside marked `agentos` blocks. The first change to each file creates a `.agentos.bak` backup, and every push creates a restore point in `~/.agentos/snapshots` (use **Undo last push** in Shared Brain). Personal "About me" facts are never sent to a connector.

## 6. Using the Agent Browser
- Open **Agent Browser**, then type a public URL or click a page your agents built (HTML files in the project drive).
- With **Inspect** on, hover and click elements to see their selector, HTML and computed styles. Edit values or write CSS to see changes live, and switch between desktop, tablet and mobile widths.
- Click **Send to agent** to create a precise UI task with your edits.
- **Screenshot** shows the desktop (1280×800) and mobile (390×844) renders. Screenshots need the optional `playwright` package (`pip install playwright`, then `python -m playwright install chromium`) and are attached only for agents on the built-in models or a custom provider.
- **Set as project preview** makes that URL visible to agents in every task.
- External sites open with scripts **off** for safety. Turn on **Run scripts** for single-page apps you trust.
- `localhost` can't be reached from the server, so expose a local dev server with a tunnel (`ngrok http 3000`, `cloudflared tunnel`).

## 7. Project structure
```
install.py   setup and the agentos command (install, start, stop, status, update, autostart, remote, password)
agentos, agentos.cmd, install.sh, install.cmd   short launchers for it
scripts/bootstrap.sh, scripts/bootstrap.ps1     one-line installers (install Python, Node.js and Git when missing)
guide.md     setup and user guide
design.md    architecture, design system and how to extend
backend/
  server.py           API: workspace, onboarding, agents, projects, tasks, chat, approvals, requirements
  auth.py             the owner's password for remote access: sign-in cookie, guess throttling, API protection
  engine.py           orchestrator: scheduling, task runs, review, quotas and cooldown, prompts
  loop.py             requirement loop: owner → CEO → project manager → team
  cli.py              subscription CLIs on this machine: detection, read-only commands, usage limits
  memory.py           memory: local embeddings, meaning + keyword search
  graph.py            project map: Graphify build (graph_build.py) and what prompts get from it
  ext.py              Shared Brain, files, providers, memory and map endpoints
  storage.py          file storage (local folder or Emergent Object Storage)
  browser.py · shots.py · github.py · catalog.py · connector_agent.py
  requirements-local.txt   dependencies for your own machine (requirements-emergent.txt: optional built-in models)
  tests/              unit, database and live API tests
frontend/src/
  pages/*             one file per screen (Ceo, Onboarding, ProjectDetail, Brain, Usage, …)
  components/* · lib/{api,store}.js
memory/PRD.md         product requirements and changelog
docs/superpowers/     design documents and build plans for each feature
```

## 8. Tests

```bash
cd backend
python -m pytest tests/test_install.py tests/test_auth.py tests/test_cli.py tests/test_graph.py tests/test_storage_local.py tests/test_signin.py tests/test_verdict.py tests/test_usage_probe.py tests/test_workspace.py -n 0   # nothing else needed
MONGO_URL=mongodb://localhost:27017 python -m pytest tests/test_memory.py tests/test_memory_engine.py tests/test_loop.py tests/test_cli_usage.py tests/test_groundwork.py tests/test_pools.py tests/test_code_home.py -n 0
```

`tests/test_cli_api.py`, `test_memory_api.py` and `test_loop_api.py` run against a live backend, **reset the workspace** and spend a few small Codex requests; see [`guide.md`](./guide.md) section 9. `tests/test_agentos_api.py` is the original regression suite for the staged flow and needs an Emergent key.

## 9. Troubleshooting
| Symptom | Fix |
|---|---|
| The installer says winget is not available (Windows) | Install "App Installer" from the Microsoft Store, or install Python, Node.js and Git yourself, then run it again |
| The installer cannot use sudo (Linux) | Install Python 3.11+, Node.js 18+ and Git with your package manager, then run it again |
| "MongoDB could not be set up automatically" | Your Linux has no official MongoDB build (for example Arch). Start MongoDB yourself on port 27017, or install Docker and run `agentos install --docker` |
| MongoDB does not start on Windows | The installer runs Microsoft's Visual C++ runtime installer when needed. If that was cancelled, run `agentos start` again and allow it. Details are in `~/.agentos/logs/mongod.log` |
| "Port 8001 is used by another program" | Close that program, or stop an older copy with `agentos stop` |
| Wizard says a coding agent is "Not found on this machine" | Install it, then `agentos stop` and `agentos start`, and press **Re-check** |
| **Test connection** fails | The message shown is the coding agent's own error: usually not signed in (use **Sign in** next to it), or the model is not on your plan |
| Codex sign-in fails with a device code error | Switch on "device code login" in ChatGPT's security settings, then sign in again |
| Antigravity on Linux does not stay signed in | It keeps its session in the system keyring. On a bare server install one, for example `sudo apt install gnome-keyring` |
| "AgentOS answers only on localhost until a password is set" | You opened AgentOS by another name or address without a password. Use `http://localhost:8001`, or set up `agentos remote on` |
| Cursor CLI crashes on Windows with "Application Control policy has blocked this file" | Windows Smart App Control is blocking Cursor's unsigned module; Cursor cannot run until that is turned off |
| A requirement stays "In progress" | Check the project's **Autopilot** switch and that someone on its team is available. The requirement card shows a note when it is waiting |
| Memory search says "keyword-only" | The search model is downloaded on first use; the backend needs internet access once. Search still works by keyword meanwhile |
| "Built-in models need the Emergent extra" | Add `EMERGENT_LLM_KEY` to `backend/.env` and run `agentos install --with-emergent`, or run the agent on a subscription CLI |
| Something else went wrong | `agentos status`, then the logs in `~/.agentos/logs/` (`backend.log`, `mongod.log`) |
| `pip install -r requirements.txt` fails | Use `requirements-local.txt` (section 3) |
| Pull requests not created | Add `GITHUB_TOKEN`, set the project's GitHub URL (Project → Git), and make sure the repo has at least one commit |
| A task stays "in progress" after its machine went offline | AgentOS gives up on a connector job with no result after 35 minutes (`AGENTOS_CONNECTOR_TIMEOUT` + 5 min) and requeues the task. Press **Stop** in the task to do it now |
| Connector shows offline | Check the `--server` URL and token. The machine must reach the server over HTTPS |
| Agent Browser can't open a page | Use a public URL or a tunnel. Some sites block server fetches; try with **Run scripts** on |
| Remote access: the browser shows a certificate error, or nothing loads | The domain must point at this server (DNS A record) and ports 80 and 443 must be open, also in your VPS provider's firewall. Details are in `~/.agentos/logs/caddy.log` |
| Remote access through your own proxy: **Sign in** says AgentOS refused the connection | The proxy must pass websockets on: forward the `Upgrade` and `Connection` headers (nginx: `proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade";`) |
| "Requests from other sites are refused" without a password | Only the dashboard itself may call the API. If you serve your own front end from another address, list it in `CORS_ORIGINS` in `backend/.env` (for example `CORS_ORIGINS="http://localhost:5000"`); `*` no longer opens the API to every site |
| Antigravity usage says "unavailable" | AgentOS reads it with `agy -p /usage` every 5 minutes. Check that `agy` is signed in (Usage → Agent accounts) and that `agy -p /usage` works in a terminal (in Git Bash, prefix it with `MSYS_NO_PATHCONV=1`) |
| Forgot the password | Run `agentos password` on the server |
| Signing in keeps returning to the sign-in page | The sign-in cookie needs HTTPS. Open the `https://` address that `agentos status` shows (in `proxy` mode, serve your proxy over HTTPS) |
| Tailscale: "serve" fails or mentions HTTPS | Enable HTTPS certificates for your tailnet with the link Tailscale prints, then run `agentos remote on` again. Connector machines must join the same tailnet |

## Security notes
- AgentOS is a **single-owner workspace**, and it can start coding agents on the machine it runs on. On your own computer it has no login and listens only on `localhost`. To open it to other devices, use `agentos remote on`: it sets an owner password (stored as a scrypt hash), serves HTTPS, and refuses every API request without a valid sign-in, including requests from the server itself. Don't expose port 8001 any other way.
- With a password set, pages shown in the Agent Browser are sealed off from the dashboard: a page that runs scripts can't use your sign-in. Wrong passwords are slowed down, and `agentos password` signs out every browser.
- Agents on a subscription CLI run in a read-only mode: they cannot write files or run commands on your machine.
- Personal "About me" facts go only to a CEO that runs on this machine. They are never written into CLI config files or sent to a connector.
- Provider API keys are stored on your server and never returned by the API. MCP server credentials are synced to your own machines only.
- The browser proxy refuses private and loopback addresses, so it can't reach internal services.
