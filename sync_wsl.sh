#!/usr/bin/env bash
# Sync the canonical Windows checkout into the WSL working copy where the TT
# flow runs (excludes flow outputs: runs/, tt/, build/, submission files).
# Run this before any WSL-side test or harden.
#
# On a native Linux checkout there is no Windows source: the script then does
# nothing, and the clone itself is the working copy. If you keep a Windows
# mirror as well, point at it with PROTOEMU_SRC=/mnt/d/...
set -euo pipefail

SRC=${PROTOEMU_SRC:-/mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template}
DST="$HOME/asic/protoemu"

if [ ! -d "$SRC" ]; then
  echo "sync_wsl: no Windows source at $SRC (native Linux checkout), nothing to sync"
  exit 0
fi
if [ -d "$DST" ] && [ "$(cd "$SRC" && pwd -P)" = "$(cd "$DST" && pwd -P)" ]; then
  exit 0
fi
mkdir -p "$DST"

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
  --exclude 'verif/top/sim_build' \
  --exclude 'verif/top/results.xml' \
  --exclude 'verif/top/tb_top.fst' \
  --exclude 'verif/rustdv_tb/target' \
  --exclude 'verif/marlin_stress/target' \
  --exclude 'verif/formal/capture' \
  --exclude 'verif/formal/fifo' \
  --exclude 'verif/formal/config_crc' \
  --exclude 'verif/formal/bridge' \
  "$SRC/" "$DST/"

echo "synced D: -> $DST"
