#!/usr/bin/env bash
# stuff_thr_mutants.sh — mutation checks for the programmable stuffer threshold.
#
# Each mutant plants one defect in the stuffer threshold RTL; test_stuff_thr
# MUST go red. Same rules as w2_mutants.sh: exact-string replacement verified,
# failures counted from results.xml <failure>/<error> children.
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

fail_count() {
  python3 - <<'PY'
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

run_tests() {
  local log="$1"
  ( cd verif/engine && rm -rf sim_build results.xml && \
    COCOTB_TEST_MODULES=test_stuff_thr make SIM=icarus ) > "$log" 2>&1
  fail_count
}

mutate() {
  local name="$1" from="$2" to="$3"
  local log="$LOGDIR/stuff_thr_mutant_$(echo "$name" | tr ' ' '_' | tr -cd 'A-Za-z0-9_').log"
  echo "------------------------------------------------------------------"
  echo "MUTANT: $name"
  if ! python3 - "$ENGINE" "$from" "$to" <<'PY'
import sys
from pathlib import Path
p, old, new = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
s = p.read_text()
n = s.count(old)
if n != 1:
    sys.exit(f"FATAL: mutation pattern occurs {n} times (need 1): {old!r}")
p.write_text(s.replace(old, new))
print(f"  applied: {old!r} -> {new!r}")
PY
  then
    echo "MUTANT NOT APPLIED: $name — aborting"
    exit 1
  fi
  fails=$(run_tests "$log")
  cp "$ENGINE.orig" "$ENGINE"
  echo "  failed/errored tests: $fails   (log: $log)"
  if [ "${fails:-0}" -ge 1 ]; then
    echo "MUTANT KILLED: $name"
  else
    echo "MUTANT SURVIVED: $name — CHECK IS DEAD"
    exit 1
  fi
}

# 1. threshold override field ignored (hard-wired to USB 6)
mutate "threshold override ignored" \
  "wire [3:0]  stuff_thr = (cd_stuff_thr != 4'd0) ? cd_stuff_thr" \
  "wire [3:0]  stuff_thr = (cd_stuff_thr != 4'd0) ? 4'd6"

# 2. legacy USB default changed from 6 to 5
mutate "USB default threshold wrong" \
  ": (cd_stuff == 2'd1) ? 4'd6" \
  ": (cd_stuff == 2'd1) ? 4'd5"

# 3. TX stuffer fires one bit late (USB branch)
mutate "TX stuffer fires late" \
  "            tx_rle <= tx_rle + 4'd1;
            if (tx_rle + 4'd1 >= stuff_thr)
              tx_stuff_pend <= 1'b1;
          end else
            tx_rle <= 4'd0;" \
  "            tx_rle <= tx_rle + 4'd1;
            if (tx_rle >= stuff_thr)
              tx_stuff_pend <= 1'b1;
          end else
            tx_rle <= 4'd0;"

# 4. CAN inserted stuff bit is always 0 instead of the complement
mutate "CAN stuff bit not complement" \
  "drive = (cd_stuff == 2'd1) ? 1'b0 : ~tx_last;" \
  "drive = 1'b0;"

# 5. RX destuffer discards one bit early
mutate "RX destuffer early" \
  "if ((cd_stuff == 2'd1) && (rx_rle >= stuff_thr)) begin" \
  "if ((cd_stuff == 2'd1) && (rx_rle >= (stuff_thr - 4'd1))) begin"

echo "------------------------------------------------------------------"
echo "ALL_STUFF_THR_MUTANTS_KILLED"
