"""One command per measurement. GNU time accounts for children waited for by the command."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time

FORMAT = "%e %U %S %M %I %O %w %c %F %R %x"
KEYS = ("wall_s", "user_s", "system_s", "rss_kib", "in_blocks", "out_blocks",
        "voluntary_switches", "involuntary_switches", "major_faults", "minor_faults", "time_exit")


def measure(phase, command, *, sample="verify", log=None, **options):
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Measurements require a GitHub-hosted worker")
    if log is None:
        log = Path(os.environ["RUNNER_TEMP"]) / "resources.jsonl"
    log.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as folder:
        stamp = Path(folder) / "time"
        args = ["/usr/bin/time", "-q", "-o", stamp, "-f", FORMAT, "--", *command]
        start = time.monotonic_ns()
        proc = subprocess.run(args, **options)
        elapsed = (time.monotonic_ns() - start) / 1e9
        data = stamp.read_text().strip().splitlines()
    row = dict(phase=phase, sample=sample, code=proc.returncode, wrapper_s=elapsed,
               revision=os.environ["GITHUB_SHA"], run=os.environ["GITHUB_RUN_ID"])
    if os.environ.get("STUDY_PIN"):
        row.update(source=os.environ["STUDY_PIN"], round=int(os.environ["ROUND"]))
    values = data[-1].split() if data else []
    if len(values) == len(KEYS):
        for i, (key, value) in enumerate(zip(KEYS, values)):
            row[key] = float(value) if i < 3 else int(value)
        row["cpu_s"] = round(row["user_s"] + row["system_s"], 6)
        row["avg_cores"] = row["cpu_s"] / row["wall_s"] if row["wall_s"] > 0 else None
    message = json.dumps(row, sort_keys=True)
    print(message, file=sys.stderr, flush=True)
    with log.open("a") as f:
        f.write(message + "\n")
    if "rss_kib" not in row or row["rss_kib"] <= 0:
        raise RuntimeError(f"incomplete resource record for {phase}")
    return proc, row


if __name__ == "__main__":
    result, _ = measure(sys.argv[1], sys.argv[2:])
    sys.exit(result.returncode)
