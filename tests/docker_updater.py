#!/usr/bin/python3 -B
"""A runner in a container and the updater beside it: python3 tests/docker_updater.py RUNNER

The updater is simulated and answers as Tico's docker/updater.py does. An image
is only the release that TICO_VERSION names. Nothing here talks to Docker. The
runner looks at the updater every 30 seconds, so the long case takes minutes."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True
OLD, NEW = "0.7.1", "0.7.2"
SECRET = "synthetic-updater-token"


def peer(root):
    """One Claude process, whose first turn lasts until the case lets it end."""
    flags = sys.argv[1:]
    session = flags[flags.index("--resume" if "--resume" in flags else "--session-id") + 1]

    def send(**fields):
        print(json.dumps(fields), flush=True)

    for line in sys.stdin:
        frame = json.loads(line)
        if frame["type"] == "control_request":
            send(type="control_response", response=dict(subtype="success", request_id=frame["request_id"], response={}))
        if frame["type"] != "user":
            continue
        send(type="system", subtype="init", session_id=session)
        send(type="user", uuid=frame.get("uuid"), message=frame["message"], isReplay=True, session_id=session)
        (root / "working").touch()
        while not (root / "finish").exists():
            time.sleep(.05)
        send(type="assistant", message=dict(id="m", model="claude-opus-5-6", content=[dict(type="text", text="done")]))
        send(type="result", subtype="success", stop_reason="end_turn", result="done",
             usage=dict(input_tokens=2, output_tokens=1))


command = Path(sys.argv[0])
if command.name == "claude":
    home = command.resolve().parent.parent
    if "HUB_TOKEN" in os.environ and sys.argv[1:] != ["--version"]:
        peer(home)
        raise SystemExit(0)
    probe = home / "probe.py"
    exec(compile(probe.read_bytes(), str(probe), "exec"))
    raise SystemExit(0)

import full_providers_login as live  # noqa: E402


class Updater(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        server = self.server
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.headers.get("Authorization") != f"Bearer {SECRET}":
            status, answer = 401, dict(error="unauthorized")
        elif self.command == "GET" and self.path == "/status":
            status, answer = 200, server.status
        elif self.command == "POST" and self.path == "/update":
            server.asked.append(json.loads(raw))
            status, answer = server.code, {}
            if status == 202:
                server.status = dict(state="pulling", to=f"v{server.asked[-1]['version']}", message="")
        else:
            status, answer = 404, dict(error="not found")
        data = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET


class Box:
    """One container host: the hub, the state volume, the updater and the runner that runs now."""

    def __init__(self, hub):
        self.hub, self.process, self.sidecar, self.port = hub, None, None, 0
        self.status, self.code, self.claims = dict(state="idle", to="", message=""), 202, 0
        self.asked, self.token = [], hub.root / "updater-token"
        self.token.write_text(SECRET + "\n")
        self.hold = hub.state / "docker-update-hold.json"
        answer = hub.answer

        def with_release(path, body, token, key):
            if path == "runners/desired?kind=docker":
                return 200, dict(version=NEW, features=dict(runner_drain=True))
            if path.startswith("runners/me/events?") and "kind=docker" in path:
                return 404, {}
            if path == "jobs/claim":
                self.claims += 1
            return answer(path, body, token, key)

        hub.answer = with_release

    def up(self):
        self.sidecar = ThreadingHTTPServer(("127.0.0.1", self.port), Updater)
        self.port = self.sidecar.server_port
        self.sidecar.status, self.sidecar.code, self.sidecar.asked = self.status, self.code, self.asked
        threading.Thread(target=self.sidecar.serve_forever, kwargs=dict(poll_interval=.05), daemon=True).start()

    def down(self):
        if self.sidecar:
            self.sidecar.shutdown()
            self.sidecar.server_close()
            self.sidecar = None

    def start(self, image, **more):
        self.hub.beats.clear()
        self.hub.offered = None
        env = dict(HOME=str(self.hub.root), PATH=f"{self.hub.root}/bin:/usr/bin:/bin", USER="tester", LOGNAME="tester",
                   LANG="C.UTF-8", TICO_RUNNER_KIND="docker", TICO_VERSION=image,
                   TICO_UPDATER_URL=f"http://127.0.0.1:{self.port}/", TICO_UPDATER_TOKEN_FILE=str(self.token))
        env.update(more)
        with (self.hub.root / "run.log").open("a") as log:
            self.process = subprocess.Popen([live.RUNNER, "--config", self.hub.config, "run"], cwd=self.hub.root,
                                            env=env, stdout=log, stderr=log)

    def stop(self):
        self.process.send_signal(signal.SIGTERM)
        assert self.process.wait(30) == 0, self.log()

    def log(self):
        return (self.hub.root / "run.log").read_text()[-3000:]

    def beat(self):
        with self.hub.guard:
            return json.loads(self.hub.beats[-1]) if self.hub.beats else {}

    def until(self, check, what, seconds=60):
        end = time.monotonic() + seconds
        while not check():
            assert self.process.poll() is None, (what, self.process.returncode, self.log())
            assert time.monotonic() < end, (what, self.beat().get("update"), self.asked, self.log())
            time.sleep(.05)

    def says(self, state, error="", seconds=60):
        def said():
            update = self.beat().get("update", {})
            return update.get("state") == state and error in update["error"] and (error or not update["error"])
        self.until(said, f"the hub hears {state} {error}", seconds)
        return self.beat()

    def quiet(self, seconds=8):
        """No claim, once one that was on its way had time to end."""
        time.sleep(3)
        before = self.claims
        time.sleep(seconds)
        assert self.claims == before, "a claim was sent although an update is due"


@contextmanager
def box(**registration):
    with live.fixture(**registration) as hub:
        this = Box(hub)
        executable = hub.root / "bin/claude"
        executable.rename(hub.root / "probe.py")
        shutil.copyfile(__file__, executable)
        executable.chmod(0o700)
        try:
            yield this
        finally:
            if this.process and this.process.poll() is None:
                this.process.kill()
                this.process.wait()
            this.down()
            # What a container offers is not this driver's subject.
            live.OFFERED = hub.offered or []


def turn(this, name):
    row = live.attempt(name, "claude-code")
    this.hub.grants[row["token"]] = dict(credentials=[], subscriptions=[
        live.plan("claude", "synthetic-plan-token", env="CLAUDE_CODE_OAUTH_TOKEN")])
    with this.hub.guard:
        this.hub.turns.append(row)


def replaced():
    """Work goes on without an updater. With one, the turn ends first, the image
    changes once, and no work is taken until the updater says how that ended."""
    with box() as this:
        this.up()
        this.down()  # its port is known, and nothing listens there
        this.start(OLD)
        beat = this.says("failed", "the updater did not answer")
        assert beat["release"] == OLD and beat["kind"] == "docker" and beat["update"]["target"] == NEW, beat
        turn(this, "m1")
        this.until((this.hub.root / "working").exists, "a turn starts while the updater is away")

        this.up()
        this.says("waiting")
        this.quiet()
        assert not this.asked and "m1" not in this.hub.completions, "the update waits for the running turn"
        (this.hub.root / "finish").touch()
        this.until(lambda: this.asked, "the updater is asked")
        assert this.hub.completions["m1"]["outcome"] == "completed", this.hub.completions
        this.says("updating")
        turn(this, "m2")

        this.sidecar.status = dict(state="restarting", to=f"v{NEW}", message="starting the new image")
        this.says("updating", "starting the new image")
        assert json.loads(this.hold.read_text()) == dict(to=f"v{NEW}")
        assert this.asked == [dict(version=NEW)], this.asked
        this.stop()

        # The new image starts while the updater is away. Nothing is behind now.
        this.down()
        this.start(NEW)
        beat = this.says("updating", f"changing containers for v{NEW} and does not answer")
        assert beat["release"] == NEW, beat
        this.quiet()
        # An answer about another update settles nothing.
        this.status = dict(state="healthy", to=f"v{OLD}", message="")
        this.up()
        this.says("updating", "has not said how that ended (it says healthy)")
        assert this.hold.exists() and len(this.hub.turns) == 1, "work was taken during a hold"
        this.sidecar.status = dict(state="healthy", to=f"v{NEW}", message="")
        this.says("idle")
        this.until(lambda: "m2" in this.hub.completions, "work goes on")
        assert not this.hold.exists() and len(this.asked) == 1
        this.stop()
        assert SECRET not in this.log() and not any(SECRET in beat for beat in this.hub.beats)


def answers():
    """What the hub hears, by what the updater or the operator says."""
    def case(state, error, status=None, code=202, asked=0, token=SECRET, registration=None, **env):
        with box(**(registration or {})) as this:
            this.status, this.code = status or this.status, code
            this.token.write_text(token)
            this.up()
            this.start(OLD, **env)
            this.says(state, error)
            assert len(this.asked) == asked and all(row == dict(version=NEW) for row in this.asked), this.asked
            if state == "failed" and asked:
                saved = json.loads((this.hub.state / "update-status.json").read_text())
                assert saved["state"] == "failed" and saved["target"] == NEW and error in saved["error"], saved
            if state != "updating":
                (this.hub.root / "finish").touch()
                turn(this, "m1")
                this.until(lambda: "m1" in this.hub.completions, "the runner goes on working")
            this.stop()

    to = f"v{NEW}"
    case("failed", "the updater answered 401", token="another")
    case("failed", "could not start the update: the updater answered 500", code=500, asked=1)
    case("updating", "", code=409, asked=1)
    case("rolled_back", "it was not healthy", dict(state="rolled_back", to=to, message="it was not healthy"))
    case("failed", f"updated to {NEW}, but this runner still reports {OLD}", dict(state="healthy", to=to, message=""))
    full = dict(state="failed", to=to, message="write: no space left on device")
    case("failed", "docker image prune -a", dict(full, disk_free=2**60))
    case("updating", "", dict(full, disk_free=1), asked=1)
    case("updating", "docker compose up did not finish",
         dict(state="uncertain", to=to, message="Not settled: docker compose up did not finish"))
    case("pinned", f"pinned to this release; the server runs {NEW}", registration=dict(pinned=True))
    case("pinned", f"pinned to this release; the server runs {NEW}", TICO_RUNNER_PINNED="1")
    # The container's own opt-out of replacing its program does not concern the updater.
    case("updating", "", asked=1, registration=dict(self_update=False))
    case("blocked", "docker compose pull", TICO_UPDATER_URL="", TICO_RUNNER_COMPOSE="1")
    case("blocked", f"/v{NEW}/install.sh", TICO_UPDATER_URL="")


def broken_hold():
    """A saved hold that cannot be read keeps this runner from work until a person removes it."""
    with box() as this:
        this.hub.state.mkdir(mode=0o700, exist_ok=True)
        this.hold.write_text("{not json")
        this.up()
        turn(this, "m1")
        (this.hub.root / "finish").touch()
        this.start(NEW)
        this.says("updating", "the saved Docker update hold cannot be read")
        this.quiet()
        assert this.hub.turns and not this.asked
        this.hold.unlink()
        this.says("idle")
        this.until(lambda: "m1" in this.hub.completions, "work goes on")
        this.stop()


if __name__ == "__main__":
    for run in (answers, broken_hold, replaced):
        run()
        print("PASS", run.__name__, flush=True)
