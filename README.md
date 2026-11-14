# AgentOS — your AI software company

AgentOS is a dashboard for running a team of AI coding agents (Claude Code, Codex, Cursor, Google Antigravity/Gemini, OpenCode, Aider, Hermes Agent, OpenClaw, or any OpenAI-compatible model) like a real software company. You are the owner. Agents have roles, plans and quotas. They plan, build, review and ship through SDLC/ADLC stages, and every important decision comes to you for approval.

The architecture, design system and contribution workflow are described in [`design.md`](./design.md).

---

## Features at a glance
| Area | What you get |
|---|---|
| **CEO chat** | Talk to your CEO like a chat assistant. Say what you need: it asks what is unclear, writes the requirement back for you to confirm, and hands it to the right project's manager. If no project fits, it proposes a new one for your approval. |
| **Projects** | Each project has a project manager and a team. The manager breaks a requirement into tasks for the team, reads their one-line summaries when a round finishes, and assigns again until it is done. You approve once, at the end. (Projects created through the API without `mode` keep the older staged flow with an approval at every stage.) |
| **Orchestrator** | Assigns work by role, model strength, remaining quota and workload. Runs up to 3 tasks in parallel, peer-reviews every coding task, and never duplicates work. |
| **Quotas & cooldown** | Tracks each agent's subscription usage. An agent that hits its limit cools down automatically and its work is handed to a teammate without losing progress. |
| **Team Chat** | Slack-style channels, project rooms and DMs with streaming replies. Asking for work creates tasks. |
| **AI CEO** | Appoint any agent as CEO to plan, delegate, resolve escalations and write status reports. |
| **Memory** | No limit, searchable by meaning and keyword. Each agent gets the pinned memories plus the ones most relevant to its task, leaves a one-line record of every finished task, and can recall older work from any project. An **About me** tab lets you paste what ChatGPT or Claude remembers about you, for your CEO only. |
| **Shared Brain** | Company-wide or per-project memory, skills, plugins and MCP servers shared by all agents. It imports from and pushes to every CLI's own config, with live sync, a preview before each push and undo. |
| **Files** | Shared project drive (Emergent Object Storage). Agents can be assigned folders. Files keep versions and a shared change history, and files changed on your machine sync back. |
| **Git** | Shows repo branches and commits. Approved coding tasks get their own branch and pull request, which you merge from the Approvals inbox. |
| **Agent Browser** | Live preview of your app or site with a DevTools-style inspector (select an element, edit its styles or CSS live, see console output) and "Send to agent". Agents get **real desktop and mobile screenshots** (headless Chromium) of each live URL and each HTML page they wrote, sent to vision models so they can judge layout and visual polish. |
| **Providers** | Bring your own keys: OpenRouter, Groq, Google AI Studio, Mistral, DeepSeek, Together, OpenAI, Ollama or any OpenAI-compatible API. Models are discovered automatically. |
| **Connectors** | Run real CLIs on your laptop or a VM through a single-file Python connector. |
| **Analytics & logs** | Token usage per agent and per model, quota reset timers, and a real-time activity log. |

---

## 1. Requirements
- **Python 3.11+**
- **Node.js 18+** and **Yarn 1.x** (do not use npm)
- **MongoDB 6+** (local or Atlas)
- At least one **coding-agent CLI installed and signed in** on the machine that runs the backend: Claude Code (`claude`), Codex (`codex`), GitHub Copilot CLI (`copilot`), Google Antigravity (`agy`) or Cursor (`cursor-agent`). Your CEO runs on it, on your existing subscription.
- Optional: an **Emergent LLM key** for the built-in models (Claude Opus 5.5, Claude Sonnet 5.5, GPT 6 Luna) and cloud file storage, or your own provider keys added in the app. Without an Emergent key, files are stored on this machine in `~/.agentos/files`.
- Optional: a **GitHub token** for pull requests and merging.

## 2. Configure environment

`backend/.env`
```env
MONGO_URL="mongodb://localhost:27017"
DB_NAME="agentos"
CORS_ORIGINS="*"
EMERGENT_LLM_KEY=sk-emergent-...   # optional: built-in models and cloud file storage
GITHUB_TOKEN=ghp_...            # optional: enables pull requests and merge approvals
```

`frontend/.env`
```env
REACT_APP_BACKEND_URL=http://localhost:8001
```

> Settings are read from these files only; nothing is hardcoded. For GitHub, a **fine-grained token** limited to your repos with *Contents* and *Pull requests* set to read & write is enough.

## 3. Install & run (local)

```bash
# Backend
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 8001 --reload

# Frontend (new terminal)
cd frontend
yarn install
yarn start            # opens http://localhost:3000
```

Every backend route lives under `/api` (for example `http://localhost:8001/api/workspace`). For a production build, run `yarn build` and serve `frontend/build` behind the same domain as the API, so that `/api/*` goes to the backend.

> The Agent Browser's inspector needs the dashboard and the API on the **same origin**. Locally, either open the app through a reverse proxy that serves both (for example nginx: `/` → :3000, `/api` → :8001) and set `REACT_APP_BACKEND_URL` to that origin, or add `"proxy": "http://localhost:8001"` to `frontend/package.json` and set `REACT_APP_BACKEND_URL=http://localhost:3000`.

## 4. First run
1. Open the app. The **onboarding wizard** asks for a company name, then for your **CEO**: a name, one of the coding agents found on this machine, and a model. **Test connection** sends one small message to confirm the CLI is signed in and shows its current usage limits.
2. Describe your first project and click **Launch company**, or choose **Skip for now** and start a project later. The CEO plans the first stage and starts working with Autopilot on. While the CEO is your only agent, coding tasks finish without peer review; hire more agents in **AI Team** to turn it on.
3. Open **CEO** to talk to your CEO and give it new requirements. Hire more agents in **AI Team**, then add them to a project's team on the project page. Watch progress on **Overview** and **Task Board**; approve finished requirements, pull requests and escalations in **Approvals** or straight from the CEO chat.

Agents on a subscription CLI answer with text and never edit files on your disk. **Usage & Quotas** shows each subscription: Claude Code and Codex report their real limit windows; Copilot requests are counted against the plan you pick; Antigravity and Cursor show tokens against an estimated limit, which never pauses the agent.

| Optional backend env | Effect |
|---|---|
| `AGENTOS_CLI_TIMEOUT` | Seconds before a CLI call is stopped (default 600) |
| `AGENTOS_WORKDIR` | Folder the CLIs run in (default `~/.agentos/workspace`) |
| `AGENTOS_DATA_DIR` | Where files are stored without an Emergent key (default `~/.agentos/files`) |

## 5. Connect real coding agents (optional)
1. Install the CLIs you use and sign in once on that machine: `claude`, `codex`, `cursor-agent`, `gemini`, `opencode`, `aider`, `hermes`, `openclaw`.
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

Shared Brain pushes write into each CLI's native config inside marked `agentos` blocks. The first change to each file creates a `.agentos.bak` backup, and every push creates a restore point in `~/.agentos/snapshots` (use **Undo last push** in Shared Brain).

## 6. Using the Agent Browser
- Open **Agent Browser**, then type a public URL or click a page your agents built (HTML files in the project drive).
- With **Inspect** on, hover and click elements to see their selector, HTML and computed styles. Edit values or write CSS to see changes live, and switch between desktop, tablet and mobile widths.
- Click **Send to agent** to create a precise UI task with your edits, assigned to the best agent or one you pick.
- **Screenshot** shows the exact desktop (1280×800) and mobile (390×844) renders agents receive. During tasks and reviews, these shots are attached to the model call as images and saved to Files → `/screenshots` (connected CLI agents get them in `.agentos/files/screenshots`).
- **Set as project preview** makes that URL visible to agents in every task.
- External sites open with scripts **off** for safety. Turn on **Run scripts** for single-page apps you trust.
- `localhost` can't be reached from the server, so expose a local dev server with a tunnel (`ngrok http 3000`, `cloudflared tunnel`).

## 7. Project structure
```
backend/   server.py · engine.py · cli.py · ext.py · browser.py · catalog.py · storage.py · github.py · connector_agent.py
frontend/  src/pages/* (one page per screen) · src/components/* · src/lib/{api,store}.js
memory/    PRD.md (product requirements and changelog)
design.md  architecture, design system and the build/improve workflow
```

## 8. Troubleshooting
| Symptom | Fix |
|---|---|
| Wizard says a coding agent is "Not found on this machine" | Install it, sign in once in a terminal, restart the backend from a new terminal so it sees the updated PATH, then press **Re-check** |
| Cursor CLI crashes on Windows with "Application Control policy has blocked this file" | Windows Smart App Control is blocking Cursor's unsigned module; Cursor cannot run until that is resolved |
| Memory search says "keyword-only" | The embedding model (about 100 MB) is downloaded on first use; the backend needs internet access once. Search still works by keyword meanwhile |
| Agents never start | Check **Autopilot** is on for the project and at least one agent is *Available* (not in cooldown) |
| "Budget exceeded" / LLM errors | Top up the Universal Key (Profile → Universal Key) or assign agents to your own provider |
| Pull requests not created | Add `GITHUB_TOKEN`, set the project's GitHub URL (Project → Git), and make sure the repo has at least one commit |
| Connector shows offline | Check the `--server` URL and token. The machine must reach the server over HTTPS |
| Screenshots fail | The server needs Chromium. It is installed automatically on first use (`python -m playwright install chromium`); install it manually if the server has no internet access |
| Agent Browser can't open a page | Use a public URL or a tunnel. Some sites block server fetches; try with **Run scripts** on |
| Inspector doesn't select elements | The dashboard and the API must share one origin (see section 3) |

## Security notes
- AgentOS is a **single-owner workspace with no login**. Don't expose it publicly without putting authentication in front of it.
- Provider API keys are stored on your server and never returned by the API. MCP server credentials are synced to your own machines only.
- The browser proxy refuses private and loopback addresses, so it can't reach internal services.
