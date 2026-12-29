"""Managed Codex admission and exit boundaries using only synthetic peers."""
import fcntl
import json
from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-codex-kept")
THREAD = "th-kept"


def end_parked_child(root):
    # Ask the fake itself to exit. Wait for its lifetime lock to be released
    # before allowing the hub response through. Never signal a recorded PID.
    with (root / "kept-alive").open() as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise AssertionError("child was already gone")
        (root / "end-child").touch()
        until = time.monotonic() + 5
        while time.monotonic() < until:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                time.sleep(0.01)
    raise AssertionError("child did not exit")


def exercise(case):
    prompts = ["Question 0"] if case == "exit" else ["Question 0", "Question 1"]
    with integration.fixture(prompts, mode="resume") as hub:
        (hub.root / "codex-case").write_text(case)
        original = hub.handle
        config = dict(runtime="codex", harness="codex", model="gpt-5.5", reasoning_effort="high")
        starts = []

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if path == "jobs/claim" and "fixture" in data["busy_bots"]:
                return 200, {"attempt": None}
            if path == "attempts/a2/started":
                starts.append(data.get("harness_allocated", False))
                if case in ("ack", "reserved-ack"):
                    end_parked_child(hub.root)
                if case == "stop":
                    return 200, {"stop": True}
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                attempt = payload["attempt"]
                attempt["config"] = dict(config)
                if attempt["id"] == "a2":
                    if case == "model":
                        attempt["config"]["model"] = "gpt-5.4"
                    if case == "effort":
                        attempt["config"]["reasoning_effort"] = "xhigh"
                    if case == "between":
                        end_parked_child(hub.root)
                    if case == "reserved-ack":
                        attempt.update(start_reserved=True, start_reservation_seconds=180)
                    if case == "pressure":
                        attempt["fixture_after_ack_pressure"] = [dict(platform="linux", memory=98)]
            return status, payload

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == hub.claims == len(prompts)
        initial = hub.completions["a1"]
        assert initial["outcome"] == "completed" and initial["text"] == "Answer 0"
        assert (initial["tokens_in"], initial["tokens_out"]) == (10, 2)
        log = [json.loads(row) for row in (hub.root / "codex-methods").read_text().splitlines()]
        methods = [entry["method"] for entry in log]
        first = ["spawn", "thread/start", "turn/start"]
        turns = [entry for entry in log if entry["method"] == "turn/start"]
        assert turns[0]["question"] == 0 and turns[0]["pid"] == log[0]["pid"]
        assert turns[0]["model"] == "gpt-5.5" and turns[0]["effort"] == "high"
        if case == "exit":
            assert methods == first
            return
        assert starts == [case != "pressure"], (case, starts)
        result = hub.completions["a2"]
        assert not result.get("fallback")
        if case in ("ack", "reserved-ack", "stop"):
            assert methods == first, (case, methods)
            assert result["outcome"] == ("interrupted" if case == "stop" else "failed")
            assert (result["tokens_in"], result["tokens_out"]) == (0, 0)
            return
        assert hub.starts["a2"] == THREAD
        assert [entry["question"] for entry in turns] == [0, 1]
        if case in ("model", "effort", "between"):
            assert methods == first + ["spawn", "thread/resume", "turn/start"]
            assert turns[0]["pid"] != turns[1]["pid"] == log[3]["pid"]
            for row in log[-2:]:
                assert row["model"] == ("gpt-5.4" if case == "model" else "gpt-5.5")
                assert row["effort"] == ("xhigh" if case == "effort" else "high")
        else:
            assert methods == first + ["turn/start"]
            assert turns[0]["pid"] == turns[1]["pid"]
        if case == "during":
            assert result["outcome"] == "failed"
            return
        assert result["outcome"] == "completed" and result["text"] == "Answer 1"
        if case in ("warm", "pressure"):
            assert (result["tokens_in"], result["tokens_out"]) == (10, 2)


for mode in ("warm", "model", "effort", "between", "ack", "reserved-ack", "during", "exit", "stop", "pressure"):
    exercise(mode)
    print("PASS Codex child", mode, flush=True)

def held_boundary(case):
    from datetime import datetime

    def observed(root, stage):
        (root / stage).touch()
        end = time.monotonic() + 1.6
        while not (root / (stage + "-blank")).exists():
            assert time.monotonic() < end, (case, stage)
            time.sleep(0.005)

    stop = case in ("interrupt", "no-end")
    with integration.fixture(["Question 0", "Question 1"], mode="resume") as hub:
        root = hub.root
        (root / "codex-case").write_text(case)
        settings = root / "runner.json"
        settings.write_text(json.dumps({**json.loads(settings.read_text()), "synthetic": {"follow": True}}))
        reset = int(time.time()) + 3600
        (root / "reset").write_text(str(reset))
        config = dict(runtime="codex", harness="codex", model="gpt-5.5",
                      reasoning_effort="high", fallback={"off": True},
                      billing="api_key" if case == "api" else "subscription")
        original = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if path == f"runners/desired?kind={integration.KIND}":
                return 200, dict(version="0.5.4", features=dict(limit_resets_at=True))
            if stop and path == "attempts/a1/inputs":
                return 200, {"stop": any(r["kind"] == "delta" for r in list(hub.events["a1"].values()))}
            if path == "attempts/a1/complete" and case != "no-end":
                observed(root, "settled")
            if path == "attempts/a2/started" and case == "interrupt":
                observed(root, "starting")
            if path == "jobs/claim" and "fixture" in data["busy_bots"]:
                return 200, {"attempt": None}
            status, reply = original(path, data, key)
            if path == "jobs/claim" and reply["attempt"]:
                reply["attempt"]["config"] = config
            return status, reply

        hub.handle = handle
        integration.run(hub)
        assert hub.claims == len(hub.completions) == 2
        assert hub.starts["a2"] == THREAD
        first, second = [hub.completions[k] for k in ("a1", "a2")]
        log = [json.loads(line) for line in (root / "codex-methods").read_text().splitlines()]
        calls = [row["method"] for row in log]
        expected = ["spawn", "thread/start", "turn/start"]
        if stop:
            expected.append("turn/interrupt")
        if case == "no-end":
            expected += ["spawn", "thread/resume"]
        assert calls == expected + ["turn/start"], (case, calls)
        assert (log[0]["pid"] == log[-1]["pid"]) == (case != "no-end")
        if stop:
            assert first["outcome"] == "interrupted"
            assert (second["outcome"], second["text"]) == ("completed", "Answer 1")
        else:
            assert first["outcome"] == "completed"
            assert second["outcome"] == "failed" and second["limited"]
            assert ("limit_resets_at" in second) == (case == "limits")
            if case == "limits":
                assert datetime.fromisoformat(second["limit_resets_at"].replace("Z", "+00:00")).timestamp() == reset


for mode in ("interrupt", "limits", "scoped", "api", "no-end"):
    held_boundary(mode)
    print("PASS Codex handoff", mode, flush=True)
