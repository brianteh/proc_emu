#!/usr/bin/env bash
# Week-1 build + test: assemble the example programs, run the RTL-vs-golden
# co-simulation with Icarus, and run the synthesis probe.
# Usage (inside WSL, after env.sh):
#   bash tools/w1_build.sh            # assemble + co-sim
#   bash tools/w1_build.sh --synth    # + synthesis probe (yosys + CMOS5L)
set -euo pipefail

case "${1:-}" in
  -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
esac

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$REPO/env.sh"

# env.sh exports PROTOEMU_REPO (the directory holding env.sh, unless one was
# inherited). An inherited value is honoured; otherwise the root this script
# computed is used. There is deliberately no hard-coded absolute path here
# (AGENTS.md section 6): a missing export must not turn the build into a
# blind `cd` into nothing, so a root that does not exist is a NAMED failure.
ROOT=${PROTOEMU_REPO:-$REPO}
if [ ! -d "$ROOT" ]; then
  echo "$(basename "$0"): repo root not found: $ROOT" >&2
  echo "  set PROTOEMU_REPO to the checkout to build, or unset it to use $REPO" >&2
  exit 1
fi
export PROTOEMU_REPO=$ROOT
cd "$ROOT" || exit 1
bash "$REPO/sync_wsl.sh" >/dev/null

echo "=== assembling programs ==="
mkdir -p build
for p in uart_tx uart_tx_rdy uart_rx spi_master spi_master_paced spi_master_rdy spi_slave i2c_master usb_tx usb_rx usb_rx_chain madeup_sync5 madeup_sync5_paced madeup_sync5_tx madeup_sync5_tx_rdy madeup_sync5_gen madeup_sync5_gen_paced madeup_sync5_gen_rdy madeup_async8n2_tx madeup_async8n2_rx madeup_extclk_rx; do
  python tools/asm.py programs/$p.asm -o build/$p
done

echo "=== RTL vs golden co-simulation (icarus) ==="
cd verif/engine
bash "$REPO/tools/with_lock.sh" verif-engine \
  sh -c 'rm -rf sim_build results.xml && make -B SIM=icarus' 2>&1 | tail -30
echo CO_SIM_OK

if [ "${1:-}" = "--synth" ]; then
  echo "=== synthesis probe (yosys, CMOS5L worst-corner liberty) ==="
  cd "$ROOT" || exit 1
  LIB="$CIEL_PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_slow_1p08V_125C.lib"
  # `|| true`: under `set -e` + `pipefail` a failing find (no PDK directory)
  # would abort the script before the skip check below, turning a skip into
  # a red run.
  [ -f "$LIB" ] || LIB=$(find "$CIEL_PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib" -name '*slow*.lib' 2>/dev/null | head -1 || true)
  # The probe maps to the real standard cells, so it needs the PDK. On a
  # machine that only runs the RTL loop (no PDK, e.g. a fresh nix shell) this
  # is a skip, not a failure - and it says so by name, so a caller cannot
  # mistake the skip for a pass. `make synth` does the generic yosys count.
  if [ ! -f "$LIB" ]; then
    echo "lib: (none - PDK not present at CIEL_PDK_ROOT=$CIEL_PDK_ROOT)"
    echo "SYNTH_PROBE_SKIPPED_NO_PDK"
    exit 0
  fi
  echo "lib: $LIB"

  echo "--- variant A: engine with 64-word FLOP program store ---"
  # pe_engine instantiates pe_sram_64x32 unconditionally; without the file
  # and -DPE_SRAM_BEHAV, `synth -top pe_engine` dies at hierarchy -check on
  # the unresolved PDK macro. That made these probes fail on every machine
  # that actually had the PDK.
  yosys -p "read_verilog -DPE_SRAM_BEHAV src/pe_sram_64x32.v src/pe_engine.v; synth -top pe_engine -flatten; dfflibmap -liberty $LIB; abc -liberty $LIB; stat -liberty $LIB; write_verilog -noattr build/engine_synth.v" \
      > build/synth_engine.log 2>&1 || { tail -30 build/synth_engine.log; exit 1; }
  grep -E "^\s+[0-9]+ cells|Chip area|sequential elements" build/synth_engine.log

  echo "--- variant B: engine core only (PROG_DEPTH=4, store cost removed) ---"
  yosys -p "read_verilog -DPE_SRAM_BEHAV src/pe_sram_64x32.v src/pe_engine.v; chparam -set PROG_DEPTH 4 pe_engine; synth -top pe_engine -flatten; dfflibmap -liberty $LIB; abc -liberty $LIB; stat -liberty $LIB" \
      > build/synth_core.log 2>&1 || { tail -30 build/synth_core.log; exit 1; }
  grep -E "^\s+[0-9]+ cells|Chip area|sequential elements" build/synth_core.log
  echo SYNTH_PROBE_OK
fi
