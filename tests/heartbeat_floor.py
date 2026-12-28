"""Older hub check-in and capacity changes through a synthetic local event stream."""
from copy import deepcopy
import json
import threading
import time

from integration import fixture, run


def configure(hub, **extra):
    path = hub.root / "runner.json"
    config = json.loads(path.read_text())
    config.pop("turns_at_once", None)
    config.update(capacity=3, idle_exit_ms=1350, **extra)
    path.write_text(json.dumps(config))


def send(output, seq, kind):
    if kind == "ready":
        output.write(f'event: ready\ndata: {{"seq":{seq}}}\n\n'.encode())
    else:
        output.write(f'event: runner\nid: {seq}\ndata: {{"kind":"{kind}"}}\n\n'.encode())
    output.flush()


def floor():
    with fixture((), "stream-events") as hub:
        configure(hub, computer_logins_v1=True, synthetic=dict(browser=dict(chrome=True),
                                                               account_offers=dict(refreshes={})))
        original = hub.handle
        passes = []
        attempts = []
        accepted = threading.Event()
        later = threading.Event()

        def stream(path, output):
            if accepted.wait(6):
                send(output, 1, "ready")
            hub.release.wait(8)

        def refuse(detail):
            return 422, {"error": {"code": "validation", "detail": detail}}

        def handle(path, data, key):
            if path == "config":
                return 200, {"readiness_browser": True}
            if path == "runner-browser-commands?wait=25":
                return 404, {}
            if path == "runner-subscription-refreshes":
                return 200, {"refreshes": []}
            if path == "runners/assignments":
                passes.append([])
                return 200, [dict(bot="fixture", runner_id="test", computer_logins_v1=True, config={"harness": "pi"})]
            if path == "runners/heartbeat":
                passes[-1].append(data)
                if not attempts and "browser" not in data["readiness"]:
                    return original(path, data, key)
                attempts.append(data)
                if len(attempts) == 1:
                    index = data["capabilities"].index("plan_usage_v1")
                    return refuse(f"body.capabilities.{index}: Input should be 'assignment_instances_v1', "
                                  "'task_lanes_v2' or 'make_page'")
                if len(attempts) == 2:
                    return refuse("body.readiness.StructuredReadiness.browser: Extra inputs are not permitted; "
                                  "body.readiness.dict[constrained-str,bool].schema_version: Input should be a valid boolean")
                if len(attempts) == 3:
                    accepted.set()
                else:
                    later.set()
                hub.heartbeat += 1
                return 200, {"ok": True}
            return original(path, data, key)

        hub.stream, hub.handle = stream, handle
        run(hub)
        assert later.is_set() and len(attempts) >= 4
        assert [group for group in passes if len(group) > 1] == [attempts[:3]]
        first, second, third = attempts[:3]
        assert "computer_logins_v1" in first["capabilities"] and "browser_v1" in first["capabilities"]
        expected = deepcopy(first)
        expected["capabilities"].remove("plan_usage_v1")
        assert second == expected and "browser" in second["readiness"]
        del expected["readiness"]["browser"]
        assert third == expected
        for later_beat in attempts[3:]:
            assert later_beat["capabilities"] == third["capabilities"]
            assert "browser" not in later_beat["readiness"]


def capacity_reset(malformed):
    # An extra fifth pending job catches over-admission. Hold the first turn
    # through two polls, then release it only after the pause has arrived.
    with fixture(["wait"] * 5, "stream-events") as hub:
        configure(hub)
        original = hub.handle
        beats, snapshots, claims, polls = [], [], [], []
        limited = threading.Event()
        paused = threading.Event()
        empty = threading.Event()
        refused = threading.Event()
        restored = threading.Event()
        full = threading.Event()
        release = threading.Event()

        def stream(path, output):
            seq = 0

            def signal(kind):
                nonlocal seq
                seq += 1
                send(output, seq, kind)

            if not limited.wait(6):
                return
            signal("ready")
            if not paused.wait(6):
                return
            for _ in range(30):
                if empty.wait(.05):
                    break
                signal("work")
            if not empty.is_set():
                return
            if malformed:
                signal("capacity")
                if not refused.wait(6):
                    return
            for _ in range(4):
                signal("work")
                time.sleep(.075)
            signal("capacity")
            if not restored.wait(6):
                return
            for _ in range(60):
                if full.wait(.04):
                    break
                signal("work")
            for _ in range(4):
                signal("work")
                time.sleep(.075)
            snapshots.append((hub.claims, len(hub.starts), len(hub.completions)))
            hub.pending.clear()
            release.set()
            for _ in range(40):
                if len(hub.completions) >= 4:
                    break
                signal("work")
                time.sleep(.05)
            hub.release.wait(8)

        def handle(path, data, key):
            if path == "runners/heartbeat":
                hub.heartbeat += 1
                beats.append(data["capacity"])
                snapshots.append((hub.claims, len(hub.starts), len(hub.completions)))
                if len(beats) == 1:
                    return 200, {"ok": True, "turns_at_once": 1}
                if len(beats) == 2:
                    paused.set()
                    return 200, {"ok": True, "turns_at_once": 0}
                if malformed and len(beats) == 3:
                    refused.set()
                    return 200, {"ok": True, "turns_at_once": "unexpected"}
                restored.set()
                return 200, {"ok": True, "turns_at_once": None} if malformed else {"ok": True}
            if path == "jobs/claim":
                claims.append(len(beats))
            if path.endswith("/inputs"):
                if path == "attempts/a1/inputs" and hub.starts:
                    polls.append(hub.claims)
                    if len(polls) >= 2:
                        limited.set()
                    return 200, {"stop": paused.is_set()}
                return 200, {"stop": release.is_set()}
            status, answer = original(path, data, key)
            if path == "attempts/a1/complete":
                empty.set()
            if path.endswith("/started") and len(hub.starts) == 4:
                full.set()
            return status, answer

        hub.handle, hub.stream = handle, stream
        run(hub)
        count = 4 if malformed else 3
        assert beats == [3] * count, (malformed, beats, snapshots, claims, polls)
        assert claims[:4] == [1, count, count, count] and all(x == count for x in claims[4:]), (claims, snapshots)
        assert polls[:2] == [1, 1] and full.is_set(), (polls, snapshots)
        assert snapshots == [(0, 0, 0), (1, 1, 0)] + [(1, 1, 1)] * (count - 2) + [(4, 4, 1)], snapshots
        assert len(hub.completions) == 4 and all(x["outcome"] == "interrupted" for x in hub.completions.values())


def live_refresh():
    with fixture((), "stream-events") as hub:
        config = hub.root / "runner.json"
        settings = json.loads(config.read_text())
        settings.update(idle_exit_ms=3200, synthetic={"short_readiness_interval": True})
        config.write_text(json.dumps(settings))
        directory = hub.root / "instructions" / "fixture"
        directory.mkdir(parents=True)
        rules = directory / "AGENTS.md"
        rules.write_text("before")
        original = hub.handle
        first, ready, accepted = threading.Event(), threading.Event(), threading.Event()
        posts, reads = [], []

        def stream(path, output):
            assert first.wait(5)
            send(output, 1, "ready")
            assert ready.wait(5)
            time.sleep(.65)
            # Three shortened local passes have nothing new to publish.
            assert len(posts) == len(reads) == 2, (len(posts), len(reads))
            rules.write_text("after-change")
            assert accepted.wait(2)
            time.sleep(.45)
            assert len(posts) == 4 and len(reads) == 2, (len(posts), len(reads))
            send(output, 2, "capacity")
            hub.release.wait(6)

        def handle(path, data, key):
            if path == "runners/assignments":
                reads.append(time.monotonic())
            if path == "runners/heartbeat":
                posts.append(data["agent_instructions"])
                if len(posts) == 1:
                    first.set()
                if len(posts) == 2:
                    ready.set()
                if len(posts) == 3:
                    return 503, {}
                if len(posts) == 4:
                    accepted.set()
            return original(path, data, key)

        hub.stream, hub.handle = stream, handle
        run(hub)
        assert posts == [{"fixture": "before"}, {}, {"fixture": "after-change"},
                         {"fixture": "after-change"}, {}], len(posts)
        print("PASS quiet live readiness, changed file retried, explicit capacity wake", flush=True)


live_refresh()
floor()
capacity_reset(False)
capacity_reset(True)
print("PASS three-post floor negotiation and machine capacity after pause, missing, malformed and null limits")
