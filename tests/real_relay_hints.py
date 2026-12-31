#!/usr/bin/python3 -B
"""Real registration, temporary importer process and loopback event stream."""
import queue
import signal
import sys
import threading

sys.dont_write_bytecode = True

from full_real_scheduler import Patient, base, fixture, runner, until  # noqa: E402


class Importers(Patient):
    def do_GET(self):
        if self.path == "/api/v2/runners/importers" and self.server.block.is_set():
            self.server.block.clear()
            self.server.started.set()
            assert self.server.resume.wait(20)
        super().do_GET()


def check(working):
    with fixture(claim_work=working) as hub:
        hub.RequestHandlerClass = Importers
        hub.pushes = queue.Queue()
        hub.block, hub.started, hub.resume = threading.Event(), threading.Event(), threading.Event()
        install = hub.root / "install"
        (install / "clients").mkdir(parents=True)
        (install / "clients/hubmcp.py").touch()
        python = install / "python"
        python.write_text("""#!/usr/bin/python3 -B
import os, signal, sys
from pathlib import Path
assert sys.argv[1:4] == ["-m", "runner_support", "--config"]
assert sys.argv[-1] == "importers" and "TICO_SIDE_JOBS" not in os.environ

def stop(*args):
    Path("stopped").touch()
    raise SystemExit

signal.signal(signal.SIGTERM, stop)
Path("running").touch()
signal.pause()
""")
        python.chmod(0o700)
        reads, config = [], []
        original = hub.answer

        def answer(path, body, token, key):
            if path == "runners/importers":
                assert token == base.RUNNER_TOKEN
                reads.append(path)
                return 200, dict(importers=[dict(source="zoom")] if hub.assigned else [])
            if path == "config":
                config.append(path)
            return original(path, body, token, key)

        hub.assigned = False
        hub.answer = answer
        try:
            with runner(hub, TICO_SIDE_JOBS="1", TICO_SIDE_JOBS_POLL="60", TICO_ROOT=str(install),
                        TICO_RUNNER_PYTHON=str(python)) as process:
                def wait(done):
                    until(hub, done, seconds=16, process=process)

                wait(lambda: hub.streaming.is_set() and hub.offered and reads)
                assert "relay_hints_v1" in hub.offered and not (install / "running").exists()
                hub.assigned = True
                hub.pushes.put(dict(kind="importers"))
                wait(lambda: (install / "running").exists())
                if working:
                    # Return once with the old assignment. The newer hint,
                    # sent while the HTTP request waits, must cause a reread.
                    hub.block.set()
                    hub.pushes.put(dict(kind="importers"))
                    wait(hub.started.is_set)
                    before, prior = len(reads), len(config)
                    hub.pushes.put(dict(kind="importers"))
                    hub.pushes.put(dict(kind="config"))
                    wait(lambda: len(config) > prior)
                    hub.resume.set()
                    wait(lambda: len(reads) >= before + 2)
                hub.assigned = False
                hub.pushes.put(dict(kind="importers"))
                wait(lambda: (install / "stopped").exists())
                process.send_signal(signal.SIGTERM)
                assert process.wait(30) == 0
        finally:
            hub.resume.set()
            hub.pushes.put(None)


if __name__ == "__main__":
    check(True)
    check(False)
    print("Importer hints wake a real helper with or without claims and survive a pending HTTP read")
