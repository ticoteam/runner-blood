#!/usr/bin/env bash
# Run from the pinned Blood checkout, after ci/bootstrap.sh on a fresh
# Tico Cloud VM. Never start a throughput or latency test from this script.
set -euo pipefail
if (( $# > 1 )) || [[ $# == 1 && $1 != --extended ]]; then exit 2; fi
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = self-hosted
test "${GITHUB_WORKFLOW_REF:-}" = 'ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main'
test "${GITHUB_EVENT_NAME:-}" = workflow_dispatch
test "${RUNNER_OS:-}" = Linux
test -n "${RUNNER_TEMP:-}"
test -z "${TICO_SYNTHETIC:-}"
cd "$(dirname "$0")/.."
git rev-parse HEAD
blood --version
blood check
runner="$RUNNER_TEMP/runner"
blood build --release runner.main -o "$runner"

# Report independent failures together. A timeout, an unavailable system
# component or a failed test must all keep this check red.
failed=()
check() {
    local name="$1"
    shift
    echo "::group::$name"
    if timeout --kill-after=30s 12m "$@"; then
        echo "PASS $name"
    else
        failed+=("$name")
        echo "::error::$name failed"
    fi
    echo "::endgroup::"
}
suite() {
    local name="$1"
    shift
    check "$name" python3 -B "tests/$name.py" "$runner" "$@"
}
finish() {
    if (( ${#failed[@]} )); then
        printf 'Failed checks: %s\n' "${failed[*]}"
        exit 1
    fi
}
if [[ "${1:-}" == --extended ]]; then
    # Run on a separate VM from the focused checks. The complete scheduler
    # driver also exercises cancellation, restart and delayed providers.
    for name in full_real_scheduler full_git_creds_disk folder_fetch full_update_trial \
        computer_health harness_live crash_report; do
        suite "$name"
    done
    # As in verify.yml, these line protocols belong to the standalone
    # service entry point. The runner itself expects a preceding "live".
    blood build --release runner.live.main -o "$RUNNER_TEMP/live"
    for name in full_browser_cdp full_gateway_relay; do
        check "$name" python3 -B "tests/$name.py" "$RUNNER_TEMP/live"
    done
    # A release identifies itself in a crash report. Never stamp the source
    # used by the development checks, or publish this throwaway build.
    tree=$(mktemp -d "$RUNNER_TEMP/release-test.XXXXXXXX")
    git archive HEAD | tar -x -C "$tree"
    (
        cd "$tree"
        RELEASE_VERSION=9.8.7 bash ci/bootstrap.sh --stamp-only
        blood build --release runner.main -o "$RUNNER_TEMP/released"
    )
    check release-crash env BUILT_VERSION=9.8.7 python3 -B tests/crash_report.py "$RUNNER_TEMP/released"
    finish
    exit 0
fi
# verify.yml treats lint findings as advisory. Keep the full report and
# reject a timeout, compiler error or any other unexpected lint failure.
lint_log="$RUNNER_TEMP/blood-lint.log"
lint_status=0
timeout --kill-after=30s 5m blood lint >"$lint_log" 2>&1 || lint_status=$?
cat "$lint_log"
if (( lint_status == 1 )) && grep -q 'warning lint\[' "$lint_log" &&
    ! grep -Ev '^[^:]+:[0-9]+:[0-9]+: (advice|warning) lint\[|^[[:space:]]*$' "$lint_log" >/dev/null; then
    echo "::warning::Advisory Blood lint reported $(grep -c 'warning lint\[' "$lint_log") warnings"
elif (( lint_status != 0 )); then
    failed+=(lint)
    echo "::error::Blood lint ended unexpectedly ($lint_status)"
fi
check unit blood test
check turn-pipe-build cc -std=gnu11 -ffunction-sections -fdata-sections -Wl,--gc-sections \
    tests/native/turn_pipe.c src/isolation/users.c -o "$RUNNER_TEMP/turn-pipe"
check turn-pipe "$RUNNER_TEMP/turn-pipe"
suite real_network_faults --reply-limits
suite full_transport_auth
check private-registration sudo -n env RUNNER_ENVIRONMENT="$RUNNER_ENVIRONMENT" GITHUB_WORKFLOW_REF="$GITHUB_WORKFLOW_REF" \
    /usr/bin/python3 -B tests/full_transport_auth.py "$runner" --private-registration
suite commands
suite browser_files
check manifest python3 -B tests/manifest_reader.py
suite flight_live --sample
suite real_screen
suite real_voice
suite agy_plan
suite real_antigravity
suite real_managed_claude --computer
suite real_pool_prompts
suite real_relay_hints
suite real_model_exit
suite real_browser_exit
suite real_burst
suite docker_updater
git -C "${TICO_SRC:?missing Tico checkout}" show 975f3542995bfadd5a729e461fe0a5568e2b037e:docker/updater.py > "$RUNNER_TEMP/updater.py"
suite docker_real_updater "$RUNNER_TEMP/updater.py"
suite full_providers_login
suite full_e2e_real_mode
suite real_migration_gate
suite full_real_scheduler followups wide_history long_line long_answer handed_back gateway_limit command_words run_limit relay_restart
check command-paths python3 -B ci/command_paths.py "${TICO_SRC:?missing Tico checkout}/runner-rs/src/hosts/hub_paths.rs" --check
suite bot_folder
suite repositories
if ! command -v Xvfb || ! command -v x11vnc || ! command -v openbox; then
    check package-index sudo -n apt-get -qq update
    check screen-packages sudo -n apt-get install -qy --no-install-recommends xvfb x11vnc openbox
fi
suite real_screen_host
finish
