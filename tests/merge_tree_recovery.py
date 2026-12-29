#!/usr/bin/python3
"""Exercise automatic untouched-merge recovery and merge-tree validation without touching
tests/merge_keep.py or tests/merge_recovery.py."""
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True

from departed import open_session
from departed_handoff import BRANCH, KEY, REF, TASK, USER, WIP, copy, destination, drive, snapshot
from integration import fixture
from worktrees import ENV, git, invoke

UNRESOLVED = "kept: merge in progress with resolved or unrecognised conflicts; commit or abort it to free this worktree"


def commit(folder):
    git(folder, "add", "--all")
    git(folder, *USER, "commit", "--quiet", "-m", "synthetic changes")
    return git(folder, "rev-parse", "HEAD")


def blob(repo, revision):
    return subprocess.run(["/usr/bin/git", "show", revision], cwd=repo, env=ENV,
                          capture_output=True, timeout=15, check=True).stdout


def registration(repo, path, branch):
    rows = git(repo, "worktree", "list", "--porcelain").split("\n\n")
    return [row for row in rows if f"branch {branch}" in row.splitlines()
            and f"worktree {path.resolve()}" in row.splitlines()]


def has_merge_tree_write_tree():
    probe = subprocess.run(["/usr/bin/git", "merge-tree", "-h"], env=ENV,
                           capture_output=True, text=True, timeout=10)
    return "--write-tree" in (probe.stdout + probe.stderr)


def scenario(case):
    with fixture([], "stream-events") as hub:
        root = hub.root
        cfg = root / "runner.json"
        cfg.write_text(json.dumps(dict(
            json.loads(cfg.read_text()),
            synthetic=dict(departed=dict(handoff=True, recover_untouched_merge=True)),
        )))
        invoke(root, "sync", name="fixture/ops")
        base = root / "repos" / KEY
        bare = destination(root)
        conflicts = ("file", "second") if case in ("untouched", "ours", "theirs", "all-resolved") else ("file",)
        for name in conflicts:
            (base / name).write_text(f"base {name}\n")
        commit(base)
        relative = open_session(root, "ops", TASK)
        tree = root / relative
        binary = case in ("invalid", "lossy")
        for name in conflicts:
            (tree / name).write_bytes(b"task \xff\n" if binary else f"task {name}\n".encode())
        (tree / "other").write_bytes(b"other\n")
        tip = commit(tree)
        copy(tree, bare, REF, root / "task.bundle")
        git(bare, "update-ref", REF, tip)
        for name in conflicts:
            (base / name).write_bytes(b"main \xfe\n" if binary else f"main {name}\n".encode())
        (base / "mainonly").write_text("main only\n")
        if case == "bracket":
            for name in ("x[1].txt", "x1.txt"):
                (base / name).write_bytes(b"")
        main = commit(base)
        copy(base, bare, "refs/heads/main", root / "main.bundle")
        git(bare, "update-ref", "refs/heads/main", main)
        git(base, "update-ref", "refs/remotes/origin/main", main)
        merge_args = ["/usr/bin/git"]
        if case == "diff3-untouched":
            merge_args += ["-c", "merge.conflictStyle=diff3"]
        merge_args += [*USER, "merge", "--no-edit", "origin/main"]
        merge = subprocess.run(merge_args, cwd=tree, env=ENV, capture_output=True, timeout=15)
        assert merge.returncode == 1 and git(tree, "rev-parse", "MERGE_HEAD") == main
        admin = Path(git(tree, "rev-parse", "--absolute-git-dir"))

        edited = b"edited \xff\n" if case == "unrelated-bytes" else b"edited\n"
        if case in ("untouched", "unrelated-bytes", "diff3-untouched", "ignored-moved", "closed-ignored", "cli-recover"):
            (tree / "other").write_bytes(edited)
            if case in ("ignored-moved", "closed-ignored"):
                exclude = base / ".git/info/exclude"
                exclude.parent.mkdir(exist_ok=True)
                exclude.write_text("draft.tmp\n")
                (tree / "draft.tmp").write_bytes(b"local only\n")
        elif case == "scratch-occupied":
            scratch = admin / "tico-merge-check-0"
            scratch.mkdir()
            (scratch / "draft").write_bytes(b"keep me")
        elif case == "hand-resolved":
            (tree / "file").write_text("resolved by hand\n")
        elif case in ("ours", "theirs"):
            git(tree, "checkout", "--" + case, "--", "file")
            git(tree, "add", "file")
        elif case == "all-resolved":
            for name in conflicts:
                (tree / name).write_text("resolved\n")
            git(tree, "add", "-A")
        elif case == "staged-extra":
            (tree / "extra").write_text("bot file\n")
            git(tree, "add", "extra")
        elif case == "unstaged-mainonly":
            (tree / "mainonly").write_text("edited after merge\n")
        elif case == "crlf":
            raw = (tree / "file").read_bytes()
            (tree / "file").write_bytes(raw.replace(b"\n", b"\r\n"))
        elif case == "mode":
            git(tree, "update-index", "--chmod=+x", "mainonly")
            (tree / "mainonly").chmod(0o755)
        elif case == "bracket":
            (tree / "x[1].txt").write_bytes(b"two")
            git(tree, "--literal-pathspecs", "add", "--", "x[1].txt")
        elif binary:
            if case == "lossy":
                raw = (tree / "file").read_bytes()
                (tree / "file").write_bytes(raw.decode(errors="replace").encode())
        else:
            raise AssertionError(case)

        parked = root / "retired" / TASK / KEY

        def capture_state():
            assert git(tree, "rev-parse", "MERGE_HEAD") == main
            assert not parked.exists() and not git(bare, "for-each-ref", WIP)
            return (snapshot(tree), (admin / "index").read_bytes(),
                    git(tree, "ls-files", "--stage"), git(bare, "for-each-ref"))

        if case == "cli-recover":
            supported = has_merge_tree_write_tree()
            out = invoke(root, "recover-merge", name="fixture/ops", task=TASK, refused=not supported)
            if supported:
                assert out["aborted"] is True and out["conflicted_paths"] == len(conflicts)
                assert len(out["tree"]) in (40, 64)
                assert not (admin / "MERGE_HEAD").exists()
                assert (tree / "other").read_bytes() == edited
                print("PASS standalone worktree recover-merge CLI", flush=True)
            else:
                assert out["error"]["detail"] == UNRESOLVED
            return

        if case == "closed-ignored":
            listing = dict(id="old", owner="bot:ops", repo="fixture/ops", task_id=TASK, branch=BRANCH,
                           path=relative, state="present", task_status="closed", detail_json=json.dumps({}))
        else:
            listing = dict(id="old", owner="bot:ops", repo="fixture/ops", task_id=TASK, branch=BRANCH,
                           path=relative, state="present", task_status="open",
                           detail_json=json.dumps(dict(left_behind="r2")))

        auto_recover = case in ("untouched", "unrelated-bytes", "diff3-untouched", "ignored-moved")
        if auto_recover and has_merge_tree_write_tree():
            report = drive(hub, listing, "remove")
            assert report["state"] == "removed" and not tree.exists(), (case, report)
            assert len(registration(base, parked, REF)) == 1
            assert not (admin / "MERGE_HEAD").exists()
            saved = git(bare, "rev-parse", WIP)
            assert git(bare, "rev-list", "--parents", "-1", saved) == f"{saved} {tip}"
            assert git(bare, "diff", "--name-only", tip, saved) == "other"
            assert blob(bare, WIP + ":other") == edited
            for name in conflicts:
                assert blob(bare, WIP + ":" + name) == f"task {name}\n".encode()
            assert "mainonly" not in git(bare, "ls-tree", "--name-only", WIP).splitlines()
            print("PASS automatic untouched-merge recovery", case, flush=True)
            return

        before = capture_state()
        report = drive(hub, listing, "remove")
        want_err = "kept: ignored files" if case == "closed-ignored" else UNRESOLVED
        assert report["state"] == "present" and report["error"] == want_err, (case, report)
        assert capture_state() == before, case
        if case == "scratch-occupied":
            assert (scratch / "draft").read_bytes() == b"keep me"
        print("PASS modified/unsafe merge kept untouched", case, flush=True)


if __name__ == "__main__":
    for case in (
        "cli-recover", "untouched", "unrelated-bytes", "diff3-untouched", "ignored-moved",
        "hand-resolved", "ours", "theirs", "all-resolved", "staged-extra",
        "unstaged-mainonly", "crlf", "mode", "bracket", "invalid", "lossy",
        "closed-ignored", "scratch-occupied",
    ):
        scenario(case)
