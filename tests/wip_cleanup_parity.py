"""Exercise divergent WIP ref preservation and two-phase concurrent cleanup proof."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

BINARY = Path(sys.argv[1]).resolve(strict=True)
NAME = "fixture/ops"
KEY = "fixture__ops"
USER = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")
ENV = {
    "PATH": os.defpath,
    "HOME": "/dev/null",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ALLOW_PROTOCOL": "",
}


def git(path, *args):
    return subprocess.run(
        ["/usr/bin/git", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
        cwd=path, env=ENV, capture_output=True, text=True, timeout=15, check=True,
    ).stdout.strip()


def wt(root, action, task, *, refused=False):
    proc = subprocess.run(
        [str(BINARY), "worktree", action, NAME, task],
        cwd=root, env=ENV, capture_output=True, text=True, timeout=20,
    )
    row = json.loads(proc.stdout)
    assert proc.returncode == int(refused), (action, proc.returncode, row)
    assert ("error" in row) == refused, (action, row)
    return row


def make_handoff_bare(root):
    bare = root / "handoffs" / f"{KEY}.git"
    bare.mkdir(parents=True, exist_ok=True)
    git(bare, "init", "--bare", "--quiet", "--template=", "--initial-branch=main")
    (bare / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = true\n")
    st = bare.stat()
    Path(f"{bare}.owner").write_text(f"{KEY}:{st.st_dev}:{st.st_ino}")
    return bare


def copy_ref(source, bare, src_ref, dst_ref, bundle_path):
    git(source, "bundle", "create", str(bundle_path), src_ref)
    sha = git(source, "rev-parse", src_ref)
    git(bare, "bundle", "unbundle", str(bundle_path))
    git(bare, "update-ref", dst_ref, sha)
    bundle_path.unlink()
    return sha


def test_divergent_wip_recovery():
    with tempfile.TemporaryDirectory(prefix="blood-runner-wip-", dir="/tmp") as tmp:
        root = Path(tmp)
        (root / ".synthetic").touch()
        wt(root, "sync", "init")
        base = root / "repos" / KEY
        bare = make_handoff_bare(root)
        task = "wip-task"
        branch = f"task/{task}/{KEY}"
        branch_ref = f"refs/heads/{branch}"
        wip_ref = f"refs/heads/wip/{branch}"

        # Seed a separate repository without enabling any Git transport.
        scratch = root / "scratch"
        git(root, "init", "--quiet", "--template=", "--initial-branch=main", str(scratch))
        copy_ref(base, scratch, "HEAD", "refs/heads/main", root / "base.bundle")
        git(scratch, "reset", "--hard", "HEAD")
        git(scratch, "checkout", "-q", "-b", "branch-side")
        (scratch / "a.txt").write_text("branch-work\n")
        git(scratch, "add", "a.txt")
        git(scratch, *USER, "commit", "-q", "-m", "branch work")
        branch_sha = copy_ref(scratch, bare, "HEAD", branch_ref, root / "b1.bundle")

        # Case 1: branch_only
        only = wt(root, "recover-wip", task)
        assert only["state"] == "branch_only" and only["selected"] == branch_sha

        # Case 2: wip_ahead (child of branch-side)
        git(scratch, "checkout", "-q", "-b", "wip-ahead")
        (scratch / "a.txt").write_text("branch-work\nwip-extra\n")
        git(scratch, "add", "a.txt")
        git(scratch, *USER, "commit", "-q", "-m", "wip ahead")
        wip_ahead_sha = copy_ref(scratch, bare, "HEAD", wip_ref, root / "b2.bundle")
        ahead = wt(root, "recover-wip", task)
        assert ahead["state"] == "wip_ahead" and ahead["selected"] == wip_ahead_sha

        # Case 3: divergent (WIP is sibling commit off main, not ancestor/descendant of branch)
        git(scratch, "checkout", "-q", "main")
        git(scratch, "checkout", "-q", "-b", "wip-diverged")
        (scratch / "wip.txt").write_text("unsaved wip snapshot\n")
        git(scratch, "add", "wip.txt")
        git(scratch, *USER, "commit", "-q", "-m", "divergent wip")
        wip_div_sha = copy_ref(scratch, bare, "HEAD", wip_ref, root / "b3.bundle")

        preserved = wt(root, "recover-wip", task)
        expected_ref = f"refs/tico/divergent-wip/{task}/{wip_div_sha}"
        assert preserved["state"] == "preserved_divergent"
        assert preserved["branch_tip"] == branch_sha
        assert preserved["wip_tip"] == wip_div_sha
        assert preserved["preserved_ref"] == expected_ref
        # Local repo now anchors the divergent WIP commit; bare peer refs stay untouched.
        assert git(base, "rev-parse", "--verify", expected_ref) == wip_div_sha
        assert git(bare, "rev-parse", "--verify", branch_ref) == branch_sha
        assert git(bare, "rev-parse", "--verify", wip_ref) == wip_div_sha
        # Re-running is idempotent.
        again = wt(root, "recover-wip", task)
        assert again["state"] == "preserved_divergent" and again["preserved_ref"] == expected_ref


def test_concurrent_cleanup_verification():
    with tempfile.TemporaryDirectory(prefix="blood-runner-cleanup-proof-", dir="/tmp") as tmp:
        root = Path(tmp)
        (root / ".synthetic").touch()
        wt(root, "sync", "init")
        task = "clean-1"
        added = wt(root, "add", task)
        work = root / added["path"]
        tracked = work / "README.md"
        if not tracked.exists():
            tracked = next(p for p in work.iterdir() if p.is_file() and p.name != ".git")
        original_bytes = tracked.read_bytes()

        # Clean capture + verify succeeds and removes the proof file.
        cap = wt(root, "verify-cleanup", task)
        assert cap["state"] == "captured"
        proof = root / f"tasks/.checkout-state/{task}/{KEY}.cleanup-proof"
        assert proof.is_file()
        ok = wt(root, "verify-cleanup", task)
        assert ok["state"] == "verified" and ok["head"] == cap["head"]
        assert not proof.exists()

        def expect_drift(mutate, expected_detail, restore):
            assert wt(root, "verify-cleanup", task)["state"] == "captured"
            mutate()
            try:
                err = wt(root, "verify-cleanup", task, refused=True)
                assert err["error"]["detail"] == expected_detail, (expected_detail, err)
            finally:
                restore()
                if proof.exists():
                    proof.unlink()

        # 1. Same-size, same-mtime byte edit (defeats stat-only checks).
        st = tracked.stat()
        mutated = bytearray(original_bytes)
        mutated[0] = ord("Z") if mutated[0] != ord("Z") else ord("Y")
        def edit_same_stat():
            tracked.write_bytes(bytes(mutated))
            os.utime(tracked, ns=(st.st_atime_ns, st.st_mtime_ns))
        def undo_edit():
            tracked.write_bytes(original_bytes)
            os.utime(tracked, ns=(st.st_atime_ns, st.st_mtime_ns))
        expect_drift(edit_same_stat, "concurrent_content_change", undo_edit)

        # 2. Untracked file added between capture and verify.
        untracked = work / "stray.txt"
        expect_drift(lambda: untracked.write_text("stray\n"), "concurrent_untracked_file",
                     lambda: untracked.unlink(missing_ok=True))

        # 3. Ignored file added between capture and verify.
        (work / ".gitignore").write_text("*.ignored\n")
        git(work, "add", ".gitignore")
        git(work, *USER, "commit", "-q", "-m", "add gitignore")
        ignored = work / "cache.ignored"
        expect_drift(lambda: ignored.write_text("ignored\n"), "concurrent_ignored_file",
                     lambda: ignored.unlink(missing_ok=True))

        # Inspect Git's ordinary commit message but reject a changed draft.
        meta_dir = Path(git(work, "rev-parse", "--absolute-git-dir"))
        message = meta_dir / "COMMIT_EDITMSG"
        saved = message.read_bytes()
        assert b"add gitignore" in saved
        expect_drift(lambda: message.write_bytes(b"next draft\n"), "concurrent_message_change",
                     lambda: message.write_bytes(saved))
        unknown = meta_dir / "extra-draft"
        expect_drift(lambda: unknown.write_bytes(b"keep me"), "parked metadata needs review",
                     lambda: unknown.unlink())

        # 4. Staged index change.
        def stage_change():
            tracked.write_bytes(bytes(mutated))
            git(work, "add", tracked.name)
        def unstage_change():
            git(work, "reset", "-q", "--hard", "HEAD")
        expect_drift(stage_change, "concurrent_index_change", unstage_change)

        # 5. Concurrent HEAD commit.
        prev_head = git(work, "rev-parse", "HEAD")
        def commit_change():
            tracked.write_bytes(bytes(mutated))
            git(work, "add", tracked.name)
            git(work, *USER, "commit", "-q", "-m", "external commit")
        expect_drift(commit_change, "concurrent_ref_change",
                     lambda: git(work, "reset", "-q", "--hard", prev_head))

        # 6. Concurrent .git/index.lock.
        lock = meta_dir / "index.lock"
        expect_drift(lambda: lock.write_text("locked"), "concurrent_lock",
                     lambda: lock.unlink(missing_ok=True))

        # 7. Concurrent symlink planted in checkout.
        link = work / "sneaky-link"
        expect_drift(lambda: link.symlink_to(tracked), "concurrent_symlink",
                     lambda: link.unlink(missing_ok=True))


if __name__ == "__main__":
    test_divergent_wip_recovery()
    test_concurrent_cleanup_verification()
    print("PASS divergent WIP preservation and concurrent cleanup mutation proof")
