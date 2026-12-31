"""Docker for an agent that has a user of its own.

    python3 tests/real_os_bot_docker.py RUNNER

It needs the packages docker-ce-rootless-extras, uidmap, slirp4netns and
busybox-static, and no network: the one image is made of busybox."""
from pathlib import Path
import subprocess
import tarfile

from real_os import RUNNER_TOKEN, eventually, hosted, root_call, suite
from real_os_bots import FIRST, LAST, bots, journal

IMAGE = """docker image inspect box >/dev/null 2>&1 || docker import --change 'ENV PATH=/bin' @/bin/box.tar box >/dev/null
"""


def staffed(bench):
    answer = bench.answer

    def asked(path, body, token):
        if path == "runners/assignments" and token == RUNNER_TOKEN:
            return 200, [dict(bot=bot, runner_id="live-1", config=bench.setup()) for bot in ("demo", "other")]
        return answer(path, body, token)

    bench.answer = asked
    with tarfile.open(bench.root / "bin/box.tar", "w") as tar:
        tar.add("/usr/bin/busybox", "bin/busybox")
    (bench.root / "bin/box.tar").chmod(0o644)


def ran(bench, name, **extra):
    done = bench.ended(bench.send(name, **extra), 180)
    row = journal(bench, name)
    assert done["outcome"] == "completed" and row["code"] == 0, (done, row, daemon_log(bench))
    return row["out"].split()


def daemon_log(bench):
    return root_call("tail", "-n", "25", bench.state / "users/demo/home/.docker-daemon.log", check=False).stdout


def daemons(uid):
    return subprocess.run(["pgrep", "-u", str(uid), "-f", "dockerd"], capture_output=True, text=True).stdout.split()


def docker_work(suite):
    """An agent runs containers as itself, and they reach nothing that it could not."""
    with bots(suite) as bench:
        staffed(bench)
        secret = bench.config
        bench.script("work", "set -e\n" + IMAGE + f"""mkdir -p made
docker run --rm -v "$PWD/made:/made" box busybox sh -c 'busybox id -u; echo made > /made/note'
stat -c %u made/note; id -u
docker run --rm -v /:/host box busybox cat /host{secret} >/dev/null 2>&1 && echo registration
# Docker works on a copy of /etc, so this is about another folder of the computer.
docker run --rm -v /:/host box busybox sh -c 'echo x > /host/usr/tico-planted' 2>/dev/null && echo planted
DOCKER_HOST=unix:///var/run/docker.sock docker info >/dev/null 2>&1 && echo computer
docker rm --force stays >/dev/null 2>&1 || true
docker run -d --name stays box busybox sleep 600 >/dev/null
echo "$DOCKER_HOST"
""")
        bench.script("later", "docker ps --format '{{.Names}}'\n")
        bench.script("theirs", "echo \"none$DOCKER_HOST\"; docker -H unix:///run/tico-docker/$(cat @/notes/demo)/docker.sock info >/dev/null 2>&1 && echo reached\n"
                     "docker info >/dev/null 2>&1 && echo computer\ntrue\n")
        bench.start(TICO_RUNNER_BOT_DOCKER="demo")
        rows = ran(bench, "work")
        uid = int(rows[2])
        assert FIRST <= uid <= LAST and rows == ["0", str(uid), str(uid), f"unix:///run/tico-docker/{uid}/docker.sock"], rows
        assert ran(bench, "later") == ["stays"], "a container did not outlive its turn"
        (bench.root / "notes/demo").write_text(str(uid))
        assert ran(bench, "theirs", bot="other") == ["none"]
        assert not Path("/usr/tico-planted").exists() and f"tico-{uid}" not in Path("/etc/passwd").read_text()
        assert daemons(uid)
        bench.halt()
        eventually(lambda: not daemons(uid) and not subprocess.run(["pgrep", "-u", str(uid)], capture_output=True).stdout, 20,
                   "the end of the agent's Docker")
        # The runner may also be killed. The next one starts Docker again, with the images there were.
        bench.start(TICO_RUNNER_BOT_DOCKER="demo")
        eventually(lambda: Path("/run/tico-docker").exists() and root_call("test", "-S", f"/run/tico-docker/{uid}/docker.sock", check=False).returncode == 0,
                   60, "Docker again")
        bench.halt("KILL")
        eventually(lambda: not daemons(uid), 30, "the end of Docker after a killed runner")
        bench.start(TICO_RUNNER_BOT_DOCKER="demo")
        assert ran(bench, "work")[0] == "0"
        bench.halt()


def docker_missing(suite):
    """Where rootless Docker is not installed, the turns go on and the runner says why."""
    with bots(suite) as bench:
        staffed(bench)
        bench.script("plain", "docker info >/dev/null 2>&1 && echo computer; echo on\n")
        found = "/usr/bin/dockerd-rootless.sh"
        root_call("mv", found, found + ".away")
        try:
            bench.start(TICO_RUNNER_BOT_DOCKER="demo")
            assert ran(bench, "plain") == ["on"]
            assert "demo has no Docker for now: dockerd-rootless.sh is not installed" in bench.said(), bench.said()
            bench.halt()
        finally:
            root_call("mv", found + ".away", found)


if __name__ == "__main__":
    hosted()
    suite().run(docker_missing, docker_work)
