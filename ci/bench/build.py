"""Make the optimized build of one commit, and give it to every label of ci/bench.json that names this commit.

Usage: build.py COMMIT SOURCE OUT. Two labels of one commit so have the same file, and all that differs between them is
noise. Each commit is built on a machine of its own: how long that takes is not compared.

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

import settings

commit, source, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
target = Path(os.environ["RUNNER_TEMP"]) / "bench-target"
# Every program on Linux has these: the C library, its loader and the compiler's own runtime.
BASE = re.compile(r"linux-vdso|ld-linux|lib(c|m|dl|rt|pthread|gcc_s)\.so")
RUST, MUSL = "1.99", "x86_64-unknown-linux-musl"
released = dict(os.environ, RUSTUP_TOOLCHAIN=RUST, CC_x86_64_unknown_linux_musl="musl-gcc")
cpu = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text())


def said(*command, **options):
    return subprocess.run(command, check=True, capture_output=True, text=True, **options).stdout.strip()


def linked(binary):
    """`static`, or the loader that a dynamic program asks for."""
    found = re.search(r"program interpreter: ([^]]+)]", said("readelf", "--program-headers", "--wide", binary))
    return found[1] if found else "static"


def install_rust():
    apt = ["sudo", "apt-get", "-q", "-o", "Acquire::Retries=3", "-o", "Acquire::http::Timeout=30", "-o", "Acquire::https::Timeout=30"]
    subprocess.run([*apt, "update"], check=True)
    subprocess.run([*apt, "install", "-y", "musl-tools"], check=True)
    subprocess.run(["rustup", "toolchain", "install", RUST, "--profile", "minimal", "--target", MUSL], check=True)


def make(labels):
    """One program, and a row about it for each label."""
    build = labels[0]
    kept = out / build["label"]
    kept.mkdir(parents=True)
    if build["kind"] == "rust":
        install_rust()
        where, binary = source / "runner-rs", target / MUSL / "release/tico-runner"
        command = ["cargo", "build", "--release", "--locked", "--target", MUSL, "--target-dir", target]
        subprocess.run(command, cwd=where, check=True, env=dict(released, TICO_VERSION="v" + build["release"]))
        tool, triple = said("rustc", "--version", cwd=where, env=released), MUSL
    else:
        target.mkdir()
        binary = target / "runner"
        subprocess.run(["blood", "build", "--release", "runner.main", "-o", binary], cwd=source, check=True)
        tool, triple = "blood " + said("blood", "--version", cwd=source), "x86_64-unknown-linux-gnu"
    shutil.copy(binary, kept / "runner")
    stripped = kept / "stripped"
    subprocess.run(["strip", "-o", stripped, binary], check=True)
    link = linked(binary)
    assert (link == "static") == (build["kind"] == "rust"), f"{build['label']} is linked with {link}"
    if build["kind"] == "rust":
        stamp = said(kept / "runner", "--release")
        assert stamp == build["release"], f"{build['label']} says it is release {stamp}"
    libraries = {} if link == "static" else {
        Path(path).name: Path(path).stat().st_size
        for path in re.findall(r"(/\S+) \(0x", said("ldd", kept / "runner")) if not BASE.search(path)}
    row = dict(kind=build["kind"], sha=commit, release=build["release"], repeat=1, size=binary.stat().st_size,
               stripped_size=stripped.stat().st_size, size_with_libraries=stripped.stat().st_size + sum(libraries.values()),
               sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), tool=tool, target=triple, linked=link,
               version=said(kept / "runner", "--version"), libraries=libraries, cpu=cpu and cpu[1])
    stripped.unlink()
    for one in labels:
        folder = out / one["label"]
        folder.mkdir(exist_ok=True)
        if folder != kept:
            shutil.copy(kept / "runner", folder / "runner")
        (folder / "build.json").write_text(json.dumps(dict(row, label=one["label"]), indent=1))
    print([one["label"] for one in labels], json.dumps(row, indent=1), flush=True)


make([build for build in settings.load()["builds"] if build["sha"] == commit])
