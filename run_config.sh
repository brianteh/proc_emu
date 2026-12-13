#!/usr/bin/env bash
# Step 1 of local hardening: generate the LibreLane user config from info.yaml.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$REPO/env.sh"

./tt/tt_tool.py --pdk "$PDK" --create-user-config
echo USER_CONFIG_OK
