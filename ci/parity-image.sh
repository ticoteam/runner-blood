#!/usr/bin/env bash
# On a disposable Tico Cloud VM after bootstrap, exercise an offline image.
# --full requires the pinned image already present on the same daemon.
set -euo pipefail
if (( $# > 1 )) || [[ $# == 1 && $1 != --full ]]; then exit 2; fi
cd "$(dirname "$0")/.."
test -S /var/run/docker.sock
test -n "${TICO_SRC:?missing Tico checkout}"
test -z "${TICO_SYNTHETIC:-}"
bash ci/claim-build.sh
python3 -B tests/cloud_image.py "$RUNNER_TEMP/blood-runner" "$@"
