# Unit tests for cli.py against real captured CLI output. Run: python -m pytest tests/test_cli.py -n 0
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
import cli

FIX = Path(__file__).parent / "fixtures" / "cli"
FORBIDDEN = {"--force", "-f", "--yolo", "--allow-all-tools", "--dangerously-skip-permissions", "--yes-always"}
NASTY = ('He said "hi" & it\'s 100% <ok>\nline two é ✓\n' * 1200)[:50000]


def fx(name):
    return (FIX / f"{name}.txt").read_text(encoding="utf-8")


def test_which_finds_user_local_bin(tmp_path, monkeypatch):
    # agy's Linux installer puts it in ~/.local/bin, which a background service may not have on its PATH
    local = tmp_path / ".local" / "bin"
    local.mkdir(parents=True)
    exe = local / ("agy.exe" if sys.platform == "win32" else "agy")
    exe.write_text("")
    exe.chmod(0o755)
    real = shutil.which
    monkeypatch.setattr(cli.shutil, "which", lambda name, path=None: None if path is None else real(name, path=path))
    monkeypatch.setattr(cli.os.path, "expanduser", lambda p: p.replace("~", str(tmp_path)))
    assert Path(cli._which("antigravity")).resolve() == exe.resolve()
    assert cli._which("codex") is None


def test_antigravity_is_agy_only():
    import catalog
    import connector_agent
    assert catalog.VENDORS["antigravity"]["cli"] == "agy"
    assert cli.EXES["antigravity"] == ["agy"] and connector_agent.CLIS["antigravity"] == ["agy"]
    assert connector_agent.command("antigravity", "/home/u/.local/bin/agy", "default", "hi") == [
        "/home/u/.local/bin/agy", "--settings", '{"useG1Credits": false}', "-p=hi"]


def test_parse_claude_code():
    r = cli.parse("claude_code", fx("claude_code"))
    assert r["text"] == "OK" and r["tokens"] == 44054 and r["error"] is None and r["limit_hit"] is False
    assert [(w["key"], w["label"], w["used_pct"]) for w in r["windows"]] == [("five_hour", "5-hour", 21), ("seven_day", "Weekly", 64)]
    assert r["windows"][0]["resets_at"].startswith("2026-11-14T")


def test_parse_claude_rejected():
    out = fx("claude_code").replace('"utilization": 0.21, "resetsAt": 1794663000, "status": "allowed"',
                                    '"utilization": 1, "resetsAt": 1794663000, "status": "rejected"')
    r = cli.parse("claude_code", out)
    assert r["limit_hit"] is True and r["windows"][0]["used_pct"] == 100


def test_parse_codex(tmp_path):
    day = tmp_path / "sessions" / "2026" / "11" / "14"
    day.mkdir(parents=True)
    shutil.copy(FIX / "codex_rollout.txt", day / "rollout-2026-11-14T14-22-39-01a1d942-3a90-78b0-a803-c855c0214fdc.jsonl")
    r = cli.parse("codex", fx("codex"), codex_home=str(tmp_path))
    assert r["text"] == "OK" and r["tokens"] == 23275 and r["plan"] == "plus"
    assert [(w["label"], w["used_pct"]) for w in r["windows"]] == [("Weekly", 41)]


def test_parse_codex_without_rollout(tmp_path):
    r = cli.parse("codex", fx("codex"), codex_home=str(tmp_path))
    assert r["text"] == "OK" and r["windows"] is None


def test_parse_copilot():
    r = cli.parse("copilot", fx("copilot"))
    assert r["text"] == "OK" and r["requests"] == 1 and r["error"] is None


def test_parse_antigravity():
    r = cli.parse("antigravity", fx("antigravity"))
    assert r["text"] == "OK" and r["tokens"] == 12882 and r["error"] is None


def test_parse_cursor():
    r = cli.parse("cursor", fx("cursor"))
    assert r["text"] == "OK" and r["tokens"] == 12802 and r["error"] is None


@pytest.mark.parametrize("vendor", cli.VENDORS_CLI)
def test_parse_ignores_noise(vendor):
    for out in ("", "garbage\n{not json\n[1, 2]\n\"str\"\n"):
        r = cli.parse(vendor, out)
        assert r["text"] == "" and r["limit_hit"] is False


def test_build_commands():
    assert cli.build("claude_code", "claude", "haiku", "hi") == (
        ["claude", "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "plan", "--setting-sources", "project",
         "--strict-mcp-config", "--disable-slash-commands", "--model", "haiku"], "hi")
    assert cli.build("codex", "codex", None, "hi") == (
        ["codex", "exec", "--json", "--skip-git-repo-check", "-s", "read-only", "-"], "hi")
    assert cli.build("codex", "codex", "gpt-6-luna", "hi")[0][-3:] == ["-m", "gpt-6-luna", "-"]
    assert cli.build("copilot", "copilot", "default", "hi") == (["copilot", "--output-format", "json", "-s"], "hi")
    assert cli.build("antigravity", "agy", "m1", "hi") == (
        ["agy", "--output-format", "stream-json", "--input-format", "stream-json", "--mode", "plan",
         "--settings", '{"useG1Credits": false}', "--model", "m1"],
        '{"event": "user", "message": {"content": "hi"}}\n')
    assert cli.build("cursor", "cursor-agent", "auto", "hi") == (
        ["cursor-agent", "-p", "--mode", "ask", "--trust", "--output-format", "stream-json", "--model", "auto"], "hi")


@pytest.mark.parametrize("vendor", cli.VENDORS_CLI)
def test_build_is_read_only_and_keeps_prompt(vendor):
    argv, stdin = cli.build(vendor, "exe", "default", NASTY)
    assert not FORBIDDEN & set(argv)
    assert not any(NASTY[:40] in a for a in argv)  # the prompt never reaches the command line
    if vendor == "antigravity":
        assert json.loads(stdin) == {"event": "user", "message": {"content": NASTY}} and stdin.count("\n") == 1
    else:
        assert stdin == NASTY


def fake_exec(code=0, out="", err=""):
    return lambda *a, **k: (code, out, err)


def test_run_timeout(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda n: "exe")

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("exe", 1)
    monkeypatch.setattr(cli, "_exec", boom)
    r = cli.run("codex", "default", "hi", timeout=1)
    assert r["ok"] is False and "timed out" in r["error"]


def test_exec_timeout_kills_the_whole_process_tree():
    # like a .cmd shim: the parent exits or is killed, a child keeps the pipes open
    child = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    start = time.time()
    with pytest.raises(subprocess.TimeoutExpired):
        cli._exec([sys.executable, "-c", child], None, 2)
    assert time.time() - start < 20


def test_run_noauth(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda n: "exe")
    monkeypatch.setattr(cli, "_exec", fake_exec(1, "", fx("cursor_noauth")))
    r = cli.run("cursor", "default", "hi")
    assert r["ok"] is False and "Authentication required" in r["error"] and r["limit_hit"] is False


def test_run_limit_phrase(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda n: "exe")
    monkeypatch.setattr(cli, "_exec", fake_exec(1, "", "You've hit your usage limit. Try again at 5pm."))
    assert cli.run("cursor", "default", "hi")["limit_hit"] is True


def test_run_plain_failure_is_not_a_limit(monkeypatch):
    # raw JSON is full of numbers and words that look like limit signals; only the CLI's error text counts
    out = '{"type":"result","is_error":true,"result":"Unknown model: nope","duration_ms":4291,"note":"quota 429 rate"}\n'
    monkeypatch.setattr(cli.shutil, "which", lambda n: "exe")
    monkeypatch.setattr(cli, "_exec", fake_exec(1, out, ""))
    r = cli.run("claude_code", "default", "hi")
    assert r["ok"] is False and r["error"] == "Unknown model: nope" and r["limit_hit"] is False


@pytest.mark.parametrize("model", ["x&calc", "a b", "-rf", "m;rm", "a|b", 'a"b', "a%PATH%", "x`y", "a,b", "(x)"])
def test_run_rejects_unsafe_model_names(monkeypatch, model):
    monkeypatch.setattr(cli.shutil, "which", lambda n: "exe")
    monkeypatch.setattr(cli, "_exec", lambda *a, **k: pytest.fail("the CLI must not be started"))
    r = cli.run("codex", model, "hi")
    assert r["ok"] is False and "not a valid model name" in r["error"]


def test_listed_model_names_are_accepted():
    for m in ["haiku", "gpt-6.1-sol", "claude-opus-5-thinking-high-fast", "gemini-3.8-flash-high", "anthropic/claude-sonnet-4-5", "gpt-5.3-codex"]:
        assert cli.MODEL_RE.match(m)


def test_script_wrapper_is_safe_because_the_prompt_goes_on_stdin(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.shutil, "which", lambda n, path=None: "C:/x/agy.CMD")
    monkeypatch.setattr(cli, "_exec", lambda argv, stdin=None, *a, **k: seen.update(argv=argv, stdin=stdin) or (0, "", ""))
    cli.run("antigravity", "default", "hi & calc")
    assert not any("calc" in a for a in seen["argv"]) and "hi & calc" in seen["stdin"]


@pytest.mark.parametrize("vendor,out", [
    ("claude_code", '{"type":"rate_limit_event","rate_limit_info":"oops"}\n{"type":"result","result":["a"],"usage":"x"}'),
    ("claude_code", '{"type":"rate_limit_event","rate_limit_info":{"unifiedWindows":{"five_hour":{"utilization":"x","resetsAt":"soon"}}}}'),
    ("codex", '{"type":"item.completed","item":"text"}\n{"type":"turn.completed","usage":[1]}'),
    ("copilot", '{"type":"assistant.message","data":{"content":5}}\n{"type":"result","usage":7}'),
    ("antigravity", '{"event":"result","result":{"response":3,"usage":"x"}}'),
    ("cursor", '{"type":"result","result":{"a":1},"usage":[]}'),
])
def test_run_survives_unexpected_output_shapes(monkeypatch, vendor, out):
    monkeypatch.setattr(cli.shutil, "which", lambda n: "exe")
    monkeypatch.setattr(cli, "_exec", fake_exec(0, out, ""))
    r = cli.run(vendor, "default", "hi")
    assert r["ok"] is False and r["error"]


def test_detect_never_publishes_a_partial_list(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_cache", None)
    monkeypatch.setattr(cli, "_which", lambda v: "exe")
    monkeypatch.setattr(cli, "_models", lambda v, e: seen.append(cli._cache) or ["default"])
    assert len(cli.detect(refresh=True)) == 5 and all(c is None for c in seen)


def test_run_not_installed(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda n, path=None: None)
    r = cli.run("copilot", "default", "hi")
    assert r["ok"] is False and "not installed" in r["error"]


def test_run_unknown_vendor():
    assert cli.run("aider", "default", "hi")["ok"] is False


def test_stop_kills_a_running_exec():
    import threading
    out = {}
    th = threading.Thread(target=lambda: out.setdefault("r", cli._exec([sys.executable, "-c", "import time; time.sleep(60)"], None, 120, None, key="t1")))
    start = time.time()
    th.start()
    for _ in range(100):
        if "t1" in cli._procs:
            break
        time.sleep(0.05)
    assert cli.stop("t1") is True
    th.join(15)
    assert not th.is_alive() and time.time() - start < 15
    assert cli.stop("nope") is False


def test_stopped_run_reports_it(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda n, path=None: "exe")

    def stopped(argv, stdin=None, timeout=30, cwd=None, key=None):
        cli._stopped.add(key)
        return -9, "", ""
    monkeypatch.setattr(cli, "_exec", stopped)
    r = cli.run("codex", "default", "hi", key="t9")
    assert r["ok"] is False and r["stopped"] is True and "Stopped" in r["error"] and "t9" not in cli._stopped


def test_task_runs_reuse_one_emptied_folder_per_agent(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setenv("AGENTOS_WORKDIR", str(tmp_path))
    monkeypatch.setattr(cli.shutil, "which", lambda n, path=None: "exe")

    def record(argv, stdin=None, timeout=30, cwd=None, key=None):
        seen.append(cwd)
        if Path(cwd).parent.name == "runs":
            assert os.listdir(cwd) == []  # emptied before each run
            Path(cwd, "leftover.txt").write_text("x")
        return 0, "", ""
    monkeypatch.setattr(cli, "_exec", record)
    cli.run("codex", "default", "hi", folder="agent1")
    cli.run("codex", "default", "hi", folder="agent1")
    assert seen == [str(tmp_path / "runs" / "agent1")] * 2
    cli.run("codex", "default", "hi")  # chat and planning: the shared work folder, as before
    assert seen[-1] == str(tmp_path)


def test_antigravity_never_spends_ai_credits():
    argv, stdin = cli.build("antigravity", "agy", "default", "hi")
    i = argv.index("--settings")
    assert json.loads(argv[i + 1]) == {"useG1Credits": False}
    assert json.loads(stdin)["message"]["content"] == "hi"
    assert "antigravity" in cli.LIVE


@pytest.mark.parametrize("err", ["RESOURCE_EXHAUSTED: quota", "Your AI credits balance is too low to continue.",
                                 "You have exhausted your capacity on this model", "weekly quota reached"])
def test_antigravity_limit_words(monkeypatch, err):
    monkeypatch.setattr(cli.shutil, "which", lambda n, path=None: "exe")
    monkeypatch.setattr(cli, "_exec", lambda *a, **k: (1, "", err))
    assert cli.run("antigravity", "default", "hi")["limit_hit"] is True


def test_unknown_credit_setting_is_reported_as_unconfirmed(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda n, path=None: "exe")
    monkeypatch.setattr(cli, "_exec", lambda *a, **k: (1, "", 'Error: --settings: unknown setting "useG1Credits"'))
    r = cli.run("antigravity", "default", "hi")
    assert r["ok"] is False and r["credits_unconfirmed"] is True


def test_connector_antigravity_never_spends_credits():
    import connector_agent
    argv = connector_agent.command("antigravity", "/u/agy", "default", "hi")
    assert json.loads(argv[argv.index("--settings") + 1]) == {"useG1Credits": False}


def test_non_cli_antigravity_agents_keep_a_token_plan():
    import catalog
    assert all(limit >= 50000 for limit, _ in catalog.VENDORS["antigravity"]["plans"].values())
