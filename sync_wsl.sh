#!/usr/bin/env bash
# Sync the canonical repo (Windows D:) into the WSL working copy where the
# TT flow runs. Excludes flow outputs (runs/, tt/, submission) which only
# exist in WSL. Run this before any WSL-side test or harden.
set -euo pipefail

SRC=/mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template
DST="$HOME/asic/protoemu"

rsync -a --delete \
  --exclude '.git' \
  --exclude 'tt' \
  --exclude 'runs' \
  --exclude 'tt_submission' \
  --exclude 'src/user_config.json' \
  --exclude 'src/config_merged.json' \
  --exclude 'build' \
  --exclude 'test/sim_build' \
  --exclude 'test/results.xml' \
  --exclude 'test/gate_level_netlist.v' \
  --exclude 'test/tb.fst' \
  --exclude 'verif/engine/sim_build' \
  --exclude 'verif/engine/results.xml' \
  --exclude 'verif/engine/tb_engine.fst' \
  "$SRC/" "$DST/"

echo "synced D: -> $DST"
