"""Observe consumed hints and gap catch-up against a private SSE fixture."""
import json
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True
import integration  # noqa: E402

SYNC = "runners/assignments"
BEAT = "runners/heartbeat"
CLAIM = "jobs/claim"


def exercise(hub):
    condition = threading.Condition()
    finished = threading.Event()
    phase = "startup"
    reads = []
    origin = time.monotonic()
    original = hub.handle

    def handle(path, data, key):
        if path in (SYNC, BEAT, CLAIM):
            with condition:
                reads.append((phase, path, time.monotonic() - origin))
                condition.notify_all()
                if phase == "failing" and path == SYNC:
                    return 500, {}
        return original(path, data, key)

    def wait_for(name, timeout=5):
        with condition:
            def elapsed():
                return next((t for stage, route, t in reads if stage == phase and route == name), None)

            assert condition.wait_for(lambda: elapsed() is not None, timeout), (phase, name)
            return elapsed()

    def send(out, stage, frame):
        nonlocal phase, origin
        with condition:
            phase = stage
            origin = time.monotonic()
            out.write(frame)
            out.flush()

    def stream(path, out):
        hub.connections.append(path)
        attempt = len(hub.connections)
        if attempt == 1:
            assert path.endswith(f"?kind={integration.KIND}")
            # Separate startup reads from ready and from the failing hint.
            wait_for(BEAT)
            send(out, "first", b'event: ready\ndata: {"seq":5,"release":"a"}\n\n')
            assert wait_for(SYNC) < 3
            wait_for(BEAT)
            send(out, "failing", b'event: runner\nid: 6\ndata: {"kind":"assignments"}\n\n')
            wait_for(SYNC)
            return
        assert path.endswith(f"?after=6&kind={integration.KIND}")
        if attempt == 2:
            # No replayed runner event. A read taken before the disconnect
            # must still be retried, despite the server taking the cursor.
            send(out, "resumed", b'event: ready\ndata: {"seq":8,"after":6,"release":"a"}\n\n')
            assert wait_for(SYNC) < 3
            wait_for(BEAT)
            wait_for(CLAIM)
            return
        assert attempt == 3
        # The next server echoes our cursor but has lost that history.
        # It should get capacity and work reads before a full sync.
        send(out, "gap", b'event: ready\ndata: {"seq":4,"after":6,"release":"a"}\n\n')
        assert wait_for(BEAT) < 3
        assert wait_for(CLAIM) < 3
        delay = wait_for(SYNC, timeout=11)
        assert 4.8 <= delay < 10.5, round(delay, 2)
        finished.set()
        hub.release.wait(10)

    hub.handle = handle
    hub.stream = stream
    path = hub.root / "runner.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text()), idle_exit_ms=45000)))
    with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as child:
        try:
            assert finished.wait(28), (phase, len(hub.connections))
            assert len(hub.connections) == 3 and not hub.errors and child.poll() is None
            child.terminate()
            assert child.wait(timeout=8) == 0
        finally:
            hub.release.set()
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


with integration.fixture(mode="stream-events") as fixture:
    exercise(fixture)
print("PASS initial sync, failed read retry on resume, restored cursor gap and staggered sync")
