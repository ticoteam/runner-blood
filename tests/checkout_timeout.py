"""Hosted-only slow checkout. All Git state belongs to this fixture."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import os
from pathlib import Path
import tempfile
import time

from worktrees import git, invoke, request

BRANCH = "task/one/fixture__project"
REF = "refs/heads/" + BRANCH
IDENTITY = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")


def commit(path, name):
    (path / name).write_bytes(b"synthetic\n")
    git(path, "add", name)
    git(path, *IDENTITY, "commit", "-qm", name)
    return git(path, "rev-parse", "HEAD")


def locks(base):
    admin = base / ".git"
    return [*admin.rglob("*.lock"), *admin.glob("worktrees/*/locked")]


def exercise(existing, moved, edit=False):
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as temp:
        root = Path(temp).resolve()
        (root / ".synthetic").touch()
        invoke(root, "sync")
        request(root, capacity=3)
        base = root / "repos/fixture__project"
        path = root / "tasks/one/fixture__project"
        slow, marker = root / ".slow-checkout", root / "writing"
        main = tip = commit(base, "z-slow.bin")
        (base / ".git/info").mkdir(exist_ok=True)
        (base / ".git/info/attributes").write_text("z*.bin filter=slow\n")
        if existing:
            old = root / "old"
            git(base, "worktree", "add", "-b", BRANCH, str(old), "HEAD")
            tip = commit(old, "unpublished.txt")
            git(base, "worktree", "remove", str(old))
        external = git(base, *IDENTITY, "commit-tree", f"{tip}^{{tree}}",
                       "-p", tip, "-m", "external")
        (base / "other").write_text("unrelated")
        slow.touch()
        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(invoke, root, "session", "one", refused=True)
            while not marker.exists() or not marker.stat().st_size:
                if pending.done():
                    raise AssertionError(("ended before smudge", pending.result().get("error")))
                assert time.monotonic() - start < 10
                time.sleep(0.01)
            assert marker.read_text().strip() == "blocked"
            assert f"worktree {path}" in git(base, "worktree", "list", "--porcelain").splitlines()
            assert (path / "fixture.txt").is_file() and not (path / "z-slow.bin").exists()
            admin, = (base / ".git/worktrees").iterdir()
            assert (admin / "locked").is_file() and (admin / "index.lock").is_file()
            if moved:
                git(base, "update-ref", REF, external, tip)
                tip = external
            if edit:
                (path / "fixture.txt").write_bytes(b"keep this edit\n")
            assert not pending.done()
            refusal = pending.result(timeout=30)
        elapsed = time.monotonic() - start
        detail = refusal["error"]["detail"]
        print(f"existing={existing} moved={moved} edit={edit} elapsed={elapsed:.3f} "
              f"registration={admin.exists()} locks={len(locks(base))} detail={detail}", flush=True)
        assert 1.9 <= elapsed < 7
        with marker.open() as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert (base / "other").read_text() == "unrelated"
        assert git(base, "rev-parse", "HEAD") == main
        if edit:
            assert (path / "fixture.txt").read_bytes() == b"keep this edit\n"
            assert git(base, "rev-parse", REF) == tip and admin.exists()
            return
        assert detail == "session checkout interrupted"
        assert not admin.exists() and not locks(base) and not path.exists()
        assert git(base, "worktree", "list", "--porcelain").count("worktree ") == 1
        kept = git(base, "for-each-ref", "--format=%(objectname)", REF)
        assert kept == (tip if existing or moved else "")
        slow.unlink()
        marker.unlink()
        result = invoke(root, "session", "one")
        assert result["checkout_state"] == "ready" and root / result["path"] == path
        assert not locks(base) and not marker.exists()
        assert git(path, "symbolic-ref", "HEAD") == REF
        assert git(path, "rev-parse", "HEAD") == tip
        assert git(path, "status", "--porcelain") == ""
        assert (path / "z-slow.bin").read_bytes() == b"synthetic\n"
        assert (path / "unpublished.txt").exists() == existing


if __name__ == "__main__":
    assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
    for existing in (False, True):
        for moved in (False, True):
            exercise(existing, moved)
    exercise(False, False, edit=True)
    print("checkout timeout: four clean retries and one preserved edit")
