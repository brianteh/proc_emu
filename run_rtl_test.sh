#!/usr/bin/env bash
# RTL test of the real chip top (host SPI + engines + bridge), not the old
# smoke design. Assembles the demo programs then runs the cocotb top suite.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$REPO/env.sh"

# env.sh exports PROTOEMU_REPO (the directory holding env.sh) unless one was
# inherited; this script sits at the top level, so its own directory IS the
# repo root. PROTOEMU_REPO wins, else the root computed above. No hard-coded
# absolute path (AGENTS.md section 6): a root that does not exist is a NAMED
# failure, not a blind `cd` into nothing.
ROOT=${PROTOEMU_REPO:-$REPO}
if [ ! -d "$ROOT" ]; then
  echo "$(basename "$0"): repo root not found: $ROOT" >&2
  echo "  set PROTOEMU_REPO to the checkout to test, or unset it to use $REPO" >&2
  exit 1
fi
export PROTOEMU_REPO=$ROOT
cd "$ROOT" || exit 1
# Every program the top suite loads.  The list used to be hand-written, so a
# new .asm could be added and the suite would fail on a missing build/*.bin
# instead of on the behaviour under test.
for p in programs/*.asm; do
  python3 tools/asm.py "$p" -o "build/$(basename "$p" .asm)" || exit 1
done

cd verif/top
make -B SIM=icarus 2>&1 | tail -18
echo RTL_TEST_DONE
