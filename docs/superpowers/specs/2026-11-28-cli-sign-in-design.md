# One-click sign-in for coding agents (short design)

## Why
AgentOS is open source and runs agents on the owner's existing subscriptions. Today the dashboard says "sign in to it once in your terminal" and leaves the owner to find each CLI's login command. Signing in should be one button, with the dashboard showing which agents are ready.

## Goals
- See, per installed CLI, whether it is signed in.
- One **Sign in** button per CLI that starts that CLI's own login; the owner only finishes in the browser.
- The installer offers the same for CLIs that are not signed in.

## Non-goals
- Gemini CLI as a new provider (possible later, separately).
- Storing or handling any credential in AgentOS. The CLIs keep their own logins.
- Signing in CLIs on connector (remote) machines.

## Anti-goals
- Anything that weakens the read-only rule for agents (no new flags on `cli.build`).
- A login flow that breaks whenever a CLI changes its prompts.

## Approaches
1. **Open a terminal running the CLI's login, then poll the status (picked).** Every CLI gets the terminal it expects, so interactive logins work too. The cost: a terminal window appears.
2. Run the login hidden and show its URL in the dashboard. Smoother, but each CLI behaves differently with no terminal (Claude's login is interactive), so it is fragile.
3. Show the command with a Copy button only. This is close to today. It is kept as the fallback.

## Design
**Per CLI** (in `backend/cli.py`):

| CLI | Login command | Status |
|---|---|---|
| Claude Code | `claude auth login` | `claude auth status` → JSON `loggedIn` |
| Codex | `codex login` | `codex login status` → exit code 0 |
| Cursor | `cursor-agent login` | `cursor-agent status` → exit 0 and "Logged in" |
| Copilot | `copilot login` | unknown (token in the system credential store) |
| Antigravity | none: it signs in through the Antigravity app | unknown |

- `auth_status(vendor)` returns `"signed_in" | "signed_out" | "unknown"`. Each check has a 15 s timeout and is cached briefly. "Unknown" points the owner to the existing **Test** button, which proves sign-in with one tiny request.
- `open_login(vendor)` opens a new terminal window running the fixed login command:
  - Windows: a new console via `cmd /k`.
  - Linux: the first available of `x-terminal-emulator`, `gnome-terminal`, `konsole`, `xfce4-terminal` or `xterm`.
  - It returns `False` when no terminal can be opened.

**API** (`backend/server.py`):
- `/api/cli/detect` gains an `auth` field per CLI.
- New `POST /api/cli/login {vendor}`:
  - The vendor is checked against the fixed list, and the command never contains user input.
  - It opens a terminal only when the request comes from this machine (loopback).
  - Otherwise, or when no terminal is available, it returns `{opened: false, command}` so the dashboard can show the command to copy.
  - For Antigravity it returns instructions to open the Antigravity app and sign in there.

**Dashboard:**
- One shared "Agents" list in `components/common.jsx`. Each row has a status badge (Signed in / Not signed in / Not checked) and a Sign in button. After a click, it re-checks every 3 s for up to 2 minutes, then flips to "Signed in".
- It appears in Onboarding (the CEO step) and on the Usage page.

**Installer:** after "Coding agents found", list any that are signed out and ask once: "Open their sign-in now? [Y/n]". It is skipped with `--yes` or when there is no terminal.

## Left to the builder
Exact wording, badge styling, and the Linux terminal arguments. Tests cover parsing of each status output and the loopback and whitelist checks on `/api/cli/login`.
