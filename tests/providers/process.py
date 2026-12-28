"""End-to-end synthetic providers, warm handoff and restart from a saved session."""
from pathlib import Path
import json
import sqlite3
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import integration  # noqa: E402
import goals  # noqa: E402
import continuation  # noqa: E402
import acp_logs  # noqa: E402
import acp_detached  # noqa: E402
import offers  # noqa: E402
import plan_binding  # noqa: E402
import transcript  # noqa: E402
import selection  # noqa: E402
import broken_acp  # noqa: E402
import claude_background  # noqa: E402
import claude_text  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-provider")
session = "56902169-0455-4859-9238-000000000012"


def exercise(harness):
    with integration.fixture(["one", "two"]) as hub:
        original = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": harness}}]
            if path == "jobs/claim":
                if "fixture" in data["busy_bots"] or any(lane.startswith("fixture|") for lane in data.get("busy_lanes", [])):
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
        if harness == "antigravity":
            assert hub.starts["a1"] == hub.starts["a2"] == hub.starts["a3"]
            continuation.bound(hub, hub.starts["a1"], session)
        else:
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
            if path.endswith("/goal"):
                return 200, {"goal": {"id": "g", "updated_at": "v2" if path == "attempts/a3/goal" else "v1"}}
            if path == "runners/assignments":
                return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": "codex"}}]
            if path == "jobs/claim":
                if "fixture" in data["busy_bots"] or any(lane.startswith("fixture|") for lane in data.get("busy_lanes", [])):
                    return 200, {"attempt": None}
                status, payload = original(path, data, key)
                attempt = payload["attempt"]
                if attempt:
                    i = int(attempt["id"][1:])
                    attempt["message"].update(id=f"m{i}", from_actor="human:reader")
                    attempt.update(
                        bot="fixture", config={"harness": "codex"}, run_header=f"context-pass-{i}",
                        chat_goal={"id": "g", "status": "active", "updated_at": "v1" if i < 3 else "v2",
                                   "objective": "original-objective" if i < 3 else "new-objective"},
                        task={"id": "stable", "goal": {"goal_id": "g"},
                              "description": "task-details" if i < 3 else "updated-details",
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
        journal = (hub.root / "synthetic-process-events").read_text().splitlines()
        assert [line.split()[1] for line in journal] == [
            "spawn", "new", "original-objective", "one", "two", "new-objective", "three",
        ]
        for aid in ("a1", "a2", "a3"):
            goals = [e["payload"] for e in hub.events[aid].values() if e["kind"] == "goal"]
            assert [row["status"] for row in goals] == (["met"] if aid == "a2" else ["active", "met"])
            assert all(row["goal_id"] == "g" and row["revision"] == ("v2" if aid == "a3" else "v1")
                       for row in goals)
        print("PASS Codex prompt cursor, full standing and task data, current notes on each turn", flush=True)


context_turns()


def missing_resume(continuation, mode="missing"):
    with integration.fixture(["begin"]) as hub:
        original = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": "codex"}}]
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                attempt = payload["attempt"]
                i = int(attempt["id"][1:])
                attempt["message"].update(id=f"m{i}")
                attempt.update(
                    bot="fixture", config={"harness": "codex", "stateless": True},
                    task={"id": "context", "checkpoint": "task-checkpoint"},
                    learned={"strategy": "saved-policy"}, run_header=f"recover-pass-{i}",
                    history=[
                        {"id": "old", "body": "too-old"}, {"id": "m1", "body": "begin"},
                        {"id": "mine", "from_actor": "bot:fixture", "same_session": True, "body": "own-message"},
                        {"id": "limited", "body": "limited-body", "audience_limited": True},
                        {"id": "m2", "body": "next"},
                    ],
                )
                if i == 2 and continuation:
                    attempt["continue_thread"] = "another" if mode == "different" else session
                    if mode == "different":
                        attempt["config"]["compact_first"] = True
            return status, payload

        hub.handle = handle
        integration.run(hub)
        assert hub.completions["a1"]["text"] == "one"
        if mode == "missing":
            (hub.root / "synthetic-expired").touch()
        if mode == "refused":
            (hub.root / "synthetic-refused").touch()
        hub.pending.append("next")
        integration.run(hub)
        assert len(hub.starts) == 2 and hub.starts["a2"] == ("local-a2" if mode == "different" else session)
        stages = [line.split()[1] for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        expected = ["spawn", "new", "one", "spawn", "resume"]
        if continuation:
            if mode == "different":
                expected = expected[:3]
            if mode == "refused":
                expected.append("resume")
            assert stages == expected, stages
            result = hub.completions["a2"]
            assert result["outcome"] == "interrupted" and not result.get("continues")
            assert "held for review" in result["text"]
            with sqlite3.connect(hub.root / "runner.sqlite") as db:
                assert db.execute("SELECT thread FROM sessions WHERE bot='fixture'").fetchall() == [(session,)]
        else:
            assert stages == expected + ["spawn", "new", "restored"]
            assert hub.completions["a2"]["text"] == "restored"
        print("PASS missing saved conversation", "continuation stopped" if continuation else "restored", flush=True)


missing_resume(False)
missing_resume(True)
missing_resume(True, "different")
missing_resume(True, "refused")


def claim_sequence(hub, harness, settings):
    original = hub.handle

    def handle(path, data, key):
        if path == "runners/assignments":
            return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": harness}}]
        status, payload = original(path, data, key)
        if path == "jobs/claim" and payload["attempt"]:
            attempt = payload["attempt"]
            attempt.update(bot="fixture", config={"harness": harness})
            attempt.update(settings[attempt["id"]])
        return status, payload

    hub.handle = handle


def session_feature(hub, **features):
    path = hub.root / "runner.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "synthetic": {"follow": True}}))
    previous = hub.handle

    def handle(path, data, key):
        if path == f"runners/desired?kind={integration.KIND}":
            return 200, {"version": "0.5.4", "features": {"run_session": True, **features}}
        return previous(path, data, key)

    hub.handle = handle


def compact_session(harness):
    prompts = ["context-first", "context-main", "context-last"]
    with integration.fixture(prompts, mode="resume") as hub:
        claim_sequence(hub, harness, {"a1": {}, "a2": {"config": {"harness": harness, "compact_first": True}}, "a3": {}})
        session_feature(hub)
        integration.run(hub)
        saved = "local-a1" if harness == "pi" else session
        assert hub.starts == {"a1": "local-a1", "a2": saved, "a3": saved}
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            assert db.execute("SELECT thread FROM sessions").fetchall() == [(saved,)]
        for i, text in enumerate(prompts, 1):
            aid = f"a{i}"
            outcome = hub.completions[aid]
            assert outcome["outcome"] == "completed" and outcome["text"] == text
            assert outcome["session"] == {"kind": "new" if i == 1 else "resumed",
                                          "why": ["none_saved", "compacted", None][i-1], "detail": None}
            assert (outcome["tokens_in"], outcome["tokens_out"]) == ((14, 3) if i == 2 else (10, 2))
            billed = outcome["usage"]
            assert (billed["input_tokens"], billed["cached_tokens"], billed["output_tokens"]) == (
                (12, 2, 3) if i == 2 else (8, 2, 2))
            rows = hub.events[aid].values()
            tokens = [e["payload"] for e in rows if e["kind"] == "tokens"]
            assert [t["usage"]["input"] for t in tokens] == ([4, 10] if i == 2 else [10])
            if harness == "claude-code":
                assert [t["cost_usd"] for t in tokens] == ([0.125, 0.25] if i == 2 else [0.25])
            notices = [e["payload"]["text"] for e in rows if e["kind"] == "diagnostic"]
            assert sum("Compacting the saved session" in note for note in notices) == int(i == 2)
        assert "internal-summary" not in json.dumps(hub.events)
        log = [line.split() for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        stages = [stage for _, stage in log]
        if harness == "pi":
            assert stages == ["spawn", prompts[0], "compact", prompts[1], prompts[2]], stages
            assert len({pid for pid, _ in log}) == 1
        else:
            assert stages == ["spawn", "new", prompts[0], "spawn", "resume", "/compact",
                              "spawn", "resume", prompts[1], "spawn", "resume", prompts[2]], stages
            assert len({pid for pid, _ in log}) == 4
        print("PASS", harness, "one-shot compaction, separate usage and session reporting", flush=True)


compact_session("pi")
compact_session("claude-code")


def compact_codex():
    with integration.fixture(["initial"], mode="resume") as hub:
        cfg = {"config": {"harness": "codex", "compact_first": True}}
        claim_sequence(hub, "codex", {"a1": {}, "a2": cfg, "a3": cfg, "a4": {}})
        session_feature(hub)
        integration.run(hub)
        hub.pending.append("compact-main")
        integration.run(hub)
        assert hub.completions["a2"]["session"] == {"kind": "resumed", "why": "compacted", "detail": None}
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            assert db.execute("SELECT thread FROM sessions").fetchall() == [(session,)]
        (hub.root / "synthetic-compact-refusal").touch()
        hub.pending.append("compact-replacement")
        integration.run(hub)
        assert hub.completions["a3"]["session"] == {
            "kind": "new", "why": "compact_failed", "detail": "context too large"}
        assert hub.completions["a3"]["text"] == "replacement"
        assert "synthetic-private-detail" not in json.dumps(hub.completions)
        assert any(e["kind"] == "diagnostic" and "could not be compacted" in e["payload"]["text"]
                   for e in hub.events["a3"].values())
        hub.pending.append("after-replacement")
        integration.run(hub)
        assert hub.completions["a4"]["session"] == {"kind": "resumed", "why": None, "detail": None}
        assert hub.starts["a2"] == hub.starts["a3"] == session and hub.starts["a4"] != session
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            assert db.execute("SELECT thread FROM sessions").fetchall() == [(hub.starts["a4"],)]
        stages = [row.split()[1] for row in (hub.root / "synthetic-process-events").read_text().splitlines()]
        assert stages == ["spawn", "new", "initial", "spawn", "resume", "compact", "compact-main",
                          "spawn", "resume", "compact", "spawn", "new", "replacement",
                          "spawn", "resume", "after-replacement"], stages
        print("PASS Codex preflight compaction, refusal, fresh session and normal resume", flush=True)


compact_codex()


def launch_windows():
    limits = {"tico-medium-1.0": {"contextWindow": 1000000, "maxTokens": 128000},
              "tico-low-1.0": {"maxTokens": 64000}}
    inputs = {"tico-medium-1.0": ["image", "pdf"]}
    for harness, windows in (("pi", [750000, 600000, 600000, 150000]),
                             ("codex", [None, 160000, 160000]),
                             ("claude-code", [400000, "150000", 150000, None, 0, "", "auto"])):
        name = harness.split("-")[0]
        prompts = [f"window-{name}-{n+1}" for n in range(len(windows))]
        with integration.fixture(prompts, mode="resume") as hub:
            attempts = {}
            for index, limit in enumerate(windows, 1):
                cfg = {"harness": harness, "compact_at": limit}
                if harness == "pi":
                    cfg.update(model="kimi-k3" if index == 4 else "tico-medium-1.0",
                               gateway_limits=limits, gateway_inputs=inputs)
                attempts[f"a{index}"] = {"config": cfg}
            claim_sequence(hub, harness, attempts)
            integration.run(hub)
            rows = [line.split() for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
            calls = [(pid, stage) for pid, stage in rows if stage.startswith("window-")]
            assert [s for _, s in calls] == prompts, harness
            assert calls[0][0] != calls[1][0] and calls[1][0] == calls[2][0], harness
            for index, expected in enumerate(prompts, 1):
                result = hub.completions[f"a{index}"]
                assert result["outcome"] == "completed" and result["text"] == expected
                assert "session" not in result
    with integration.fixture(["window-hop"], mode="resume") as hub:
        hop = {"harness": "codex", "model": "substitute", "compact_at": 95000}
        claim_sequence(hub, "pi", {"a1": {"config": {"harness": "pi", "compact_at": 210000, "fallback": hop}}})
        integration.run(hub)
        assert hub.completions["a1"]["text"] == "selected-limit" and hub.completions["a1"]["fallback"] == "codex"
    print("PASS Claude, Pi and Codex context windows, warm reuse and fallback override", flush=True)


launch_windows()


def context_headroom():
    for limit in ("1000", 100000):
        with integration.fixture(["request"] * 3, mode="resume") as hub:
            settings = {}
            for i in range(1, 4):
                settings[f"a{i}"] = {"config": {"harness": "claude-code", "compact_at": limit},
                                      "learned": {"strategy": "standing-material " + "e" * 1200},
                                      "run_header": f"headroom-turn-{i}"}
            claim_sequence(hub, "claude-code", settings)
            integration.run(hub)
            assert hub.starts == {"a1": "local-a1", "a2": session, "a3": session}
            for i in range(1, 4):
                outcome = hub.completions[f"a{i}"]
                assert outcome["outcome"] == "completed" and outcome["text"] == f"headroom-turn-{i}"
                assert outcome["tokens_in"] == 340 and outcome["tokens_out"] == 10
    print("PASS Claude result-only context against short and long compaction windows", flush=True)


context_headroom()


def resident_claude():
    with integration.fixture(["resident-1", "resident-2", "resident-3"], mode="resume") as hub:
        claim_sequence(hub, "claude-code", {f"a{i}": {} for i in range(1, 5)})
        original = hub.handle
        journal = hub.root / "synthetic-process-events"

        def handle(path, data, key):
            if path == "jobs/claim" and hub.claims == 1 and "a1" in hub.completions and sys.platform in ("linux", "darwin"):
                until = time.monotonic() + 1
                while "cleared" not in journal.read_text() and time.monotonic() < until:
                    time.sleep(0.001)
            return original(path, data, key)

        hub.handle = handle
        integration.run(hub)
        hub.pending.append("resident-4")
        integration.run(hub)
        retained = sys.platform in ("linux", "darwin")
        lines = [line.split() for line in journal.read_text().splitlines()]
        ids = [pid for pid, word in lines if word.startswith("resident-")]
        assert len(ids) == 4 and (ids[0] == ids[1]) == retained
        assert ids[1] != ids[2] and ids[2] != ids[3]
        if retained:
            assert [word for _, word in lines][:4] == ["spawn", "new", "resident-1", "cleared"]
        for i in range(1, 5):
            aid = f"a{i}"
            assert hub.completions[aid]["text"] == f"resident-{i}"
            events = hub.events[aid].values()
            assert [e["payload"]["cost_usd"] for e in events if e["kind"] == "tokens"] == [0.25]
            assert [e["payload"]["warm"] for e in events if e["kind"] == "status"
                    and e["payload"]["state"] == "active"] == [retained and i == 2]
            assert all(e["payload"]["text"] != "old" for e in events if e["kind"] == "message")
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            rows = db.execute("SELECT digest FROM session_repo_rules WHERE thread LIKE 'claude-cost:%'").fetchall()
            assert len(rows) == 1 and "discard" not in rows[0][0]
        print("PASS Claude handoff, lease, stale output, retirement, cost through restart", flush=True)


resident_claude()


def usage_heartbeat():
    with integration.fixture(["report-windows"], mode="resume") as hub:
        claim_sequence(hub, "codex", {"a1": {"subscriptions": [
            {"runtime": "codex", "billing": "subscription", "id": "fixture-plan"},
        ]}})
        original = hub.handle
        snapshots = []

        def handle(path, data, key):
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                snapshots.append(data["readiness"]["runtimes"]["codex"])
                answer.update(subscription_accounts=True, subscription_usage_sources=True, subscription_usage_attempts=True)
            return status, answer

        hub.handle = handle
        integration.run(hub)
        assert hub.completions["a1"]["outcome"] == "completed"
        assert len(snapshots) >= 2 and "weekly" not in snapshots[0]
        for name, expected in (("weekly", 5), ("five_hour", 33)):
            value = snapshots[-1][name]
            assert value["used_percent"] == expected and value["origin"] == "subscription"
            assert value["subscription_id"] == "fixture-plan" and value["attempt_id"] == "a1"
            assert value["reported_at"] and not value["reported_at"].startswith("1970-")
        print("PASS Codex partial plan usage through negotiated heartbeat", flush=True)


usage_heartbeat()


def replacement_acp():
    with integration.fixture(["initial"], mode="resume") as hub:
        settings = {f"a{i}": {"history": [{"id": "old", "body": "fixture-history"}]} for i in range(2, 6)}
        settings.update(a1={}, a2={"require_existing_session": True})
        claim_sequence(hub, "antigravity", settings)
        integration.run(hub)
        local = hub.starts["a1"]
        continuation.bound(hub, local, session)
        lost = hub.root / "synthetic-acp-lost"
        lost.touch()
        for n, marker in enumerate(("", "refusal", "partial", ""), 2):
            if marker:
                path = hub.root / ("synthetic-acp-" + marker)
                path.touch()
            if n == 5:
                lost.unlink()
            hub.pending.append("continue")
            integration.run(hub)
            if marker:
                path.unlink()
            with sqlite3.connect(hub.root / "runner.sqlite") as db:
                saved = db.execute("SELECT thread FROM sessions WHERE runtime='antigravity'").fetchall()
                owed = db.execute("SELECT count(*) FROM session_repo_rules "
                                  "WHERE thread LIKE 'acp-history:%' AND digest='owed'").fetchone()[0]
            # The replacement is recorded once it works. The local thread never changes.
            assert saved == [(local,)] and hub.starts[f"a{n}"] == local
            continuation.bound(hub, local, session if n <= 3 else "56902169-0455-4859-9238-000000000013")
            assert owed == int(n == 4)
            assert hub.completions[f"a{n}"]["outcome"] == ("completed" if n == 5 else "failed")
        stages = [line.split()[1] for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        assert stages == ["spawn", "new", "initial", "spawn", "resume", "spawn", "resume", "new", "restored",
                          "spawn", "resume", "new", "restored", "spawn", "resume", "restored"]
        print("PASS Antigravity resume, mandatory continuation and staged history replacement", flush=True)


replacement_acp()


def unconfirmed_acp():
    for variant in ("refuse", "missing-level", "drift", "no-options", "max"):
        with integration.fixture(["begin"], mode="resume") as hub:
            cfg = {"harness": "antigravity", "reasoning_effort": "max" if variant == "max" else "medium"}
            claim_sequence(hub, "antigravity", {"a1": {}, "a2": {"config": cfg}, "a3": {"config": cfg}})
            integration.run(hub)
            (hub.root / "synthetic-acp-options").write_text(variant)
            hub.pending.extend(["refused", "after"])
            integration.run(hub)
            assert hub.starts["a1"] == hub.starts["a2"] == hub.starts["a3"]
            continuation.bound(hub, hub.starts["a1"], session)
            assert hub.completions["a2"]["outcome"] == "failed"
            assert hub.completions["a3"]["outcome"] == ("failed" if variant == "max" else "completed")
            rows = [line.split() for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
            expected = ["spawn", "new", "begin", "spawn", "resume", "model"]
            if variant not in ("refuse", "missing-level"):
                expected.append("level")
            expected.extend(["spawn", "resume", "model", "level"])
            if variant != "max":
                expected.append("after")
            assert [stage for _, stage in rows] == expected, variant
            assert len({pid for pid, stage in rows if stage == "resume"}) == 2
    print("PASS ACP model and effort refusal, no prompt, process exit and same-session retry", flush=True)


unconfirmed_acp()


def late_command():
    with integration.fixture(["wait-command"], mode="resume") as hub:
        claim_sequence(hub, "antigravity", {"a1": {}})
        integration.run(hub)
        result = hub.completions["a1"]
        assert result["text"] == "finished" and result["outcome"] == "completed"
        assert result["tokens_in"] == 5 and result["tokens_out"] == 2
        assert [e["kind"] for e in hub.events["a1"].values()].count("tokens") == 1
        continuation.bound(hub, hub.starts["a1"], session)
        print("PASS Antigravity command completion and reply after prompt settlement", flush=True)


late_command()


def pi_effort():
    with integration.fixture([f"thinking-{i}" for i in range(1, 5)], mode="resume") as hub:
        settings = {}
        for i in range(1, 5):
            config = {"harness": "pi", "reasoning_effort": "high" if i == 1 else "xhigh"}
            if i == 4:
                config["model"] = "qwen/qwen3-coder"
            entry = {"config": config}
            if i >= 3:
                entry["fixture_grants"] = [{"env": "FIXTURE_SETTING", "source": "synthetic", "revision": 1}]
            settings[f"a{i}"] = entry
        claim_sequence(hub, "pi", settings)
        integration.run(hub)
        assert [hub.completions[f"a{i}"]["text"] for i in range(1, 5)] == [f"thinking-{i}" for i in range(1, 5)]
        lines = [line.split() for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        assert [event for _, event in lines] == [
            "spawn", "thinking-1", "changed", "thinking-2", "spawn", "thinking-3", "spawn", "thinking-4",
        ]
        assert lines[1][0] == lines[3][0]
        print("PASS Pi in-place effort change and fresh process after grant or model change", flush=True)


pi_effort()


def changing_acp():
    messages = [f"select-{n}" for n in range(1, 5)]
    with integration.fixture(messages, mode="resume") as hub:
        (hub.root / "synthetic-acp-select").touch()
        settings = {f"a{n}": {"config": {
            "harness": "antigravity",
            "model": "gemini-4-hydrogen" if n >= 3 else "gemini-4-neon",
            "reasoning_effort": "medium" if n == 1 else "xhigh",
        }} for n in range(1, 5)}
        claim_sequence(hub, "antigravity", settings)
        integration.run(hub)
        rows = [line.split() for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        assert [stage for _, stage in rows] == [
            "spawn", "new", "level-medium", "select-1",
            "spawn", "resume", "level-xhigh", "select-2",
            "spawn", "resume", "model-gemini-4-hydrogen", "level-xhigh", "select-3", "select-4",
        ], len(rows)
        assert len({pid for pid, stage in rows if stage == "spawn"}) == 3 and rows[-1][0] == rows[-2][0]
        assert list(hub.starts.values()) == [hub.starts["a1"]] * 4
        continuation.bound(hub, hub.starts["a1"], session)
        assert [hub.completions[f"a{n}"]["text"] for n in range(1, 5)] == messages
        assert all(entry["outcome"] == "completed" for entry in hub.completions.values())
        print("PASS ACP model and effort changes retire the owner and resume exactly once", flush=True)


def pi_exit():
    with integration.fixture(["pi-exit", "pi-after"], mode="resume") as hub:
        claim_sequence(hub, "pi", {"a1": {}, "a2": {}})
        integration.run(hub)
        rows = [line.split() for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        assert [stage for _, stage in rows] == ["spawn", "pi-exit", "spawn", "pi-after"], len(rows)
        assert rows[0][0] != rows[2][0]
        assert hub.starts == {"a1": "local-a1", "a2": "local-a1"}
        assert hub.completions["a1"]["outcome"] == "failed"
        assert "Process exited (exit code " in hub.completions["a1"]["text"]
        assert hub.completions["a2"]["outcome"] == "completed" and hub.completions["a2"]["text"] == "back"
        print("PASS Pi exits before settlement and the next process keeps the same session", flush=True)


changing_acp()
pi_exit()


def parked_codex(mode):
    initial = f"park-{mode}"
    with integration.fixture([initial], mode="resume") as hub:
        options = hub.root / "runner.json"
        # The no-work claim backoff can reach two seconds on a slow worker.
        options.write_text(json.dumps({**json.loads(options.read_text()), "idle_exit_ms": 2600}))
        claim_sequence(hub, "codex", {"a1": {}, "a2": {}})
        original = hub.handle
        journal = hub.root / "synthetic-process-events"
        observed = []
        queued = False

        def handle(path, data, key):
            nonlocal queued
            if path == "jobs/claim" and mode == "partial" and ["a1"] in observed and not queued:
                if any(row.endswith(" partial") for row in journal.read_text().splitlines()):
                    # Allow a poll with a partial line and no remaining pipe
                    # bytes. Even then this process must be retired.
                    if time.monotonic() - hub.partial_at >= 0.06:
                        hub.pending.append("followup")
                        queued = True
            status, answer = original(path, data, key)
            if path != "runners/heartbeat":
                return status, answer
            kept = data.get("kept_sessions")
            if kept is not None:
                assert kept == ["a1"] and "a1" in hub.completions
                if mode == "stop":
                    answer["end_kept"] = ["a1"]
                else:
                    if not hasattr(hub, "partial_at"):
                        hub.partial_at = time.monotonic()
                    (hub.root / "allow-parked-frames").touch()
            elif ["a1"] in observed and not queued:
                if mode == "finish":
                    # Foreign IDs and partial lines cannot end a hold.
                    assert "finished" in journal.read_text()
                assert mode != "partial"
                hub.pending.append("followup")
                queued = True
            observed.append(kept)
            return status, answer

        hub.handle = handle
        integration.run(hub)
        assert observed[0] is None and ["a1"] in observed and observed[-1] is None
        assert hub.completions["a1"]["text"] == initial and hub.completions["a2"]["text"] == "followup"
        assert hub.starts["a2"] == session
        assert "unassigned-output" not in json.dumps(hub.events)
        log = [line.split() for line in journal.read_text().splitlines()]
        stages = [stage for _, stage in log]
        assert stages.count("listed") == 1
        if mode == "finish":
            assert stages.count("spawn") == 1 and log[0][0] == log[-1][0]
        else:
            assert stages.count("spawn") == 2 and stages[-2:] == ["resume", "followup"]
        print("PASS Codex parked command", mode, flush=True)


for mode in ("stop", "finish", "partial"):
    parked_codex(mode)


def fork_session(harness):
    with integration.fixture(["parent"]) as hub:
        settings = {
            "a1": {}, "a2": {"config": {"harness": harness, "reasoning_effort": "high"}, "fork_thread": session},
            "a3": {}, "a4": {"fork_thread": "not-saved"},
        }
        claim_sequence(hub, harness, settings)
        integration.run(hub)
        for word in ("branch", "return", "refused"):
            hub.pending.append(word)
            integration.run(hub)
        assert [hub.completions[f"a{i}"]["text"] for i in (1, 2, 3)] == ["parent", "branch", "return"]
        assert hub.starts == {"a1": "local-a1", "a2": "local-a2", "a3": session}
        assert hub.completions["a4"]["outcome"] == "failed"
        if harness == "claude-code":
            for aid, price in (("a1", 0.5), ("a2", 0.125), ("a3", 0.25)):
                tokens = [e["payload"] for e in hub.events[aid].values() if e["kind"] == "tokens"]
                assert [row["cost_usd"] for row in tokens] == [price], aid
                assert tokens[0]["usage"]["input"] == 10 and tokens[0]["usage"]["output"] == 2, aid
        stages = [line.split()[1] for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        assert stages == ["spawn", "new", "parent", "spawn", "fork", "branch", "spawn", "resume", "return"], stages
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            assert list(db.execute("SELECT conversation, thread FROM sessions")) == [("bot", session)]
        print("PASS", harness, "fork leaves parent intact and unknown parents are refused", flush=True)


def source_session(enabled):
    with integration.fixture(["source request"]) as hub:
        cfg = {"harness": "pi", "fallback": {"harness": "codex", "model": "substitute", "reasoning_effort": "high"}}
        settings = {"a1": {"job_id": "j1", "config": cfg, "bot_session_epoch": 3}}
        claim_sequence(hub, "pi", settings)
        session_feature(hub, source_continue=enabled)
        integration.run(hub)
        limited = hub.completions["a1"]
        assert limited["outcome"] == "failed" and limited.get("limited"), limited
        if not enabled:
            assert "source_continuation" not in limited
            with sqlite3.connect(hub.root / "runner.sqlite") as db:
                assert not list(db.execute("SELECT 1 FROM sessions WHERE conversation='source:j1'"))
            return
        source = limited["source_continuation"]
        assert source == {"thread_id": session, "runtime": "codex", "harness": "codex", "model": "substitute",
                          "reasoning_effort": "high", "profile": "", "epoch": ["", 3]}
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            entries = dict(db.execute("SELECT conversation, thread FROM sessions WHERE runtime='codex'"))
            assert entries == {"source:j1": session, "bot#side:substitute": session}
            assert db.execute("SELECT count(*) FROM sessions WHERE runtime='pi' AND conversation='bot'").fetchone() == (1,)
        resume = {"job_id": "j1", "bot_session_epoch": 3, "source_continuation": source,
                  "config": {"harness": "pi", "model": "wrong", "primary_held": True, "task_model_fallback": True}}
        for index, overrides in enumerate(({"job_id": "other"}, {"bot_session_epoch": 4}, {"session_fence": 2},
                                            {"source_continuation": {**source, "model": "wrong"}}, {}), 2):
            aid = f"a{index}"
            settings[aid] = {**resume, **overrides, "_source_verified": True, "_source_refused": False}
            hub.pending.append("source resume")
            integration.run(hub)
            if overrides:
                assert hub.completions[aid]["outcome"] == "failed" and aid not in hub.starts
                with sqlite3.connect(hub.root / "runner.sqlite") as db:
                    assert dict(db.execute("SELECT conversation, thread FROM sessions WHERE runtime='codex'")) == entries
                    assert db.execute("SELECT count(*) FROM sessions WHERE runtime='pi' AND conversation='bot'").fetchone() == (1,)
            else:
                assert hub.completions[aid]["text"] == "continued" and hub.starts[aid] == session
        stages = [line.split()[1] for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        assert stages == ["spawn", "primary", "spawn", "new", "limited", "spawn", "resume", "continued"], stages
        print("PASS interrupted fallback pins job, epoch, provider, model and effort across restarts", flush=True)


fork_session("codex")
fork_session("claude-code")
source_session(False)
source_session(True)
goals.exercise(integration, claim_sequence)
continuation.exercise(integration, claim_sequence, session_feature, session)
acp_logs.exercise(integration, claim_sequence, session)
acp_detached.exercise(integration, claim_sequence, session)
offers.exercise(integration, claim_sequence, session_feature, session)
plan_binding.exercise(integration, claim_sequence, session_feature, session)
transcript.exercise(integration, claim_sequence, session_feature)
selection.exercise(integration, claim_sequence)
broken_acp.exercise(integration, claim_sequence)
claude_background.exercise(integration, claim_sequence)
claude_text.exercise(integration, claim_sequence)
