"""Capacity after work requires the same confirmed session on a later claim."""
import sqlite3
import uuid


def stages(hub):
    return [line.split()[1] for line in (hub.root / "synthetic-process-events").read_text().splitlines()]


def sessions(hub, runtime):
    with sqlite3.connect(hub.root / "runner.sqlite") as db:
        return dict(db.execute("SELECT conversation, thread FROM sessions WHERE runtime=?", (runtime,)))


def bound(hub, thread, remote):
    """The runner's own saved Antigravity thread, mapped to exactly this peer conversation."""
    value = uuid.UUID(thread)
    assert str(value) == thread and value.version == 4 and thread != remote
    assert thread in sessions(hub, "antigravity").values()
    with sqlite3.connect(hub.root / "runner.sqlite") as db:
        rows = db.execute("SELECT digest FROM session_repo_rules WHERE thread=?", ("acp-conversation:" + thread,)).fetchall()
    assert rows == [(remote,)]


def primary(integration, claim, feature, session, enabled):
    with integration.fixture(["capacity-primary-action"], mode="resume") as hub:
        cfg = {"harness": "claude-code", "fallback": {"harness": "codex", "model": "substitute"}}
        settings = {"a1": {"config": cfg}}
        claim(hub, "claude-code", settings)
        feature(hub, capacity_continue=enabled)
        integration.run(hub)
        stopped = hub.completions["a1"]
        assert stopped["outcome"] == "failed" and not stopped.get("limited") and "fallback" not in stopped
        assert bool(stopped.get("continues")) == enabled
        assert sessions(hub, "claude-code") == {"bot": session}
        assert stages(hub) == ["spawn", "action"]
        if not enabled:
            return
        expected = stages(hub)
        for i, mode in enumerate(("missing", "different", "continued"), 2):
            aid = f"a{i}"
            settings[aid] = {"config": cfg, "continue_thread": session}
            hub.pending.append(f"capacity-primary-{mode}")
            integration.run(hub)
            expected += ["spawn", mode]
            assert stages(hub) == expected and hub.starts[aid] == session
            assert sessions(hub, "claude-code") == {"bot": session}
            result = hub.completions[aid]
            if mode == "continued":
                assert result["outcome"] == "completed" and result["text"] == "finished"
            else:
                assert result["outcome"] == "failed" and not result.get("continues")
                assert "fallback" not in result and not any(
                    "Restoring" in str(event) for event in hub.events[aid].values())
                if mode == "missing":
                    assert "No conversation found" in result["text"]


def side(integration, claim, feature, session, capacity, source):
    with integration.fixture(["capacity-side-action"], mode="resume") as hub:
        cfg = {"harness": "pi", "fallback": {"harness": "antigravity", "model": "gemini-4-neon",
                                              "reasoning_effort": "high"}}
        job = {"job_id": "acp-side", "bot_session_epoch": 5}
        settings = {"a1": {**job, "config": cfg}}
        claim(hub, "pi", settings)
        feature(hub, capacity_continue=capacity, source_continue=source, run_failure=True, limit_resets_at=True)
        integration.run(hub)
        stopped = hub.completions["a1"]
        assert stopped["outcome"] == "failed" and stopped["fallback"] == "antigravity"
        assert not stopped.get("limited") and "limit_resets_at" not in stopped
        assert stopped["failure"] == {"kind": "usage_limit", "capacity": True,
                                      "retryable": True, "code": "api_error_529"}
        assert any(row["kind"] == "tool" and row["payload"]["item_id"] == "saved"
                   for row in hub.events["a1"].values())
        enabled = capacity and source
        assert bool(stopped.get("continues")) == enabled
        primary_session = sessions(hub, "pi")
        assert set(primary_session) == {"bot"}
        entries = sessions(hub, "antigravity")
        local = entries["bot#side:gemini-4-neon"]
        assert entries == {"bot#side:gemini-4-neon": local, **({"source:acp-side": local} if enabled else {})}
        bound(hub, local, session)
        expected = ["spawn", "primary", "spawn", "new", "action"]
        assert stages(hub) == expected
        if not enabled:
            assert "source_continuation" not in stopped
            return
        pinned = stopped["source_continuation"]
        assert pinned == {"thread_id": local, "runtime": "antigravity", "harness": "antigravity",
                          "model": "gemini-4-neon", "reasoning_effort": "high", "profile": "", "epoch": ["", 5]}
        for i, mode in enumerate(("lost", "mismatch", "again", "continued"), 2):
            aid = f"a{i}"
            settings[aid] = {**job, "config": cfg, "source_continuation": pinned}
            marker = hub.root / f"synthetic-acp-{mode}"
            marker.touch()
            hub.pending.append(f"capacity-side-{mode}")
            integration.run(hub)
            marker.unlink()
            expected += ["spawn", "resume"]
            result = hub.completions[aid]
            if mode == "continued":
                expected.append("finished")
                assert result["outcome"] == "completed" and result["text"] == "finished"
            elif mode == "again":
                expected.append("again")
                assert result["outcome"] == "failed" and result["continues"] and not result.get("limited")
                assert result["source_continuation"] == pinned and result["failure"] == stopped["failure"]
            else:
                assert result["outcome"] == "failed" and not result.get("continues")
            assert stages(hub) == expected and hub.starts[aid] == local
            bound(hub, local, session)
            assert sessions(hub, "pi") == primary_session and sessions(hub, "antigravity") == entries


def exercise(integration, claim, feature, session):
    for enabled in (False, True):
        primary(integration, claim, feature, session, enabled)
    for capacity, source in ((False, True), (True, False), (True, True)):
        side(integration, claim, feature, session, capacity, source)
    print("PASS capacity after work, strict Claude and Antigravity sessions and repeat ACP pressure", flush=True)
