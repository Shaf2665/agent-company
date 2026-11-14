# AgentOS — your AI software company

AgentOS (working name: Agent Company) is a dashboard for running a team of AI coding agents like a real software company. You are the owner. You talk to one agent, your **CEO**. It turns what you ask for into requirements and hands each one to a project's manager, who assigns the project's team, reads back their results and assigns again until the work is done. You approve once, at the end.

Agents run on the coding-agent subscriptions you already have (Claude Code, Codex, GitHub Copilot CLI, Google Antigravity, Cursor), so no API key is required. Custom API providers, the built-in Emergent models and remote machines through a connector are also supported.

- **New here?** [`guide.md`](./guide.md) is the step-by-step setup and user guide.
- **Working on the code?** [`design.md`](./design.md) describes the architecture, the design system and how to extend it.

---

## Quick start

You need Python 3.11+, Node.js 18+, Docker Desktop (running) and at least one coding agent installed and signed in.

```bash
python install.py
```

The script checks your machine, starts MongoDB in Docker, installs the backend and dashboard packages, creates the two `.env` files, and asks whether to open the dashboard.

| Command | What it does |
|---|---|
| `python install.py` | Set everything up, then ask whether to open the dashboard |
| `python install.py --start` | Start the app (every time after the first) |
| `python install.py --check` | Only report what is installed; change nothing |
| `python install.py --no-env` | Set up, but leave the two `.env` files to you |

It is safe to run again: it never overwrites an existing `.env` file. The dashboard opens at <http://localhost:3000>; press `Ctrl+C` in the script's window to stop the app.

---

## Features at a glance
| Area | What you get |
|---|---|
| **CEO chat** | Talk to your CEO like a chat assistant. Say what you need: it asks what is unclear, writes the requirement back for you to confirm, and hands it to the right project's manager. If no project fits, it proposes a new one for your approval. Nothing starts before you confirm. |
| **Requirement loop** | Each project has a project manager and a team. The manager breaks a requirement into up to five tasks, reads the team's one-line summaries when a round finishes, and assigns again or declares it done. Five rounds at most, one requirement at a time per project, one owner approval at the end. |
| **Onboarding** | A three-step wizard: company name, your CEO (name, coding agent, model, with a live connection test), and an optional first project. |
| **Subscription CLIs** | Agents run through the coding agent installed on this machine, in a read-only mode, on your own subscription. Supported: Claude Code, Codex, GitHub Copilot CLI, Google Antigravity (`agy`), Cursor. |
| **Usage & limits** | Claude Code and Codex report their real limit windows and reset times. Copilot requests are counted against your plan. Antigravity and Cursor show an estimate. An agent that reaches a real limit rests until it resets and its work moves to a teammate. |
| **Memory** | No limit, searchable by meaning and keyword. Each agent gets the pinned memories plus the ones most relevant to its task, leaves a one-line record of every finished task, and can recall older work from any project. |
| **About me** | Paste what ChatGPT or Claude remembers about you. Only your CEO sees it. |
| **Project map** | Every project gets a knowledge graph of its code and documents (built with Graphify), rebuilt automatically when files change, at no model cost. Agents get the map plus the files their task needs. |
| **Orchestrator** | Assigns tasks within a project's team by role, model strength, remaining quota and workload. Runs up to 3 tasks in parallel and peer-reviews every coding task when the team has more than one member. |
| **Approvals** | Finished requirements, new-project proposals, pull requests and questions agents escalate, in one inbox and on cards in the CEO chat. |
| **Shared Brain** | Company-wide or per-project memory, skills, plugins and MCP servers. It imports from and pushes to each CLI's own config, with live sync, a preview before each push and undo. Only pinned memories are pushed. |
| **Team Chat** | Channels, project rooms and direct messages with every agent. |
| **Files** | A shared project drive with versions and change history. Stored on this machine in `~/.agentos/files`, or in Emergent Object Storage when an Emergent key is set. |
| **Git** | Shows repo branches and commits. Approved coding tasks get their own branch and pull request, which you merge from Approvals. Needs a GitHub token. |
| **Agent Browser** | Live preview of a site with a DevTools-style inspector and "Send to agent". |
| **Providers** | Bring your own keys: OpenRouter, Groq, Google AI Studio, Mistral, DeepSeek, Together, OpenAI, Ollama or any OpenAI-compatible API. |
| **Connectors** | Run coding-agent CLIs on another laptop or a VM through a single-file Python connector. Agents on a connector can edit files there. |
| **Staged projects** | The original flow, with SDLC (10 stages) or ADLC (8 stages) and an approval at every stage. Used when a project is created through the API without `mode`; such a project can be switched to the requirement loop from its page. |

---

## 1. Requirements
- **Python 3.11+**
- **Node.js 18+** (Yarn comes through `corepack`, which ships with Node; do not use npm)
- **MongoDB 6+**: `install.py` runs it in Docker; any MongoDB reachable on port 27017 also works
- At least one **coding agent installed and signed in** on the machine that runs the backend: Claude Code (`claude`), Codex (`codex`), GitHub Copilot CLI (`copilot`), Google Antigravity (`agy`) or Cursor (`cursor-agent`). Your CEO runs on it.
- Optional: an **Emergent LLM key** for the built-in models and cloud file storage, or your own provider keys added in the app
- Optional: a **GitHub token** for pull requests and merging

## 2. Configuration

`install.py` creates both files. Their contents:

`backend/.env`
```env
MONGO_URL="mongodb://localhost:27017"
DB_NAME="agentos"
CORS_ORIGINS="*"
EMERGENT_LLM_KEY=sk-emergent-...   # optional: built-in models and cloud file storage
GITHUB_TOKEN=ghp_...               # optional: pull requests and merge approvals
```

`frontend/.env`
```env
REACT_APP_BACKEND_URL=http://localhost:8001
```

| Optional backend setting | Effect |
|---|---|
| `AGENTOS_CLI_TIMEOUT` | Seconds before a coding-agent call is stopped (default 600) |
| `AGENTOS_WORKDIR` | Folder the coding agents run in (default `~/.agentos/workspace`) |
| `AGENTOS_DATA_DIR` | Where files, the memory search model and project maps are kept (default `~/.agentos/files`) |

> Settings are read from these files only; nothing is hardcoded. For GitHub, a **fine-grained token** limited to your repos with *Contents* and *Pull requests* set to read & write is enough.

## 3. Install and run by hand

What `install.py` does, step by step:

```bash
# Database
docker run -d --name agentos-mongo -p 27017:27017 mongo:7

# Backend
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-local.txt --extra-index-url https://d33sy5i8bnduwe.cloudfront.net/simple/
uvicorn server:app --port 8001

# Dashboard (new terminal)
cd frontend
corepack yarn install
corepack yarn start            # opens http://localhost:3000
```

- Use `requirements-local.txt`. `requirements.txt` is the full freeze of the Emergent cloud image and does not resolve on a normal machine.
- Every backend route lives under `/api` (for example `http://localhost:8001/api/workspace`).
- The first time memory is used, the backend downloads a small search model (about 100 MB).
- For a production build, run `corepack yarn build` and serve `frontend/build` behind the same domain as the API, so that `/api/*` goes to the backend.

> The Agent Browser's inspector needs the dashboard and the API on the **same origin**. Locally, either serve both through a reverse proxy (for example nginx: `/` → :3000, `/api` → :8001) and set `REACT_APP_BACKEND_URL` to that origin, or add `"proxy": "http://localhost:8001"` to `frontend/package.json` and set `REACT_APP_BACKEND_URL=http://localhost:3000`.

## 4. First run
1. The **onboarding wizard** asks for a company name, then for your **CEO**: a name, one of the coding agents found on this machine, and a model. **Test connection** sends one small message to confirm the agent is signed in and shows its current usage limits.
2. Describe your first project and click **Launch company**, or choose **Skip for now**. A described project becomes the first requirement and work starts at once.
3. Open **CEO** to talk to your CEO and give it requirements. Confirm the card it shows to start the work.
4. Hire more agents in **AI Team** (runtime "Subscription CLI on this machine"), then add them to a project's team on the project page. While a project's team is one agent, tasks finish without peer review.
5. Approve finished requirements in the CEO chat or in **Approvals**.

Agents on a subscription CLI answer with text and never change files on your disk. What they write is saved to the project's file drive.

[`guide.md`](./guide.md) walks through every screen and includes a ten-minute test.

## 5. Agents on another machine (optional)
1. On that machine, install the CLIs you use and sign in once: `claude`, `codex`, `copilot`, `cursor-agent`, `agy` or `gemini`, `opencode`, `aider`, `hermes`, `openclaw`.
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
install.py   one-step setup and start
guide.md     setup and user guide
design.md    architecture, design system and how to extend
backend/
  server.py           API: workspace, onboarding, agents, projects, tasks, chat, approvals, requirements
  engine.py           orchestrator: scheduling, task runs, review, quotas and cooldown, prompts
  loop.py             requirement loop: owner → CEO → project manager → team
  cli.py              subscription CLIs on this machine: detection, read-only commands, usage limits
  memory.py           memory: local embeddings, meaning + keyword search
  graph.py            project map: Graphify build (graph_build.py) and what prompts get from it
  ext.py              Shared Brain, files, providers, memory and map endpoints
  storage.py          file storage (local folder or Emergent Object Storage)
  browser.py · shots.py · github.py · catalog.py · connector_agent.py
  requirements-local.txt   dependencies for your own machine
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
python -m pytest tests/test_cli.py tests/test_graph.py tests/test_storage_local.py -n 0      # nothing else needed
MONGO_URL=mongodb://localhost:27017 python -m pytest tests/test_memory.py tests/test_memory_engine.py tests/test_loop.py tests/test_cli_usage.py -n 0
```

`tests/test_cli_api.py`, `test_memory_api.py` and `test_loop_api.py` run against a live backend, **reset the workspace** and spend a few small Codex requests; see [`guide.md`](./guide.md) section 9. `tests/test_agentos_api.py` is the original regression suite for the staged flow and needs an Emergent key.

## 9. Troubleshooting
| Symptom | Fix |
|---|---|
| `install.py` stops with "Docker is installed but not running" | Start Docker Desktop, wait until it is ready, run the script again |
| Wizard says a coding agent is "Not found on this machine" | Install it, sign in once in a terminal, restart the backend from a new terminal so it sees the updated PATH, then press **Re-check** |
| **Test connection** fails | The message shown is the coding agent's own error: usually not signed in, or the model is not on your plan |
| Cursor CLI crashes on Windows with "Application Control policy has blocked this file" | Windows Smart App Control is blocking Cursor's unsigned module; Cursor cannot run until that is turned off |
| A requirement stays "In progress" | Check the project's **Autopilot** switch and that someone on its team is available. The requirement card shows a note when it is waiting |
| Memory search says "keyword-only" | The search model is downloaded on first use; the backend needs internet access once. Search still works by keyword meanwhile |
| Backend fails with `KeyError: 'MONGO_URL'` | `backend/.env` is missing; run `python install.py` or create it (section 2) |
| `pip install -r requirements.txt` fails | Use `requirements-local.txt` (section 3) |
| "Budget exceeded" / LLM errors on built-in models | Top up the Emergent Universal Key, or run agents on a subscription CLI or your own provider |
| Pull requests not created | Add `GITHUB_TOKEN`, set the project's GitHub URL (Project → Git), and make sure the repo has at least one commit |
| Connector shows offline | Check the `--server` URL and token. The machine must reach the server over HTTPS |
| Agent Browser can't open a page | Use a public URL or a tunnel. Some sites block server fetches; try with **Run scripts** on |
| Inspector doesn't select elements | The dashboard and the API must share one origin (see section 3) |

## Security notes
- AgentOS is a **single-owner workspace with no login**, and it can start coding agents on the machine it runs on. Keep it on `localhost`; don't expose it without putting authentication in front of it.
- Agents on a subscription CLI run in a read-only mode: they cannot write files or run commands on your machine.
- Personal "About me" facts go only to a CEO that runs on this machine. They are never written into CLI config files or sent to a connector.
- Provider API keys are stored on your server and never returned by the API. MCP server credentials are synced to your own machines only.
- The browser proxy refuses private and loopback addresses, so it can't reach internal services.
