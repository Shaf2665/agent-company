"""A real git repository per project and a worktree per task, managed by AgentOS through the git CLI.

Agents never commit: AgentOS checkpoints their work after each run, so it can be reviewed, undone and handed on.
No git hook ever runs from here (core.hooksPath points nowhere): a repository's own hooks, or ones an agent planted,
must not execute code when AgentOS commits. Pure module (subprocess only): no database, no engine imports.
"""
import base64
import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading

CHECKPOINT = "AgentOS-Checkpoint: yes"
PROTECTED = (".claude/", ".cursor/", ".agents/", ".codex/", ".gemini/", ".husky/", ".vscode/", ".github/workflows/")
PROTECTED_FILES = (".mcp.json",)
ENV_KEEP = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
            "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "TEMP", "TMP", "TMPDIR", "LANG", "TERM",
            "CODEX_HOME", "CLAUDE_CONFIG_DIR", "NO_COLOR", "USER", "USERNAME", "LOGNAME", "SHELL", "NUMBER_OF_PROCESSORS", "OS"}
ENV_KEEP_PREFIXES = ("LC_", "XDG_")
_locks, _locks_guard = {}, threading.Lock()


class WorkspaceError(Exception):
    pass


def _lock(pid):
    with _locks_guard:
        return _locks.setdefault(pid, threading.Lock())


def projects_root():
    return os.path.realpath(os.environ.get("AGENTOS_PROJECTS_DIR") or os.path.join(os.path.expanduser("~"), ".agentos", "projects"))


def repo_path(pid):
    return os.path.join(projects_root(), pid, "repo")


def worktree_path(pid, tid):
    return os.path.join(projects_root(), pid, "work", tid)


def _slug(text, n):
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:n].strip("-") or "x"


def branch_name(agent_name, title, tid):
    return f"agentos/{_slug(agent_name, 30)}/{_slug(title, 40)}-{tid[:6]}"


def _scrub(text, token=None):
    text = re.sub(r"(https?://)[^/@\s]+@", r"\1", str(text))  # credentials in URLs that git echoes back
    return text.replace(token, "***") if token else text


def _git(args, cwd=None, env=None, timeout=600):
    """Runs git (no shell, no hooks, never prompting). Raises WorkspaceError with git's message."""
    full = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    try:
        r = subprocess.run(["git", "-c", f"core.hooksPath={os.devnull}", *args], cwd=cwd, env=full, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise WorkspaceError(f"git {args[0]} could not run: {e}") from None
    if r.returncode != 0:
        raise WorkspaceError((r.stderr or r.stdout).strip()[-600:] or f"git {args[0]} failed")
    return r.stdout.strip()


def _identity(author):
    return ["-c", f"user.name={author or 'AgentOS'}", "-c", "user.email=agentos@localhost"]


def safe_rel(path):
    """A repository-relative path an agent may write, or None (absolute, a drive letter, '..', or inside .git)."""
    p = str(path or "").strip().replace("\\", "/")
    if not p or p.startswith("/") or re.match(r"^[A-Za-z]:", p):
        return None
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts or ".." in parts or any(x.lower() == ".git" for x in parts):
        return None
    return "/".join(parts)


def _current_branch(path):
    try:
        return _git(["symbolic-ref", "--short", "HEAD"], cwd=path)
    except WorkspaceError:
        return "main"


def ensure_repo(pid, source, origin=None, base_branch=None, seed=None, token=None):
    """The project's repository, created on first use: cloned from GitHub (the token only in this command's environment),
    cloned from a folder on this machine, or a new repository from the project's files."""
    path = repo_path(pid)
    with _lock(pid):
        if os.path.isdir(os.path.join(path, ".git")):
            return {"repo_path": path, "base_branch": base_branch or _current_branch(path)}
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.rmtree(path, ignore_errors=True)
        try:
            if source == "new":
                _git(["init", "-b", base_branch or "main", path])
                write_files(path, seed or {})
                _git(["add", "-A"], cwd=path)
                _git([*_identity("AgentOS"), "commit", "--allow-empty", "--no-verify", "-m", "Project files from AgentOS"], cwd=path)
            elif source == "local":
                if not origin or not os.path.isdir(origin):
                    raise WorkspaceError("That folder does not exist on this machine")
                try:  # the folder itself, not a repository somewhere above it (a home folder can be one)
                    top = _git(["rev-parse", "--show-toplevel"], cwd=origin)
                except WorkspaceError:
                    top = ""
                if not top or os.path.normcase(os.path.realpath(top)) != os.path.normcase(os.path.realpath(origin)):
                    raise WorkspaceError("That folder is not a git repository")
                _git(["clone", "--", origin, path])
            elif source == "github":
                m = re.search(r"github\.com[/:]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", origin or "")
                if not m:
                    raise WorkspaceError("Give a GitHub repository address like https://github.com/owner/repo")
                env = {}
                if token:  # environment config for this one command: never in arguments, .git/config or the remote URL
                    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
                    env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                           "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {auth}"}
                _git(["clone", "--", f"https://github.com/{m.group(1)}/{m.group(2)}.git", path], env=env)
            else:
                raise WorkspaceError(f"Unknown code source: {source}")
        except WorkspaceError as e:
            shutil.rmtree(path, ignore_errors=True)
            raise WorkspaceError(_scrub(e, token)) from None
        return {"repo_path": path, "base_branch": base_branch or _current_branch(path)}


def ensure_worktree(pid, tid, branch, base):
    """The task's own working copy on its own branch. Reused while it exists; re-created if its folder went missing."""
    wt = worktree_path(pid, tid)
    repo = repo_path(pid)
    with _lock(pid):
        if os.path.isdir(wt):
            try:
                if _git(["rev-parse", "--show-toplevel"], cwd=wt) and _current_branch(wt) == branch:
                    return wt
            except WorkspaceError:
                pass
            shutil.rmtree(wt, ignore_errors=True)
        _git(["worktree", "prune"], cwd=repo)
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        try:
            _git(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=repo)
            _git(["worktree", "add", wt, branch], cwd=repo)
        except WorkspaceError:
            _git(["worktree", "add", "-b", branch, wt, base], cwd=repo)
        return wt


def write_files(root, files):
    """Writes text files inside `root`. Unsafe paths are skipped, never written. Returns the paths written."""
    written, real_root = [], os.path.realpath(root)
    for path, content in (files or {}).items():
        rel = safe_rel(path)
        if not rel:
            continue
        full = os.path.realpath(os.path.join(root, rel))
        if not full.startswith(real_root + os.sep):  # a symlink pointing outside
            continue
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        written.append(rel)
    return written


def checkpoint(wt, author, message):
    """Commits everything the run changed. The sha, or None when nothing changed."""
    _git(["add", "-A"], cwd=wt)
    if not _git(["status", "--porcelain"], cwd=wt):
        return None
    _git([*_identity(author), "commit", "--no-verify", "-m", f"{message}\n\n{CHECKPOINT}"], cwd=wt)
    return _git(["rev-parse", "HEAD"], cwd=wt)


def undo_last(wt, base):
    """Drops the last AgentOS checkpoint (never a commit below the base). The new head, or None."""
    head = _git(["rev-parse", "HEAD"], cwd=wt)
    if head == _git(["merge-base", "HEAD", base], cwd=wt) or CHECKPOINT not in _git(["log", "-1", "--format=%B"], cwd=wt):
        return None
    _git(["reset", "--hard", "HEAD~1"], cwd=wt)
    _git(["clean", "-fd"], cwd=wt)
    return _git(["rev-parse", "HEAD"], cwd=wt)


def diff_stat(wt, base):
    out = []
    for line in _git(["diff", "--numstat", f"{base}...HEAD"], cwd=wt).splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            out.append({"path": parts[2], "added": int(parts[0]) if parts[0].isdigit() else 0,
                        "deleted": int(parts[1]) if parts[1].isdigit() else 0})
    return out


def main_repo_hashes(pid):
    """Hashes of the main repository's config and hooks: a change there could run code outside the task's worktree."""
    gitdir = os.path.join(repo_path(pid), ".git")
    out = {}
    for rel in ["config"] + [os.path.join("hooks", h) for h in sorted(os.listdir(os.path.join(gitdir, "hooks")))
                             if os.path.isfile(os.path.join(gitdir, "hooks", h))] if os.path.isdir(os.path.join(gitdir, "hooks")) else ["config"]:
        try:
            with open(os.path.join(gitdir, rel), "rb") as f:
                out[".git/" + rel.replace(os.sep, "/")] = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            pass
    return out


def _protected(path):
    name = path.rsplit("/", 1)[-1]
    return path.startswith(PROTECTED) or path in PROTECTED_FILES or (path == name and name.startswith(".git"))


def guard(wt, base, before, pid):
    """Paths this task changed that can steer agents or git (agent config, hooks, CI, git internals)."""
    changed = set(_git(["diff", "--name-only", f"{base}...HEAD"], cwd=wt).splitlines())
    changed |= {line[3:].strip().strip('"') for line in _git(["status", "--porcelain"], cwd=wt).splitlines() if len(line) > 3}
    flags = sorted(p for p in changed if p and _protected(p))
    after = main_repo_hashes(pid)
    flags += sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    return flags


def remove_worktree(pid, tid):
    """Removes the task's working copy; its branch stays until merged."""
    wt, repo = worktree_path(pid, tid), repo_path(pid)
    with _lock(pid):
        try:
            _git(["worktree", "remove", "--force", wt], cwd=repo)
        except WorkspaceError:
            shutil.rmtree(wt, ignore_errors=True)
            try:
                _git(["worktree", "prune"], cwd=repo)
            except WorkspaceError:
                pass


def run_env(extra=None):
    """The environment a coding-agent CLI gets: what it needs to start and find its own login, nothing of AgentOS's."""
    env = {k: v for k, v in os.environ.items() if k.upper() in ENV_KEEP or k.upper().startswith(ENV_KEEP_PREFIXES)}
    env.update(extra or {})
    return env


# ---------- preparing dependencies without running project code ----------
PREPARE_TIMEOUT = 900
_NODE = [("package-lock.json", ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"]),
         ("pnpm-lock.yaml", ["pnpm", "install", "--frozen-lockfile", "--ignore-scripts"]),
         ("yarn.lock", ["yarn", "install", "--frozen-lockfile", "--ignore-scripts"])]


def prepare_plan(wt):
    """The install steps for a worktree, chosen by its lockfile. Install scripts are always off and Python packages are
    prebuilt only, so no code from the project or its dependencies runs while installing."""
    steps = []
    for lockfile, argv in _NODE:
        if os.path.isfile(os.path.join(wt, lockfile)):
            steps.append(list(argv))
            break
    if os.path.isfile(os.path.join(wt, "requirements.txt")):
        venv_python = os.path.join(".venv", "Scripts", "python.exe") if os.name == "nt" else os.path.join(".venv", "bin", "python")
        steps += [[sys.executable, "-m", "venv", ".venv"],
                  [venv_python, "-m", "pip", "install", "--only-binary=:all:", "--disable-pip-version-check", "-r", "requirements.txt"]]
    return steps


def _caches():
    home = os.path.expanduser("~")
    return [p for p in (os.path.join(home, ".npm"), os.path.join(home, ".cache"), os.path.join(home, "Library", "Caches"),
                        os.path.join(home, ".local", "share", "pnpm")) if os.path.isdir(p)]


def _wrap(argv, wt):
    """Runs a step inside the operating system's sandbox where one is available: the whole disk read-only except the
    worktree and package caches. Elsewhere (Windows) the step itself runs no project code."""
    if sys.platform.startswith("linux") and shutil.which("bwrap"):
        binds = ["--bind", wt, wt]
        for c in _caches():
            binds += ["--bind", c, c]
        return ([shutil.which("bwrap"), "--ro-bind", "/", "/", *binds, "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                 "--share-net", "--die-with-parent", "--chdir", wt, *argv], "in a bubblewrap sandbox")
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        allowed = " ".join(f'(subpath "{p}")' for p in [wt, *_caches(), "/private/tmp", "/private/var/folders", "/dev"])
        profile = f"(version 1)(allow default)(deny file-write*)(allow file-write* {allowed})"
        return [shutil.which("sandbox-exec"), "-p", profile, *argv], "in a sandbox-exec sandbox"
    return argv, "with install scripts off, so no project code runs"


def prepare(wt, timeout=PREPARE_TIMEOUT):
    """Installs a worktree's dependencies before an agent works in it. Never raises: {ran, ok, command, note}."""
    steps = prepare_plan(wt)
    if not steps:
        return {"ran": False, "ok": True, "command": None, "note": "Nothing to prepare"}
    tool = steps[0][0]
    if not os.path.isabs(tool) and not shutil.which(tool):
        return {"ran": False, "ok": False, "command": " ".join(steps[0]), "note": f"{tool} is not installed, so dependencies were not prepared"}
    env, notes = run_env(), []
    for step in steps:
        exe = step[0] if os.path.isabs(step[0]) or step[0].startswith(".venv") else (shutil.which(step[0]) or step[0])
        argv, how = _wrap([os.path.join(wt, exe) if exe.startswith(".venv") else exe, *step[1:]], wt)
        try:
            r = subprocess.run(argv, cwd=wt, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"ran": True, "ok": False, "command": " ".join(step), "note": f"{step[0]} could not finish: {e}"}
        if r.returncode != 0:
            return {"ran": True, "ok": False, "command": " ".join(step), "note": (r.stderr or r.stdout).strip()[-400:]}
        notes.append(how)
    return {"ran": True, "ok": True, "command": " && ".join(" ".join(s) for s in steps), "note": f"Prepared {notes[0]}"}
