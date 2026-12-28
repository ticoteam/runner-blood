"""Live loopback tests for admission, retries and hand-back on shutdown."""
import json
from contextlib import closing
import signal
import sys
import sqlite3
import subprocess
import threading
import time

from bridge import assert_descendant_stopped, with_descendant
from integration import fixture, in_flight, run, KIND, RUNNER


def restart_while_busy():
    from datetime import datetime, timezone
    for supervised, drain in [(True, True), (True, False), (False, True)]:
        with fixture(["restart-barrier"], "stream-events") as hub:
            path = hub.root / "runner.json"
            start = json.loads(path.read_text())
            start.update(fixture_supervised=supervised, synthetic=dict(follow=True))
            path.write_text(json.dumps(start))
            original = hub.handle
            requested, released = threading.Event(), threading.Event()
            marker = hub.root / "restart-active"
            resume = hub.root / "restart-resume"
            reports, claims = [], []
            since = datetime.now(timezone.utc).replace(microsecond=0)

            def stream(path, out):
                deadline = time.monotonic() + 10
                while not marker.exists():
                    assert time.monotonic() < deadline
                    time.sleep(.01)
                out.write(b'event: runner\nid: 1\ndata: {"kind":"restart"}\n\n')
                out.flush()
                assert requested.wait(5)
                out.write(b'event: runner\nid: 2\ndata: {"kind":"work"}\n\n')
                out.flush()
                if supervised and drain:
                    assert released.wait(5)
                    resume.touch()
                hub.release.wait(15)

            def handle(route, data, key):
                if route == f"runners/desired?kind={KIND}":
                    return 200, {"features": {"runner_drain": drain}}
                if route == "runners/heartbeat" and marker.exists():
                    reports.append(data)
                    if not requested.is_set():
                        assert "restart" not in data
                        hub.pending.append("window")
                        requested.set()
                        return 200, {"restart": True, "turns_at_once": 3}
                    if supervised and len(reports) == 2:
                        stamp = datetime.fromisoformat(data["restart"]["since"])
                        assert since <= stamp <= datetime.now(timezone.utc)
                        assert stamp.utcoffset().total_seconds() == 0
                        return 422, {"error": {"code": "validation", "detail": "body.restart: Extra inputs"}}
                    assert "restart" not in data
                    if supervised and len(reports) == 3:
                        assert data == {k: v for k, v in reports[1].items() if k != "restart"}
                        released.set()
                if route == "jobs/claim" and requested.is_set():
                    claims.append(data)
                if route == "attempts/a2/complete":
                    resume.touch()
                return original(route, data, key)

            hub.stream, hub.handle = stream, handle
            run(hub)
            assert requested.is_set() and resume.exists()
            assert hub.completions["a1"]["text"] == "restart-barrier"
            if supervised:
                assert released.is_set()
            if supervised and drain:
                assert not claims and hub.claims == 1
            else:
                assert claims and hub.completions["a2"]["text"] == "window"
            print("PASS restart supervised", supervised, "drain", drain, "claims", hub.claims, flush=True)


def live_profiles():
    with fixture([], "stream-events") as hub:
        path = hub.root / "runner.json"
        start = json.loads(path.read_text())
        start.update(idle_exit_ms=7500, synthetic={
            "installed": {"codex": True},
            "accounts": {"operations": [dict(op="login"), dict(op="logout", profile="work")]}})
        path.write_text(json.dumps(start))
        added = dict(start, profiles={"work": {"dir": "profiles/work"}},
                     bot_profiles={"fixture": "work"}, url="http://127.0.0.1:1", synthetic={})
        observed, signals = [], [threading.Event() for _ in range(3)]
        original = hub.handle

        def stream(path, out):
            for i, signal in enumerate(signals, 1):
                assert signal.wait(5)
                out.write(f'event: runner\nid: {i}\ndata: {{"kind":"config"}}\n\n'.encode())
                out.flush()
            hub.release.wait(10)

        def handle(route, data, key):
            if route == "runners/assignments":
                return 200, [dict(bot="fixture", config={"runtime": "codex", "harness": "codex"}),
                             dict(bot="retired", state="archived", config={"runtime": "codex"})]
            if route == "runners/heartbeat":
                rows = data["readiness"]["bots"]
                assert "retired" not in rows
                observed.append(rows["fixture"]["ready"])
                n = len(observed)
                if n == 4:
                    return 200, {"restart": True}
                path.write_text([json.dumps(added), "{", json.dumps(start)][n-1])
                signals[n-1].set()
            return original(route, data, key)

        hub.stream, hub.handle = stream, handle
        run(hub)
        assert observed == [True, False, False, True], observed
        print("PASS profile add, unreadable file, removal and startup config retention", flush=True)


def live_empty_hint():
    # A live ready event can reach the runner before the server makes the
    # corresponding turn claimable. There is no second notification.
    with fixture([], "stream-events") as hub:
        original = hub.handle
        initial = threading.Event()
        claims = []

        def stream(path, out):
            assert initial.wait(5)
            out.write(b'event: ready\ndata: {"seq":1}\n\nevent: runner\nid: 2\ndata: {"kind":"work"}\n\n')
            out.flush()
            hub.release.wait(10)

        def handle(path, data, key):
            if path == "jobs/claim":
                claims.append(time.monotonic())
                if len(claims) == 1:
                    initial.set()
                if len(claims) == 2:
                    hub.pending.append("became available")
                    return 200, {"attempt": None}
            return original(path, data, key)

        config = hub.root / "runner.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), "idle_exit_ms": 4000}))
        hub.stream, hub.handle = stream, handle
        run(hub)
        assert len(claims) >= 3 and 1.9 <= claims[2] - claims[1] < 4
        assert hub.claims == 1 and hub.completions["a1"]["text"] == "became available"
        print("PASS empty live claim revisited after", round(claims[2] - claims[1], 3), "seconds")


def optional_fields():
    with fixture(["legacy"]) as hub:
        path = hub.root / "runner.json"
        config = json.loads(path.read_text())
        config["synthetic"] = {"device": {"uuid": "12345678-1234-1234-1234-123456789abc"}}
        path.write_text(json.dumps(config))
        original = hub.handle
        beats = []

        def handle(endpoint, data, key):
            if endpoint == "runners/assignments":
                status, rows = original(endpoint, data, key)
                return status, {"assignments": rows, "isolated": True}
            if endpoint == "jobs/claim":
                assert len(beats) == 3
            if endpoint == "runners/heartbeat":
                beats.append(data)
                assert "compute" in data["readiness"]
                if len(beats) == 1:
                    assert len(data["device_id"]) == 64
                    assert data["readiness"]["isolated"] is True
                    assert data["readiness"]["bots"]["fixture"]["ready"] is True
                    assert data["readiness"]["runtimes"]["pi"]["installed"] is True
                    return 422, {"error": {"code": "validation", "detail": "body.device_id: Extra inputs are not permitted"}}
                assert "device_id" not in data
                if len(beats) == 2:
                    assert "isolated" in data["readiness"]
                    return 422, {"error": {"detail": "body.readiness.StructuredReadiness.isolated: Extra inputs are not permitted; body.readiness.dict[constrained-str,bool].bots: Input should be a valid boolean"}}
                assert "isolated" not in data["readiness"]
                assert data["capabilities"] == beats[0]["capabilities"]
            return original(endpoint, data, key)

        hub.handle = handle
        run(hub)
        assert len(beats) == 3 and hub.completions["a1"]["text"] == "legacy"
        assert beats[1] == {k: v for k, v in beats[0].items() if k != "device_id"}
        assert beats[2] == dict(beats[1], readiness={
            k: v for k, v in beats[1]["readiness"].items() if k != "isolated"})


def refusal_paths():
    with fixture(["accepted"]) as hub:
        original = hub.handle
        path = hub.root / "runner.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), idle_exit_ms=1800)))
        caps = []
        bot = "body.readiness.StructuredReadiness.bots.capabilities.commands.0.name: Field required"

        def handle(endpoint, data, key):
            if endpoint == "runners/heartbeat":
                caps.append(data["capabilities"])
                if len(caps) == 1:
                    return 422, {"detail": bot}
                if len(caps) == 2:
                    return 422, {"detail": bot + "; body.capabilities.1: unsupported"}
                if len(caps) == 3:
                    return 422, {"detail": "capabilities.0: unsupported"}
                if len(caps) == 4:
                    return 422, {"detail": "body.capabilities: bad"}
            if endpoint == "jobs/claim":
                assert len(caps) == 5
            return original(endpoint, data, key)

        hub.handle = handle
        run(hub)
        assert caps[0] == caps[1] and len(caps[0]) >= 4
        assert caps[2] == caps[0][:1] + caps[0][2:]
        assert caps[3] == caps[2][1:]
        newest = "compute_jobs_v1" if sys.platform == "linux" else "inbox_rewrites_v2"
        assert newest in caps[3] and caps[4] == [name for name in caps[3] if name != newest]
        assert hub.completions["a1"]["text"] == "accepted"


def fallback():
    with fixture(["first", "second"]) as hub:
        original = hub.handle
        beats, claims = [], []

        def handle(path, data, key):
            if path == "runners/heartbeat":
                beats.append(data)
                if len(beats) == 1:
                    pos = data["capabilities"].index("fresh_session_v1")
                    return 422, {"detail": f"body.capabilities[{pos}]: unsupported"}
                assert data["capabilities"] == [name for name in beats[0]["capabilities"] if name != "fresh_session_v1"]
                hub.heartbeat += 1
                return 200, {"turns_at_once": 2, "start_places": True}
            if path == "jobs/claim":
                claims.append((key, data))
                if len(claims) == 1:
                    assert data["start_places"] and data["busy_lanes"] == []
                    return 422, {"error": {"code": "validation", "detail": "body.start_places: Extra inputs are not permitted"}}
                if len(claims) == 2:
                    assert data == {"busy_bots": [], "next_run": True}
                if len(claims) == 3:
                    assert data["busy_lanes"] == ["bot1|main"] and "start_places" not in data
                    return 422, {"detail": "busy_lanes: unsupported"}
                if len(claims) == 4:
                    assert data == {"busy_bots": ["bot1"], "next_run": True}
                if len(claims) > 4:
                    assert "busy_lanes" not in data and "start_places" not in data
            return original(path, data, key)

        hub.handle = handle
        run(hub)
        assert len(beats) == 2 and len(claims) >= 4 and len(hub.completions) == 2


def pressure():
    for stop in (False, True):
        with fixture(["one"]) as hub:
            original = hub.handle
            waits = []

            def handle(path, data, key):
                if path == "jobs/claim":
                    status, answer = original(path, data, key)
                    if answer["attempt"]:
                        answer["attempt"].update(start_reserved=True, start_reservation_seconds=180,
                            fixture_pressure=[{"memory": n, "platform": "linux"} for n in (98, 82, 79)])
                    return status, answer
                if path.endswith("/start-place"):
                    assert not (hub.root / "launches").exists()
                    waits.append(data)
                    if len(waits) == 1:
                        return 422, {"error": {"detail": "waiting"}}
                    return 200, {"stop": stop, "reserved": not data}
                return original(path, data, key)

            hub.handle = handle
            run(hub)
            assert waits[:2] == [{"waiting": "computer busy: memory 98%"}, {"waiting": "pre-start requirements"}]
            if stop:
                assert len(waits) == 2 and not hub.starts
                assert hub.completions["a1"]["outcome"] == "interrupted"
            else:
                assert waits[2:] == [{"waiting": "computer busy: memory 82%"}, {}]
                assert hub.completions["a1"]["text"] == "one"


def pressure_and_lease():
    # Two routine places are available. A held lease frees its place for a
    # third routine without interrupting the first one.
    with fixture(["wait", "parked", "other"]) as hub:
        original = hub.handle
        waits = []

        def handle(path, data, key):
            if path == "attempts/a2/start-place":
                assert "a1" in hub.starts and "a1" not in hub.completions
                assert "a2" not in hub.starts and in_flight(hub.root) >= 2
                waits.append(data)
                return 200, {"reserved": not data}
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                answer.update(turns_at_once=3, start_places=True)
            if path == "jobs/claim" and answer["attempt"]:
                attempt = answer["attempt"]
                attempt.update(start_reserved=True, start_reservation_seconds=180)
                if attempt["id"] == "a2":
                    attempt["fixture_pressure"] = [dict(memory=n, platform="linux") for n in (98, 82, 79)]
            if path == "attempts/a1/inputs" and "a2" in hub.completions:
                answer["stop"] = True
            return status, answer

        hub.handle = handle
        run(hub)
        assert waits == [{"waiting": "computer busy: memory 98%"},
                         {"waiting": "computer busy: memory 82%"}, {}]
        assert list(hub.starts) == ["a1", "a3", "a2"]
        assert hub.completions["a2"]["text"] == "parked" and hub.completions["a3"]["text"] == "other"


def platform_pressure():
    with fixture(["memory", "psi", "mac"]) as hub:
        original = hub.handle
        samples = {
            "a1": [dict(platform=p, memory=98) for p in ("linux", "darwin")],
            "a2": [dict(platform="linux", memory=70, psi=n) for n in (12, 7, 4)],
            "a3": [dict(platform="darwin", memory=70, psi=25)],
        }
        grants = {aid: [] for aid in samples}

        def handle(path, data, key):
            if path.endswith("/start-place"):
                aid = path.split("/")[1]
                grants[aid].append(data)
                return 200, {"reserved": not data}
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                answer.update(turns_at_once=1)
            if path == "jobs/claim" and answer["attempt"]:
                turn = answer["attempt"]
                turn.update(start_reservation_seconds=180, fixture_pressure=samples[turn["id"]])
            return status, answer

        hub.handle = handle
        run(hub)
        assert grants == {
            "a1": [{"waiting": "computer busy: memory 98%"}, {}],
            "a2": [{"waiting": "computer busy: memory 70%"}] * 2 + [{}],
            "a3": [{}],
        }
        assert set(hub.starts) == set(samples) == set(hub.completions)
        assert all(c["outcome"] == "completed" for c in hub.completions.values())


def people_first():
    with fixture(["wait", "routine", "person"]) as hub:
        original = hub.handle

        def handle(path, data, key):
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                answer.update(turns_at_once=2, start_places=True)
            if path == "jobs/claim" and answer["attempt"]:
                attempt = answer["attempt"]
                attempt.update(start_reserved=True, start_reservation_seconds=180)
                if attempt["id"] == "a3":
                    attempt["message"]["from_actor"] = "human:test"
            if path == "attempts/a1/inputs" and "a3" in hub.completions:
                answer["stop"] = True
            return status, answer

        hub.handle = handle
        run(hub)
        assert list(hub.starts) == ["a1", "a3", "a2"]
        assert hub.completions["a3"]["outcome"] == "completed"
        assert "Current message from human:test:\nperson" in hub.completions["a3"]["text"].split("\n\n")
        assert hub.completions["a1"]["outcome"] == "interrupted"


def capacity_matrix():
    # Hold each fake provider through two input polls at saturation. Count the
    # claims and starts separately before permitting any turn to finish.
    for limit, managed, count, expected in (
            (3, True, 6, ["a1", "a2", "a6"]),
            (3, False, 3, ["a1", "a2", "a3"]),
            (1, True, 2, ["a1"]),
            (0, True, 0, [])):
        with fixture(["wait"] * max(count, 1)) as hub:
            original = hub.handle
            provider = hub.root / "fake-provider"
            script = provider.read_text()
            assert script.count('if text == "wait":') == 1
            provider.write_text(script.replace('if text == "wait":', 'if "wait" in text:'))
            claims, snapshots = [], []
            release = threading.Event()

            def handle(path, data, key):
                if path == "jobs/claim" and not release.is_set():
                    claims.append(data)
                if path.endswith("/inputs"):
                    if path == "attempts/a1/inputs" and len(hub.starts) >= len(expected) and not release.is_set():
                        snapshots.append((len(claims), list(hub.starts)))
                        if len(snapshots) == 2:
                            release.set()
                    return 200, {"stop": release.is_set()}
                status, answer = original(path, data, key)
                if path == "runners/heartbeat":
                    answer.update(turns_at_once=limit, start_places=managed)
                if path == "jobs/claim" and answer["attempt"] and managed:
                    turn = answer["attempt"]
                    turn.update(start_reserved=True, start_reservation_seconds=180)
                    if hub.claims == count:
                        turn["message"]["from_actor"] = "human:fixture"
                return status, answer

            hub.handle = handle
            run(hub)
            assert len(claims) == count
            assert all(c.get("start_places", False) is managed and c["next_run"]
                       and "people_only" not in c for c in claims)
            assert snapshots == ([(count, expected)] * 2 if count else [])
            assert len(hub.starts) == len(hub.completions) == count


def same_bot_lanes():
    with fixture(["hold-one", "hold-two", "after"]) as hub:
        original = hub.handle
        provider = hub.root / "fake-provider"
        script = provider.read_text()
        assert script.count('if text == "wait":') == 1
        provider.write_text(script.replace('if text == "wait":', '''
    for marker in ("hold-one", "hold-two"):
        if marker in text:
            open(marker, "x").close()
            wait_for_marker("release-lanes")
    if text == "wait":'''))
        claims, starts = [], []
        barrier = hub.root / "release-lanes"

        def handle(path, data, key):
            if path == "jobs/claim":
                claims.append(data["busy_lanes"])
            if path.endswith("/started"):
                starts.append(path.split("/")[1])
                if path == "attempts/a3/started":
                    assert barrier.exists() and "a1" in hub.completions
            if path.endswith("/inputs") and not barrier.exists() and hub.claims == 3:
                if all((hub.root / name).exists() for name in ("hold-one", "hold-two")):
                    assert starts == ["a1", "a2"] and not hub.completions
                    barrier.touch()
            status, reply = original(path, data, key)
            if path == "jobs/claim" and reply["attempt"]:
                # The server races a stale listing and hands out t1 twice.
                task = "t2" if hub.claims == 2 else "t1"
                reply["attempt"].update(bot="bot1", task=dict(id=task, private=True))
            if path == "runners/heartbeat":
                assert {"task_lanes_v2", "private_lanes_v1", "turns_at_once_v1"} <= set(data["capabilities"])
            return status, reply

        hub.handle = handle
        run(hub)
        assert claims[:3] == [[], ["bot1|task:t1"], ["bot1|task:t1", "bot1|task:t2"]]
        assert barrier.exists() and starts == ["a1", "a2", "a3"]
        assert all(hub.completions[f"a{i}"]["outcome"] == "completed" for i in (1, 2, 3))
        assert hub.starts["a1"] == hub.starts["a3"] != hub.starts["a2"]
        print("PASS two simultaneous task lanes, duplicate waits for completion and resumes", flush=True)


def task_sessions():
    public = dict(id="public", root_id="root", audience_class="public")
    private_room = dict(id="private", root_id="private", audience_class="private")
    legacy = dict(id="old")
    cases = [(dict(id="one", private=value), room, False, "task:one", room.get("root_id", room["id"]))
             for room in (public, legacy) for value in (1, True)]
    cases.extend([
        (dict(id="two", session_task_id="one", private=1), public, False, "task:one", "root"),
        (dict(id="three", private=0), private_room, False, "task:three", "private"),
        (dict(id="three", private=0), public, False, "bot", ""),
        (dict(id="three", private=False), legacy, False, "bot", ""),
        (None, public, False, "public", ""),
        (None, legacy, False, "bot", ""),
        (dict(id="four", private=0), legacy, True, "task:four", "old"),
    ])
    with fixture(["hello"] * len(cases)) as hub:
        original = hub.handle

        def handle(path, data, key):
            status, answer = original(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                task, room, stateless, _, _ = cases[hub.claims - 1]
                turn = answer["attempt"]
                turn.update(task=task, conversation=room, session_epoch=2, bot_session_epoch=7)
                turn["config"].update(session="bot", stateless=stateless)
            return status, answer

        hub.handle = handle
        run(hub)
        assert len(hub.completions) == len(cases)
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            saved = set(db.execute("SELECT bot, conversation FROM sessions"))
            epochs = set(db.execute("SELECT bot, conversation_id, session, epoch FROM session_epochs"))
        for n, (_, _, _, session, scope) in enumerate(cases, 1):
            bot = f"bot{n}"
            assert (bot, session) in saved
            assert (bot, scope, session, 2 if scope else 7) in epochs


def wait():
    with fixture(["waited", "fast"]) as hub:
        original = hub.handle
        attempts, grants = [], []

        def handle(path, data, key):
            if path == "jobs/claim":
                status, reply = original(path, data, key)
                if reply["attempt"]:
                    reply["attempt"].update(start_reserved=True, start_reservation_seconds=30)
                return status, reply
            if path.endswith("/start-place"):
                assert path == "attempts/a1/start-place"
                grants.append(path)
                return 200, {"reserved": len(grants) > 1}
            if path == "attempts/a1/started":
                attempts.append((key, data, time.monotonic()))
                if len(attempts) == 1:
                    return 409, {"code": "start_wait"}
                assert list(hub.completions) == ["a2"]
                if len(attempts) == 2:
                    return 503, {}
                hub.starts["a1"] = data["thread_id"]
                return 200, {}
            return original(path, data, key)

        hub.handle = handle
        run(hub)
        assert [a[0] for a in attempts] == ["started:a1", "started:a1:1", "started:a1:1"]
        assert attempts[2][1] == attempts[0][1] == attempts[1][1]
        assert attempts[1][2] - attempts[0][2] >= 1.95 and len(grants) == 2
        assert [c["text"] for c in hub.completions.values()] == ["fast", "waited"]


def enable_drain(hub, follow=False):
    path = hub.root / "runner.json"
    config = json.loads(path.read_text())
    config.setdefault("synthetic", {})["drain_on_stop"] = True
    if follow:
        config["synthetic"]["follow"] = True
    path.write_text(json.dumps(config))


def stop_signals():
    for drain, first, second in [
        (False, signal.SIGINT, None),
        (False, signal.SIGTERM, None),
        (True, signal.SIGINT, None),
        (True, signal.SIGTERM, signal.SIGTERM),
        (True, signal.SIGTERM, signal.SIGINT),
    ]:
        with fixture(["wait"]) as hub:
            if drain:
                enable_drain(hub)
            with_descendant(hub.root)
            original = hub.handle
            draining = threading.Event()
            continued = threading.Event()

            def handle(path, data, key):
                if path == "attempts/a1/inputs" and draining.is_set():
                    continued.set()
                return original(path, data, key)

            hub.handle = handle
            with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
                try:
                    # The provider records launch after its descendant holds
                    # the lock, so a clean exit must release the entire group.
                    deadline = time.monotonic() + 6
                    while not (hub.root / "launches").exists():
                        assert child.poll() is None and time.monotonic() < deadline
                        time.sleep(0.01)
                    child.send_signal(first)
                    if second is not None:
                        draining.set()
                        assert continued.wait(4), "a draining turn stopped polling inputs"
                        assert child.poll() is None
                        child.send_signal(second)
                    assert child.wait(timeout=3) == 0
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()
            assert_descendant_stopped(hub.root)
            assert hub.completions["a1"]["outcome"] == "interrupted"
            with sqlite3.connect(hub.root / "runner.sqlite") as db:
                phase, saved = db.execute("SELECT phase,completion FROM attempts").fetchone()
                assert phase == "synced" and json.loads(saved) == hub.completions["a1"]


def replay(draining):
    with fixture(["one"], "normal" if draining else "stream-events") as hub:
        if draining:
            enable_drain(hub, follow=True)
        original = hub.handle
        posts, grants = [], []
        offers, uploads, desired = [], [], []
        first = threading.Event()

        def stream(path, out):
            # Change the claim protocol between the lost answer and its replay.
            # The in-flight key must keep the original body across negotiation.
            if first.wait(5):
                out.write(b'event: ready\ndata: {"seq":1}\n\n')
                out.write(b'event: runner\nid: 2\ndata: {"kind":"capacity"}\n\n')
                out.flush()
                hub.release.wait(10)

        def handle(path, data, key):
            if draining and path == f"runners/desired?kind={KIND}":
                desired.append(path)
                return 200, {"features": {"planned_drain": True, "runner_drain": True}}
            if path == "runners/heartbeat":
                status, reply = original(path, data, key)
                offers.append(bool(posts) and not draining)
                reply["start_places"] = offers[-1]
                return status, reply
            if path == "jobs/claim":
                posts.append((key, data))
                if len(posts) == 1:
                    assert key and "start_places" not in data
                    first.set()
                    return 503, {}
                if len(posts) == 2:
                    if not draining:
                        assert offers[-1] and posts[0] == posts[1]
                    status, reply = original(path, data, key)
                    reply["attempt"].update(start_reserved=True, start_reservation_seconds=30)
                    return status, reply
                if len(posts) == 3:
                    # Duplicate after settlement must not reopen the saved attempt.
                    return 200, {"attempt": {"id": "a1", "bot": "bot1"}}
            if path.endswith("/start-place"):
                grants.append(path)
                return 200, {"reserved": True}
            if draining and path == "attempts/a1/events":
                uploads.append(data)
                if len(uploads) == 1:
                    return 422, {"error": {"code": "validation",
                                          "detail": "body.events.0.payload.planned_drain: Extra inputs are not permitted"}}
            if draining and path == "attempts/a1/complete":
                assert len(uploads) == 2
            return original(path, data, key)

        if not draining:
            hub.stream = stream
        hub.handle = handle
        with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
            assert first.wait(5)
            if draining:
                child.send_signal(signal.SIGTERM)
            assert child.wait(timeout=12) == 0
        assert posts[0] == posts[1]
        if draining:
            assert desired and len(posts) == 2 and not grants and not hub.starts
            assert len(uploads) == 2 and len(uploads[0]["events"]) == 1
            assert uploads[0]["events"][0]["payload"].pop("planned_drain") is True
            assert uploads[0] == uploads[1]
            assert "before starting" in uploads[1]["events"][0]["payload"]["yielded"]
            assert hub.completions["a1"]["outcome"] == "interrupted"
            assert hub.completions["a1"]["yielded"] is True
        else:
            assert posts[2][0] and posts[2][0] != posts[1][0] and posts[2][1]["start_places"] is True
            assert len(grants) == 1 and len(hub.completions) == 1
            assert (hub.root / "launches").read_text().splitlines() == ["started"]


def input_recovery():
    with fixture(["wait"], "steer") as hub:
        original = hub.handle

        def handle(path, data, key):
            status, reply = original(path, data, key)
            if path.endswith("/inputs/m1/ack") and len(hub.acks) == 1:
                with sqlite3.connect(hub.root / "runner.sqlite") as db:
                    assert db.execute("SELECT phase FROM inputs").fetchone() == ("accepted",)
                return 503, {}
            if path.endswith("/complete"):
                assert len(hub.acks) == 2
            return status, reply

        hub.handle = handle
        run(hub)
        assert hub.acks == ["input-ack:a1:m1"] * 2 and hub.completions["a1"]["text"] == "continued"


if __name__ == "__main__":
    live_profiles()
    restart_while_busy()
    pressure()
    pressure_and_lease()
    platform_pressure()
    people_first()
    capacity_matrix()
    same_bot_lanes()
    task_sessions()
    live_empty_hint()
    optional_fields()
    refusal_paths()
    fallback()
    wait()
    replay(False)
    replay(True)
    stop_signals()
    input_recovery()
    print("PASS capability rollback, lane claims, wait, lost replies, drain, stop signals and input retry")
