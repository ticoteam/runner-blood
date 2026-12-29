"""Working measurements for one branch, on one machine. Usage: probe.py BUILDS OUT.

It borrows the benchmark's hub, provider and trials. `trace` runs each build
under strace, to show what a start, a claim and a stop wait for."""
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import traceback

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "bench"))
sys.dont_write_bytecode = True
import trial  # noqa: E402
from hub import attempt, now  # noqa: E402

DELAY_MS = 0


class Computer(trial.Computer):
    """The benchmark's computer, a delay to its hub if asked for, and a stop timed without Python's polling wait."""

    def __init__(self, *rest):
        super().__init__(*rest)
        self.link = None
        if DELAY_MS:
            self.link = subprocess.Popen([sys.executable, "-B", HERE / "link.py", str(self.hub.server_port), str(DELAY_MS)],
                                         stdout=subprocess.PIPE, text=True)
            config = json.loads(self.config.read_text())
            config["url"] = f"http://127.0.0.1:{int(self.link.stdout.readline())}"
            self.config.write_text(json.dumps(config))

    def stop(self):
        begin = now()
        self.process.terminate()
        assert self.process.wait() == 0, "the runner failed to stop cleanly"
        return (now() - begin) / 1e6

    def close(self):
        super().close()
        if self.link:
            self.link.kill()
            self.link.wait()


trial.Computer = Computer
ROWS = ["work_to_claim_ms", "first_p50_ms", "first_p95_ms", "tool_p95_ms", "text_p50_ms", "text_p95_ms", "ending_p95_ms",
        "uploads_per_turn", "events_per_turn", "syncs_per_turn", "streaming_cpu_percent", "cpu_ms_per_turn", "stop_ms", "hub_cpu_percent",
        "claim_to_provider_p50_ms", "claim_to_provider_p95_ms", "claim_to_prompt_p95_ms", "peak_pss_mib", "idle_pss_mib"]


def traced(build, out, scratch):
    """The same runner behind strace, which attaches from outside so that the process keeps its number."""
    folder = scratch / f"traced-{build['label']}"
    folder.mkdir(exist_ok=True)
    script = folder / "runner"
    script.write_text("#!/bin/sh\nexec /usr/bin/strace -D -f -ttt -T -s 100 "
                      f"-o {out}.$$ {build['folder']}/runner \"$@\"\n")
    script.chmod(0o755)
    source = build["folder"] / "source"
    if source.exists() and not (folder / "source").exists():
        (folder / "source").symlink_to(source.resolve())
    return dict(build, folder=folder)


def looked(build, out, scratch):
    """One start with a turn waiting, one claim while idle and one stop, with the times the hub saw."""
    made = traced(build, out / f"strace-{build['label']}", scratch)
    zero = time.time_ns() - now()

    def at(ns):
        return round((ns + zero) / 1e9, 6)

    with trial.computer(made, 10, (100, trial.INTERVAL, 50), scratch) as c:
        c.hub.offer([attempt("w0t00", "bench00", c.turns)])
        c.launch()
        trial.until(lambda: (c.turns / "ready-w0t00").exists(), 60, "the first provider", c.process)
        c.go("w0")
        c.finished(["w0t00"], 30)
        c.settled()
        c.hub.offer([attempt("w1t00", "bench00", c.turns)])
        trial.until(lambda: (c.turns / "ready-w1t00").exists(), 60, "the second provider", c.process)
        c.go("w1")
        c.finished(["w1t00"], 30)
        time.sleep(2)
        stopping = now()
        c.process.terminate()
        c.process.wait(45)
        stopped = now()
        return dict(launched=at(c.launched), claims=[at(x) for x in c.hub.claims], beats=[at(x) for x in c.hub.beats],
                    pushed=[at(x[0]) for x in c.hub.pushed], stopping=at(stopping), stopped=at(stopped))


def main():
    folder, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    out.mkdir(parents=True)
    words = [line.split() for line in (HERE / "probe.txt").read_text().splitlines() if line and line[0] != "#"]
    cells = next(row[1:] for row in words if row[0] == "cells")
    labels = ["rust"] + [row[0] for row in words if row[0] != "cells"]
    builds = [dict(label=label, kind="rust" if label == "rust" else "blood", folder=folder / label) for label in labels]
    scratch = Path(tempfile.mkdtemp(prefix="probe-", dir=os.environ["RUNNER_TEMP"]))
    subprocess.run(["cc", "-O2", "-Wall", "-o", scratch / "pi", HERE / "bench/pi.c"], check=True)
    sys.setswitchinterval(.0002)
    found, failed = [], 0

    def run(name, build, work, *rest):
        nonlocal failed
        try:
            row = work(build, *rest) or {}
            row.get("metrics", {}).update(hub_cpu_percent=row.get("harness", {}).get("hub_cpu_percent"))
        except Exception as error:
            failed += 1
            traceback.print_exc()
            row = dict(failed=str(error)[:400])
        found.append(dict(cell=name, build=build["label"], **row))
        (out / "probe.json").write_text(json.dumps(found, indent=1))
        return row

    def table(name, columns, names):
        print(f"\n{name}\n{'':26}" + "".join(f"{label:>12}" for label in columns))
        for key in names:
            values = [columns[label].get(key) for label in columns]
            print(f"{key:26}" + "".join(f"{'-' if v is None else format(v, '.2f'):>12}" for v in values), flush=True)

    global DELAY_MS
    for number, cell in enumerate(cells):
        order = builds[number % len(builds):] + builds[:number % len(builds)]
        far, place = cell.startswith("remote-"), cell.removeprefix("remote-")
        DELAY_MS = 20 if far else 0
        kind, _, rest = place.partition(":")
        if kind == "warm":
            for build in order:
                run(cell, build, trial.warm, scratch)
        elif kind == "burst":
            size, scenario = rest.split(":")
            rows = {b["label"]: run(cell, b, trial.burst, scratch, int(size), scenario).get("metrics", {}) for b in order}
            table(cell, {label: rows[label] for label in labels}, ROWS)
        elif kind in ("cold", "crash"):
            rows = {label: [] for label in labels}
            for again in range(5 if kind == "cold" else 2):
                for build in order if again % 2 else order[::-1]:
                    row = run(cell, build, getattr(trial, kind), scratch)
                    if "failed" not in row:
                        rows[build["label"]].append(row)
            names = [key for key in max(rows.values(), key=len)[0] if key.endswith("_ms")]
            table(cell, {label: {key: statistics.median(row[key] for row in good) for key in names} if good else {}
                         for label, good in rows.items()}, names)
        elif kind == "trace":
            for build in builds:
                print("trace", build["label"], json.dumps(run(cell, build, looked, out, scratch)), flush=True)
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
