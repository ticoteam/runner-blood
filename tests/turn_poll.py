"""Count paired goal and input requests from a live managed Codex turn."""
import json
from pathlib import Path
import signal
import subprocess
import threading
import time

import integration

integration.FAKE = Path(__file__).with_name("fake-cutoff")
goal = dict(id="synthetic-goal", status="active", updated_at="revision-1", objective="List the months.")


def exercise(case):
    with integration.fixture(["wait"], "normal" if case == "offline" else "stream-events") as hub:
        original = hub.handle
        (hub.root / "cut-idle").touch()
        cfg = hub.root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), idle_exit_ms=15000,
                                       synthetic={"short_input_recovery": case == "recovery"})))
        first = threading.Event()
        goals, inputs, streams = [], [], []

        def stream(path, out):
            out.write(b'event: ready\ndata: {"seq":1}\n\n')
            out.flush()
            streams.append(out)
            hub.release.wait(30)

        def notice(event="runner", **data):
            out, = streams
            out.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())
            out.flush()

        def handle(route, data, key):
            if route == "attempts/a1/goal":
                goals.append(time.monotonic())
                return 200, {"goal": goal}
            if route == "attempts/a1/inputs":
                inputs.append(time.monotonic())
                first.set()
                if case == "retry" and len(inputs) == 1:
                    return 503, {}
                return 200, {"messages": []}
            code, answer = original(route, data, key)
            if route == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(config={"harness": "codex"}, chat_goal=goal)
            return code, answer

        def check(low, high=None):
            count = len(inputs)
            print("observe", case, count, len(goals), flush=True)
            assert low <= count <= (high or low) and count == len(goals)
            assert all(g <= i for g, i in zip(goals, inputs))

        hub.stream, hub.handle = stream, handle
        child = subprocess.Popen([integration.RUNNER, "run"], **hub.options)
        try:
            assert first.wait(10), "missing initial input request"
            if case == "target":
                time.sleep(2.5)
                check(1)
                notice(kind="work", bots=["other"])
                notice(kind="logins", bots=["bot1"])
                time.sleep(1.3)
                check(1)
                notice(kind="work", bots=["other", "bot1"])
                time.sleep(1.2)
                check(2)
                notice("reset")
                time.sleep(1.2)
                check(3)
            elif case == "burst":
                time.sleep(.2)
                for _ in range(20):
                    notice(kind="work", bots=["bot1"])
                    time.sleep(.1)
                time.sleep(1.2)
                check(2, 4)
                assert all(b - a >= .9 for a, b in zip(inputs, inputs[1:]))
            elif case == "retry":
                time.sleep(1.5)
                check(2)
                assert .9 <= inputs[1] - inputs[0] <= 1.3
            elif case == "recovery":
                time.sleep(4.5)
                check(2, 3)
            else:
                time.sleep(3.5)
                check(4, 5)
            assert len(streams) == int(case != "offline")
            child.send_signal(signal.SIGINT)
            assert child.wait(timeout=16) == 0
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        assert hub.completions["a1"]["outcome"] == "interrupted"
        assert (hub.root / "cut-history").read_text().splitlines() == ["process", "turn", "interrupt"]
        print("PASS managed input polling", case, flush=True)


for scenario in ["target", "burst", "retry", "recovery", "offline"]:
    exercise(scenario)
