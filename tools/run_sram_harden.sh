#!/usr/bin/env bash
# SRAM program-store variant: RTL -> GDS, with a pass-10 detailed-routing gate.
#
# Layout (2026-12-13): the tightly stacked macros that measured the best global
# route on this design (GRT 64.2 %, DRT pass 0 = 4,189), rather than the spread
# layouts, which measured worse (66.5 % / 67.9 % and 12k-53k at pass 0).
#
# The gate (tools/drt_watchdog.sh, halting policy) stops the flow at pass 10 if
# the violation count has not at least halved against pass 0, so a layout that
# is not converging costs ten passes instead of sixty-four.
#
#   tools/run_sram_harden.sh [run-tag]
set -uo pipefail
RUN=${1:-sram_g8}
REPO=/mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template

export PDK_ROOT="$HOME/ttsetup/pdk"
export PDK=ihp-sg13cmos5l
source "$HOME/ttsetup/venv/bin/activate"
cd "$HOME/asic/protoemu" || exit 1

# D: (canonical) -> WSL copy the flow runs in, then config.json + info.yaml ->
# src/config_merged.json.
bash "$REPO/sync_wsl.sh"
./tt/tt_tool.py --pdk "$PDK" --no-docker --create-user-config

mkdir -p "runs/$RUN"
LOG="$HOME/$RUN.log"

nohup bash tools/drt_watchdog.sh "runs/$RUN" "$LOG" 10 0.5 \
  > "$HOME/$RUN.watchdog.log" 2>&1 &

python -m librelane --pdk-root "$PDK_ROOT" --docker-no-tty --dockerized \
  --pdk-root "$PDK_ROOT" --pdk "$PDK" \
  --run-tag "$RUN" --force-run-dir "runs/$RUN" \
  src/config_merged.json > "$LOG" 2>&1
echo "EXIT=$?" >> "$LOG"
