#!/usr/bin/env bash
# One row of the original full matrix per disposable VM. Run only after
# parity on both specified commits. remote-run uploads its remote/ folder.
set -euo pipefail
test "${RUNNER_ENVIRONMENT:-}" = self-hosted
test "${RUNNER_NAME:-}" != "" && [[ "$RUNNER_NAME" == tico-public-8cpu-x64-* ]]
test "${GITHUB_WORKFLOW_REF:-}" = 'ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main'
test "${GITHUB_EVENT_NAME:-}" = workflow_dispatch
test "${SETUP:-}" = rust
test "$#" = 3
export PARITY_BLOOD="$1" PARITY_RUST="$2" INDEX="$3" BENCH_SIZE=full
[[ "$PARITY_BLOOD" =~ ^[0-9a-f]{40}$ && "$PARITY_RUST" =~ ^[0-9a-f]{40}$ && "$INDEX" =~ ^[0-9]+$ ]]
cd "$(dirname "$0")/.."
driver="$PWD"
test "$(git -C "${TICO_SRC:?}" rev-parse HEAD)" = 995d5ccbcec0dd7545181745e7b6becce4fae029
grep -Fxq "candidate=$PARITY_RUST" ci/parity-hub.sh
repo=https://github.com/ticoteam/runner-blood.git
harness=8a6100bca967779ff420b80dc93ae89ae293fcee
export BENCH_ROOT="${RUNNER_TEMP:?}/benchmark"
git fetch -q --no-tags --depth=1 "$repo" "$PARITY_BLOOD"
git init -q "$BENCH_ROOT"
cd "$BENCH_ROOT"
git fetch -q --no-tags --depth=1 "$repo" "$harness"
git checkout -q --detach FETCH_HEAD
test "$(git rev-parse HEAD)" = "$harness"
result="$RUNNER_TEMP/remote/comparison"
mkdir -p "$result"
python3 -B - "$result" <<'PY'
import json, os, pathlib, subprocess, sys
out = pathlib.Path(sys.argv[1])
path = pathlib.Path('ci/bench.json')
config = json.loads(path.read_text())
assert config['old'] == 'rust-base' and config['again'] == 'rust-again'
for b in config['builds']:
    if b['label'] in ('rust-base', 'rust-again'):
        assert b['sha'] == '975f3542995bfadd5a729e461fe0a5568e2b037e'
    else:
        b['sha'] = os.environ[{'rust-final': 'PARITY_RUST', 'blood-final': 'PARITY_BLOOD'}[b['label']]]
# The same hub used to establish parity. Keep the original workload and rule.
config['hub'] = '995d5ccbcec0dd7545181745e7b6becce4fae029'
path.write_text(json.dumps(config, indent=2) + '\n')
(out/'bench.json').write_bytes(path.read_bytes())
plan = subprocess.check_output([sys.executable, '-B', 'ci/bench/plan.py'],
                               env=dict(os.environ, MESSAGE='[full bench]'), text=True)
jobs = json.loads(dict(line.split('=', 1) for line in plan.splitlines())['jobs'])
assert len(jobs) == 60
job = jobs[int(os.environ['INDEX'])]
(out/'job.json').write_text(json.dumps(job))
(out/'parameters').write_text(f"{job['worker']}\n{str(job['codex']).lower()}\n{job['run']}\n")
PY
mapfile -t params < "$result/parameters"
export WORKER="${params[0]}" CODEX="${params[1]}" RUN="${params[2]}"
bash "$driver/ci/cloud-builds.sh"
python3 -B "$driver/ci/cloud-observations.py"
for folder in "$RUNNER_TEMP"/builds/*; do
    mkdir -p "$result/${folder##*/}"
    cp "$folder/build.json" "$result/${folder##*/}/"
done
source "$driver/ci/cloud-deps.sh"
python3 -B ci/bench/verdict_test.py
/usr/bin/python3 -B ci/bench/squeeze.py
bad=0
for one in $RUN; do
    program="${one%%:*}"
    /usr/bin/python3 -B "ci/bench/$program.py" "$WORKER" "$RUNNER_TEMP/builds" "$result/$program" "${one#*:}" || bad=1
    test -s "$result/$program/worker-$WORKER.json" || bad=1
done
exit "$bad"
