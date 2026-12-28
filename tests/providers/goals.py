"""Exercise native goal commands and cross-turn decisions with loopback peers."""
from threading import Event

GOAL = {"id": "release", "status": "active", "updated_at": "revision-1", "objective": "release-window"}


def stages(hub):
    stream = hub.root / "synthetic-process-events"
    return [line.split()[1] for line in stream.read_text().splitlines()] if stream.exists() else []


def records(hub):
    goals = [row["payload"] for row in hub.events["a1"].values() if row["kind"] == "goal"]
    for goal in goals:
        assert goal["goal_id"] == GOAL["id"] and goal["revision"] == GOAL["updated_at"]
        assert "record" not in goal and "tried" not in goal
    return goals


def control(integration, claim, code, latest, expected):
    refs = {"goal_action": "pause", "goal_id": GOAL["id"], "goal_revision": GOAL["updated_at"]}
    attempt = {"message": {"body": "/goal pause", "refs": refs}, "chat_goal": GOAL}
    with integration.fixture(["pause"], mode="resume") as hub:
        claim(hub, "codex", {"a1": attempt})
        previous = hub.handle
        checks = []

        def handle(path, data, key):
            if path == "attempts/a1/goal":
                checks.append((data, key))
                return code, {"goal": latest}
            return previous(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert len(checks) == 1 and not any(checks[0])
        assert hub.completions["a1"]["outcome"] == ("failed" if expected == "failed" else "completed")
        if expected == "current":
            assert stages(hub) == ["spawn", "new", "pause", "clear"]
            assert [goal["status"] for goal in records(hub)] == ["cleared"]
        else:
            assert all(stage == "spawn" for stage in stages(hub)) and not records(hub)


def task(integration, claim, harness, label, objective):
    attempt = {"chat_goal": {**GOAL, "objective": objective}, "run_header": f"{label}-goal-task",
               "task": {"id": "release-task", "goal": {"goal_id": GOAL["id"], "objective": objective}}}
    with integration.fixture(["release request"], mode="resume") as hub:
        claim(hub, harness, {"a1": attempt})
        previous = hub.handle

        def handle(path, data, key):
            if path == "attempts/a1/goal":
                return 200, {"goal": attempt["chat_goal"]}
            return previous(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert list(hub.completions) == ["a1"]
        result = hub.completions["a1"]
        goals = records(hub)
        assert result["outcome"] == ("failed" if label == "managed" else "completed")
        if label == "managed":
            assert stages(hub) == ["spawn", "new", objective, "declined"]
            assert [row["status"] for row in goals] == ["active", "stopped"]
        elif label.endswith("-cap"):
            if harness == "codex":
                assert stages(hub) == ["spawn", "new", objective, "task", "interrupt", "pause", "clear"]
                reason = "Goal paused after 100 tries without progress: last answer"
            else:
                assert stages(hub) == ["spawn", "goal-command", "task", "interrupt", "clear"]
                reason = "Goal paused after 30 tries without progress: pending 29"
            assert goals[-1]["status"] == "paused" and goals[-1]["note"] == reason
            assert result["text"] == f"last answer\n\n{reason}"
            assert all("clear echo" not in str(row) for row in hub.events["a1"].values())
        elif label == "legacy":
            assert stages(hub) == ["spawn", "new", objective, "prompt-only"]
            assert not goals and result["text"] == "prompt-only"
        elif label == "codex":
            assert stages(hub) == ["spawn", "new", objective, "task"]
            assert [goal["status"] for goal in goals] == ["active", "met"]
            assert goals[0]["objective"] == objective and result["text"] == "done"
            replies = [row["payload"] for row in hub.events["a1"].values() if row["kind"] == "message"]
            assert [(item["turn_id"], item["text"]) for item in replies] == [("first", "progress"), ("second", "done")]
        else:
            assert stages(hub) == ["spawn", "goal-command", "task"]
            assert result["text"] == "answer" and goals[0]["objective"] == objective
            assert [goal["status"] for goal in goals] == ["active", "active", "paused"]
            assert goals[1]["note"] == "pending" and goals[2]["note"] == "Waiting on: review"


def controlled(integration, claim, codes, outcome):
    attempt = {"chat_goal": GOAL, "run_header": "poll-goal-task",
               "task": {"id": "goal-task", "goal": {"goal_id": GOAL["id"]}}}
    with integration.fixture(["wait for revision"], mode="resume") as hub:
        claim(hub, "codex", {"a1": attempt})
        previous = hub.handle
        checks = []
        running = Event()

        def handle(path, data, key):
            if path == "attempts/a1/events":
                result = previous(path, data, key)
                if any(row["kind"] == "status" and row["payload"].get("turn_id") == "waiting"
                       and row["payload"].get("state") == "active" for row in data["events"]):
                    running.set()
                return result
            if path == "attempts/a1/goal":
                assert not data and not key
                # A cold peer may still be initializing when the first GET
                # arrives. Wait for its actual turn to reach the hub.
                assert running.wait(1.8), len(stages(hub))
                assert len(checks) < len(codes), (len(checks), len(codes))
                code = codes[len(checks)]
                checks.append(code)
                return code, {"goal": {**GOAL, "updated_at": "superseded"}}
            assert path != "attempts/a1/inputs"
            return previous(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert checks == codes and hub.completions["a1"]["outcome"] == outcome
        observed = stages(hub)
        assert running.is_set() and observed == ["spawn", "new", GOAL["objective"], "poll"], len(observed)
        assert [goal["status"] for goal in records(hub)] == ["active"]


def exercise(integration, claim):
    control(integration, claim, 200, GOAL, "current")
    for stale in (None, {**GOAL, "id": "unrelated"}, {**GOAL, "updated_at": "revision-2"}):
        control(integration, claim, 200, stale, "stale")
    control(integration, claim, 503, GOAL, "failed")
    task(integration, claim, "codex", "codex", GOAL["objective"])
    task(integration, claim, "codex", "managed", "managed-goal")
    task(integration, claim, "codex", "legacy", "legacy-goal")
    task(integration, claim, "claude-code", "claude", GOAL["objective"])
    task(integration, claim, "codex", "codex-cap", GOAL["objective"])
    task(integration, claim, "claude-code", "claude-cap", GOAL["objective"])
    controlled(integration, claim, [503, 200], "completed")
    controlled(integration, claim, [503, 503, 503], "failed")
    controlled(integration, claim, [403], "failed")
    print("PASS goal scope, Codex continuation and refusal, Claude queued prompt and waiting decision", flush=True)
