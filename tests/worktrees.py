"""Exercise worktree operations only on synthetic local repositories."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

RUNNER = Path(sys.argv[1]).resolve()
ENV = {
    "PATH": os.defpath,
    "HOME": "/dev/null",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ALLOW_PROTOCOL": "",
}
NAME = "fixture/project"


def git(path, *args):
    return subprocess.run(
        ["/usr/bin/git", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
        capture_output=True, text=True, cwd=path,
        env=ENV, timeout=15, check=True,
    ).stdout.strip()


def invoke(root, action, task="task-1", *, name=NAME, refused=False):
    # Inherited Git settings must have no effect on a runner-owned command.
    env = dict(ENV, GIT_DIR="not-a-repository", GIT_WORK_TREE="unrelated")
    result = subprocess.run(
        [RUNNER, "worktree", action, name, task], env=env, cwd=root,
        capture_output=True, text=True, timeout=30,
    )
    row = json.loads(result.stdout)
    assert result.returncode == int(refused), (action, result.returncode, row.get("error"))
    assert ("error" in row) == refused, action
    return row


def add_and_restore(root):
    base = root / "repos" / "fixture__project"
    sync = invoke(root, "sync")
    assert sync["head"] == git(base, "rev-parse", "main")
    assert not git(base, "remote")
    assert len(list((root / "mirrors").glob("*.bundle"))) == 1
    added = invoke(root, "add")
    path = root / added["path"]
    assert added["checkout_state"] == "ready" and not added["setup_pending"]
    assert added["expected_head"] == sync["head"]
    assert git(path, "symbolic-ref", "--short", "HEAD") == added["branch"]
    assert invoke(root, "add")["setup_runs"] == 1
    assert invoke(root, "setup")["setup_runs"] == 2
    (path / "draft.txt").write_text("synthetic draft")
    assert invoke(root, "inspect")["dirty"]
    backup = invoke(root, "backup")
    assert git(base, "rev-parse", backup["backup"]) == backup["head"]
    assert invoke(root, "grant")["granted"]
    retired = invoke(root, "cleanup")
    assert retired["state"] == "retired" and not retired["granted"]
    assert not path.exists()
    assert invoke(root, "cleanup")["state"] == "retired"
    restored = invoke(root, "restore")
    assert restored["group"] == added["group"]
    assert (path / "draft.txt").read_text() == "synthetic draft"
    assert restored["dirty"]


def attach_and_groups(root):
    first = invoke(root, "add")
    path = root / "tasks" / "task-2" / "fixture__project"
    path.parent.mkdir()
    git(root / "repos" / "fixture__project", "worktree", "add", "-b", "topic", str(path), "main")
    invoke(root, "add", "task-2", refused=True)
    attached = invoke(root, "attach", "task-2")
    assert attached["branch"] == "topic"
    assert attached["group"] != first["group"]
    assert invoke(root, "grant")["granted"]
    assert not invoke(root, "inspect", "task-2")["granted"]
    assert not invoke(root, "revoke")["granted"]
    git(path, "switch", "-c", "different")
    invoke(root, "inspect", "task-2", refused=True)
    (root / "turn-groups.json").write_text("not valid JSON")
    invoke(root, "grant", refused=True)


def recovery(root):
    row = invoke(root, "add")
    path = root / row["path"]
    marker = root / "tasks/.checkout-state/task-1/fixture__project.json"
    (path / ".fixture-setup-fail").touch()
    invoke(root, "setup", refused=True)
    assert invoke(root, "inspect")["checkout_state"] == "setup_failed"
    (path / ".fixture-setup-fail").unlink()
    invoke(root, "add", refused=True)
    assert invoke(root, "setup")["state"] == "present"
    progress = json.loads(marker.read_text())
    progress["checkout_state"] = "setup_running"
    marker.write_text(json.dumps(progress))
    invoke(root, "add", refused=True)
    assert invoke(root, "setup")["checkout_state"] == "ready"
    progress["task_id"] = "wrong"
    marker.write_text(json.dumps(progress))
    invoke(root, "cleanup", refused=True)
    assert (path / "fixture.txt").exists()


def interrupted_move(root):
    proof = root / "tasks/.checkout-state/task-1/fixture__project.json"
    tree = root / invoke(root, "add")["path"]
    stage = proof.with_name(proof.name + ".next-0")
    stage.write_text('{"incomplete"')
    (tree / "draft").write_text("kept")
    marker = invoke(root, "backup")
    marker["state"] = "retiring"
    proof.write_text(json.dumps(marker))
    parked = root / "retired/task-1/fixture__project"
    assert invoke(root, "cleanup")["state"] == "retired"
    assert not tree.exists() and (parked / "draft").read_text() == "kept"
    proof.write_text(json.dumps(marker))
    assert invoke(root, "cleanup")["state"] == "retired"
    for replacement in ("file", "link", "directory", "checkout"):
        if replacement == "file":
            tree.write_text("unrelated")
        elif replacement == "link":
            tree.symlink_to("unrelated")
        else:
            tree.mkdir()
            if replacement == "checkout":
                git(tree, "init", "--quiet", "--template=", "--initial-branch=unrelated")
        identity = tree.lstat().st_ino
        invoke(root, "restore", refused=True)
        assert tree.lstat().st_ino == identity and (parked / "draft").read_text() == "kept"
        assert json.loads(proof.read_text())["state"] == "retired"
        if replacement == "checkout":
            assert git(tree, "symbolic-ref", "--short", "HEAD") == "unrelated"
            tree.rename(root / "saved-unrelated")
        elif replacement == "directory":
            tree.rmdir()
        else:
            tree.unlink()
    original = proof.read_text()
    assert invoke(root, "restore")["state"] == "present"
    proof.write_text(original)
    assert invoke(root, "restore")["state"] == "present"
    assert stage.read_text() == '{"incomplete"' and (tree / "draft").read_text() == "kept"


def safety(root):
    for invalid in ("../escape", "a/.git", "one/two/three", "https://invalid.example/repo"):
        invoke(root, "add", name=invalid, refused=True)
    invoke(root, "add", "../bad", refused=True)
    (root / "unrelated").mkdir()
    (root / "tasks").symlink_to("unrelated", target_is_directory=True)
    invoke(root, "add", refused=True)
    assert not list((root / "unrelated").iterdir())
    (root / "tasks").unlink()
    row = invoke(root, "add")
    path = root / row["path"]
    (path / ".git").write_text("gitdir: ../unrelated\n")
    invoke(root, "inspect", refused=True)
    base = root / "repos/fixture__project/.git"
    (base / "hooks").mkdir(exist_ok=True)
    (base / "hooks/test-marker").write_text("inert")
    invoke(root, "sync", refused=True)


def repositories(root):
    original = invoke(root, "sync")
    base = root / "repos/fixture__project"
    mirror = root / "mirrors/fixture__project.git"
    assert git(mirror, "rev-parse", "HEAD") == original["head"]
    assert git(mirror, "rev-parse", "--is-bare-repository") == "true"
    assert not git(mirror, "remote")
    invoke(root, "add")
    (base / "new.txt").write_text("synthetic change")
    report = invoke(root, "report")
    assert report["worktrees"] == 2 and report["dirty"]
    assert json.loads((root / "repositories.json").read_text())[NAME] == report
    git(mirror, "branch", "local-only")
    invoke(root, "sync", refused=True)
    assert git(mirror, "rev-parse", "local-only") == original["head"]
    assert (base / "new.txt").read_text() == "synthetic change"


def placement(root):
    old = invoke(root, "sync")["head"]
    base = root / "repos/fixture__project"
    (base / "fixture.txt").write_text("next")
    identity = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")
    git(base, *identity, "commit", "-am", "Next")
    new = invoke(root, "sync")["head"]
    git(base, "switch", "-c", "returning", old)
    assert invoke(root, "place", "gen1")["state"] == "updated"
    assert git(base, "rev-parse", "HEAD") == new
    git(base, "switch", "-c", "local", old)
    assert invoke(root, "place", "gen1")["head"] == new
    assert git(base, "rev-parse", "HEAD") == old
    (base / "fixture.txt").write_text("pending local edits")
    assert invoke(root, "place", "gen2")["detail"] == "uncommitted changes"
    git(base, *identity, "commit", "-am", "Diverge")
    local = git(base, "rev-parse", "HEAD")
    assert invoke(root, "place", "gen3")["detail"] == "diverged"
    assert git(base, "rev-parse", "HEAD") == local
    assert (base / "fixture.txt").read_text() == "pending local edits"
    invoke(root, "fetchrepo", refused=True)
    base.rename(root / "previous")
    clone = invoke(root, "fetchrepo")
    assert clone == {"state": "cloned", "head": new}
    assert not (root / "repos/.fixture__project.part").exists()
    assert git(base, "rev-parse", "HEAD") == new and not git(base, "remote")
    assert (base / "fixture.txt").read_text() == "next"
    assert (root / "previous/fixture.txt").read_text() == "pending local edits"


def preserve_metadata(root):
    invoke(root, "sync")
    mirror = root / "mirrors/fixture__project.git"
    original = (mirror / "config").read_text()
    (mirror / "config").write_text("[broken\n")
    invoke(root, "sync", refused=True)
    assert (mirror / "config").read_text() == "[broken\n"
    (mirror / "config").write_text(original)
    lock = mirror / "refs/heads/main.lock"
    lock.write_text("held")
    invoke(root, "sync", refused=True)
    assert lock.read_text() == "held"
    lock.unlink()
    base = root / "repos/fixture__project/.git"
    managed = base / "tico-managed"
    managed.unlink()
    managed.symlink_to("config")
    invoke(root, "sync", refused=True)


def locked_metadata(root):
    task = invoke(root, "add")
    metadata = root / "repos/fixture__project/.git"
    original = (metadata / "index").read_bytes()
    linked = Path(git(root / task["path"], "rev-parse", "--absolute-git-dir"))
    for lock in (metadata / "config.lock", metadata / "index.lock",
                 metadata / "refs/heads/main.lock", linked / "index.lock"):
        lock.write_text("held")
        inode = lock.stat().st_ino
        os.utime(lock, (1, 1))
        result = invoke(root, "sync", refused=True)
        assert "git lock present" in result["error"]["detail"]
        assert lock.stat().st_ino == inode and lock.read_text() == "held"
        assert (metadata / "index").read_bytes() == original
        lock.unlink()
    proof = root / "tasks/.checkout-state/task-1/fixture__project.json"
    proof.unlink()
    os.mkfifo(proof)
    invoke(root, "inspect", refused=True)
    assert proof.is_fifo()


def request(root, **options):
    (root / ".repository-request.json").write_text(json.dumps(options))


def session_space(root):
    request(root, capacity=2)
    one = invoke(root, "session", "one")
    first = root / one["path"]
    base = root / "repos/fixture__project"
    (base / ".git/info").mkdir(exist_ok=True)
    (base / ".git/info/exclude").write_text("notes/\n")
    (first / "notes").mkdir()
    (first / "notes/ignored").write_text("keep")
    (first / "draft").write_text("staged")
    git(first, "add", "draft")
    (first / "draft").write_text("working")
    (first / "untracked").write_text("other")
    (root / "tasks/abandoned/fixture__project").mkdir(parents=True)
    second = root / invoke(root, "session", "two")["path"]
    os.utime(first, (1, 1))
    os.utime(second, (2, 2))
    assert first.is_dir()
    invoke(root, "grant", "one")
    invoke(root, "grant", "two")
    assert invoke(root, "session", "three", refused=True)["error"]["detail"] == "no idle session"
    assert first.is_dir() and second.is_dir()
    invoke(root, "revoke", "one")
    invoke(root, "revoke", "two")
    request(root, capacity=2, free_bytes=5 * 1024**3 - 1)
    assert invoke(root, "session", "two")["checkout_state"] == "ready"
    invoke(root, "session", "three", refused=True)
    assert first.is_dir() and second.is_dir()
    request(root, capacity=2)
    third = root / invoke(root, "session", "three")["path"]
    assert not first.exists() and second.is_dir() and third.is_dir()
    restored = invoke(root, "session", "one")
    assert restored["group"] == one["group"] and not restored["evicted"]
    assert git(first, "show", ":draft") == "staged"
    assert (first / "draft").read_text() == "working"
    assert (first / "untracked").read_text() == "other"
    assert (first / "notes/ignored").read_text() == "keep"
    assert not second.exists() and third.is_dir()
    invoke(root, "cleanup", "one")
    invoke(root, "session", "one", refused=True)
    assert not first.exists(), "ordinary retirement must remain explicit"


def publish(root):
    identity = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")
    base = root / "repos/fixture__project"
    mirror = root / "mirrors/fixture__project.git"
    branches = {}
    for task, leaf in [("first", "note"), ("second", "other"), ("conflict", "note")]:
        lane = root / invoke(root, "session", task)["path"]
        (lane / "memory").mkdir()
        (lane / "memory" / leaf).write_text(task)
        git(lane, "add", "memory")
        git(lane, *identity, "commit", "-q", "-m", task)
        branches[task] = git(lane, "rev-parse", "HEAD")
    old = git(base, "rev-parse", "main")
    (base / "fixture.txt").write_text("staged")
    git(base, "add", "fixture.txt")
    refused = invoke(root, "publish", "first", refused=True)
    assert refused["error"]["detail"] == "uncommitted base changes"
    assert git(base, "show", ":fixture.txt") == "staged"
    assert git(base, "rev-parse", "main") == old
    pending = invoke(root, "inspect", "first")
    assert pending["publish_base"] == old and pending["publish_target"] == branches["first"]
    invoke(root, "cleanup", "first", refused=True)
    # Resume after the local fast-forward but before refreshing the mirror.
    git(base, "restore", "--source=HEAD", "--worktree", "--staged", "fixture.txt")
    git(base, "merge", "--ff-only", branches["first"])
    assert git(mirror, "rev-parse", "main") == old
    done = invoke(root, "publish", "first")
    assert done["published"] == branches["first"] and not done["publish_target"]
    assert git(mirror, "rev-parse", "main") == branches["first"]
    merged = invoke(root, "publish", "second")["published"]
    assert git(base, "show", "--no-patch", "--format=%P", merged).split() == [branches["first"], branches["second"]]
    assert git(mirror, "show", "main:memory/note") == "first"
    assert git(mirror, "show", "main:memory/other") == "second"
    assert invoke(root, "publish", "second")["published"] == merged
    invoke(root, "publish", "conflict", refused=True)
    assert git(base, "rev-parse", "main") == git(mirror, "rev-parse", "main") == merged
    assert git(base, "status", "--porcelain") == ""
    assert invoke(root, "inspect", "conflict")["head"] == branches["conflict"]


def burst_checkout(root):
    base = root / "repos/fixture__project"
    mirror = root / "mirrors/fixture__project.git"
    initial = invoke(root, "sync")["head"]
    assert invoke(root, "burst-ready")["state"] == "published"
    invoke(root, "burst-ready", name="fixture/other", refused=True)
    invoke(root, "burst-publish", name="../unsafe", refused=True)
    marker = base / ".git/tico-managed"
    marker.write_text("fixture/other")
    invoke(root, "burst-ready", refused=True)
    invoke(root, "burst-publish", refused=True)
    marker.write_text(NAME)
    git(base, "switch", "-c", "alternate")
    invoke(root, "burst-ready", refused=True)
    invoke(root, "burst-publish", refused=True)
    git(base, "switch", "main")
    (base / "fixture.txt").write_text("synthetic result")
    invoke(root, "burst-ready", refused=True)
    invoke(root, "burst-publish", refused=True)
    git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-am", "completed turn")
    new = git(base, "rev-parse", "HEAD")
    invoke(root, "burst-ready", refused=True)
    assert git(mirror, "rev-parse", "HEAD") == initial
    assert invoke(root, "burst-publish")["state"] == "published"
    assert git(mirror, "show", "main:fixture.txt") == "synthetic result"
    assert git(mirror, "rev-parse", "HEAD") == new
    assert invoke(root, "burst-ready")["state"] == "published"
    (base / "draft").write_text("pending")
    invoke(root, "burst-ready", refused=True)
    assert (base / "draft").read_text() == "pending"
    (base / "draft").unlink()
    # A published ancestor is still safe even after the mirror moved ahead.
    git(base, "branch", "-m", "ahead")
    git(base, "switch", "-c", "main", initial)
    assert invoke(root, "burst-ready")["state"] == "published"
    unavailable = root / "unavailable.git"
    mirror.rename(unavailable)
    invoke(root, "burst-ready", refused=True)
    invoke(root, "burst-publish", refused=True)
    assert not mirror.exists() and git(unavailable, "rev-parse", "HEAD") == new


def freshness(root):
    first = invoke(root, "sync")["head"]
    base = root / "repos/fixture__project"
    assert invoke(root, "fetch")["mode"] == "foreground"
    request(root, now_ms=14999)
    assert invoke(root, "fetch")["mode"] == "fresh"
    assert invoke(root, "fetch", "other")["mode"] == "foreground"
    (base / "fixture.txt").write_text("synthetic next revision")
    git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-am", "Change")
    second = invoke(root, "sync")["head"]
    assert first != second
    assert git(root / "mirrors/fixture__project.git", "rev-parse", "HEAD") == second
    request(root, now_ms=15500, chat=True)
    chat = invoke(root, "fetch", "chat")
    assert chat["mode"] == "background" and chat["state"]["tracked"] == first
    assert git(base, "rev-parse", "refs/tico/fetched/origin/main") == second
    assert git(base, "rev-parse", "refs/remotes/origin/main") == first
    assert not (base / ".git/FETCH_HEAD").exists()
    assert invoke(root, "fetch", "chat2")["state"]["tracked"] == second
    request(root, now_ms=16000, hint=True, chat=True)
    assert invoke(root, "fetch", "chat2")["mode"] == "foreground"
    request(root, now_ms=17000, pushed=True)
    assert invoke(root, "fetch", "push")["mode"] == "pushed"
    request(root, now_ms=18000)
    assert invoke(root, "fetch", "push")["mode"] == "fresh"
    request(root, now_ms=317000, chat=True)
    assert invoke(root, "fetch", "later")["mode"] == "foreground"


def watcher(root):
    invoke(root, "sync")
    program = root / "repos/fixture__project/watcher-task-1.txt"
    lines = ["synthetic-private", "tico-event invalid", 'tico-event {"op":"invalid","key":"bad"}']
    lines += ["tico-event " + json.dumps(dict(op="task", key=str(i), incident=i == 1,
                                               unknown=True, title="synthetic-private")) for i in range(51)]
    program.write_text("\n".join(lines))
    request(root, accepted=False)
    first = invoke(root, "watch")
    assert len(first["events"]) == 50 and first["counter"] == 0
    assert "invalid" in first["log"] and '"50"' in first["log"]
    assert "synthetic-private" not in json.dumps(first)
    assert "incident" not in first["events"][0] and first["events"][1]["incident"]
    assert "unknown" not in first["events"][1]
    request(root, now_ms=59999)
    assert invoke(root, "watch")["state"] == "waiting"
    request(root, now_ms=60000)
    assert invoke(root, "watch")["counter"] == 1
    request(root, now_ms=120000, every=59)
    invoke(root, "watch", refused=True)
    request(root, now_ms=120000, timeout=1, fixture_timeout=True)
    invoke(root, "watch", refused=True)
    request(root, now_ms=120000)
    assert invoke(root, "watch")["counter"] == 2


if __name__ == "__main__":
    from burst_recovery import burst_recovery

    for test in (add_and_restore, attach_and_groups, recovery, interrupted_move, safety, repositories, preserve_metadata, locked_metadata, freshness, watcher, placement, session_space, publish, burst_checkout):
        with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as tmp:
            workspace = Path(tmp)
            (workspace / ".synthetic").touch()
            test(workspace)
        print("PASS", test.__name__)
    burst_recovery()
    print("PASS burst_recovery")
