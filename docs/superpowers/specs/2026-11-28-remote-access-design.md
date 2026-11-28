# Remote access: AgentOS on a VPS, opened from anywhere

First of three projects, in this order:
1. Remote access and the owner's login (this document).
2. Gemini CLI as a provider, for Linux machines; Antigravity stays for Windows.
3. Signing in to each coding agent from the dashboard, both locally and remotely.

## Why
The owner wants AgentOS running all the time on a VPS, and to open the dashboard from a laptop or phone over a domain, a public IP or a VPN such as Tailscale. AgentOS is open source, so this must be easy for anyone, not only for someone who can configure nginx.

Today AgentOS has no login and listens only on 127.0.0.1. Exposed as it is, anyone who found it could:
- run agents on the owner's subscriptions;
- read the company's memory and personal "About me" facts;
- use the Agent Browser proxy (`/api/browser/proxy`) to fetch any URL from the server.

## Goals
- One installer question turns on remote access. AgentOS then sets up the secure connection (HTTPS) itself.
  - **Domain:** the owner types it; AgentOS gets and renews a free certificate.
  - **Public IP only:** AgentOS uses a free name that maps to the IP (`203-0-113-5.sslip.io`), so the connection is still real HTTPS.
  - **Tailscale:** reachable only from the owner's own devices, with HTTPS from Tailscale.
- The owner's password protects everything when remote access is on: a sign-in page, 30-day sessions per browser, and repeated wrong passwords are slowed down.
- `agentos remote on|off`, `agentos password`, and `agentos status` showing the remote address.
- Works on Linux VPSs (the main case) and on Windows servers.

## Non-goals
- More than one user, accounts or roles. There is one owner.
- Setting up the owner's own reverse proxy (nginx, Cloudflare). The `proxy` mode gives them the password and leaves the HTTPS to them, with a paragraph in the README.
- Signing in to the coding agents on the VPS. That is project 3; until then the owner signs in to them over SSH, as today.
- Gemini CLI. That is project 2.

## Anti-goals (a failure even if it works)
- Any way into the API with remote access on and no password. This includes requests that arrive from 127.0.0.1, because the HTTPS proxy itself connects from there.
- A login cookie that another website can ride (cross-site requests).
- A password sent in plain text over the internet.
- Making local use harder. On the owner's own computer with remote access off, nothing changes and there is no password.

## Constraints
- Only Python's standard library in `install.py`. The backend may use what is already installed.
- Configuration lives in `backend/.env` and `~/.agentos`. Nothing in the repo.
- Agents stay read-only (`cli.build` untouched). Personal facts still go only to a CEO running on this machine.
- Connector machines authenticate with their own tokens and must keep working through the new address.

## Approaches
**How HTTPS is handled** (the owner picked the automatic option):
1. **AgentOS sets up HTTPS itself (picked).** It downloads Caddy, a single program that gets free certificates and renews them, the same way it downloads MongoDB. Caddy forwards to 127.0.0.1:8001. Tailscale mode uses `tailscale serve` instead. Every way the owner mentioned works without configuration knowledge.
2. **Open a port; the owner brings nginx or Cloudflare.** Less to build, but beyond most people who install AgentOS. It still works under approach 1, because the backend is unchanged.
3. **Plain HTTP on a public port.** Rejected: it sends the password readable.

**How the login works** (builder's call, decided here):
- An httpOnly, Secure, `SameSite=Strict` cookie signed with a server secret (stdlib `hmac`).
- The password is stored as a stdlib `hashlib.scrypt` hash.
- This beats tokens in localStorage, which any script injected into the page could read, and needs no new dependency.

## Design

### Modes and where settings live
`~/.agentos/remote.json` holds:
```json
{"mode": "off" | "domain" | "tailscale" | "proxy", "host": "agents.example.com"}
```
- **`proxy` is password only:** the owner's own nginx or Cloudflare forwards to 127.0.0.1:8001, and AgentOS starts no Caddy.

`~/.agentos/auth.json` holds `{"scrypt": {"salt", "hash", "n", "r", "p"}, "secret": "<random 32 bytes, hex>"}`. Linux file permissions are 0600.

**The login is on whenever `auth.json` exists.** It does not depend on `remote.json`, which only drives the HTTPS plumbing. A missing or damaged `remote.json` therefore can never switch the password off.
- On a local install nobody sets a password, so nothing changes.
- An `auth.json` that exists but cannot be read refuses every request ("Run agentos password"). This fails closed.

The backend reads `auth.json` at startup and again when it changes (stat mtime), so `agentos password` takes effect without a restart.

**Finding the files:** today only `install.py` knows `AGENTOS_HOME`, so the backend gets it too.
- `install.py` passes `AGENTOS_HOME` in the backend's environment for foreground, background and dev starts, and the systemd unit gets an `Environment=AGENTOS_HOME=` line.
- The backend reads `os.environ.get("AGENTOS_HOME", "~/.agentos")`.

**Requests AgentOS makes to itself:**
- **`agentos` checks whether the backend is up** with `GET /api/`, which stays public. It returns only a fixed greeting, no data.
- **The review screenshots** (`shots.py`): headless Chromium loads `http://127.0.0.1:8001/api/browser/project/...`.
  - The backend makes a random internal token at startup, kept in memory only, and `shots.py` sends it as a header.
  - **The token grants only `GET /api/browser/project/*`.** The pages being photographed are agent-written, and that header goes with every request they make, so it must not open anything else.

### Installer (`install.py`)
- **`agentos install`**, after the database step, asks: "Will you open AgentOS from other devices (a VPS, your phone)? [y/N]". The default is no. Yes runs `remote on`.
- **Unattended setup** (cloud-init, scripts):
  - `agentos install --yes --remote <domain|ip|tailscale|proxy>` turns remote on without questions.
  - The password comes from the `AGENTOS_PASSWORD` environment variable, or from stdin when stdin is not a terminal.
  - Sudo steps run only if sudo needs no password; otherwise they are printed as commands to run.
  - Without a password source, it stops with a clear message, so it never runs remote with no password.
- **`agentos remote on`:**
  1. Asks "Your domain or this server's public IP (or 'tailscale', or 'proxy' if you have your own nginx/Cloudflare):".
     - An IP becomes `a-b-c-d.sslip.io`.
     - A domain is checked: it must resolve to this machine's public addresses. On a mismatch it warns and lets the owner continue.
  2. Asks for a password if none is set (typed twice, hidden, at least 10 characters), then writes `auth.json`.
  3. **Domain mode:**
     - Downloads Caddy for the platform from its GitHub releases to `~/.agentos/caddy/`, checking the published SHA-512.
     - Writes `~/.agentos/caddy/Caddyfile`:
       ```
       {host} {
         reverse_proxy 127.0.0.1:8001
       }
       ```
     - Linux: ports 80/443 need permission. It asks once to run `sudo setcap cap_net_bind_service=+ep <caddy>`.
     - If `ufw` is active, it offers `sudo ufw allow 80,443/tcp`, and it reminds the owner that their VPS provider's firewall must allow 80 and 443.
     - Caddy runs like mongod: started with AgentOS, stopped by `agentos stop`, with a pid file in `~/.agentos/run/`, its log in `~/.agentos/logs/caddy.log`, and its certificates under `~/.agentos/caddy/data`. Set through `XDG_DATA_HOME`/`XDG_CONFIG_HOME`, or `AppData` on Windows.
  4. **Tailscale mode:**
     - Needs `tailscale` installed and logged in; otherwise it prints the install link and stops.
     - Runs `tailscale serve --bg 8001` and reads the https URL from `tailscale serve status`.
     - If HTTPS is not enabled on the tailnet, it prints Tailscale's link for enabling it and stops.
     - Nothing opens to the public internet.
  5. **Proxy mode:** nothing to set up. It prints "Point your proxy at http://127.0.0.1:8001".
  6. **Starting after a reboot with nobody logged in**, which a VPS needs:
     - Linux: turns autostart on. It asks once, with the setcap step, to run `sudo loginctl enable-linger $USER`, so the systemd user service starts at boot and keeps running after logout.
     - Windows: the Startup-folder autostart needs a login. The docs say so, and suggest Windows auto-logon on a dedicated server.
  7. Writes `remote.json` and restarts AgentOS if it is running. It prints the address: "Open https://agents.example.com and sign in with your password".
- **`agentos remote off`:** stops Caddy (or runs `tailscale serve --https=443 off`) and sets mode to off. It then asks "Also remove the password? AgentOS will only be reachable from this computer [Y/n]". Keeping it keeps the login on.
- **`agentos password`:** sets or changes the password. Every change makes a new `secret`, which signs out all browsers.
- **`agentos status`:** adds "Remote: https://… (domain|tailscale)" or "Remote: off". `start` and `autostart` also start Caddy when the mode is domain.

### Backend (`backend/server.py`, plus a small new `backend/auth.py`)
**Middleware**, when a password is set:
- Every request under `/api/` needs a valid session cookie, except:
  - `GET /api/` (the fixed greeting);
  - `POST /api/auth/login` and `GET /api/auth/status`;
  - the connector routes under `/api/connector/`, which check a connector token. The reviewer checked that every one of them does, including `GET /api/connector/files/{fid}`.
- **`GET /api/connector/script` is not exempt.** It takes no token, and the dashboard downloads it with the cookie.
- The internal screenshot token works for `GET /api/browser/project/*` only.
- There is no exception for 127.0.0.1.
- `/docs` and `/openapi.json` are switched off (`docs_url=None`, `openapi_url=None`).
- The dashboard's static files stay public, so the sign-in page can load, but they contain no data.

**Untrusted pages:** pages from the Agent Browser and agent-made previews are served from the AgentOS address. If they could run scripts with the dashboard's origin, they could call `/api/*` with the owner's cookie and get around the login. When a password is set, the backend makes sure scripts and the same origin are never granted together, whatever the iframe asks for:
- `/api/browser/proxy` and `/api/browser/project/*` send `Content-Security-Policy: sandbox allow-scripts allow-forms allow-popups`.
  - **The page runs in a sealed origin of its own.** Its requests to `/api/*` arrive without the cookie (cross-site under SameSite=Strict) and can't be read (no CORS).
- **The inspector:** when the dashboard asks for inspector mode (`&inspect=1`), the header is `sandbox allow-same-origin` instead, so there are no scripts. The inspector can then read the page, and the page can't act.
- **What this costs:** with a password set, the Browser page offers "Run scripts" and "Inspect" one at a time. That is said in one line in the UI.
  - A later improvement could let the inspector talk to the page through `postMessage` instead.
  - Local installs without a password keep today's behaviour.
- **File downloads:** `/api/files/{fid}/download` adds `Content-Security-Policy: sandbox`, so an HTML file opened directly can't run as the dashboard.

**Auth routes:**
- `POST /api/auth/login {password}` compares with `hmac.compare_digest` on the scrypt hash, then sets the cookie `aos_session = <expiry>.<hmac(secret, expiry)>`: Max-Age 30 days, HttpOnly, Secure, SameSite=Strict, Path=/.
- `POST /api/auth/logout` clears the cookie.
- `GET /api/auth/status` returns `{remote: bool, signed_in: bool}`.

**Slowing down guesses:**
- In memory, per client IP. The IP comes from `X-Forwarded-For` only when the request comes from 127.0.0.1, meaning Caddy or Tailscale; otherwise it is the socket address.
- After 5 failures, wait 1 minute; the wait doubles with each further failure, up to 1 hour.
- One global ceiling of 100 failures per hour, after which the login refuses all attempts for an hour and logs a line.

**Cross-site requests:**
- With remote on, the CORS middleware is not added at all. The dashboard is same-origin, so it needs none.
- With remote off, CORS behaves as today.

**Cookie scope:** SameSite=Strict, plus no CORS, blocks other sites from riding the cookie.
- The "Open graph" link and the Agent Browser's own requests come from the dashboard, so the cookie goes along. The pages shown inside are sealed, as described under "Untrusted pages".
- The streaming chat uses `fetch` on the same origin, which sends cookies by default.

**Wording:** "remote on" in the rest of this section means "a password is set".

### Dashboard (`frontend/`)
- **Sign-in page:**
  - The `/login` route has a password box only, in the existing design.
  - On load, `App.js` calls `/api/auth/status`. If remote is on and the owner is not signed in, it shows the sign-in page.
  - An axios response interceptor in `lib/api.js` sends any 401 to `/login`; the `fetch` calls in `Ceo.jsx` and `Chat.jsx` do the same.
- **Settings page:** "Sign out" when remote is on. The password is not changeable from the browser: changing it needs the server (`agentos password`). That is safer if a session is stolen, and it is simpler.
- **Connectors page:** the generated connector command already uses `window.location.origin`, so remote machines get the https address automatically.

### Documentation
- **README:** a "Run it on a VPS" section with three short recipes (domain, public IP, Tailscale), the firewall note, and a "bring your own proxy" paragraph.
- **guide.md:** a section with the same three recipes as owner steps, and troubleshooting:
  - certificate not issued: domain not pointing here, or ports 80/443 closed;
  - forgot password: run `agentos password` on the server;
  - Tailscale HTTPS not enabled;
  - in Tailscale mode, connector machines must join the same tailnet.
- **design.md** engineering rules: the new files and the no-loopback-exception rule.
- **PRD.md:** a dated entry.

### Tests
- `backend/tests/test_auth.py`, needing no database:
  - scrypt hashing and verification;
  - cookie signing, expiry and tampering;
  - the wait schedule for guesses;
  - the middleware, with FastAPI's TestClient on a small app:
    - with no password set, everything passes through;
    - with a password set, `/api/agents` is blocked without a cookie, even from 127.0.0.1, while the login route and token-checked connector routes are allowed;
    - an unreadable `auth.json` refuses everything, and a missing `remote.json` does not turn the login off;
    - no CORS headers appear;
    - the internal token opens `/api/browser/project/*` and nothing else;
    - the proxy and preview responses carry the sandbox header, and never both scripts and same-origin.
  - `install.py`: the backend environment carries `AGENTOS_HOME`, and `api_up()` still works with a password set.
- `test_install.py` additions: IP to sslip name, Caddyfile text, picking Caddy's release asset per platform.
- **Manual:** a real VPS (an instabox Linux VM) in domain mode with an sslip name and real certificates, then Tailscale mode, then `remote off`.

## Left to the builder
- Exact wording and the look of the sign-in page.
- The Caddy version lookup: the latest GitHub release, checked against its checksums file.
- How `install.py` detects the public IP when a domain is checked.
- Windows service details for Caddy (a background process, as mongod is).

## Known limits (named on purpose)
- `sslip.io` names share Let's Encrypt's limits with everyone who uses sslip. Caddy falls back to ZeroSSL automatically when Let's Encrypt refuses, so this should not block anyone. A real domain avoids it entirely.
- A stolen session cookie works until it expires or the password changes. `agentos password` signs out everywhere.
