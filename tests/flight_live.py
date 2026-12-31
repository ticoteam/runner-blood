#!/usr/bin/env python3
"""Exercise the real flight command, registration and writer with a loopback hub."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from full_real_scheduler import Repository, SECRET, attempt, base, fixture, runner, until  # noqa: E402


def summary(root, *options, config=None, expected=0):
    args = ["--config", config] if config else []
    result = subprocess.run([base.RUNNER, *args, "flight", "summary", *options],
                            cwd=root, env=dict(HOME=str(root), PATH="/usr/bin:/bin"),
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == expected, result
    return result.stdout


def rows(path):
    if not path.exists():
        return []
    lines = path.read_text().split("\n")
    return [json.loads(line) for line in lines[:-1] if line]


def stop(process):
    process.terminate()
    assert process.wait(timeout=30) == 0


def turns(sample):
    with fixture() as hub:
        path = hub.state / "flight.ndjson"
        hub.turns = [attempt(hub, "flight-pi", "pi", "split"),
                     attempt(hub, "flight-claude", "claude-code", "split")]
        original = hub.answer

        def slow_heartbeat(route, *args, **kwargs):
            if route == "runners/heartbeat":
                time.sleep(1.1)
            return original(route, *args, **kwargs)

        hub.answer = slow_heartbeat
        with runner(hub, TICO_RUNNER_TIMINGS="1") as process:
            until(hub, lambda: len(hub.completions) == 2 and hub.offered is not None
                  and sum(x["kind"] == "runner.turn" for x in rows(path)) == 2
                  and any(x["kind"] == "runner.heartbeat" for x in rows(path)), 90, process)
            if sample:
                until(hub, lambda: any(x["kind"] == "runner.process" for x in rows(path)), 70, process)
            stop(process)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        records = rows(path)
        assert all(row["v"] == 1 and row["ts"] > time.time() - 300 for row in records)
        start = records[0]
        assert start["kind"] == "runner.start" and start["pid"] == process.pid
        assert start["version"] and start["build"]
        assert any(x["kind"] == "runner.heartbeat" and x["ms"] >= 1000 and x["ok"] for x in records)
        if sample:
            record = next(x for x in records if x["kind"] == "runner.process")
            assert record["rss_bytes"] > 0 and record["turns"] == record["dropped"] == 0
            assert all(record[name] >= 0 for name in ("cpu_user_ms", "cpu_system_ms", "children_cpu_ms"))
        recorded = {x["attempt"]: x for x in records if x["kind"] == "runner.turn"}
        assert set(recorded) == {"flight-pi", "flight-claude"}
        for name, turn in recorded.items():
            assert turn["bot"] == "demo" and turn["outcome"] == "completed" and turn["settled"], turn
            phases = turn["phases"]
            assert phases["claimed"] == 0 and phases["done"] <= turn["total_ms"] + 5
            assert {"placed", "skills_ready", "acknowledged", "harness_spawned", "first_output",
                    "first_text", "first_delta_posted", "model_done", "scrubbed", "finished",
                    "saved", "flushed", "complete_posted", "done"} <= phases.keys(), turn
            assert re.search(rf"timing mark=done attempt={name} mono_ms=\d+ wall_ms=\d+",
                             (hub.root / "run.log").read_text())
        assert recorded["flight-claude"]["runtime"] == "claude"
        phases = recorded["flight-claude"]["phases"]
        assert phases["claude_spawned"] <= phases["claude_init"] <= phases["claude_result"]
        report = summary(hub.root, "--since=1h", config=hub.config)
        assert "Turns: 2" in report and "demo pi completed" in report, report
        for text in [SECRET, "case=split", base.RUNNER_TOKEN, "granted-claude-token", "-attempt-token"]:
            assert text not in path.read_text() + report


def slow_git():
    """A long status call in the folder helper is reported without private command arguments."""
    with fixture() as hub:
        Repository(hub)
        hub.turns = [attempt(hub, "flight-git", "pi", "unseen")]
        path = hub.state / "flight.ndjson"
        with runner(hub) as process:
            until(hub, (hub.root / "looking").exists, process=process)
            time.sleep(2.1)
            (hub.root / "finish").touch()
            until(hub, lambda: "flight-git" in hub.completions and hub.offered is not None
                  and any(x["kind"] == "runner.git" and x["verb"] == "status" for x in rows(path)),
                  process=process)
            stop(process)
        record = next(x for x in rows(path) if x["kind"] == "runner.git" and x["verb"] == "status")
        assert record["repo"] == "bot-demo" and record["code"] == 0 and record["ms"] >= 2000
        assert set(record) == {"v", "kind", "ts", "repo", "verb", "code", "ms"}
        assert SECRET not in path.read_text()


def rotate():
    with fixture() as hub:
        hub.state.mkdir(mode=0o700, exist_ok=True)
        current = hub.state / "flight.ndjson"
        current.touch(mode=0o600)
        with current.open("wb") as f:
            f.truncate(10 * 1024 * 1024)
        with runner(hub) as process:
            until(hub, lambda: hub.offered is not None and (hub.state / "flight.ndjson.1").exists(),
                  process=process)
            stop(process)
        assert (hub.state / "flight.ndjson.1").stat().st_size == 10 * 1024 * 1024
        assert rows(current)[0]["kind"] == "runner.start"


def disabled():
    with fixture() as hub:
        hub.turns = [attempt(hub, "quiet", "pi", "split")]
        with runner(hub, TICO_FLIGHT_RECORDER="0", TICO_RUNNER_TIMINGS="1") as process:
            until(hub, lambda: hub.offered is not None and "quiet" in hub.completions
                  and "timing mark=done attempt=quiet" in (hub.root / "run.log").read_text(), process=process)
            stop(process)
        assert not list(hub.state.glob("flight.ndjson*"))


def archived():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        directory = root / "copied logs"
        directory.mkdir()
        stamp = time.time()
        (directory / "flight.ndjson.4").write_text(json.dumps(
            dict(ts=datetime.now(timezone.utc).isoformat(), kind="runner.start")))
        (directory / "flight.ndjson.3").write_text(json.dumps(dict(ts=stamp-86400, kind="runner.start")))
        (directory / "flight.ndjson.2").symlink_to(directory / "flight.ndjson.4")
        os.mkfifo(directory / "flight.ndjson.1")
        (directory / "flight.ndjson").write_text(json.dumps(
            dict(ts=stamp, kind="runner.git", verb="fetch", repo="demo", ms=2200, argv=[SECRET])) + '\n{"kind":')
        for option in [("--dir", directory), ("--dir=copied logs", "--since", "30m")]:
            out = summary(root, *option)
            assert "Runner starts: 1" in out and "git fetch" in out and SECRET not in out, out
        summary(root, "--dir", directory, "--since=never", expected=2)


if __name__ == "__main__":
    archived()
    turns("--sample" in sys.argv)
    slow_git()
    rotate()
    disabled()
    print("Live flight recording, rotation, opt-out and archive summaries passed")
