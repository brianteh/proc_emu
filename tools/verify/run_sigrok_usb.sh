#!/usr/bin/env bash
# External USB low-speed signalling check with sigrok-cli's usb_signalling
# decoder (independent of our RTL, golden model and Python test decoder).
#
#   bash tools/verify/run_sigrok_usb.sh
#
# Requires sigrok-cli + its usb_signalling decoder (Ubuntu: apt install
# sigrok-cli).  A user-local extract is also picked up from
# $HOME/sigrok-local/{usr/bin,usr/lib/x86_64-linux-gnu,usr/share/libsigrokdecode}.
# The runner simulates the pair-mode top test on Icarus, extracts the scalar
# D+/D- probes as a rescaled 1.5 Mbit/s VCD, runs sigrok usb_signalling, and
# verifies the decoded SYNC/PID/payload/CRC/EOP stream.
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || { echo "sigrok_usb: missing $HOME/asic/protoemu" >&2; exit 1; }
bash "$REPO/sync_wsl.sh" >/dev/null || true
mkdir -p build/logs

if ! command -v sigrok-cli >/dev/null 2>&1; then
  if [ -x "$HOME/sigrok-local/usr/bin/sigrok-cli" ]; then
    export PATH="$HOME/sigrok-local/usr/bin:$PATH"
    export LD_LIBRARY_PATH="$HOME/sigrok-local/usr/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH:-}"
    export SIGROKDECODE_DIR="$HOME/sigrok-local/usr/share/libsigrokdecode/decoders"
  else
    echo "sigrok_usb: sigrok-cli not found; install it (Ubuntu: apt install sigrok-cli)" >&2
    exit 2
  fi
fi

echo "=== sigrok usb_signalling external check ==="
echo "cli: $(sigrok-cli --version | head -1)"

for p in programs/*.asm; do
  python3 tools/asm.py "$p" -o "build/$(basename "$p" .asm)" >/dev/null
done

( cd verif/top && rm -rf sim_build results.xml tb_top.fst && \
  COCOTB_TEST_FILTER=test_usb_tx_pair_pins_and_open_drain \
  make -B SIM=icarus ) > build/logs/sigrok_usb_pair_sim.log 2>&1

python3 tools/fst_to_vcd.py verif/top/tb_top.fst -o build/usb_pair_top.vcd
python3 tools/sigrok_usb_pair.py prepare build/usb_pair_top.vcd build/usb_pair_sigrok.vcd

sigrok-cli -i build/usb_pair_sigrok.vcd -I vcd \
  -P "usb_signalling:dp=usb_dp:dm=usb_dm:signalling=low-speed" \
  -A usb_signalling > build/logs/sigrok_usb_pair.log 2> build/logs/sigrok_usb_pair.err
python3 tools/sigrok_usb_pair.py check build/logs/sigrok_usb_pair.log
echo "SIGROK_USB_SIGNALLING_PASS"
