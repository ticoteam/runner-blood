"""Disposable Git sessions only. Parked directories still occupy the same disk."""
from contextlib import contextmanager
from functools import partial
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from worktrees import ENV, RUNNER, git, invoke  # noqa: E402

REPOS = {bot: f"fixture/{bot}" for bot in ("ops", "qa", "here", "back")}
ASSIGNED = ["here", "back"]


@contextmanager
def disposable():
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as directory, socket.socket() as listener:
        root = Path(directory)
        (root / ".synthetic").touch()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        yield root, listener
        assert not select.select([listener], [], [], 0)[0], "restore contacted the hub"


def open_session(root, bot, task):
    row = invoke(root, "session", task, name=REPOS[bot])
    assert row["session"] and row["checkout_state"] == "ready"
    assert row["path"] == f"tasks/{task}/fixture__{bot}"
    return row["path"]


def age_session(root, relative, stamp, *, recent=None):
    tree = root / relative
    # Resolve from the real Git registration. Concurrent lanes for a
    # repository need not have its basename as their admin directory.
    admin = Path(git(tree, "rev-parse", "--absolute-git-dir")).resolve(strict=True)
    assert admin.parent == (root / "repos" / tree.name / ".git/worktrees").resolve(strict=True)
    for name, path in (("root", tree), ("index", admin / "index"), ("log", admin / "logs/HEAD")):
        assert not path.is_symlink()
        if name != recent:
            os.utime(path, (stamp, stamp), follow_symlinks=False)
    return admin


def sweep_sessions(root, listener, **fields):
    spec = dict(repositories=REPOS)
    spec.update(fields)
    config = dict(runner_id="test", token="synthetic", synthetic=dict(departed=spec),
                  url=f"http://127.0.0.1:{listener.getsockname()[1]}")
    (root / "runner.json").write_text(json.dumps(config))
    proc = subprocess.run([RUNNER, "maintenance", "departed"], cwd=root, env=ENV,
                          timeout=90, capture_output=True, check=True)
    assert not select.select([listener], [], [], 0)[0], "cleanup contacted the hub"
    return json.loads(proc.stdout)


def exercise(root, listener):
    for repo in REPOS.values():
        invoke(root, "sync", name=repo)

    session = partial(open_session, root)
    age = partial(age_session, root)

    # Both populations span a ten-item batch but fit the local 30-lane cap.
    ops = [session("ops", f"ops{i:02}") for i in range(12)]
    qa = [session("qa", f"qa{i:02}") for i in range(11)]
    here = [session("here", "open"), session("here", "paused")]
    back = session("back", "back00")
    recent = [session("qa", f"recent-{part}") for part in ("root", "index", "log")]

    first = root / ops[0]
    base = root / "repos/fixture__ops"
    branch = git(first, "symbolic-ref", "--short", "HEAD")
    git(first, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-qm", "local only")
    unpushed = git(first, "rev-parse", "HEAD")
    assert unpushed != git(base, "rev-parse", "origin/main")
    (first / "draft.md").write_text("staged draft")
    git(first, "add", "draft.md")
    (first / "draft.md").write_text("later draft")
    (first / "extra.md").write_text("untracked draft")

    for i, path in enumerate(ops):
        age(path, 1000 + i)
    for i, path in enumerate(qa):
        age(path, 800 if i == 0 else 2000 + i)
    for i, path in enumerate(here):
        age(path, 300 + i)
    age(back, 500)
    for path, part in zip(recent, ("root", "index", "log")):
        age(path, 100, recent=part)

    def active(paths):
        for path in paths:
            assert (root / path / ".git").is_file(), path

    def parked(paths):
        for path in paths:
            assert not (root / path).exists(), path
            _, task, repo = Path(path).parts
            assert (root / "retired" / task / repo / ".git").is_file(), path

    def sweep(**fields):
        result = sweep_sessions(root, listener, **fields)
        assert result["freed_bytes"] == 0
        return result

    def skipped(**fields):
        assert sweep(**fields)["parked"] == []
        active(ops + qa + here + [back] + recent)

    skipped(held=[])  # No answer about assignments.
    skipped(assigned=ASSIGNED)  # No answer about open files.
    skipped(assigned=ASSIGNED, wake=True, held=[])
    skipped(assigned=[*ASSIGNED, "qa"], held=[f"{ops[0]}/draft.md", *ops[1:]])
    skipped(assigned=[*ASSIGNED, "qa", "alias"], held=[],
            repositories=dict(REPOS, alias=REPOS["ops"]))

    # A process opens a file beneath the oldest candidate after discovery.
    # The stopping condition falls in the middle of the second batch.
    low = sweep(assigned=ASSIGNED, held=[], arriving_held=[f"{qa[0]}/fixture.txt"], enough=len(ops))
    assert low["candidates"] == [qa[0], *ops, *qa[1:]]
    assert low["parked"] == ops and low["batches"] == [10, 2]
    parked(ops)
    active(qa + here + [back] + recent)
    wip = "refs/tico/session-wip/ops00"
    assert git(base, "rev-parse", branch) == unpushed
    assert git(base, "rev-parse", f"refs/tico/recovery/ops00/{unpushed}") == unpushed
    assert git(base, "show", f"{wip}^2:draft.md") == "staged draft"
    assert git(base, "show", f"{wip}:draft.md") == "later draft"
    assert git(base, "show", f"{wip}^3:extra.md") == "untracked draft"

    # After wake the first fresh answer releases back. A newer answer
    # reassigns it between discovery and removal, before it can be parked.
    assert sweep(assigned=ASSIGNED, wake=True, held=[])["parked"] == []
    active(qa + here + [back] + recent)
    wake = sweep(assigned=ASSIGNED, wake=True, refreshed=["here"], returned=ASSIGNED, held=[])
    assert wake["candidates"] == [back, *qa]
    assert wake["parked"] == qa and wake["batches"] == [10, 1]
    parked(ops + qa)
    active(here + [back] + recent)

    # Recover through normal session acquisition, including the exact staged,
    # unstaged and untracked versions. No private working tree is involved.
    assert session("ops", "ops00") == ops[0]
    assert git(first, "rev-parse", "HEAD") == unpushed
    assert git(first, "symbolic-ref", "--short", "HEAD") == branch
    assert git(first, "show", ":draft.md") == "staged draft"
    assert (first / "draft.md").read_text() == "later draft"
    assert (first / "extra.md").read_text() == "untracked draft"
    assert not git(base, "for-each-ref", "--format=%(refname)", wip)
    parked(ops[1:] + qa)
    active([ops[0], *here, back, *recent])
    assert not select.select([listener], [], [], 0)[0], "restore contacted the hub"
    print("PASS departed sessions, batches", low["batches"], wake["batches"],
          "Git draft recovery, no hub connections, freed_bytes 0", flush=True)


if __name__ == "__main__":
    with disposable() as workspace:
        exercise(*workspace)
