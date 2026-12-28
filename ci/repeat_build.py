"""Hosted supplement for the frozen review. No timing from the first build is reused."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

from meter import measure

PIN = "6ed94e857395ac283ddbc70036d6baff3286d8ac"
ROOT = Path("frozen").resolve()
TMP = Path(os.environ["RUNNER_TEMP"])
assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted" and os.environ["RUNNER_ARCH"] == "X64"
assert os.environ["STUDY_PIN"] == PIN
assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip() == PIN


def fingerprint(exe, env):
    version = subprocess.check_output([exe, "--version"], cwd=TMP, env=env, text=True)
    assert "(Blood development)" in version
    return version, hashlib.sha256(exe.read_bytes()).hexdigest()


def sample(label):
    path, cache, home = TMP / "noop-sample", TMP / "noop-cache", TMP / "noop-home"
    env = dict(os.environ, HOME=str(home), BLOOD_CACHE_DIR=str(cache))
    home.mkdir()
    path.mkdir()
    for name in ("src", "tests", "verification", "ci"):
        shutil.copytree(ROOT / name, path / name)
    shutil.copy(ROOT / "package.blood", path)

    def timed(phase, command):
        proc, data = measure(phase, command, sample=label, env=env, cwd=path, capture_output=True)
        assert proc.returncode == 0, phase
        return data["wrapper_s"]

    builds = {}
    timed("initial_check", ["blood", "check"])
    for profile in ("dev", "release"):
        exe = path / profile
        command = ["blood", "build", "--" + profile, "runner.main", "-o", exe]
        timed("initial_" + profile, command)
        builds[profile] = command, fingerprint(exe, env)
    check = timed("noop_check", ["blood", "check"])
    for profile, (command, original) in builds.items():
        seconds = timed("noop_" + profile, command)
        result = fingerprint(command[-1], env)
        print(json.dumps(dict(pin=PIN, trial=int(os.environ["ROUND"]), state=label, profile=profile,
                              noop_build_s=seconds, noop_check_s=check, identical=result == original,
                              size=command[-1].stat().st_size)), flush=True)
        assert result == original, "changed version or bytes"
    assert any(cache.iterdir())
    path.rename(TMP / label)
    home.rename(TMP / (label + "-home"))


assert not (TMP / "noop-cache").exists()
sample("fresh")
# A new source tree and HOME reuse only the compiler cache from this worker.
sample("reused")
