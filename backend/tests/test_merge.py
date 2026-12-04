# Merging a task's branch: the diff, base sync, the merge tied to one commit, and the push to an owner's folder.
# Uses temporary git repositories; no database. Run: python -m pytest tests/test_merge.py -n 0
import shutil
import subprocess
from pathlib import Path

import pytest

import workspace as ws

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOS_PROJECTS_DIR", str(tmp_path / "projects dir"))


def task(pid="p1", tid="t1", files=None, source="new", origin=None):
    r = ws.ensure_repo(pid, source, origin=origin, seed={"a.txt": "one\n"} if source == "new" else None)
    wt = ws.ensure_worktree(pid, tid, f"agentos/x/{tid}", r["base_branch"])
    ws.write_files(wt, files or {"b.txt": "two\n"})
    sha = ws.checkpoint(wt, "Dev", "work")
    return r, wt, sha


def test_diff_and_head():
    r, wt, sha = task()
    stat, text = ws.branch_diff("p1", "agentos/x/t1", r["base_branch"])
    assert stat == [{"path": "b.txt", "added": 1, "deleted": 0}] and "+two" in text
    assert ws.branch_head("p1", "agentos/x/t1") == sha


def test_merge_exact_commit_into_base():
    r, wt, sha = task()
    merged, note = ws.merge_branch("p1", "agentos/x/t1", sha, r["base_branch"], "new")
    assert (Path(r["repo_path"]) / "b.txt").read_text() == "two\n" and merged == ws.base_head("p1", "main")


def test_merge_refused_when_branch_moved_after_review():
    r, wt, sha = task()
    ws.write_files(wt, {"c.txt": "x\n"})
    ws.checkpoint(wt, "Dev", "more")
    with pytest.raises(ws.WorkspaceError, match="changed after"):
        ws.merge_branch("p1", "agentos/x/t1", sha, r["base_branch"], "new")
    assert not (Path(r["repo_path"]) / "b.txt").exists()


def test_sync_base_merges_and_reports_conflicts():
    r, wt, sha = task(files={"a.txt": "mine\n"})
    other = ws.ensure_worktree("p1", "t2", "agentos/x/t2", "main")
    ws.write_files(other, {"a.txt": "theirs\n"})
    s2 = ws.checkpoint(other, "Dev2", "other")
    ws.merge_branch("p1", "agentos/x/t2", s2, "main", "new")
    with pytest.raises(ws.MergeConflict):
        ws.sync_base(wt, "main")
    assert git(wt, "status", "--porcelain") == ""  # aborted, nothing half-merged


def test_sync_base_brings_in_unrelated_change():
    r, wt, sha = task()
    other = ws.ensure_worktree("p1", "t2", "agentos/x/t2", "main")
    ws.write_files(other, {"z.txt": "z\n"})
    ws.merge_branch("p1", "agentos/x/t2", ws.checkpoint(other, "Dev2", "other"), "main", "new")
    head = ws.sync_base(wt, "main")
    assert (Path(wt) / "z.txt").exists() and head == ws.branch_head("p1", "agentos/x/t1")


def make_owner(tmp_path):
    src = tmp_path / "owner repo"
    src.mkdir()
    git(src, "init", "-b", "main")
    (src / "README.md").write_text("hi\n")
    git(src, "add", "-A")
    git(src, "commit", "-m", "init")
    return src


def test_local_folder_is_fast_forwarded_when_clean(tmp_path):
    src = make_owner(tmp_path)
    r, wt, sha = task(source="local", origin=str(src))
    merged, note = ws.merge_branch("p1", "agentos/x/t1", sha, "main", "local", str(src))
    assert (src / "b.txt").exists() and "fast-forwarded" in note


def test_local_folder_with_changes_is_left_alone(tmp_path):
    src = make_owner(tmp_path)
    (src / "README.md").write_text("dirty\n")
    r, wt, sha = task(source="local", origin=str(src))
    merged, note = ws.merge_branch("p1", "agentos/x/t1", sha, "main", "local", str(src))
    assert not (src / "b.txt").exists() and "not changed" in note
    assert git(src, "rev-parse", "--verify", "agentos/x/t1") == sha
