"""What a cap on glibc's arenas costs and saves the Rust runner: every build in turn on one machine.

Usage: proof.py BUILDS OUT ROUNDS. BUILDS/LABEL holds `runner` and `source`. It runs the benchmark's own bursts
(ci/bench/trial.py), several waves of turns at once, and compares each build with the first, round by round."""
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

LABELS = ["none", "one", "two", "musl"]
CELLS = [(20, "tools"), (30, "text")]
trial.SIZES = {20: (4, 600), 30: (4, 600)}
SHOWN = [("peak_pss_mib", "Peak memory, MiB"), ("after_pss_mib", "End memory, MiB"),
         ("cpu_ms_per_turn", "CPU a turn, ms"), ("streaming_cpu_percent", "CPU while streaming, %"),
         ("text_p50_ms", "All text p50, ms"), ("text_p95_ms", "All text p95, ms"),
         ("first_p95_ms", "First text p95, ms"), ("claim_to_provider_p50_ms", "Claim to provider p50, ms"),
         ("claim_to_provider_p95_ms", "Claim to provider p95, ms")]


def table(rows):
    for size, kind in CELLS:
        rounds = [row for row in rows if (row["size"], row["kind"]) == (size, kind)]
        whole = [turn for turn in sorted({row["round"] for row in rounds})
                 if sum(row["round"] == turn for row in rounds) == len(LABELS)]
        print(f"\n### {size} turns at once, {kind}, {len(whole)} rounds\n")
        print("Median of the rounds; in brackets the median difference from no cap in the same round, and in how many rounds it was higher.\n")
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
    scratch = Path(tempfile.mkdtemp(prefix="arenas-", dir=os.environ["RUNNER_TEMP"]))
    subprocess.run(["cc", "-O2", "-Wall", "-o", scratch / "pi", HERE.parent / "bench/pi.c"], check=True)
    sys.setswitchinterval(.0002)
    rows, failed, plans = [], 0, trial.orders(len(builds))
    for build in builds:
        trial.warm(build, scratch)
    for turn in range(rounds):
        for number, (size, kind) in enumerate(CELLS):
            for index in plans[(turn + number) % len(plans)]:
                begin, label = time.monotonic(), builds[index]["label"]
                try:
                    found = trial.burst(builds[index], scratch, size, kind)
                except Exception:
                    failed += 1
                    traceback.print_exc()
                    continue
                rows.append(dict(round=turn, build=label, size=size, kind=kind, metrics=found["metrics"], harness=found["harness"]))
                out.write_text(json.dumps(rows, indent=1))
                print(turn, size, kind, label, f"{time.monotonic() - begin:.0f}s",
                      {name: round(found["metrics"][name], 2) for name, _ in SHOWN}, flush=True)
    table(rows)
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
