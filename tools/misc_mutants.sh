#!/usr/bin/env bash
# misc_mutants.sh — mutation checks for LOAD_CNT / DEC_JNZ / FLAG_SYNC.
# These opcodes had no program/test use before test_misc.py; each mutant must
# turn that probe red.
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
    COCOTB_TEST_MODULES=test_misc make SIM=icarus ) > "$log" 2>&1
  fail_count
}

mutate() {
  local name="$1" from="$2" to="$3"
  local log="$LOGDIR/misc_mutant_$(echo "$name" | tr ' ' '_' | tr -cd 'A-Za-z0-9_').log"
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

# 1. DEC_JNZ branches on the wrong count (never leaves the loop normally)
mutate "DEC_JNZ branch inverted" \
  "pc       <= (loop_cnt != 8'd1) ? f_target : (pc + 8'd1);" \
  "pc       <= (loop_cnt == 8'd1) ? f_target : (pc + 8'd1);"

# 2. FLAG_SYNC set does nothing (wait-set never completes)
mutate "FLAG_SYNC set dropped" \
  "2'b00: begin flags[f_imm[2:0]] <= 1'b1;" \
  "2'b00: begin flags[f_imm[2:0]] <= 1'b0;"

# 3. LOAD_CNT ignores its immediate (loop count wrong)
mutate "LOAD_CNT immediate dropped" \
  "loop_cnt <= f_imm;" \
  "loop_cnt <= 8'd0;"

echo "------------------------------------------------------------------"
echo "ALL_MISC_MUTANTS_KILLED"
