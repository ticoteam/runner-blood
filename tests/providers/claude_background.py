"""Check real process boundaries without any sleeping or polling in the fake CLI."""
import json
from pathlib import Path
import sqlite3


def verify_failures(hub):
    events = list(hub.events["a5"].values())
    tools = [row["payload"] for row in events if row["kind"] == "tool"]
    assert len(tools) == 6
    assert [(row["item_id"], row["status"]) for row in tools if row["status"] != "started"] == [
        ("good", "completed"), ("ui", "failed"), ("edit", "failed")]
    assert all("output_tail" not in row and "command" not in row for row in tools)
    assert all(row["kind"] != "diagnostic" for row in events)
    with sqlite3.connect(hub.root / "runner.sqlite") as db:
        capture = [json.loads(row[0]) for row in db.execute(
            "SELECT detail FROM attempt_failed_tools WHERE attempt_id='a5' ORDER BY rowid")]
    assert [entry["item_id"] for entry in capture] == ["ui", "edit"]
    shell, edit = capture
    assert shell["tool"] == "Bash" and shell["exit_code"] == 1
    assert shell["command"].endswith("npx playwright test ui/tests/login.spec.ts")
    tail = shell["output_tail"]
    assert "Executable doesn't exist" in tail and tail.endswith("1 failed, 50 passed")
    assert len(tail.splitlines()) == 40 and "Exit code 1" not in tail and tail.count("[redacted]") == 2
    assert edit["command"] == "/work/fixture/notes.md" and edit["exit_code"] is None
    assert edit["output_tail"] == "File has not been read yet\nSee notes"
    assert all(item not in json.dumps([events, capture])
               for item in ["synthetic-sensitive", "a" * 36, "replacement-only", "success-only"])
    assert all(item not in json.dumps(events) for item in ["Executable doesn't exist", "File has not been read yet"])


def exercise(integration, claim):
    previous = integration.FAKE
    integration.FAKE = Path(__file__).with_name("fake-claude-background")
    try:
        attempts = {f"a{i}": {} for i in range(1, 6)}
        with integration.fixture(["hi"] * len(attempts), mode="resume") as hub:
            claim(hub, "claude-code", attempts)
            integration.run(hub)
            for aid in attempts:
                answer = hub.completions[aid]
                assert answer["outcome"] == "completed" and answer["text"] == "done " + aid
                assert (answer["tokens_in"], answer["tokens_out"]) == (3, 2)
                rows = [row for row in hub.events[aid].values() if row["kind"] in ("tool", "tokens", "message")]
                expected = ["tool"] * {"a1": 2, "a5": 6}.get(aid, 0)
                assert [row["kind"] for row in rows] == expected + ["tokens", "message"]
                assert rows[-1]["payload"]["final"] and rows[-1]["payload"]["text"] == answer["text"]
                if aid == "a1":
                    assert [(row["payload"]["parent_id"], row["payload"]["status"]) for row in rows[:2]] == [
                        ("agent", "started"), ("agent", "completed")]
            verify_failures(hub)
    finally:
        integration.FAKE = previous
    print("PASS Claude roster, settled usage, redacted failures and clean ordinary events", flush=True)
