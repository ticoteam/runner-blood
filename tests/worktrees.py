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
        ["/usr/bin/git", *args], capture_output=True, text=True, cwd=path,
        env=ENV, timeout=15, check=True,
    ).stdout.strip()


def invoke(root, action, task="task-1", *, name=NAME, refused=False):
    # Inherited Git settings must have no effect on a runner-owned command.
    env = dict(ENV, GIT_DIR="not-a-repository", GIT_WORK_TREE="unrelated")
    result = subprocess.run(
        [RUNNER, "worktree", action, name, task], env=env, cwd=root,
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == int(refused), (action, result.returncode)
    row = json.loads(result.stdout)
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


if __name__ == "__main__":
    for test in (add_and_restore, attach_and_groups, recovery, safety):
        with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as tmp:
            workspace = Path(tmp)
            (workspace / ".synthetic").touch()
            test(workspace)
        print("PASS", test.__name__)
