# Remote Access Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner can run AgentOS on a VPS and open it from anywhere: a domain, a public IP (via sslip.io) or Tailscale, with HTTPS, behind one owner password.

**Architecture:** A stdlib-only `backend/auth.py` handles the password hash, the signed session cookie, guess throttling and a raw ASGI middleware. `server.py` mounts it together with a CORS wrapper that switches off while a password is set. `install.py` gains `remote` and `password` commands, which manage `~/.agentos/remote.json` and `~/.agentos/auth.json` and run Caddy (downloaded like MongoDB) or `tailscale serve` in front of 127.0.0.1:8001. The dashboard gets a sign-in screen.

**Tech Stack:** Python stdlib (hashlib.scrypt, hmac, secrets), FastAPI/Starlette, React (CRA), Caddy 2 (GitHub releases), Tailscale CLI.

**Spec:** `docs/superpowers/specs/2026-11-28-remote-access-design.md`

## Global Constraints
- `install.py` and `backend/auth.py` use the Python standard library only. `auth.py` must import cleanly with the system Python, without FastAPI.
- The login is on whenever `auth.json` exists. If it exists but can't be read or parsed, every protected request gets 401 "Run agentos password". There is no exception for 127.0.0.1.
- Cookie: `aos_session=<expiry>.<hex hmac-sha256(secret, expiry)>`, `Max-Age=2592000` (30 days), `HttpOnly; Secure; SameSite=Strict; Path=/`.
- scrypt: n=2**14, r=8, p=1, 16-byte salt, 64-byte key. Passwords must have at least 10 characters.
- Throttling, per client IP: after 5 failures, lock for 60 s × 2^(failures−5), capped at 3600 s, and reset on success. Globally: 100 failures in a rolling hour locks all logins for an hour. The client IP comes from `X-Forwarded-For` only when the socket peer is 127.0.0.1 or ::1.
- Public routes while a password is set:
  - `GET /api/`
  - `POST /api/auth/login`, `GET /api/auth/status`, `POST /api/auth/logout`
  - `/api/connector/*` except `GET /api/connector/script`
  - non-`/api` paths (the dashboard files)
  - the internal token opens `GET /api/browser/project/*` only
- While a password is set, `/docs` and `/openapi.json` are off and no CORS headers are sent.
- Agents stay read-only. `cli.build` is not touched.
- Configuration lives only in `backend/.env` and `~/.agentos` (or `AGENTOS_HOME`). Never write `.env` files from the plan's tools: the project guard blocks it.
- Frontend packages via `corepack yarn`. Never npm.
- Local installs without a password behave exactly as today. This includes the Agent Browser running scripts and inspecting together.

## Review Focus
1. **The owner opens `http://127.0.0.1:8001` on the VPS itself with a password set.** Expect the sign-in page, not open access. Test: `test_loopback_is_not_exempt` (Task 2).
2. **`auth.json` gets corrupted or emptied** (a disk-full write). Expect everything locked, not open. Test: `test_unreadable_auth_locks_everything` (Task 1).
3. **The password is set while the backend is already running** (`agentos password` with no restart). Expect the login to take effect on the next request, and CORS to stop at once. Tests: `test_password_set_without_restart` and `test_no_cors_when_password_set` (Task 2).
4. **An agent-made page in the Agent Browser calls `fetch('/api/agents')` with scripts on.** Expect no cookie and no data: proxy and preview responses carry the sandbox CSP. Test: `test_untrusted_pages_are_sealed` (Task 2).
5. **`agentos install --yes --remote example.com` with no password source.** Expect it to stop with a message, and remote stays off. Test: `test_unattended_remote_needs_password` (Task 4).

---

### Task 1: `backend/auth.py` core: password, cookie, throttle, state

**Files:**
- Create: `backend/auth.py`
- Test: `backend/tests/test_auth.py`

**Interfaces:**
- Produces:
  - `hash_password(pw: str) -> dict`, which returns `{"salt": hex, "hash": hex, "n": int, "r": int, "p": int}`
  - `verify_password(pw: str, rec: dict) -> bool`, using `hmac.compare_digest`
  - `write_auth(home: Path, pw: str) -> None`: writes `home/"auth.json"` as `{"scrypt": rec, "secret": secrets.token_hex(32)}` with 0600 on POSIX, atomically (a temp file, then `os.replace`). Every call makes a new secret.
  - `class Auth(home: Path)`:
    - `.required() -> bool`: re-reads `auth.json` when its mtime changes.
    - `.locked() -> bool`: True when the file exists but is unreadable.
    - `.check_password(pw, ip, now=None) -> tuple[bool, int]`: `(ok, retry_after_seconds)`.
    - `.make_cookie(now=None) -> str`
    - `.valid_cookie(value: str, now=None) -> bool`
  - `Auth.COOKIE = "aos_session"` and `Auth.MAX_AGE = 2592000`
  - `INTERNAL_TOKEN: str`: `secrets.token_urlsafe(32)` at import, in memory only.
  - `INTERNAL_HEADER = "x-agentos-internal"`
  - `home_dir() -> Path`: `AGENTOS_HOME` or `~/.agentos`.
  - `shared() -> Auth`: a module-level singleton for `home_dir()`, built on first use.
  - `client_ip(scope: dict) -> str`: the socket peer, or the first `X-Forwarded-For` entry when the peer is 127.0.0.1 or ::1.

- [ ] **Step 1: Write failing tests** in `backend/tests/test_auth.py`:
  - `test_hash_roundtrip`: `verify_password("correct horse", hash_password("correct horse"))` is True and `verify_password("wrong", …)` is False. Two hashes of the same password have different salts.
  - `test_no_password_means_not_required(tmp_path)`: `Auth(tmp_path).required()` is False.
  - `test_write_auth_then_required(tmp_path)`: after `write_auth(tmp_path, "0123456789")`, `required()` is True and `locked()` is False.
  - `test_unreadable_auth_locks_everything(tmp_path)`: writing `"{"` to `auth.json` makes `required()` and `locked()` True, and `check_password("anything", "1.2.3.4")[0]` False.
  - `test_cookie_valid_expired_tampered(tmp_path)`: `c = a.make_cookie(now=1000)`:
    - `valid_cookie(c, now=1000+2592000-1)` is True;
    - `valid_cookie(c, now=1000+2592001)` is False;
    - flipping the last hex character gives False;
    - `""`, `"x"` and `"1.2.3"` give False.
  - `test_password_change_signs_out(tmp_path)`: a cookie made before a second `write_auth` is invalid after it.
  - `test_throttle_schedule(tmp_path)`:
    - 5 wrong attempts at `now=0` all return `(False, 0)` until the 5th, which returns `(False, 60)`;
    - a correct password at `now=30` returns `(False, 30)`: still locked;
    - at `now=61` it returns `(True, 0)`;
    - six more failures from the same IP then give retry 60, then 120.
  - `test_throttle_is_per_ip(tmp_path)`: an IP locked out does not lock another IP.
  - `test_global_ceiling(tmp_path)`: 100 failures spread over 100 IPs at `now=0`, then `check_password(correct, "9.9.9.9", now=10)` returns `(False, >0)`.
  - `test_imports_without_fastapi`: run `subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, BACKEND); import auth"])`, where `-I` drops site-packages influence, and expect return code 0.
- [ ] **Step 2: Run, and expect failures.** `cd backend && python -m pytest tests/test_auth.py -n 0` fails with ModuleNotFoundError.
- [ ] **Step 3: Implement `backend/auth.py`** with the interfaces above, stdlib only. Keep the throttle state in two dicts, `{ip: (failures, locked_until)}` and a deque of global failure times. `required()` caches by `(mtime, size)`.
- [ ] **Step 4: Run, and expect all to pass.**
- [ ] **Step 5: Commit.** `git add backend/auth.py backend/tests/test_auth.py && git commit -m "Add owner password, session cookie and guess throttling"`

### Task 2: Protect the API: middleware, auth routes, CORS, sealed pages, internal token

**Files:**
- Modify: `backend/auth.py`, to add the middleware
- Modify: `backend/server.py`:
  - line 69, `app = FastAPI()`;
  - lines 1143–1144, the CORS setup;
  - new auth routes near `root()` at line 189
- Modify: `backend/browser.py`, the `proxy()` and project routes at lines 64–91
- Modify: `backend/ext.py:388-391`, `download_file`
- Modify: `backend/shots.py`, the route handler near line 75
- Test: `backend/tests/test_auth.py`

**Interfaces:**
- Consumes: `Auth`, `INTERNAL_TOKEN`, `INTERNAL_HEADER` and `home_dir()` from Task 1.
- Produces:
  - `class AuthMiddleware(app, auth: Auth)`: raw ASGI, applied to `http` scopes only.
    - It answers 401 with JSON `{"detail": "Sign in required"}` (or `"Run agentos password"` when locked).
    - Public paths are listed under Global Constraints.
  - `class CorsUnlessPassword(app, auth: Auth, cors_kwargs: dict)`: sends requests through CORS when `not auth.required()`, else straight to `app`.
  - `server.AUTH = auth.shared()`, and `server.make_docs_urls(auth) -> tuple`.
  - Routes:
    - `POST /api/auth/login {password}`: 200 with Set-Cookie; 401 `{"detail": "Wrong password"}`; 429 with a `Retry-After` header when throttled.
    - `POST /api/auth/logout`: clears the cookie.
    - `GET /api/auth/status`: returns `{"required": bool, "signed_in": bool}`.
  - `browser.SANDBOX_SEALED = "sandbox allow-scripts allow-forms allow-popups allow-modals"` and `browser.SANDBOX_INSPECT = "sandbox allow-same-origin allow-forms"`. Both are sent as `Content-Security-Policy` only while `AUTH.required()`: `SANDBOX_INSPECT` when the query has `inspect=1`, else `SANDBOX_SEALED`. Both apply to the `/proxy` and `/project/...` responses, HTML and non-HTML alike.
  - `download_file` adds `Content-Security-Policy: sandbox` always (harmless locally).

- [ ] **Step 1: Write failing tests.** Each builds a small FastAPI app wired the way `server.py` wires it, using `fastapi.testclient.TestClient(app, client=("127.0.0.1", 5000))`. The app has routes `/api/`, `/api/agents`, `/api/connector/poll`, `/api/connector/script`, `/api/browser/project/x/index.html` and `/` (dashboard).
  - `test_open_without_password`: every route returns 200.
  - `test_loopback_is_not_exempt`: after `write_auth`, `/api/agents` returns 401, while `/api/`, `/` and `/api/connector/poll` return 200. `/api/connector/script` returns 401.
  - `test_login_flow`: a wrong password returns 401. The right one returns 200 with a `set-cookie` header containing `HttpOnly`, `Secure`, `SameSite=Strict` and `Max-Age=2592000`. After that `/api/agents` returns 200 and `/api/auth/status` returns `{"required": true, "signed_in": true}`. Logout clears it, and `/api/agents` goes back to 401.
  - `test_login_throttled_returns_429`: the 5th wrong attempt returns 429 with a `Retry-After` header.
  - `test_forwarded_for_only_from_loopback`: with `client=("8.8.8.8", 1)`, 5 failures with `X-Forwarded-For: 1.1.1.1` lock 8.8.8.8, not 1.1.1.1.
  - `test_password_set_without_restart`: start the client with no password and `/api/agents` returns 200. Then `write_auth`, and the next request returns 401.
  - `test_no_cors_when_password_set`: with no password, `Origin: https://evil.example` gets `access-control-allow-origin`. After `write_auth`, the same request gets no CORS header.
  - `test_internal_token_scope`: the header `x-agentos-internal: INTERNAL_TOKEN` opens `/api/browser/project/x/index.html`, but not `/api/agents`.
  - `test_untrusted_pages_are_sealed`: with a password set and the cookie, the real `browser.router`'s `/api/browser/project/{pid}/index.html` response carries `content-security-policy` equal to `SANDBOX_SEALED`. With `?inspect=1` it is `SANDBOX_INSPECT`. Neither ever contains both `allow-scripts` and `allow-same-origin`. Without a password, there is no CSP header.
    - Mock the storage read: monkeypatch the function the project route uses to return `b"<html></html>"`.
  - `test_docs_off_when_password_set`: `server.make_docs_urls(auth)` returns `(None, None)` with a password and `("/docs", "/openapi.json")` without. This is simpler than toggling FastAPI at runtime; decide them at startup, as documented.
- [ ] **Step 2: Run, and expect failures.**
- [ ] **Step 3: Implement.**
  - In `server.py`:
    - `AUTH = auth.shared()`;
    - `app = FastAPI(docs_url=…, openapi_url=…)` from `make_docs_urls(AUTH)`;
    - the three auth routes, using `auth.client_ip(request.scope)` for throttling.
  - Replace the CORS lines with `app.add_middleware(AuthMiddleware, auth=AUTH)`, then `app.add_middleware(CorsUnlessPassword, auth=AUTH, cors_kwargs={...today's CORS arguments...})`. `CorsUnlessPassword.__init__(app, auth, cors_kwargs)` builds `CORSMiddleware(app, **cors_kwargs)` internally. Starlette runs the last-added middleware first, so CORS (when on) wraps auth.
  - In `browser.py`: add an `inspect: int = 0` query parameter to both routes, and a helper `_csp(inspect) -> dict` that returns the header only while `auth.shared().required()`.
  - In `shots.py`: in the existing route handler, for URLs starting with `INTERNAL`, call `route.continue_(headers={**route.request.headers, auth.INTERNAL_HEADER: auth.INTERNAL_TOKEN})`. Never use `extra_http_headers`: that would send the token to external hosts.
- [ ] **Step 4: Run** `python -m pytest tests/test_auth.py tests/test_cli.py tests/test_graph.py tests/test_install.py -n 0`, and expect all to pass.
- [ ] **Step 5: Commit.** `git commit -m "Require the owner's password for the API when one is set"`

### Task 3: Dashboard: sign-in screen, 401 handling, sign out, Agent Browser toggles

**Files:**
- Create: `frontend/src/pages/Login.jsx`
- Create: `frontend/src/lib/auth.js`
- Modify: `frontend/src/App.js`, wrapping `StoreProvider`
- Modify: `frontend/src/lib/api.js`, the axios interceptor
- Modify: `frontend/src/pages/Ceo.jsx:103` and `frontend/src/pages/Chat.jsx:66`, the 401 on `fetch`
- Modify: `frontend/src/pages/Settings.jsx`, the Sign out button
- Modify: `frontend/src/pages/Browser.jsx:17,28-29,137-151`

**Interfaces:**
- Consumes: `GET /api/auth/status`, `POST /api/auth/login`, `POST /api/auth/logout` and the 429 `Retry-After` header from Task 2.
- Produces:
  - `lib/auth.js` exports `authState = { required: false }`, which `AuthGate` sets before children render, and `onUnauthorized()`, which reloads to `/`.

- [ ] **Step 1: `AuthGate` in `App.js`.**
  - It fetches `/api/auth/status` once, showing the existing spinner meanwhile.
  - If `required && !signed_in`, it renders `<Login />`; otherwise it renders the current tree.
  - The status call has no interceptor redirect, so it can't loop.
- [ ] **Step 2: `Login.jsx`.**
  - The existing dark card style, with the title "Sign in to AgentOS".
  - A single password input with autofocus, `autocomplete="current-password"`, and a "Sign in" button.
  - On 401 it shows "Wrong password". On 429 it shows "Too many attempts. Try again in N minutes", from `Retry-After`.
  - On success, `window.location.assign(window.location.pathname)`.
  - The hint line: "Forgot it? Run `agentos password` on the server."
  - `data-testid`s: `login-password` and `login-submit`.
- [ ] **Step 3: Handle 401s.** The axios response interceptor calls `onUnauthorized()` on a 401 for any URL except `/auth/`. `Ceo.jsx` and `Chat.jsx` call `onUnauthorized()` when `res.status === 401`.
- [ ] **Step 4: Settings.** When `authState.required` is set, a "Sign out" button posts logout and then calls `onUnauthorized()`.
- [ ] **Step 5: Browser.jsx.**
  - `toSrc` appends `inspect=1` (with `?` or `&`) when scripts are off.
  - When `authState.required` is set, turning "Run scripts" on turns "Inspect" off, and turning "Inspect" on turns scripts off.
  - A line under the toggles while scripts are on: "With remote access on, pages that run scripts are sealed off from your dashboard, so Inspect works with scripts off."
  - `onLoad` must tolerate a null `contentDocument`.
- [ ] **Step 6: Build.**
  - `cd frontend && REACT_APP_SAME_ORIGIN=true corepack yarn build` should end with "Compiled successfully".
  - Then manual: start the backend with a temporary `AGENTOS_HOME` holding an `auth.json`. With the Playwright tools, check the sign-in page, a wrong password, a right password, the dashboard loading, sign out, and the Browser toggles. No console errors.
- [ ] **Step 7: Commit.** `git commit -m "Add the dashboard sign-in screen"`

### Task 4: Installer: password command, AGENTOS_HOME for the backend, remote naming helpers

**Files:**
- Modify: `install.py`: constants near line 37, `backend_cmd`/`cmd_start` (lines 638–694), `autostart` (line 584), `main` (lines 747–769)
- Test: `backend/tests/test_install.py`
- Create: `backend/tests/fixtures/caddy_release.json`, trimmed from the real `https://api.github.com/repos/caddyserver/caddy/releases/latest`: keep `tag_name` and the `assets[].name`/`browser_download_url` entries for linux amd64/arm64, windows amd64, and the checksums file.

**Interfaces:**
- Consumes: `backend/auth.py`'s `write_auth` and `hash_password`. `install.py` imports it with `sys.path.insert(0, str(BACKEND))`, which is safe because it is stdlib only.
- Produces:
  - `REMOTE_FILE = HOME / "remote.json"`, `AUTH_FILE = HOME / "auth.json"`, `CADDY_HOME = HOME / "caddy"`
  - `backend_env() -> dict`: `{**os.environ, "AGENTOS_HOME": str(HOME)}`, used by every backend start (background, foreground, dev).
  - The systemd unit adds an `Environment=AGENTOS_HOME=<HOME>` line.
  - `read_remote() -> dict`: returns `{"mode": "off"}` on a missing or bad file.
  - `write_remote(mode: str, host: str = "") -> None`
  - `sslip_name(ip: str) -> str`: `"203.0.113.5"` gives `"203-0-113-5.sslip.io"`; `"2a01:4f8::2"` gives `"2a01-4f8--2.sslip.io"`. It raises `ValueError` for a non-IP.
  - `remote_target(value: str) -> tuple[str, str]`: `(mode, host)`.
    - `"tailscale"` gives `("tailscale", "")` and `"proxy"` gives `("proxy", "")`.
    - An IP gives `("domain", sslip_name(ip))`; a hostname gives `("domain", hostname.lower())`.
    - Anything else (spaces, a scheme, a path) raises `ValueError`.
  - `caddyfile(host: str) -> str`: exactly `f"{host} {{\n\treverse_proxy 127.0.0.1:{PORT}\n}}\n"`.
  - `pick_caddy(release: dict, system: str, machine: str) -> dict | None`: returns `{"version", "url", "checksums_url", "name"}`.
    - Linux x86_64/amd64 maps to `linux_amd64`, aarch64/arm64 to `linux_arm64`, and Windows AMD64 to `windows_amd64.zip`.
  - `password_from_env_or_stdin() -> str | None`: `AGENTOS_PASSWORD`, else stdin when it is not a TTY, else None.
  - `set_password(interactive: bool) -> bool`: prompts twice with `getpass` when interactive, otherwise uses the env/stdin source. It enforces at least 10 characters, then calls `auth.write_auth(HOME, pw)`.
  - `cmd_password(a)`
  - argparse: commands `remote` and `password`, and `--remote VALUE` for install.

- [ ] **Step 1: Write failing tests** in `test_install.py`:
  - `test_sslip_names` covers IPv4, IPv6 and a non-IP raising `ValueError`.
  - `test_remote_target` covers `tailscale`, `proxy`, an IP, a `Agents.Example.com` hostname (lowercased), and `"https://x.com/a"` raising `ValueError`.
  - `test_caddyfile_text` compares against the exact string.
  - `test_pick_caddy` uses the fixture: linux x86_64 gives a URL ending `_linux_amd64.tar.gz`, aarch64 gives `_linux_arm64.tar.gz`, Windows AMD64 gives `_windows_amd64.zip`, `checksums_url` ends `_checksums.txt`, and `("Linux", "mips")` gives None.
  - `test_read_remote_bad_file(tmp_path, monkeypatch)`: monkeypatch `install.REMOTE_FILE`, and both a garbage file and a missing file give `{"mode": "off"}`.
  - `test_backend_env_carries_home`: `install.backend_env()["AGENTOS_HOME"] == str(install.HOME)`.
  - `test_unattended_remote_needs_password(monkeypatch, tmp_path)`: with no `AGENTOS_PASSWORD` and stdin a TTY (monkeypatch `sys.stdin.isatty` to return True), `set_password(interactive=False)` returns False, and `AUTH_FILE` was not written.
  - `test_password_too_short(monkeypatch, tmp_path)`: `AGENTOS_PASSWORD=short` returns False.
- [ ] **Step 2: Run, and expect failures.**
- [ ] **Step 3: Implement** the interfaces. Pass `env=backend_env()` in every backend start, including `detached(...)` and both `Popen` calls. `cmd_password` calls `set_password(interactive=sys.stdin.isatty() and not YES)` and prints "Password set. All browsers are signed out." The backend picks it up on the next request.
- [ ] **Step 4: Run, and expect all to pass.**
- [ ] **Step 5: Commit.** `git commit -m "Add agentos password and remote naming helpers"`

### Task 5: Installer: `remote on|off`, Caddy, Tailscale, reboot survival, status

**Files:**
- Modify: `install.py`: new section `# ---------- remote access ----------` after the MongoDB section, plus `cmd_install`, `cmd_start`, `cmd_stop` and `cmd_status`
- Test: `backend/tests/test_install.py`

**Interfaces:**
- Consumes: everything Task 4 produces, plus the existing `download`, `detached`, `remember`, `kill`, `run`, `ask`, `listening` and `wait_for`.
- Produces:
  - `install_caddy() -> bool`: downloads `pick_caddy(...)` into an empty temp dir and checks its SHA-512 against the checksums file, failing if the line is missing. It extracts only `caddy` / `caddy.exe` to `CADDY_HOME / "caddy[.exe]"`, then runs `chmod 0755`.
  - `caddy_env() -> dict`: sets `XDG_DATA_HOME` and `XDG_CONFIG_HOME` to `CADDY_HOME / "data"` and `CADDY_HOME / "config"`.
  - `ensure_caddy() -> str`, returning `"running" | "started"`:
    - writes `CADDY_HOME / "Caddyfile"` from `read_remote()["host"]`;
    - if `caddy` is already running (pid file and `ours()`), runs `caddy reload --config …` instead;
    - otherwise starts it with `detached([caddy, "run", "--config", Caddyfile, "--adapter", "caddyfile"], "caddy.log", env=caddy_env())` and `remember("caddy", …)`;
    - waits for port 443 to listen, for up to 30 s.
  - `remote_url() -> str | None`:
    - domain mode gives `https://{host}`;
    - tailscale mode gives `https://` plus `tailscale status --json`'s `Self.DNSName` with the trailing dot stripped;
    - proxy gives None.
  - `privileged(cmd: list[str], why: str, interactive: bool) -> bool`:
    - when interactive, it asks once with `why` and then runs `sudo …`;
    - when unattended, it runs only if `sudo -n true` succeeds, else prints the command for the owner to run.
  - `cmd_remote(a)` handles `on|off`. `remote on` reads its target from `a.remote` or asks.
- [ ] **Step 1: Write failing tests** (pure parts only):
  - `test_caddy_checksum_match(tmp_path)`: a helper `sha512_ok(path, checksums_text, name) -> bool` is True for a matching line and False for a missing line or wrong hash.
  - `test_remote_url_modes(monkeypatch)`: domain mode returns `https://h`, and proxy returns None. For tailscale, monkeypatch `subprocess.run` to return the JSON `{"Self": {"DNSName": "vps.tail1234.ts.net."}}` and expect `https://vps.tail1234.ts.net`.
- [ ] **Step 2: Run, and expect failures.**
- [ ] **Step 3: Implement `cmd_remote`.** Copy follows the spec. The order:
  1. **The target:** use `a.remote`, or `input("Your domain or this server's public IP (or 'tailscale', or 'proxy' if you have your own nginx/Cloudflare): ")`, then `remote_target`.
     - For a hostname, run `socket.getaddrinfo` and say "{host} points to {addresses}. Make sure that is this server." If it doesn't resolve, warn and ask whether to continue.
  2. **The password:** if `AUTH_FILE` is missing, `set_password(...)`; if that returns False, stop with "No password: remote access stays off" and write nothing.
  3. **Domain mode:**
     - run `install_caddy()` if `caddy` is missing;
     - on Linux, `privileged(["setcap", "cap_net_bind_service=+ep", caddy], "Caddy needs permission to use ports 80 and 443", …)`;
     - if `ufw status` reports `Status: active`, call `privileged(["ufw", "allow", "80,443/tcp"], …)`;
     - print "Also allow ports 80 and 443 in your VPS provider's firewall."
  4. **Tailscale mode:**
     - require `shutil.which("tailscale")` and a zero exit from `tailscale status`, else print `https://tailscale.com/download` and stop;
     - run `tailscale serve --bg 8001`; on a non-zero exit, print its output, which carries Tailscale's enable-HTTPS link, and stop.
  5. **Proxy mode:** print "Point your proxy at http://127.0.0.1:8001".
  6. **Reboot survival:**
     - `autostart(True)`;
     - on Linux, `privileged(["loginctl", "enable-linger", getpass.getuser()], "so AgentOS starts after a reboot without anyone logging in", …)`;
     - on Windows, print the auto-logon note.
  7. **Finish:** `write_remote(mode, host)`. If the backend is running, start Caddy (domain mode). Print `Open {remote_url()} and sign in with your password.`

  **`remote off`:**
  - `kill("caddy", "caddy")`; in tailscale mode, `run(["tailscale", "serve", "--https=443", "off"])`;
  - `write_remote("off")`;
  - `ask("Also remove the password? AgentOS will only be reachable from this computer", True)` deletes `AUTH_FILE`.

  **Wiring:**
  - `cmd_install`: after the Database step, `if a.remote or ask("Will you open AgentOS from other devices (a VPS, your phone)?", False): cmd_remote(on)`. Under `--yes`, it runs only if `--remote` was given.
  - `cmd_start`: after `ensure_mongo`, `if read_remote()["mode"] == "domain": ensure_caddy()`. Also do this on the "already running" path.
  - `cmd_stop`: add `("caddy", "caddy")` to the list.
  - `cmd_status`: add a line `Remote:     {remote_url()} ({mode})`, or `off`, or `proxy (127.0.0.1:8001)`.
- [ ] **Step 4: Run the tests, and expect all to pass.** Then `python install.py status` should still show the same lines plus `Remote:     off`.
- [ ] **Step 5: Commit.** `git commit -m "Add agentos remote: HTTPS via Caddy or Tailscale"`

### Task 6: Real-machine verification, docs, changelog, graph

**Files:**
- Modify: `README.md`, `guide.md`, `design.md` and `memory/PRD.md`

- [ ] **Step 1: Linux VPS check** on an instabox Linux VM (see the `instabox-vms` skill), with a public IP:
  1. Run the one-line installer with `AGENTOS_PASSWORD=… bash -s -- --yes --remote <public-ip>` from the pushed branch, or a copied tree.
  2. Check that `https://<a-b-c-d>.sslip.io` shows the sign-in page with a valid certificate, that a wrong password then the right one works, and that `/api/agents` gives 401 without the cookie, both over HTTPS and via `curl http://127.0.0.1:8001/api/agents` on the VM itself.
  3. Reboot the VM and check it comes back without a login.
  4. `agentos remote off`: Caddy stops and the password is removed.
  5. If the VM has no public IP, verify proxy mode with `curl` through the local Caddy using `--resolve`, and record that the certificate step wasn't verified.
- [ ] **Step 2: Windows local check.** `agentos password`, then `agentos remote on` with `proxy`. The dashboard at `http://localhost:8001` asks for the password. `agentos remote off` removes it.
- [ ] **Step 3: Docs.**
  - **README:** a "Run it on a VPS" section covering domain, public IP and Tailscale; unattended setup (`--remote` plus `AGENTOS_PASSWORD`); the firewall note; proxy mode; and the `remote`/`password` rows in the command table.
  - **guide.md:** the same as owner steps, plus troubleshooting:
    - certificate not issued;
    - forgot password;
    - Tailscale HTTPS not enabled;
    - connectors must join the same tailnet;
    - Windows needs a login after reboot;
    - in remote mode the Agent Browser runs scripts or inspects, one at a time.
  - **design.md:** the files `backend/auth.py` and `~/.agentos/{remote,auth}.json`, and the rules "login on whenever auth.json exists" and "no loopback exception".
  - **PRD.md:** a dated entry (2026-11-28), with what was verified and what wasn't.
- [ ] **Step 4: Run all tests:** `cd backend && python -m pytest tests/test_auth.py tests/test_install.py tests/test_cli.py tests/test_graph.py tests/test_storage_local.py -n 0`. Then `python scripts/update_graph.py`.
- [ ] **Step 5: Commit.** `git commit -m "Document remote access"`. Do not push until the owner asks.
