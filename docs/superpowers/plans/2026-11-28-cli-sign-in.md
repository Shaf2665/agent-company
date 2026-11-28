# One-click sign-in for coding agents: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sign in each installed coding-agent CLI from a terminal inside the dashboard, locally or remotely, and show which agents are signed in.

**Architecture:**
- `backend/signin.py` owns the fixed sign-in and status commands, one pseudo-terminal session at a time, and its own FastAPI router (`GET /api/cli/auth`, `WS /api/cli/signin/{vendor}`). `server.py` only includes the router, so the tests need no database.
- `auth.AuthMiddleware` gains the loopback-Host rule for installs without a password.
- The dashboard gets `SignInTerminal.jsx` (xterm.js) and `AgentAccounts.jsx`.
- The installer offers sign-in after its checks have passed.

**Tech Stack:** FastAPI WebSockets (uvicorn[standard] already installed), `ptyprocess` (Linux/macOS), `pywinpty` (Windows), `@xterm/xterm` + `@xterm/addon-fit` + `@xterm/addon-web-links`.

**Spec:** `docs/superpowers/specs/2026-11-28-cli-sign-in-design.md`

## Global Constraints
- **Sign-in commands, fixed:**
  - `claude_code ["auth","login"]`
  - `codex ["login","--device-auth"]`
  - `copilot ["login","--device-code"]`
  - `cursor ["login"]` with env `NO_OPEN_BROWSER=1`
  - `antigravity ["--mode","plan","--sandbox"]`
  - The executable comes from `cli._which(vendor)`. No command item ever comes from user input.
- **Status checks:** a 15 s timeout per check; `statuses()` is cached for 60 s and cleared when a sign-in ends. Copilot and Antigravity are always `"unknown"`.
- **Session limits:** one at a time; a 2-minute grace with nobody attached; a 10-minute total life; the last 64 KB of output is replayed on re-attach.
- **Close codes after accept:**
  - 4403: foreign or missing Origin;
  - 4400: unknown vendor, or one that is not installed;
  - 4409: another agent's sign-in is open.
- **Frames:**
  - browser → server: keystrokes as binary UTF-8; `{"type":"resize","cols":N,"rows":N}` as text;
  - server → browser: output as binary UTF-8, then a final text frame `{"type":"exit","code":N}`, then close.
- **No password set:** `/api` answers only when `Host` is `localhost`, `127.0.0.1` or `[::1]` (any port).
- **Unchanged rules:** never touch `cli.build` (read-only agent runs). `install.py` must still import with only the standard library. Frontend packages go in with `corepack yarn`, never npm. Never write `.env` files.
- **Python dependencies:** `ptyprocess>=0.7; sys_platform != "win32"` and `pywinpty>=2.0.13; sys_platform == "win32"` in `backend/requirements-local.txt`.

## Review Focus
1. **A CLI that prints a lot, or a split multi-byte character** (✓, emoji, box drawing) at a read boundary: the output must arrive intact. The test is in Task 2: `test_session_keeps_split_utf8`.
2. **The owner closes the tab mid-sign-in and never comes back:** the process tree must be gone within the grace period, with no zombie `node` left. Tests in Task 2: `test_grace_kills_unattended` and `test_kill_ends_process_tree`.
3. **A CLI exits before the browser attaches,** or between a drop and a re-attach: the re-attach gets the replay plus the exit frame, not a hang. Task 3: `test_reattach_after_exit_gets_exit_frame`.
4. **A local install opened as `http://127.0.0.1:8001` and dev mode on `localhost:3000`:** both keep working under the new Host rule. Task 1 (`test_loopback_hosts_pass`) and Task 3 (`test_dev_server_origin_accepted`).
5. **A status command that hangs or isn't installed:** `GET /api/cli/auth` still answers quickly, with `unknown` for that agent. Task 2: `test_status_timeout_is_unknown`.

---

### Task 1: Loopback Host rule (DNS rebinding)

**Files:**
- Modify: `backend/auth.py` (`allowed()`, new `loopback_host()`, new message constant)
- Test: `backend/tests/test_auth.py`

**Interfaces:**
- Produces: `auth.loopback_host(hostport: str) -> bool`, true for `localhost`, `127.0.0.1` and `[::1]` with or without a port, case-insensitive. Also `auth.UNKNOWN_HOST = "AgentOS answers only on localhost until a password is set (agentos password)"`.

- [ ] **Step 1: Write the failing tests** in `test_auth.py`.
  - `test_loopback_host`: true for `localhost`, `LOCALHOST:3000`, `127.0.0.1:8001` and `[::1]:8001`; false for `evil.com`, `127.0.0.1.evil.com`, `localhost.evil.com:8001` and `""`.
  - `test_rebinding_refused_without_password`: with no password, `GET /api/agents` with `Host: evil.com` returns 403 and a detail equal to `UNKNOWN_HOST`. A websocket to `/api/cli/signin/codex` with that Host is closed with 4403 before it is accepted.
  - `test_loopback_hosts_pass`: with no password, `Host: localhost:8001` and `Host: 127.0.0.1:8001` reach the app (200 from a stub route).
  - Existing tests that use `make()` with no password must send a loopback host: give `make()` a `base_url` parameter, defaulting to `https://localhost`.
- [ ] **Step 2: Run them.** Command: `python -m pytest tests/test_auth.py -n 0 -q`. Expected: the new tests FAIL (no `loopback_host`, and evil.com is let through).
- [ ] **Step 3: Implement.**
  - In `allowed()`, replace the `not a.required()` early return. For an `/api` path with no password, return `None` when the `Host` header is empty (no browser sends that) or `loopback_host(host)`, else `UNKNOWN_HOST`.
  - `AuthMiddleware` answers `UNKNOWN_HOST` with 403 over HTTP and websocket close 4403.
  - Parse the host with `urlsplit("//" + hostport).hostname`.
- [ ] **Step 4: Run.** Command: `python -m pytest tests/test_auth.py tests/test_install.py -n 0 -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message `fix: refuse non-loopback Host without a password (DNS rebinding)`.

### Task 2: `signin.py` commands, status and Session

**Files:**
- Create: `backend/signin.py`
- Modify: `backend/requirements-local.txt` (the two pseudo-terminal lines)
- Test: `backend/tests/test_signin.py`

**Interfaces:**
- Consumes: `cli._which(vendor)`, `cli._exec(argv, stdin, timeout, cwd) -> (code, out, err)`, `cli.workdir()`, `cli.VENDORS_CLI`.
- Produces:
  - Constants:
    - `LOGIN: dict[str, tuple[list[str], dict]]`;
    - `STATUS: dict[str, list[str]]`, as `{"claude_code": ["auth","status"], "codex": ["login","status"], "cursor": ["status"]}`;
    - `GRACE = 120`, `MAX_LIFE = 600`, `REPLAY = 65536`, `STATUS_TTL = 60`, `STATUS_TIMEOUT = 15`.
  - Status functions:
    - `parse_status(vendor, code: int, output: str) -> "signed_in"|"signed_out"|"unknown"`;
    - `status(vendor) -> str`, which never raises (a timeout, a missing CLI or any error gives `"unknown"`);
    - `statuses() -> dict[vendor, str]` for installed CLIs only, run in threads and cached;
    - `clear_cache()`.
  - `Session` class:
    - constructor `Session(vendor, argv: list[str], env: dict, cols=100, rows=30)`;
    - `.vendor`, `.buf: bytearray`, `.exit_code: int|None`, `.started: float`;
    - `.read_loop()`, the thread target, which appends to `buf` (trimmed to `REPLAY`) and calls the listener;
    - `.listen(fn: Callable[[bytes|None], None] | None)`, where `None` passed to `fn` means the process exited;
    - `.write(data: bytes)`, `.resize(cols, rows)`, `.alive() -> bool`, `.kill()`.
  - `command(vendor) -> (argv, env) | None`: `None` when the vendor is unknown or not installed.

- [ ] **Step 1: Write the failing tests** in `test_signin.py`.
  - `test_parse_status`:
    - Claude `{"loggedIn": true}` → signed_in; `{"loggedIn": false}` → signed_out.
    - Codex `(0, "Logged in using ChatGPT")` → signed_in; `(1, "Not logged in")` → signed_out.
    - Cursor `(0, "✓ Logged in as a@b")` → signed_in; `(1, "Not logged in")` → signed_out; `(1, "boom")` → unknown.
    - Copilot and Antigravity → unknown for any input; garbage → unknown.
  - `test_login_commands_fixed`: `LOGIN` equals the Global Constraints values exactly. Codex and Copilot use device flows. `command("aider") is None`. With `cli._which` patched to `None`, `command("codex") is None`.
  - `test_status_timeout_is_unknown`: patch `cli._exec` to raise `subprocess.TimeoutExpired`; `status("codex") == "unknown"`.
  - `test_statuses_cached`: count `_exec` calls; two `statuses()` calls make one round, and `clear_cache()` makes it run again.
  - `test_session_relays_output_and_input`: `Session("codex", [sys.executable, "-c", ECHO], {})`, where ECHO prints `ready`, reads one line and prints `got:<line>`. Wait for `ready` in `buf`, `write(b"hi\r")`, then wait for `got:hi` in `buf` and `exit_code == 0`.
  - `test_session_keeps_split_utf8`: a child writes `"✓" * 5000` in odd-sized chunks; the decoded `buf` contains 5000 ✓ and no U+FFFD.
  - `test_ctrl_space_reaches_program`: `write(b"\x00\r")`; the child reports `ord` of the first character it read as `0`.
  - `test_kill_ends_process_tree`: a child that starts a grandchild sleeping 60 s and prints its pid. After `kill()`, both pids are gone within 10 s (check with `psutil` if installed, else `os.kill(pid, 0)` on POSIX or `tasklist /FI "PID eq n"` on Windows).
- [ ] **Step 2: Run them.** Command: `python -m pytest tests/test_signin.py -n 0 -q`. Expected: FAIL (`ModuleNotFoundError: signin`).
- [ ] **Step 3: Install the pseudo-terminal library and implement `signin.py`.**
  - Add the two requirement lines, then `pip install pywinpty` into `backend/.venv` (or `ptyprocess` on Linux).
  - **Status:**
    - Import `cli` only (no FastAPI at module level, for the installer).
    - `status()` runs `cli._exec([exe] + STATUS[v], None, STATUS_TIMEOUT, cli.workdir())` and parses `out + err`.
  - **Session:**
    - Windows: `winpty.PtyProcess.spawn(argv, cwd=cli.workdir(), env={**os.environ, **env}, dimensions=(rows, cols))`. Its `read()` returns str; encode it to UTF-8 bytes for `buf`.
    - POSIX: `ptyprocess.PtyProcess.spawn(...)`. Its `read()` returns bytes; pass them through a `codecs.getincrementaldecoder("utf-8")("replace")` and re-encode, so `buf` never ends in half a character.
    - `kill()`: Windows `taskkill /PID <pid> /T /F`; POSIX `os.killpg(os.getpgid(pid), SIGKILL)`. Ignore `OSError`.
    - `read_loop` ends on EOF, records `exit_code` (`proc.wait()` or `exitstatus`), calls `clear_cache()`, then calls the listener with `None`.
- [ ] **Step 4: Run.** Command: `python -m pytest tests/test_signin.py -n 0 -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message `feat: sign-in commands, status checks and pseudo-terminal session`.

### Task 3: The sign-in API

**Files:**
- Modify: `backend/signin.py` (session registry, `origin_ok`, `router()`)
- Modify: `backend/server.py` (include the router next to `auth.routes(AUTH)`)
- Test: `backend/tests/test_signin.py`

**Interfaces:**
- Consumes: Task 1 `auth.loopback_host`, `auth.protect`; Task 2 `Session`, `command`, `statuses`.
- Produces:
  - `signin.origin_ok(scope) -> bool`: the Origin is present, and its netloc equals `Host` or `X-Forwarded-Host`, or both hosts are loopback.
  - `signin.router() -> APIRouter` with `GET /api/cli/auth` → `[{vendor, label, status}]` (label from `catalog.VENDORS`) and `WS /api/cli/signin/{vendor}`.
  - The module-level registry: `CURRENT: Session | None` and `open_session(vendor) -> Session | int`, which returns the session or the close code 4400 or 4409.
  - Watchdog: an asyncio task per session. It kills the session when `time.time() - started > MAX_LIFE`, or when nobody has been attached for `GRACE` seconds.

- [ ] **Step 1: Write the failing tests.**
  - The tests build `FastAPI()` + `auth.protect(app, Auth(tmp_path), {})` + `signin.router()` with `TestClient(app, base_url="http://localhost:8001")`. `signin.command` is patched to return the ECHO program, and `CURRENT` is reset between tests.
  - `test_ws_relays_and_exits`:
    - connect with header `origin: http://localhost:8001`;
    - receive bytes containing `ready`;
    - `send_text('{"type":"resize","cols":80,"rows":24}')`, then `send_bytes(b"hi\r")`;
    - receive bytes containing `got:hi`;
    - the last text frame is `{"type":"exit","code":0}`.
  - `test_ws_foreign_origin`: `origin: http://evil.com` gets close code 4403; so does a missing Origin.
  - `test_dev_server_origin_accepted`: `origin: http://localhost:3000` is accepted.
  - `test_ws_unknown_vendor`: `/api/cli/signin/aider` gets 4400.
  - `test_ws_other_agent_busy`: while a codex session waits for input, `/api/cli/signin/cursor` gets 4409.
  - `test_reattach_replays`: connect, read `ready`, disconnect, reconnect to the same vendor. The first frame contains `ready`, and the session is the same object.
  - `test_reattach_after_exit_gets_exit_frame`: the program exits while nobody is attached; a reconnect within the grace period gets the replay, then the exit frame.
  - `test_grace_kills_unattended`: with `GRACE = 1`, connect, then disconnect. Within 5 s `CURRENT` is `None` and the process is dead.
  - `test_password_ws_needs_cookie`: with a password set, a connect without a cookie is refused (the TestClient raises `WebSocketDisconnect` with code 4401).
  - `test_cli_auth_lists_installed`: with `statuses` patched to `{"codex": "signed_in"}`, the response is `[{"vendor":"codex","label":"Codex",...,"status":"signed_in"}]`.
- [ ] **Step 2: Run them.** Command: `python -m pytest tests/test_signin.py -n 0 -q`. Expected: the new tests FAIL (no `router`).
- [ ] **Step 3: Implement the router.**
  - **Websocket handler, in order:**
    1. `accept()`.
    2. If `not origin_ok`, close with 4403.
    3. `open_session(vendor)`; on an int, close with that code.
    4. Send `bytes(session.buf)`. If `exit_code` is already set, send the exit frame and close.
    5. Otherwise register a listener that puts frames on an `asyncio.Queue` with `loop.call_soon_threadsafe`.
    6. Run two tasks until either ends: a sender (from the queue to the socket; `None` → exit frame, close, then `CURRENT = None`) and a receiver (bytes → `write`; text JSON with type resize → `resize`; disconnect → stop).
    7. In `finally`, `listen(None)` and record the detach time.
  - **Same-vendor reconnect:** the new socket replaces the listener; the old socket's sender stops when its queue is dropped.
  - **Exit:** `CURRENT` is cleared when the process exits and its exit frame has been delivered, or when the watchdog kills it.
  - In `server.py`, add `import signin` and `app.include_router(signin.router())` right after `app.include_router(auth.routes(AUTH))`.
- [ ] **Step 4: Run.** Command: `python -m pytest tests/test_signin.py tests/test_auth.py -n 0 -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message `feat: sign-in websocket and agent account status API`.

### Task 4: The dashboard

**Files:**
- Create: `frontend/src/components/SignInTerminal.jsx` and `frontend/src/components/AgentAccounts.jsx`
- Modify: `frontend/src/pages/Usage.jsx` (a new "Agent accounts" card above the subscriptions grid)
- Modify: `frontend/src/pages/Onboarding.jsx` (lines 122 and 146: the terminal texts become `<AgentAccounts />` and a sign-in hint)
- Modify: `frontend/package.json` and `yarn.lock` (via `corepack yarn add @xterm/xterm @xterm/addon-fit @xterm/addon-web-links`)

**Interfaces:**
- Consumes: Task 3 `GET /api/cli/auth`, `WS /api/cli/signin/{vendor}`, the existing `POST /api/cli/test`, and `BASE` and `api` from `lib/api.js`.
- Produces:
  - `<SignInTerminal vendor label open onClose />`.
  - `<AgentAccounts compact? onChange? />`.
  - Test ids:
    - `agent-accounts`, `agent-row-<vendor>`, `agent-status-<vendor>` (text: Signed in / Not signed in / Not checked), `signin-btn-<vendor>`, `test-btn-<vendor>`;
    - `signin-terminal`, `signin-hint`, `signin-done`, `signin-error`.

- [ ] **Step 1: Add the packages.** Command: `cd frontend && corepack yarn add @xterm/xterm @xterm/addon-fit @xterm/addon-web-links`. Expected: `package.json` lists all three.
- [ ] **Step 2: Build the components.**
  - **The socket:** `(BASE || window.location.origin).replace(/^http/, "ws") + "/api/cli/signin/" + vendor`, with `binaryType = "arraybuffer"`.
  - **Keys and resizing:** `term.onData(d => ws.send(new TextEncoder().encode(d)))`. Resizes go as JSON text frames, through FitAddon on open and a `ResizeObserver`.
  - **Messages from the server:** binary frames go to `term.write(new Uint8Array(...))`. A text frame of type exit shows **Done** (`signin-done`), calls `onChange`, and closes after 1.5 s.
  - **Close codes:** 4409 → "Another agent's sign-in is open. Finish or close it first". 4403 or 4400 → "AgentOS refused this sign-in". 1006 before any data → "AgentOS refused the connection: reload the page and sign in again".
  - **Hints** in `signin-hint`:
    - claude_code: "Open the link, sign in, and paste the code here if asked."
    - codex: "Enter the code shown here at the link. Device sign-in may need switching on in ChatGPT's security settings."
    - copilot: "Enter the code shown here at github.com/login/device."
    - cursor: "Open the link and sign in."
    - antigravity: "Sign in when asked, then type /exit."
  - **Look:** an xterm theme matching the dark UI (background `#0b0b0f`).
  - **AgentAccounts:** loads `/cli/auth`. It shows a Test button only for `unknown`, reusing the Usage page's `/cli/test` call, and re-fetches after a sign-in ends.
- [ ] **Step 3: Build check.** Command: `cd frontend && corepack yarn build`. Expected: "Compiled successfully" (warnings that existed before are fine).
- [ ] **Step 4: Browser check (manual, Playwright).**
  - Start the backend from `.venv` and open `http://localhost:8001/usage`.
  - The real statuses show.
  - Copilot's **Sign in** shows a device code; Ctrl+C ends it, Done appears, and the status re-checks.
  - Take a screenshot to the scratchpad.
- [ ] **Step 5: Commit** with the message `feat: agent accounts card and in-dashboard sign-in terminal`.

### Task 5: The installer, docs and graph

**Files:**
- Modify: `install.py` (a new `offer_signin()`, called in `cmd_install` right after the `missing = check()` guard)
- Modify: `README.md`, `guide.md`, `design.md` (section 5 rules), `memory/PRD.md`
- Test: `backend/tests/test_install.py`

**Interfaces:**
- Consumes: Task 2 `signin.status`, `signin.LOGIN`, and `cli._which`.
- Produces: `install.offer_signin(interactive: bool) -> list[str]`, the labels of agents still not signed in.

- [ ] **Step 1: Write the failing tests.**
  - `test_offer_signin_lists_when_not_interactive`: patch `signin.status` to return `"signed_out"` for codex and `cli._which` to return a path only for codex. `offer_signin(False) == ["Codex"]`, the output names "Usage → Agent accounts", and `subprocess.run` is not called.
  - `test_offer_signin_skips_without_backend`: make `import signin` raise `ImportError` (via `sys.modules["signin"] = None`). The function returns `[]` and prints a skip note.
- [ ] **Step 2: Run them.** Command: `python -m pytest tests/test_install.py -n 0 -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - Do a guarded `sys.path` insert of `backend/`, then `import cli, signin` inside `try/except Exception`.
  - When interactive (`sys.stdin.isatty() and not YES`), for each signed-out agent, `ask("Sign in to <label> now?", True)`. On yes, run `subprocess.run([exe] + args, env={**os.environ, **env})` attached to the terminal.
  - Labels come from `cli` or `catalog`, imported in the same guarded block.
- [ ] **Step 4: Run.** Command: `python -m pytest tests/test_install.py tests/test_auth.py tests/test_cli.py tests/test_graph.py tests/test_storage_local.py tests/test_signin.py -n 0 -q`. Expected: all pass.
- [ ] **Step 5: Docs.**
  - README: a feature row; troubleshooting rows for the Codex device-code setting, the Linux keyring for Antigravity (`gnome-keyring`), and the `UNKNOWN_HOST` message.
  - guide.md: the sign-in steps use the button.
  - design.md: the sign-in WebSocket rules (Origin check always on, fixed commands only) and the loopback Host rule.
  - PRD: a dated DONE entry.
  - Run `python scripts/update_graph.py`.
- [ ] **Step 6: Commit** with the message `feat: installer offers agent sign-in; docs`.
