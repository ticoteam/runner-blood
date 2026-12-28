"""Hosted-only slow checkout. All Git state belongs to this fixture."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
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


def incoming(action):
    """Interrupt the first checkout on the receiving machine, then restart it."""
    from departed_handoff import KEY, copy, destination, drive
    from integration import fixture

    with fixture([], "stream-events") as hub:
        root = hub.root
        cfg = root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), synthetic=dict(departed=dict(handoff=True)))))
        name = "fixture/ops"
        invoke(root, "sync", name=name)
        base = root / "repos" / KEY
        path = root / "tasks/one" / KEY
        marker = root / "tasks/.checkout-state/one" / f"{KEY}.json"
        branch = f"task/one/{KEY}"
        ref = f"refs/heads/{branch}"
        peer = destination(root)
        source = root / "sender"
        source.mkdir()
        git(source, "init", "--quiet", "--template=", "--initial-branch=main")
        first = commit(source, "fixture.txt")
        saved = commit(source, "z-slow.bin")
        copy(source, peer, "refs/heads/main", root / "sent.bundle")
        git(peer, "update-ref", ref, first)
        git(peer, "update-ref", "refs/heads/wip/" + branch, saved)
        refs = git(peer, "show-ref")
        info = dict(checkout_state="queued", setup_pending=True, recovery=dict(
            branch=branch, published_head=first, published_heads=[first])) if action == "prepare" else {}
        listing = dict(id="old", owner="bot:ops", repo=name, task_id="one", branch=branch,
                       path=str(path.relative_to(root)), state="pending", detail_json=json.dumps(info))
        (base / ".git/info").mkdir(exist_ok=True)
        (base / ".git/info/attributes").write_text("z*.bin filter=slow\n")
        slow = root / ".slow-checkout"
        slow.touch()
        refused = drive(hub, listing, action)
        assert (root / "writing").read_text().strip() == "blocked"
        assert refused["error"] == "Worktree action failed; history kept"
        assert not path.exists() and not locks(base) and not list(base.glob(".git/worktrees/*"))
        proof = marker.read_bytes()
        assert json.loads(proof)["checkout_state"] == "initializing"
        assert git(base, "rev-parse", ref) == saved
        slow.unlink()

        # A new occupant at the old path must block a retry, including setup.
        path.mkdir()
        (path / "draft").write_bytes(b"keep")
        assert drive(hub, listing, action)["error"]
        assert marker.read_bytes() == proof and (path / "draft").read_bytes() == b"keep"
        path.rename(root / "rescued")

        result = drive(hub, listing, action)
        assert result["state"] == "present" and result["last_commit"] == saved and not result["error"]
        assert git(path, "symbolic-ref", "HEAD") == ref and git(path, "rev-parse", "HEAD") == saved
        assert (path / "z-slow.bin").read_bytes() == b"synthetic\n"
        assert git(peer, "show-ref") == refs and not locks(base)
        assert json.loads(marker.read_text())["setup_runs"] == 1
        print("PASS interrupted incoming checkout", action, flush=True)


if __name__ == "__main__":
    assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
    for existing in (False, True):
        for moved in (False, True):
            exercise(existing, moved)
    exercise(False, False, edit=True)
    print("checkout timeout: four clean retries and one preserved edit")
    for action in ("prepare", "restore"):
        incoming(action)
