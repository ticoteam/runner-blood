"""The reaper keeps a real process group after the attempt stops waiting."""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
import integration
from keeper_process import PEER, groups, held

PREFIX = "Codex process cleanup incomplete. "
REASONS = {"pending": "Timed out waiting for the Codex app-server to be reaped.",
           "disconnect": "Could not reap the Codex app-server."}

# Reuse both group locks. The child ignores TERM and waits forever.
# The leader ignores EOF and TERM until the test explicitly releases it.
assert PEER.count("    while True:\n        signal.pause()") == 1
PEER = PEER.replace("    while True:\n        signal.pause()", """    import time
    while not Path("release").exists():
        time.sleep(0.01)""").replace('record("spawn", held=survivors)',
                                         'record("spawn", held=survivors, pid=os.getpid())')
PEER = PEER.replace('        send(method="turn/completed"', '''        import time
        record("output", at=time.monotonic())
        send(method="turn/completed"''')


def exercise(mode, release=True):
    with integration.fixture(["synthetic"], mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text(PEER)
        (root / "locks").mkdir()
        (root / "plan").write_text(json.dumps(dict(attempt="a1", kind="stuck")))
        settings = root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), idle_exit_ms=1100,
                                             synthetic=dict(codex_reap=mode))))
        config = dict(runtime="codex", harness="codex", model="gpt-5.5",
                      reasoning_effort="high", stateless=True)
        original = hub.handle
        reports, settled = [], []

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            status, answer = original(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                answer["attempt"]["config"] = config
            if PREFIX in json.dumps(data):
                reports.append(time.monotonic())
            if hub.completions and not settled:
                settled.append((time.monotonic(), held(root)))
            return status, answer

        hub.handle = handle
        with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as child:
            try:
                deadline = time.monotonic() + 18
                while not settled and child.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert settled, (mode, child.poll())
                completed, alive = settled[0]
                if mode:
                    assert alive == groups(1), (mode, alive)
                if release:
                    (root / "release").touch()
                log = [json.loads(row) for row in (root / "journal").read_text().splitlines()]
                pid, = [row["pid"] for row in log if row["event"] == "spawn"]
                output, = [row["at"] for row in log if row["event"] == "output"]
                leader = Path("/proc") / str(pid)
                deadline = time.monotonic() + (3 if release else 13)
                while (held(root) or leader.exists()) and time.monotonic() < deadline:
                    time.sleep(0.01)
                gone = time.monotonic() - output
                assert not held(root) and not leader.exists() and child.poll() is None
                assert child.wait(timeout=10) == 0
            finally:
                (root / "release").touch(exist_ok=True)
                if child.poll() is None:
                    child.terminate()
        log = [json.loads(row) for row in (root / "journal").read_text().splitlines()]
        result = hub.completions["a1"]
        assert (result["outcome"], result["text"]) == ("completed", "Answer a1")
        events = list(hub.events["a1"].values())
        observed = [row["payload"] for row in events if row["kind"] == "diagnostic"
                    and row["payload"].get("text", "").startswith(PREFIX)]
        elapsed = completed - output
        if mode:
            assert observed == [dict(text=PREFIX + REASONS[mode])] and len(reports) == 1
            assert all(any(row["event"] == key for row in log) for key in ("term", "eof"))
            if mode == "pending":
                assert 5.999 <= reports[0] - output <= elapsed < 9
            else:
                assert elapsed < 6
            if not release:
                assert 9.99 <= gone < 13
        else:
            assert not observed and not reports and elapsed < 6
        print(f"codex reap mode={mode or 'ordinary'} release={release} "
              f"completion_s={elapsed:.3f} gone_s={gone:.3f} reports={len(reports)}", flush=True)


if __name__ == "__main__":
    exercise("")
    exercise("pending")
    exercise("disconnect")
    exercise("disconnect", release=False)
