"""Black-box lifecycle tests. No external services, clocks or user files."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def exercise(*events):
    with tempfile.TemporaryDirectory() as tmp:
        result = subprocess.run(
            [Path(sys.argv[1]).resolve(), "lifecycle"], cwd=tmp,
            env={"HOME": tmp, "PATH": os.defpath},
            input="".join(json.dumps(e) + "\n" for e in events),
            capture_output=True, text=True, timeout=15, check=True,
        )
        frames = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        assert len(frames) == len(events)
        return frames


def handoff():
    events = [
        dict(op="acquire"), dict(op="stop", reason="quarantine"),
        dict(op="interrupt_ack"), dict(op="release"),
        dict(op="complete", now_ms=500), dict(op="release"),
        dict(op="renew", result="lost"), dict(op="acquire", attempt="a2"),
        dict(op="complete", attempt="a2"), dict(op="release", attempt="a2", background=True),
        dict(op="finish", attempt="a2"), dict(op="finish"), dict(op="end_attempt"),
        dict(op="end_attempt", attempt="a2"),
    ]
    frames = exercise(*events)
    assert frames[1]["attempts"][0]["owner"]["reason"] == "quarantine"
    assert frames[3]["result"] == "waiting"
    assert frames[6]["result"] == "lost"
    assert frames[7]["result"] == "reused"
    assert frames[-2]["working"] == ["a2"]
    assert frames[-2]["keeper"]["stops"] == []
    assert frames[-1]["keeper"]["stops"] == [1]


def concurrent():
    events = [dict(op="settings", limit=30)]
    for op in ("acquire", "complete", "release", "finish"):
        events.extend(dict(op=op, attempt=f"a{i}", thread=f"t{i}") for i in range(30))
    events.extend([dict(op="prune", now_ms=119999), dict(op="prune", now_ms=120000)])
    frames = exercise(*events)
    assert len(frames[-2]["keeper"]["kept"]) == 30
    assert sorted(frames[-1]["keeper"]["stops"]) == list(range(1, 31))


def updates():
    poll = dict(op="poll", desired="0.3.47")
    reply = dict(op="reply")
    claim = dict(op="claim")
    frames = exercise(
        dict(op="settings", installed="0.3.46", response=409),
        poll, reply, poll, claim, reply, claim, dict(op="status", status="unreachable"),
        poll, reply, claim, dict(op="status", status="rolled_back", target="v0.3.47"),
        poll, reply, claim,
    )
    assert frames[4]["result"] == "launch" and frames[6]["result"] == "blocked"
    assert frames[10]["result"] == "blocked"
    assert frames[-1]["result"] == "claim"
    assert frames[-1]["updater"]["launches"] == 1
    assert frames[-1]["follower"]["state"] == "rolled_back"
    frames = exercise(
        dict(op="settings", kind="linux", response=503),
        poll, reply, claim, dict(op="poll", desired="0.3.47", now_ms=120000),
        reply, claim, dict(op="poll", desired="0.3.47", now_ms=420000), reply, claim,
        dict(op="poll", desired="0.3.48"), reply,
    )
    assert frames[3]["follower"]["retry_ms"] == 120000
    assert frames[6]["follower"]["retry_ms"] == 420000
    assert frames[9]["follower"]["state"] == "blocked"
    assert frames[-1]["follower"]["state"] == "waiting"
    assert frames[-1]["follower"]["delays"] == 0


if __name__ == "__main__":
    for test in (handoff, concurrent, updates):
        test()
        print("PASS", test.__name__)
