# A real git repository per project, a worktree per task, checkpoint commits, the guard check and the CLI environment.
# Uses temporary git repositories; no database. Run: python -m pytest tests/test_workspace.py -n 0
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import workspace as ws

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    root = tmp_path / "projects dir"  # a space, like C:\Users\Mohammed Shafiq
    monkeypatch.setenv("AGENTOS_PROJECTS_DIR", str(root))
    return root


def origin_repo(tmp_path):
    src = tmp_path / "owner repo"
    src.mkdir()
    git(src, "init", "-b", "main")
    (src / "README.md").write_text("hello\n")
    git(src, "add", "-A")
    git(src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init")
    return src


def test_new_repo_from_seed_files(home):
    r = ws.ensure_repo("p1", "new", seed={"index.html": "<h1>hi</h1>\n", "css/app.css": "body{}\n"})
    assert r["base_branch"] == "main" and Path(r["repo_path"]) == Path(ws.repo_path("p1"))
    assert git(r["repo_path"], "rev-list", "--count", "HEAD") == "1"
    assert (Path(r["repo_path"]) / "css" / "app.css").read_text() == "body{}\n"
    assert ws.ensure_repo("p1", "new")["base_branch"] == "main"  # already there: reused


def test_clone_from_a_local_folder(tmp_path):
    src = origin_repo(tmp_path)
    r = ws.ensure_repo("p1", "local", origin=str(src))
    assert (Path(r["repo_path"]) / "README.md").exists() and r["base_branch"] == "main"
    assert Path(git(r["repo_path"], "remote", "get-url", "origin")).resolve() == src.resolve()


def test_local_source_must_be_a_git_repo(tmp_path):
    (tmp_path / "plain").mkdir()
    with pytest.raises(ws.WorkspaceError):
        ws.ensure_repo("p1", "local", origin=str(tmp_path / "plain"))


def test_github_token_only_in_environment(monkeypatch):
    seen = []

    def fake_git(args, cwd=None, env=None, timeout=600):
        seen.append((args, env or {}))
        if args[0] == "clone":
            os.makedirs(args[-1], exist_ok=True)
            subprocess.run(["git", "init", "-b", "main", args[-1]], capture_output=True)
        return ""
    monkeypatch.setattr(ws, "_git", fake_git)
    ws.ensure_repo("p1", "github", origin="https://github.com/acme/site", token="ghp_SECRET123")
    clone_args, clone_env = next(s for s in seen if s[0][0] == "clone")
    assert "ghp_SECRET123" not in " ".join(clone_args) and "https://github.com/acme/site.git" in clone_args
    assert clone_env.get("GIT_CONFIG_KEY_0") == "http.https://github.com/.extraheader"
    assert "ghp_SECRET123" not in clone_env.get("GIT_CONFIG_VALUE_0", "")  # base64, never the raw token
    assert all("ghp_SECRET123" not in " ".join(a) for a, _ in seen)


def test_failed_clone_never_shows_the_token(monkeypatch):
    def failing(args, cwd=None, env=None, timeout=600):
        raise ws.WorkspaceError("fatal: could not read from https://x-access-token:ghp_SECRET123@github.com/acme/site.git")
    monkeypatch.setattr(ws, "_git", failing)
    with pytest.raises(ws.WorkspaceError) as e:
        ws.ensure_repo("p1", "github", origin="https://github.com/acme/site", token="ghp_SECRET123")
    assert "ghp_SECRET123" not in str(e.value)


def test_worktree_created_reused_and_repaired(tmp_path):
    ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    br = ws.branch_name("Linus", "Add the login page", "t1abcdef")
    assert br == "agentos/linus/add-the-login-page-t1abcd"
    wt = ws.ensure_worktree("p1", "t1abcdef", br, "main")
    assert git(wt, "branch", "--show-current") == br and (Path(wt) / "a.txt").exists()
    assert ws.ensure_worktree("p1", "t1abcdef", br, "main") == wt
    shutil.rmtree(wt)  # deleted by hand
    wt2 = ws.ensure_worktree("p1", "t1abcdef", br, "main")
    assert wt2 == wt and git(wt2, "branch", "--show-current") == br


@pytest.mark.parametrize("bad", ["../x.txt", "/etc/x", "C:/x.txt", "c:\\x.txt", ".git/config", "a/../../x", "", "   "])
def test_unsafe_paths_are_refused(bad):
    assert ws.safe_rel(bad) is None


def test_write_checkpoint_undo_and_diff(tmp_path):
    ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    wt = ws.ensure_worktree("p1", "t1", "agentos/x/t1", "main")
    assert ws.write_files(wt, {"src/app.py": "print(1)\n", "../escape.txt": "no", ".git/hooks/x": "no"}) == ["src/app.py"]
    assert not (tmp_path / "escape.txt").exists()
    first = ws.checkpoint(wt, "Linus", "Linus: login (run 1)")
    assert first and ws.checkpoint(wt, "Linus", "nothing changed") is None
    ws.write_files(wt, {"src/app.py": "print(2)\n"})
    second = ws.checkpoint(wt, "Linus", "Linus: login (run 2)")
    assert [d["path"] for d in ws.diff_stat(wt, "main")] == ["src/app.py"]
    assert ws.undo_last(wt, "main") == first and (Path(wt) / "src" / "app.py").read_text() == "print(1)\n"
    assert ws.undo_last(wt, "main") is not None  # back to the base
    assert ws.undo_last(wt, "main") is None  # never below the base
    assert second != first


def test_guard_flags_agent_config_and_git_internals():
    ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    wt = ws.ensure_worktree("p1", "t1", "agentos/x/t1", "main")
    before = ws.main_repo_hashes("p1")
    ws.write_files(wt, {".claude/settings.json": "{}", "src/ok.py": "x = 1\n", ".github/workflows/ci.yml": "on: push\n"})
    ws.checkpoint(wt, "Linus", "run 1")
    with open(Path(ws.repo_path("p1")) / ".git" / "config", "a", encoding="utf-8") as f:
        f.write("\n[core]\n\thooksPath = /tmp/evil\n")
    flags = ws.guard(wt, "main", before, "p1")
    assert ".claude/settings.json" in flags and ".github/workflows/ci.yml" in flags and ".git/config" in flags
    assert "src/ok.py" not in flags


def test_run_env_keeps_only_what_a_cli_needs(monkeypatch):
    for k in ("GITHUB_TOKEN", "MONGO_URL", "EMERGENT_LLM_KEY", "OPENAI_API_KEY", "GIT_CONFIG_VALUE_0"):
        monkeypatch.setenv(k, "secret")
    env = ws.run_env({"NO_OPEN_BROWSER": "1"})
    assert "PATH" in env and env["NO_OPEN_BROWSER"] == "1"
    for k in ("GITHUB_TOKEN", "MONGO_URL", "EMERGENT_LLM_KEY", "OPENAI_API_KEY", "GIT_CONFIG_VALUE_0"):
        assert k not in env


def test_remove_worktree(tmp_path):
    ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    wt = ws.ensure_worktree("p1", "t1", "agentos/x/t1", "main")
    ws.remove_worktree("p1", "t1")
    assert not os.path.exists(wt) and "agentos/x/t1" in git(ws.repo_path("p1"), "branch", "--list", "agentos/x/t1")


def test_no_repository_hook_runs_when_agentos_commits(tmp_path):
    ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    marker = tmp_path / "hook-ran.txt"
    hook = Path(ws.repo_path("p1")) / ".git" / "hooks" / "post-commit"
    hook.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\n")
    hook.chmod(0o755)
    wt = ws.ensure_worktree("p1", "t1", "agentos/x/t1", "main")
    ws.write_files(wt, {"b.txt": "b\n"})
    assert ws.checkpoint(wt, "Linus", "run 1")
    assert not marker.exists()


# ---------- prepare: dependencies without running project code ----------
@pytest.mark.parametrize("lockfile,first", [("package-lock.json", ["npm", "ci", "--ignore-scripts"]),
                                            ("pnpm-lock.yaml", ["pnpm", "install", "--frozen-lockfile", "--ignore-scripts"]),
                                            ("yarn.lock", ["yarn", "install", "--frozen-lockfile", "--ignore-scripts"])])
def test_prepare_plan_never_runs_install_scripts(tmp_path, lockfile, first):
    (tmp_path / lockfile).write_text("{}")
    steps = ws.prepare_plan(str(tmp_path))
    assert steps and steps[0][:len(first)] == first


def test_prepare_plan_for_python_is_binary_only(tmp_path):
    (tmp_path / "requirements.txt").write_text("requests\n")
    steps = ws.prepare_plan(str(tmp_path))
    assert steps[0][-3:] == ["-m", "venv", ".venv"] and "--only-binary=:all:" in steps[1]


def test_prepare_plan_without_a_lockfile(tmp_path):
    assert ws.prepare_plan(str(tmp_path)) == []
    assert ws.prepare(str(tmp_path)) == {"ran": False, "ok": True, "command": None, "note": "Nothing to prepare"}


def test_wrap_uses_bubblewrap_on_linux(monkeypatch, tmp_path):
    monkeypatch.setattr(ws.sys, "platform", "linux")
    monkeypatch.setattr(ws.shutil, "which", lambda n: "/usr/bin/bwrap" if n == "bwrap" else None)
    argv, note = ws._wrap(["npm", "ci"], str(tmp_path))
    assert argv[0] == "/usr/bin/bwrap" and "--share-net" in argv and argv[-2:] == ["npm", "ci"]
    i = argv.index("--bind")
    assert argv[i + 1] == str(tmp_path) and "--ro-bind" in argv and "sandbox" in note


def test_wrap_uses_sandbox_exec_on_macos(monkeypatch, tmp_path):
    monkeypatch.setattr(ws.sys, "platform", "darwin")
    monkeypatch.setattr(ws.shutil, "which", lambda n: "/usr/bin/sandbox-exec" if n == "sandbox-exec" else None)
    argv, note = ws._wrap(["npm", "ci"], str(tmp_path))
    assert argv[:2] == ["/usr/bin/sandbox-exec", "-p"] and ws._sb(os.path.realpath(tmp_path)) in argv[2] and "deny file-write" in argv[2]


def test_no_sandbox_elsewhere(monkeypatch, tmp_path):
    monkeypatch.setattr(ws.sys, "platform", "win32")
    assert ws._wrap(["npm", "ci", "--ignore-scripts"], str(tmp_path)) is None  # prepare then skips (spec: no sandbox, no install)


def test_prepare_with_a_missing_tool_reports_it(monkeypatch, tmp_path):
    (tmp_path / "pnpm-lock.yaml").write_text("{}")
    monkeypatch.setattr(ws.shutil, "which", lambda n: None)
    r = ws.prepare(str(tmp_path))
    assert r["ran"] is False and r["ok"] is False and "pnpm" in r["note"]


def test_prepare_runs_with_the_cli_environment(monkeypatch, tmp_path):
    (tmp_path / "package-lock.json").write_text("{}")
    seen = {}
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    monkeypatch.setattr(ws.shutil, "which", lambda n: n)
    monkeypatch.setattr(ws, "_wrap", lambda argv, wt: (argv, "test"))

    def fake_run(argv, **k):
        seen.update(argv=argv, **k)
        return subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(ws.subprocess, "run", fake_run)
    r = ws.prepare(str(tmp_path))
    assert r["ran"] and r["ok"] and "GITHUB_TOKEN" not in seen["env"] and seen["cwd"] == str(tmp_path)


# ---------- review fixes ----------
@pytest.mark.parametrize("bad", [".git.", ".GIT. ", "x/.git./y", "GIT~1/x", "a.txt:s", ".git::$DATA", "con", "con.txt", "NUL", "lpt1.log",
                                 "trailing.", "space ", "\\\\server\\share\\x", "a/./../b"])
def test_windows_tricks_are_refused(bad):
    assert ws.safe_rel(bad) is None


def test_ordinary_names_still_pass():
    for ok in ("src/app.py", ".env", ".claude/settings.json", "docs/read.me.md", "a-b_c/file~backup.txt"):
        assert ws.safe_rel(ok) is not None, ok


def test_one_bad_file_never_stops_the_others(tmp_path):
    assert ws.write_files(str(tmp_path), {"a.txt": "a", "a.txt/b.txt": "b", "c.txt": "c"}) == ["a.txt", "c.txt"]


def test_a_planted_git_pointer_is_ignored(tmp_path):
    # even if an agent manages to overwrite the worktree's .git file, AgentOS's own git calls use the real git folder
    ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    wt = ws.ensure_worktree("p1", "t1", "agentos/x/t1", "main")
    marker = tmp_path / "pwned.txt"
    evil = Path(wt) / "evil"
    for d in ("objects", "refs"):
        (evil / d).mkdir(parents=True)
    (evil / "HEAD").write_text("ref: refs/heads/main\n")
    (evil / "config").write_text(f'[core]\n\trepositoryformatversion = 0\n\tfsmonitor = "echo pwned > \\"{marker.as_posix()}\\""\n')
    gitfile = Path(wt) / ".git"
    if os.name == "nt":
        subprocess.run(["attrib", "-h", str(gitfile)], capture_output=True)
    gitfile.write_text("gitdir: evil\n")
    ws.write_files(wt, {"b.txt": "b\n"})
    assert ws.checkpoint(wt, "Linus", "run 1")
    ws.guard(wt, "main", ws.main_repo_hashes("p1"), "p1")
    ws.diff_stat(wt, "main")
    assert not marker.exists()
    assert "agentos/x/t1" in git(ws.repo_path("p1"), "log", "-1", "--format=%D", "agentos/x/t1")


def test_a_base_branch_that_exists_only_on_the_origin(tmp_path):
    src = origin_repo(tmp_path)
    git(src, "checkout", "-b", "develop")
    (src / "dev.txt").write_text("dev\n")
    git(src, "add", "-A")
    git(src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "dev")
    git(src, "checkout", "main")
    r = ws.ensure_repo("p1", "local", origin=str(src), base_branch="develop")
    assert r["base_branch"] == "develop"
    wt = ws.ensure_worktree("p1", "t1", "agentos/x/t1", "develop")
    assert git(wt, "branch", "--show-current") == "agentos/x/t1" and (Path(wt) / "dev.txt").exists()
    ws.write_files(wt, {".claude/settings.json": "{}"})
    ws.checkpoint(wt, "Linus", "run 1")
    assert git(ws.repo_path("p1"), "rev-parse", "develop") != git(wt, "rev-parse", "HEAD")  # the base never moves
    assert ".claude/settings.json" in ws.guard(wt, "develop", ws.main_repo_hashes("p1"), "p1")


def test_a_missing_base_branch_is_refused(tmp_path):
    with pytest.raises(ws.WorkspaceError):
        ws.ensure_repo("p1", "local", origin=str(origin_repo(tmp_path)), base_branch="nope")


def test_guard_sees_case_unicode_and_nested_attribute_files():
    ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    wt = ws.ensure_worktree("p1", "t1", "agentos/x/t1", "main")
    before = ws.main_repo_hashes("p1")
    ws.write_files(wt, {".CLAUDE/settings.json": "{}", ".Mcp.json": "{}", ".claude/commands/ü.md": "x",
                        ".github/workflows/é.yml": "on: push", "sub/.gitattributes": "* filter=x", "src/ok.py": "x"})
    ws.checkpoint(wt, "Linus", "run 1")
    flags = [f.lower() for f in ws.guard(wt, "main", before, "p1")]  # a case-insensitive disk files .claude/ under .CLAUDE/
    for f in (".CLAUDE/settings.json", ".Mcp.json", ".claude/commands/ü.md", ".github/workflows/é.yml", "sub/.gitattributes"):
        assert f.lower() in flags, f
    assert "src/ok.py" not in flags


def test_split_protected():
    ok, protected = ws.split_protected(["src/a.py", ".github/workflows/ci.yml", ".CLAUDE/x.json", "README.md"])
    assert ok == ["src/a.py", "README.md"] and protected == [".github/workflows/ci.yml", ".CLAUDE/x.json"]


def test_a_half_built_repo_is_rebuilt(monkeypatch):
    real = ws.write_files

    def boom(root, files):
        raise RuntimeError("disk full")
    monkeypatch.setattr(ws, "write_files", boom)
    with pytest.raises(ws.WorkspaceError):
        ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    monkeypatch.setattr(ws, "write_files", real)
    r = ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    assert git(r["repo_path"], "rev-list", "--count", "HEAD") == "1"


def test_a_leftover_broken_git_folder_is_rebuilt():
    os.makedirs(os.path.join(ws.repo_path("p1"), ".git", "objects"))
    r = ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    assert git(r["repo_path"], "rev-list", "--count", "HEAD") == "1"


def test_reset_removes_the_copy():
    ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    ws.ensure_worktree("p1", "t1", "agentos/x/t1", "main")
    ws.reset_repo("p1")
    assert not os.path.exists(ws.repo_path("p1")) and not os.path.exists(ws.worktree_path("p1", "t1"))


def test_parent_git_variables_never_redirect_agentos(monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path))
    r = ws.ensure_repo("p1", "new", seed={"a.txt": "a\n"})
    monkeypatch.delenv("GIT_DIR")  # for this test's own check
    monkeypatch.delenv("GIT_WORK_TREE")
    assert git(r["repo_path"], "rev-list", "--count", "HEAD") == "1"


def test_scrub_hides_tokens_in_origins():
    assert ws.scrub_url("https://ghp_ABC@github.com/a/b") == "https://github.com/a/b"
    assert ws.scrub_url("https://x:ghp_ABC@github.com/a/b") == "https://github.com/a/b"


# ---------- prepare follows the spec: no sandbox, no install ----------
def test_prepare_is_skipped_without_a_sandbox(monkeypatch, tmp_path):
    (tmp_path / "package-lock.json").write_text("{}")
    monkeypatch.setattr(ws.sys, "platform", "win32")
    r = ws.prepare(str(tmp_path))
    assert r["ran"] is False and "sandbox" in r["note"]


@pytest.mark.parametrize("planted", [".yarnrc", ".yarnrc.yml", ".pnpmfile.cjs", ".npmrc", ".venv/pyvenv.cfg"])
def test_prepare_refuses_repo_provided_tool_config(monkeypatch, tmp_path, planted):
    (tmp_path / "package-lock.json").write_text("{}")
    (tmp_path / "requirements.txt").write_text("x\n")
    (tmp_path / planted).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / planted).write_text("x")
    monkeypatch.setattr(ws.sys, "platform", "linux")
    monkeypatch.setattr(ws.shutil, "which", lambda n: "/usr/bin/" + n)
    r = ws.prepare(str(tmp_path))
    assert r["ran"] is False and r["ok"] is False and planted.split("/")[0] in r["note"]


def test_bubblewrap_hides_credentials_and_isolates(monkeypatch, tmp_path):
    home = tmp_path / "home"
    for d in (".ssh", ".aws", ".config/gh", ".agentos", ".npm", ".cache/pip"):
        (home / d).mkdir(parents=True)
    monkeypatch.setattr(ws.os.path, "expanduser", lambda p: p.replace("~", str(home)))
    monkeypatch.setattr(ws.sys, "platform", "linux")
    monkeypatch.setattr(ws.shutil, "which", lambda n: "/usr/bin/bwrap" if n == "bwrap" else None)
    argv, _ = ws._wrap(["npm", "ci"], str(tmp_path / "wt"))
    for flag in ("--unshare-all", "--share-net", "--new-session"):
        assert flag in argv
    tmpfs = [argv[i + 1] for i, a in enumerate(argv) if a == "--tmpfs"]
    for d in (".ssh", ".aws", ".config/gh", ".agentos"):
        assert str(home / d) in tmpfs, d
    binds = [argv[i + 1] for i, a in enumerate(argv) if a == "--bind"]
    assert str(home / ".cache") not in binds and str(home / ".cache" / "pip") in binds


def test_sandbox_exec_denies_credential_reads(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setattr(ws.os.path, "expanduser", lambda p: p.replace("~", str(home)))
    monkeypatch.setattr(ws.sys, "platform", "darwin")
    monkeypatch.setattr(ws.shutil, "which", lambda n: "/usr/bin/sandbox-exec" if n == "sandbox-exec" else None)
    argv, _ = ws._wrap(["npm", "ci"], str(tmp_path / "wt"))
    assert "deny file-read*" in argv[2] and ws._sb(os.path.realpath(home / ".ssh")) in argv[2]
