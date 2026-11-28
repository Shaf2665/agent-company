# Sign-in for coding agents: commands, status, the terminal session and its websocket. Needs no database.
# Run: python -m pytest tests/test_signin.py -n 0
import os
import re
import subprocess
import sys
import time

import pytest

import cli
import signin

ECHO = "import sys; print('ready', flush=True); line = input(); print('got:' + line, flush=True)"


def wait_for(cond, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def text(s):
    return bytes(s.buf).decode("utf-8", "replace")


def alive(pid):
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie still answers kill(0): count it as gone
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


@pytest.fixture(autouse=True)
def fresh():
    signin.clear_cache()
    yield
    s = signin.CURRENT if hasattr(signin, "CURRENT") else None
    if s:
        s.kill()
        signin.CURRENT = None


# ---------- commands and status ----------
@pytest.mark.parametrize("vendor,code,out,want", [
    ("claude_code", 0, '{"loggedIn": true, "authMethod": "claude.ai"}', "signed_in"),
    ("claude_code", 1, '{"loggedIn": false}', "signed_out"),
    ("claude_code", 0, "not json", "unknown"),
    ("codex", 0, "Logged in using ChatGPT", "signed_in"),
    ("codex", 1, "Not logged in", "signed_out"),
    ("cursor", 0, "✓ Logged in as a@b.c", "signed_in"),
    ("cursor", 1, "Not logged in", "signed_out"),
    ("cursor", 1, "boom", "unknown"),
    ("copilot", 0, "Logged in", "unknown"),
    ("antigravity", 0, "Logged in", "unknown"),
    ("codex", 2, "garbage", "unknown"),
])
def test_parse_status(vendor, code, out, want):
    assert signin.parse_status(vendor, code, out) == want


def test_login_commands_fixed(monkeypatch):
    assert signin.LOGIN == {
        "claude_code": (["auth", "login"], {}),
        "codex": (["login", "--device-auth"], {}),
        "copilot": (["login", "--device-code"], {}),
        "cursor": (["login"], {"NO_OPEN_BROWSER": "1"}),
        "antigravity": (["--mode", "plan", "--sandbox"], {}),
    }
    assert signin.command("aider") is None
    monkeypatch.setattr(cli, "_which", lambda v: "/bin/" + v)
    assert signin.command("codex") == (["/bin/codex", "login", "--device-auth"], {})
    monkeypatch.setattr(cli, "_which", lambda v: None)
    assert signin.command("codex") is None


def test_status_timeout_is_unknown(monkeypatch):
    monkeypatch.setattr(cli, "_which", lambda v: "exe")

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("exe", 15)
    monkeypatch.setattr(cli, "_exec", slow)
    assert signin.status("codex") == "unknown"
    monkeypatch.setattr(cli, "_which", lambda v: None)
    assert signin.status("codex") == "unknown"


def test_status_reads_stderr(monkeypatch):
    monkeypatch.setattr(cli, "_which", lambda v: "exe")
    monkeypatch.setattr(cli, "_exec", lambda *a, **k: (0, "", "Logged in using ChatGPT"))
    assert signin.status("codex") == "signed_in"


def test_statuses_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_which", lambda v: "exe" if v in ("codex", "copilot") else None)
    monkeypatch.setattr(cli, "_exec", lambda argv, *a, **k: calls.append(argv) or (0, "Logged in", ""))
    assert signin.statuses() == {"codex": "signed_in", "copilot": "unknown"}
    signin.statuses()
    assert len(calls) == 1
    signin.clear_cache()
    signin.statuses()
    assert len(calls) == 2


# ---------- the terminal session ----------
def test_session_relays_output_and_input():
    s = signin.Session("codex", [sys.executable, "-c", ECHO], {})
    assert wait_for(lambda: "ready" in text(s)), text(s)
    s.write(b"hi\r")
    assert wait_for(lambda: s.exit_code is not None), text(s)
    assert "got:hi" in text(s) and s.exit_code == 0


def test_session_keeps_split_utf8():
    # POSIX: raw bytes cut mid-character reach the pty, so our decoder must join them. Windows: pywinpty hands us str,
    # and Python's console writer stalls on half a character, so the child writes whole characters there.
    prog = ("import sys, os; b = ('✓' * 1000).encode(); o = sys.stdout.buffer\n"
            "for i in range(0, len(b), 7):\n    o.write(b[i:i + 7]); o.flush()\n") if os.name != "nt" else \
        "import sys\nfor i in range(0, 1000, 7):\n    sys.stdout.write('✓' * min(7, 1000 - i)); sys.stdout.flush()\n"
    s = signin.Session("codex", [sys.executable, "-c", prog], {})
    assert wait_for(lambda: s.exit_code is not None)
    out = text(s)
    assert out.count("✓") == 1000 and "�" not in out


def test_ctrl_space_reaches_program():
    prog = "import sys; print('ready', flush=True); line = sys.stdin.readline(); print('ord:%d' % ord(line[0]), flush=True)"
    s = signin.Session("codex", [sys.executable, "-c", prog], {})
    assert wait_for(lambda: "ready" in text(s))
    s.write(b"\x00\r")
    assert wait_for(lambda: "ord:" in text(s)), text(s)
    assert "ord:0" in text(s)


def test_kill_ends_process_tree():
    prog = ("import subprocess, sys, os, time\n"
            "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "print('pids:%d:%d' % (os.getpid(), c.pid), flush=True); time.sleep(60)\n")
    s = signin.Session("codex", [sys.executable, "-c", prog], {})
    assert wait_for(lambda: re.search(r"pids:\d+:\d+", text(s))), text(s)
    parent, child = map(int, re.search(r"pids:(\d+):(\d+)", text(s)).groups())
    assert alive(child)
    s.kill()
    assert wait_for(lambda: not alive(parent) and not alive(child), 10)


def test_replay_is_capped(monkeypatch):
    monkeypatch.setattr(signin, "REPLAY", 1000)
    prog = "print('x' * 5000, flush=True); print('END', flush=True)"
    s = signin.Session("codex", [sys.executable, "-c", prog], {})
    assert wait_for(lambda: s.exit_code is not None)
    assert len(s.buf) <= 1000 and "END" in text(s)


# ---------- the API ----------
import json  # noqa: E402

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

import auth  # noqa: E402

HOST = {"host": "localhost:8001"}
LOCAL = {**HOST, "origin": "http://localhost:8001"}


def client(tmp_path, monkeypatch, prog=ECHO, password=False):
    a = auth.Auth(tmp_path)
    if password:
        auth.write_auth(tmp_path, "correct horse battery")
    monkeypatch.setattr(signin, "command", lambda v: ([sys.executable, "-c", prog], {}) if v in signin.LOGIN else None)
    app = FastAPI()
    app.include_router(signin.router())
    auth.protect(app, a, {})
    return TestClient(app, base_url="http://localhost:8001")


def read_until(w, pred):
    out, texts = b"", []
    while not pred(out.decode("utf-8", "replace"), texts):
        m = w.receive()
        assert m["type"] != "websocket.close", (m, out)
        if m.get("bytes") is not None:
            out += m["bytes"]
        elif m.get("text") is not None:
            texts.append(json.loads(m["text"]))
    return out.decode("utf-8", "replace"), texts


def close_code(c, url, headers=LOCAL):
    """The close code, whether the middleware refused before accepting (other sites) or the endpoint after."""
    try:
        with c.websocket_connect(url, headers=headers) as w:
            m = w.receive()
            assert m["type"] == "websocket.close", m
            return m["code"]
    except WebSocketDisconnect as e:
        return e.code


def test_ws_relays_and_exits(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    with c.websocket_connect("/api/cli/signin/codex", headers=LOCAL) as w:
        read_until(w, lambda o, t: "ready" in o)
        w.send_text(json.dumps({"type": "resize", "cols": 80, "rows": 24}))
        w.send_bytes(b"hi\r")
        out, texts = read_until(w, lambda o, t: t)
        assert "got:hi" in out and texts == [{"type": "exit", "code": 0}]
    assert wait_for(lambda: signin.CURRENT is None, 5)


def test_ws_foreign_origin(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    assert close_code(c, "/api/cli/signin/codex", {**HOST, "origin": "http://evil.com"}) == 4403
    assert close_code(c, "/api/cli/signin/codex", HOST) == 4403
    assert signin.CURRENT is None


def test_dev_server_origin_accepted(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOS_DEV_ORIGIN", "http://localhost:3000")  # set by agentos start --dev
    c = client(tmp_path, monkeypatch)
    with c.websocket_connect("/api/cli/signin/codex", headers={**HOST, "origin": "http://localhost:3000"}) as w:
        read_until(w, lambda o, t: "ready" in o)


def test_ws_unknown_vendor(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    assert close_code(c, "/api/cli/signin/aider") == 4400


def test_ws_other_agent_busy(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    with c.websocket_connect("/api/cli/signin/codex", headers=LOCAL) as w:
        read_until(w, lambda o, t: "ready" in o)
        assert close_code(c, "/api/cli/signin/cursor") == 4409


def test_reattach_replays(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    with c.websocket_connect("/api/cli/signin/codex", headers=LOCAL) as w:
        read_until(w, lambda o, t: "ready" in o)
    first = signin.CURRENT
    with c.websocket_connect("/api/cli/signin/codex", headers=LOCAL) as w:
        m = w.receive()
        assert b"ready" in m["bytes"] and signin.CURRENT is first
        w.send_bytes(b"again\r")
        out, texts = read_until(w, lambda o, t: t)
        assert "got:again" in out and texts[-1]["code"] == 0


def test_reattach_after_exit_gets_exit_frame(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch, prog="import time; print('ready', flush=True); time.sleep(1.5); print('bye', flush=True)")
    with c.websocket_connect("/api/cli/signin/codex", headers=LOCAL) as w:
        read_until(w, lambda o, t: "ready" in o)
    s = signin.CURRENT
    assert wait_for(lambda: s.exit_code is not None)
    with c.websocket_connect("/api/cli/signin/codex", headers=LOCAL) as w:
        out, texts = read_until(w, lambda o, t: t)
        assert "bye" in out and texts == [{"type": "exit", "code": 0}]


def test_grace_kills_unattended(tmp_path, monkeypatch):
    monkeypatch.setattr(signin, "GRACE", 1)
    c = client(tmp_path, monkeypatch)
    with c.websocket_connect("/api/cli/signin/codex", headers=LOCAL) as w:
        read_until(w, lambda o, t: "ready" in o)
    s = signin.CURRENT
    assert wait_for(lambda: signin.CURRENT is None, 5)
    assert wait_for(lambda: not alive(s.proc.pid), 5)


def test_password_ws_needs_cookie(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch, password=True)
    with pytest.raises(WebSocketDisconnect) as e:
        with c.websocket_connect("/api/cli/signin/codex", headers=LOCAL) as w:
            w.receive()
    assert e.value.code == 4401 and signin.CURRENT is None


def test_cli_auth_lists_installed(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    monkeypatch.setattr(signin, "statuses", lambda: {"codex": "signed_in"})
    assert c.get("/api/cli/auth").json() == [{"vendor": "codex", "label": "OpenAI Codex", "status": "signed_in"}]


def test_close_message_ends_session(tmp_path, monkeypatch):
    # closing the dialog on purpose ends the CLI; a dropped phone socket does not (see the grace test)
    c = client(tmp_path, monkeypatch)
    with c.websocket_connect("/api/cli/signin/codex", headers=LOCAL) as w:
        read_until(w, lambda o, t: "ready" in o)
        s = signin.CURRENT
        w.send_text(json.dumps({"type": "close"}))
        assert wait_for(lambda: signin.CURRENT is None and not alive(s.proc.pid), 10)


def test_ctrl_c_reaches_program():
    # On Windows a backend started in its own process group passes "ignore Ctrl+C" on to every child,
    # so without a fix the owner could never cancel a sign-in
    s = signin.Session("codex", [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"], {})
    assert wait_for(lambda: "ready" in text(s))
    s.write(b"\x03")
    assert wait_for(lambda: s.exit_code is not None, 10), text(s)
    assert "KeyboardInterrupt" in text(s)


def test_other_localhost_port_refused(tmp_path, monkeypatch):
    # an app an agent built, running on localhost:3000, must not drive a sign-in on an install without a password
    monkeypatch.delenv("AGENTOS_DEV_ORIGIN", raising=False)
    c = client(tmp_path, monkeypatch)
    for origin in ("http://localhost:3000", "http://localhost:5173", "http://127.0.0.1:9000"):
        assert close_code(c, "/api/cli/signin/codex", {**HOST, "origin": origin}) == 4403, origin
    monkeypatch.setenv("AGENTOS_DEV_ORIGIN", "http://localhost:3000")
    assert close_code(c, "/api/cli/signin/codex", {**HOST, "origin": "http://localhost:5173"}) == 4403


def test_proxy_that_rewrites_host_is_accepted(tmp_path, monkeypatch):
    # nginx's proxy_pass sends Host: 127.0.0.1:8001; the browser's Sec-Fetch-Site still says same-origin
    c = client(tmp_path, monkeypatch)
    hdr = {"host": "127.0.0.1:8001", "origin": "https://agents.example.com", "sec-fetch-site": "same-origin"}
    with c.websocket_connect("/api/cli/signin/codex", headers=hdr) as w:
        read_until(w, lambda o, t: "ready" in o)
    signin.CURRENT.kill()
    signin.CURRENT = None
    assert close_code(c, "/api/cli/signin/codex", {**hdr, "sec-fetch-site": "same-site"}) == 4403
