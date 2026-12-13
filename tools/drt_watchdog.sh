#!/usr/bin/env bash
# Stop the harden when detailed routing STOPS IMPROVING.
#
# Two lessons are baked in:
#
#   * a fixed pass number is the wrong gate -- this design read
#     16,197 -> 15,177 -> 5,507 over three passes, so "halved by pass 10" would
#     have judged a layout that was still collapsing;
#   * a single bad pass is not a trend -- pass 17 read 4,746 after pass 15's
#     2,926, because DRT restarts phases and the count climbs while it rips up.
#     So the gate compares the BEST count of the last N passes with the best of
#     the N before it, and only stops when ten passes bring no new minimum.
#
# Liveness is judged from the log's modification time, not by asking the
# container runtime: the Docker daemon died seven times, and its log showed
# this watchdog's API polling immediately before each death.
#
# usage: tools/drt_watchdog.sh <run_dir> <flow_log> [window]
# exit:  0 the flow finished or routing reached zero / 3 halted / 4 not running
set -uo pipefail
RUN=${1:?usage: drt_watchdog.sh <run_dir> <flow_log> [window]}
LOG=${2:?usage: drt_watchdog.sh <run_dir> <flow_log> [window]}
WIN=${3:-5}
HERE=$(cd "$(dirname "$0")" && pwd)
VERDICT="$RUN/drt_gate.txt"
IMG=ghcr.io/librelane/librelane:3.1.0.dev8

say() { echo "$(date -u +%H:%M:%S) $*" | tee -a "$VERDICT"; }

halt() {
  say "GATE: $1"
  say "GATE: flow stopped -- routing is not declining"
  if command -v podman >/dev/null 2>&1; then
    podman kill "$RUN" >/dev/null 2>&1
  fi
  for c in $(docker ps -q --filter "ancestor=$IMG" 2>/dev/null); do
    docker kill "$c" >/dev/null 2>&1
  done
  pkill -f "librelane" >/dev/null 2>&1
  exit 3
}

say "watching $RUN: stop when $((2 * WIN)) passes bring no new minimum"

while :; do
  sleep 60
  C=$(python3 "$HERE/drt_counts.py" "$RUN" 2>/dev/null)
  N=$(echo "${C:-}" | wc -w)
  if [ "$N" -gt 0 ]; then
    LAST=$(echo "$C" | awk '{print $NF}')
    [ "$LAST" -eq 0 ] && { say "routing reached 0 violations; watchdog exits"; exit 0; }
    if [ "$N" -ge $((2 * WIN)) ]; then
      RECENT=$(echo "$C" | awk -v n="$WIN" '{for (i = NF - n + 1; i <= NF; i++) print $i}' | sort -n | head -1)
      PRIOR=$(echo "$C"  | awk -v n="$WIN" '{for (i = NF - 2*n + 1; i <= NF - n; i++) print $i}' | sort -n | head -1)
      if [ "$RECENT" -ge "$PRIOR" ]; then
        halt "best of the last $WIN passes = $RECENT, best of the $WIN before = $PRIOR: no new minimum"
      fi
      say "improving: minimum $PRIOR -> $RECENT; latest $LAST; flow continues"
    fi
  fi
  if [ ! -f "$LOG" ]; then
    say "the log is gone; watchdog exits"
    exit 4
  fi
  if [ -z "$(find "$LOG" -mmin -12 2>/dev/null)" ]; then
    say "the log has not changed for 12 minutes; watchdog exits"
    exit 4
  fi
done
