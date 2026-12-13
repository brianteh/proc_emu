#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# with_lock.sh <lock-name> <command...>
#
# Serialize a suite run. `verif/engine` and `verif/top` each have one
# sim_build and one results.xml: two concurrent runs in the same directory
# delete each other's results mid-flight, and a caller then reads a verdict
# that belongs to someone else's test. This turns that race into a wait.
#
# It is a no-op if flock is unavailable (the devShell provides util-linux).
# LOCK_WAIT (seconds, default 1800) bounds the wait; a timeout is an error,
# not a silent fallback - a run that cannot get the lock has not run.
set -uo pipefail

if [ "$#" -lt 2 ]; then
  echo "usage: with_lock.sh <lock-name> <command...>" >&2
  exit 2
fi

name=$1
shift
root=${PROTOEMU_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
lockdir="$root/.locks"
mkdir -p "$lockdir"

if command -v flock >/dev/null 2>&1; then
  exec flock -w "${LOCK_WAIT:-1800}" "$lockdir/$name.lock" "$@"
fi

echo "with_lock: flock not found; running '$name' unserialized" >&2
exec "$@"
