"""A late draft at the old checkout path survives the managed restore action."""
import json
import sys

sys.dont_write_bytecode = True
from departed import open_session  # noqa: E402
from departed_handoff import BRANCH, KEY, REF, TASK, USER, drive, snapshot  # noqa: E402
from integration import fixture  # noqa: E402
from worktrees import git, invoke  # noqa: E402


def check(case):
    with fixture([], "stream-events") as hub:
        root = hub.root
        relative = open_session(root, "ops", TASK)
        tree = root / relative
        (tree / "one.txt").write_bytes(b"unpublished\n")
        git(tree, "add", "one.txt")
        git(tree, *USER, "commit", "-qm", "local")
        head = git(tree, "rev-parse", "HEAD")
        proof = invoke(root, "cleanup", TASK, name="fixture/ops")
        assert proof["state"] == "retired" and not tree.exists()
        base = root / "repos" / KEY
        retired = root / "retired" / TASK / KEY
        marker = root / "tasks/.checkout-state" / TASK / f"{KEY}.json"
        original = marker.read_bytes()
        shelf = tree.parent / ".left-behind"
        external = root / "unrelated"
        external.mkdir()
        (external / "note").write_text("untouched")
        if case == "file":
            tree.write_bytes(b"unmoved")
        elif case == "link":
            tree.symlink_to(external)
        else:
            tree.mkdir(mode=0o700)
            (tree / ".venv").mkdir()
            (tree / ".venv/pyvenv.cfg").write_text("synthetic")
            (tree / "run.log").write_bytes(b"turn 1\n\x00binary\x01tail")
            for leaf in ("node_modules/left/index.js", "web/node_modules/pad/index.js"):
                target = tree / leaf
                target.parent.mkdir(parents=True)
                target.write_text(leaf)
            if case == "other":
                git(tree, "init", "--quiet", "--template=", "--initial-branch=independent")
            if case == "broken":
                (tree / ".git").write_text("gitdir: invalid-registration\n")
        if case == "blocked":
            shelf.write_text("not a folder")
        if case == "redirect":
            shelf.symlink_to(external)
        if case == "collision":
            shelf.mkdir(mode=0o700)
            (shelf / f"{KEY}-0").mkdir()
        if case == "locked":
            git(base, "worktree", "lock", "--reason", "review", str(retired))
        if case == "stale":
            git(base, "update-ref", "-d", proof["backup"], head)
        listing = dict(id="old", owner="bot:ops", repo="fixture/ops", task_id=TASK, branch=BRANCH,
                       path=relative, state="pending", task_status="open", detail_json=json.dumps({}))
        before = snapshot(tree) if case not in ("file", "link") else {}
        inode = tree.lstat().st_ino
        refs = git(base, "for-each-ref")
        report = drive(hub, listing, "restore")
        assert refs == git(base, "for-each-ref") and git(base, "rev-parse", REF) == head
        assert snapshot(external) == {"note": b"untouched"}
        if case in ("reopen", "collision"):
            assert report["state"] == "present" and not report.get("error"), case
            assert git(tree, "symbolic-ref", "HEAD") == REF and git(tree, "rev-parse", "HEAD") == head
            assert not retired.exists() and (tree / "one.txt").read_bytes() == b"unpublished\n"
            assert not (tree / "run.log").exists() and not (tree / "node_modules").exists()
            note = report["restore_source"]
            slot = int(case == "collision")
            assert note == f"Kept earlier files in .left-behind/{KEY}-{slot}" and len(note) <= 100
            kept = shelf / f"{KEY}-{slot}"
            assert kept.stat().st_ino == inode and snapshot(kept) == before
            assert len(list(shelf.iterdir())) == slot + 1
            if slot:
                assert not list((shelf / f"{KEY}-0").iterdir())
            else:
                # Reopen again as if the first report had not reached the hub.
                checkout = tree.stat().st_ino
                again = drive(hub, listing, "restore")
                assert again["state"] == "present" and not again.get("error")
                assert again["restore_source"] == note and tree.stat().st_ino == checkout
                assert git(tree, "rev-parse", "HEAD") == head and list(shelf.iterdir()) == [kept]
                scratch = tree.parent / "node_modules"
                scratch.mkdir()
                (scratch / "out").write_text("temporary")
                closed = drive(hub, dict(listing, state="present", task_status="done"), "remove")
                assert closed["state"] == "removed" and not scratch.exists()
                assert kept.stat().st_ino == inode and snapshot(kept) == before
        else:
            assert report.get("error") and not report.get("restore_source"), case
            assert marker.read_bytes() == original and tree.lstat().st_ino == inode
            assert git(retired, "rev-parse", "HEAD") == head and (retired / "one.txt").read_bytes() == b"unpublished\n"
            if case == "file":
                assert tree.read_bytes() == b"unmoved"
            elif case == "link":
                assert tree.is_symlink() and tree.resolve() == external
            else:
                assert snapshot(tree) == before
            if case in ("redirect", "blocked"):
                assert "Restore path already exists and is not a worktree; could not keep" in report["error"]
                if case == "blocked":
                    assert shelf.read_text() == "not a folder"
                else:
                    assert shelf.is_symlink() and shelf.resolve() == external
            else:
                assert not shelf.exists()
        print("PASS managed folder recovery", case, flush=True)


def exercise():
    for case in ("reopen", "collision", "blocked", "redirect", "file", "link", "stale", "locked", "other", "broken"):
        check(case)


if __name__ == "__main__":
    exercise()
