"""Real Git refs in two disposable local repositories, with no configured remote."""
import json
from pathlib import Path
import threading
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


def destination(root):
    bare = root / "handoffs" / f"{KEY}.git"
    bare.mkdir(parents=True)
    git(bare, "init", "--bare", "--quiet", "--template=", "--initial-branch=main")
    (bare / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = true\n")
    st = bare.stat()
    Path(f"{bare}.owner").write_text(f"{KEY}:{st.st_dev}:{st.st_ino}")
    return bare


def managed(case):
    from integration import fixture, run

    with fixture([], "stream-events") as hub:
        cfg = hub.root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), synthetic=dict(departed=dict(handoff=case != "disabled")))))
        relative = open_session(hub.root, "ops", TASK)
        tree = hub.root / relative
        bare = destination(hub.root)
        (tree / ".gitignore").write_text("schema.d.ts\nci-results/\n*.local.md\nnode_modules/\n")
        (tree / "one.txt").write_text("original")
        git(tree, "add", ".gitignore", "one.txt")
        git(tree, *USER, "commit", "-qm", "initial")
        first = git(tree, "rev-parse", "HEAD")
        copy(tree, bare, REF, hub.root / "initial.bundle")
        git(bare, "update-ref", REF, first)
        (tree / "one.txt").write_text("amended")
        git(tree, *USER, "commit", "-qam", "amended", "--amend")
        head = git(tree, "rev-parse", "HEAD")
        (tree / "notes.local.md").write_text("my note")
        assert head != first and git(tree, "merge-base", first, head) == git(tree, "rev-parse", "HEAD^")
        if case in ("gone", "own", "disabled"):
            for filename in ("two.txt", "schema.d.ts", "node_modules/pkg/index.js", "ci-results/junit.xml"):
                file = tree / filename
                file.parent.mkdir(exist_ok=True, parents=True)
                file.write_bytes(b"preserve " + filename.encode() + b"\0\n")
            (tree / "draft").write_text("staged")
            git(tree, "add", "draft")
            (tree / "draft").write_text("unstaged")
        if case == "gone":
            bare = bare.rename(hub.root / "unavailable")
        before = snapshot(tree)
        proof = json.loads((hub.root / "tasks/.checkout-state" / TASK / f"{KEY}.json").read_text())
        detail = {k: proof[k] for k in ("expected_head", "checkout_target", "expected_base", "checkout_state")}
        if case in ("moved", "gone", "disabled"):
            detail["left_behind"] = "r2"
        listing = dict(id="old", owner="bot:ops", repo="fixture/ops", full_name="fixture/ops", task_id=TASK,
                       path=relative, branch=BRANCH, state="present", task_status="open",
                       detail_json=json.dumps(detail))
        if case == "own":
            listing.update(task_status="done", task_closed=True)
        elif case == "boolean":
            listing.update(task_status="done", task_closed=True, detail_json=dict(left_behind=True))
        requested = threading.Event()
        observations = []
        original = hub.handle

        def stream(path, out):
            if requested.wait(10):
                out.write(b'event: runner\nid: 1\ndata: {"kind":"worktrees"}\n\n')
                out.flush()
            hub.release.wait(10)

        def handle(route, data, key):
            if route == "runners/me/worktrees":
                requested.set()
                return 200, {"worktrees": [listing]}
            status, reply = original(route, data, key)
            if route == "runners/assignments":
                reply[0].update(bot="ops", fixture_repository="fixture/ops")
            if route == "runners/heartbeat":
                if not requested.is_set():
                    reply["worktree_actions"] = [dict(link_id="old", action="remove")]
                else:
                    observations.extend(data["worktrees"])
                    reply["restart"] = True
            return status, reply

        hub.handle, hub.stream = handle, stream
        run(hub)
        assert len(observations) == 1
        report = observations[0]
        assert git(bare, "rev-parse", REF) == first
        parked = hub.root / "retired" / TASK / KEY
        if case in ("moved", "boolean"):
            assert report["state"] == "removed" and not tree.exists()
            assert git(bare, "rev-parse", WIP) == head
            assert git(bare, "show", WIP + ":one.txt") == "amended"
            assert (parked / "notes.local.md").read_text() == "my note"
            assert "notes.local.md" not in git(bare, "ls-tree", "-r", "--name-only", WIP).splitlines()
        else:
            if case == "open":
                assert report["state"] == "skipped"
            elif case == "own":
                assert report["error"] == "kept: ignored files"
            else:
                assert report["error"] == "Worktree action failed; history kept"
            assert not parked.exists() and snapshot(tree) == before
            assert git(tree, "rev-parse", "HEAD") == head
            if case in ("gone", "own", "disabled"):
                assert git(tree, "show", ":draft") == "staged"
            assert not git(bare, "for-each-ref", "--format=%(objectname)", WIP)


def exercise(case):
    with disposable() as (root, listener):
        relative = open_session(root, "ops", TASK)
        tree = root / relative
        assert git(tree, "symbolic-ref", "HEAD") == REF
        assert not git(tree, "remote")
        bare = destination(root)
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
        if case not in ("amended", "forward", "missing-blob", "retry"):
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
        if case in ("retry", "missing-blob"):
            # The ref and commit exist in both controls. Only one has the
            # blob for the amended file. No alternate or linked objects.
            objects = root / "repos" / KEY / ".git/objects"
            for name in ("HEAD", "HEAD^{tree}", "HEAD:one.txt"):
                if case == "missing-blob" and name == "HEAD:one.txt":
                    continue
                oid = git(tree, "rev-parse", name)
                source = objects / oid[:2] / oid[2:]
                target = bare / "objects" / oid[:2] / oid[2:]
                target.parent.mkdir(exist_ok=True)
                assert not target.exists()
                target.write_bytes(source.read_bytes())
            git(bare, "update-ref", WIP, head)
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
        if case in ("gone", "collision", "own", "hook", "missing-blob"):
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
    for scenario in ("moved", "gone", "disabled", "own", "open", "boolean"):
        managed(scenario)
        print("PASS managed task handoff", scenario, flush=True)
    for scenario in ("amended", "gone", "collision", "own", "hook", "forward", "loose", "retry", "missing-blob"):
        exercise(scenario)
        print("PASS synthetic departed publication", scenario, flush=True)
