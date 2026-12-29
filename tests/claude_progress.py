"""Managed Claude progress checks against a synthetic loopback peer."""
import json
from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True
import integration  # noqa: E402


SUPPORTED = ("claude-opus-5-6", "claude-sonnet-5-6", "claude-opus-5-5", "claude-sonnet-5-5",
             "claude-fable-5-1", "claude-fable-5-2", "claude-haiku-6")
EXCLUDED = ("claude-opus-5", "claude-sonnet-4-5", "claude-opus-5-20251101",
            "first", "blank", "child", "different")


def visible(hub, aid):
    return [dict(kind=row["kind"], **row["payload"]) for row in hub.events[aid].values()
            if row["kind"] in ("message", "delta", "tool")]


def snapshot(rows):
    return [(e["item_id"], e["status"], e.get("summary")) for e in rows if e["kind"] == "tool"]


def verify(aid, case, hub, observed):
    rows = visible(hub, aid)
    done = hub.completions[aid]
    assert done["outcome"] == "completed", case
    assert done["text"] == ("Finished." if case == "text" else ""), case
    assert "hidden-" not in json.dumps([hub.events[aid], done]), case
    route = dict(thread_id="local-a1", turn_id=aid)
    for e in rows:
        assert all(e[key] == value for key, value in route.items()), case
    thought = dict(route, kind="delta", text="", delta_kind="thought")
    intro = dict(route, kind="message", item_id="m:thinking", progress=True, final=False)
    if case in SUPPORTED or case in EXCLUDED:
        if case in SUPPORTED:
            assert rows[0] == dict(intro, text="Checking the files."), case
            rows = rows[1:]
        assert [e["kind"] for e in rows] == ["tool", "tool"], case
        assert rows[0]["tool"] == "Bash" and rows[0]["status"] == "started"
        assert rows[1]["status"] == "completed"
    elif case == "text":
        assert [(e["kind"], e["text"], e["final"]) for e in rows] == [
            ("message", "Finished.", False), ("message", "Finished.", True)]
        assert all("progress" not in e for e in rows)
    elif case == "intro":
        assert "intro" in observed
        assert rows[0] == dict(intro, text="Writing notes.")
        assert [e["kind"] for e in rows] == ["message", "tool", "tool", "tool", "tool"]
        assert snapshot(rows) == [("write", "started", ""), ("next", "started", ""),
                                  ("write", "completed", None), ("next", "completed", None)]
        assert all(e["tool"] == "Write" and not e.get("text") for e in rows[1:])
    elif case == "refine":
        assert all(marker in observed for marker in ("write", "list", "shell"))
        assert rows[0] == dict(route, kind="tool", item_id="write", tool="Write",
                               parent_id=None, status="started", summary="")
        assert snapshot(rows) == [
            ("write", "started", ""), ("write", "started", "/w/notes.md"),
            ("list", "started", ""), ("list", "completed", None),
            ("shell", "started", "gh"), ("shell", "completed", None), ("write", "completed", None)]
        assert rows[1]["tool"] == "Write" and rows[2]["tool"] == "mcp__tico__task_list"
        assert rows[4] == thought and rows[5]["outside_actions"] == ["merge pull request"]
        assert rows[5]["tool"] == "Bash" and rows[5]["reads_only"] is False
        assert len(rows) == 8
    elif case == "cadence":
        assert [e["kind"] for e in rows] == ["delta", "tool", "tool", "delta", "delta"]
        assert [e for e in rows if e["kind"] == "delta"] == [thought] * 3
        assert observed["last"] - observed["second"] >= 10
    elif case == "promoted":
        assert snapshot(rows) == [
            ("promoted", "started", ""), ("promoted", "backgrounded", None),
            ("promoted", "started", "notes.md"), ("promoted", "failed", None)]
        assert rows[1]["background"] is True and rows[-1]["background"] is True
    else:
        raise AssertionError("unhandled fixture")


def exercise(cases):
    with integration.fixture(["scenario=" + case for case in cases], mode="resume") as hub:
        previous = hub.handle
        observed = {}

        def release(marker):
            if marker not in observed:
                observed[marker] = time.monotonic()
                (hub.root / ("observed-" + marker)).touch()

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=dict(harness="claude-code"))]
            result = previous(path, data, key)
            if path == "jobs/claim" and result[1]["attempt"]:
                result[1]["attempt"]["config"] = dict(harness="claude-code")
            if path.startswith("attempts/") and path.endswith("/events"):
                aid = path.split("/")[1]
                case = cases[int(aid[1:]) - 1]
                rows = visible(hub, aid)
                if case == "intro" and len(rows) == 2:
                    release("intro")
                if case == "refine":
                    if len(rows) == 1 and snapshot(rows) == [("write", "started", "")]:
                        release("write")
                    if len(rows) == 3 and rows[-1].get("item_id") == "list":
                        release("list")
                    if len(rows) == 5 and rows[-1]["kind"] == "delta":
                        release("shell")
                if case == "cadence":
                    count = sum(e["kind"] == "delta" for e in rows)
                    if count in (1, 2, 3):
                        release(("first", "second", "last")[count - 1])
            return result

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == len(cases)
        for i, case in enumerate(cases, 1):
            verify(f"a{i}", case, hub, observed)


integration.FAKE = Path(__file__).with_name("fake-progress")
exercise((*SUPPORTED, *EXCLUDED, "text"))
exercise(("intro", "refine", "promoted", "cadence"))
print("PASS managed Claude model gates, progressive tool input, task promotion and thought cadence", flush=True)
