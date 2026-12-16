#!/usr/bin/env bash
# Build and run the rustdv 0.3 UVM-analog testbench on Icarus VPI.
#   bash tools/verify/run_rustdv.sh
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
source "$REPO/env.sh" >/dev/null
bash "$REPO/sync_wsl.sh" >/dev/null || true
cd "$HOME/asic/protoemu" || { echo "rustdv: missing $HOME/asic/protoemu" >&2; exit 1; }
export PATH="$HOME/.cargo/bin:$PATH"
mkdir -p build/logs

bash "$HOME/asic/protoemu/verif/rustdv_tb/sim/run.sh" 2>&1 | tee "$HOME/asic/protoemu/build/logs/rustdv_runner.log"
if ! grep -q 'REGRESSION: PASS' "$HOME/asic/protoemu/build/logs/rustdv_tb.log"; then
  echo "RUSTDV_TB_FAIL (no REGRESSION: PASS in log)"
  exit 1
fi
echo "RUSTDV_TB_ALL_PASS"
