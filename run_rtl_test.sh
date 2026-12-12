#!/usr/bin/env bash
# RTL test of the real chip top (host SPI + engines + bridge), not the old
# smoke design. Assembles the demo programs then runs the cocotb top suite.
set -euo pipefail
source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh

cd "$HOME/asic/protoemu"
python3 tools/asm.py programs/uart_tx.asm -o build/uart_tx
python3 tools/asm.py programs/uart_rx.asm -o build/uart_rx

cd verif/top
make -B SIM=icarus 2>&1 | tail -18
echo RTL_TEST_DONE
