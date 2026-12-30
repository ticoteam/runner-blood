"""Twenty turns that arrive together on a small computer: RUNNER [TICO_SOURCE], as tests/real_os.py says.

Each provider grows to 300 MB over a few seconds and keeps it, also while it is
idle after its turn. The runner has a memory limit of its own on a machine with
far more. Every turn must end well and the kernel must kill nothing: what does
not fit yet waits, and the hub hears why."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from real_os import Bench, call, suite
from real_os_turns import halted, limited

PI = r'''
import json, sys, time
from pathlib import Path
ROOT = Path(sys.argv[0]).absolute().parent.parent
if sys.argv[1:] == ["--version"]:
    print("0.80.1")
    raise SystemExit
def send(**row):
    print(json.dumps(row), flush=True)
kept = []
for line in sys.stdin:
    frame = json.loads(line)
    send(type="response", id=frame.get("id"), success=True, command=frame["type"])
    if frame["type"] == "abort":
        send(type="agent_settled", aborted=True)
    if frame["type"] != "prompt":
        continue
    began, asked = time.time(), json.loads((ROOT / "burst.json").read_text())
    steps = 20
    for _ in range(steps):
        block = bytearray((asked["mb"] << 20) // steps)
        block[::4096] = b"x" * len(block[::4096])
        kept.append(block)
        time.sleep(asked["grow"] / steps)
    time.sleep(asked["hold"])
    with (ROOT / "journal/burst").open("a") as log:
        log.write(json.dumps([began, time.time()]) + "\n")
    text = "grown"
    send(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": text})
    send(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": text}],
                                      "usage": {"input": 10, "output": 4, "totalTokens": 14}})
    send(type="agent_settled")
'''


class Burst(Bench):
    """A hub whose turns each have a bot of their own and are a person's, with managed start places."""

    def fill(self, turns, mb, grow, hold, at_once=None):
        self.waits, self.at_once, self.sent = {}, at_once, time.time()
        self.bots = [f"b{n}" for n in range(turns)]
        for bot in self.bots:
            (self.work / f"bot-{bot}").mkdir(exist_ok=True)
        (self.root / "burst.json").write_text(json.dumps(dict(mb=mb, grow=grow, hold=hold)))
        pi = self.root / "bin/pi"
        pi.write_text("#!/usr/bin/python3 -I\n" + PI)
        pi.chmod(0o755)

    def answer(self, path, body, token):
        if token.endswith("-attempt-token"):
            return super().answer(path, body, token)
        if path == "runners/assignments":
            return 200, [dict(bot=bot, runner_id="live-1", config=self.setup()) for bot in self.bots]
        if path == "runners/heartbeat":
            self.beats.append(body)
            return 200, dict(turns_at_once=self.at_once) if self.at_once else {}
        if path.endswith("/start-place"):
            attempt = path.split("/")[1]
            if attempt in self.leases:
                self.leases[attempt][1] = time.monotonic() + 30
            if "waiting" in body:
                self.waits.setdefault(attempt, []).append((time.time(), body["waiting"]))
                return 200, dict(reserved=False)
            return 200, dict(reserved=True)
        return super().answer(path, body, token)

    def send_all(self):
        with self.guard:
            self.sent = time.time()
            for bot in self.bots:
                attempt = f"turn-{bot}"
                self.turns.append(dict(id=attempt, bot=bot, token=f"{attempt}-attempt-token", lease_seconds=30,
                                       credential_vault=True, config=self.setup(), start_reservation_seconds=180,
                                       message=dict(body="Please grow.", conversation_id=f"room-{bot}",
                                                    from_actor="human:tester")))


class Watch(threading.Thread):
    """The most memory and files the runner's cgroup and the runner had, read ten times a second."""

    def __init__(self, folder, runner):
        super().__init__(daemon=True)
        self.folder, self.runner, self.over = folder, str(runner), threading.Event()
        self.anon = self.files = self.limit = self.providers = 0

    def text(self, name):
        try:
            return (self.folder / name).read_text()
        except OSError:
            return ""

    def run(self):
        while not self.over.wait(.1):
            rows = dict(row.split() for row in self.text("memory.stat").splitlines())
            self.anon = max(self.anon, int(rows.get("anon", 0)))
            running = 0
            for pid in self.text("cgroup.procs").split():
                try:
                    words = Path(f"/proc/{pid}/cmdline").read_bytes().decode().split("\0")
                    running += any(word.endswith("/bin/pi") for word in words[:3])
                    if words[0] == self.runner and "run" in words:
                        self.files = max(self.files, len(os.listdir(f"/proc/{pid}/fd")))
                        row = next(r for r in Path(f"/proc/{pid}/limits").read_text().splitlines() if "open files" in r)
                        self.limit = int(row.split()[3])
                except (OSError, StopIteration):
                    continue
            self.providers = max(self.providers, running)

    def killed(self):
        return dict(row.split() for row in self.text("memory.events").splitlines()).get("oom_kill")


def outcome(bench, watch, limit):
    """All turns ended, each once and well; what it took."""
    try:
        bench.wait(lambda: len(bench.completions) == len(bench.bots), limit, "the end of every turn")
    finally:
        watch.over.set()
        watch.join()
        peak = int(watch.text("memory.peak") or 0) >> 20
        path = bench.root / "journal/burst"
        rows = [json.loads(row) for row in path.read_text().splitlines()] if path.exists() else []
        most = max((sum(a <= began < b for a, b in rows) for began, _ in rows), default=0)
        last = max((began for began, _ in rows), default=bench.sent) - bench.sent
        whole = max((ended for _, ended in rows), default=bench.sent) - bench.sent
        reasons = {reason.rstrip("%0123456789") for said in bench.waits.values() for _, reason in said}
        note = (f"{len(rows)} of {len(bench.bots)} turns, {most} at once, {watch.providers} providers at once; peak {peak} MB, "
                f"{watch.anon >> 20} MB without file cache; the last started after {last:.1f} s, all done after {whole:.1f} s; "
                f"{len(bench.waits)} waited ({', '.join(sorted(reasons)) or 'none'}); {watch.files} of {watch.limit} open files; "
                f"OOM kills {watch.killed()}")
        print("      ", note, flush=True)
    assert all(done["outcome"] == "completed" for done in bench.completions.values()), bench.completions
    assert len(rows) == len(bench.bots) == len(bench.started) == len(set(bench.started)), (len(rows), bench.started)
    assert not bench.given, bench.given
    assert watch.killed() == "0", watch.killed()
    assert reasons <= {"computer busy: memory "}, reasons
    return note


def burst(suite, name, *properties, turns=20, mb=300, grow=6, hold=4, at_once=None, limit=600):
    folder = Path(tempfile.mkdtemp(prefix="real-os-", dir="/tmp")).resolve()
    folder.chmod(0o755)
    bench = Burst(suite.runner, folder, suite.tico)
    bench.fill(turns, mb, grow, hold, at_once)
    try:
        limited(bench, name, "MemorySwapMax=0", *properties)
        offered = bench.beat()["capacity"]
        assert offered == 20, offered
        watch = Watch(Path(f"/sys/fs/cgroup/system.slice/{name}.service"), suite.runner)
        watch.start()
        bench.send_all()
        note = outcome(bench, watch, limit)
        halted(bench, name)
        assert not bench.errors, bench.errors[:2]
        return note
    except Exception:
        bench.explain()
        raise
    finally:
        subprocess.run(["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "stop", name], capture_output=True)
        bench.close()


def service_2gb(suite):
    """20 turns of 300 MB in a service that may use 2 GB."""
    return burst(suite, "real-burst-two", "MemoryMax=2G")


def service_1gb(suite):
    """The same in 1 GB."""
    return burst(suite, "real-burst-one", "MemoryMax=1G", limit=900)


def roomy(suite):
    """On a computer with room, 20 small turns run together and none waits."""
    note = burst(suite, "real-burst-roomy", "MemoryMax=12G", mb=10, grow=1, hold=30)
    assert "20 at once" in note and "0 waited" in note, note
    return note


def files(suite):
    """35 turns at once with the 256 open files macOS gives a service."""
    note = burst(suite, "real-burst-files", "MemoryMax=14G", "LimitNOFILE=256", turns=35, mb=10, grow=1, hold=30, at_once=40)
    assert "35 at once" in note, note
    return note


def container_2gb(suite):
    """20 turns of 300 MB in a container that may use 2 GB."""
    folder = Path(tempfile.mkdtemp(prefix="real-os-", dir="/tmp")).resolve()
    folder.chmod(0o755)
    bench = Burst(suite.runner, folder, suite.tico)
    bench.fill(20, 300, 6, 4)
    name = "real-burst"
    mounts = [folder, suite.runner.parent, *([suite.tico] if suite.tico else [])]
    try:
        bench.start(prefix=["/usr/bin/docker", "run", "--rm", "--init", "--name", name, "--network", "host", "--memory", "2g",
                            "--memory-swap", "2g", "--user", f"{os.getuid()}:{os.getgid()}", "--workdir", folder,
                            "--volume", "/usr:/usr:ro", "--volume", "/etc:/etc:ro",
                            *(word for path in mounts for word in ("--volume", f"{path}:{path}")), "ubuntu:24.04"])
        offered = bench.beat(120)["capacity"]
        assert offered == 20, offered
        ident = call("docker", "inspect", "--format", "{{.Id}}", name).stdout.strip()
        watch = Watch(Path(f"/sys/fs/cgroup/system.slice/docker-{ident}.scope"), suite.runner)
        watch.start()
        bench.send_all()
        note = outcome(bench, watch, 600)
        call("docker", "stop", "--time", "60", name)
        bench.process.wait(60)
        bench.process = None
        assert not bench.errors, bench.errors[:2]
        return note
    except Exception:
        bench.explain()
        raise
    finally:
        subprocess.run(["/usr/bin/docker", "rm", "-f", name], capture_output=True)
        bench.close()


if __name__ == "__main__":
    suite().run(roomy, files, service_2gb, container_2gb, service_1gb)
