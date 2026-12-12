#!/usr/bin/env bash
# Step 1 of local hardening: generate the LibreLane user config from info.yaml.
set -euo pipefail
source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh

./tt/tt_tool.py --pdk "$PDK" --create-user-config
echo USER_CONFIG_OK
