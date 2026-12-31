#!/usr/bin/env bash
# One functional shard on a fresh Tico Cloud remote-run VM (setup=rust).
# After bootstrap, pass old|rust|blood and shard 1..7 or clis. Never time workloads.
set -euo pipefail
test "${RUNNER_ENVIRONMENT:-}" = self-hosted
test "${GITHUB_WORKFLOW_REF:-}" = 'ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main'
test "${GITHUB_EVENT_NAME:-}" = workflow_dispatch
test "${RUNNER_OS:-}-${RUNNER_ARCH:-}" = Linux-X64
test -n "${RUNNER_TEMP:-}"
case "${1:-}" in old|rust|blood) ;; *) exit 2 ;; esac
[[ "${2:-}" =~ ^([1-7]|clis)$ ]] || exit 2
cd "$(dirname "$0")/.."
old=975f3542995bfadd5a729e461fe0a5568e2b037e
current=995d5ccbcec0dd7545181745e7b6becce4fae029
candidate=bbea5bbff600d6f5ed8bf33ea9fea802fd6effab
export TICO_SOURCE="${TICO_SRC:?missing Tico checkout}"
test "$(git -C "$TICO_SOURCE" rev-parse HEAD)" = "$current"
# The runner can advance independently of the hub. A missing candidate
# must never silently substitute the hub's own runner.
if [[ "$1" == rust ]]; then
    git -C "$TICO_SOURCE" cat-file -e "$candidate^{commit}"
    git -C "$TICO_SOURCE" merge-base --is-ancestor "$current" "$candidate"
fi
export TICO_PYTHON="$TICO_SOURCE/.venv/bin/python"
export TICO_SCREEN_RELAY_BIN="$RUNNER_TEMP/relay/release/tico-screen-relay"
printf 'Blood source %s, hub %s, role %s, shard %s\n' "$(git rev-parse HEAD)" "$current" "$1" "$2"
# Keep build products outside the source. The hub fixture also checks this.
rust_binary() {
    local rev="$1" tree="$RUNNER_TEMP/$1" target=x86_64-unknown-linux-musl
    if [[ ! -d "$tree" ]]; then
        git -C "$TICO_SOURCE" worktree add --quiet --detach "$tree" "$rev"
        test "$(git -C "$tree" rev-parse HEAD)" = "$rev"
        if ! command -v musl-gcc >/dev/null; then
            sudo -n apt-get update -qq
            sudo -n apt-get install -y -q musl-tools
        fi
        rustup target add "$target"
        (cd "$tree/runner-rs" && CC_x86_64_unknown_linux_musl=musl-gcc cargo build --release --locked \
            --target "$target" --target-dir "$RUNNER_TEMP/rust-target")
        cp "$RUNNER_TEMP/rust-target/$target/release/tico-runner" "$tree/runner"
    fi
}
case "$1" in
    old) revision="$old" ;;
    rust) revision="$candidate" ;;
    blood) revision="" ;;
esac
if [[ -n "$revision" ]]; then
    printf 'Runner source %s\n' "$revision"
    rust_binary "$revision"
    runner="$RUNNER_TEMP/$revision/runner"
else
    runner="$RUNNER_TEMP/blood-runner"
    bash ci/claim-build.sh
fi
if [[ "$2" == clis ]]; then
    # Use the exact provider releases from real-clis.yml on every VM.
    # Only npm needs a network. Every provider process runs on loopback.
    dir="$RUNNER_TEMP/clis"
    mkdir -p "$dir/bin"
    version() {
        local pin
        pin=$(awk -v key="$1:" '$1 == key {print $2}' .github/workflows/real-clis.yml)
        [[ "$pin" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 1
        printf '%s' "$pin"
    }
    claude=$(version CLAUDE_VERSION)
    codex=$(version CODEX_VERSION)
    pi=$(version PI_VERSION)
    printf 'Claude %s, Codex %s, Pi %s\n' "$claude" "$codex" "$pi"
    (
        cd "$dir"
        npm install --no-audit --no-fund --no-save "@anthropic-ai/claude-code@$claude" \
            "@openai/codex@$codex" "@earendil-works/pi-coding-agent@$pi"
        for name in claude codex pi; do
            test -x "$dir/node_modules/.bin/$name"
            ln -s "$dir/node_modules/.bin/$name" "bin/$name"
        done
    )
    support=()
    if [[ -n "$revision" ]]; then support=(--tico "$RUNNER_TEMP/$revision"); fi
    exec ci/offline.sh python3 -B tests/real_clis.py "$runner" --clis "$dir/bin" "${support[@]}" claude-code codex pi
fi
cargo build --release --locked --manifest-path "$TICO_SOURCE/relay-rs/Cargo.toml" --target-dir "$RUNNER_TEMP/relay"
other=()
if [[ "$2" == 5 ]]; then
    # On a restart, pair both candidates with the original. Check the other
    # direction as a separate case on the same disposable hub.
    rust_binary "$old"
    other=("$RUNNER_TEMP/$old/runner")
fi
python3 -B tests/parity_hub.py "$runner" "$1" "$2" "${other[@]}"
