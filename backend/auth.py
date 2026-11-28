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

INTERNAL_TOKEN = secrets.token_urlsafe(32)  # lets the review screenshots load project previews; lives in memory only
INTERNAL_HEADER = "x-agentos-internal"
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
    COOKIE = "aos_session"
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
        if not expiry.isdigit() or int(expiry) <= (time.time() if now is None else now):
            return False
        return hmac.compare_digest(sig, self._sign(int(expiry)))


_shared = None


def shared():
    global _shared
    if _shared is None:
        _shared = Auth(home_dir())
    return _shared


def client_ip(scope):
    """The caller's address. Behind Caddy or Tailscale (which connect from this machine) it is the forwarded one."""
    peer = (scope.get("client") or ("", 0))[0]
    if peer in ("127.0.0.1", "::1"):
        for name, value in scope.get("headers") or []:
            if name == b"x-forwarded-for" and value:
                return value.decode("latin-1").split(",")[0].strip()
    return peer
