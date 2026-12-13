#!/usr/bin/env bash
# SRAM program-store variant: RTL -> GDS, with a pass-10 detailed-routing gate.
#
# Layout (2026-12-13): the tightly stacked macros that measured the best global
# route on this design (GRT 64.2 %), rather than the spread layouts, which
# measured worse (66.5 % / 67.9 %, and 12k-53k violations at pass 0).
#
# The gate (tools/drt_watchdog.sh) stops the flow only when the violation count
# has STOPPED FALLING over a lookback window -- a fixed pass number is the wrong
# test, because a run can be at 16k, 15k, then 5k and still be converging.
#
#   tools/run_sram_harden.sh [run-tag] [resume-from-step]
#
# A resume keeps the run directory: completed steps load from their
# state_out.json, and an interrupted step is dropped so it keeps its
# canonical stage number.
#
# WHICH STEP TO RESUME FROM: one that CHANGES THE NETLIST invalidates the
# global-route guides, and resuming straight into DetailedRouting then dies
# with
#     [DRT-0218] Guide is not connected to design for net _NNNNN_
# Antenna diode insertion is such a step, so after a crash in or after
# RepairAntennas resume from OpenROAD.GlobalRouting (2026-12-13: resuming
# from RepairAntennas failed exactly this way).  Resuming from
# OpenROAD.GlobalRouting re-runs the guide-producing steps for the netlist
# the flow actually has.
set -uo pipefail
RUN=${1:-sram_g8}
FROM=${2:-}
REPO=/mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template

export PDK_ROOT="$HOME/ttsetup/pdk"
export PDK=ihp-sg13cmos5l
source "$HOME/ttsetup/venv/bin/activate"
cd "$HOME/asic/protoemu" || exit 1

# D: (canonical) -> WSL copy the flow runs in.  A resume must not re-copy a run
# directory, and sync_wsl.sh excludes runs/.
bash "$REPO/sync_wsl.sh"
./tt/tt_tool.py --pdk "$PDK" --no-docker --create-user-config

mkdir -p "runs/$RUN"
LOG="$HOME/$RUN.log"
ARGS=()
if [ -n "$FROM" ]; then
  for d in runs/$RUN/[0-9][0-9]-*/; do
    if [ -f "$d/state_in.json" ] && [ ! -f "$d/state_out.json" ]; then
      echo "resume: dropping incomplete step $d"
      rm -rf "$d"
    fi
  done
  ARGS+=(--from "$FROM")
  LOG="$HOME/$RUN.resume.log"
fi

nohup bash tools/drt_watchdog.sh "runs/$RUN" "$LOG" \
  > "$HOME/$RUN.watchdog.log" 2>&1 &

python -m librelane --pdk-root "$PDK_ROOT" --docker-no-tty --dockerized \
  --pdk-root "$PDK_ROOT" --pdk "$PDK" \
  --run-tag "$RUN" --force-run-dir "runs/$RUN" "${ARGS[@]}" \
  src/config_merged.json > "$LOG" 2>&1
echo "EXIT=$?" >> "$LOG"
