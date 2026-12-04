"""A real git repository per project and a worktree per task, managed by AgentOS through the git CLI.

Agents never commit: AgentOS checkpoints their work after each run, so it can be reviewed, undone and handed on.
Nothing in an agent-writable tree ever steers AgentOS's own git: no hook runs (core.hooksPath points nowhere), no
fsmonitor runs, and worktree commands name the real git folder explicitly instead of trusting the worktree's .git file.
Pure module (subprocess only): no database, no engine imports.
"""
import base64
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import threading

CHECKPOINT = "AgentOS-Checkpoint: yes"
PROTECTED = (".claude/", ".cursor/", ".agents/", ".codex/", ".gemini/", ".husky/", ".vscode/")
PROTECTED_FILES = (".mcp.json",)
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
ENV_KEEP = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
            "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "TEMP", "TMP", "TMPDIR", "LANG", "TERM",
            "CODEX_HOME", "CLAUDE_CONFIG_DIR", "NO_COLOR", "USER", "USERNAME", "LOGNAME", "SHELL", "NUMBER_OF_PROCESSORS", "OS"}
ENV_KEEP_PREFIXES = ("LC_", "XDG_")
SECRET_DIRS = ("~/.ssh", "~/.aws", "~/.config/gh", "~/.agentos", "~/.gnupg", "~/.docker", "~/.azure", "~/.kube")
CACHE_DIRS = ("~/.npm", "~/.cache/pip", "~/.local/share/pnpm", "~/Library/Caches/pip")
TOOL_CONFIG = (".yarnrc", ".yarnrc.yml", ".pnpmfile.cjs", ".npmrc", ".venv")  # repo files that make a package tool run code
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


def scrub_url(text):
    """Removes credentials from URLs (git echoes them back in errors; an owner may paste one)."""
    return re.sub(r"(https?://)[^/@\s]+@", r"\1", str(text or ""))


def _scrub(text, token=None):
    text = scrub_url(text)
    return text.replace(token, "***") if token else text


def _rmtree(path):
    """Removes a folder even when git left read-only files in it (Windows)."""
    def unlock(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    if os.path.lexists(path):
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=unlock)
        else:
            shutil.rmtree(path, onerror=unlock)


def _git(args, cwd=None, env=None, timeout=600):
    """Runs git: no shell, no hooks, no fsmonitor, never prompting, and never steered by GIT_* variables AgentOS was started with."""
    base = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    full = {**base, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", **(env or {})}
    try:
        r = subprocess.run(["git", "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false", *args], cwd=cwd, env=full,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise WorkspaceError(f"git {args[0]} could not run: {e}") from None
    if r.returncode != 0:
        raise WorkspaceError((r.stderr or r.stdout).strip()[-600:] or f"git {args[0]} failed")
    return r.stdout.strip()


def _wt(wt):
    """git arguments for a task worktree that name its real git folder (repo/.git/worktrees/<task>) and its tree: an agent
    that rewrites the worktree's .git file cannot point AgentOS's git at a folder it planted."""
    wt = os.path.realpath(wt)
    gitdir = os.path.join(os.path.dirname(os.path.dirname(wt)), "repo", ".git", "worktrees", os.path.basename(wt))
    if not os.path.isfile(os.path.join(gitdir, "HEAD")):
        raise WorkspaceError("Not an AgentOS task worktree")
    return ["--git-dir", gitdir, "--work-tree", wt]


def _identity(author):
    return ["-c", f"user.name={author or 'AgentOS'}", "-c", "user.email=agentos@localhost"]


def _bad_part(part):
    """Names Windows (or git) would read as something else: .git with trailing dots or spaces, streams, 8.3 short names,
    device names, characters Windows forbids."""
    low = part.lower()
    return (part != part.rstrip(". ") or low.rstrip(". ") == ".git" or ":" in part or re.search(r"~\d", part) is not None
            or low.split(".")[0] in RESERVED or any(ord(ch) < 32 or ch in '<>"|?*' for ch in part))


def safe_rel(path):
    """A repository-relative path an agent may write, or None (absolute, a drive letter, '..', .git, or a Windows trick)."""
    p = str(path or "").replace("\\", "/")
    if not p.strip() or p.startswith("/") or re.match(r"^[A-Za-z]:", p):
        return None
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts or ".." in parts or any(_bad_part(x) for x in parts):
        return None
    return "/".join(parts)


def _current_branch(path, args=()):
    try:
        return _git([*args, "symbolic-ref", "--short", "HEAD"], cwd=path)
    except WorkspaceError:
        return ""


def _has_commit(path, ref="HEAD"):
    try:
        _git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=path)
        return True
    except WorkspaceError:
        return False


def _ensure_base(path, base):
    """The base branch as a local branch (a clone has only origin/<name> for every branch but the default)."""
    if _has_commit(path, f"refs/heads/{base}"):
        return
    if _has_commit(path, f"refs/remotes/origin/{base}"):
        _git(["branch", "--no-track", base, f"refs/remotes/origin/{base}"], cwd=path)
        return
    raise WorkspaceError(f"The repository has no branch named {base}")


def ensure_repo(pid, source, origin=None, base_branch=None, seed=None, token=None):
    """The project's repository, created on first use: cloned from GitHub (the token only in this command's environment),
    cloned from a folder on this machine, or a new repository from the project's files. A half-built one is rebuilt."""
    path = repo_path(pid)
    with _lock(pid):
        if os.path.isdir(os.path.join(path, ".git")) and _has_commit(path):
            base = base_branch or _current_branch(path) or "main"
            _ensure_base(path, base)
            return {"repo_path": path, "base_branch": base}
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _rmtree(path)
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
                m = re.search(r"github\.com[/:]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", scrub_url(origin))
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
            base = base_branch or _current_branch(path) or "main"
            _ensure_base(path, base)
        except Exception as e:  # anything half-built is removed, so the next try starts clean
            _rmtree(path)
            raise WorkspaceError(_scrub(e, token)) from None
        return {"repo_path": path, "base_branch": base}


def reset_repo(pid):
    """Removes AgentOS's copy of the project (repository and task worktrees). The owner's original is untouched."""
    with _lock(pid):
        _rmtree(os.path.join(projects_root(), pid))


def ensure_worktree(pid, tid, branch, base):
    """The task's own working copy on its own branch. Reused while it exists; re-created if its folder went missing."""
    wt = worktree_path(pid, tid)
    repo = repo_path(pid)
    with _lock(pid):
        if os.path.isdir(wt):
            try:
                args = _wt(wt)
                if _current_branch(wt, args) == branch:
                    return wt
            except WorkspaceError:
                pass
            _rmtree(wt)
        _git(["worktree", "prune"], cwd=repo)
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        if _has_commit(repo, f"refs/heads/{branch}"):
            _git(["worktree", "add", wt, branch], cwd=repo)
        else:  # from the base's commit, so git can never decide to check out the base branch itself
            _ensure_base(repo, base)
            start = _git(["rev-parse", "--verify", f"refs/heads/{base}^{{commit}}"], cwd=repo)
            _git(["worktree", "add", "-b", branch, wt, start], cwd=repo)
        return wt


def write_files(root, files):
    """Writes text files inside `root`. Unsafe paths, and files that cannot be written, are skipped. Returns the paths written."""
    written, real_root = [], os.path.realpath(root)
    for path, content in (files or {}).items():
        rel = safe_rel(path)
        if not rel:
            continue
        full = os.path.realpath(os.path.join(root, rel))
        again = os.path.relpath(full, real_root).replace(os.sep, "/") if full.startswith(real_root + os.sep) else None
        if not again or safe_rel(again) != again:  # a symlink pointing outside, or at .git
            continue
        try:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8", newline="") as f:
                f.write(content)
        except (OSError, ValueError):
            continue
        written.append(rel)
    return written


def checkpoint(wt, author, message):
    """Commits everything the run changed. The sha, or None when nothing changed."""
    args = _wt(wt)
    _git([*args, "add", "-A"], cwd=wt)
    if not _git([*args, "status", "--porcelain"], cwd=wt):
        return None
    _git([*args, *_identity(author), "commit", "--no-verify", "-m", f"{message}\n\n{CHECKPOINT}"], cwd=wt)
    return _git([*args, "rev-parse", "HEAD"], cwd=wt)


def undo_last(wt, base):
    """Drops the last AgentOS checkpoint (never a commit below the base). The new head, or None."""
    args = _wt(wt)
    head = _git([*args, "rev-parse", "HEAD"], cwd=wt)
    if head == _git([*args, "merge-base", "HEAD", base], cwd=wt) or CHECKPOINT not in _git([*args, "log", "-1", "--format=%B"], cwd=wt):
        return None
    _git([*args, "reset", "--hard", "HEAD~1"], cwd=wt)
    _git([*args, "clean", "-fd"], cwd=wt)
    return _git([*args, "rev-parse", "HEAD"], cwd=wt)


def _z(out):
    return [p for p in out.split("\0") if p]


def diff_stat(wt, base):
    out = []
    for line in _git([*_wt(wt), "-c", "core.quotePath=false", "diff", "--numstat", f"{base}...HEAD"], cwd=wt).splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            out.append({"path": parts[2], "added": int(parts[0]) if parts[0].isdigit() else 0,
                        "deleted": int(parts[1]) if parts[1].isdigit() else 0})
    return out


def main_repo_hashes(pid):
    """Hashes of the main repository's config and hooks: a change there could run code outside the task's worktree."""
    gitdir = os.path.join(repo_path(pid), ".git")
    hooks = os.path.join(gitdir, "hooks")
    names = ["config"] + ([os.path.join("hooks", h) for h in sorted(os.listdir(hooks)) if os.path.isfile(os.path.join(hooks, h))]
                          if os.path.isdir(hooks) else [])
    out = {}
    for rel in names:
        try:
            with open(os.path.join(gitdir, rel), "rb") as f:
                out[".git/" + rel.replace(os.sep, "/")] = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            pass
    return out


def _protected(path):
    """Agent config, hooks, CI and git files, matched without regard to case (Windows and macOS ignore it)."""
    low = path.lower()
    parts = low.split("/")
    return low.startswith(PROTECTED) or parts[-1] in PROTECTED_FILES or any(p.startswith(".git") for p in parts)


def split_protected(paths):
    """(ordinary paths, protected paths), keeping their order."""
    ok, protected = [], []
    for p in paths:
        (protected if _protected(p) else ok).append(p)
    return ok, protected


def guard(wt, base, before, pid):
    """Paths this task changed that can steer agents or git (agent config, hooks, CI, git internals)."""
    args = [*_wt(wt), "-c", "core.quotePath=false"]
    changed = set(_z(_git([*args, "diff", "--name-only", "-z", f"{base}...HEAD"], cwd=wt)))
    changed |= set(_z(_git([*args, "diff", "--name-only", "-z", "HEAD"], cwd=wt)))
    changed |= set(_z(_git([*args, "ls-files", "--others", "--exclude-standard", "-z"], cwd=wt)))
    flags = sorted(p for p in changed if _protected(p))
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
            _rmtree(wt)
            try:
                _git(["worktree", "prune"], cwd=repo)
            except WorkspaceError:
                pass


# ---------- review and merge: the owner approves one exact commit ----------
class MergeConflict(WorkspaceError):
    pass


def branch_head(pid, branch):
    """The commit a task's branch points at now, or None."""
    try:
        return _git(["rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}"], cwd=repo_path(pid))
    except WorkspaceError:
        return None


def base_head(pid, base):
    return _git(["rev-parse", "--verify", f"refs/heads/{base}^{{commit}}"], cwd=repo_path(pid))


def branch_diff(pid, branch, base, limit=80000):
    """(diffstat, unified diff text cut at `limit`) of everything the branch changes against its base."""
    repo = repo_path(pid)
    stat = []
    for line in _git(["-c", "core.quotePath=false", "diff", "--numstat", f"{base}...{branch}"], cwd=repo).splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            stat.append({"path": parts[2], "added": int(parts[0]) if parts[0].isdigit() else 0,
                         "deleted": int(parts[1]) if parts[1].isdigit() else 0})
    text = _git(["-c", "core.quotePath=false", "diff", "--no-color", "--no-ext-diff", f"{base}...{branch}"], cwd=repo)
    return stat, (text[:limit] + "\n… (diff cut)" if len(text) > limit else text)


def sync_base(wt, base):
    """Merges the base branch into the task's branch inside its worktree, so the owner reviews what will really land.
    Raises MergeConflict (after aborting) when the two cannot be joined."""
    args = _wt(wt)
    try:
        _git([*args, "merge-base", "--is-ancestor", base, "HEAD"], cwd=wt)
        return _git([*args, "rev-parse", "HEAD"], cwd=wt)  # already contains the base
    except WorkspaceError:
        pass
    try:
        _git([*args, *_identity("AgentOS"), "merge", "--no-edit", "--no-verify", base], cwd=wt)
    except WorkspaceError as e:
        try:
            _git([*args, "merge", "--abort"], cwd=wt)
        except WorkspaceError:
            pass
        raise MergeConflict(str(e)) from None
    return _git([*args, "rev-parse", "HEAD"], cwd=wt)


def merge_branch(pid, branch, sha, base, source, origin=None, message="AgentOS change"):
    """Merges exactly commit `sha` of `branch` into the base branch of the project's repository. Refuses when the branch
    moved since the owner reviewed it. For a folder on this machine the branch is also pushed there, and its base
    branch is fast-forwarded only if that working copy is clean and on the base. Returns (merge sha, note)."""
    repo = repo_path(pid)
    with _lock(pid):
        if branch_head(pid, branch) != sha:
            raise WorkspaceError("The branch changed after it was reviewed")
        if _current_branch(repo) != base:
            _git(["checkout", base], cwd=repo)
        try:
            _git([*_identity("AgentOS"), "merge", "--no-ff", "--no-verify", "-m", message, sha], cwd=repo)
        except WorkspaceError as e:
            try:
                _git(["merge", "--abort"], cwd=repo)
            except WorkspaceError:
                pass
            raise MergeConflict(str(e)) from None
        merged = _git(["rev-parse", "HEAD"], cwd=repo)
        note = "Merged into the project's repository."
        if source == "local" and origin and os.path.isdir(origin):
            try:
                _git(["push", "--", origin, f"{sha}:refs/heads/{branch}"], cwd=repo)
                clean = not _git(["status", "--porcelain"], cwd=origin)
                if clean and _current_branch(origin) == base:
                    _git(["merge", "--ff-only", "--no-verify", branch], cwd=origin)
                    note = f"Merged, and {base} in your folder was fast-forwarded."
                else:
                    note = f"Merged. Your folder was not changed (it has local changes or is not on {base}); the work is on its branch {branch}."
            except WorkspaceError as e:
                note = f"Merged in AgentOS's copy; it could not be pushed to your folder: {str(e)[:200]}"
        return merged, note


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
    prebuilt only."""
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


def _existing(paths):
    return [os.path.realpath(os.path.expanduser(p)) for p in paths if os.path.isdir(os.path.expanduser(p))]


def _sb(path):
    """A path as a sandbox-exec profile string."""
    return path.replace("\\", "\\\\").replace('"', '\\"')


def _wrap(argv, wt):
    """Runs a step inside the operating system's sandbox: the disk read-only except the worktree and package caches, the
    owner's credentials hidden, its own process namespace. (argv, how), or None when this machine has no sandbox."""
    if sys.platform.startswith("linux") and shutil.which("bwrap"):
        args = [shutil.which("bwrap"), "--ro-bind", "/", "/", "--bind", wt, wt, "--dev", "/dev", "--proc", "/proc",
                "--tmpfs", "/tmp", "--unshare-all", "--share-net", "--new-session", "--die-with-parent"]
        for c in _existing(CACHE_DIRS):
            args += ["--bind", c, c]
        for s in _existing(SECRET_DIRS):
            args += ["--tmpfs", s]
        env_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
        if os.path.isfile(env_file):
            args += ["--ro-bind", "/dev/null", env_file]
        return [*args, "--chdir", wt, *argv], "in a bubblewrap sandbox"
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        writable = [os.path.realpath(wt), *_existing(CACHE_DIRS), "/private/tmp", "/private/var/folders", "/dev"]
        secret = _existing(SECRET_DIRS) + [os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")]
        allow = " ".join(f'(subpath "{_sb(p)}")' for p in writable)
        deny = " ".join(f'(subpath "{_sb(p)}")' for p in secret)
        profile = f"(version 1)(allow default)(deny file-write*)(allow file-write* {allow})(deny file-read* {deny})"
        return [shutil.which("sandbox-exec"), "-p", profile, *argv], "in a sandbox-exec sandbox"
    return None


def prepare(wt, timeout=PREPARE_TIMEOUT):
    """Installs a worktree's dependencies before an agent works in it, only inside an OS sandbox. Never raises:
    {ran, ok, command, note}."""
    steps = prepare_plan(wt)
    if not steps:
        return {"ran": False, "ok": True, "command": None, "note": "Nothing to prepare"}
    tool = steps[0][0]
    if not os.path.isabs(tool) and not shutil.which(tool):
        return {"ran": False, "ok": False, "command": " ".join(steps[0]), "note": f"{tool} is not installed, so dependencies were not prepared"}
    if _wrap(["true"], wt) is None:
        return {"ran": False, "ok": True, "command": " ".join(steps[0]),
                "note": "No sandbox is available on this machine, so dependencies were not installed (installing can run code from the project)"}
    planted = [name for name in TOOL_CONFIG if os.path.exists(os.path.join(wt, name))]
    if planted:
        return {"ran": False, "ok": False, "command": " ".join(steps[0]),
                "note": f"Not installed: the project has {', '.join(planted)}, which can make the package tool run code"}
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
