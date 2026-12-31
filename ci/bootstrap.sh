#!/usr/bin/env bash
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
# Tico's pool accepts remote-run on main. Its checkout is pinned to the
# exact runner source requested by the developer and carries no secrets.
if [[ "${RUNNER_ENVIRONMENT:-}" != github-hosted ]]; then
  test "${RUNNER_ENVIRONMENT:-}" = self-hosted
  test "${GITHUB_WORKFLOW_REF:-}" = 'ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main'
  test "${GITHUB_EVENT_NAME:-}" = workflow_dispatch
fi
case "$RUNNER_OS-$RUNNER_ARCH" in
  Linux-X64) arch=linux-x86_64; digest=6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b ;;
  Linux-ARM64) arch=linux-arm64; digest=657610f36a2c0b04148a651f2f1308f58ef304e11f2991a4b7e0ad2207db1bce ;;
  macOS-ARM64) arch=macos-arm64; digest=67037f4b13d6e8eacfd9f320dac2a02f9f6fe393263bed06d02ba281db2d9ee1 ;;
  *) exit 1 ;;
esac
# Follow the pinned runner's length-delimited source digest over this
# implementation's inputs. Normalize the stamp itself for repeated builds.
python3 - <<'PY'
from hashlib import sha256
from pathlib import Path
import os
import re

# The build of a release says which one it is. Without this it is a development build.
version = os.environ.get("RELEASE_VERSION", "")
if version:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?", version):
        raise SystemExit("RELEASE_VERSION must look like 0.7.1")
    desk = Path("src/release_desk.blood")
    text, count = re.subn(r'(?m)^(priv const BUILT_AS: str = "tico-runner )[^"]+"$', rf'\g<1>{version}"', desk.read_text())
    if count != 1:
        raise SystemExit("expected a single release declaration")
    desk.write_text(text)

main = Path("src/main.blood")
marker = b'priv const BUILD_ID: str = "unstamped"'
canonical, count = re.subn(rb'(?m)^priv const BUILD_ID: str = "(?:unstamped|[0-9a-f]{16})"$',
                           marker, main.read_bytes())
if count != 1:
    raise SystemExit("expected a single build ID declaration")
paths = [Path("ci/bootstrap.sh"), Path("package.blood")]
paths.extend(path for path in Path("src").rglob("*") if path.is_file())
digest = sha256()
for path in sorted(paths, key=Path.as_posix):
    data = canonical if path == main else path.read_bytes()
    digest.update(path.as_posix().encode() + b"\0")
    digest.update(str(len(data)).encode() + b"\0")
    digest.update(data)
stamp = digest.hexdigest()[:16].encode()
main.write_bytes(canonical.replace(marker, marker.replace(b"unstamped", stamp)))
PY
if [[ "${1:-}" == --stamp-only ]]; then exit 0; fi
stamp() { python3 -c 'import time; print(time.monotonic_ns())'; }
mkdir -p "$RUNNER_TEMP/compiler"
cd "$RUNNER_TEMP/compiler"
begin=$(stamp)
archive=blood-0.0.28-$arch.tar.gz
curl --fail --silent --show-error --location --retry 3 --proto '=https' \
  "https://github.com/anomalyco/blood/releases/download/v0.0.28/$archive" -o "$archive"
echo "$digest  $archive" | shasum -a 256 --check
tar -xzf "$archive"
binary=$(find . -type f -name blood -perm -100 -print -quit)
test -n "$binary"
"$binary" --version
dirname "$(realpath "$binary")" >> "$GITHUB_PATH"
boot=$(stamp)
clang --version | head -1
if [[ "$RUNNER_OS" == macOS ]]; then
  export SDKROOT="$(xcrun --sdk macosx --show-sdk-path)"
  echo "SDKROOT=$SDKROOT" >> "$GITHUB_ENV"
  sqlite3 -version
  exit 0
fi
pkg-config --modversion sqlite3
if ! pkg-config --exists libcurl || ! printf '#include <curl/curl.h>\n' | clang -E -x c - >/dev/null 2>&1; then
  sudo apt-get -qq update
  sudo apt-get -qq install --no-install-recommends -y libcurl4-openssl-dev
fi
pkg-config --modversion libcurl
ready=$(stamp)
printf '{"bootstrap_ns":%d,"native_dependencies_ns":%d}\n' "$((boot-begin))" "$((ready-boot))" > "$RUNNER_TEMP/setup.json"
