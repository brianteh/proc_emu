#!/usr/bin/env bash
# Local hardening: RTL -> GDS via LibreLane in Docker (matches ttihp27a action).
set -euo pipefail
source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh

# The TT tool needs src/user_config.json, generated from src/config.json +
# info.yaml. It is a WSL-side generated file and is excluded from sync.
./tt/tt_tool.py --pdk "$PDK" --no-docker --create-user-config

./tt/tt_tool.py --pdk "$PDK" --no-docker --harden 2>&1 | tee ~/harden.log | tail -40
echo HARDEN_DONE
