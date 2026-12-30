"""What another allocator costs and saves the released (musl) Rust runner: every build in turn on one machine.

Usage: proof.py BUILDS OUT ROUNDS. BUILDS/LABEL holds `runner` and `source`. It runs the benchmark's own bursts
(ci/bench/trial.py), several waves of turns at once, and compares each build with the first, round by round. A busy computer has one more process a CPU that only counts."""
from contextlib import contextmanager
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
sys.path.insert(0, str(HERE.parent / "bench"))
import trial  # noqa: E402

LABELS = ["musl", "mimalloc", "glibc"]
CELLS = [(30, "text", False), (30, "text", True)]
trial.SIZES = {30: (4, 600)}
# The first wave meets a runner that has just started; the others one that has worked.
WAVES = [("cold", slice(0, 1)), ("warm", slice(1, None))]
SHOWN = [(f"{at}_{name}_p{share}_ms", f"{title}, {'first wave' if at == 'cold' else 'later waves'}, p{share}, ms")
         for name, title in (("spawn", "Claim to provider"), ("first", "First text")) for at, _ in WAVES for share in (50, 95)] + [
         ("cold_heartbeat_ms", "Start to first heartbeat, ms"), ("cold_provider_ms", "Start to provider, one turn waiting, ms"),
         ("peak_pss_mib", "Peak memory, MiB"), ("after_pss_mib", "End memory, MiB"),
         ("cpu_ms_per_turn", "CPU a turn, ms"), ("streaming_cpu_percent", "CPU while streaming, %"),
         ("text_p50_ms", "All text p50, ms"), ("text_p95_ms", "All text p95, ms"),
         ("first_p95_ms", "First text p95, ms"), ("work_to_claim_ms", "Work to claim, ms"), ("claim_to_provider_p50_ms", "Claim to provider p50, ms"),
         ("claim_to_provider_p95_ms", "Claim to provider p95, ms")]


@contextmanager
def others(busy):
    """The rest of a computer that has as much work as it has processors."""
    hogs = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(os.cpu_count() if busy else 0)]
    try:
        yield
    finally:
        for hog in hogs:
            hog.kill()
            hog.wait()


def table(rows):
    for size, kind, busy in CELLS:
        rounds = [row for row in rows if (row["size"], row["kind"], row["busy"]) == (size, kind, busy)]
        whole = [turn for turn in sorted({row["round"] for row in rounds})
                 if sum(row["round"] == turn for row in rounds) == len(LABELS)]
        print(f"\n### {size} turns at once, {kind}{', busy computer' if busy else ''}, {len(whole)} rounds\n")
        print("Median of the rounds; in brackets the median difference from the first in the same round, and in how many rounds it was higher.\n")
        print("| | " + " | ".join(LABELS) + " |\n|---|" + "---:|" * len(LABELS))
        found = {(row["round"], row["build"]): row["metrics"] for row in rounds}
        for name, title in SHOWN:
            cells = []
            for label in LABELS:
                values = [found[turn, label][name] for turn in whole]
                cell = f"{statistics.median(values):.2f}"
                if label != LABELS[0]:
                    apart = [found[turn, label][name] - found[turn, LABELS[0]][name] for turn in whole]
                    cell += f" ({statistics.median(apart):+.2f}, {sum(value > 0 for value in apart)}/{len(whole)})"
                else:
                    cell += f" [{min(values):.2f} to {max(values):.2f}]"
                cells.append(cell)
            print(f"| {title} | " + " | ".join(cells) + " |")


def main():
    folder, out, rounds = Path(sys.argv[1]).resolve(), Path(sys.argv[2]), int(sys.argv[3])
    builds = [dict(label=label, kind="rust", folder=folder / label) for label in LABELS]
    scratch = Path(tempfile.mkdtemp(prefix="allocators-", dir=os.environ["RUNNER_TEMP"]))
    subprocess.run(["cc", "-O2", "-Wall", "-o", scratch / "pi", HERE.parent / "bench/pi.c"], check=True)
    sys.setswitchinterval(.0002)
    rows, failed, plans = [], 0, trial.orders(len(builds))
    for build in builds:
        trial.warm(build, scratch)
    for turn in range(rounds):
        for number, (size, kind, busy) in enumerate(CELLS):
            for index in plans[(turn + number) % len(plans)]:
                begin, label = time.monotonic(), builds[index]["label"]
                try:
                    with others(busy):
                        found = trial.burst(builds[index], scratch, size, kind)
                        found["metrics"] |= trial.cold(builds[index], scratch)
                    for name in ("spawn", "first"):
                        each = found[f"{name}_each_ms"]
                        waves = [each[at:at + size] for at in range(0, len(each), size)]
                        for at, which in WAVES:
                            values = [value for wave in waves[which] for value in wave]
                            for share in (50, 95):
                                found["metrics"][f"{at}_{name}_p{share}_ms"] = trial.rank(values, share)
                except Exception:
                    failed += 1
                    traceback.print_exc()
                    continue
                rows.append(dict(round=turn, build=label, size=size, kind=kind, busy=busy, metrics=found["metrics"], harness=found["harness"]))
                out.write_text(json.dumps(rows, indent=1))
                print(turn, size, kind, "busy" if busy else "free", label, f"{time.monotonic() - begin:.0f}s",
                      {name: round(found["metrics"][name], 2) for name, _ in SHOWN}, flush=True)
    table(rows)
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
