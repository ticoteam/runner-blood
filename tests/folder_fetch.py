#!/usr/bin/env python3
"""When a turn waits for a fetch of its bot's folder, and when it does not.

One real-mode runner takes one turn after another from a synthetic hub. The bot's
remote is a local repository behind a gate. While the gate is shut a fetch begins and
does not end, so a turn that starts then has waited for none."""
import json
import os
from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True


def send(**fields):
    print(json.dumps(fields), flush=True)


def pi():
    """A provider that writes down when its prompt came and what the bot could read then."""
    for line in sys.stdin:
        frame = json.loads(line)
        if frame["type"] == "abort":
            return send(type="agent_settled", aborted=True)
        send(type="response", id=frame["id"], success=True, command=frame["type"])
        if frame["type"] != "prompt":
            continue
        with (Path(sys.argv[0]).resolve().parent.parent / "journal").open("a") as log:
            log.write(json.dumps(dict(at=time.time(), cwd=os.getcwd(), files=sorted(os.listdir("knowledge")))) + "\n")
        send(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": "done"})
        send(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": "done"}],
                                          "usage": {"input": 10, "output": 4, "totalTokens": 14}})
        send(type="agent_settled")


if Path(sys.argv[0]).name == "pi":
    print("0.80.1") if sys.argv[1:] == ["--version"] else pi()
    raise SystemExit

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402

RUNNER = Path(sys.argv[1]).resolve()
TOKEN = "synthetic-runner-token"
# The rule's five minutes, made short enough to sit through.
SPAN = 30
CONFIG = dict(runtime="pi", harness="pi")
GATE = """#!/bin/sh
echo begun >> '{root}/begun'
while [ -e '{root}/shut' ]; do sleep 0.05; done
sleep 0.3
if [ -e '{root}/broken' ]; then echo ended >> '{root}/ended'; exit 1; fi
git-upload-pack "$@"
code=$?
echo ended >> '{root}/ended'
exit $code
"""


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        path = self.path.removeprefix("/api/v2/")
        try:
            if path.startswith("runners/me/events"):
                return self.stream()
            with self.server.guard:
                status, answer = self.server.answer(path, body)
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_POST = do_GET

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        sent = len(self.server.told)
        self.wfile.write(b'event: ready\ndata: {"seq":1}\n\n')
        while not self.server.closing:
            while sent < len(self.server.told):
                sent += 1
                self.wfile.write(f"event: runner\nid: {sent + 1}\ndata: {json.dumps(self.server.told[sent - 1])}\n\n".encode())
            self.wfile.write(b": still here\n\n")
            self.wfile.flush()
            time.sleep(.1)


class Hub(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), API)
        self.guard, self.closing = threading.Lock(), False
        self.turns, self.told, self.claimed, self.completions = [], [], {}, {}
        self.offered, self.generation = None, 1

    def answer(self, path, body):
        if path == "runner-credential-migration":
            return 200, dict(bots=[])
        if path == "runners/assignments":
            return 200, [dict(bot="ops", runner_id="live-1", generation=self.generation, config=CONFIG)]
        if path == "runners/eligible":
            return 200, []
        if path == "config":
            return 200, {}
        if path == "github/token":
            # The company gives none, so the folder's own remote is used as it is.
            return 200, dict(configured=False)
        if path == "runners/heartbeat":
            self.offered = body["capabilities"]
            return 200, dict(turns_at_once=2)
        if path == "jobs/claim":
            if self.offered is None or not self.turns or "ops" in body["busy_bots"]:
                return 200, dict(attempt=None)
            turn = self.turns.pop(0)
            self.claimed[turn["id"]] = time.time()
            return 200, dict(attempt=turn)
        if not path.startswith("attempts/"):
            return 404, {}
        _, attempt, action = path.split("/", 2)
        if action == "events":
            return 200, dict(ack_seq=body["events"][-1]["seq"])
        if action == "complete":
            self.completions[attempt] = body
        return 200, dict(skills=[]) if action == "skills" else {}


class World:
    def __init__(self, root):
        self.root, self.count = root, 0
        self.main, self.elsewhere = root / "work/bot-ops", root / "elsewhere"
        for name in ("bin", "work", "elsewhere/knowledge", "registration"):
            (root / name).mkdir(parents=True)
        shutil.copy(__file__, root / "bin/pi")
        (root / "bin/pi").chmod(0o700)
        self.env = dict(HOME=str(root), PATH=f"{root}/bin:/usr/bin:/bin", USER="tester", LOGNAME="tester", TICO_FIXTURE_GITHUB="http://127.0.0.1:9", LANG="C.UTF-8",
                        GIT_CONFIG_NOSYSTEM="1")
        (self.elsewhere / "AGENTS.md").write_text("# Ops\n")
        (self.elsewhere / "knowledge/plan.md").write_text("The plan\n")
        self.git("init", "-q", "-b", "main")
        self.commit("Start")
        self.git("init", "-q", "--bare", "-b", "main", root / "remote.git")
        self.git("remote", "add", "origin", root / "remote.git")
        self.git("push", "-q", "-u", "origin", "main")
        self.git("clone", "-q", root / "remote.git", self.main)
        (root / "gate").write_text(GATE.format(root=root))
        (root / "gate").chmod(0o700)
        self.git("config", "remote.origin.uploadpack", root / "gate", cwd=self.main)
        self.hub = Hub()
        threading.Thread(target=self.hub.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()
        self.config = root / "registration/runner.json"
        self.config.parent.chmod(0o700)
        self.config.write_text(json.dumps(dict(
            runner_id="live-1", token=TOKEN, url=f"http://127.0.0.1:{self.hub.server_port}", projects_dir=str(root / "work"),
            claim_work=True, browser=False, clean_caches=False, chat_fetch_ms=SPAN * 1000)))
        self.config.chmod(0o600)
        self.log = root / "run.log"
        with self.log.open("w") as log:
            self.process = subprocess.Popen([RUNNER, "--config", self.config, "run"], cwd=root, env=self.env, stdout=log, stderr=log)

    def git(self, *words, cwd=None):
        return subprocess.run(["/usr/bin/git", "-c", "user.name=Ana", "-c", "user.email=ana@acme.example", *map(str, words)],
                              cwd=cwd or self.elsewhere, env=self.env, check=True, capture_output=True, text=True,
                              timeout=30).stdout.strip()

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def push(self, name):
        """Another computer pushes a file. The answer is its commit."""
        # The runner has committed Tico's section of AGENTS.md and pushed it.
        self.git("pull", "-q", "--ff-only", "origin", "main")
        (self.elsewhere / "knowledge" / name).write_text(name + "\n")
        self.commit("Add " + name)
        self.git("push", "-q", "origin", "main")
        return self.git("rev-parse", "HEAD")

    def tell(self, **hint):
        with self.hub.guard:
            self.hub.told.append(hint)

    def until(self, check, seconds, what):
        end = time.monotonic() + seconds
        while not (found := check()):
            seen = (what, self.log.read_text()[-2000:], self.lines("begun"), self.lines("ended"), sorted(self.hub.completions))
            assert self.process.poll() is None, (self.process.returncode, seen)
            assert time.monotonic() < end, seen
            time.sleep(.02)
        return found

    def lines(self, name):
        path = self.root / name
        return len(path.read_text().splitlines()) if path.exists() else 0

    def starts(self):
        path = self.root / "journal"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def gate(self, shut):
        (self.root / "shut").touch() if shut else (self.root / "shut").unlink(missing_ok=True)

    def quiet(self):
        """Every fetch that began is over, and the runner has heard of it."""
        self.gate(False)
        self.until(lambda: self.lines("begun") == self.lines("ended"), 30, "a fetch goes on")
        time.sleep(1)

    def give(self, actor="human:ana", **more):
        self.count += 1
        name = f"a{self.count}"
        turn = dict(dict(id=name, bot="ops", token=f"{name}-attempt-token", lease_seconds=120, generation=self.hub.generation,
                         lane="main", config=CONFIG, message=dict(body="hello", conversation_id="c1", from_actor=actor)), **more)
        with self.hub.guard:
            self.hub.turns.append(turn)
        self.tell(kind="work", bots=["ops"])
        return name

    def ended(self, name):
        self.until(lambda: name in self.hub.completions, 30, "the turn's result")
        assert self.hub.completions[name]["outcome"] == "completed", self.hub.completions[name]

    def at_once(self, what, **turn):
        """The turn starts and ends while no fetch can end."""
        self.gate(True)
        before = len(self.starts())
        name = self.give(**turn)
        self.until(lambda: len(self.starts()) > before, 20, what + ": it waited for a fetch")
        self.ended(name)
        row = self.starts()[-1]
        print(f"ok {what}: {row['at'] - self.hub.claimed[name]:.3f} s from the claim to the prompt, with no fetch", flush=True)
        return row

    def waits(self, what, **turn):
        """The turn starts only once a fetch that began after it was given has ended."""
        self.gate(True)
        before, fetches = len(self.starts()), self.lines("begun")
        name = self.give(**turn)
        self.until(lambda: self.lines("begun") > fetches, 20, what + ": it never fetched")
        time.sleep(1.5)
        assert len(self.starts()) == before, what + ": it did not wait for its fetch"
        self.gate(False)
        self.until(lambda: len(self.starts()) > before, 30, what + ": it never started")
        self.ended(name)
        self.quiet()
        print("ok", what, flush=True)
        return self.starts()[-1]


def rule(world):
    ref = lambda name: world.git("rev-parse", name, cwd=world.main)
    world.until(lambda: world.hub.offered, 30, "the first heartbeat")
    assert "push_hints_v1" in world.hub.offered

    world.waits("the first chat after a start fetches first")
    assert world.lines("begun") == 1, "one fetch is enough, and none follows a turn that fetched"

    # The second starts on that, and the fetch beside it changes nothing the turn can see.
    old, new = ref("HEAD"), world.push("one.md")
    row = world.at_once("a second chat soon after")
    assert row["files"] == ["plan.md"], row
    world.until(lambda: world.lines("begun") == 2, 20, "no fetch followed beside the model")
    world.quiet()
    assert ref("refs/tico/fetched/origin/main") == new and ref("refs/remotes/origin/main") == old == ref("HEAD")
    assert not (world.main / ".git/FETCH_HEAD").exists() or new not in (world.main / ".git/FETCH_HEAD").read_text()
    assert world.at_once("the next chat has what it brought")["files"] == ["one.md", "plan.md"]
    assert ref("HEAD") == new
    world.quiet()

    # Unsaved work: nothing is fetched, before the turn or beside it.
    (world.main / "knowledge/plan.md").write_text("Half a sentence\n")
    fetches = world.lines("begun")
    world.at_once("a chat over unsaved work")
    time.sleep(1.5)
    assert world.lines("begun") == fetches and (world.main / "knowledge/plan.md").read_text() == "Half a sentence\n"
    world.git("checkout", "-q", "--", "knowledge/plan.md", cwd=world.main)

    # A task never starts on an old branch. Its one fetch is for the bot's folder and its worktree together.
    world.push("two.md")
    fetches = world.lines("begun")
    row = world.waits("a task soon after fetches first", lane="task:t-1", task=dict(id="t-1"))
    assert "two.md" in row["files"] and row["cwd"].endswith("/sessions/bot-ops/t-1"), row
    assert world.lines("begun") == fetches + 1, "a task's turn fetched one repository twice"
    world.push("three.md")
    assert "three.md" in world.waits("a turn no person waits for fetches first", actor="bot:planner")["files"]

    # The hub tells of a push: a chat before the next fetch ends fetches itself, and one after it need not.
    world.push("four.md")
    world.gate(True)
    fetches = world.lines("begun")
    world.tell(kind="pushed", bots=["other", "ops"])
    world.until(lambda: world.lines("begun") == fetches + 1, 20, "the push was not fetched at once")
    assert "four.md" in world.waits("a chat right after a push fetches first")["files"]
    world.push("five.md")
    world.tell(kind="pushed", bots=["ops"])
    world.until(lambda: world.lines("begun") == fetches + 3, 20, "the push was not fetched at once")
    world.quiet()
    assert "five.md" in world.at_once("a chat after the push was fetched")["files"]
    world.quiet()

    # The fetch beside a turn fails, so the next chat makes its own.
    (world.root / "broken").touch()
    world.at_once("a chat whose own fetch will fail")
    world.quiet()
    (world.root / "broken").unlink()
    assert "fetches before it starts" in world.log.read_text()
    world.waits("a chat after a failed fetch fetches first")

    # The bot went to another computer and came back.
    world.hub.generation = 2
    world.waits("a chat after a new placement fetches first")
    world.at_once("a chat soon after that one")
    world.quiet()

    time.sleep(SPAN + 1)
    world.push("six.md")
    assert "six.md" in world.waits("a chat after the interval fetches first")["files"]

    # The remote's branch is replaced. Nobody starts on a branch that is no longer there.
    world.git("reset", "-q", "--hard", "HEAD~1")
    (world.elsewhere / "knowledge/seven.md").write_text("seven\n")
    world.commit("Replace the last one")
    world.git("push", "-q", "--force", "origin", "main")
    world.at_once("a chat before the runner knows of the new branch")
    world.quiet()
    world.waits("a chat after the branch was rewritten fetches first")


def main():
    with tempfile.TemporaryDirectory(prefix="folder-fetch-", dir=os.environ.get("RUNNER_TEMP")) as scratch:
        world = World(Path(scratch).resolve())
        try:
            rule(world)
            # A fetch that cannot end does not hold up a stop.
            world.at_once("a last chat")
            world.process.send_signal(signal.SIGTERM)
            assert world.process.wait(30) == 0, world.log.read_text()[-2000:]
        finally:
            world.gate(False)
            if world.process.poll() is None:
                world.process.kill()
            world.process.wait()
            world.hub.closing = True
            world.hub.shutdown()
            world.hub.server_close()
    print("PASS folder fetch")


main()
