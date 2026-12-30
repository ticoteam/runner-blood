"""The memory limit of a turn that runs as its bot's own user, under a root service of systemd.

    python3 tests/real_os_bot_limits.py RUNNER"""
from contextlib import contextmanager
import os
from pathlib import Path
import statistics
import sys
import tempfile

from real_os import Bench, RUNNER_TOKEN, alive, call, eventually, hosted, root_call, suite
from real_os_bots import BOTS, FIRST, LAST, USERS, Bots, owned

BUS = "/run/dbus/system_bus_socket"
LIMITS = dict(TICO_TURN_LIMITS="1", TICO_TURN_MEMORY_MAX="512M", TICO_TURN_CPU_QUOTA="150%")
SHOW = """id -u
at=$(sed -n 's/^0:://p' /proc/self/cgroup); echo "$at"
cat /sys/fs/cgroup$at/memory.max /sys/fs/cgroup$at/memory.swap.max /proc/self/oom_score_adj
"""


class Service(Bots):
    """The same two bots without a repository, so that nothing here needs GitHub."""

    def answer(self, path, body, token):
        if path == "runners/assignments" and token == RUNNER_TOKEN:
            return 200, [dict(bot=bot, runner_id="live-1", config=self.setup()) for bot in BOTS]
        return super().answer(path, body, token)

    def start(self, unit, **extra):
        self.unit = f"{unit}.service"
        prefix = ["/usr/bin/sudo", "-n", "/usr/bin/systemd-run", "--quiet", "--pipe", "--wait", "--collect",
                  f"--unit={self.unit}", f"--working-directory={self.root}"]
        Bench.start(self, prefix, **{**USERS, **LIMITS, "TICO_SYSTEMD_UNIT": self.unit, **extra})

    def main(self):
        return int(call("systemctl", "show", "-p", "MainPID", "--value", self.unit).stdout)

    def halt(self, how="TERM"):
        root_call("systemctl", *(["stop"] if how == "TERM" else ["kill", "--signal=KILL"]), self.unit, check=False)
        code = self.process.wait(60)
        self.process = None
        assert how != "TERM" or code == 0, f"the service ended with {code}"


@contextmanager
def service(suite):
    folder = Path(tempfile.mkdtemp(prefix="real-os-", dir="/tmp")).resolve()
    folder.chmod(0o755)
    bench = Service(suite.runner, folder)
    try:
        yield bench
        assert not bench.errors, bench.errors[:2]
    except Exception:
        bench.explain()
        raise
    finally:
        bench.close()
        root_call("rm", "-rf", folder)


def memory(suite):
    """A turn that takes too much ends in plain words. The runner and the other bot go on."""
    with service(suite) as bench:
        bench.script("show", SHOW)
        bench.script("wait", "echo $$ > @/pids/waiting; while [ ! -e @/pids/release ]; do sleep .1; done\n")
        bench.script("eat", "/usr/bin/python3 -c 'x = bytearray(1500 << 20); print(len(x))'; echo $? > @/pids/ate; sleep 20\n")
        bench.script("leave", "@/bin/stray @/pids/clear hard clear\n" + SHOW)
        bench.start("tico-bots-memory")
        bench.beat()
        main = bench.main()
        rows = bench.ran("show", leave=True)["out"].splitlines()
        assert FIRST <= int(rows[0]) <= LAST and "/tico-turn-" in rows[1] and rows[1].endswith(".scope"), rows
        assert rows[2:] == [str(512 << 20), "0", "500"], rows
        own = Path(f"/proc/{main}/cgroup").read_text().strip()
        assert own.endswith(f"/{bench.unit}") and owned(f"/proc/{main}") == 0, own
        waiting = bench.send("wait", bot="other")
        other = bench.pid("waiting", 90)
        done = bench.ended(bench.send("eat"))
        assert done["outcome"] == "failed", done
        assert done["text"].startswith("This turn used more than 0.5 GB of memory and was stopped."), done
        assert alive(other) and bench.main() == main
        # Only the scope still says whose this one is.
        scope = bench.ran("leave", leave=True)["out"].splitlines()[1]
        left = bench.pid("clear")
        eventually(lambda: not alive(left), 60, "the end of what cleared its environment")
        eventually(lambda: not os.path.exists("/sys/fs/cgroup" + scope), 20, "the end of the turn's scope")
        (bench.root / "pids/release").write_text("0")
        assert bench.ended(waiting)["outcome"] == "completed"
        assert bench.ran("show")["code"] == 0
        bench.halt()


def crashed(suite):
    """A runner that is killed takes its turns' scopes with it."""
    with service(suite) as bench:
        bench.script("hang-here", "@/bin/stray @/pids/clear hard clear; sleep 600\n")
        bench.start("tico-bots-crash")
        bench.beat()
        bench.send("hang-here")
        left = bench.pid("clear")
        bench.halt("KILL")
        eventually(lambda: not alive(left), 120, "the end of the scope")


def closed(suite):
    """Limits that cannot be had stop the runner's start, or the one turn, and never the limits alone."""
    with service(suite) as bench:
        bench.script("show", SHOW)
        bus = bench.root / "bus"
        bench.start("tico-bots-nobus", DBUS_SYSTEM_BUS_ADDRESS=f"unix:path={bus}")
        assert bench.process.wait(60), "the runner runs without the limits it was told to set"
        bench.process = None
        assert "TICO_TURN_LIMITS" in bench.said() and not bench.started, bench.said()
        bus.symlink_to(BUS)
        bench.start("tico-bots-bus", DBUS_SYSTEM_BUS_ADDRESS=f"unix:path={bus}")
        bench.beat()
        assert bench.ran("show", leave=True)["code"] == 0
        bus.unlink()
        done = bench.ended(bench.send("show"))
        assert done["outcome"] == "failed" and "systemd gave it no memory limit" in done["text"], done
        assert len((bench.root / "journal/show").read_text().splitlines()) == 1, "the turn ran without its limits"
        bus.symlink_to(BUS)
        assert bench.ran("show")["code"] == 0
        bench.halt()


def start_time(suite):
    """How long a turn takes from the hub's answer to the provider's prompt."""
    medians = []
    for limits in ("0", "1"):
        with service(suite) as bench:
            bench.script("now", "date +%s.%N\n")
            bench.start(f"tico-bots-time-{limits}", TICO_TURN_LIMITS=limits)
            bench.beat()
            spans = []
            for _ in range(9):
                began = float(bench.ran("now", leave=True)["out"])
                spans.append(began - list(bench.taken.values())[-1])
            medians.append(statistics.median(spans[1:]) * 1000)
            bench.halt()
    return f"median {medians[0]:.0f} ms without and {medians[1]:.0f} ms with a scope for each turn"


if __name__ == "__main__":
    if not sys.platform.startswith("linux"):
        print("skipped: a scope for each turn needs Linux")
        raise SystemExit
    hosted()
    suite().run(memory, crashed, closed, start_time)
