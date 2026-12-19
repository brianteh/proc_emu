#!/usr/bin/env bash
# Week-1 build + test: assemble the example programs, run the RTL-vs-golden
# co-simulation with Icarus, and run the synthesis probe.
# Usage (inside WSL, after env.sh):
#   bash tools/w1_build.sh            # assemble + co-sim
#   bash tools/w1_build.sh --synth    # + synthesis probe (yosys + CMOS5L)
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$REPO/env.sh"

cd ~/asic/protoemu
bash "$REPO/sync_wsl.sh" >/dev/null

echo "=== assembling programs ==="
mkdir -p build
# glob, not a hand-written list: a new .asm must not require editing this script
for p in programs/*.asm; do
  python3 tools/asm.py "$p" -o "build/$(basename "$p" .asm)"
done

echo "=== RTL vs golden co-simulation (icarus) ==="
cd verif/engine
rm -rf sim_build results.xml
make -B SIM=icarus 2>&1 | tail -30
echo CO_SIM_OK

if [ "${1:-}" = "--synth" ]; then
  echo "=== synthesis probe (yosys, CMOS5L worst-corner liberty) ==="
  cd ~/asic/protoemu
  LIB="$CIEL_PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_slow_1p08V_125C.lib"
  [ -f "$LIB" ] || LIB=$(find "$CIEL_PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib" -name '*slow*.lib' | head -1)
  echo "lib: $LIB"

  echo "--- variant A: engine + 64x32 program store (behavioural model) ---"
  yosys -p "read_verilog -DPE_SRAM_BEHAV src/pe_sram_256x32.v src/pe_engine.v; synth -top pe_engine -flatten; dfflibmap -liberty $LIB; abc -liberty $LIB; stat -liberty $LIB; write_verilog -noattr build/engine_synth.v" \
      > build/synth_engine.log 2>&1 || { tail -30 build/synth_engine.log; exit 1; }
  grep -E "^\s+[0-9]+ cells|Chip area|sequential elements" build/synth_engine.log

  echo "--- variant B: engine core only (program store blackboxed) ---"
  yosys -p "read_verilog -DPE_SRAM_BEHAV src/pe_sram_256x32.v src/pe_engine.v; blackbox pe_sram_256x32; synth -top pe_engine -flatten; dfflibmap -liberty $LIB; abc -liberty $LIB; stat -liberty $LIB" \
      > build/synth_core.log 2>&1 || { tail -30 build/synth_core.log; exit 1; }
  grep -E "^\s+[0-9]+ cells|Chip area|sequential elements" build/synth_core.log
  echo SYNTH_PROBE_OK
fi
