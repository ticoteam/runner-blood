#!/usr/bin/env bash
# A disposable, separately stamped comparison binary. This is never an
# installed program, a published artifact or an edit to the checked-out tree.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = self-hosted
test "${GITHUB_EVENT_NAME:-}" = workflow_dispatch
test "${GITHUB_WORKFLOW_REF:-}" = 'ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main'
test "${RUNNER_OS:-}" = Linux
test -n "${RUNNER_TEMP:-}"
cd "$(dirname "$0")/.."
tree="$(mktemp -d "$RUNNER_TEMP/claim-test.XXXXXXXX")"
git archive HEAD | tar -x -C "$tree"
cd "$tree"
python3 - <<'PY'
from pathlib import Path
p = Path('src/claim_setting.blood')
before = 'priv const WORK_BY_DEFAULT: bool = false'
text = p.read_text()
if text.count(before) != 1:
    raise SystemExit("review the default before building a comparison binary")
p.write_text(text.replace(before, before.replace("false", "true")))
PY
bash ci/bootstrap.sh --stamp-only
blood build --release runner.main -o "$RUNNER_TEMP/blood-runner"
sha256sum "$RUNNER_TEMP/blood-runner"
