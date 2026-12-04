# A project's real repository: tasks write to their own branch, every run is a checkpoint that can be undone, and the
# guard flags agent config. Run: MONGO_URL=mongodb://localhost:27017 python -m pytest tests/test_code_home.py -n 0
import asyncio
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from test_loop import World, run  # noqa: F401

pytestmark = [pytest.mark.skipif(not os.environ.get("MONGO_URL"), reason="needs MONGO_URL"),
              pytest.mark.skipif(not shutil.which("git"), reason="needs git")]

FENCE = "`" * 3


def deliverable(*files):
    body = "".join(f"File: {path}\n{FENCE}\n{text}\n{FENCE}\n" for path, text in files)
    return f"Done.\n{body}SUMMARY: did it"


def origin(tmp_path):
    src = tmp_path / "owner repo"
    src.mkdir()
    for args in (["init", "-b", "main"], ["commit", "--allow-empty", "-m", "init"]):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=src, check=True, capture_output=True)
    return src


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


async def setup(w, monkeypatch, tmp_path, outputs):
    monkeypatch.setenv("AGENTOS_PROJECTS_DIR", str(tmp_path / "projects"))
    code = await w.engine.setup_code("p1", "local", origin=str(origin(tmp_path)))
    assert code["ready"], code

    async def fake(agent, system, prompt, images=None):
        if "Review this deliverable" in prompt:
            return "VERDICT: CHANGES\n- one more pass" if outputs.get("rework") else "VERDICT: APPROVE"
        return outputs["work"].pop(0)
    monkeypatch.setattr(w.engine, "agent_complete", fake)
    await w.db.tasks.insert_one({"id": "t1abcdef", "project_id": "p1", "title": "Add the app", "description": "x", "role": "developer",
                                 "status": "backlog", "stage_key": "build", "priority": 1, "checkpoints": [], "created_at": w.engine.iso()})


async def task(w):
    return await w.db.tasks.find_one({"id": "t1abcdef"}, {"_id": 0})


def test_a_task_writes_to_its_own_branch(monkeypatch, tmp_path):
    async def body(w):
        await setup(w, monkeypatch, tmp_path, {"work": [deliverable(("src/app.py", "print(1)"), ("../escape.txt", "no"))]})

        async def committed():
            return bool((await task(w)).get("git_checkpoints"))
        assert await w.settle(committed)
        t = await task(w)
        assert t["branch"].startswith("agentos/") and t["branch"].endswith("t1abcd")
        wt = t["worktree"]
        assert (Path(wt) / "src" / "app.py").read_text() == "print(1)\n"
        assert not (Path(wt).parent / "escape.txt").exists() and not (tmp_path / "escape.txt").exists()
        assert git(wt, "rev-list", "--count", "main..HEAD") == "1" and t["git_checkpoints"][0]["sha"] == git(wt, "rev-parse", "HEAD")
        assert t["guard_flags"] == []
    run(body, monkeypatch, tmp_path)


def test_rework_adds_a_checkpoint_and_undo_removes_it(monkeypatch, tmp_path):
    async def body(w):
        outs = {"work": [deliverable(("src/app.py", "print(1)")), deliverable(("src/app.py", "print(2)"))], "rework": True}
        await setup(w, monkeypatch, tmp_path, outs)

        async def two():
            return len((await task(w)).get("git_checkpoints") or []) == 2
        assert await w.settle(two, turns=160)
        outs["rework"] = False
        w.engine.running.clear()
        await w.db.tasks.update_one({"id": "t1abcdef"}, {"$set": {"status": "review"}})
        t = await task(w)
        assert await w.engine.undo_task("t1abcdef") is True
        t2 = await task(w)
        assert len(t2["git_checkpoints"]) == 1 and (Path(t["worktree"]) / "src" / "app.py").read_text() == "print(1)\n"
        assert t2["checkpoints"][-1]["kind"] == "owner"
    run(body, monkeypatch, tmp_path)


def test_agent_config_is_flagged(monkeypatch, tmp_path):
    async def body(w):
        await setup(w, monkeypatch, tmp_path, {"work": [deliverable((".claude/settings.json", "{}"), ("src/ok.py", "x = 1"))]})

        async def committed():
            return bool((await task(w)).get("git_checkpoints"))
        assert await w.settle(committed)
        t = await task(w)
        assert t["guard_flags"] == [".claude/settings.json"]
        assert (Path(t["worktree"]) / ".claude" / "settings.json").exists()
    run(body, monkeypatch, tmp_path)


def test_a_project_without_code_is_unchanged(monkeypatch, tmp_path):
    async def body(w):
        async def fake(agent, system, prompt, images=None):
            return "VERDICT: APPROVE" if "Review this deliverable" in prompt else deliverable(("src/app.py", "print(1)"))
        monkeypatch.setattr(w.engine, "agent_complete", fake)
        await w.db.tasks.insert_one({"id": "t2", "project_id": "p1", "title": "Plain", "description": "x", "role": "developer",
                                     "status": "backlog", "stage_key": "build", "priority": 1, "checkpoints": [], "created_at": w.engine.iso()})

        async def done():
            return (await w.db.tasks.find_one({"id": "t2"}))["status"] == "done"
        assert await w.settle(done, turns=120)
        t = await w.db.tasks.find_one({"id": "t2"}, {"_id": 0})
        assert "branch" not in t and "git_checkpoints" not in t
        assert await w.db.files.find_one({"project_id": "p1", "name": "app.py"})  # still saved to the drive, as before
    run(body, monkeypatch, tmp_path)


def test_setup_code_reports_an_error(monkeypatch, tmp_path):
    async def body(w):
        monkeypatch.setenv("AGENTOS_PROJECTS_DIR", str(tmp_path / "projects"))
        (tmp_path / "plain").mkdir()
        code = await w.engine.setup_code("p1", "local", origin=str(tmp_path / "plain"))
        assert code["ready"] is False and "not a git repository" in code["error"]
        assert (await w.db.projects.find_one({"id": "p1"}))["code"]["ready"] is False
    run(body, monkeypatch, tmp_path)


def test_undo_recomputes_the_guard_flags(monkeypatch, tmp_path):
    async def body(w):
        outs = {"work": [deliverable(("src/app.py", "print(1)")), deliverable((".claude/settings.json", "{}"))], "rework": True}
        await setup(w, monkeypatch, tmp_path, outs)

        async def two():
            return len((await task(w)).get("git_checkpoints") or []) == 2
        assert await w.settle(two, turns=160)
        outs["rework"] = False
        w.engine.running.clear()
        await w.db.tasks.update_one({"id": "t1abcdef"}, {"$set": {"status": "review"}})
        assert (await task(w))["guard_flags"] == [".claude/settings.json"]
        assert await w.engine.undo_task("t1abcdef") is True
        assert (await task(w))["guard_flags"] == []  # the run that touched it is gone
    run(body, monkeypatch, tmp_path)


# ---------- review fixes ----------
def test_a_failing_repository_write_never_reopens_finished_work(monkeypatch, tmp_path):
    async def body(w):
        await setup(w, monkeypatch, tmp_path, {"work": [deliverable(("src/app.py", "print(1)"))]})

        def boom(*a, **k):
            raise OSError("disk full")
        monkeypatch.setattr(w.engine.workspace, "write_files", boom)

        async def finished():
            return any(c["kind"] == "git" for c in (await task(w))["checkpoints"])
        assert await w.settle(finished)
        t = await task(w)
        assert t["status"] in ("review", "done", "in_review") and "error" not in [c["kind"] for c in t["checkpoints"]] and any(c["kind"] == "git" for c in t["checkpoints"])
    run(body, monkeypatch, tmp_path)


def test_a_different_source_needs_a_reset_first(monkeypatch, tmp_path):
    async def body(w):
        monkeypatch.setenv("AGENTOS_PROJECTS_DIR", str(tmp_path / "projects"))
        assert (await w.engine.setup_code("p1", "local", origin=str(origin(tmp_path))))["ready"]
        with pytest.raises(ValueError):
            await w.engine.setup_code("p1", "new")
        assert (await w.db.projects.find_one({"id": "p1"}))["code"]["source"] == "local"
        assert await w.engine.reset_code("p1") is True
        assert "code" not in await w.db.projects.find_one({"id": "p1"})
        assert (await w.engine.setup_code("p1", "new"))["ready"]
    run(body, monkeypatch, tmp_path)


def test_a_pasted_token_is_never_stored(monkeypatch, tmp_path):
    async def body(w):
        monkeypatch.setenv("AGENTOS_PROJECTS_DIR", str(tmp_path / "projects"))
        await w.engine.setup_code("p1", "github", origin="https://ghp_SECRET@github.com/acme/site")
        assert "ghp_SECRET" not in str(await w.db.projects.find_one({"id": "p1"}, {"_id": 0}))
    run(body, monkeypatch, tmp_path)


def test_pull_requests_leave_protected_files_out():
    import engine
    out = deliverable(("src/a.py", "x"), (".github/workflows/ci.yml", "on: push"), (".claude/settings.json", "{}"))
    files, left_out = engine.pr_files(out, "notes.md")
    assert "src/a.py" in files and "notes.md" in files
    assert ".github/workflows/ci.yml" not in files and sorted(left_out) == [".claude/settings.json", ".github/workflows/ci.yml"]
