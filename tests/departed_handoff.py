"""Real Git refs in two disposable local repositories, with no configured remote."""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from departed import age_session, disposable, open_session, sweep_sessions  # noqa: E402
from worktrees import git  # noqa: E402

KEY = "fixture__ops"
TASK = "amended"
BRANCH = f"task/{TASK}/{KEY}"
REF = f"refs/heads/{BRANCH}"
WIP = f"refs/heads/wip/{BRANCH}"
USER = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")


def snapshot(tree):
    return {str(p.relative_to(tree)): p.read_bytes() for p in tree.rglob("*") if p.is_file()}


def copy(source, target, ref, bundle):
    git(source, "bundle", "create", str(bundle), ref)
    git(target, "bundle", "unbundle", str(bundle))


def exercise(case):
    with disposable() as (root, listener):
        relative = open_session(root, "ops", TASK)
        tree = root / relative
        assert git(tree, "symbolic-ref", "HEAD") == REF
        assert not git(tree, "remote")
        bare = root / "handoffs" / f"{KEY}.git"
        bare.mkdir(parents=True)
        git(bare, "init", "--bare", "--quiet", "--template=", "--initial-branch=main")
        (bare / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = true\n")
        st = bare.stat()
        Path(f"{bare}.owner").write_text(f"{KEY}:{st.st_dev}:{st.st_ino}")
        (tree / "one.txt").write_bytes(b"first\n")
        (tree / ".gitignore").write_text("schema.d.ts\nci-results/\n*.local.md\nnode_modules/\n")
        git(tree, "add", ".gitignore", "one.txt")
        git(tree, *USER, "commit", "-qm", "first")
        original = git(tree, "rev-parse", "HEAD")
        copy(tree, bare, REF, root / "published.bundle")
        git(bare, "update-ref", REF, original)
        changed = b"one reworked\n"
        (tree / "one.txt").write_bytes(changed)
        amend = [] if case == "forward" else ["--amend"]
        git(tree, *USER, "commit", *amend, "-qam", "rework")
        head = git(tree, "rev-parse", "HEAD")
        assert head != original
        shared = git(tree, "merge-base", original, head)
        assert shared == (original if case == "forward" else git(tree, "rev-parse", "HEAD^"))
        if case not in ("amended", "forward"):
            for filename in ("two.txt", "notes.local.md", "schema.d.ts", "node_modules/pkg/index.js",
                             "ci-results/junit.xml"):
                file = tree / filename
                file.parent.mkdir(exist_ok=True, parents=True)
                file.write_bytes(b"preserve " + filename.encode() + b"\0\n")
        if case in ("collision", "gone"):
            (tree / "draft").write_text("staged")
            git(tree, "add", "draft")
            (tree / "draft").write_text("unstaged")
        if case == "collision":
            git(bare, "update-ref", WIP, original)
        if case == "hook":
            (bare / "hooks").mkdir(exist_ok=True)
            (bare / "hooks/post-receive").write_text("untrusted")
        before = snapshot(tree)
        refs = git(bare, "show-ref")
        if case == "gone":
            bare = bare.rename(root / "unavailable")
        age_session(root, relative, 1000)

        def sweep():
            report = sweep_sessions(root, listener, handoff=True, held=[], assigned=["ops"] if case == "own" else [])
            assert report["freed_bytes"] == 0
            return report

        result = sweep()
        assert result["candidates"] == ([] if case == "own" else [relative]), case
        if case in ("gone", "collision", "own", "hook"):
            assert result["parked"] == [] and sweep()["parked"] == [], case
            assert git(bare, "show-ref") == refs and git(tree, "rev-parse", "HEAD") == head
            assert snapshot(tree) == before and not (root / "retired" / TASK / KEY).exists()
            if case in ("gone", "collision"):
                assert git(tree, "show", ":draft") == "staged"
            return

        assert result["parked"] == [relative] and not tree.exists(), case
        assert git(bare, "rev-parse", REF) == (head if case == "forward" else original)
        recovery = REF if case == "forward" else WIP
        saved = git(bare, "rev-parse", recovery)
        if case == "loose":
            assert git(bare, "rev-parse", saved + "^") == head
        else:
            assert saved == head
        if case == "forward":
            assert not git(bare, "for-each-ref", "--format=%(objectname)", WIP)
        assert sweep()["candidates"] == []
        # Prove that the published closure alone reconstructs the work.
        fresh = root / "restore"
        fresh.mkdir()
        git(fresh, "init", "--quiet", "--template=", "--initial-branch=main")
        copy(bare, fresh, recovery, root / "recovered.bundle")
        git(fresh, "checkout", "--quiet", "--detach", saved)
        assert (fresh / "one.txt").read_bytes() == changed
        expected = {".gitignore", "one.txt", "fixture.txt"}
        if case == "loose":
            expected.add("two.txt")
            assert (fresh / "two.txt").read_bytes() == before["two.txt"]
        assert set(git(fresh, "ls-files").splitlines()) == expected
        assert open_session(root, "ops", TASK) == relative
        assert git(tree, "rev-parse", "HEAD") == head
        if case == "loose":
            for path in ("schema.d.ts", "notes.local.md", "two.txt"):
                assert (tree / path).read_bytes() == before[path]


if __name__ == "__main__":
    for scenario in ("amended", "gone", "collision", "own", "hook", "forward", "loose"):
        exercise(scenario)
        print("PASS synthetic departed publication", scenario, flush=True)
