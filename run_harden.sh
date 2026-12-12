#!/usr/bin/env bash
# Local hardening: RTL -> GDS via LibreLane in Docker (matches ttihp27a action).
set -euo pipefail
source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh

./tt/tt_tool.py --pdk "$PDK" --harden 2>&1 | tee ~/harden.log | tail -40
echo HARDEN_DONE
