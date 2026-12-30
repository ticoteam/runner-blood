"""Jobs and Docker where the bots have no users: one runner under the systemd of the user it runs as.

    python3 tests/real_os_jobs.py RUNNER"""
import base64
from contextlib import contextmanager
import getpass
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile

from real_os import Bench, alive, call, eventually, root_call, suite
from real_os_bot_limits import JobHub

IMAGE = "tico-test:1"
SLICE = "/tico.slice/tico-docker.slice"
MARK = Path("/etc/tico/cloud-machine.json")
PLACE = r"""at=$(sed -n 's/^0:://p' /proc/self/cgroup); echo "$at"
cat /sys/fs/cgroup$at/memory.max /sys/fs/cgroup$at/../memory.max /sys/fs/cgroup$at/../pids.max
"""


class Service(JobHub, Bench):
    def start(self, unit, **extra):
        self.unit = f"{unit}.service"
        (self.root / "home").mkdir(mode=0o700, exist_ok=True)
        prefix = ["/usr/bin/systemd-run", "--user", "--quiet", "--pipe", "--wait", "--collect", f"--unit={self.unit}",
                  f"--working-directory={self.root}"]
        super().start(prefix, **{"HOME": str(self.root / "home"), "TICO_SYSTEMD_UNIT": self.unit, "TICO_TURN_LIMITS": "1", **extra})

    def halt(self):
        call("systemctl", "--user", "stop", self.unit)
        assert self.process.wait(60) == 0
        self.process = None

    def told(self, check, what):
        """What the heartbeat says of jobs, once `check` holds for it."""
        def found():
            said = self.beats[-1]["readiness"]["compute"] if self.beats else {}
            return said and check(said)
        self.wait(found, 120, what)
        return self.beats[-1]["readiness"]["compute"]


@contextmanager
def service(suite):
    folder = Path(tempfile.mkdtemp(prefix="real-os-", dir="/tmp")).resolve()
    folder.chmod(0o755)
    bench = Service(suite.runner, folder)
    (folder / "pids").chmod(0o1777)
    try:
        yield bench
        assert not bench.errors, bench.errors[:2]
    except Exception:
        print("      beat", json.dumps(bench.beats[-1]["readiness"].get("compute")) if bench.beats else None, "ends", json.dumps(bench.ends)[:3000])
        bench.explain()
        raise
    finally:
        call("systemctl", "--user", "stop", bench.unit, check=False)
        bench.close()
        root_call("rm", "-rf", folder)


def image():
    """An image from this machine's own busybox, so that none is fetched."""
    if not shutil.which("busybox") or "dynamically" in call("file", "-L", shutil.which("busybox")).stdout:
        root_call("/bin/sh", "-c", "apt-get install -y -q busybox-static || { apt-get update -q; apt-get install -y -q busybox-static; }", limit=300)
    with tempfile.TemporaryDirectory() as folder:
        tools = Path(folder) / "bin"
        tools.mkdir()
        shutil.copy(shutil.which("busybox"), tools / "busybox")
        for name in ("sh", "cat", "echo", "sleep"):
            (tools / name).symlink_to("busybox")
        call("/bin/sh", "-c", f'tar -C "{folder}" -c bin | docker import - {IMAGE}')
    assert call("docker", "run", "--rm", IMAGE, "/bin/echo", "here").stdout == "here\n"


def packed(**files):
    held = io.BytesIO()
    with tarfile.open(fileobj=held, mode="w:gz") as tar:
        for name, text in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(text)
            tar.addfile(entry, io.BytesIO(text.encode()))
    return base64.b64encode(held.getvalue()).decode()


def docker_in_a_turn(suite):
    """An agent's own Docker, a job that may run beside it, and what the hub hears of that."""
    with service(suite) as bench:
        bench.script("docker", PLACE + f"docker run --rm {IMAGE} /bin/echo inside\n")
        bench.start("tico-plain")
        said = bench.told(lambda each: each["why"] != "not checked yet", "a look at this computer")
        assert said["plain"] is False and "a job reaches Docker" in said["why"] and said["work_bytes"] > 1 << 30, said
        assert said["docker"] is False, said
        names = bench.beats[-1]["capabilities"]
        assert "compute_jobs_v1" in names and "compute_jobs_v2" not in names, names
        ran = bench.ran("docker")
        rows = ran["out"].splitlines()
        assert ran["code"] == 0 and rows[-1] == "inside" and "/tico-work.slice/tico-turn-" in rows[0], ran
        done = bench.end(bench.job(PLACE + "id -un\n"))
        rows = done["log"].splitlines()
        assert done["state"] == "done" and "/tico-work.slice/tico-job-" in rows[0] and rows[1] == str(256 << 20), done
        assert rows[2] == str(said["work_bytes"]) and rows[3] == "16384" and rows[4] == getpass.getuser(), done
        bench.halt()


def job_user(suite):
    """Jobs as the user `tico-job`: kept from Docker, sudo and the runner's files, with their own files in and out."""
    root_call("useradd", "--system", "--user-group", "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin", "tico-job", check=False)
    root_call("install", "-d", "-o", "tico-job", "-g", getpass.getuser(), "-m", "2750", "/var/lib/tico-jobs")
    with service(suite) as bench:
        bench.start("tico-lent")
        said = bench.told(lambda each: each["plain"], "jobs that are kept apart")
        bench.wait(lambda: "compute_jobs_v2" in bench.beats[-1]["capabilities"], 60, "the offer")
        reach = f"""id -un; id -Gn; cat in.txt; echo made > "$OUT/made.txt"
! docker version > /dev/null 2>&1 || echo docker
! /usr/bin/sudo -n true 2> /dev/null || echo sudo
for each in @/registration @/registration/runner.json @/registration/state-live-1 @/home; do
    ! ls "$each" > /dev/null 2>&1 || echo "reads $each"
done
sed -n 's/^NoNewPrivs:[[:space:]]*//p' /proc/self/status
"""
        done = bench.end(bench.job(reach + PLACE, files_base64=packed(**{"in.txt": "acme\n"})))
        rows = done["log"].splitlines()
        assert done["state"] == "done" and rows[:4] == ["tico-job", "tico-job", "acme", "1"], done
        assert "/tico-work.slice/tico-job-" in rows[4] and rows[5:] == [str(256 << 20), str(said["work_bytes"]), "16384"], done
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(done["output_base64"]))) as tar:
            assert tar.extractfile("./made.txt").read() == b"made\n"
        large = bench.end(bench.job("/usr/bin/python3 -c 'x = bytearray(900 << 20); print(len(x))'\n"))
        assert large["state"] == "failed" and "memory" in large["reason"], large
        assert bench.end(bench.job("exit 3\n"))["reason"] == "Exit code 3"
        # One that is stopped goes with all it started, though the runner may not signal it.
        stopped = bench.job("@/bin/stray @/pids/clear hard clear; echo $$ > @/pids/first; sleep 600\n")
        first, stray = bench.pid("first", 90), bench.pid("clear")
        with bench.guard:
            bench.jobs[stopped]["stop"] = True
            del bench.jobs[stopped]
        eventually(lambda: not alive(first) and not alive(stray), 60, "the end of the stopped job")
        left = lambda: root_call("find", "/var/lib/tico-jobs", "-mindepth", "1", "-maxdepth", "1").stdout.split()
        eventually(lambda: not left(), 60, lambda: left())
        bench.halt()


def docker_jobs(suite):
    """Docker jobs on a cloud machine without a limit for Docker, then with one: one at a time, and nothing left."""
    root_call("mkdir", "-p", MARK.parent)
    root_call("/bin/sh", "-c", f"echo '{json.dumps(dict(user=getpass.getuser()))}' > {MARK}; chmod 644 {MARK}")
    try:
        with service(suite) as bench:
            # Nobody asked for limits: a cloud machine has them by itself.
            bench.start("tico-cloud", TICO_TURN_LIMITS="")
            said = bench.told(lambda each: each["docker"], "Docker for jobs")
            assert said["docker_bytes"] is None and said["work_bytes"] > 1 << 30 and said["residue"] == 0, said
            bench.halt()
        for line in (f"systemctl start tico-docker.slice",
                     "systemctl set-property --runtime tico-docker.slice MemoryMax=2G MemorySwapMax=0 TasksMax=4096",
                     "mkdir -p /etc/docker; [ -s /etc/docker/daemon.json ] || echo '{}' > /etc/docker/daemon.json",
                     "python3 -c \"import json; p='/etc/docker/daemon.json'; d=json.load(open(p)); "
                     "d['cgroup-parent']='tico-docker.slice'; json.dump(d, open(p, 'w'))\"",
                     "systemctl restart docker"):
            root_call("/bin/sh", "-c", line)
        with service(suite) as bench:
            bench.start("tico-docker")
            said = bench.told(lambda each: each["docker"], "Docker for jobs in its slice")
            assert said["docker_bytes"] == 2 << 30, said
            long = bench.job(PLACE + f"""echo "$COMPOSE_PROJECT_NAME"
docker run -d --label "tico.job=$TICO_JOB_ID" --name marked {IMAGE} /bin/sleep 600
docker volume create kept
docker run --rm {IMAGE} /bin/cat /proc/self/cgroup
echo $$ > @/pids/docker; while [ ! -e @/pids/release ]; do sleep .1; done
""", docker=True)
            bench.pid("docker", 90)
            second = bench.job("docker ps -q | wc -l\n", docker=True)
            for _ in range(3):
                bench.beat()
            assert second not in bench.ends, "two jobs had Docker at once"
            (bench.root / "pids/release").write_text("0")
            done = bench.end(long)
            rows = done["log"].splitlines()
            assert done["state"] == "done" and "/tico-work.slice/tico-job-" in rows[0] and rows[4] == f"tico-{long}", done
            assert not call("docker", "ps", "-aq", "--filter", f"label=tico.job={long}").stdout, "its container is still there"
            said = bench.told(lambda each: each["residue"], "what the job left")
            assert said["residue"] == 1 and said["docker"] is False and second not in bench.ends, said
            assert call("docker", "volume", "ls", "-q").stdout.split() == ["kept"], "somebody's volume was removed"
            call("docker", "volume", "rm", "kept")
            assert bench.end(second)["log"].strip() == "0", bench.ends[second]
            bench.halt()
    finally:
        root_call("rm", "-f", MARK)


if __name__ == "__main__":
    if not sys.platform.startswith("linux"):
        print("skipped: a slice for jobs needs Linux")
        raise SystemExit
    here = suite()
    os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    root_call("loginctl", "enable-linger", getpass.getuser())
    image()
    here.run(docker_in_a_turn, job_user, docker_jobs)
