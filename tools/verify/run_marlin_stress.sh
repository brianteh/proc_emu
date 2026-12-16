#!/usr/bin/env bash
# Fast Marlin/Verilator stress regression over pe_top (no cocotb/Python loop).
#   bash tools/verify/run_marlin_stress.sh
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || { echo "marlin_stress: missing $HOME/asic/protoemu" >&2; exit 1; }
bash "$REPO/sync_wsl.sh" >/dev/null || true
export PATH="$HOME/.cargo/bin:$PATH"
mkdir -p build/logs

cd verif/marlin_stress
cargo test --release -- --nocapture --test-threads=1 2>&1 | tee "$HOME/asic/protoemu/build/logs/marlin_stress.log"
echo "MARLIN_STRESS_ALL_PASS"
