# One-click sign-in for coding agents

This replaces the earlier short design of the same name, which opened a terminal window on the machine running AgentOS. Remote access (`agentos remote on`) means the owner is often on another device, so sign-in now happens in a terminal inside the dashboard.

## Why
AgentOS runs agents on the owner's existing subscriptions. Each agent CLI must be signed in on the machine that runs AgentOS. Today the dashboard says "sign in to it once in your terminal" and leaves the owner to find each CLI's login command, and on a VPS that means SSH. Signing in should be one button, from any device, with the dashboard showing which agents are ready.

## Goals
- A list of installed agents with a status per agent: **Signed in**, **Not signed in**, or **Not checked** (the CLI has no status command; the existing **Test** button proves it).
- **Sign in** opens a small terminal inside the dashboard that runs that agent's own sign-in command on the AgentOS machine.
  - Whatever the CLI shows (a link, a device code, a prompt for a pasted code, a question) appears as in a real terminal.
  - The owner finishes in their own browser on any device.
  - It works the same locally and remotely.
- After the terminal closes, the status refreshes.
- The installer offers sign-in for agents that are not signed in.

## Non-goals
- A general shell or terminal in the dashboard. The terminal runs only fixed sign-in commands.
- Signing in agents on connector machines.
- Handling credentials in AgentOS. The CLIs keep their own logins.

## Anti-goals
- Any way for another website, or another user on the network, to drive a sign-in. They could sign the owner's agent into **their** account and receive the owner's prompts.
- A command line that contains anything typed by a user.
- Weakening the read-only rule for agent runs (`cli.build` is untouched).

## Approaches (the owner picked 1)
1. **A terminal inside the dashboard (xterm.js over a WebSocket, backed by a pseudo-terminal).** Every CLI's own flow works unchanged, so it does not break when a CLI changes its sign-in screen. It needs one Python library per OS for the pseudo-terminal, and xterm.js in the dashboard.
2. A terminal window on the AgentOS machine, plus "copy this command" when remote. Simplest, but on a VPS the owner still needs SSH.
3. Parse each CLI's link or code and show it in dashboard boxes. Nicest to look at, but tuned per CLI and fragile.

## Facts checked (versions on the owner's machine)
| CLI | Sign-in command | Status |
|---|---|---|
| Claude Code 2.1 | `claude auth login` (prints a link; takes a pasted code when needed) | `claude auth status` → JSON `loggedIn` |
| Codex 0.166 | `codex login --device-auth` (a code shown in the terminal; works from any device) | `codex login status` → exit 0, "Logged in" |
| Copilot 1.0 | `copilot login --device-code` | none |
| Cursor (installed as a PowerShell script on this machine) | `cursor-agent login` with `NO_OPEN_BROWSER=1` (prints a link; the help names this variable) | `cursor-agent status` → "✓ Logged in as …", exit 0 (the signed-out output has not been seen) |
| Antigravity 1.5 | no login command: the first interactive run of `agy` asks to sign in, and over SSH it prints a link | none |

- **Codex:** device sign-in may first need "device code login" switched on in the ChatGPT security settings. When it fails, the terminal shows Codex's own message, and the dialog adds that hint.
- **Antigravity on Linux** keeps its session in the system keyring (Secret Service). A bare VPS may need `gnome-keyring`; the guide says so.
- **Libraries:** `uvicorn[standard]` already brings WebSocket support. Pseudo-terminals come from `ptyprocess` (Linux/macOS, pure Python) and `pywinpty` (Windows ConPTY, Windows 10 1809+). They have the same `spawn`/`read`/`write`/`setwinsize`/`isalive`/`terminate` interface.

## Design

### `backend/signin.py` (new)
**Sign-in commands:** `LOGIN[vendor] -> (args, extra_env)`. The executable comes from `cli._which(vendor)`.
- `claude_code`: `["auth", "login"]`
- `codex`: `["login", "--device-auth"]`
- `copilot`: `["login", "--device-code"]`
- `cursor`: `["login"]`, env `{"NO_OPEN_BROWSER": "1"}`
- `antigravity`: `["--mode", "plan", "--sandbox"]`. Antigravity has no login command, so this is its interactive agent:
  - it asks to sign in on first run, and the dialog tells the owner to type `/exit` once signed in;
  - plan mode keeps it read-only, and `--sandbox` restricts terminal commands as a second lock;
  - it is the one sign-in that is an agent session rather than a login-only command. The reasons that is acceptable: only the owner can open it (see "Who can connect"), it runs read-only, and it ends on `/exit`, when the dialog closes, or after 10 minutes.

The command never contains user input. Typed keys only reach the running CLI.

**Status:**
- `status(vendor) -> "signed_in" | "signed_out" | "unknown"`, with a 15 s timeout per check.
- Pure parsers per CLI make it testable: `parse_status(vendor, code, output)`, where `output` is stdout and stderr together. Codex writes "Logged in using ChatGPT" to stderr, with an empty stdout.
  - Claude: JSON `loggedIn`.
  - Codex: exit 0 and "Logged in".
  - Cursor: "Logged in" in the text. Its signed-out exit code has not been verified, so any other result counts as signed out only when the text says "not logged in"; otherwise unknown.
- Copilot and Antigravity always return `unknown`.
- `statuses()` checks every installed CLI in parallel threads and caches the result for 60 s. Signing in clears the cache.

**Terminal session:**
- `Session(vendor, cols, rows)` spawns the pseudo-terminal in `cli.workdir()`.
- **One interface over the two libraries:**
  - `read() -> str`: `ptyprocess` returns bytes, decoded with an incremental UTF-8 decoder so a character split across reads is kept whole; `pywinpty` returns str.
  - `write(str)` and `resize(cols, rows)`.
  - `kill()` ends the whole process tree. On Windows that is `taskkill /T /F /PID`, because npm `.cmd` wrappers make the real CLI a grandchild. On Linux it is `os.killpg` on the session's process group, because `ptyprocess` starts the child in a new session.
- **At most one session at a time.** A request for the same agent while its session is open re-attaches to it, which covers a phone that dropped the socket. A request for a different agent is refused.
- **Surviving a dropped connection:** a phone that switches to its browser to enter the device code often suspends the dashboard tab, and Codex and Copilot device flows need the CLI alive to finish.
  - When the socket closes, the session keeps running for up to 2 minutes, waiting for a re-attach.
  - On re-attach, the last 64 KB of output is replayed.
- **Lifetime:** a session ends when the CLI exits, after 2 minutes with nobody attached, or after 10 minutes in total, whichever comes first. The process tree is then killed.

### API (`backend/server.py`)
- `GET /api/cli/auth` → `[{vendor, label, status}]` for installed CLIs.
- **`WS /api/cli/signin/{vendor}`:**
  - **Who can connect.** These checks run before anything starts:
    1. **No password set (a local install):** the `Host` header must be a loopback name (`localhost`, `127.0.0.1`, `[::1]`, any port). This blocks **DNS rebinding**: a hostile page whose own name resolves to 127.0.0.1 would otherwise pass an Origin == Host check. It is safe, because the backend binds 127.0.0.1 and every remote mode requires a password. **This rule applies to the whole API, not just sign-in,** in `auth.AuthMiddleware`: today the API is readable through rebinding on a local install, memory and personal facts included.
    2. **Origin (always on):** the handshake's `Origin` must be present. Its host must equal `Host` or `X-Forwarded-Host`, or both must be loopback names, which allows the development server on :3000 talking to :8001.
    3. **Password set:** the existing middleware also requires the session cookie on the handshake.
  - **Refusals:**
    - The middleware's checks (rebinding, cookie) refuse before accepting. A browser only sees code 1006 then, and the dialog shows "AgentOS refused the connection: reload the page and sign in again".
    - The endpoint's own refusals happen after accepting, so the code reaches the dialog: 4403 for a foreign Origin, 4400 for an unknown vendor or one that is not installed, and 4409 when a sign-in for another agent is open.
- **Messages:**
  - From the browser: keystrokes as **binary** frames (UTF-8), and `{"type":"resize","cols":N,"rows":N}` as **text** frames. They never collide: xterm.js can send `\x00` for Ctrl+Space.
  - From the server: terminal output as binary frames (UTF-8), and a final text frame `{"type":"exit","code":N}`, then close.
- The pseudo-terminal is read in a worker thread, so the event loop never blocks.

### Dashboard (`frontend/`)
- **Dependencies:** `@xterm/xterm`, `@xterm/addon-fit` and `@xterm/addon-web-links` (clickable links), installed with `corepack yarn`.
- **`components/SignInTerminal.jsx`:**
  - a dialog with the terminal;
  - it connects to `ws(s)://<dashboard host>/api/cli/signin/<vendor>`, derived from `BASE` or `window.location`;
  - it sends keystrokes and resizes, and fits the terminal to the dialog;
  - a one-line hint per CLI above the terminal (for example "Open the link, sign in, then come back" or, for Antigravity, "Type /exit once you are signed in");
  - on exit it shows **Done**, re-checks the status, and closes.
- **`components/AgentAccounts.jsx`:** one row per installed agent, with name, status badge, **Sign in**, and **Test** where the status is unknown. It is shown:
  - on the Usage page, as a new "Agent accounts" card;
  - in Onboarding's CEO step, so a newly installed CLI can be signed in before it is picked.
- The "sign in to it once in your terminal" texts in Onboarding are replaced by the button.

### Installer (`install.py`)
- **Where:** in `cmd_install`, after `check()` has passed (not inside `check()`, which also backs `agentos check` and runs before Python is known to be 3.11+). It reads each found agent's status with the same commands.
- **Importing `signin`:** it must stay importable with the system Python. There are no FastAPI or pseudo-terminal imports at module level, and the import is guarded: if it fails, the step is skipped with a note.
- **Finding the agents:** it uses `cli._which`, which also finds `~/.local/bin`.
- **Terminal and no `--yes`:** for each agent that is signed out, it asks "Sign in to <agent> now? [Y/n]" and runs the sign-in command attached to the installer's own terminal (no pseudo-terminal needed).
- Otherwise it lists them with "sign in from the dashboard: Usage → Agent accounts".
- **Dependencies:** `requirements-local.txt` gains `ptyprocess>=0.7; sys_platform != "win32"` and `pywinpty>=2.0.13; sys_platform == "win32"`.

### Docs
- README: features and troubleshooting rows (Codex device code setting, Linux keyring for Antigravity).
- guide.md: the sign-in steps now use the button.
- design.md: rules for the sign-in WebSocket (Origin check always on; fixed commands only).
- PRD entry.

## Tests
- `test_signin.py`, needing no database:
  - `parse_status` for Claude JSON (signed in and out), Codex text and exit code, Cursor text, and unknown for the rest;
  - `LOGIN` argv per vendor (fixed, device flows for Codex and Copilot, and no item derived from input);
  - **The WebSocket, through FastAPI's TestClient,** with `LOGIN` monkeypatched to a harmless Python echo program:
    - output is relayed, typed input reaches the program, and a resize message is accepted;
    - an exit frame comes with the exit code;
    - a foreign `Origin` is closed with 4403, and so is a missing one;
    - a loopback Origin on another port is accepted;
    - an unknown vendor gets 4400, and another agent while a session is open gets 4409;
    - the same agent re-attaches and gets the replayed output;
    - a session with nobody attached is killed after its grace period (shortened in the test);
    - Ctrl+Space (`\x00`) in a binary frame reaches the program as typed input.
- `test_auth.py`:
  - with no password, a non-loopback `Host` (rebinding) is refused for `/api/agents` and for the sign-in socket, while `localhost:8001` and `127.0.0.1:8001` pass;
  - with a password set, the sign-in socket without a cookie is refused.
- **Process tree:** a test spawns a program that starts a child, then checks that `kill()` ends both.
- **Manual, in a real browser:**
  - the Usage page shows real statuses;
  - opening Copilot's sign-in shows its device code, and Ctrl+C cancels it without changing the existing login;
  - the same through `remote on` in proxy mode with the password.

## Left to the builder
The dialog's look, the hint wording, and xterm themes matching the dark UI.

## Known limits
- One sign-in at a time.
- Antigravity's sign-in is its interactive mode: the owner leaves with `/exit`. Its status stays "Not checked" because it has no status command.
