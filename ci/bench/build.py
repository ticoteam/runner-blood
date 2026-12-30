"""Time an optimized build from nothing of every version, one after another on one machine, and keep the binaries.

Usage: build.py REPEAT SOURCES OUT. SOURCES/COMMIT is the checkout of one version. Each repeat begins with another
version, so none is always first. Every build uses the same target path and each commit one source path: two builds
of one commit then give the same file.

Rust is built as Tico releases it for Linux (native-linux in its ci.yml): the newest Rust 1.99, a static program for
musl, and musl-gcc for the C in it. So its C library and its allocator are those of production. TICO_VERSION stamps the
release into it, as there."""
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
RUST, MUSL = "1.99", "x86_64-unknown-linux-musl"
released = dict(os.environ, RUSTUP_TOOLCHAIN=RUST, CC_x86_64_unknown_linux_musl="musl-gcc")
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


def linked(binary):
    """`static`, or the loader that a dynamic program asks for."""
    found = re.search(r"program interpreter: ([^]]+)]", said("readelf", "--program-headers", "--wide", binary))
    return found[1] if found else "static"


def install_rust():
    apt = ["sudo", "apt-get", "-q", "-o", "Acquire::Retries=3", "-o", "Acquire::http::Timeout=30", "-o", "Acquire::https::Timeout=30"]
    subprocess.run([*apt, "update"], check=True)
    subprocess.run([*apt, "install", "-y", "musl-tools"], check=True)
    subprocess.run(["rustup", "toolchain", "install", RUST, "--profile", "minimal", "--target", MUSL], check=True)


def prepare(build):
    source = sources / build["sha"]
    if build["kind"] == "rust":
        # Downloads are the network's speed, not the compiler's.
        subprocess.run(["cargo", "fetch", "--locked"], cwd=source / "runner-rs", check=True, env=released)
        read_in(Path(said("rustc", "--print", "sysroot", cwd=source / "runner-rs", env=released)))
    else:
        read_in(Path(shutil.which("blood")).resolve().parent)


def make(build, place):
    label, kind, source, kept = build["label"], build["kind"], sources / build["sha"], out / build["label"]
    assert not target.exists(), "a build that starts from nothing has no target folder"
    kept.mkdir(parents=True)
    if kind == "rust":
        where, binary = source / "runner-rs", target / MUSL / "release/tico-runner"
        command = ["cargo", "build", "--release", "--locked", "--offline", "--target", MUSL, "--target-dir", target]
        tool, triple = said("rustc", "--version", cwd=where, env=released), MUSL
    else:
        where, binary = source, target / "runner"
        target.mkdir()
        command = ["blood", "build", "--release", "runner.main", "-o", binary]
        tool, triple = "blood " + said("blood", "--version", cwd=where), "x86_64-unknown-linux-gnu"
    env = dict(released, TICO_VERSION="v" + build["release"]) if kind == "rust" else None
    # What the build before this one wrote is on the disk before the clock starts.
    os.sync()
    begin = time.monotonic()
    subprocess.run(command, cwd=where, check=True, env=env)
    seconds = time.monotonic() - begin
    shutil.copy(binary, kept / "runner")
    stripped = kept / "stripped"
    subprocess.run(["strip", "-o", stripped, binary], check=True)
    link = linked(binary)
    assert (link == "static") == (kind == "rust"), f"{label} is linked with {link}"
    if kind == "rust":
        stamp = said(kept / "runner", "--release")
        assert stamp == build["release"], f"{label} says it is release {stamp}"
    libraries = {} if link == "static" else {
        Path(path).name: Path(path).stat().st_size
        for path in re.findall(r"(/\S+) \(0x", said("ldd", kept / "runner")) if not BASE.search(path)}
    row = dict(label=label, kind=kind, sha=build["sha"], release=build["release"], repeat=repeat, place=place, build_seconds=seconds,
               size=binary.stat().st_size, stripped_size=stripped.stat().st_size,
               size_with_libraries=stripped.stat().st_size + sum(libraries.values()),
               sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), tool=tool, target=triple, linked=link,
               version=said(kept / "runner", "--version"), libraries=libraries, cpu=cpu and cpu[1])
    stripped.unlink()
    shutil.rmtree(target)
    (kept / "build.json").write_text(json.dumps(row, indent=1))
    print(json.dumps(row, indent=1), flush=True)


builds = json.loads((Path(__file__).resolve().parent.parent / "bench.json").read_text())["builds"]
if any(build["kind"] == "rust" for build in builds):
    install_rust()
for commit in {build["sha"]: build for build in builds}.values():
    prepare(commit)
first = (repeat - 1) % len(builds)
for place, build in enumerate(builds[first:] + builds[:first]):
    make(build, place)
