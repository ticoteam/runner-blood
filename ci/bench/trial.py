"""One hosted worker's share of the benchmark: every build, in this worker's order.

Usage: trial.py WORKER BUILDS OUT. BUILDS/LABEL holds `runner`, `build.json` and,
for a Rust build, `source`. A trial that loses, repeats or reorders anything is
recorded as failed and gives no numbers, and the worker exits with an error."""
from contextlib import contextmanager
import itertools
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import traceback

sys.dont_write_bytecode = True
import hub as stand_in  # noqa: E402
from hub import Hub, attempt, check, now, pieces, rank  # noqa: E402

HERE = Path(__file__).resolve().parent
INTERVAL = 10_000_000
# Turns at once, waves of them, fragments a turn. One turn alone gives a single
# first text, so it runs several times.
SIZES = {1: (5, 400), 10: (2, 800), 30: (1, 1500)}
TOOL_EVERY = {"text": 0, "tools": 50}
CELLS = [(size, kind) for kind in ("text", "tools") for size in SIZES]
IDLE_SECONDS, OLD_TURNS, OLD_EVENTS = 180, 4000, 60


def orders(count):
    """Sequences in which every build takes every place equally often and follows every other equally often."""
    if count <= 3:
        return list(itertools.permutations(range(count)))
    first = [0]
    for step in range(1, count):
        first.append((first[-1] + (step if step % 2 else -step)) % count)
    rows = [[(place + shift) % count for place in first] for shift in range(count)]
    return rows + [row[::-1] for row in rows] if count % 2 else rows


def until(ready, seconds, what, runner=None):
    end = time.monotonic() + seconds
    while not ready():
        assert runner is None or runner.poll() is None, f"the runner exited with {runner.returncode} before {what}"
        assert time.monotonic() < end, f"timed out waiting for {what}"
        time.sleep(.01)


class Computer:
    """One registration with its bots, state and stand-in provider, and the runner process that serves it."""

    def __init__(self, build, bots, plan, scratch):
        self.build, self.plan = build, plan
        self.root = Path(tempfile.mkdtemp(prefix="bench-", dir=scratch))
        self.turns = self.root / "turns"
        for name in ("home/.codex", "bin", "config", "turns", "tmp"):
            (self.root / name).mkdir(parents=True)
        self.pi = self.root / "bin/pi"
        shutil.copy(scratch / "pi", self.pi)
        names = [f"bench{i:02d}" for i in range(bots)]
        for bot in names:
            folder = self.root / f"projects/bot-{bot}"
            folder.mkdir(parents=True)
            (folder / "AGENTS.md").write_text(f"# {bot}\n\nAnswer the Acme team.\n")
            (folder / "bot.yaml").write_text(f"name: {bot}\nruntime: pi\nmodel: kimi-k3\n")
        (self.turns / "plan").write_text("{} {} {}\n".format(*plan))
        self.hub = Hub(names)
        self.state = self.root / f"config/state-{stand_in.RUNNER}"
        self.config = self.root / "config/runner.json"
        self.config.write_text(json.dumps(dict(
            url=self.hub.url, token=stand_in.TOKEN, runner_id=stand_in.RUNNER, label="Bench",
            projects_dir=str(self.root / "projects"), capacity=40, capacity_auto=True, claim_work=True)))
        self.config.chmod(0o600)
        self.log = self.root / "runner.log"
        self.process, self.probe, self.launched, self.heard = None, None, 0, (0, 0, 0)

    def launch(self):
        source = self.build["folder"] / "source"
        env = dict(HOME=str(self.root / "home"), CODEX_HOME=str(self.root / "home/.codex"), TMPDIR=str(self.root / "tmp"),
                   PATH=f"{self.pi.parent}:/usr/bin:/bin:/usr/sbin:/sbin", USER=os.environ.get("USER", "runner"),
                   LOGNAME=os.environ.get("USER", "runner"), LANG="C.UTF-8", TICO_UPDATE_CHECK="off")
        if self.build["kind"] == "rust":
            env["TICO_ROOT"] = str(source)
        self.heard = len(self.hub.beats), len(self.hub.claims), self.hub.streams
        with self.log.open("a") as log:
            self.launched = now()
            self.process = subprocess.Popen([self.build["folder"] / "runner", "--config", self.config, "run"], env=env,
                                            cwd=source if self.build["kind"] == "rust" else self.root,
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)

    def watch(self):
        self.probe = subprocess.Popen(["sudo", "-n", sys.executable, "-B", HERE / "probe.py", str(self.process.pid),
                                       self.pi], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.probe.stdout.readline() == "ready\n", "the probe did not start"

    def mark(self):
        self.probe.stdin.write("mark\n")
        self.probe.stdin.flush()
        return json.loads(self.probe.stdout.readline())

    def samples(self):
        self.probe.stdin.write("stop\n")
        self.probe.stdin.flush()
        rows = json.loads(self.probe.stdout.readline())
        self.probe.wait(20)
        self.probe = None
        return rows

    def settled(self, seconds=60):
        """Connected, heard from and asking for work, since the last launch."""
        hub, (beats, claims, streams) = self.hub, self.heard
        until(lambda: len(hub.beats) > beats and len(hub.claims) > claims and hub.streams > streams, seconds,
              "the first heartbeat, claim and stream", self.process)
        ready = lambda: len(hub.ready_bots) == len(hub.bots) and all(row.get("ready") for row in hub.ready_bots.values())
        end = time.monotonic() + 20
        while not ready() and time.monotonic() < end:
            time.sleep(.05)
        time.sleep(2)
        return bool(ready())

    def go(self, name):
        """Let the providers of one wave write, from the same moment."""
        staged = self.turns / "go.part"
        staged.write_text(f"{now() + 200_000_000}\n")
        staged.rename(self.turns / f"go-{name}")

    def wave(self, name, size, wait=60):
        """Offer one wave, wait until each of its providers has its prompt, then let them all write."""
        ids = [f"{name}t{i:02d}" for i in range(size)]
        self.hub.offer([attempt(aid, bot, self.turns) for aid, bot in zip(ids, self.hub.bots, strict=False)])
        until(lambda: all((self.turns / f"ready-{aid}").exists() for aid in ids) or self.hub.errors, wait,
              f"the providers of {name}", self.process)
        self.go(name)
        return ids

    def finished(self, ids, wait):
        until(lambda: self.hub.errors or all(self.hub.turns[aid]["completed"] and (self.turns / f"stamps-{aid}").exists()
                                             for aid in ids), wait, "the completions", self.process)
        assert not self.hub.errors, self.hub.errors[:3]

    def stop(self):
        begin = now()
        self.process.send_signal(signal.SIGTERM)
        code = self.process.wait(45)
        assert code == 0, f"the runner stopped with {code}"
        return (now() - begin) / 1e6

    def close(self):
        if self.probe:
            self.probe.communicate(timeout=20)
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self.hub.close()


@contextmanager
def computer(build, bots, plan, scratch):
    made = Computer(build, bots, plan, scratch)
    try:
        yield made
    except BaseException:
        turns = {aid: (row["started"] > 0, row["last"], row["completed"] > 0) for aid, row in made.hub.turns.items()}
        print("hub errors", made.hub.errors[:3], "\nroutes", dict(made.hub.routes), "\nturns", turns, "\nready bots",
              str(made.hub.ready_bots)[:600], "\nrunner log\n" + made.log.read_text(errors="replace")[-3000:], flush=True)
        raise
    finally:
        made.close()


def burst(build, scratch, size, kind):
    """Turns at once, streaming as a model does, from the push of the work to the last completion."""
    waves, fragments = SIZES[size]
    plan = (fragments, INTERVAL, TOOL_EVERY[kind])
    with computer(build, size, plan, scratch) as c:
        c.launch()
        c.watch()
        said_ready = c.settled()
        idle = c.mark()
        bystander = subprocess.Popen([sys.executable, "-B", HERE / "hub.py", str(c.hub.server_port)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        served, begin = len(c.hub.served), now()
        hub_cpu, rows, ids = time.process_time(), [], []
        for number in range(waves):
            wave = c.wave(f"w{number}", size)
            c.finished(wave, 30 + fragments * INTERVAL / 1e9 * 2)
            ids += wave
        hub_cpu, end = time.process_time() - hub_cpu, now()
        done = c.mark()
        pings = [ms for at, ms in json.loads(bystander.communicate(timeout=20)[0]) if begin <= at <= end]
        time.sleep(2)
        after = c.mark()
        samples = c.samples()
        rows = [check(aid, c.hub.turns[aid], c.turns / f"stamps-{aid}", plan) for aid in ids]
        assert len(c.hub.turns) == len(ids) == size * waves, "the wrong number of turns"
        stop_ms = c.stop()
        assert not c.hub.errors, c.hub.errors[:3]
        asked = [min(c.hub.turns[f"w{n}t{i:02d}"]["asked"] for i in range(size)) - c.hub.pushed[n][0] for n in range(waves)]
        routes = dict(c.hub.routes)

    turns = len(rows)
    # Streaming alone: every provider writes and none has ended, so all of the
    # processor time in between is the runner's own.
    streams = []
    for number in range(waves):
        mine = rows[number * size:(number + 1) * size]
        first, last = max(row["began"] for row in mine), min(row["last"] for row in mine)
        inside = [row for row in samples if first <= row["at"] <= last]
        if len(inside) > 5:
            a, b = inside[0], inside[-1]
            streams.append((b["cpu_ms"] - a["cpu_ms"], (b["at"] - a["at"]) / 1e6, b["busy"] - a["busy"], b["whole"] - a["whole"]))
    peak = [row for row in samples if "pss_kib" in row and begin <= row["at"] <= end]
    text = [value for row in rows for value in row["text"]]
    tool = [value for row in rows for value in row["tool"]]
    late = [value for row in rows for value in row["late"]]
    held = [ms / 1e6 for at, ms in c.hub.served[served:] if at <= end]
    # Whatever the runner's processes used from the push to the last completion.
    # Providers that have already ended are in the runner's child time: take them out.
    whole_cpu = done["cpu_ms"] + done["gone_ms"] - idle["cpu_ms"] - idle["gone_ms"]
    ended = max(0, turns - done["providers"]) / turns * sum(row["provider_cpu"] for row in rows)
    synced = None if done["syncs"] is None else sum(done["syncs"].values()) - sum(idle["syncs"].values())
    events = sum(turn["last"] for turn in c.hub.turns.values())
    return dict(
        size=size, scenario=kind, turns=turns, fragments=len(text), tool_events=len(tool), said_ready=said_ready,
        metrics=dict(
            first_p50_ms=rank([row["first"] for row in rows], 50), first_p95_ms=rank([row["first"] for row in rows], 95),
            text_p50_ms=rank(text, 50), text_p95_ms=rank(text, 95), tool_p95_ms=rank(tool, 95) if tool else None,
            ending_p95_ms=rank([row["ending"] for row in rows], 95),
            work_to_claim_ms=statistics.median(asked) / 1e6,
            claim_to_provider_p50_ms=rank([row["spawn"] for row in rows], 50),
            claim_to_provider_p95_ms=rank([row["spawn"] for row in rows], 95),
            claim_to_provider_alone_p50_ms=rank([row["spawn_alone"] for row in rows], 50),
            claim_to_provider_alone_p95_ms=rank([row["spawn_alone"] for row in rows], 95),
            admission_requests=sum(row["asked"] for row in rows) / turns,
            claim_to_prompt_p95_ms=rank([row["prompt"] for row in rows], 95),
            uploads_per_turn=sum(row["uploads"] for row in rows) / turns, events_per_turn=events / turns,
            syncs_per_turn=None if synced is None else synced / turns,
            written_kib_per_turn=(done["written"] - idle["written"]) / 1024 / turns,
            streaming_cpu_percent=100 * sum(row[0] for row in streams) / sum(row[1] for row in streams),
            cpu_ms_per_turn=(whole_cpu - ended) / turns,
            idle_pss_mib=idle["pss_kib"] / 1024, peak_pss_mib=max(row["pss_kib"] for row in peak) / 1024,
            after_pss_mib=after["pss_kib"] / 1024, kept_providers=after["providers"],
            peak_total_pss_mib=max(row["pss_kib"] + row["provider_pss_kib"] for row in peak) / 1024,
            after_total_pss_mib=(after["pss_kib"] + after["provider_pss_kib"]) / 1024, idle_descriptors=idle["descriptors"], idle_threads=idle["threads"],
            peak_descriptors=max(row["descriptors"] for row in peak), peak_threads=max(row["threads"] for row in peak),
            stop_ms=stop_ms),
        harness=dict(
            ping_p95_ms=rank(pings, 95), ping_max_ms=max(pings), held_p95_ms=rank(held, 95), held_max_ms=max(held),
            hub_cpu_percent=100 * hub_cpu / ((end - begin) / 1e9), late_p95_ms=rank(late, 95), late_max_ms=max(late),
            blocked_ms=max(row["blocked"] for row in rows),
            machine_busy_percent=100 * sum(row[2] for row in streams) / sum(row[3] for row in streams),
            provider_cpu_ms_per_turn=sum(row["provider_cpu"] for row in rows) / turns),
        sent_again=sum(row["again"] for row in rows), first_each_ms=[round(row["first"], 3) for row in rows],
        spawn_each_ms=[round(row["spawn"], 3) for row in rows], syncs=done["syncs"], programs=done["programs"],
        routes=routes, duration_ms=(end - begin) / 1e6)


def warm(build, scratch):
    """Run once and record nothing: the first start on a new machine reads everything from a cold disk."""
    with computer(build, 1, (20, INTERVAL, 0), scratch) as c:
        c.launch()
        c.settled()
        c.finished(c.wave("w0", 1), 30)
        time.sleep(2)
        c.stop()


def cold(build, scratch):
    """A new registration with one turn already waiting. The hub gives it out once the computer reports its bot ready."""
    plan = (20, INTERVAL, 0)
    with computer(build, 1, plan, scratch) as c:
        c.hub.offer([attempt("w0t00", "bench00", c.turns)])
        c.launch()
        until(lambda: (c.turns / "ready-w0t00").exists(), 60, "the first provider", c.process)
        c.go("w0")
        c.finished(["w0t00"], 30)
        row = check("w0t00", c.hub.turns["w0t00"], c.turns / "stamps-w0t00", plan)
        turn = c.hub.turns["w0t00"]
        c.stop()
        return dict(cold_heartbeat_ms=(c.hub.beats[0] - c.launched) / 1e6, cold_claim_ms=(turn["asked"] - c.launched) / 1e6,
                    cold_provider_ms=(turn["claimed"] - c.launched) / 1e6 + row["spawn"])


def grow(path):
    """Fill the runner's own database with settled turns, all copies of one it really ran."""
    with sqlite3.connect(path) as db:
        names = [row[1] for row in db.execute("PRAGMA table_info(attempts)")]
        model = dict(zip(names, db.execute("SELECT * FROM attempts").fetchone(), strict=True))
        columns, holes = ",".join(names), ",".join("?" * len(names))
        old = lambda i: f"old-{i:06d}"
        db.executemany(f"INSERT INTO attempts({columns}) VALUES({holes})", (
            [(value.replace("w0t00", old(i)) if isinstance(value, str) else value) for value in model.values()]
            for i in range(OLD_TURNS)))
        body = json.dumps(dict(text="An answer from an earlier day. " * 12, delta_kind="text"))
        db.executemany("INSERT INTO events(attempt_id,seq,kind,payload) VALUES(?,?,?,?)", (
            (old(i), seq, "delta", body) for i in range(OLD_TURNS) for seq in range(1, OLD_EVENTS + 1)))
        phase = model.get("phase")
    db.close()
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    return phase


def crash(build, scratch):
    """Killed with ten turns streaming and a large database, then started again."""
    plan = (1000, INTERVAL, 50)
    with computer(build, 11, plan, scratch) as c:
        c.launch()
        c.settled()
        c.finished(c.wave("w0", 1), 60)
        c.stop()
        path = c.state / "runner.sqlite"
        phase = grow(path)
        size = path.stat().st_size

        c.launch()
        c.settled()
        ids = c.wave("w1", 10)
        time.sleep(4)
        c.process.kill()
        c.process.wait()
        # The providers find their pipes closed and end by themselves.
        time.sleep(1.5)
        before = {aid: c.hub.turns[aid]["last"] for aid in ids}
        beats, claims = len(c.hub.beats), len(c.hub.claims)
        c.hub.offer([attempt("w2t10", "bench10", c.turns)])
        c.launch()
        until(lambda: len(c.hub.claims) > claims and len(c.hub.beats) > beats, 90, "the claim after the crash", c.process)
        until(lambda: (c.turns / "ready-w2t10").exists(), 60, "a provider after the crash", c.process)
        claim, beat = c.hub.claims[claims], c.hub.beats[beats]
        until(lambda: all(c.hub.turns[aid]["completed"] for aid in ids), 90, "an ending for every cut turn", c.process)
        settled = max(c.hub.turns[aid]["completed"] for aid in ids)
        outcomes, held = {}, 0
        for aid in ids:
            turn = c.hub.turns[aid]
            text = "".join(payload["text"] for _, kind, payload in turn["events"] if kind == "delta")
            assert "".join(pieces(aid, plan[0])).startswith(text), f"{aid}: the text before the crash is not a clean beginning"
            assert text, f"{aid}: nothing arrived before the crash"
            outcome = turn["completion"]["outcome"]
            outcomes[outcome] = outcomes.get(outcome, 0) + 1
            held += turn["last"] - before[aid]
        assert not c.hub.errors, c.hub.errors[:3]
        c.go("w2")
        c.finished(["w2t10"], 60)
        check("w2t10", c.hub.turns["w2t10"], c.turns / "stamps-w2t10", plan)
        c.stop()
        after = path.stat().st_size
        return dict(crash_claim_ms=(claim - c.launched) / 1e6, crash_heartbeat_ms=(beat - c.launched) / 1e6,
                    crash_turn_claimed_ms=(c.hub.turns["w2t10"]["claimed"] - c.launched) / 1e6,
                    crash_settled_ms=(settled - c.launched) / 1e6, database_mib=size / 2**20,
                    database_after_mib=after / 2**20, old_phase=phase, outcomes=outcomes, events_after_crash=held)


def idle(builds, scratch):
    """Every build at once on one quiet machine, each with thirty bots, its own hub and nothing to do."""
    made = []
    try:
        for build in builds:
            made.append(Computer(build, 30, (1, INTERVAL, 0), scratch))
            made[-1].launch()
        for c in made:
            c.settled()
            c.watch()
        time.sleep(30)
        first = [c.mark() for c in made]
        routes = [dict(c.hub.routes) for c in made]
        time.sleep(IDLE_SECONDS)
        last = [c.mark() for c in made]
        found = {}
        for c, a, b, before in zip(made, first, last, routes, strict=True):
            c.samples()
            seconds = (b["at"] - a["at"]) / 1e9
            used = b["cpu_ms"] + b["gone_ms"] - a["cpu_ms"] - a["gone_ms"]
            requests = {name: count - before.get(name, 0) for name, count in c.hub.routes.items() if count != before.get(name, 0)}
            found[c.build["label"]] = dict(
                idle_cpu_percent=used / seconds / 10, idle_30_pss_mib=b["pss_kib"] / 1024, idle_30_threads=b["threads"],
                idle_30_descriptors=b["descriptors"], idle_requests_per_minute=sum(requests.values()) / seconds * 60,
                idle_syncs_per_minute=None if b["syncs"] is None else
                (sum(b["syncs"].values()) - sum(a["syncs"].values())) / seconds * 60,
                requests=requests, programs=b["programs"])
            c.stop()
            assert not c.hub.errors, c.hub.errors[:3]
        return found
    finally:
        for c in made:
            c.close()


def main():
    worker, folder, out = int(sys.argv[1]), Path(sys.argv[2]).resolve(), Path(sys.argv[3])
    config = json.loads((HERE.parent / "bench.json").read_text())
    builds = [dict(build, folder=folder / build["label"]) for build in config["builds"]]
    scratch = Path(tempfile.mkdtemp(prefix="bench-", dir=os.environ["RUNNER_TEMP"]))
    subprocess.run(["cc", "-O2", "-Wall", "-o", scratch / "pi", HERE / "pi.c"], check=True)
    # Python hands its lock over every five milliseconds by default, which is
    # longer than most of what is measured here.
    sys.setswitchinterval(.0002)
    out.mkdir(parents=True, exist_ok=True)
    cpu = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text())
    print("worker", worker, platform.release(), cpu and cpu[1], os.cpu_count(), "processors", flush=True)
    rows, failed, plans = [], 0, orders(len(builds))

    def run(name, build, work, **fields):
        nonlocal failed
        row = dict(worker=worker, build=build, kind=name, cpu=cpu and cpu[1], at=time.time(), **fields)
        begin = time.monotonic()
        try:
            row |= work()
        except Exception as error:
            failed += 1
            traceback.print_exc()
            row["failed"] = str(error)[:800] or repr(error)
        rows.append(row)
        (out / f"worker-{worker}.json").write_text(json.dumps(rows, indent=1))
        shown = {name: round(value, 2) for name, value in row.get("metrics", {}).items() if value is not None}
        print(f"{name} {build} {fields} {time.monotonic() - begin:.0f}s", row.get("failed") or shown or "", flush=True)

    for build in builds:
        run("warm", build["label"], lambda: warm(build, scratch) or {})
    for turn in range(config["passes"]):
        for number, (size, kind) in enumerate(CELLS):
            order = list(plans[(worker + number) % len(plans)])
            for place, index in enumerate(order[::-1] if turn % 2 else order):
                build = builds[index]
                run("burst", build["label"], lambda: burst(build, scratch, size, kind), place=place, turn=turn)
    for again in range(3):
        for index in plans[(worker + again) % len(plans)]:
            run("cold", builds[index]["label"], lambda: cold(builds[index], scratch))
    for index in plans[worker % len(plans)]:
        run("crash", builds[index]["label"], lambda: crash(builds[index], scratch))
    whole = {}
    run("idle", "all", lambda: whole.update(idle([builds[i] for i in plans[worker % len(plans)]], scratch)) or {})
    for label, row in whole.items():
        rows.append(dict(worker=worker, build=label, kind="idle", **row))
    (out / f"worker-{worker}.json").write_text(json.dumps(rows, indent=1))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
