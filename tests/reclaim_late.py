"""Hosted Git reclamation with a single writer inserted between clean proofs."""
import json
import os
import sys

sys.dont_write_bytecode = True
from departed import REPOS, age_session, disposable, open_session, sweep_sessions  # noqa: E402
from worktrees import git  # noqa: E402


with disposable() as (root, listener):
    repo = "fixture/project"
    REPOS["project"] = repo
    paths = {}
    for i, task in enumerate(("after-proof", "control")):
        paths[task] = open_session(root, "project", task)
        path = root / paths[task]
        file = path / "fixture.txt"
        stamp = 1700000000123456789
        os.utime(file, ns=(stamp, stamp))
        assert file.read_bytes() == b"Synthetic repository fixture/project\n"
        assert not git(path, "status", "--porcelain")
        age_session(root, paths[task], 1000 + i)
    result = sweep_sessions(root, listener, repositories={"project": repo}, assigned=[], held=[], reclaim=True)
    assert result["reclaimed"] == [paths["control"]] and result["freed_bytes"] > 0
    assert result["parked"] == [paths["after-proof"]]
    assert not (root / "retired/control/fixture__project").exists()
    assert all(not (root / path).exists() for path in paths.values())
    parked = root / "retired/after-proof/fixture__project"
    edited = b"synthetic repository fixture/project\n"
    assert (parked / "fixture.txt").read_bytes() == edited
    assert (parked / "fixture.txt").stat().st_mtime_ns == stamp
    assert git(parked, "show", "HEAD:fixture.txt") == "Synthetic repository fixture/project"
    active = root / open_session(root, "project", "after-proof")
    assert (active / "fixture.txt").read_bytes() == edited
    assert (active / "fixture.txt").stat().st_mtime_ns == stamp
    proof = json.loads((root / "tasks/.checkout-state/after-proof/fixture__project.json").read_bytes())
    assert not proof["reclaim_intent"] and not proof["evicted"]
    print("PASS late reclaim edit kept and restored, clean control removed, allocated bytes", result["freed_bytes"])
