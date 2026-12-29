"""Exercise the managed completion path against independent hub feature sets."""
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-receipt")
BOTH = dict(run_session=True, run_notes=True)
OFFER = dict(pipeline="Notes for Engineering\n- Synthetic pipeline policy",
             stage="Notes for QA\n- Synthetic stage policy")
NEW = dict(kind="new", why="none_saved", detail=None)
RESUMED = dict(kind="resumed", why=None, detail=None)


def turns(features, bodies, *, task=True, notes=False, old_limits=False, spawn_failure=False):
    config = dict(harness="pi", runtime="pi", model="synthetic-primary")
    if old_limits:
        config.update(rotate_at=1, rotate_after_turns=1)
    if spawn_failure:
        config.update(harness="claude-code", runtime="claude", fixture_spawn_failure="claude-code",
                      fallback=dict(off=True))

    with integration.fixture(bodies, "resume") as hub:
        path = hub.root / "runner.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), synthetic=dict(follow=True))))
        original = hub.handle
        completions = []

        def handle(route, data, key):
            if route == f"runners/desired?kind={integration.KIND}":
                return 200, dict(version="0.5.4", features=features)
            if route == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if route == "jobs/claim" and ("fixture" in data.get("busy_bots", []) or
                                          any(x.startswith("fixture|") for x in data.get("busy_lanes", []))):
                return 200, dict(attempt=None)
            if route.endswith("/complete"):
                completions.append(route.split("/")[1])
            status, answer = original(route, data, key)
            if route == "jobs/claim" and answer["attempt"]:
                row = answer["attempt"]
                row.update(config=config, conversation=dict(id="room", kind="task" if task else "chat"))
                command = row["message"]["body"] == "/compact"
                row["message"].update(id=f"m{hub.claims}", from_actor="human:reader",
                                      refs={"command": "compact"} if command else {})
                if task:
                    row["task"] = dict(id="ticket", title="Monitor the build", checkpoint="synthetic-build-report",
                                       checkpoint_at="2026-10-22T08:00:00Z")
                if notes:
                    row["pipeline_notes"] = OFFER
            return status, answer

        hub.handle = handle
        integration.run(hub)
        ids = [f"a{i + 1}" for i in range(len(bodies))]
        assert completions == ids and list(hub.starts) == ids
        receipts = [hub.completions[aid] for aid in ids]
        launches = hub.root / "launches"
        observations = hub.root / "received"
        if spawn_failure:
            assert not launches.exists() and not observations.exists()
            assert receipts[0]["outcome"] == "failed" and "notes" not in receipts[0]
            return
        received = [json.loads(line) for line in observations.read_text().splitlines()]
        assert len(received) == len(receipts)
        for aid, body, seen, receipt in zip(ids, bodies, received, receipts):
            assert receipt["outcome"] == "completed"
            assert seen["thread"] and seen["thread"] == hub.starts[aid]
            assert seen["action"] == ("compact" if body == "/compact" else "prompt")
            if body != "/compact":
                assert (receipt["tokens_in"], receipt["tokens_out"]) == (348, 2)
            assert seen["pipeline"] == seen["stage"] == (notes and body != "/compact")
            if notes and features.get("run_notes") and body != "/compact":
                assert receipt["notes"] == dict(pipeline="given", stage="given")
            else:
                assert "notes" not in receipt
            if features.get("run_session"):
                assert receipt["session"] == (NEW if aid == "a1" else RESUMED)
            else:
                assert "session" not in receipt
        if len(ids) > 1:
            assert len(set(hub.starts.values())) == 1
        if old_limits:
            assert launches.read_text().splitlines() == ["started"]
            assert received[0]["checkpoint"]
            for seen, receipt in zip(received[1:], receipts[1:]):
                assert not seen["restart"] and not seen["checkpoint"] and "rotated" not in receipt
            diagnostics = [e["payload"].get("text", "") for e in hub.events["a1"].values()
                           if e["kind"] == "diagnostic"]
            assert not any("new session" in message.lower() for message in diagnostics)


turns(BOTH, ["Next"], notes=True, spawn_failure=True)
for supported in (BOTH, {}, dict(run_session=True), dict(run_notes=True)):
    turns(supported, ["Next"], notes=True)
turns(BOTH, ["Next", "Again", "Continue"], old_limits=True)
turns(BOTH, ["Next", "/compact"], notes=True)
for supported in ({}, BOTH):
    turns(supported, ["Next", "Again"], task=False)
print("PASS receipt fields for failed launch, notes delivery, session reuse, compact and legacy hubs")
