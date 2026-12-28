"""The synthetic peer checks received notes independently of the hub's result."""
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-notes")
both = dict(pipeline="pipeline-policy", stage="stage-quality")


def sequence(enabled, cases):
    with integration.fixture([tag for tag, _, _ in cases], "resume") as hub:
        settings = hub.root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), synthetic=dict(follow=True))))
        original = hub.handle
        config = dict(harness="claude-code")

        def handle(path, data, key):
            if path == f"runners/desired?kind={integration.KIND}":
                return 200, dict(version="0.5.4", features={"run_notes": True} if enabled else {})
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if path == "jobs/claim":
                if "fixture" in data["busy_bots"] or any(x.startswith("fixture|") for x in data.get("busy_lanes", [])):
                    return 200, {"attempt": None}
                status, payload = original(path, data, key)
                row = payload["attempt"]
                if row:
                    i = int(row["id"][1:])
                    tag, offered, _ = cases[i - 1]
                    row.update(config=config, run_header=f"header-{tag}", learned=dict(strategy="stable-policy"),
                               task=dict(id="stable", title="inbox", description="stable-task", updated_at=i),
                               conversation=dict(kind="task", id="room"))
                    row["message"].update(id=f"m{i}", from_actor="human:reader", body="new-turn-content",
                                          refs={"attachments": [{"id": "current-file"}]})
                    if offered is not None:
                        row["pipeline_notes"] = offered
                return status, payload
            return original(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == len(cases)
        for i, (tag, _, expected) in enumerate(cases, 1):
            receipt = hub.completions[f"a{i}"]
            assert receipt["outcome"] == "completed" and receipt["text"] == tag, tag
            if expected is None:
                assert "notes" not in receipt, tag
            else:
                assert receipt["notes"] == expected, tag


sequence(True, [
    ("initial", None, None),
    ("both", both, dict(pipeline="given", stage="given")),
    ("held", both, dict(pipeline="held", stage="held")),
    ("moved", dict(both, stage="stage-merge"), dict(pipeline="held", stage="given")),
    ("retire-stage", dict(pipeline="pipeline-policy"), dict(pipeline="held", stage="retracted")),
    ("retire-pipeline", None, dict(pipeline="retracted")),
    ("after", None, None),
    ("again", both, dict(pipeline="given", stage="given")),
    ("micro", both, dict(pipeline="held", stage="held")),
    ("compacted", both, dict(pipeline="given", stage="given")),
    ("full-after", both, dict(pipeline="given", stage="given")),
    ("mixed", dict(both, stage="stage-merge"), dict(pipeline="given", stage="given")),
    ("full-mixed", dict(both, stage="stage-merge"), dict(pipeline="given", stage="given")),
])
sequence(False, [("legacy", both, None)])
print("PASS note disposition, one-time retirement, repeated Claude compaction recovery and full next prompt")
