"""Integration between the loopback hub, scheduler and development fixtures."""

import fcntl
import json
import sqlite3
import threading
import time

from integration import fixture, run
from jobs import fake_rewriter, rewrite
from worktrees import git


def observe_bridge(hub):
    path = hub.root / "runner.json"
    config = json.loads(path.read_text())
    config.setdefault("synthetic", {})["observe_bridge"] = True
    path.write_text(json.dumps(config))


def snapshot(hub, data):
    assert "fixture_state" not in data
    return json.loads((hub.root / "bridge.json").read_text())


def with_descendant(root):
    # A real child shares only its provider's process group. A lock gives an
    # ownership proof without using an input PID or scanning host processes.
    provider = root / "fake-provider"
    provider.rename(root / "fixed-pi")
    provider.write_text("""#!/usr/bin/python3
import fcntl
import os
import signal
import sys

reader, ready = os.pipe()
if os.fork() == 0:
    os.close(reader)
    signal.alarm(20)
    for fd in range(3):
        os.close(fd)
    with open("descendant", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        os.write(ready, b"1")
        os.close(ready)
        signal.pause()
    os._exit(0)
os.close(ready)
assert os.read(reader, 1) == b"1"
os.close(reader)
os.execv("./fixed-pi", sys.argv)
""")
    provider.chmod(0o700)


def assert_descendant_stopped(root):
    deadline = time.monotonic() + 1
    with (root / "descendant").open("r") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                assert time.monotonic() < deadline, "surviving provider child"
                time.sleep(0.01)


def update_recovery():
    with fixture(["after rollback"]) as hub:
        observe_bridge(hub)
        normal = hub.handle
        states = []
        statuses = ["healthy", "unreachable", "rolled_back"]

        def handle(path, data, key):
            if path == "jobs/claim":
                assert len(states) >= 3, "claim before simulated rollback"
            status, response = normal(path, data, key)
            if path == "runners/heartbeat":
                states.append(snapshot(hub, data))
                update = {"desired": "0.6.0", "status": statuses[min(len(states), 3) - 1]}
                if len(states) > 1:
                    update["target"] = "0.6.0"
                response["fixture_update"] = update
            return status, response

        hub.handle = handle
        run(hub)
        assert len(states) >= 3
        for observation in states[1:3]:
            assert observation["update"] == "updating" and observation["launches"] == 1
            assert observation["closed"]
        assert hub.completions["a1"]["text"] == "after rollback"


def during_turn():
    # A feed hint triggers the next heartbeat after the fake CLI has started.
    with fixture(["wait"], "stream-events") as hub:
        observe_bridge(hub)
        with_descendant(hub.root)
        normal = hub.handle
        started = threading.Event()
        states = []

        def stream(path, out):
            assert started.wait(10)
            deadline = time.monotonic() + 3
            while not (hub.root / "launches").exists():
                assert time.monotonic() < deadline, "fake provider did not launch"
                time.sleep(0.01)
            out.write(b'event: runner\nid: 1\ndata: {"kind":"capacity"}\n\n')
            out.flush()
            hub.release.wait(15)

        def handle(path, data, key):
            status, response = normal(path, data, key)
            if path == "runners/heartbeat" and not started.is_set():
                response["fixture_screen"] = dict(op="screen", verb="configure", enabled=True,
                                                  available=True, displays_supported=True)
            if path == "jobs/claim" and response.get("attempt"):
                response["attempt"]["fixture_turn_display"] = True
            if path == "attempts/a1/started":
                started.set()
            if path == "runners/heartbeat" and started.is_set():
                state = snapshot(hub, data)
                states.append(state)
                update = {"desired": "0.6.0", "drain_timeout_ms": 50}
                if state.get("launches"):
                    assert_descendant_stopped(hub.root)
                    assert hub.completions["a1"]["outcome"] == "interrupted"
                    assert state["completed"] == 1 and state["launches"] == 1
                    update.update(status="healthy", target="0.6.0")
                response["fixture_update"] = update
            return status, response

        hub.stream = stream
        hub.handle = handle
        run(hub)
        assert states and states[-1]["launches"] == 1
        assert states[0]["screen"]["displays"] == [{"bot": "bot1", "display": ":121"}]
        assert "displays" not in states[-1]["screen"]
        assert hub.completions["a1"]["outcome"] == "interrupted"


def checkout():
    with fixture(["checkout", "denied", "bad-service"]) as hub:
        observe_bridge(hub)
        normal = hub.handle
        name = "fixture/project"
        marker = hub.root / "tasks/.checkout-state/a1/fixture__project.json"
        services = [
            dict(op="relay", scope="task", service="tool", verb="lend"),
            dict(op="relay", scope="task", service="tool", verb="call", path="/api/v2/tool-proxy/fixture"),
            dict(op="browser", profile="primary", verb="open", url="fixture://form"),
            dict(op="mcp", tools=[dict(service="sample", mcp=dict(url="https://fixture.invalid/tool", transport="http"))]),
        ]

        def handle(path, data, key):
            refused = unstarted(hub, path, data)
            if refused:
                return refused
            status, response = normal(path, data, key)
            if path == "runners/assignments":
                response.append({"bot": "bot1", "runner_id": "test", "fixture_repository": name, "generation": 7,
                                 "config": {"harness": "pi"}})
                response.extend([
                    {"bot": "alias", "runner_id": "test", "fixture_repository": name},
                    {"bot": "guest", "runner_id": "test", "fixture_repository": "fixture/guest", "burst_guest": True},
                    {"bot": "refused", "runner_id": "test", "fixture_repository": "fixture/refused",
                     "fixture_helper": "!f() { echo 'failed' >&2; echo quit=true; }; f"},
                ])
            if path == "runners/heartbeat":
                assert snapshot(hub, data)["repositories"] == 2 and snapshot(hub, data)["backlog"] == 1
            if path == "jobs/claim" and response["attempt"]:
                a = response["attempt"]
                if a["id"] != "a3":
                    a["fixture_repository"] = name
                if a["id"] == "a1":
                    a["fixture_services"] = services
                    a["fixture_publish"] = True
                if a["id"] == "a3":
                    a["fixture_services"] = [dict(op="relay", scope="bad", service="gateway", verb="lend")]
            if path == "attempts/a1/started":
                assert json.loads(marker.read_text())["granted"]
                notes = hub.root / "tasks/a1/fixture__project/memory"
                notes.mkdir()
                (notes / "lesson.md").write_text("local lesson")
            return status, response

        hub.handle = handle
        run(hub)
        assert list(hub.starts) == ["a1"]
        assert hub.completions["a1"]["outcome"] == "completed"
        assert all(hub.completions[aid]["outcome"] == "interrupted" for aid in ["a2", "a3"])
        assert not json.loads(marker.read_text())["granted"]
        assert (hub.root / "tasks/a1/fixture__project/fixture.txt").is_file()
        assert (hub.root / "tasks/a1/fixture__project/launches").read_text() == "started\n"
        assert git(hub.root / "mirrors/fixture__project.git", "show", "main:memory/lesson.md") == "local lesson"
        assert not (hub.root / "launches").exists()
        assert json.loads((hub.root / "mirrors/fixture__project.placement.json").read_text())["generation"] == "7"
        assert not (hub.root / "tasks/a2").exists()
        assert not (hub.root / "repos/fixture__guest").exists()
        assert not (hub.root / "repos/fixture__refused").exists()
        # Recreate the grant state left by a crash just before normal teardown.
        stale = json.loads(marker.read_text())
        stale.update(turn_grant=True, granted=True)
        marker.write_text(json.dumps(stale))
        run(hub)
        assert not json.loads(marker.read_text())["granted"]
        stale["turn_grant"] = False
        marker.write_text(json.dumps(stale))
        run(hub)
        assert json.loads(marker.read_text())["granted"], "manual grant removed"


def memory_lanes():
    with fixture(["writer", "reader", "stateless"]) as hub:
        normal = hub.handle
        name = "fixture/project"
        lane = hub.root / "tasks/shared/fixture__project"
        separate = hub.root / "tasks/solo/fixture__project"

        def handle(route, data, key):
            status, response = normal(route, data, key)
            if route == "runners/assignments":
                response.extend(dict(bot=f"bot{i}", runner_id="test", fixture_repository=name) for i in (1, 2, 3))
            if route == "jobs/claim" and response["attempt"]:
                a = response["attempt"]
                a["fixture_repository"] = name
                if a["id"] == "a1":
                    a["lane"] = "task:shared"
                    a["task"] = {"id": "child"}
                if a["id"] == "a2":
                    a["task"] = {"session_task_id": "shared", "id": "review"}
                if a["id"] == "a3":
                    a["config"]["stateless"] = True
                    a["task"] = {"id": "solo"}
            if route == "attempts/a1/started":
                for folder in ["memory", "knowledge"]:
                    (lane / folder).mkdir()
                    (lane / folder / "lesson.md").write_text("only this")
                git(lane, "rm", "fixture.txt")
                (lane / "other.txt").write_text("staged")
                git(lane, "add", "other.txt")
                (lane / "other.txt").write_text("unsaved")
            if route == "attempts/a2/started":
                assert hub.completions["a1"]["outcome"] == "completed"
                assert git(lane, "show", "--format=%B", "--no-patch") == "Memory from run a1\n\nTico-Run: a1"
                assert git(lane, "show", "--name-only", "--format=") == "knowledge/lesson.md\nmemory/lesson.md"
                assert git(lane, "show", ":other.txt") == "staged"
                assert (lane / "other.txt").read_text() == "unsaved"
                assert git(lane, "diff", "--cached", "--name-only") == "fixture.txt\nother.txt"
            if route == "attempts/a3/started":
                (separate / "memory").mkdir()
                (separate / "memory/draft.md").write_text("stateless")
            return status, response

        hub.handle = handle
        run(hub)
        assert len(hub.completions) == 3
        assert all(c["outcome"] == "completed" for c in hub.completions.values())
        assert (lane / "launches").read_text() == "started\nstarted\n"
        assert not (hub.root / "tasks/child").exists() and not (hub.root / "tasks/review").exists()
        assert git(lane, "rev-list", "--count", "HEAD") == "2"
        assert git(separate, "rev-list", "--count", "HEAD") == "1"
        assert (separate / "memory/draft.md").read_text() == "stateless"


def unstarted(hub, path, data):
    """The real hub refuses "failed" for an attempt whose start it never saw."""
    if not path.endswith("/complete") or data["outcome"] != "failed" or path.split("/")[1] in hub.starts:
        return None
    return 409, {"error": {"code": "not_started"}}


def browser_routes():
    with fixture(["route" + str(i) for i in range(1, 10)], "resume") as hub:
        original = hub.handle
        probes = []
        grants = set()

        def handle(path, data, key):
            if path == "runners/me/browser-exit/tunnels":
                # client.rs generates a new key for a POST without an explicit key.
                assert key and key not in grants
                grants.add(key)
                assert data == dict(bot="fixture", host="fixture.invalid", port=80 if hub.claims == 2 else 443)
                probes.append(hub.claims)
                if hub.claims == 5:
                    return 403, {"error": {"code": "browser_exit_none"}}
                if hub.claims == 7:
                    return 200, {"tunnel_id": "bad/id", "ticket": "a" * 64}
                ticket = "a" if hub.claims in (1, 8) else "b"
                return 200, {"tunnel_id": "sample", "ticket": ticket * 64}
            refused = unstarted(hub, path, data)
            if refused:
                return refused
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                # No forwarding relay is available, even when testing ticket admission.
                assert "browser_exit_v1" not in data["capabilities"]
            if path == "jobs/claim" and answer.get("attempt"):
                a = answer["attempt"]
                n = hub.claims
                a["fixture_browser_request"] = dict(host="fixture.invalid", port=80 if n == 2 else 443)
                if n in (1, 5, 7, 8, 9):
                    a["browser_exit"] = {"name": "synthetic"}
                if n == 3:
                    a["browser_exit"] = None
                if n == 9:
                    a["fixture_browser_request"]["host"] = "other.invalid"
            return status, answer

        hub.handle = handle
        run(hub)
        assert probes == [1, 2, 5, 7, 8]
        assert set(hub.starts) == {"a1", "a2"}
        assert len(hub.completions) == 9
        for i in range(1, 10):
            row = hub.completions[f"a{i}"]
            assert row["outcome"] == ("completed" if i <= 2 else "interrupted")
            if i > 2:
                assert row["text"] == "Browser exit unavailable for this turn"


def worktree_actions():
    with fixture([], "stream-events") as hub:
        # The last observed report requests a restart. Give slow hosted Git
        # processes enough time to produce all reports before idle shutdown.
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), idle_exit_ms=15000)))
        normal = hub.handle
        name = "fixture/project"
        path = "tasks/team/fixture__project"
        listing = dict(id="link", owner="bot:fixture", repo=name, path=path, task_id="team")
        signals = [threading.Event() for _ in range(5)]
        stage = 0

        def stream(path, out):
            for i, signal in enumerate(signals, 1):
                if not signal.wait(10):
                    return
                out.write(f'event: runner\nid: {i}\ndata: {{"kind":"worktrees"}}\n\n'.encode())
                out.flush()
            hub.release.wait(10)

        def handle(route, data, key):
            nonlocal stage
            if route == "runners/me/worktrees":
                signals[stage].set()
                stage += 1
                return 200, {"worktrees": [listing]}
            status, response = normal(route, data, key)
            if route == "runners/assignments":
                response[0]["fixture_repository"] = name
            if route != "runners/heartbeat":
                return status, response
            if stage:
                report, = data["worktrees"]
                assert report["link_id"] == "link"
                if stage == 1:
                    assert report["error"] == "checkout refused"
                    assert not (hub.root / path).exists()
                else:
                    assert report["state"] == {2: "present", 3: "skipped", 4: "removed", 5: "present"}[stage]
                if stage == 2:
                    (hub.root / path / "draft").write_text("preserved")
                if stage == 3:
                    assert (hub.root / path / "draft").is_file()
                if stage == 4:
                    assert not (hub.root / path).exists()
                if stage == 5:
                    assert report["dirty"] and (hub.root / path / "draft").read_text() == "preserved"
                    response["restart"] = True
                    return status, response
            listing["path"] = "tasks/../other" if stage == 0 else path
            action = dict(link_id="link", action="prepare")
            if stage in (2, 3):
                listing["detail_json"] = dict(delete_requested=True, cleanup_retry_generation=9)
                action.update(action="remove", cleanup_retry_generation=stage + 6)
            if stage == 4:
                listing["detail_json"] = {}
                action["action"] = "restore"
            response["worktree_actions"] = [action, action, dict(link_id="unknown", action="remove")]
            return status, response

        hub.stream = stream
        hub.handle = handle
        run(hub)
        assert stage == 5 and hub.heartbeat >= 6


def burst():
    with fixture(["wait"]) as hub:
        normal = hub.handle

        def handle(path, data, key):
            status, response = normal(path, data, key)
            if path == "runners/heartbeat":
                response["burst_lease"] = {"confirmed_at_ms": 1, "run_seconds": 1, "draining": False}
            return status, response

        hub.handle = handle
        run(hub)
        assert hub.completions["a1"]["outcome"] == "interrupted"


def inbox_queue():
    with fixture() as hub:
        fake_rewriter(hub.root)
        normal = hub.handle
        pending = [rewrite("codex")]
        completed = []

        def handle(path, data, key):
            if path == "runner-inbox-rewrites/claim":
                return 200, {"job": pending.pop() if pending else None}
            if path == "runner-inbox-rewrites/complete":
                completed.append(data)
                return 200, {}
            status, body = normal(path, data, key)
            if path == "runners/heartbeat":
                body["inbox_rewrites"] = True
            return status, body

        hub.handle = handle
        run(hub)
        assert len(completed) == 1 and json.loads(completed[0]["result"]) == {"ask": "Continue?"}
        assert not (hub.root / "jobs/inbox").exists()


def capture():
    for status in (200, 413, 503):
        capture_once(status)


def capture_once(response):
    with fixture(["synthetic-private", "ordinary"]) as hub:
        normal = hub.handle
        captured, completions = [], []

        def handle(path, data, key):
            if path.endswith("/capture"):
                assert key == "capture:a1" and not completions
                assert path == "attempts/a1/capture"
                captured.append((len(hub.events["a1"]), data))
                return response, {}
            if path == "attempts/a1/complete":
                assert captured and captured[0][0] == data["last_seq"] > 0
                assert "capture" not in data
                completions.append(data)
                if len(completions) == 1:
                    return 503, {}
            status, body = normal(path, data, key)
            if path == "jobs/claim" and body.get("attempt"):
                enabled = body["attempt"]["id"] == "a1"
                body["attempt"]["config"]["capture_stream"] = "on" if enabled else "off"
            return status, body

        hub.handle = handle
        run(hub)
        assert len(completions) == 2 and completions[0] == completions[1]
        assert hub.completions["a1"]["outcome"] == "completed"
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            for (raw,) in db.execute("SELECT completion FROM attempts"):
                assert "capture" not in json.loads(raw)
        run(hub)
        assert len(captured) == 1 and len(completions) == 2
        stream = captured[0][1]
        assert stream["provider"] == "pi" and stream["truncated"] is False
        assert "synthetic-private" not in stream["frames"] and "[redacted]" in stream["frames"]
        frames = [json.loads(line) for line in stream["frames"].splitlines()]
        assert frames[0]["dir"] == "start" and {"out", "in"} <= {row["dir"] for row in frames}
        assert all(isinstance(row["frame"], dict) for row in frames[1:])
        assert "capture" not in hub.completions["a2"]


def afterwatch():
    with fixture(["one", "two"]) as hub:
        normal = hub.handle
        receipts = {}

        def handle(path, data, key):
            if path.endswith(("/background-done", "/late-reply")):
                _, aid, kind = path.split("/")
                assert aid in hub.completions and key == f"{kind}:{aid}"
                assert key not in receipts
                receipts[key] = data
                return 200, {"woke": True}
            status, body = normal(path, data, key)
            if path == "jobs/claim" and body.get("attempt"):
                attempt = body["attempt"]
                if attempt["id"] == "a1":
                    attempt["fixture_background"] = dict(command="fixture:success", description="synthetic-private")
                else:
                    attempt["fixture_background"] = dict(late=True, text="ok", asked=["synthetic-private"])
            return status, body

        hub.handle = handle
        run(hub)
        command = receipts["background-done:a1"]["commands"][0]
        assert command["exit"] == 0 and command["description"] == "[redacted]"
        assert receipts["late-reply:a2"] == {"text": "ok", "asked": ["[redacted]"]}
        assert json.loads((hub.root / "background.json").read_text()) == []


def importer_recovery():
    with fixture() as hub:
        normal = hub.handle
        sent, checked = [], []
        batch = dict(source="zoom", scope="team", cursor="", next="2026-01-01T00:01:00Z",
                     items=[dict(external_id="first", revision="r1"), dict(external_id="retry", revision="r2")])
        calls = dict(checked="2026-01-01T00:00:00Z", added=[dict(resource_type="call", external_id="one")])

        def handle(path, data, key):
            if path == "runners/importers":
                return 200, {"importers": []}
            if path == "imports/fixture":
                sent.append(key)
                if len(sent) == 2:
                    return 503, {}
                return 200, {"meeting_id": data["external_id"]}
            if path == "imports/fixture-close":
                checked.append(key)
                return 200, {"available": len(checked) > 1}
            status, body = normal(path, data, key)
            if path == "runners/heartbeat":
                body.update(side_jobs=True, fixture_imports=[batch], fixture_calls=calls)
            return status, body

        hub.handle = handle
        run(hub)
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            assert db.execute("SELECT count(*) FROM import_cursors").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM close_transcript_pending").fetchone()[0] == 1
        calls.update(added=[], checked="2026-01-01T00:04:59Z")
        run(hub)
        assert sent == ["import:zoom:team:first:r1", "import:zoom:team:retry:r2", "import:zoom:team:retry:r2"]
        assert len(checked) == 1
        batch.update(cursor=batch["next"], next="2026-01-01T00:06:00Z")
        batch["items"][0]["revision"] = "r3"
        calls.update(checked="2026-01-01T00:05:00Z")
        run(hub)
        assert len(sent) == 4 and sent[-1] == "import:zoom:team:first:r3"
        assert checked == ["close:call:one"] * 2
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            assert db.execute("SELECT cursor FROM import_cursors WHERE source='meetings:zoom:team'").fetchone()[0] == batch["next"]
            assert db.execute("SELECT count(*) FROM close_transcript_pending").fetchone()[0] == 0
            assert db.execute("SELECT phase FROM imports WHERE source='close-transcripts:call'").fetchone()[0] == "finished"


if __name__ == "__main__":
    for scenario in update_recovery, during_turn, checkout, memory_lanes, browser_routes, worktree_actions, burst, inbox_queue, importer_recovery, afterwatch, capture:
        scenario()
        print("bridge", scenario.__name__, "passed", flush=True)
