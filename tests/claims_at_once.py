#!/usr/bin/python3 -B
"""How a real runner asks for the turns that wait at its hub: two requests at once, and no turn lost for it.

The hub speaks plain HTTP on this computer and the provider is a copy of this file. Everything is made up."""
from pathlib import Path
import sys
import time

NAME = Path(sys.argv[0]).name


def provider():
    """Answers its prompt once the case lets it."""
    import json
    place = Path(sys.argv[0]).resolve().parent.parent

    def send(**fields):
        print(json.dumps(fields), flush=True)

    for line in sys.stdin:
        frame = json.loads(line)
        if frame["type"] == "abort":
            send(type="agent_settled", aborted=True)
            return
        send(type="response", id=frame["id"], success=True, command=frame["type"])
        if frame["type"] != "prompt":
            continue
        with (place / "prompts").open("a") as log:
            log.write(Path.cwd().name + "\n")
        while not (place / "go").exists():
            time.sleep(.02)
        send(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": "done"})
        send(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": "done"}],
                                          "usage": {"input": 1, "output": 1, "totalTokens": 2}})
        send(type="agent_settled")


if NAME == "pi":
    if sys.argv[1:] == ["--version"]:
        print("0.80.1")
    else:
        provider()
    raise SystemExit

from contextlib import contextmanager  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402

RUNNER = Path(sys.argv[1]).resolve()
BOTS = [f"bot{n}" for n in range(12)]
DELAY = .3


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        answer = self.server.answer(self.path.removeprefix("/api/v2/"), body, self.headers.get("Idempotency-Key"))
        if answer is None:  # the answer is lost on its way
            self.close_connection = True
            return
        status, reply = answer
        data = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET


class Hub(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, turns, loses=()):
        super().__init__(("127.0.0.1", 0), API)
        self.guard = threading.Lock()
        self.waiting, self.loses = [f"t{n}" for n in range(turns)], set(loses)
        self.given, self.claims, self.completions = {}, [], []
        self.open = self.most_open = self.most_held = 0

    def handle_error(self, request, address):
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, address)

    def claim(self, body, key):
        with self.guard:
            self.open += 1
            self.most_open = max(self.most_open, self.open)
            self.most_held = max(self.most_held, self.open + len(self.given) - len(self.completions))
            self.claims.append((key, json.dumps(body, sort_keys=True)))
        time.sleep(DELAY)
        with self.guard:
            self.open -= 1
            again = key in self.given
            if not again and self.waiting:
                self.given[key] = self.waiting.pop(0)
            turn = self.given.get(key)
            if turn in self.loses and not again:
                return None
            if turn is None:
                return 200, dict(attempt=None)
            return 200, dict(attempt=dict(
                id=turn, bot=BOTS[int(turn[1:])], token="synthetic-" + turn, lease_seconds=120,
                config=dict(runtime="pi", harness="pi"), message=dict(body="hello", conversation_id=turn)))

    def answer(self, path, body, key):
        if path == "jobs/claim":
            return self.claim(body, key)
        if path == "runners/assignments":
            return 200, [dict(bot=bot, runner_id="live-1", config=dict(runtime="pi", harness="pi")) for bot in BOTS]
        if path == "runners/eligible":
            return 200, []
        if path == "runner-logins":
            return 200, dict(logins=[])
        if path == "runner-credential-imports":
            return 200, dict(imports=[])
        if path.startswith("runner-browser-commands?"):
            time.sleep(3)
            return 200, dict(commands=[])
        if path.startswith("credential-runtime"):
            return 200, dict(credentials=[])
        if path in ("config", "runners/heartbeat", "runner-claude-logins", "runner-credential-grants"):
            return 200, {}
        if path.startswith("attempts/"):
            _, attempt, action = path.split("/", 2)
            if action == "events":
                return 200, dict(ack_seq=body["events"][-1]["seq"])
            if action == "complete":
                with self.guard:
                    self.completions.append((attempt, body["outcome"]))
            return 200, dict(skills=[]) if action == "skills" else {}
        return 404, {}


@contextmanager
def running(hub, capacity):
    with tempfile.TemporaryDirectory(prefix="runner-claims-") as scratch:
        root = Path(scratch).resolve()
        (root / "bin").mkdir()
        for bot in BOTS:
            (root / "work" / f"bot-{bot}").mkdir(parents=True)
            (root / "work" / f"bot-{bot}" / "AGENTS.md").write_text("# Made up\n")
        shutil.copy(__file__, root / "bin/pi")
        (root / "bin/pi").chmod(0o700)
        config = root / ".config/tico/runner.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps(dict(url=f"http://127.0.0.1:{hub.server_port}", token="synthetic-runner", runner_id="live-1",
                                          projects_dir=str(root / "work"), claim_work=True, capacity=capacity)))
        config.chmod(0o600)
        threading.Thread(target=hub.serve_forever, kwargs=dict(poll_interval=.05), daemon=True).start()
        output = root / "run.log"
        env = dict(HOME=str(root), PATH=f"{root}/bin:/usr/bin:/bin", USER="tester", LOGNAME="tester", LANG="C.UTF-8")
        with output.open("w") as log:
            process = subprocess.Popen([RUNNER, "--config", config, "run"], cwd=root, env=env, stdout=log, stderr=log)

        def wait(check, seconds, what):
            end = time.monotonic() + seconds
            while not check():
                seen = (what, hub.most_open, hub.most_held, hub.given, hub.completions, hub.claims[-6:], output.read_text()[-2000:])
                assert process.poll() is None, (process.returncode, seen)
                assert time.monotonic() < end, seen
                time.sleep(.02)

        try:
            yield root, process, wait
        finally:
            (root / "go").touch()
            if process.poll() is None:
                process.kill()
            process.wait()
            hub.shutdown()
            hub.server_close()


def ran_once(root, hub, turns):
    prompts = (root / "prompts").read_text().split()
    assert sorted(prompts) == sorted(f"bot-{BOTS[n]}" for n in range(turns)), prompts
    assert sorted(hub.completions) == [(f"t{n}", "completed") for n in range(turns)], hub.completions


def lone():
    hub = Hub(1)
    with running(hub, 8) as (root, _, wait):
        (root / "go").touch()
        wait(lambda: hub.completions, 60, "the turn")
        time.sleep(3)
        assert hub.most_open == 1, hub.most_open
        ran_once(root, hub, 1)


def burst():
    hub = Hub(9)
    with running(hub, 5) as (root, _, wait):
        wait(lambda: len(hub.given) == 5, 60, "a full computer")
        time.sleep(1.5)
        # Both open requests may bring a turn, so neither may be one too many.
        assert (hub.most_open, hub.most_held, len(hub.given)) == (2, 5, 5), (hub.most_open, hub.most_held, hub.given)
        (root / "go").touch()
        wait(lambda: len(hub.completions) == 9, 60, "every turn")
        assert hub.most_held <= 5, hub.most_held
        ran_once(root, hub, 9)


def lost(stopping):
    """Two answers get lost, each with a turn. Both requests are sent again as they were, also by a runner that stops."""
    hub = Hub(4, loses=["t2", "t3"])
    with running(hub, 8) as (root, process, wait):
        if stopping:
            (root / "go").touch()  # so that only the lost requests can hold the stop up
            wait(lambda: hub.open == 2, 60, "two open requests")
            process.send_signal(signal.SIGTERM)
        wait(lambda: len(hub.claims) >= 6, 60, "the requests again")
        asked = {}
        for key, body in hub.claims:
            asked.setdefault(key, []).append(body)
        twice = [key for key, turn in hub.given.items() if turn in ("t2", "t3")]
        assert len(twice) == 2, hub.given
        for key in twice:
            assert len(asked[key]) == 2 and len(set(asked[key])) == 1, asked[key]
        (root / "go").touch()
        if stopping:
            assert process.wait(60) == 0, "the stop"
            assert len(hub.claims) == 6, "a runner that stops asks for nothing new"
        else:
            wait(lambda: len(hub.completions) == 4, 60, "every turn")
            ran_once(root, hub, 4)


def main():
    failed = []
    for name, case in (("a lone message", lone), ("a burst on a small computer", burst), ("two lost answers", lambda: lost(False)),
                       ("two lost answers while stopping", lambda: lost(True))):
        try:
            case()
            print("PASS", name, flush=True)
        except AssertionError as error:
            failed.append(name)
            print("FAIL", name, repr(error)[:6000], flush=True)
    assert not failed, failed


main()
