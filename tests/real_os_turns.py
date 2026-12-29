"""Turns against the real process table, cgroups and users of a hosted machine.

    python3 tests/real_os_turns.py RUNNER [TICO_SOURCE]"""
import json
import os
import signal
import subprocess
import time

from real_os import LINUX, alive, call, eventually, root_call, suite

KEEP = {"PATH": "/usr/bin:/bin"}
LEAVE = "@/bin/stray @/pids/{0}-soft soft keep\n@/bin/stray @/pids/{0}-hard hard keep\n"


def stray(bench, name, **env):
    """A process of nobody's turn, or of a turn no runner here knows."""
    call(bench.root / "bin/stray", bench.root / "pids" / name, "soft", "keep", env={**KEEP, **env})
    return bench.pid(name)


def ended_turn(suite):
    """What a finished turn left in other sessions is stopped, stubborn or not, and nothing else is."""
    with suite.bench() as bench:
        others = [stray(bench, "plain"), stray(bench, "other", TICO_TURN_MARK="f" * 32)]
        bench.script("leave", LEAVE.format("left"))
        bench.start()
        assert bench.ran("leave", leave=True)["code"] == 0
        mine = [bench.pid("left-soft"), bench.pid("left-hard")]
        end = time.monotonic() + 60
        while any(map(alive, mine)) and time.monotonic() < end:
            time.sleep(.2)
        suite.expect(not any(map(alive, mine)), "a finished pi turn's processes in other sessions are left running")
        assert all(map(alive, others)), "a process of another turn was stopped"
        bench.stop()
        assert all(map(alive, others)), "a process of another turn was stopped at the end"


def crashed_runner(suite):
    """After the runner itself is killed, the next one stops what its turns left."""
    with suite.bench() as bench:
        others = [stray(bench, "plain"), stray(bench, "other", TICO_TURN_MARK="f" * 32)]
        bench.script("hang-here", LEAVE.format("crash") + "while :; do sleep 60; done\n")
        bench.start()
        bench.send("hang-here")
        mine = [bench.pid("crash-soft"), bench.pid("crash-hard")]
        bench.process.send_signal(signal.SIGKILL)
        bench.process.wait()
        time.sleep(2)
        assert all(map(alive, mine)), "the leftovers ended by themselves, so this proves nothing"
        bench.start()
        bench.beat()
        end = time.monotonic() + 30
        while any(map(alive, mine)) and time.monotonic() < end:
            time.sleep(.2)
        suite.expect(not any(map(alive, mine)), "a turn's processes outlive a killed runner, and the next runner leaves them")
        assert all(map(alive, others)), "a process of another turn was stopped"
        # The runner is as good as before, and says what it did once.
        bench.script("say", "echo fine\n")
        assert bench.ran("say")["out"] == "fine\n"
        if not suite.rust:
            assert "a turn of the stopped runner" in bench.said(), bench.said()[-800:]
            assert json.loads((bench.state / "turn-marks.json").read_text())
        bench.stop()
        if not suite.rust:
            assert json.loads((bench.state / "turn-marks.json").read_text()) == []
        assert all(map(alive, others)), "a process of another turn was stopped at the end"


def limited(bench, name, *properties, user=False, **env):
    """The runner as a transient service with these properties."""
    manager = ["/usr/bin/systemd-run", "--user"] if user else \
        ["/usr/bin/sudo", "-n", "/usr/bin/systemd-run", f"--uid={os.getuid()}", f"--gid={os.getgid()}"]
    options = [f"--property={row}" for row in properties]
    bench.start(prefix=[*manager, "--quiet", "--pipe", "--wait", "--collect", f"--unit={name}",
                        f"--working-directory={bench.root}", *options], **env)


def halted(bench, name, user=False):
    if user:
        call("systemctl", "--user", "stop", name)
    else:
        root_call("systemctl", "stop", name)
    code = bench.process.wait(60)
    bench.process = None
    assert code == 0, f"the service ended with {code}"


def capacity(suite):
    """The number of turns a runner offers fits the CPU and memory its cgroups allow it."""
    cpus = len(os.sched_getaffinity(0))
    memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    found = {}
    with suite.bench() as bench:
        root_call("systemctl", "set-property", "--runtime", "realos.slice", "MemoryMax=2G")
        cases = dict(plain=[], memory=["MemoryMax=2G"], quota=["CPUQuota=100%"], part=["CPUQuota=250%"],
                     affinity=["CPUAffinity=0"], slice=["Slice=realos.slice"])
        for case, properties in cases.items():
            limited(bench, f"real-os-{case}", *properties)
            found[case] = bench.beat()["capacity"]
            halted(bench, f"real-os-{case}")
    print("      ", cpus, "CPUs,", memory >> 20, "MB:", found, flush=True)
    room = min(64, (memory >> 30) * 3 + 3)
    assert 4 <= found["plain"] <= min(cpus * 5, room) and found["plain"] > 6, found
    assert found["quota"] == found["affinity"] == 5 and found["part"] == min(10, found["plain"]), found
    suite.expect(found["memory"] == 6, f"with a 2 GB memory limit the runner still offers {found['memory']} turns")
    suite.expect(found["slice"] == 6, f"with a 2 GB limit on its slice the runner still offers {found['slice']} turns")


SHOW = """echo "$(sed -n 's/^0:://p' /proc/self/cgroup)"
at=/sys/fs/cgroup$(sed -n 's/^0:://p' /proc/self/cgroup)
cat $at/memory.max $at/memory.swap.max $at/cpu.max /proc/self/oom_score_adj
"""


def scopes(suite):
    """Each turn has a cgroup with its own limits, and nothing in it survives the turn."""
    name = "tico-real-os.service"
    with suite.bench() as bench:
        bench.script("show", SHOW)
        bench.script("leave", "@/bin/stray @/pids/clear hard clear\n@/bin/stray @/pids/keep soft keep\n" + SHOW)
        bench.script("eat", "exec python3 -c 'x = bytearray(1500 << 20); print(len(x))'\n")
        plain = stray(bench, "plain")
        limited(bench, name, user=True, TICO_TURN_LIMITS="1", TICO_SYSTEMD_UNIT=name, TICO_TURN_MEMORY_MAX="512M",
                TICO_TURN_CPU_QUOTA="150%", XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}")
        bench.beat()
        main = int(call("systemctl", "--user", "show", "-p", "MainPID", "--value", name).stdout)
        rows = bench.ran("show", leave=True)["out"].splitlines()
        assert "/tico-turn-" in rows[0] and rows[0].endswith(".scope"), (rows, bench.said()[-1500:])
        assert rows[1] == str(512 << 20) and rows[3] == "150000 100000" and rows[4] == "500", rows
        suite.expect(rows[2] == "0", f"a turn over its memory limit may go on in swap ({rows[2]})")

        # This one left its parent, its session and its environment. Only the
        # cgroup still says whose it is.
        scope = bench.ran("leave", leave=True)["out"].splitlines()[0]
        pids = [bench.pid("clear"), bench.pid("keep")]
        end = time.monotonic() + 60
        while any(map(alive, pids)) and time.monotonic() < end:
            time.sleep(.2)
        suite.expect(not alive(pids[1]), "a marked process outlives its turn inside the turn's cgroup")
        suite.expect(not alive(pids[0]), "a process that cleared its environment outlives its turn inside the turn's cgroup")
        if not alive(pids[0]):
            eventually(lambda: not os.path.exists("/sys/fs/cgroup" + scope), 20, "the turn's scope to end")

        # A turn that takes too much memory ends. The runner and the next turn go on.
        attempt = bench.send("eat")
        done = bench.ended(attempt, 120)
        print("       out of memory:", json.dumps(done)[:300], flush=True)
        assert done["outcome"] == "failed" or "137" in json.dumps(done), done
        assert bench.ran("show")["code"] == 0
        assert int(call("systemctl", "--user", "show", "-p", "MainPID", "--value", name).stdout) == main
        halted(bench, name, user=True)
        assert alive(plain)


def crashed_service(suite):
    """When the service's main process is killed, systemd ends the turn's scope with it."""
    name = "tico-real-crash.service"
    with suite.bench() as bench:
        bench.script("hang-here", "@/bin/stray @/pids/clear hard clear\nwhile :; do sleep 60; done\n")
        limited(bench, name, user=True, TICO_TURN_LIMITS="1", TICO_SYSTEMD_UNIT=name,
                XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}")
        bench.beat()
        main = int(call("systemctl", "--user", "show", "-p", "MainPID", "--value", name).stdout)
        bench.send("hang-here")
        pid = bench.pid("clear")
        assert "/tico-turn-" in open(f"/proc/{pid}/cgroup").read()
        os.kill(main, signal.SIGKILL)
        bench.process.wait(60)
        bench.process = None
        eventually(lambda: not alive(pid), 120, "the scope to end with its runner")


LOOK = """id -u; id -g; id -G
grep -E '^(Uid|Gid|Groups|CapInh|CapPrm|CapEff|CapAmb|NoNewPrivs)' /proc/self/status
for path in {config} {folder} /proc/{pid}/environ /proc/{pid}/root/etc /proc/{pid}/cwd/; do
  if [ -d "$path" ]; then ls "$path" >/dev/null 2>&1 && echo "OPEN $path"
  elif [ "$(head -c 1 "$path" 2>/dev/null | wc -c)" -gt 0 ]; then echo "OPEN $path"; fi
done
kill -0 {pid} 2>/dev/null && echo "OPEN signal"
/usr/bin/python3 -c 'import os
try: os.setuid(0); print("OPEN root")
except OSError: pass'
true
"""


def bot_user(suite):
    """A root runner told to use a bot user runs its turns as that user, or refuses to run any."""
    with suite.bench() as bench:
        root_call("chown", "-R", "0:0", bench.config.parent)
        (bench.root / "journal").chmod(0o777)
        (bench.root / "pids").chmod(0o777)
        extra = dict(TICO_RUNNER_BOT_UID="10100", TICO_RUNNER_BOT_GID="10100")
        bench.start(prefix=["/usr/bin/sudo", "-n"], **extra)
        if not suite.rust:
            code = bench.process.wait(30)
            bench.process = None
            assert code == 1 and "TICO_RUNNER_BOT_UID asks for turns as another user" in bench.said(), (code, bench.said())
            assert not bench.beats, "a refused runner still spoke to the hub"
            return
        bench.beat()
        pid = int(call("pgrep", "-o", "-f", f"^{bench.runner} --config {bench.config}").stdout.split()[0])
        bench.script("look", LOOK.format(config=bench.config, folder=bench.config.parent, pid=pid))
        rows = bench.ran("look")["out"].splitlines()
        print("      ", rows, flush=True)
        assert rows[:3] == ["10100", "10100", "10100"], rows
        status = dict(row.split(":", 1) for row in rows if ":" in row)
        assert status["Uid"].split() == status["Gid"].split() == ["10100"] * 4 and not status["Groups"].split(), rows
        assert all(int(status[key], 16) == 0 for key in ("CapInh", "CapPrm", "CapEff", "CapAmb")), rows
        assert not [row for row in rows if row.startswith("OPEN")], rows
        suite.expect(status["NoNewPrivs"].strip() == "1", "a bot user's turn may still gain rights from a setuid program")
        root_call("kill", "-TERM", str(pid))
        bench.process.wait(60)
        bench.process = None


if __name__ == "__main__":
    checks = [ended_turn, crashed_runner]
    if LINUX:
        root_call("loginctl", "enable-linger", str(os.getuid()))
        os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        eventually(lambda: subprocess.run(["systemctl", "--user", "is-system-running"], capture_output=True,
                                          text=True).stdout.strip() in ("running", "degraded"), 60, "the user's systemd")
        checks += [capacity, scopes, crashed_service, bot_user]
    suite().run(*checks)
