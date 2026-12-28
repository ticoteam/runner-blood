"""End-to-end synthetic providers, warm handoff and restart from a saved session."""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-provider")
session = "56902169-0455-4859-9238-000000000012"


def exercise(harness):
    with integration.fixture(["one", "two"]) as hub:
        original = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": harness}}]
            if path == "jobs/claim":
                if "fixture" in data["busy_bots"]:
                    return 200, {"attempt": None}
                status, payload = original(path, data, key)
                if payload["attempt"]:
                    payload["attempt"].update(bot="fixture", config={"harness": harness})
                return status, payload
            return original(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == 2, harness
        hub.pending.append("three")
        integration.run(hub)
        for i, word in enumerate(("one", "two", "three"), 1):
            aid = f"a{i}"
            result = hub.completions[aid]
            assert result["outcome"] == "completed" and result["text"] == word, (harness, aid, result)
            assert result["tokens_in"] == 10 and result["tokens_out"] == 2, (harness, aid, result)
            rows = hub.events[aid].values()
            assert [r["payload"]["text"] for r in rows if r["kind"] == "delta"] == [word]
            assert [r["payload"]["text"] for r in rows if r["kind"] == "message" and r["payload"]["final"]] == [word]
        assert hub.starts["a2"] == hub.starts["a3"] == session
        observed = [line.split() for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        stages = [stage for _, stage in observed]
        if harness == "claude-code":
            assert stages == ["spawn", "new", "one", "spawn", "resume", "two", "spawn", "resume", "three"], stages
        else:
            assert stages == ["spawn", "new", "one", "two", "spawn", "resume", "three"], stages
            assert observed[2][0] == observed[3][0]
        print("PASS", harness, "ordered process interaction, session continuity and restart", flush=True)


for name in ("claude-code", "codex", "antigravity"):
    exercise(name)


def context_turns():
    with integration.fixture(["first", "second", "third"]) as hub:
        original = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": "codex"}}]
            if path == "jobs/claim":
                if "fixture" in data["busy_bots"]:
                    return 200, {"attempt": None}
                status, payload = original(path, data, key)
                attempt = payload["attempt"]
                if attempt:
                    i = int(attempt["id"][1:])
                    attempt["message"].update(id=f"m{i}", from_actor="human:reader")
                    attempt.update(
                        bot="fixture", config={"harness": "codex"}, run_header=f"context-pass-{i}",
                        task={"id": "stable", "description": "task-details" if i < 3 else "updated-details",
                              "updated_at": i, "checkpoint": "checkpoint-content"},
                        learned={"strategy": "standing-policy" if i < 3 else "new-policy"},
                        pipeline_notes={"pipeline": "pipeline-rules", "stage": "stage-rules"} if i < 3 else {},
                        history=[
                            {"id": "old", "body": "opening-note"},
                            {"id": "m1", "body": "first"},
                            {"id": "mine", "from_actor": "bot:fixture", "body": "skip-my-reply", "same_session": True},
                            {"id": "new", "body": "middle-note"},
                            {"id": "limited", "body": "restricted-secret", "audience_limited": True},
                            {"id": "m2", "body": "second"},
                            {"id": "latest", "body": "last-note"},
                            {"id": "m3", "body": "third"},
                        ],
                    )
                return status, payload
            return original(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert [hub.completions[f"a{i}"]["text"] for i in (1, 2, 3)] == ["one", "two", "three"]
        print("PASS prompt cursor, changed standing/task data and retirement of stage and pipeline notes", flush=True)


context_turns()
