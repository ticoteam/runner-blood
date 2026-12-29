"""Time one optimized build from nothing and keep the binary. Usage: build.py LABEL KIND SHA REPEAT SOURCE OUT"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

label, kind, sha, repeat, source, out = *sys.argv[1:5], Path(sys.argv[5]), Path(sys.argv[6])
target = Path(os.environ["RUNNER_TEMP"]) / "bench-target"
assert not target.exists(), "a build that starts from nothing has no target folder"
out.mkdir(parents=True)


def said(*command, **options):
    return subprocess.run(command, check=True, capture_output=True, text=True, **options).stdout.strip()


if kind == "rust":
    where, binary = source / "runner-rs", target / "release/tico-runner"
    # Downloads are the network's speed, not the compiler's.
    subprocess.run(["cargo", "fetch", "--locked"], cwd=where, check=True)
    command = ["cargo", "build", "--release", "--locked", "--offline", "--target-dir", target]
    tool = said("rustc", "--version", cwd=where)
else:
    where, binary = source, target / "runner"
    target.mkdir()
    command = ["blood", "build", "--release", "runner.main", "-o", binary]
    tool = "blood " + said("blood", "--version", cwd=where)
begin = time.monotonic()
subprocess.run(command, cwd=where, check=True)
seconds = time.monotonic() - begin
shutil.copy(binary, out / "runner")
stripped = out / "stripped"
subprocess.run(["strip", "-o", stripped, binary], check=True)
cpu = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text())
libraries = [line.split()[0] for line in said("ldd", out / "runner").splitlines()]
row = dict(label=label, kind=kind, sha=sha, repeat=int(repeat), build_seconds=seconds, size=binary.stat().st_size,
           stripped_size=stripped.stat().st_size, sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), tool=tool,
           version=said(out / "runner", "--version"), libraries=libraries, cpu=cpu and cpu[1])
stripped.unlink()
(out / "build.json").write_text(json.dumps(row, indent=1))
print(json.dumps(row, indent=1))
