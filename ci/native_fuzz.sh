#!/usr/bin/env bash
# native_fuzz.sh SEED SECONDS: fuzz the C that parses outside input, one fuzzer per source file.
# A failure prints its input in Base64 and the command that runs the same seed.
set -uo pipefail
test "${GITHUB_ACTIONS:-}" = true || { echo "Run this in CI only"; exit 1; }
seed=$(( $1 % 2147483647 )) seconds=$2 out=$(mktemp -d) failed=0
names="live probe host process sqlite"
for name in $names; do
  # What the file calls in the others.
  case $name in
    probe) more=(src/isolation/users.c) ;;
    host|sqlite) more=(src/isolation/probe.c src/isolation/users.c) ;;
    *) more=() ;;
  esac
  clang -g -O1 -fno-omit-frame-pointer -fsanitize=fuzzer,address,undefined -fno-sanitize-recover=undefined \
    "tests/native/${name}_fuzz.c" "${more[@]}" -lcurl -lsqlite3 -lpthread -o "$out/$name" || exit 1
done
for name in $names; do
  "$out/$name" -seed="$seed" -max_total_time="$seconds" -max_len=8192 -timeout=20 -print_final_stats=1 \
    -artifact_prefix="$out/$name-" > "$out/$name.log" 2>&1 &
  echo $! > "$out/$name.pid"
done
for name in $names; do
  if wait "$(cat "$out/$name.pid")"; then
    echo "PASS $name: $(sed -n 's/^stat::number_of_executed_units: *//p' "$out/$name.log") inputs, $(grep -E '^#[0-9]+.*cov:' "$out/$name.log" | tail -1)"
  else
    failed=1
    echo "FAIL $name, seed $seed"
    grep -vE '^#[0-9]+|^INFO' "$out/$name.log" | tail -n 60
  fi
done
exit $failed
