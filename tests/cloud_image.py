"""Offline Docker runner test, only on Tico Cloud.

    python3 -B tests/cloud_image.py RUNNER [--full]

Default is a limited image with the pinned entrypoint. --full requires the
already loaded Tico image. No fallback between the two and no registry pulls.
"""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from cloud_image_pack import BIN, CAPS, HOME, PATH, check_layout, full_image, minimal_image

HERE = Path(__file__).resolve().parent
SOCKET = Path("/var/run/docker.sock")
FIXTURE = "/opt/image-trial"
OWNER = "10002:10002"
SECURITY = ("--cap-drop=ALL", "--security-opt=no-new-privileges:true")
SEED = """
import os
from pathlib import Path
home = Path("/home/runner")
assert not (home / "runner.json").exists()
bot = home / "workspace/bot-demo"
bot.mkdir(parents=True)
(bot / "AGENTS.md").write_text("Synthetic.\\n")
# Simulate permissive files inherited from an older volume.
state = home / "state-live-1"
state.mkdir(mode=0o700)
legacy = home / "workspace/secrets/legacy"
legacy.mkdir(parents=True)
legacy.chmod(0o755)
for marker in (state / "fixture-note", legacy / "fixture-note"):
    marker.write_text("Synthetic.\\n")
    marker.chmod(0o644)
"""
CHECK = """
import json
import stat
from pathlib import Path
home = Path("/home/runner")
file = home / "runner.json"
state = home / "state-live-1"
secrets = home / "workspace/secrets"
assert (home / ".tico-two-user-layout").is_file() and not list(home.glob(".enroll.*"))
# Bots traverse state/users to reach their own homes. Only the supervisor
# can list either directory or read its registry and inherited private files.
for path, mode in [(state, 0o711), (state / "users", 0o711),
                   (file, 0o600), (state / "bot-users", 0o600), (state / "fixture-note", 0o600),
                   (secrets, 0o700), (secrets / "legacy", 0o700), (secrets / "legacy/fixture-note", 0o600)]:
    info = path.lstat()
    kind = stat.S_ISREG if mode == 0o600 else stat.S_ISDIR
    assert kind(info.st_mode), (path, info)
    assert (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (10002, 10002, mode), (path, info)
for child in state.iterdir():
    info = child.lstat()
    if child.name != "users" and not stat.S_ISLNK(info.st_mode):
        assert info.st_uid == 10002 and not (info.st_mode & 0o077), (child, info)
config = json.loads(file.read_text())
assert config["runner_id"] == "live-1" and config["self_update"] is False
assert config["projects_dir"] == str(home / "workspace")
assert "claim_work" not in config
"""
IDENTITY = """set -eu
echo "$(id -u) $(id -g) $(awk '/^CapPrm:/ {print $2}' /proc/self/status) $HOME"
"""


def fixture(temp):
    folder = temp / "test"
    folder.mkdir(mode=0o755)
    for name in ("cloud_image_hub.py", "real_os.py", "real_os_pi.py"):
        shutil.copy(HERE / name, folder)
    for name in ("bin", "do", "journal"):
        (folder / name).mkdir()
    (folder / "journal").chmod(0o1777)
    (folder / "do/identity").write_text(IDENTITY)
    pi = folder / "bin/pi"
    pi.write_text("#!/usr/bin/env -S python3 -I\n" + (HERE / "real_os_pi.py").read_text())
    pi.chmod(0o755)
    return folder


def local_docker(temp):
    config = temp / "empty"
    config.mkdir()
    executable = shutil.which("docker", path="/usr/bin:/usr/local/bin")
    if not executable or not SOCKET.is_socket():
        raise RuntimeError("Docker CLI and a VM-local Docker Unix socket required")
    command = [executable, "--config", config, "--host", f"unix://{SOCKET}"]
    if not os.access(SOCKET, os.W_OK):
        command = ["/usr/bin/sudo", "-n", *command]

    def docker(*args, check=True):
        result = subprocess.run([*command, *args], capture_output=True, text=True, timeout=120,
                                env={"PATH": "/usr/bin:/bin", "HOME": str(config)})
        if check and result.returncode:
            raise RuntimeError(f"docker {args[0]} failed: {result.stdout[-1200:]} {result.stderr[-1800:]}")
        if args[0] == "logs":
            return (result.stdout + result.stderr).strip()
        return result.stdout.strip()

    assert docker("info", "--format={{.OSType}}") == "linux"
    return docker


def run(docker, temp, tag, stack):
    settings = json.loads(docker("image", "inspect", "--format={{json .Config}}", tag))
    assert settings["Entrypoint"] == ["tico-runner-entrypoint"] and settings["Cmd"] == ["run"]
    assert settings["User"] == OWNER and HOME in settings["Volumes"]
    assert settings["WorkingDir"] == "/opt/tico" and settings["Healthcheck"]["Test"]
    assert f"TICO_RUNNER_BIN={BIN}" in settings["Env"]
    folder = fixture(temp)

    def create(*args):
        container = docker("create", "--pull=never", "--init", *SECURITY, *args)
        stack.callback(docker, "rm", "-fv", container)
        docker("cp", folder, f"{container}:{FIXTURE}")
        return container

    # The two containers share *only* a loopback network namespace. Each gets
    # its own anonymous home. No host filesystem mounts and no Docker socket.
    hub = create("--network=none", "--user", OWNER, "--entrypoint", "python", tag, f"{FIXTURE}/cloud_image_hub.py")
    docker("start", hub)

    def wait_for(pattern, limit=120, runner=None):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            found = re.search(pattern, docker("logs", hub), re.M)
            if found:
                return found[0]
            for container in (hub, runner):
                if container and docker("inspect", "--format={{.State.Running}}", container) != "true":
                    raise RuntimeError(f"container stopped before {pattern}")
            time.sleep(1)
        raise TimeoutError(f"waiting for {pattern}")

    def volume(box, script):
        return docker("run", "--rm", "--network=none", "--pull=never", *SECURITY, "--volumes-from", box,
                      "--user", OWNER, "--entrypoint", "python", tag, "-c", script)

    def stop(box):
        docker("stop", "--time=60", box)
        status = docker("inspect", "--format={{.State.ExitCode}}", box)
        assert status in ("0", "143"), status

    box = None
    try:
        url = wait_for(r"^http://127\.0\.0\.1:[0-9]+$", 30)
        options = [f"PATH={FIXTURE}/bin:{PATH}", "TICO_FIXTURE_GITHUB=http://127.0.0.1:9",
                   "TICO_RUNNER_KIND=docker", "TICO_RUNNER_COMPOSE=1", "TICO_RUNNER_PINNED=1",
                   "TICO_SIDE_JOBS=0", "TICO_SCREEN=0"]
        box = create("--network", f"container:{hub}", "--user", "0", "--pids-limit=12288",
                     *(f"--cap-add={cap}" for cap in CAPS), *(f"--env={item}" for item in options), tag,
                     "join", "--url", url, "--code", "test-once", "--label", "Image trial")
        volume(box, SEED)
        docker("start", box)
        wait_for("^ENROLLED$", runner=box)
        # Use the published image's actual process health command.
        kind, *command = settings["Healthcheck"]["Test"]
        assert kind in ("CMD", "CMD-SHELL")
        if kind == "CMD-SHELL":
            command = ["/bin/sh", "-c", *command]
        docker("exec", "--user", OWNER, box, *command)
        listing = docker("exec", "--user", OWNER, box, "ps", "-ww", "-eo", "uid=,gid=,args=")
        line, = [line.strip() for line in listing.splitlines() if line.endswith(f"{BIN} --config {HOME}/runner.json run")]
        assert line.split()[:2] == ["10002", "10002"], line
        stop(box)
        volume(box, CHECK)
        docker("exec", hub, "touch", "/tmp/restart")
        wait_for("^READY$", 30)
        docker("start", box)
        wait_for("^COMPLETED$", 150, box)
        assert "already enrolled" in docker("logs", box)
        stop(box)
        volume(box, CHECK)
        journal = temp / "journal"
        docker("cp", f"{box}:{FIXTURE}/journal/identity", journal)
        row, = journal.read_text().splitlines()
        event = json.loads(row)
        assert event["code"] == 0, event
        uid, gid, caps, home = event["out"].split()
        # Blood assigns Pi a persistent per-bot UID from SHARED_RANGE.
        assert 20000 <= int(uid) <= 20999 and gid == "10002" and int(caps, 16) == 0, event
        assert home == f"{HOME}/state-live-1/users/.tico-demo/home", event
        docker("exec", hub, "touch", "/tmp/stopped")
        assert docker("wait", hub) == "0"
    except Exception:
        for container in (hub, box):
            if container:
                print("Container log", docker("logs", "--tail=35", container, check=False)[-2600:], file=sys.stderr)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runner", type=Path)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    required = dict(GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="self-hosted", RUNNER_OS="Linux",
                    GITHUB_EVENT_NAME="workflow_dispatch",
                    GITHUB_WORKFLOW_REF="ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main")
    if (not __debug__ or not sys.platform.startswith("linux") or os.environ.get("TICO_SYNTHETIC")
            or any(os.environ.get(name) != value for name, value in required.items())):
        raise SystemExit("requires a disposable Linux remote-run job on Tico Cloud")
    runner = args.runner.resolve(strict=True)
    tico = Path(os.environ["TICO_SRC"])
    check_layout(tico)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    tag = "tico-blood-trial:" + secrets.token_hex(12)
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as directory, ExitStack() as stack:
        temp = Path(directory)
        docker = local_docker(temp)
        package = full_image if args.full else minimal_image
        print("Preparing", "full local Tico base" if args.full else "limited scratch image", flush=True)
        package(docker, temp, tico, runner, tag)
        stack.callback(docker, "image", "rm", tag)
        run(docker, temp, tag, stack)
        print("PASS", "full local Tico base" if args.full else "limited scratch image",
              "join, automatic claims, restart, Pi turn, isolation, shutdown")


if __name__ == "__main__":
    main()
