#!/usr/bin/env bash
# Build the Verilated model and run the Rust UVM-like verification tests.
# Requires the Rust toolchain (cargo/rustc, usually in ~/.cargo/bin).
#   bash tools/verify/run_rust_uvm.sh
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || { echo "rust_uvm: missing $HOME/asic/protoemu" >&2; exit 1; }
bash "$REPO/sync_wsl.sh" >/dev/null || true
export PATH="$HOME/.cargo/bin:$PATH"

mkdir -p build/logs
# Programs are assembled on demand by the Rust test loader too; assembling
# here keeps a fresh checkout fast and gives the standard .bin/.cfg.json set.
for p in programs/*.asm; do
  python3 tools/asm.py "$p" -o "build/$(basename "$p" .asm)" >/dev/null
done

cd verif/uvm_rs
cargo test -- --test-threads=1 --nocapture 2>&1 | tee "$HOME/asic/protoemu/build/logs/rust_uvm.log"
echo "RUST_UVM_ALL_PASS"
