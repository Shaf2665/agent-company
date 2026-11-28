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
from urllib.parse import urlsplit

import auth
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
        self._listener, self._lock, self.finished = None, threading.Lock(), False
        full_env = {**os.environ, **env}
        if os.name == "nt":
            from winpty import PtyProcess
            # A backend started in its own process group (agentos start, services) ignores Ctrl+C, and children inherit
            # that: the owner could not cancel a sign-in. Clear it so the CLI gets Ctrl+C from its terminal.
            import ctypes
            ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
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
                self.finished = True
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
        """Makes `fn` the listener and returns (output so far, finished), atomically, so nothing is lost or sent twice.
        A listener it replaces (an old socket from a phone that dropped) is called with False."""
        with self._lock:
            old, self._listener = self._listener, fn
            if old:
                old(False)
            return bytes(self.buf), self.finished

    def detach(self, fn):
        with self._lock:
            if self._listener is fn:
                self._listener, self.detached_at = None, time.time()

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


# ---------- one session at a time, and its websocket ----------
CURRENT = None
_registry = threading.Lock()
WATCH_TICK = 0.5


def _finish(s):
    global CURRENT
    with _registry:
        if CURRENT is s:
            CURRENT = None


def _watch(s):
    """Ends a session after MAX_LIFE, or GRACE seconds with nobody attached (also an exited one nobody came back for)."""
    while CURRENT is s:
        time.sleep(WATCH_TICK)
        now = time.time()
        if now - s.started > MAX_LIFE or (s._listener is None and now - s.detached_at > GRACE):
            s.kill()
            _finish(s)
            return


def open_session(vendor):
    """The session for `vendor` (a running one is re-attached), or a close code: 4400 unknown or not installed,
    4409 another agent's sign-in is open."""
    global CURRENT
    if vendor not in LOGIN:
        return 4400
    with _registry:
        s = CURRENT
        if s is not None and s.vendor == vendor:
            return s
        if s is not None and not s.finished:
            return 4409
        cmd = command(vendor)
        if not cmd:
            return 4400
        CURRENT = Session(vendor, *cmd)
        threading.Thread(target=_watch, args=(CURRENT,), daemon=True).start()
        return CURRENT


def origin_ok(scope):
    """The handshake must come from the dashboard's own page: Origin equals Host (or the proxy's X-Forwarded-Host), or
    the browser says same-origin (a proxy that rewrites Host), or it is the dev server that `agentos start --dev` names.
    Any other page on this machine (an app an agent built, on localhost:3000) is refused."""
    origin = auth._header(scope, b"origin")
    if not origin:
        return False
    try:
        netloc = urlsplit(origin).netloc
    except ValueError:
        return False
    host = auth._header(scope, b"host")
    if netloc and netloc in (host, auth._header(scope, b"x-forwarded-host")):
        return True
    if auth._header(scope, b"sec-fetch-site") == "same-origin":  # set by the browser; page script cannot forge it
        return True
    return origin == os.environ.get("AGENTOS_DEV_ORIGIN") and auth.loopback_host(host)


def router():
    import asyncio

    from fastapi import APIRouter, WebSocket

    import catalog

    r = APIRouter(prefix="/api/cli")

    @r.get("/auth")
    async def agent_accounts():
        found = await asyncio.to_thread(statuses)
        return [{"vendor": v, "label": catalog.VENDORS[v]["label"], "status": st} for v, st in found.items()]

    @r.websocket("/signin/{vendor}")
    async def signin_socket(websocket: WebSocket, vendor: str):
        await websocket.accept()  # refuse after accepting, so the browser sees the code
        if not origin_ok(websocket.scope):
            return await websocket.close(4403)
        s = await asyncio.to_thread(open_session, vendor)
        if isinstance(s, int):
            return await websocket.close(s)
        loop, queue = asyncio.get_running_loop(), asyncio.Queue()

        def on_output(data):
            loop.call_soon_threadsafe(queue.put_nowait, data)

        so_far, finished = s.listen(on_output)
        if finished:
            queue.put_nowait(None)

        async def send():
            if so_far:
                await websocket.send_bytes(so_far)
            while True:
                data = await queue.get()
                if data is False:  # a newer socket took over
                    return await websocket.close(4000)
                if data is None:
                    break
                await websocket.send_bytes(data)
            await websocket.send_text(json.dumps({"type": "exit", "code": s.exit_code}))
            _finish(s)
            await websocket.close()

        async def receive():
            while True:
                msg = await websocket.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:
                    s.write(msg["bytes"])
                elif msg.get("text"):
                    try:
                        m = json.loads(msg["text"])
                    except ValueError:
                        continue
                    if isinstance(m, dict) and m.get("type") == "resize":
                        s.resize(m.get("cols"), m.get("rows"))
                    elif isinstance(m, dict) and m.get("type") == "close":  # the owner closed the dialog
                        await asyncio.to_thread(s.kill)
                        _finish(s)
                        return

        tasks = [asyncio.create_task(send()), asyncio.create_task(receive())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            s.detach(on_output)

    return r
