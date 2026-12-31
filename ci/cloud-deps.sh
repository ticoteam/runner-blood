#!/usr/bin/env bash
# Source from BENCH_ROOT after staging the hub, runner builds and screen relay.
# RUN, WORKER and CODEX come from the selected measure job.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    echo 'Source ci/cloud-deps.sh from the benchmark checkout' >&2
    exit 2
fi
if [[ ${GITHUB_ACTIONS:-} != true || ${RUNNER_ENVIRONMENT:-} != self-hosted ||
      ${GITHUB_WORKFLOW_REF:-} != ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main ||
      ${GITHUB_EVENT_NAME:-} != workflow_dispatch || ${RUNNER_OS:-}-${RUNNER_ARCH:-} != Linux-X64 ||
      ${RUNNER_NAME:-} != tico-public-8cpu-x64-* || ${SETUP:-} != rust ]]; then
    echo 'Requires Tico Cloud 8cpu remote-run with setup=rust' >&2
    return 1
fi
set -euo pipefail
test "$PWD" -ef "${BENCH_ROOT:?}"
git -C "${TICO_SRC:?}" rev-parse --git-dir >/dev/null
export TICO_SOURCE="${RUNNER_TEMP:?}/hub"
export TICO_PYTHON="$RUNNER_TEMP/hub-venv/bin/python"
export TICO_COMPUTER_PYTHON="$RUNNER_TEMP/computer-venv/bin/python"
export TICO_SCREEN_RELAY_BIN="$RUNNER_TEMP/relay/tico-screen-relay"
export CODEX_FOLDER="$RUNNER_TEMP/codex" CODEX_VERSION=0.180.0
export BENCH_SIZE="${BENCH_SIZE:-full}" RUN WORKER
HUB=$(/usr/bin/python3 -B -c 'import json; print(json.load(open("ci/bench.json"))["hub"])')
RUST=$(/usr/bin/python3 -B - <<'PY'
import json
with open("ci/bench.json") as stream:
    builds = json.load(stream)["builds"]
print(" ".join("{label}={sha}={release}".format(**b) for b in builds if b["kind"] == "rust"))
PY
)
export HUB RUST
(
    test "$(git -C "$TICO_SOURCE" rev-parse HEAD)" = "$HUB"
    test -s "$TICO_SOURCE/backend/requirements.txt"
    chmod +x "$RUNNER_TEMP"/builds/*/runner "$TICO_SCREEN_RELAY_BIN"
    # Keep each release tag local to its build, including repeated revisions.
    for build in $RUST; do
        IFS== read -r label commit release <<< "$build"
        src="$RUNNER_TEMP/builds/$label/source"
        test -x "$RUNNER_TEMP/builds/$label/runner"
        if [[ ! -e "$src" ]]; then
            git init -q "$src"
            git -C "$src" fetch -q --no-tags --depth=1 "$TICO_SRC" "$commit"
            git -C "$src" checkout -q FETCH_HEAD
            git -C "$src" tag "v$release"
        fi
        test "$(git -C "$src" rev-parse HEAD)" = "$commit"
        test "$(git -C "$src" rev-parse "refs/tags/v$release^{commit}")" = "$commit"
    done

    sudo -n apt-get update -q
    sudo -n apt-get install -qy libyaml-dev libpq5 libzstd1 libbrotli1 iproute2 kmod
    for library in libbrotlienc.so.1 libzstd.so.1; do
        ldconfig -p | grep -F "$library " >/dev/null
    done
    modules=(sch_netem sch_prio cls_u32)
    if ! sudo -n modprobe -a "${modules[@]}"; then
        sudo -n apt-get install -qy "linux-modules-extra-$(uname -r)"
        sudo -n modprobe -a "${modules[@]}"
    fi

    # remote-run puts its own venv on PATH. Keep its packages untouched.
    unset VIRTUAL_ENV
    python3 -m venv "$RUNNER_TEMP/bench-uv"
    "$RUNNER_TEMP/bench-uv/bin/python" -m pip install --disable-pip-version-check -q uv==0.13.9
    uv="$RUNNER_TEMP/bench-uv/bin/uv"
    "$uv" python install 3.15t
    free_python=$("$uv" python find --managed-python --no-project 3.15t)
    python3 -m venv "$RUNNER_TEMP/computer-venv"
    "$free_python" -m venv "$RUNNER_TEMP/hub-venv"
    "$TICO_COMPUTER_PYTHON" -c 'import sys; assert sys.version_info[:2] == (3, 15) and "t" not in sys.abiflags; print(sys.version)'
    "$TICO_PYTHON" -c 'import sys; assert sys.version_info[:2] == (3, 15) and "t" in sys.abiflags; print(sys.version)'
    requirements="$TICO_SOURCE/backend/requirements.txt"
    "$uv" pip install -q --python "$TICO_COMPUTER_PYTHON" -r "$requirements"
    # The free-threaded hub uses psycopg without the binary wheel.
    grep -v '^psycopg-binary==' "$requirements" | sed 's/^psycopg\[binary\]==/psycopg==/' > "$RUNNER_TEMP/hub-requirements.txt"
    "$uv" pip install -q --python "$TICO_PYTHON" -r "$RUNNER_TEMP/hub-requirements.txt"

    if [[ ${CODEX:-false} == true ]]; then
        # remote-run pins Node for every setup, including rust.
        test "$(node --version)" = v24.24.0
        mkdir -p "$CODEX_FOLDER"
        cd "$CODEX_FOLDER"
        npm install --no-audit --no-fund --no-save "@openai/codex@$CODEX_VERSION"
        version=$(node_modules/.bin/codex --version)
        echo "$version"
        test "$version" = "codex-cli $CODEX_VERSION"
    fi
)
