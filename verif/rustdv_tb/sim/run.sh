#!/usr/bin/env bash
# Build and run the rustdv VPI testbench on Icarus Verilog.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)

source "$REPO/env.sh" >/dev/null
bash "$REPO/sync_wsl.sh" >/dev/null || true
cd "$HOME/asic/protoemu" || exit 1
# Build from the synced Linux working copy so CARGO_MANIFEST_DIR/repo_root
# resolves to the fast ext4 tree, not the /mnt/d mount.
CRATE="$HOME/asic/protoemu/verif/rustdv_tb"
cd "$CRATE"

export PATH="$HOME/.cargo/bin:$PATH"
TMP_ROOT="/tmp/rustdv-$(id -u)"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$TMP_ROOT/pe-target}"
BUILD="${SIM_BUILD_DIR:-$TMP_ROOT/pe-rustdv}"
mkdir -p "$BUILD"

cargo build --release 2>&1 | tail -30
LIB="$CARGO_TARGET_DIR/release/libpe_rustdv_tb.so"
cp "$LIB" "$BUILD/pe_rustdv_tb.vpi"

export RUSTDV_TOP=pe_top
export RUSTDV_RANDOM_SEED="${RUSTDV_RANDOM_SEED:-1}"
export RUSTDV_RESULTS_XML="${RUSTDV_RESULTS_XML:-$BUILD/results.xml}"

cd "$HOME/asic/protoemu"
mkdir -p build/logs
# Packages programs if needed for tests; assemble once here for speed.
for p in programs/*.asm; do
  python3 tools/asm.py "$p" -o "build/$(basename "$p" .asm)" >/dev/null
done
iverilog -g2012 -DPE_SRAM_BEHAV -o "$BUILD/sim.vvp" -s pe_top \
  "$CRATE/sim/timescale.v" \
  src/pe_sram_256x32.v src/pe_sync.v src/spi_slave.v src/pe_engine.v src/pe_top.v
vvp -M "$BUILD" -m pe_rustdv_tb "$BUILD/sim.vvp" 2>&1 | tee "$HOME/asic/protoemu/build/logs/rustdv_tb.log"
grep -q 'REGRESSION: PASS' "$HOME/asic/protoemu/build/logs/rustdv_tb.log"
