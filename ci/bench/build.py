"""Time an optimized build from nothing of every version, one after another on one machine, and keep the binaries.

Usage: build.py REPEAT SOURCES OUT. SOURCES/COMMIT is the checkout of one version. Each repeat begins with another
version, so none is always first. Every build uses the same target path and each commit one source path: two builds
of one commit then give the same file."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

repeat, sources, out = int(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
target = Path(os.environ["RUNNER_TEMP"]) / "bench-target"
# Every program on Linux has these: the C library, its loader and the compiler's own runtime.
BASE = re.compile(r"linux-vdso|ld-linux|lib(c|m|dl|rt|pthread|gcc_s)\.so")
cpu = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text())


def said(*command, **options):
    return subprocess.run(command, check=True, capture_output=True, text=True, **options).stdout.strip()


def read_in(folder):
    """Bring a compiler into memory, so that the first build does not wait for the disk alone."""
    for path in folder.rglob("*"):
        if path.is_file():
            with path.open("rb") as file:
                while file.read(1 << 20):
                    pass


def prepare(build):
    source = sources / build["sha"]
    if build["kind"] == "rust":
        # Downloads are the network's speed, not the compiler's.
        subprocess.run(["cargo", "fetch", "--locked"], cwd=source / "runner-rs", check=True)
        read_in(Path(said("rustc", "--print", "sysroot", cwd=source / "runner-rs")))
    else:
        read_in(Path(shutil.which("blood")).resolve().parent)


def make(build, place):
    label, kind, source, kept = build["label"], build["kind"], sources / build["sha"], out / build["label"]
    assert not target.exists(), "a build that starts from nothing has no target folder"
    kept.mkdir(parents=True)
    if kind == "rust":
        where, binary = source / "runner-rs", target / "release/tico-runner"
        command = ["cargo", "build", "--release", "--locked", "--offline", "--target-dir", target]
        tool = said("rustc", "--version", cwd=where)
    else:
        where, binary = source, target / "runner"
        target.mkdir()
        command = ["blood", "build", "--release", "runner.main", "-o", binary]
        tool = "blood " + said("blood", "--version", cwd=where)
    # What the build before this one wrote is on the disk before the clock starts.
    os.sync()
    begin = time.monotonic()
    subprocess.run(command, cwd=where, check=True)
    seconds = time.monotonic() - begin
    shutil.copy(binary, kept / "runner")
    stripped = kept / "stripped"
    subprocess.run(["strip", "-o", stripped, binary], check=True)
    libraries = {Path(path).name: Path(path).stat().st_size
                 for path in re.findall(r"(/\S+) \(0x", said("ldd", kept / "runner")) if not BASE.search(path)}
    row = dict(label=label, kind=kind, sha=build["sha"], repeat=repeat, place=place, build_seconds=seconds,
               size=binary.stat().st_size, stripped_size=stripped.stat().st_size,
               size_with_libraries=stripped.stat().st_size + sum(libraries.values()),
               sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), tool=tool,
               version=said(kept / "runner", "--version"), libraries=libraries, cpu=cpu and cpu[1])
    stripped.unlink()
    shutil.rmtree(target)
    (kept / "build.json").write_text(json.dumps(row, indent=1))
    print(json.dumps(row, indent=1), flush=True)


builds = json.loads((Path(__file__).resolve().parent.parent / "bench.json").read_text())["builds"]
for commit in {build["sha"]: build for build in builds}.values():
    prepare(commit)
first = (repeat - 1) % len(builds)
for place, build in enumerate(builds[first:] + builds[:first]):
    make(build, place)
