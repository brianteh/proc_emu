#!/usr/bin/env bash
# File the bottleneck of every detailed-routing pass, for every run, as passes appear.
#
# `tools/drt_focus.py` can be run by hand, but a run is only useful for comparison
# if every pass leaves a record.  This loop sweeps the runs directory and, for
# each new per-pass DRC report, writes `maps/focus-passNN.md` and appends one line
# to `maps/focus.md`.  Idempotent: an existing report is never regenerated, so it
# can be restarted at any time and passes 1..N are filled in numerically.
#
# Deliberately independent of `drt_watchdog.sh`: that one decides whether to STOP
# a run and is opt-in (GATE=1); this one only records and always runs.  It never
# touches the flow or the container.
#
# usage: tools/drt_focus_watch.sh [run_dir] [interval_s] [idle_min]
#        with no run_dir, every run under ~/asic/protoemu/runs is swept.
# exit:  0 all runs quiet for idle_min, 4 nothing to do
set -uo pipefail
ARG=${1:-}
INTERVAL=${2:-45}
IDLE_MIN=${3:-25}
HERE=$(cd "$(dirname "$0")" && pwd)
RUNS_ROOT=$(dirname "${ARG:-$HOME/asic/protoemu/runs/x}")

say() { echo "$(date -u +%H:%M:%S) $*"; }

sweep() {
  local run=$1 n max seen=0
  max=$(ls "$run"/*openroad-detailedrouting/drt-run-*/tt_um_protoemu.drc-*.rpt 2>/dev/null |
        sed -E 's/.*drc-([0-9]+)\.rpt/\1/' | sort -n | tail -1)
  [ -z "$max" ] && return 0
  mkdir -p "$run/maps"
  for n in $(seq 1 "$max"); do
    local dest
    dest=$(printf '%s/maps/focus-pass%02d.md' "$run" "$n")
    [ -f "$dest" ] && continue
    if python3 "$HERE/drt_focus.py" "$run" --pass "$n" >/dev/null 2>"$run/maps/.focus-err-$n"; then
      say "$(basename "$run") pass $n -> $(basename "$dest")"
      seen=$((seen + 1))
    else
      say "$(basename "$run") pass $n: drt_focus.py failed, see maps/.focus-err-$n"
    fi
  done
  [ "$seen" -gt 0 ] && say "$(basename "$run"): $seen new report(s)"
  return 0
}

say "recording every DRT pass under $RUNS_ROOT"

while :; do
  if [ -n "$ARG" ]; then
    sweep "$ARG"
  else
    for d in "$RUNS_ROOT"/*/; do
      [ -d "$d" ] && sweep "${d%/}"
    done
  fi

  LOG=$(ls -t "$HOME"/*.podman.log 2>/dev/null | head -1)
  if [ -n "$LOG" ] && [ -z "$(find "$LOG" -mmin -"$IDLE_MIN" 2>/dev/null)" ]; then
    say "no log activity for ${IDLE_MIN} min; exiting"
    exit 0
  fi
  sleep "$INTERVAL"
done
