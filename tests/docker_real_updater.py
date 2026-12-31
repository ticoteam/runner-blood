#!/usr/bin/python3 -B
"""The runner against Tico's own docker/updater.py, with a stand-in for Docker:

    git -C TICO show 975f3542995bfadd5a729e461fe0a5568e2b037e:docker/updater.py > updater.py
    python3 tests/docker_real_updater.py RUNNER updater.py
    python3 tests/docker_real_updater.py --fixture updater.py    (without a runner)

The updater runs unchanged in a process of its own, in the runner mode of
runner.compose.yaml. The only `docker` on its PATH is this file, so no daemon,
registry or release is reached: images are names in a file, and to recreate the
container is to stop this runner and start it with the other image's
TICO_VERSION. Bundles and the updater's own replacement are off, by the settings
that Tico's docker/smoke.sh uses. The updater listens on port 8080 of every
address in its image, and here on a port of 127.0.0.1."""
from contextlib import contextmanager
import hashlib
from http.server import ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

sys.dont_write_bytecode = True
UPDATER_BLOB = "0e1e9bd210e7ef2afa854d4136f83a1cf37e2e32"
IMAGE = "acme.invalid/tico-runner"
OLD, NEW = "0.7.1", "0.7.2"


def write(path, value):
    part = path.with_name(f"{path.name}.{os.getpid()}")
    part.write_text(json.dumps(value))
    part.replace(path)


def docker():
    """What the updater asks of Docker in runner mode. Any other request fails and is noted."""
    folder, args = Path(os.environ["FAKE_DOCKER"]), sys.argv[1:]
    with (folder / "calls").open("a") as calls:
        calls.write(json.dumps(args) + "\n")
    if "--project-directory" in args:
        args = ["compose", *args[args.index("--project-directory") + 2:]]
    world, tag = json.loads((folder / "world").read_text()), os.environ.get("TICO_TAG", "")
    (name, image), = world.items()
    if args == ["compose", "config", "--format", "json"]:
        print(json.dumps(dict(services=dict(runner=dict(image=f"{IMAGE}:{tag}")))))
    elif args[:2] == ["compose", "ps"] and args[-1] == "runner":
        print(name)
    elif args == ["compose", "pull", "runner"]:
        if (folder / "full").exists():
            sys.exit("write /var/lib/docker/tmp: no space left on device")
    elif args[:2] == ["compose", "up"] and args[-1] == "runner":
        if image == tag and "--force-recreate" not in args:
            return
        write(folder / "swap", dict(tag=tag, pid=os.getpid()))
        while not (folder / "swapped").exists():
            time.sleep(.02)
        write(folder / "world", {f"c{int(name[1:]) + 1}": tag})
        (folder / "swap").unlink()
        (folder / "swapped").unlink()
    elif args[:3] == ["inspect", "--format", "{{.Image}} {{.Config.Image}}"]:
        print(f"sha256:{image} {IMAGE}:{image}")
    elif args[:3] == ["inspect", "--format", "{{.State.Health.Status}}"]:
        print("unhealthy" if (folder / "bad").exists() and image == f"v{NEW}" else "healthy")
    elif args[:2] == ["inspect", "--format"] and args[2].startswith("{{.Id}} {{.State.Status}} "):
        print(f"{name} running ")
    elif len(args) == 2 and args[0] == "inspect" and args[1].startswith(f"{IMAGE}:"):
        print(json.dumps([dict(Id=f"sha256:{args[1].rsplit(':', 1)[1]}")]))
    elif args[:1] in (["tag"], ["rmi"]) or args[:2] == ["image", "ls"]:
        pass
    else:
        with (folder / "strange").open("a") as strange:
            strange.write(json.dumps(args) + "\n")
        sys.exit(64)


def serve(source, port):
    """What the updater does as a program, but for its address and the memory limit of a container."""
    said, sys.stdout = sys.stdout, sys.stderr  # its own words go to the log
    spec = importlib.util.spec_from_file_location("tico_updater", source)
    updater = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(updater)
    server = ThreadingHTTPServer(("127.0.0.1", int(port)), updater.Handler)
    updater.load_status()
    updater.ensure_token()
    print(server.server_port, file=said, flush=True)
    server.serve_forever()


if Path(sys.argv[0]).name == "docker":
    docker()
    raise SystemExit(0)
if sys.argv[1:2] == ["--serve"]:
    serve(*sys.argv[2:])
    raise SystemExit(0)


class Companion:
    """The updater's process, its install folder and what its Docker holds."""

    def __init__(self, root, source, token):
        self.root, self.source, self.token = root / "companion", source, token
        self.process, self.port = None, 0
        for name in ("bin", "project", "docker"):
            (self.root / name).mkdir(parents=True)
        shutil.copyfile(__file__, self.root / "bin/docker")
        (self.root / "bin/docker").chmod(0o700)
        self.docker = self.root / "docker"
        write(self.docker / "world", dict(c1=f"v{OLD}"))

    def up(self):
        env = dict(PATH=str(self.root / "bin"), HOME=str(self.root), LANG="C.UTF-8", FAKE_DOCKER=str(self.docker),
                   TICO_UPDATER_MODE="runner", TICO_COMPOSE_FILE="runner.compose.yaml", TICO_IMAGE=IMAGE,
                   TICO_PROJECT_DIR=str(self.root / "project"), TICO_UPDATER_TOKEN_FILE=str(self.token),
                   TICO_UPDATER_BUNDLE="never", TICO_UPDATER_SELF="never", TICO_HEALTH_SECONDS="10",
                   TICO_UPDATER_POLL="0.05", TICO_RELEASES_URL="http://127.0.0.1:9", TICO_LATEST_URL="http://127.0.0.1:9")
        with (self.root / "log").open("a") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--serve", str(self.source), str(self.port)],
                cwd=self.root, env=env, stdout=subprocess.PIPE, stderr=log, text=True)
        self.port = int(self.process.stdout.readline())

    def down(self):
        """Ends the updater at once, and the Docker client that it was waiting for."""
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process.stdout.close()
            self.process = None
        if (self.docker / "swap").exists():
            try:
                os.kill(json.loads((self.docker / "swap").read_text())["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
            (self.docker / "swap").unlink()

    def swap(self, image, seconds=60):
        """Docker is about to replace the container by one of this image."""
        end = time.monotonic() + seconds
        while not (self.docker / "swap").exists():
            assert self.process.poll() is None and time.monotonic() < end, (image, self.call("/status"))
            time.sleep(.02)
        assert json.loads((self.docker / "swap").read_text())["tag"] == f"v{image}"

    def swapped(self):
        (self.docker / "swapped").touch()

    def call(self, path, body=None):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", json.dumps(body).encode() if body else None,
                                         {"Authorization": f"Bearer {self.token.read_text().strip()}"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as reply:
            return json.loads(reply.read())

    def check(self):
        strange = self.docker / "strange"
        assert not strange.exists(), strange.read_text()


@contextmanager
def companion(root, source, token):
    this = Companion(root, source, token)
    try:
        this.up()
        yield this
        this.check()
    finally:
        this.down()


def fixture(source):
    """The updater and its stand-in for Docker alone, by the requests a runner makes."""
    def settled(this, state, words=""):
        end = time.monotonic() + 20
        while (status := this.call("/status"))["state"] != state:
            assert time.monotonic() < end, status
            time.sleep(.05)
        assert status["to"] == f"v{NEW}" and words in status["message"], status
        return status

    def refused(this, body):
        try:
            this.call("/update", body)
        except urllib.error.HTTPError as error:
            error.close()
            return error.code

    with tempfile.TemporaryDirectory(prefix="docker-updater-") as scratch:
        for case in ("healthy", "unhealthy", "full", "cut"):
            root = Path(scratch).resolve() / case
            root.mkdir()
            with companion(root, source, root / "token") as this:
                assert this.call("/status")["state"] == "idle" and refused(this, dict(version="0.7.0")) == 409
                if case in ("unhealthy", "full"):
                    (this.docker / ("bad" if case == "unhealthy" else "full")).touch()
                assert this.call("/update", dict(version=NEW))["to"] == f"v{NEW}"
                if case == "full":
                    assert settled(this, "rolled_back", "Not enough disk space")["disk_free"] > 0
                    print("PASS fixture full", flush=True)
                    continue
                this.swap(NEW)
                settled(this, "restarting")
                assert refused(this, dict(version=NEW)) == 409
                if case == "cut":
                    this.down()
                    this.up()
                    this.swap(OLD)
                    settled(this, "uncertain", "Holding new work")
                this.swapped()
                if case == "unhealthy":
                    while (this.docker / "swapped").exists():
                        time.sleep(.02)
                    this.swap(OLD)
                    this.swapped()
                settled(this, "healthy" if case == "healthy" else "rolled_back")
            print("PASS fixture", case, flush=True)


def runner(source):
    """The same four ends, as the hub hears them from the runner."""
    import docker_updater as beside

    @contextmanager
    def pair():
        with beside.box() as box:
            box.token.unlink()  # the updater makes its own
            with companion(box.hub.root, source, box.token) as this:
                box.port = this.port
                yield box, this
                box.stop()
                assert this.token.read_text().strip() not in box.log()

    def move(box, this, image, error=""):
        """The container ends and one of the other image starts, while the updater still waits for Docker."""
        this.swap(image)
        box.until(box.hold.exists, "the runner saves its hold")
        box.stop()
        box.start(image)
        assert box.says("updating", error)["release"] == image
        box.quiet()
        this.swapped()

    def works(box, state, words=""):
        box.says(state, words)
        assert not box.hold.exists()
        (box.hub.root / "finish").touch()
        beside.turn(box, "m1")
        box.until(lambda: "m1" in box.hub.completions, "work goes on")

    with pair() as (box, this):
        box.start(OLD)
        move(box, this, NEW)
        works(box, "idle")
    print("PASS healthy", flush=True)
    with pair() as (box, this):
        (this.docker / "bad").touch()
        box.start(OLD)
        move(box, this, NEW)
        while (this.docker / "swapped").exists():
            time.sleep(.02)
        move(box, this, OLD)
        works(box, "rolled_back", f"Went back to v{OLD}")
    print("PASS unhealthy", flush=True)
    with pair() as (box, this):
        (this.docker / "full").touch()
        box.start(OLD)
        works(box, "rolled_back", "docker image prune -a")
    print("PASS full", flush=True)
    with pair() as (box, this):
        box.start(OLD)
        this.swap(NEW)
        box.until(box.hold.exists, "the runner saves its hold")
        this.down()
        box.says("updating", "does not answer")
        this.up()
        this.swap(OLD)
        hold = f"Holding new work until Docker confirms the runner on v{OLD}"
        box.says("updating", hold)
        move(box, this, OLD, hold)
        works(box, "rolled_back", f"Docker then confirmed the runner on v{OLD}")
    print("PASS cut", flush=True)


if __name__ == "__main__":
    program = Path(sys.argv[2]).resolve()
    data = program.read_bytes()
    assert hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == UPDATER_BLOB, "not the updater of 975f3542995b"
    (fixture if sys.argv[1] == "--fixture" else runner)(program)
