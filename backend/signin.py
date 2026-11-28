"""Signing in the coding-agent CLIs from the dashboard: fixed sign-in commands, a status check per CLI, and one
pseudo-terminal session at a time. Standard library and `cli` only at module level: the installer imports this."""
import codecs
import json
import os
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cli

# The command line never contains anything a user typed: typed keys only reach the running CLI.
LOGIN = {
    "claude_code": (["auth", "login"], {}),
    "codex": (["login", "--device-auth"], {}),
    "copilot": (["login", "--device-code"], {}),
    "cursor": (["login"], {"NO_OPEN_BROWSER": "1"}),
    # Antigravity has no login command: its first interactive run asks to sign in. Plan mode keeps it read-only,
    # --sandbox restricts terminal commands as a second lock; the owner leaves with /exit.
    "antigravity": (["--mode", "plan", "--sandbox"], {}),
}
STATUS = {"claude_code": ["auth", "status"], "codex": ["login", "status"], "cursor": ["status"]}
GRACE = 120          # seconds a session waits for a dropped browser to come back
MAX_LIFE = 600       # seconds a session may run in total
REPLAY = 65536       # bytes of output kept for a re-attach
STATUS_TTL = 60
STATUS_TIMEOUT = 15

_cache = {"at": 0.0, "value": None}


def command(vendor):
    """(argv, extra env) for the vendor's sign-in, or None when it is unknown or not installed."""
    if vendor not in LOGIN:
        return None
    exe = cli._which(vendor)
    if not exe:
        return None
    args, env = LOGIN[vendor]
    return [exe] + args, dict(env)


def parse_status(vendor, code, output):
    if vendor == "claude_code":
        try:
            v = json.loads(output.strip()).get("loggedIn")
        except (ValueError, AttributeError):
            return "unknown"
        return "unknown" if v is None else "signed_in" if v else "signed_out"
    if vendor in ("codex", "cursor"):
        low = output.lower()
        if "not logged in" in low:
            return "signed_out"
        if code == 0 and "logged in" in low:
            return "signed_in"
    return "unknown"


def status(vendor):
    exe = cli._which(vendor) if vendor in STATUS else None
    if not exe:
        return "unknown"
    try:
        code, out, err = cli._exec([exe] + STATUS[vendor], None, STATUS_TIMEOUT, cli.workdir())
    except Exception:
        return "unknown"
    return parse_status(vendor, code, (out or "") + (err or ""))


def statuses():
    if _cache["value"] is not None and time.time() - _cache["at"] < STATUS_TTL:
        return dict(_cache["value"])
    found = [v for v in cli.VENDORS_CLI if cli._which(v)]
    with ThreadPoolExecutor(max_workers=len(found) or 1) as pool:
        value = dict(zip(found, pool.map(status, found)))
    _cache.update(at=time.time(), value=value)
    return dict(value)


def clear_cache():
    _cache.update(at=0.0, value=None)


class Session:
    """One CLI running in a pseudo-terminal. A reader thread keeps the last REPLAY bytes and hands new output to the
    current listener; the listener gets None once the CLI has exited."""

    def __init__(self, vendor, argv, env, cols=100, rows=30):
        self.vendor, self.started = vendor, time.time()
        self.buf, self.exit_code = bytearray(), None
        self.detached_at = time.time()
        self._listener, self._lock = None, threading.Lock()
        full_env = {**os.environ, **env}
        if os.name == "nt":
            from winpty import PtyProcess
            self.proc = PtyProcess.spawn(argv, cwd=cli.workdir(), env=full_env, dimensions=(rows, cols))
            self._decode = None  # pywinpty returns str
        else:
            from ptyprocess import PtyProcess
            self.proc = PtyProcess.spawn(argv, cwd=cli.workdir(), env=full_env, dimensions=(rows, cols))
            self._decode = codecs.getincrementaldecoder("utf-8")("replace").decode  # keeps a character split across reads whole
        threading.Thread(target=self.read_loop, daemon=True).start()

    def _emit(self, data):
        with self._lock:
            if data is None:
                fn = self._listener
            else:
                self.buf += data
                if len(self.buf) > REPLAY:
                    del self.buf[:len(self.buf) - REPLAY]
                    while self.buf and 0x80 <= self.buf[0] < 0xC0:  # don't start the replay inside a character
                        del self.buf[0]
                fn = self._listener
            if fn:
                fn(data)

    def read_loop(self):
        while True:
            try:
                chunk = self.proc.read(4096)
            except (EOFError, OSError):
                break
            text = self._decode(chunk) if self._decode else chunk
            if text:
                self._emit(text.encode("utf-8"))
        try:
            code = self.proc.wait()
        except Exception:
            code = None
        self.exit_code = code if isinstance(code, int) else -1
        clear_cache()
        self._emit(None)

    def listen(self, fn):
        """Sets the listener and returns the output so far, atomically, so nothing is lost or sent twice."""
        with self._lock:
            self._listener = fn
            if fn is None:
                self.detached_at = time.time()
            return bytes(self.buf)

    def write(self, data):
        try:
            self.proc.write(data.decode("utf-8", "replace") if os.name == "nt" else data)
        except (OSError, EOFError):
            pass

    def resize(self, cols, rows):
        try:
            self.proc.setwinsize(max(2, min(int(rows), 500)), max(2, min(int(cols), 500)))
        except (OSError, ValueError, TypeError):
            pass

    def alive(self):
        return self.exit_code is None

    def kill(self):
        """Ends the whole process tree: npm .cmd wrappers make the real CLI a grandchild."""
        pid = self.proc.pid
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)  # ptyprocess starts the child in its own session
            except OSError:
                pass
        try:
            self.proc.close()  # unblocks the reader on platforms where the pty stays open
        except Exception:
            pass
