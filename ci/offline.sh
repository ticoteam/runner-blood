#!/bin/bash
# Run a command as the calling user with no network but this computer's own.
# The namespace has a loopback device and nothing else, so an address outside it
# cannot be reached by any means. Names are asked of 127.0.0.1, where the test
# answers them, and low ports are open to an ordinary user in here only.
# It is meant for a hosted machine, which is thrown away with its temporary files.
set -euo pipefail
work=$(mktemp -d)
echo 'nameserver 127.0.0.1' > "$work/resolv.conf"
printf 'passwd: files\ngroup: files\nhosts: files dns\n' > "$work/nsswitch.conf"
printf '127.0.0.1 localhost %s\n' "$(hostname)" > "$work/hosts"
# shellcheck disable=SC2016  # the inner shell expands its own arguments
sudo unshare --net --mount bash -c '
  set -euo pipefail
  work=$1 uid=$2 gid=$3; shift 3
  ip link set lo up
  sysctl -qw net.ipv4.ip_unprivileged_port_start=0
  for name in resolv.conf nsswitch.conf hosts; do mount --bind "$work/$name" "/etc/$name"; done
  exec setpriv --reuid "$uid" --regid "$gid" --init-groups --no-new-privs "$@"
' offline "$work" "$(id -u)" "$(id -g)" env "HOME=$HOME" "PATH=$PATH" "$@"
