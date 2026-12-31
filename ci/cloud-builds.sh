#!/usr/bin/env bash
# Preparation only, in a fresh Tico Cloud remote-run (8 CPUs, setup=rust).
# BENCH_ROOT is a separate harness checkout with the selected ci/bench.json.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = self-hosted
test "${GITHUB_WORKFLOW_REF:-}" = 'ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main'
test "${GITHUB_EVENT_NAME:-}" = workflow_dispatch
test "${RUNNER_OS:-}-${RUNNER_ARCH:-}" = Linux-X64
test "${SETUP:-}" = rust
[[ "${RUNNER_NAME:-}" == tico-public-8cpu-x64-* ]]
test -n "${RUNNER_TEMP:?missing runner temp}"
test -n "${TICO_SRC:?missing Tico checkout}"
test -n "${BENCH_ROOT:?missing benchmark checkout}"
command -v blood >/dev/null
cd "$(dirname "$0")/.."
test "$(git -C "$BENCH_ROOT" rev-parse HEAD)" = 8a6100bca967779ff420b80dc93ae89ae293fcee
git -C "$BENCH_ROOT" diff --quiet HEAD -- ci/bench
# The pinned trial and real-hub clients explicitly enable claim_work. Keep the
# original development build and let tico.py supply its fixture release.
unset RELEASE_VERSION
python3 -B - <<'PY'
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

root = Path(os.environ["BENCH_ROOT"]).resolve()
tico = Path(os.environ["TICO_SRC"]).resolve()
temp = Path(os.environ["RUNNER_TEMP"]).resolve()
builds = temp / "builds"
hub = temp / "hub"
relay = temp / "relay"
config = json.loads((root / "ci/bench.json").read_text())


def git(tree, *args):
    return subprocess.check_output(["git", "-C", tree, *args], text=True).strip()


def verify(repo, sha):
    if not re.fullmatch("[0-9a-f]{40}", sha) or git(repo, "rev-parse", "--verify", sha + "^{commit}") != sha:
        raise SystemExit(f"Missing pinned commit {sha} in {repo}")


def checkout(repo, sha, dest):
    # Separate local clones keep release tags out of the caller's repository.
    dest.mkdir()
    git(dest, "init", "-q")
    git(dest, "fetch", "-q", "--no-tags", "--depth=1", repo, sha)
    git(dest, "checkout", "-q", "--detach", "FETCH_HEAD")
    if git(dest, "rev-parse", "HEAD") != sha:
        raise SystemExit(f"Wrong checkout in {dest}")


verify(tico, config["hub"])
sources = {}
labels = set()
for row in config["builds"]:
    label, kind, sha, release = (row[k] for k in ("label", "kind", "sha", "release"))
    if label in labels or not re.fullmatch("[a-z0-9-]{1,20}", label):
        raise SystemExit(f"Duplicate or invalid label {label}")
    labels.add(label)
    if kind not in ("rust", "blood") or not (re.fullmatch(r"\d+\.\d+\.\d+", release) or
                                             (kind == "blood" and release == "dev")):
        raise SystemExit(f"Invalid build {label}")
    if sources.setdefault(sha, (kind, release)) != (kind, release):
        raise SystemExit(f"Conflicting pins for {sha}")
    verify(tico if kind == "rust" else Path.cwd(), sha)
if sorted(kind for kind, _ in sources.values()) != ["blood", "rust", "rust"]:
    raise SystemExit("Expected one Blood and two distinct Rust revisions")

builds.mkdir()
relay.mkdir()
checkout(tico, config["hub"], hub)
for sha, (kind, _) in sources.items():
    # build.py assumes one fresh RUNNER_TEMP per source. It supplies every
    # label sharing that SHA, including the identical baseline repeat.
    with tempfile.TemporaryDirectory(dir=temp) as scratch:
        source = Path(scratch) / "source"
        checkout(tico if kind == "rust" else Path.cwd(), sha, source)
        if kind == "blood":
            subprocess.run(["bash", "ci/bootstrap.sh", "--stamp-only"], cwd=source, check=True)
        subprocess.run([sys.executable, "-B", root / "ci/bench/build.py", sha, source, builds],
                       cwd=root, env=dict(os.environ, RUNNER_TEMP=scratch), check=True)

for row in config["builds"]:
    folder = builds / row["label"]
    metadata = json.loads((folder / "build.json").read_text())
    if any(metadata[k] != row[k] for k in ("label", "sha", "release", "kind")) or not os.access(folder / "runner", os.X_OK):
        raise SystemExit(f"Unexpected build in {folder}")
    if row["kind"] == "rust":
        source = folder / "source"
        checkout(tico, row["sha"], source)
        git(source, "tag", "v" + row["release"])

with tempfile.TemporaryDirectory(dir=temp) as target:
    subprocess.run(["cargo", "build", "--release", "--locked", "--target-dir", target],
                   cwd=hub / "relay-rs", check=True)
    shutil.copy(Path(target) / "release/tico-screen-relay", relay / "tico-screen-relay")
PY
