"""Real Git refs in two disposable local repositories, with no configured remote."""
import json
from pathlib import Path
import threading
import sys

sys.dont_write_bytecode = True
from departed import age_session, disposable, open_session, sweep_sessions  # noqa: E402
from worktrees import git, invoke  # noqa: E402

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


def drive(hub, listing, action):
    from integration import run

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
                reply["worktree_actions"] = [dict(link_id="old", action=action)]
            else:
                observations.extend(data["worktrees"])
                reply["restart"] = True
        return status, reply

    previous = hub.stream
    hub.handle, hub.stream = handle, stream
    try:
        run(hub)
    finally:
        hub.handle, hub.stream = original, previous
    assert len(observations) == 1
    return observations[0]


def receive(source, first, head, saved, mode):
    """Recreate just the bare refs on another disk, with no checkout or proof copied."""
    from integration import fixture

    with fixture([], "stream-events") as hub:
        cfg = hub.root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), synthetic=dict(departed=dict(handoff=True)))))
        invoke(hub.root, "sync", name="fixture/ops")
        base = hub.root / "repos" / KEY
        tree = hub.root / "tasks" / TASK / KEY
        bare = destination(hub.root)
        if mode != "absent":
            copy(source, bare, WIP, hub.root / "incoming.bundle")
            task_tip, wip_tip = head, saved
            if mode == "branch-newer":
                task_tip, wip_tip = saved, head
            if mode == "diverged":
                wip_tip = git(bare, *USER, "commit-tree", f"{saved}^{{tree}}", "-p", first, "-m", "other")
            if mode != "snapshot-only":
                git(bare, "update-ref", REF, task_tip)
            if mode not in ("task-only", "rewound", "local-ahead"):
                git(bare, "update-ref", WIP, wip_tip)
        if mode in ("rewound", "absent", "local-ahead", "retry", "active"):
            # A local copy can be newer but it cannot prove publication.
            copy(source, base, WIP, hub.root / "local.bundle")
            git(base, "update-ref", REF, head if mode == "active" else saved)
        marker = hub.root / "tasks/.checkout-state" / TASK / f"{KEY}.json"
        if mode in ("retry", "active"):
            open_session(hub.root, "ops", TASK)
            (tree / "one.txt").write_bytes(b"work in progress")
            staged = snapshot(tree)
            proof = marker.read_bytes()
        if mode == "occupied":
            tree.mkdir(parents=True)
            (tree / "draft").write_bytes(b"unowned")
        before = git(bare, "for-each-ref")
        local = git(base, "for-each-ref", REF)
        recovery = dict(branch=BRANCH, published_head=first, published_heads=[first],
                        fallback_branch="tico/task-000-recovery")
        if mode == "missing-earlier":
            recovery["published_heads"] = ["1" * 40, first]
        if mode == "missing-latest":
            recovery["published_head"] = "1" * 40
        if mode == "rewound":
            recovery["published_head"] = saved
        if mode == "empty":
            recovery["published_head"] = ""
        if mode == "malformed":
            recovery["published_heads"] = ["main", first]
        detail = {} if mode == "restore" else dict(checkout_state="queued", setup_pending=True, recovery=recovery)
        listing = dict(id="old", owner="bot:ops", repo="fixture/ops", task_id=TASK, branch=BRANCH,
                       path=str(tree.relative_to(hub.root)), state="pending", detail_json=json.dumps(detail))
        report = drive(hub, listing, "restore" if mode == "restore" else "prepare")
        assert git(bare, "for-each-ref") == before and not git(base, "remote")
        if mode in ("retry", "active"):
            assert git(base, "for-each-ref", REF) == local
            assert snapshot(tree) == staged and marker.read_bytes() == proof
            assert report["dirty"] and report["state"] == "present"
            if mode == "retry":
                assert report["last_commit"] == saved and not report["error"]
            else:
                assert report["last_commit"] == head and report["error"] == "Worktree action failed; history kept"
        elif mode in ("restore", "prepare", "branch-newer", "snapshot-only", "task-only", "local-ahead"):
            tip = head if mode == "task-only" else saved
            assert report["state"] == "present" and report["checkout_state"] == "ready" and not report["error"]
            assert report["last_commit"] == report["checkout_target"] == git(tree, "rev-parse", "HEAD") == tip
            assert git(tree, "symbolic-ref", "HEAD") == REF
            assert (tree / "one.txt").read_text() == "amended"
            if tip == saved:
                assert git(tree, "rev-parse", "HEAD^") == head
                assert (tree / "two.txt").read_bytes() == b"two\n"
            else:
                assert not (tree / "two.txt").exists()
            assert not any((tree / name).exists() for name in ("ci-results", "schema.d.ts", "notes.local.md"))
            assert not git(tree, "status", "--porcelain")
        else:
            assert report["error"] == "Worktree action failed; history kept", mode
            assert git(base, "for-each-ref", REF) == local
            assert not marker.exists()
            if mode == "occupied":
                assert snapshot(tree) == {"draft": b"unowned"}
            else:
                assert not tree.exists()
        print("PASS managed task recovery", mode, flush=True)


def managed(case):
    from integration import fixture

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
        git(tree, *USER, "commit", "-qam", "amended", *([] if case == "carry" else ["--amend"]))
        head = git(tree, "rev-parse", "HEAD")
        (tree / "notes.local.md").write_text("my note")
        common = git(tree, "merge-base", first, head)
        assert head != first and common == (first if case == "carry" else git(tree, "rev-parse", "HEAD^"))
        if case == "carry":
            (tree / "two.txt").write_bytes(b"two\n")
            (tree / "schema.d.ts").write_text("export type A = 1;\n")
            (tree / "ci-results").mkdir()
            (tree / "ci-results/junit.xml").write_text("<testsuite/>\n")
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
        if case in ("moved", "gone", "disabled", "carry"):
            detail["left_behind"] = "r2"
        listing = dict(id="old", owner="bot:ops", repo="fixture/ops", full_name="fixture/ops", task_id=TASK,
                       path=relative, branch=BRANCH, state="present", task_status="open",
                       detail_json=json.dumps(detail))
        if case == "own":
            listing.update(task_status="done", task_closed=True)
        elif case == "boolean":
            listing.update(task_status="done", task_closed=True, detail_json=dict(left_behind=True))
        report = drive(hub, listing, "remove")
        assert git(bare, "rev-parse", REF) == (head if case == "carry" else first)
        parked = hub.root / "retired" / TASK / KEY
        if case == "carry":
            assert report["state"] == "removed" and not tree.exists()
            saved = git(bare, "rev-parse", WIP)
            assert git(bare, "rev-parse", saved + "^") == head
            assert (parked / "notes.local.md").read_text() == "my note"
            for mode in ("prepare", "restore", "task-only", "snapshot-only", "branch-newer", "missing-earlier",
                         "missing-latest", "absent", "rewound", "diverged", "empty", "malformed", "occupied",
                         "local-ahead", "retry", "active"):
                receive(bare, first, head, saved, mode)
        elif case in ("moved", "boolean"):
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
    for scenario in ("moved", "gone", "disabled", "own", "open", "boolean", "carry"):
        managed(scenario)
        print("PASS managed task handoff", scenario, flush=True)
    for scenario in ("amended", "gone", "collision", "own", "hook", "forward", "loose", "retry", "missing-blob"):
        exercise(scenario)
        print("PASS synthetic departed publication", scenario, flush=True)
