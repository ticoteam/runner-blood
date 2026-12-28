"""Idle managed runner rechecks departed sessions using fresh loopback assignments."""

import json
import os
from pathlib import Path
import sys
import threading

sys.dont_write_bytecode = True
from departed import REPOS, age_session, open_session  # noqa: E402
from integration import KIND, fixture, run  # noqa: E402
from worktrees import git  # noqa: E402


def managed():
    with fixture([], "stream-events") as hub:
        root = hub.root
        repositories = {bot: REPOS[bot] for bot in ("qa", "here", "back")}
        lanes = {"departed": "qa", "changed": "qa", "aliased": "here", "returned": "back"}
        paths = {task: Path(open_session(root, bot, task)) for task, bot in lanes.items()}
        parked = {task: root / "retired" / task / path.name for task, path in paths.items()}
        proof = {task: root / "tasks/.checkout-state" / task / f"{path.name}.json"
                 for task, path in paths.items()}
        for task, path in paths.items():
            age_session(root, path, 1000)

        original = {task: (root / path).stat().st_ino for task, path in paths.items()}
        records = {task: marker.read_bytes() for task, marker in proof.items()}
        first = root / paths["departed"]
        head = git(first, "rev-parse", "HEAD")
        branch = git(first, "symbolic-ref", "--short", "HEAD")
        config = root / "runner.json"
        settings = json.loads(config.read_text())
        settings.update(idle_exit_ms=15000, synthetic=dict(
            departed=dict(managed=True, repositories=repositories, held=[])))
        config.write_text(json.dumps(settings))

        def active(task):
            tree = root / paths[task]
            assert tree.is_dir() and tree.stat().st_ino == original[task], task
            assert (tree / ".git").is_file() and not parked[task].exists(), task
            assert proof[task].read_bytes() == records[task], task

        # Only the stream initiates refreshes. Hold one connection open until
        # shutdown and deliver each wake after observing the preceding pass.
        discovered = threading.Event()
        failed = threading.Event()
        calls = []
        normal = hub.handle

        def stream(path, out):
            hub.connections.append(path)
            assert len(hub.connections) == 1 and path.endswith(f"?kind={KIND}")
            assert discovered.wait(12)
            out.write(b'event: ready\ndata: {"seq":1,"release":"fixture"}\n\n')
            out.flush()
            assert failed.wait(12)
            out.write(b'event: runner\nid: 2\ndata: {"kind":"assignments"}\n\n')
            out.flush()
            hub.release.wait(20)

        def handle(route, data, key):
            if route == "runners/assignments":
                for task in lanes:
                    active(task)
                if not calls:
                    calls.append(200)
                    return normal(route, data, key)
                if calls == [200]:
                    assert discovered.is_set() and hub.heartbeat == 1
                    # Simulate activity between discovery and recheck. Keep
                    # the timestamp old so the age cutoff alone cannot save it.
                    os.utime(root / paths["changed"], (2000, 2000), follow_symlinks=False)
                    calls.append(503)
                    failed.set()
                    return 503, {}
                assert calls == [200, 503] and failed.is_set() and hub.heartbeat == 1
                calls.append(200)
                return 200, [
                    dict(bot="back", runner_id="test", config={"harness": "pi"}),
                    dict(bot="here-alias", runner_id="test", config={"harness": "pi"},
                         fixture_repository=repositories["here"]),
                ]
            status, response = normal(route, data, key)
            if route == "runners/heartbeat":
                if hub.heartbeat == 1:
                    assert calls == [200]
                    for task in lanes:
                        active(task)
                    discovered.set()
                else:
                    assert calls == [200, 503, 200] and hub.heartbeat == 2
                    response["restart"] = True
            return status, response

        hub.handle = handle
        hub.stream = stream
        run(hub)
        assert len(hub.connections) == 1 and calls == [200, 503, 200]
        assert hub.heartbeat == 2 and not hub.claims and not hub.starts
        for task in ("returned", "aliased", "changed"):
            active(task)

        saved = parked["departed"]
        assert not first.exists() and saved.stat().st_ino == original["departed"]
        assert git(saved, "symbolic-ref", "--short", "HEAD") == branch
        assert git(saved, "rev-parse", "--verify", "HEAD") == head
        retired = json.loads(proof["departed"].read_bytes())
        assert retired["evicted"] and retired["state"] == "retired" and not retired["dirty"]
        assert retired["backup"] == f"refs/tico/recovery/departed/{head}"
        assert git(saved, "rev-parse", "--verify", retired["backup"]) == head
        assert open_session(root, "qa", "departed") == str(paths["departed"])
        assert first.stat().st_ino == original["departed"] and not saved.exists()
        assert git(first, "rev-parse", "HEAD") == head
        print("PASS departed managed assignment recheck, stale wake, alias and recovery")


if __name__ == "__main__":
    managed()
