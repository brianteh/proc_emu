#!/usr/bin/env bash
# Run the cocotb RTL tests with Icarus Verilog.
set -euo pipefail
source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh

uv pip install -r test/requirements.txt
cd test
make -B SIM=icarus 2>&1 | tail -25
echo RTL_TEST_DONE
