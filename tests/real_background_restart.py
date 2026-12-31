"""Blood only, after parity-hub setup on Tico Cloud.

    python3 -B tests/real_background_restart.py "$RUNNER_TEMP/blood-runner"
"""
import contextlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
import real_hub
from real_hub_server import eventually
from real_jobs import WAITING_CLAUDE


@contextlib.contextmanager
def hold_completion(hub):
    """Relay only this fixture's runner traffic. The test observes the hub directly."""
    held = threading.Event()
    restarted = threading.Event()
    replayed = threading.Event()
    wake_done = threading.Event()
    original = []

    class Relay(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def forward(self):
            headers = dict(self.headers)
            headers["Connection"] = "close"
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            path = urlsplit(self.path).path
            before_kill = not restarted.is_set()
            with contextlib.closing(HTTPConnection("127.0.0.1", hub.port, timeout=120)) as upstream:
                upstream.request(self.command, self.path, body, headers)
                with upstream.getresponse() as response:
                    complete = "/attempts/" in path and path.endswith("/complete") and 200 <= response.status < 300
                    if complete and before_kill:
                        # No response bytes reach the first runner, even on a retry.
                        response.read()
                        original.append(path)
                        held.set()
                        restarted.wait(120)
                        return
                    self.send_response_only(response.status)
                    for name, value in response.getheaders():
                        if name.lower() not in ("connection", "transfer-encoding", "keep-alive"):
                            self.send_header(name, value)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    # read1 also forwards the hub's event stream as it arrives.
                    while chunk := response.read1(65536):
                        self.wfile.write(chunk)
                    if complete:
                        (replayed if path in original else wake_done).set()

        def do_GET(self):
            try:
                self.forward()
            except (BrokenPipeError, ConnectionResetError, ConnectionRefusedError):
                pass  # Both the hub and runner restart during this case.

        do_POST = do_PUT = do_PATCH = do_DELETE = do_GET

    with ThreadingHTTPServer(("127.0.0.1", 0), Relay) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", held, restarted, replayed, wake_done
        finally:
            restarted.set()
            server.shutdown()


def shell_identity(root):
    pid = int((root / "pid-two").read_text())
    # Fields 3 and 22 follow the parenthesized command name.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    assert fields[0] not in ("Z", "X"), "background shell exited"
    return pid, int(fields[19])


def restart_after_commit(company):
    hub = company.hub
    computer = company.computer("outlive")
    root = computer.root
    claude = computer.bin / "claude"
    claude.write_text(WAITING_CLAUDE.format(python=sys.executable, root=str(root)))
    claude.chmod(0o755)
    computer.env["ANTHROPIC_API_KEY"] = "fixture-anthropic-key"
    providers = hub.call("GET", "providers")
    hub.call("PUT", "providers", dict(enabled=["openai", "anthropic"], runtime="", model="",
                                      expected_revision=providers.get("revision", 0)))
    with hold_completion(hub) as (url, held, restarted, replayed, wake_done):
        computer.url = url
        computer.enrol()
        computer.start()
        bot = computer.bot("outlive", **real_hub.CLAUDE)
        hub.stop()
        with contextlib.closing(sqlite3.connect(hub.data / "hub.sqlite")) as store, store:
            changed = store.execute("UPDATE bot_settings SET extra=json_set(extra,'$.background_wait_s',3) "
                                    "WHERE bot_id=(SELECT id FROM bots WHERE slug='outlive')")
            assert changed.rowcount == 1
        hub.start()
        release = root / "release-two"
        try:
            message = bot.say("acme-claude leave two")
            assert held.wait(90), "no successful completion to withhold"
            run, = real_hub.answered(hub, message, 30)
            assert run["state"] in real_hub.GOOD and run["final_text"] == "done two"
            real_hub.in_order(hub, run)
            shell = shell_identity(root)
            computer.kill()
            restarted.set()
            computer.start()
            assert replayed.wait(90), "the committed attempt was not replayed"
            assert shell_identity(root) == shell
            release.touch()
            assert wake_done.wait(120), "the background wake did not complete"
            reports = hub.rows("SELECT 1 FROM events WHERE action='attempt.background-done' AND target=?", run["id"])
            assert len(reports) == 1
            prompts = [json.loads(line) for line in (root / "prompts").read_text().splitlines()]
            wake, = [row["given"] for row in prompts if "have ended" in row["given"]]
            assert "Acme checks two" in wake and "output withheld" in wake
            token, = [row["token"] for row in prompts if row["name"] == "two"]
            output = (root / "tasks/two.output").read_text()
            assert token and "two checks failed, token " + token in output, "the original shell did not finish"
            assert "two checks failed" not in wake and all(not row["token"] or row["token"] not in wake for row in prompts)
            eventually(lambda: not Path(f"/proc/{shell[0]}").exists(), 20, "background shell was not reaped")
        finally:
            release.touch()
            restarted.set()
            company.close_computers()


if __name__ == "__main__":
    required = dict(RUNNER_ENVIRONMENT="self-hosted", RUNNER_OS="Linux", RUNNER_ARCH="X64",
                    GITHUB_EVENT_NAME="workflow_dispatch",
                    GITHUB_WORKFLOW_REF="ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main")
    if (not __debug__ or any(os.environ.get(key) != value for key, value in required.items())
            or not os.environ.get("RUNNER_TEMP") or sys.argv[1:] != [str(Path(os.environ["RUNNER_TEMP"]) / "blood-runner")]):
        raise SystemExit("requires the parity-hub Blood binary on Tico Cloud")
    real_hub.CASES[:] = [restart_after_commit]
    real_hub.main()
