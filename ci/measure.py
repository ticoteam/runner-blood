"""Timing harness for paired samples on a single trusted hosted worker."""
from pathlib import Path
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time

from meter import measure

if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or os.environ.get("RUNNER_ARCH") != "X64":
    sys.exit("Use the study workflow on ubuntu-24.04 x64")

ROOT = Path.cwd()
CHECKPOINT = ROOT.name == "checkpoint"
SOURCE = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
PIN = os.environ.get("STUDY_PIN")
if PIN:
    assert CHECKPOINT and SOURCE == PIN and not os.environ.get("C4_TRIAL")
elif CHECKPOINT:
    assert SOURCE == "c0b76300d2fae10f223e3b88831762f2908ddd67"
failures = []
TMP = Path(os.environ["RUNNER_TEMP"])
RESULTS = TMP / "timings"
RESULTS.mkdir(exist_ok=True)


def record(**fields):
    row = {"sha": os.environ["GITHUB_SHA"], "source": SOURCE, "run": os.environ["GITHUB_RUN_ID"],
           "round": int(os.environ["ROUND"]), "utc_ns": time.time_ns(), **fields}
    line = json.dumps(row, separators=(",", ":"))
    print(line, flush=True)
    with (RESULTS / "phases.jsonl").open("a") as output:
        output.write(line + "\n")


def timed(phase, args, *, env=None, cwd=ROOT, sample="shared", data=None):
    start = time.monotonic_ns()
    proc, _ = measure(phase, args, sample=sample, log=RESULTS / "resources.jsonl",
                      cwd=cwd, env=env, capture_output=True, input=data)
    elapsed = (time.monotonic_ns() - start) / 1e9
    record(sample=sample, phase=phase, seconds=elapsed, code=proc.returncode)
    if proc.returncode:
        # No raw child environment, arguments, machine paths or fixture contents.
        print(f"Failed {phase} in {sample}")
        for path, line in re.findall(r'File "([^"]+)", line (\d+)', proc.stderr.decode(errors="replace")):
            if Path(path).name in {Path(arg).name for arg in args if str(arg).endswith(".py")}:
                print(f"Failure location {Path(path).name} line {line}")
        if CHECKPOINT and (phase in ("proof", "unit") or any(str(arg).startswith("tests/") for arg in args)):
            failures.append((sample, phase, proc.returncode))
            return ""
        sys.exit(1)
    output = proc.stdout.decode()
    if PIN and any(str(arg).startswith("tests/") for arg in args):
        skips = sum(bool(re.match(r"^\s*skip(?:ped)?\b", line, re.I)) for line in output.splitlines())
        record(sample=sample, phase="driver_report", driver=phase, lines=len(output.splitlines()), skip_lines=skips)
        if skips:
            failures.append((sample, phase, "skip"))
    return output


def sample(state):
    folder = TMP / "paired"
    # No generated files, compiler output or edited object from the first
    # build survives into the second source tree or its HOME.
    if state == "warm":
        folder.rename(TMP / "cold-tree")
        (TMP / "study-home").rename(TMP / "cold-home")
    folder.mkdir()
    for name in ("src", "tests", "verification", "ci"):
        shutil.copytree(ROOT / name, folder / name)
    shutil.copy(ROOT / "package.blood", folder)
    env = dict(os.environ, HOME=str(TMP / "study-home"), BLOOD_CACHE_DIR=str(TMP / "study-cache"))
    Path(env["HOME"]).mkdir(exist_ok=True)
    binary = folder / "runner"
    debug = folder / "debug"
    def step(phase, *args):
        return timed(phase, args, env=env, cwd=folder, sample=state)

    step("check", "blood", "check")
    step("debug", "blood", "build", "--dev", "runner.main", "-o", debug)
    step("release", "blood", "build", "--release", "runner.main", "-o", binary)
    record(sample=state, phase="size", debug_bytes=debug.stat().st_size, release_bytes=binary.stat().st_size)
    for variant, exe in (("debug", debug), ("release", binary)):
        assert "(Blood development)" in step("original_" + variant, exe, "--version")
    step("noop", "blood", "check")
    result = step("unit", "blood", "test")
    record(sample=state, phase="test_report", counts=[x for x in result.splitlines() if x.startswith("ok listed=")])
    drivers = ("storage", "lifecycle", "worktrees", "providers/replay", "providers/process", "integration",
                 "catalog", "commands", "jobs", "maintenance", "services", "providers/fallback", "isolation", "accounts", "admission", "bridge", "providers/voice", "providers/skills", "providers/context", "closed_wal", "trust")
    pinned = {"providers/pinned", "wire_contract", "capability_offers", "browser", "catalog"}
    if CHECKPOINT:
        drivers += ("channel", "providers/pinned", "wire_contract", "capability_offers", "browser",
                    "jobs_reminders", "account_offers", "providers/acp_connect", "account_fence",
                    "screen_poll", "mcp_launch")
        assert len(drivers) == len(set(drivers)) == 32
    if os.environ.get("C4_TRIAL"):
        from grouping import group
        assert CHECKPOINT
        drivers = group(drivers, os.environ["C4_TRIAL"])
        record(sample=state, phase="assignment", group=os.environ["C4_TRIAL"], drivers=drivers)
    for case in drivers:
        path = f"tests/{case}.py"
        if (folder / path).exists():
            extra = [TMP / "reference"] if CHECKPOINT and case in pinned else []
            step(case, "python3", path, binary, *extra)
        elif CHECKPOINT:
            raise RuntimeError(f"missing checkpoint driver {case}")
        else:
            record(sample=state, phase=case, skipped="driver absent")
    step("proof", "python3", "verification/check.py", binary, "--formal", TMP / "formal")
    if state == "cold":
        cache = TMP / "study-cache"
        assert cache.exists() and any(cache.iterdir()), "missing compiler cache"
        timed("cache_pack", ["tar", "-cf", "warm.tar", "study-cache"], cwd=TMP)
        record(phase="cache_bytes", value=(TMP / "warm.tar").stat().st_size)
    source = folder / "src/main.blood"
    original = source.read_text()
    assert original.count("(Blood development)") == 1
    source.write_text(original.replace("(Blood development)", "(Blood timing experiment)"))
    step("edit_stamp", "bash", "ci/bootstrap.sh", "--stamp-only")
    step("edit_check", "blood", "check")
    step("edit_debug", "blood", "build", "--dev", "runner.main", "-o", debug)
    step("edit_release", "blood", "build", "--release", "runner.main", "-o", binary)
    for variant, exe in (("debug", debug), ("release", binary)):
        assert "(Blood timing experiment)" in step("edit_observed_" + variant, exe, "--version")
    source.write_text(original)
    debug.unlink()
    binary.unlink()


def main():
    for key, value in json.loads((TMP / "setup.json").read_text()).items():
        record(phase=key.removesuffix("_ns"), seconds=value / 1e9)
    record(phase="machine", arch=platform.machine(), cores=len(os.sched_getaffinity(0)),
           cpu=next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name")),
           memory=Path("/proc/meminfo").read_text().splitlines()[0].split()[1],
           compiler=subprocess.check_output(["blood", "--version"], text=True).strip(),
           clang=subprocess.check_output(["clang", "--version"], text=True).splitlines()[0],
           flags=["--dev", "--release"])
    # Download tool inputs once. Subsequent model checks use npm's offline cache.
    (TMP / "formal").mkdir()
    if not PIN:
        timed("model_fetch", ["python3", "-c",
              "import sys, pathlib, check; check.fetch(pathlib.Path(sys.argv[1]), None)",
              TMP / "formal"], cwd=ROOT / "verification")
    if CHECKPOINT:
        timed("reference_init", ["git", "init", "-q", "--bare", TMP / "reference"])
        timed("reference_fetch", ["git", "-C", TMP / "reference", "fetch", "-q", "--no-tags", "--depth=1",
              "https://github.com/ticoteam/tico.git", "c4cf6bd11319fd042c6d2156ad8bdc991ba35327"])
    if PIN:
        timed("model_blobs", ["python3", "-c",
              "import sys, pathlib, check; check.fetch(pathlib.Path(sys.argv[1]), None, pathlib.Path(sys.argv[2]))",
              TMP / "formal", TMP / "reference"], cwd=ROOT / "verification")
    os.environ["npm_config_cache"] = str(TMP / "npm")
    timed("proof_dependency", ["npx", "--yes", "everystate@0.4.3", "-json", "-config",
                               "RunnerUpdateDrain.cfg", "RunnerUpdateDrain.tla"], cwd=TMP / "formal")
    os.environ["npm_config_offline"] = "true"
    if PIN:
        cache = TMP / "study-cache"
        assert not cache.exists() or not any(cache.iterdir())
    sample("cold")
    # Only restore the pre-edit snapshot. The cold edit remains in an
    # unreachable sibling directory for the lifetime of this ephemeral job.
    (TMP / "study-cache").rename(TMP / "cold-after-edit")
    timed("cache_restore", ["tar", "-xf", "warm.tar"], cwd=TMP)
    sample("warm")
    if failures:
        record(phase="failures", failed=failures)
        sys.exit(1)


if __name__ == "__main__":
    main()
