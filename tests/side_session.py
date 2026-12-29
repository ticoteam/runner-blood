"""A managed Pi peer reports session identifiers and synthetic prompt observations only."""
from contextlib import closing
import json
import sqlite3

from integration import KIND, fixture, run

PRIMARY = "kimi-k3"
ALT = "kimi-k3-fallback"
OTHER = "kimi-k3-mini"
NOTES = {"pipeline": "pipeline-rule-A", "stage": "stage-rule-B"}
MOVED = {"pipeline": NOTES["pipeline"], "stage": "stage-rule-C"}
HISTORY = [
    dict(id="m1", from_actor="human:reader", body="initial-instruction", refs={}),
    dict(id="m2", from_actor="bot:fixture", body="previous-draft",
         refs={"run": {"attempt_id": "a0", "job_id": "j0"}}),
    dict(id="hidden", from_actor="bot:private", body="never-copy-this-line", audience_limited=True),
    dict(id="m3", from_actor="bot:other", body="intervening-update", refs={}),
    dict(id="m4", from_actor="human:reader", body="please-continue", refs={}),
]

PEER = r'''#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys

assert os.environ["TICO_SYNTHETIC"] == "1"
assert sys.argv[1] == "pi"
model = sys.argv[sys.argv.index("--model") + 1]
session = sys.argv[sys.argv.index("--session-id") + 1]

def send(**row):
    print(json.dumps(row), flush=True)

for line in sys.stdin:
    frame = json.loads(line)
    if frame["type"] == "set_thinking_level":
        continue
    assert frame["type"] == "prompt"
    text = frame["message"]
    held = "quota-now" in text and model == "moonshotai/kimi-k3"
    seen = {label: needle in text for label, needle in {
        "checkpoint": "(2026-10-22T08:00:00Z)\ncheckpoint-v1",
        "back": "Another session may have handled intervening turns",
        "resumed": "resuming the task's side session",
        "fresh": "fresh fallback thread",
        "limit": "kimi-k3 hit its usage limit",
        "first": "initial-instruction",
        "own": "[m2]: previous-draft",
        "update": "intervening-update",
        "hidden": "never-copy-this-line",
        "pipeline": "pipeline-rule-A",
        "stage": "stage-rule-B",
        "changed": "stage-rule-C",
    }.items()}
    with Path("observations").open("a") as out:
        print(json.dumps(dict(session=session, model=model, **seen)), file=out)
    send(type="response", command="prompt", id=frame["id"], success=True)
    row = dict(role="assistant", content="handled", stopReason="stop", usage=dict(input=20, output=4))
    if held:
        row.update(content=[], stopReason="error", errorMessage="429 Rate limit exceeded")
    send(type="message_end", message=row)
    send(type="agent_settled")
'''


def task_model(model=PRIMARY):
    return dict(task_model_fallback=True, model=model)


def limit(model=ALT):
    return dict(primary_held="2099-01-01T00:00:00Z", fallback=dict(harness="pi", model=model))


def exercise(turns, *, restart_after=None):
    prompts = [mid for mid, _, _ in turns]
    with fixture(prompts[:restart_after], mode="resume") as hub:
        (hub.root / "fake-provider").write_text(PEER)
        config = hub.root / "runner.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), "synthetic": {"follow": True}}))
        original = hub.handle
        saved = []

        def handle(path, data, key):
            if path == f"runners/desired?kind={KIND}":
                return 200, {"version": "0.5.4", "features": {"run_session": True, "run_notes": True}}
            if path.endswith("/complete"):
                with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
                    saved.append(db.execute("SELECT thread FROM sessions WHERE bot='fixture' "
                                            "AND conversation='task:work' AND runtime='pi'").fetchone())
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                answer.update(turns_at_once=1)
            if path == "jobs/claim" and answer["attempt"]:
                attempt = answer["attempt"]
                mid, config, notes = turns[hub.claims - 1]
                body = next((m["body"] for m in HISTORY if m["id"] == mid), mid)
                attempt.update(config={"runtime": "pi", "harness": "pi", "model": PRIMARY, **config},
                    conversation={"id": "work-room", "kind": "task"},
                    task={"id": "work", "title": "Demo", "checkpoint": "checkpoint-v1",
                          "checkpoint_at": "2026-10-22T08:00:00Z"},
                    message={"id": mid, "from_actor": "human:reader", "body": body, "refs": {}},
                    history=HISTORY)
                if notes:
                    attempt["pipeline_notes"] = notes
            return status, answer

        hub.handle = handle
        run(hub)
        if restart_after is not None:
            # Verify continuity from saved state after every provider has exited.
            assert len(hub.completions) == restart_after
            hub.pending.extend(prompts[restart_after:])
            run(hub)
        assert len(hub.completions) == len(turns)
        reports = [hub.completions[f"a{n+1}"] for n in range(len(turns))]
        events = [list(hub.events[f"a{n+1}"].values()) for n in range(len(turns))]
        seen = [json.loads(s) for s in (hub.root / "observations").read_text().splitlines()]
        assert saved == [(seen[0]["session"],)] * len(turns), "primary session changed"
        assert not any(r["hidden"] for r in seen)
        return reports, events, seen


def session(result, resumed):
    expected = dict(kind="resumed" if resumed else "new", why=None if resumed else "fallback_side", detail=None)
    assert result["outcome"] == "completed" and result["session"] == expected, result.get("session")


def selected_task_model():
    reports, events, seen = exercise([
        ("m1", {}, None), ("m4", task_model(), None), ("m4", {}, None),
        ("m4", task_model(), None), ("m4", task_model(OTHER), None),
    ])
    first, side, back, again, other = seen
    assert side["session"] != first["session"] and side["checkpoint"] and side["fresh"]
    assert any("side session" in row["payload"].get("text", "") for row in events[1])
    assert back["session"] == first["session"] and back["back"] and back["checkpoint"] and back["own"]
    assert again["session"] == side["session"] and again["resumed"] and again["checkpoint"] and not again["back"]
    assert other["session"] not in (first["session"], side["session"]) and other["model"] == OTHER
    for report, resumed in zip(reports[1:], (False, True, True, False)):
        session(report, resumed)


def held_login():
    reports, _, seen = exercise([
        ("m1", {}, None), ("m2", limit(), None), ("m4", limit(), None),
        ("m4", limit(OTHER), None), ("m4", limit(), None), ("m4", {}, None),
    ], restart_after=4)
    first, side, again, other, returned, back = seen
    assert reports[1]["fallback"] == "pi" and side["model"] == ALT and side["fresh"]
    assert first["session"] != side["session"] == again["session"] == returned["session"]
    assert again["resumed"] and again["checkpoint"] and again["limit"] and not again["fresh"]
    assert again["update"] and not again["first"]
    assert other["session"] not in (first["session"], side["session"])
    assert first["session"] == back["session"] and back["back"]
    for report, resumed in zip(reports[1:], (False, True, False, True, True)):
        session(report, resumed)


def note_reuse():
    for config in (task_model(), limit()):
        reports, _, seen = exercise([
            ("m1", {}, None), ("m2", config, NOTES), ("m4", config, NOTES), ("m4", config, MOVED),
        ], restart_after=2)
        first, side, again, changed = seen
        assert first["session"] != side["session"] == again["session"] == changed["session"]
        assert side["pipeline"] and side["stage"] and not side["changed"]
        assert not any(again[k] for k in ("pipeline", "stage", "changed"))
        assert changed["changed"] and not changed["stage"] and not changed["pipeline"]
        assert [r["notes"] for r in reports[1:]] == [
            dict(pipeline="given", stage="given"), dict(pipeline="held", stage="held"),
            dict(pipeline="held", stage="given"),
        ]


def usage_during_primary():
    reports, _, seen = exercise([
        ("m1", {}, None), ("m4", limit(), None),
        ("quota-now", dict(fallback=limit()["fallback"]), None),
    ])
    primary, side, failed, resumed = seen
    assert primary["session"] == failed["session"] != side["session"] == resumed["session"]
    assert resumed["limit"] and resumed["resumed"] and not resumed["fresh"]
    assert reports[2]["fallback"] == "pi"
    session(reports[2], True)


def refused_choices():
    choices = [
        dict(primary_held="held", fallback={**limit()["fallback"], "rejected": True}),
        dict(**limit(), blocked_fallback_runtimes=["pi"]), limit(PRIMARY),
    ]
    reports, _, seen = exercise([("m1", {}, None)] + [("m4", choice, None) for choice in choices])
    assert len(seen) == 1
    assert all(r["outcome"] == "failed" and r["limited"] and "fallback" not in r for r in reports[1:])


if __name__ == "__main__":
    for case in (selected_task_model, held_login, note_reuse, usage_during_primary, refused_choices):
        case()
        print("PASS", case.__name__, flush=True)
