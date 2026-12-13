#!/usr/bin/env bash
# RTL test of the real chip top (host SPI + engines + bridge), not the old
# smoke design. Assembles the demo programs then runs the cocotb top suite.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$REPO/env.sh"

cd "${PROTOEMU_REPO:-$HOME/asic/protoemu}"
# Every program the top suite loads.  The list used to be hand-written, so a
# new .asm could be added and the suite would fail on a missing build/*.bin
# instead of on the behaviour under test.
for p in programs/*.asm; do
  python3 tools/asm.py "$p" -o "build/$(basename "$p" .asm)" || exit 1
done

cd verif/top
make -B SIM=icarus 2>&1 | tail -18
echo RTL_TEST_DONE
