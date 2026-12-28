#!/usr/bin/env bash
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "$RUNNER_ENVIRONMENT" = github-hosted
test "$RUNNER_OS-$RUNNER_ARCH" = Linux-X64
mkdir -p "$RUNNER_TEMP/compiler"
cd "$RUNNER_TEMP/compiler"
begin=$(date +%s%N)
archive=blood-0.0.25-linux-x86_64.tar.gz
curl --fail --silent --show-error --location --retry 3 --proto '=https' \
  "https://github.com/anomalyco/blood/releases/download/v0.0.25/$archive" -o "$archive"
echo "0c5e90877eda2a174500dbe02f37b35b0c5e771a7e60919b3eb42cb517fd7e84  $archive" | sha256sum --check
tar -xzf "$archive"
binary=$(find . -type f -name blood -perm -100 -print -quit)
test -n "$binary"
"$binary" --version
dirname "$(realpath "$binary")" >> "$GITHUB_PATH"
boot=$(date +%s%N)
clang --version | head -1
pkg-config --modversion sqlite3
if ! pkg-config --exists libcurl || ! printf '#include <curl/curl.h>\n' | clang -E -x c - >/dev/null 2>&1; then
  sudo apt-get -qq update
  sudo apt-get -qq install --no-install-recommends -y libcurl4-openssl-dev
fi
pkg-config --modversion libcurl
ready=$(date +%s%N)
printf '{"bootstrap_ns":%d,"native_dependencies_ns":%d}\n' "$((boot-begin))" "$((ready-boot))" > "$RUNNER_TEMP/setup.json"
