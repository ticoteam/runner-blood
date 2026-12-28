"""Check physical cleanup and ordinary recovery inside one synthetic Git fixture."""
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from departed import REPOS, age_session, disposable, open_session, sweep_sessions  # noqa: E402
from worktrees import git, invoke  # noqa: E402


def allocated(tree):
    # Count independent filesystem observations, including the directory and
    # .git pointer. The common repository and its admin area are not charged.
    return sum(p.lstat().st_blocks * 512 for p in [tree, *tree.rglob("*")])


def exercise(root, listener):
    name = REPOS["ops"]
    invoke(root, "sync", name=name)
    base = root / "repos/fixture__ops"
    clean = ["clean-a", "clean-b"]
    dirty = ["draft", "extra", "ignored", "edited", "local"]
    ordered = [clean[0], *dirty, clean[1]]
    paths = {task: open_session(root, "ops", task) for task in ordered}
    trees = {task: root / path for task, path in paths.items()}
    parked = {task: root / "retired" / task / "fixture__ops" for task in ordered}

    def proof(task):
        return json.loads((root / "tasks/.checkout-state" / task / "fixture__ops.json").read_text())

    def sweep(**options):
        return sweep_sessions(root, listener, repositories={"ops": name}, assigned=[],
                              held=[], reclaim=True, **options)

    initial = {task: proof(task) for task in ordered}
    (trees["draft"] / "note.md").write_text("staged")
    git(trees["draft"], "add", "note.md")
    (trees["draft"] / "note.md").write_text("unstaged")
    (trees["extra"] / "extra.md").write_text("untracked")
    info = base / ".git/info"
    info.mkdir(exist_ok=True)
    (info / "exclude").write_text("notes/\n")
    (trees["ignored"] / "notes").mkdir()
    ignored = trees["ignored"] / "notes/ignored.md"
    ignored.write_text("ignored text")
    assert git(trees["ignored"], "check-ignore", "notes/ignored.md") == "notes/ignored.md"

    tracked = trees["edited"] / "fixture.txt"
    baseline = tracked.read_bytes()
    assert baseline and baseline == (trees[clean[0]] / "fixture.txt").read_bytes()
    altered = bytes([baseline[0] ^ 32]) + baseline[1:]
    before = tracked.stat()
    tracked.write_bytes(altered)
    os.utime(tracked, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = tracked.stat()
    assert altered != baseline and before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns

    git(trees["local"], "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-qm", "local only")
    tips = {task: git(tree, "rev-parse", "HEAD") for task, tree in trees.items()}
    origin = git(base, "rev-parse", "origin/main")
    assert tips["local"] != origin and all(tips[t] == origin for t in ordered if t != "local")
    metadata = {task: age_session(root, paths[task], 1000 + i) for i, task in enumerate(ordered)}
    expected = sum(allocated(trees[t]) for t in clean)
    assert expected > 0

    preview = sweep(review_only=True)
    assert preview["candidates"] == list(paths.values())
    assert preview["parked"] == preview["reclaimed"] == [] and preview["freed_bytes"] == 0
    assert all((p / ".git").is_file() for p in trees.values())

    report = sweep()
    assert report["candidates"] == list(paths.values())
    outcome = {key: report[key] for key in ("batches", "parked", "reclaimed", "freed_bytes")}
    assert report["batches"] == [len(ordered)], outcome
    assert report["reclaimed"] == [paths[t] for t in clean], outcome
    assert report["parked"] == [paths[t] for t in dirty]
    assert report["freed_bytes"] == expected, (report["freed_bytes"], expected)

    listings = git(base, "worktree", "list", "--porcelain").splitlines()
    for task in ordered:
        marker = proof(task)
        branch = initial[task]["branch"]
        assert marker["state"] == "retired" and marker["evicted"]
        assert marker["reclaim_intent"] == (task in clean)
        assert marker["head"] == tips[task] == git(base, "rev-parse", f"refs/heads/{branch}")
        assert marker["backup"] == f"refs/tico/recovery/{task}/{tips[task]}"
        assert git(base, "rev-parse", marker["backup"]) == tips[task]
        assert not os.path.lexists(trees[task])
        assert f"worktree {trees[task].resolve()}" not in listings
        if task in clean:
            assert not os.path.lexists(parked[task]) and not os.path.lexists(metadata[task])
            assert f"worktree {parked[task].resolve()}" not in listings
            assert f"branch refs/heads/{branch}" not in listings
        else:
            assert (parked[task] / ".git").is_file()
            assert f"worktree {parked[task].resolve()}" in listings
            assert f"branch refs/heads/{branch}" in listings
            assert Path((metadata[task] / "gitdir").read_text().strip()).resolve() == (parked[task] / ".git").resolve()

    wip = "refs/tico/session-wip"
    assert git(base, "show", f"{wip}/draft^2:note.md") == "staged"
    assert git(base, "show", f"{wip}/draft:note.md") == "unstaged"
    assert git(base, "show", f"{wip}/extra^3:extra.md") == "untracked"
    assert git(base, "show", f"{wip}/ignored^3:notes/ignored.md") == "ignored text"
    assert (parked["edited"] / "fixture.txt").read_bytes() == altered
    again = sweep()
    assert again["reclaimed"] == again["parked"] == [] and again["freed_bytes"] == 0

    for task in ordered:
        assert open_session(root, "ops", task) == paths[task]
        active = proof(task)
        assert active["state"] == "present" and not active["evicted"] and not active["reclaim_intent"]
        assert active["group"] == initial[task]["group"]
        assert git(trees[task], "rev-parse", "HEAD") == tips[task]
        assert git(trees[task], "symbolic-ref", "--short", "HEAD") == initial[task]["branch"]
        assert not os.path.lexists(parked[task])
        assert (trees[task] / "fixture.txt").read_bytes() == (altered if task == "edited" else baseline)
    assert git(trees["draft"], "show", ":note.md") == "staged"
    assert (trees["draft"] / "note.md").read_text() == "unstaged"
    assert (trees["extra"] / "extra.md").read_text() == "untracked"
    assert ignored.read_text() == "ignored text"
    assert not git(base, "for-each-ref", "--format=%(refname)", wip)
    print("PASS session reclamation", len(clean), "removed", len(dirty), "parked",
          len(ordered), "restored, allocated bytes", expected, flush=True)


with disposable() as workspace:
    exercise(*workspace)
