"""A previous checkout has no current writer that can vouch for missing bytes."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import time

from worktrees import git, invoke, request


@contextmanager
def lane():
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as name:
        root = Path(name)
        (root / ".synthetic").touch()
        invoke(root, "sync")
        request(root, capacity=3)
        record = invoke(root, "session", "one")
        assert record["branch"] == "task/one/fixture__project"
        tree = root / record["path"]
        yield root, tree, Path(git(tree, "rev-parse", "--absolute-git-dir"))


def stopped(index_lock):
    with lane() as (root, tree, admin):
        for n in range(3):
            (tree / f"evidence-{n}").write_bytes(b"x" * 4000)
        git(tree, "add", "--", "evidence-0", "evidence-1", "evidence-2")
        git(tree, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "Unpublished work")
        tip = git(tree, "rev-parse", "HEAD")
        assert invoke(root, "session", "one")["head"] == tip
        (admin / "locked").write_text("initializing")
        if index_lock:
            (admin / "index").unlink()
            (admin / "index.lock").touch()
        (tree / "evidence-0").chmod(0o755)
        (tree / "evidence-1").write_bytes(b"x" * 1000)
        (tree / "evidence-2").unlink()
        proof = root / "tasks/.checkout-state/one/fixture__project.json"
        original = proof.read_bytes()
        for command in ("session", "cleanup"):
            answer = invoke(root, command, "one", refused=True)
            if not index_lock:
                assert "never finished" in answer["error"]["detail"]
            assert (tree / "evidence-0").stat().st_mode & 0o111 == 0o111
            assert (tree / "evidence-1").read_bytes() == b"x" * 1000
            assert not (tree / "evidence-2").exists()
            assert git(tree, "rev-parse", "HEAD") == tip
            assert (admin / "locked").read_text() == "initializing"
            assert (admin / "index.lock").exists() == index_lock
            assert (admin / "index").exists() != index_lock
            assert proof.read_bytes() == original
            assert "locked initializing" in git(tree, "worktree", "list", "--porcelain").splitlines()


def whole():
    with lane() as (root, tree, admin):
        lock = admin / "locked"
        lock.write_bytes(b"initializing\n")
        assert invoke(root, "session", "one")["state"] == "present"
        assert not lock.exists()
        lock.write_text("initializing")
        (admin / "index.lock").touch()
        for command in ("session", "cleanup"):
            invoke(root, command, "one", refused=True)
            assert lock.read_text() == "initializing" and tree.is_dir()
        (admin / "index.lock").unlink()
        exclude = root / "repos/fixture__project/.git/info/exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("draft.txt\n")
        draft = tree / "draft.txt"
        draft.write_text("unsaved")
        assert not git(tree, "status", "--porcelain")
        invoke(root, "cleanup", "one", refused=True)
        assert draft.read_text() == "unsaved" and lock.exists()
        draft.unlink()
        lock.write_text("keep for review")
        invoke(root, "cleanup", "one", refused=True)
        assert tree.is_dir() and lock.read_text() == "keep for review"
        lock.write_text("initializing")
        invoke(root, "cleanup", "one")
        assert not tree.exists() and not lock.exists()
        assert (root / "retired/one/fixture__project/fixture.txt").is_file()


def lost_lock():
    with lane() as (root, tree, admin):
        proof = root / "tasks/.checkout-state/one/fixture__project.json"
        proof.write_text(json.dumps(dict(json.loads(proof.read_text()), checkout_state="initializing")))
        saved = proof.read_bytes()
        original = (admin / "index").read_bytes()
        (admin / "index").unlink()
        for missing in (True, False):
            if not missing:
                (admin / "index").write_bytes(original)
                (tree / "draft").write_text("preserve")
            for command in ("session", "cleanup"):
                answer = invoke(root, command, "one", refused=True)
                assert "never finished" in answer["error"]["detail"]
                assert proof.read_bytes() == saved and not (admin / "locked").exists()
                assert (admin / "index").exists() != missing
        assert (tree / "draft").read_text() == "preserve"
        (tree / "draft").unlink()
        assert invoke(root, "session", "one")["checkout_state"] == "ready"


def unsafe():
    with lane() as (root, tree, admin):
        lock = admin / "locked"
        os.mkfifo(lock, 0o600)
        start = time.monotonic()
        for command in ("session", "cleanup"):
            invoke(root, command, "one", refused=True)
        assert time.monotonic() - start < 5 and lock.is_fifo() and tree.is_dir()


if __name__ == "__main__":
    stopped(False)
    stopped(True)
    whole()
    lost_lock()
    unsafe()
    print("PASS stale initialization, edits, complete checkout, manual lock and FIFO")
