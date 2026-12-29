"""Check candidate reply selection through the synthetic CLI, event upload and completion."""
from pathlib import Path


def exercise(integration, claim):
    expected = {
        "a1": ("", ["Still waiting.", "+check", "-check"]),
        "a2": ("All checks passed.", ["Still waiting.", "+check", "Reading the checks.",
                                      "All checks passed.", "-check", "=All checks passed."]),
        "a3": ("", ["+check", "~Reading the file.", "-check"]),
        "a4": ("Final answer.", ["+one", "+two", "Final answer.", "+nested", "-nested",
                                 "-one", "-two", "=Final answer."]),
        "a5": ("Step A", ["Step A", "Step B", "Step A", "=Step A"]),
        "a6": ("", ["Checking.", "+early", "-early"]),
    }
    previous = integration.FAKE
    integration.FAKE = Path(__file__).with_name("fake-claude-text")
    try:
        with integration.fixture(["hi"] * len(expected), mode="resume") as hub:
            claim(hub, "claude-code", {aid: {} for aid in expected})
            integration.run(hub)
            for aid, (reply, ordered) in expected.items():
                result = hub.completions[aid]
                assert result["outcome"] == "completed" and result["text"] == reply, aid
                actual = []
                deltas = []
                for event in hub.events[aid].values():
                    data = event["payload"]
                    if event["kind"] == "message":
                        if data.get("progress"):
                            assert data["final"] is False and data["item_id"] == "work"
                            actual.append("~" + data["text"])
                        else:
                            actual.append(("=" if data["final"] else "") + data["text"])
                    elif event["kind"] == "tool":
                        if data["item_id"] == "nested":
                            assert data["parent_id"] == "two"
                        actual.append({"started": "+", "completed": "-"}[data["status"]] + data["item_id"])
                    elif event["kind"] == "delta":
                        deltas.append(data["text"])
                assert actual == ordered, aid
                assert deltas == (["Still waiting."] if aid in ("a1", "a2") else []), aid
    finally:
        integration.FAKE = previous
    print("PASS Claude progress, reply selection and child isolation", flush=True)
