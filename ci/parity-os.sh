#!/usr/bin/env bash
# Functional host checks in a fresh one-job Linux VM after ci/bootstrap.sh.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = self-hosted
test "${GITHUB_WORKFLOW_REF:-}" = 'ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main'
test "${GITHUB_EVENT_NAME:-}" = workflow_dispatch
test "${RUNNER_OS:-}" = Linux
test -z "${TICO_SYNTHETIC:-}"
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/tests"
python3 -B -c 'import real_os; real_os.hosted()'
unset PYTHONPATH
runner="${RUNNER_TEMP:?}/runner"
export BLOOD_RUNNER="$runner"
blood build --release runner.main -o "$runner"
failed=()
for name in turns service git disk files identity; do
    echo "::group::$name"
    command=(python3 -B)
    if [[ $name == identity ]]; then
        command=(sudo -n --preserve-env=GITHUB_ACTIONS,RUNNER_ENVIRONMENT,GITHUB_WORKFLOW_REF,GITHUB_EVENT_NAME,RUNNER_OS,GITHUB_REPOSITORY /usr/bin/python3 -B)
    fi
    if ! "${command[@]}" "tests/real_os_$name.py" "$runner"; then
        failed+=("$name")
        echo "::error::$name failed"
    fi
    echo "::endgroup::"
done
if (( ${#failed[@]} )); then
    printf 'Failed checks: %s\n' "${failed[*]}"
    exit 1
fi
