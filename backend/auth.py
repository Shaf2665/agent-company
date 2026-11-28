"""The owner's password for remote access: password hash, session cookie, guess throttling, and the API middleware.

Standard library only: install.py imports this module with the system Python to write the password file.
The login is on whenever ~/.agentos/auth.json exists (AGENTOS_HOME moves it). A file that exists but cannot be read
locks everything: a damaged file must never open the API.
"""
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlparse, urlsplit

SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
MIN_PASSWORD = 10


def home_dir():
    return Path(os.environ.get("AGENTOS_HOME") or Path.home() / ".agentos")


def hash_password(pw):
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(pw.encode(), salt=salt, dklen=64, **SCRYPT)
    return {"salt": salt.hex(), "hash": key.hex(), **SCRYPT}


def verify_password(pw, rec):
    try:
        key = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(rec["salt"]), dklen=64, n=rec["n"], r=rec["r"], p=rec["p"])
        return hmac.compare_digest(key.hex(), rec["hash"])
    except (KeyError, TypeError, ValueError):
        return False


def write_auth(home, pw):
    """Sets the password. A new secret every time, so changing the password signs out every browser."""
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    data = json.dumps({"scrypt": hash_password(pw), "secret": secrets.token_hex(32)})
    fd, tmp = tempfile.mkstemp(dir=home, prefix=".auth-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, home / "auth.json")
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Auth:
    COOKIE = "__Host-aos_session"  # __Host-: only this exact address can set it (all sslip.io names count as one "site")
    MAX_AGE = 30 * 24 * 3600
    FREE_TRIES = 5            # failures per address before waiting
    BASE_WAIT, MAX_WAIT = 60, 3600
    GLOBAL_LIMIT = 100        # failures per hour from everywhere together

    def __init__(self, home):
        self.file = Path(home) / "auth.json"
        self._key = None      # (mtime_ns, size, inode) of the file last read
        self._rec = None      # parsed file, or None when missing/unreadable
        self._bad = False
        self._ips = {}        # ip -> [failures, locked_until]
        self._recent = deque()
        self._global_until = 0

    def _load(self):
        try:
            st = self.file.stat()
        except FileNotFoundError:
            self._key, self._rec, self._bad = None, None, False
            return
        except OSError:
            self._key, self._rec, self._bad = None, None, True
            return
        key = (st.st_mtime_ns, st.st_size, st.st_ino)
        if key == self._key:
            return
        self._key = key
        try:
            rec = json.loads(self.file.read_text(encoding="utf-8"))
            bytes.fromhex(rec["secret"])
            rec["scrypt"]["hash"]
            self._rec, self._bad = rec, False
        except (OSError, ValueError, KeyError, TypeError):
            self._rec, self._bad = None, True

    def required(self):
        self._load()
        return self._bad or self._rec is not None

    def locked(self):
        self._load()
        return self._bad

    def check_password(self, pw, ip, now=None):
        """Returns (ok, seconds to wait). Waiting attempts are refused without being checked."""
        now = time.time() if now is None else now
        if self.locked() or not self.required():
            return False, 0
        if self._global_until > now:
            return False, int(self._global_until - now)
        entry = self._ips.setdefault(ip, [0, 0])
        if entry[1] > now:
            return False, int(entry[1] - now)
        if verify_password(pw, self._rec["scrypt"]):
            self._ips.pop(ip, None)
            return True, 0
        entry[0] += 1
        self._recent.append(now)
        while self._recent and self._recent[0] <= now - 3600:
            self._recent.popleft()
        if len(self._recent) >= self.GLOBAL_LIMIT:
            self._global_until = now + 3600
        if entry[0] < self.FREE_TRIES:
            return False, 0
        wait = min(self.MAX_WAIT, self.BASE_WAIT * 2 ** (entry[0] - self.FREE_TRIES))
        entry[1] = now + wait
        return False, wait

    def _sign(self, expiry):
        return hmac.new(bytes.fromhex(self._rec["secret"]), str(expiry).encode(), hashlib.sha256).hexdigest()

    def make_cookie(self, now=None):
        self._load()
        expiry = int(time.time() if now is None else now) + self.MAX_AGE
        return f"{expiry}.{self._sign(expiry)}"

    def valid_cookie(self, value, now=None):
        self._load()
        if self._rec is None or not value or value.count(".") != 1:
            return False
        expiry, sig = value.split(".")
        if not (expiry.isascii() and expiry.isdigit()) or len(expiry) > 12 or int(expiry) <= (time.time() if now is None else now):
            return False
        return hmac.compare_digest(sig.encode("utf-8", "replace"), self._sign(int(expiry)).encode())

    def preview_key(self, pid):
        """Part of a project's preview address (/api/browser/p/<key>/<pid>/...). Pages sealed off from the dashboard carry no
        cookie, so their css/js/images are allowed by this key instead. A new password makes new keys."""
        self._load()
        if self._rec is None:
            return "open"
        return hmac.new(bytes.fromhex(self._rec["secret"]), f"preview:{pid}".encode(), hashlib.sha256).hexdigest()[:32]

    def valid_preview_key(self, key, pid):
        if not self.required():
            return True
        return self._rec is not None and hmac.compare_digest(key.encode("utf-8", "replace"), self.preview_key(pid).encode())


_shared = None


def shared():
    global _shared
    if _shared is None:
        _shared = Auth(home_dir())
    return _shared


LOGIN_ROUTES = ("/api/auth/login", "/api/auth/status", "/api/auth/logout")
CROSS_SITE = "Requests from other sites are refused"
UNKNOWN_HOST = "AgentOS answers only on localhost until a password is set (agentos password)"
LOOPBACK = ("localhost", "127.0.0.1", "::1")


def loopback_host(hostport):
    """True for localhost, 127.0.0.1 or [::1], with or without a port."""
    try:
        return bool(hostport) and urlsplit("//" + hostport).hostname in LOOPBACK
    except ValueError:
        return False


def _header(scope, name):
    for key, value in scope.get("headers") or []:
        if key == name:
            return value.decode("latin-1")
    return ""


def _cookies(scope, name):
    """Every value sent under `name` (another site may have tossed in extra ones)."""
    out = []
    for part in _header(scope, b"cookie").split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            out.append(value)
    return out


def signed_in(a, scope):
    return any(a.valid_cookie(v) for v in _cookies(scope, Auth.COOKIE))


def cross_site(scope):
    """True for a request a browser made on behalf of another site. Other *.sslip.io names count as the same "site" for
    SameSite cookies, so the cookie alone is not enough: the dashboard's own requests are same-origin."""
    fetch_site = _header(scope, b"sec-fetch-site")
    if fetch_site:
        return fetch_site not in ("same-origin", "none")
    origin = _header(scope, b"origin")
    if not origin or scope.get("method") in ("GET", "HEAD"):
        return False  # no browser header at all: scripts, connectors, curl
    return urlparse(origin).netloc not in (_header(scope, b"host"), _header(scope, b"x-forwarded-host"))


def trusted_origins():
    """Other pages allowed to call the API without a password: the dev server `agentos start --dev` names, and origins
    listed by name in CORS_ORIGINS ("*" grants nothing)."""
    named = {o.strip().rstrip("/") for o in os.environ.get("CORS_ORIGINS", "").split(",")} - {"", "*"}
    dev = os.environ.get("AGENTOS_DEV_ORIGIN")
    return named | ({dev} if dev else set())


def allowed(a, scope):
    """None when the request may pass, else the reason it is refused. Only /api is protected: the dashboard files hold no data."""
    path = scope.get("path", "")
    if not path.startswith("/api/") or path == "/api/":
        return None
    if not a.required():
        # DNS rebinding: a hostile page whose own name resolves to 127.0.0.1 is "same-origin" with us; its Host gives it away.
        # Safe because AgentOS binds 127.0.0.1 and every remote mode needs a password. No Host at all: not a browser.
        host = _header(scope, b"host")
        if host and not loopback_host(host):
            return UNKNOWN_HOST
        # Any website the owner visits could otherwise read the API (CORS_ORIGINS="*"): memory, personal facts.
        if cross_site(scope) and _header(scope, b"origin") not in trusted_origins():
            return CROSS_SITE
        return None
    if a.locked():
        return None if path == "/api/auth/status" else "AgentOS has no usable password. Run: agentos password"
    parts = path.split("/")  # /api/browser/p/<key>/<pid>/<file...>
    if path.startswith("/api/browser/p/") and len(parts) > 6 and scope.get("method") in ("GET", "HEAD") \
            and a.valid_preview_key(parts[4], parts[5]):
        return None  # a project preview: sealed pages and the review screenshots load it with the key in the address
    if cross_site(scope):
        return CROSS_SITE
    if path in LOGIN_ROUTES:
        return None
    if path.startswith("/api/connector/") and path != "/api/connector/script":
        return None  # connector machines prove themselves with their own token on every call
    if signed_in(a, scope):
        return None
    return "Sign in required"


class AuthMiddleware:
    """Refuses /api requests without the owner's session while a password is set. No exception for 127.0.0.1:
    Caddy and Tailscale connect from there."""

    def __init__(self, app, auth):
        self.app, self.auth = app, auth

    async def __call__(self, scope, receive, send):
        reason = allowed(self.auth, scope) if scope["type"] in ("http", "websocket") else None
        if reason is None:
            return await self.app(scope, receive, send)
        refused = reason in (CROSS_SITE, UNKNOWN_HOST)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 4403 if refused else 4401})
        body = json.dumps({"detail": reason}).encode()
        await send({"type": "http.response.start", "status": 403 if refused else 401,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


class CorsUnlessPassword:
    """Cross-site requests are allowed as before on a local install; while a password is set the dashboard is same-origin only."""

    def __init__(self, app, auth, cors_kwargs):
        from starlette.middleware.cors import CORSMiddleware
        self.app, self.auth, self.cors = app, auth, CORSMiddleware(app, **cors_kwargs)

    async def __call__(self, scope, receive, send):
        target = self.cors if scope["type"] == "http" and not self.auth.required() else self.app
        await target(scope, receive, send)


def protect(app, a, cors_kwargs):
    app.add_middleware(AuthMiddleware, auth=a)
    app.add_middleware(CorsUnlessPassword, auth=a, cors_kwargs=cors_kwargs)  # added last, so it runs first


def docs_kwargs(a):
    """FastAPI's /docs and /openapi.json describe every route: off while a password is set (decided at startup)."""
    return {"docs_url": None, "redoc_url": None, "openapi_url": None} if a.required() else {}


def routes(a):
    from fastapi import APIRouter, Request
    from fastapi.responses import JSONResponse

    r = APIRouter(prefix="/api/auth")
    cookie_opts = {"httponly": True, "secure": True, "samesite": "strict", "path": "/"}

    @r.post("/login")
    async def login(request: Request):
        try:
            pw = str((await request.json()).get("password") or "")
        except (ValueError, AttributeError):
            pw = ""
        if not a.required():
            return JSONResponse({"detail": "No password is set"}, status_code=400)
        ok, wait = a.check_password(pw, client_ip(request.scope))
        if ok:
            res = JSONResponse({"ok": True})
            res.set_cookie(Auth.COOKIE, a.make_cookie(), max_age=Auth.MAX_AGE, **cookie_opts)
            return res
        if wait:
            return JSONResponse({"detail": "Too many attempts", "retry_after": wait}, status_code=429, headers={"Retry-After": str(wait)})
        return JSONResponse({"detail": "Wrong password"}, status_code=401)

    @r.post("/logout")
    async def logout():
        res = JSONResponse({"ok": True})
        res.delete_cookie(Auth.COOKIE, **cookie_opts)
        return res

    @r.get("/status")
    async def status(request: Request):
        required = a.required()
        return {"required": required, "signed_in": required and signed_in(a, request.scope)}

    return r


def client_ip(scope):
    """The caller's address. Behind a proxy on this machine it is the last forwarded one: proxies append the address they
    saw, so earlier entries are whatever the client sent."""
    peer = (scope.get("client") or ("", 0))[0]
    if peer in ("127.0.0.1", "::1"):
        for name, value in scope.get("headers") or []:
            if name == b"x-forwarded-for" and value:
                return value.decode("latin-1").split(",")[-1].strip()
    return peer
