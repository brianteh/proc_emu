#!/usr/bin/env bash
# w2_mutants.sh — mutation checks for the 2b datapath.
#
# Each mutant plants one defect in the RTL; the USB suite MUST go red.
# A mutant that survives means the corresponding check is not really
# testing anything.
#
# Two hard-won rules are enforced here (see docs/W2_PROGRESS.md F22):
#   * the mutation is applied by exact-string replacement and VERIFIED —
#     a pattern that does not occur (or a sed delimiter clash) aborts the
#     run instead of silently testing the unmodified design;
#   * "killed" is decided from results.xml (failures + errors > 0), not
#     from grepping the log — every passing run contains the text
#     "FAIL=0", which a grep-based check mistakes for a failure.
#
# Usage (inside WSL):  bash tools/w2_mutants.sh
# Exit status 0 only if every mutant is killed.
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || exit 1
bash "$REPO/sync_wsl.sh" >/dev/null

ENGINE=src/pe_engine.v
LOGDIR=build/logs
mkdir -p "$LOGDIR"
cp "$ENGINE" "$ENGINE.orig"
trap 'cp "$ENGINE.orig" "$ENGINE" 2>/dev/null; rm -f "$ENGINE.orig"' EXIT

# apply_mutation <old> <new> [all]
# Exits non-zero (aborting the whole run) unless the replacement actually
# happened: exactly once by default, or at least once with "all".
apply_mutation() {
  python3 - "$ENGINE" "$1" "$2" "${3:-one}" <<'PY'
import sys
from pathlib import Path

path, old, new, mode = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
src = path.read_text()
n = src.count(old)
if n == 0:
    sys.exit(f"FATAL: mutation pattern not found: {old!r}")
if mode == "one" and n != 1:
    sys.exit(f"FATAL: mutation pattern occurs {n} times (need 1): {old!r}")
path.write_text(src.replace(old, new))
print(f"  applied: {old!r} -> {new!r}  ({n} site(s))")
PY
}

# run_suite <logfile> — returns the number of failed+errored tests.
# 99 means the suite did not even produce results.xml (build/elab error,
# which also counts as a kill).
run_suite() {
  local log="$1"
  ( cd verif/engine && rm -rf sim_build results.xml && \
    COCOTB_TEST_MODULES=test_usb make SIM=icarus ) > "$log" 2>&1
  python3 - <<'PY'
# cocotb writes JUnit XML with no failures= attribute: a failed test is a
# <testcase> that CONTAINS a <failure> or <error> child. Count those.
import xml.etree.ElementTree as ET
try:
    root = ET.parse("verif/engine/results.xml").getroot()
except Exception:
    print(99)
    raise SystemExit
n = 0
for tc in root.iter("testcase"):
    if tc.find("failure") is not None or tc.find("error") is not None:
        n += 1
print(n)
PY
}

mutate() {
  local name="$1" from="$2" to="$3" mode="${4:-one}"
  local log="$LOGDIR/mutant_$(echo "$name" | tr ' ' '_' | tr -cd 'A-Za-z0-9_').log"

  echo "------------------------------------------------------------------"
  echo "MUTANT: $name"
  apply_mutation "$from" "$to" "$mode" || {
    echo "MUTANT NOT APPLIED: $name — aborting (a check that cannot fail"
    echo "is worse than no check)"
    exit 1
  }
  fails=$(run_suite "$log")
  cp "$ENGINE.orig" "$ENGINE"          # restore before judging
  echo "  failed/errored tests: $fails   (log: $log)"
  if [ "${fails:-0}" -ge 1 ]; then
    echo "MUTANT KILLED: $name"
  else
    echo "MUTANT SURVIVED: $name — CHECK IS DEAD"
    exit 1
  fi
}

# 1. USB stuffer threshold 6 -> 5: a stuff bit inserted one bit early
mutate "USB stuff threshold off-by-one" \
  "4'd6   // USB: after six 1s" \
  "4'd5   // USB: after six 1s"

# 2. NRZI decode inverted: a transition now decodes as 1
mutate "NRZI decode inverted" \
  "decoded = ~edge_seen;" \
  "decoded = edge_seen;"

# 3. CRC fed with inverted data bits (swap the 0/1 input selection)
mutate "CRC feed inverted" \
  "crc <= logical ? crc_fb1 : crc_fb0;" \
  "crc <= logical ? crc_fb0 : crc_fb1;"

# 4. destuffer threshold 6 -> 5 (both USB and CAN branches)
mutate "destuffer threshold off-by-one" \
  "rx_rle >= stuff_thr" \
  "rx_rle >= stuff_thr - 1" \
  all

echo "------------------------------------------------------------------"
echo "ALL_MUTANTS_KILLED"
