#!/usr/bin/env bash
# board_selftest.sh — the Z7-Lite FPGA self-test build, simulated.
#
# The 3-pin self-test build drives the design's real host SPI port from an
# on-chip SPI master and checks three things: the ID register reads
# 0x50450001, engine 0's IN_MAP writes and reads back, and BIT_PERIOD writes
# and reads back at the board clock. In a bitstream those two outcomes are
# LED1 (heartbeat) and LED2 (status); here it is one vvp run.
#
# This is the board bench without Vivado: it proves the wrapper, clock, reset,
# host SPI, register file and engine write/read path are wired correctly, and
# it is the same check `fpga/build.tcl` produces a bitstream for.
#
# Usage:
#   bash tools/board_selftest.sh          # build + run (~10 s)
#   bash tools/board_selftest.sh --debug  # + a per-cycle stage trace
#
# Exit 0 only on "SELFTEST PASS".
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
[ -f "$REPO/env.sh" ] && source "$REPO/env.sh" >/dev/null 2>&1
# env.sh honours an inherited PROTOEMU_REPO and cd's there; this script must
# still operate on the checkout it was invoked from.
cd "$REPO" || exit 1

DEBUG=""
[ "${1:-}" = "--debug" ] && DEBUG="-DDEBUG"

mkdir -p build
OUT=build/board_selftest.vvp
LOG=build/logs/board_selftest.log
mkdir -p build/logs

echo "=== compiling the self-test build ($(iverilog -V | head -1) ==="
iverilog -g2012 $DEBUG -DPE_SRAM_BEHAV -o "$OUT" \
  src/project.v src/pe_top.v src/pe_engine.v src/pe_sram_64x32.v \
  src/pe_sync.v src/spi_slave.v \
  fpga/selftest_spi.v fpga/z7010_selftest_top.v fpga/z7010_tb_selftest.v \
  2>&1 | tee "$LOG"
rc=${PIPESTATUS[0]}
[ "$rc" -eq 0 ] || { echo "!! compile failed ($rc)"; exit "$rc"; }

echo "=== running ==="
vvp "$OUT" 2>&1 | tee -a "$LOG"
rc=${PIPESTATUS[0]}

if grep -q 'SELFTEST PASS' "$LOG" && [ "$rc" -eq 0 ]; then
  echo "BOARD_SELFTEST_OK"
  exit 0
fi
echo "BOARD_SELFTEST_FAILED (log: $LOG)"
exit 1
