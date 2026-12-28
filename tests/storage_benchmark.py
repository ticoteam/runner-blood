"""Run the Blood upload workload on a trusted hosted worker, one child at a time."""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
import time


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from meter import measure


def timed(binary, args, cycle):
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as scratch:
        root = Path(scratch)
        (root / ".synthetic").touch()
        with tempfile.TemporaryFile(dir=scratch) as out:
            begin = time.monotonic_ns()
            phase = "-".join(args)
            result, usage = measure(phase, [binary, *args], cwd=root, stdout=out, sample=f"runtime-{cycle}",
                                    env={"HOME": scratch, "PATH": "/usr/bin:/bin"})
            if result.returncode:
                raise RuntimeError(f"benchmark child failed ({result.returncode})")
            wall = (time.monotonic_ns() - begin) / 1_000_000
            out.seek(0)
            return out.read(), {
                "process_ms": wall,
                "user_ms": usage["user_s"] * 1000,
                "system_ms": usage["system_s"] * 1000,
                "rss_bytes": usage["rss_kib"] * 1024,
                "cpu_s": usage["cpu_s"],
                "avg_cores": usage["cpu_s"] * 1000 / wall,
                **{k: usage[k] for k in ("in_blocks", "out_blocks", "voluntary_switches", "involuntary_switches")},
            }


def report(item):
    print(json.dumps(item, allow_nan=False, sort_keys=True), flush=True)


def main():
    options = argparse.ArgumentParser()
    options.add_argument("binary", type=Path)
    options.add_argument("--rounds", type=int, default=5)
    options.add_argument("--modes", nargs="+", choices=["simulated", "live", "accelerated"],
                         default=["simulated", "live", "accelerated"])
    options.add_argument("--turns", nargs="+", type=int, choices=[1, 10, 30], default=[1, 10, 30])
    args = options.parse_args()
    binary = args.binary.resolve(strict=True)
    if args.rounds < 1:
        options.error("--rounds must be positive")
    report({"binary_bytes": binary.stat().st_size, "revision": os.getenv("GITHUB_SHA", "unknown"),
            "run": os.getenv("GITHUB_RUN_ID", "unknown")})
    samples = defaultdict(list)
    for cycle in range(args.rounds):
        _, startup = timed(binary, ["--version"], cycle + 1)
        samples[("startup", 0, False)].append(startup)
        report(dict(startup, mode="startup", round=cycle + 1))
        for mode in args.modes:
            for i, count in enumerate(args.turns):
                policies = ["fixed", "adaptive"]
                if (i + cycle) % 2:
                    policies.reverse()
                if mode == "accelerated":
                    # No simulated pacing decisions in a back-to-back burst.
                    policies = ["adaptive"]
                for policy in policies:
                    raw, metrics = timed(binary, ["bench", str(count), policy, mode], cycle + 1)
                    row = json.loads(raw)
                    fixed = policy == "fixed"
                    if (row["mode"], row["turns"], row["fixed"], row["events"], row["deltas"]) != (
                            mode, count, fixed, count * 2012, count * 2000):
                        raise ValueError("workload mismatch")
                    if row["uploads"] < 21 * count:
                        raise ValueError("not enough 100-row uploads to deliver this workload")
                    if (row["first_count"], row["control_count"]) != (count, 10 * count):
                        raise ValueError("latency sample count mismatch")
                    if (mode == "simulated") != (row["simulated_us"] > 0):
                        raise ValueError("time domain mismatch")
                    metrics.update(row)
                    samples[(mode, count, fixed)].append(metrics)
                    report(dict(metrics, round=cycle + 1))
    for (mode, count, fixed), rows in samples.items():
        summary = {}
        for key in rows[0]:
            if key in {"mode", "turns", "fixed"}:
                continue
            values = [r[key] for r in rows]
            summary[key] = dict(min=min(values), median=median(values), max=max(values))
        report(dict(mode=mode, turns=count, fixed=fixed, rounds=len(rows), summary=summary))


if __name__ == "__main__":
    main()
