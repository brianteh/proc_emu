#!/usr/bin/env bash
# crc32_mutants.sh — mutation checks for the CRC-32 / reflected primitive.
#
# Each mutant plants one defect in the CRC-32 RTL; test_crc32 MUST go red.
# Same rules as w2_mutants.sh: exact-string replacement verified, and
# failures counted from results.xml <failure>/<error> children.
#
# Usage (inside WSL):  bash tools/crc32_mutants.sh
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

run_crc32() {
  local log="$1"
  ( cd verif/engine && rm -rf sim_build results.xml && \
    COCOTB_TEST_MODULES=test_crc32 make SIM=icarus ) > "$log" 2>&1
  fail_count
}

mutate() {
  local name="$1" from="$2" to="$3"
  local log="$LOGDIR/crc32_mutant_$(echo "$name" | tr ' ' '_' | tr -cd 'A-Za-z0-9_').log"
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
  fails=$(run_crc32 "$log")
  cp "$ENGINE.orig" "$ENGINE"
  echo "  failed/errored tests: $fails   (log: $log)"
  if [ "${fails:-0}" -ge 1 ]; then
    echo "MUTANT KILLED: $name"
  else
    echo "MUTANT SURVIVED: $name — CHECK IS DEAD"
    exit 1
  fi
}

# 1. reflected mode disabled: CRC-32 uses the left-shifting LFSR
mutate "reflected mode disabled" \
  "wire        crc_reflect = crc_ctrl[8];" \
  "wire        crc_reflect = 1'b0;"

# 2. CRC-32 high polynomial half never loaded
mutate "CRC poly high half dropped" \
  "crc_poly[31:16]  <= cfg_wdata[15:0];" \
  "crc_poly[31:16]  <= 16'd0;"

# 3. width clamp still stops at 16
mutate "width clamp capped at 16" \
  "wire [31:0] crc_mask   = (crc_w >= 6'd32) ? 32'hFFFFFFFF" \
  "wire [31:0] crc_mask   = (crc_w >= 6'd16) ? 32'hFFFFFFFF"

# 4. append bit count off by one: only 31 bits of state shifted out
mutate "append bit count off by one" \
  "bit_cnt_next = consumed_data ? (crc_w - 6'd1)" \
  "bit_cnt_next = consumed_data ? (crc_w - 6'd2)"

# 5. chained CRC append count wraps at width 32 (the F69b defect)
mutate "chained append bit count wraps" \
  "bit_cnt <= crc_w - 6'd1;" \
  "bit_cnt <= {1'b0, crc_w[4:0]} - 6'd1;"

echo "------------------------------------------------------------------"
echo "ALL_CRC32_MUTANTS_KILLED"
