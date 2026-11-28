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
