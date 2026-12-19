#!/usr/bin/env bash
# capture_mutants.sh — mutation checks for the edge-capture mode.
#
# Each mutant plants one defect in the capture RTL; test_capture MUST go red.
# Same rules as the other mutant scripts: exact replacement verified, failures
# counted from results.xml <failure>/<error> children.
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
    root = ET.parse("verif/top/results.xml").getroot()
except Exception:
    print("ERR")
    raise SystemExit
n = 0
for tc in root.iter("testcase"):
    if tc.find("failure") is not None or tc.find("error") is not None:
        n += 1
print(n)
PY
}

run_capture() {
  local log="$1"
  ( cd verif/top && rm -rf sim_build results.xml && \
    make SIM=icarus COCOTB_TEST_MODULES=test_capture ) > "$log" 2>&1
  fail_count
}

mutate() {
  local name="$1" from="$2" to="$3"
  local log="$LOGDIR/capture_mutant_$(echo "$name" | tr ' ' '_' | tr -cd 'A-Za-z0-9_').log"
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
  fails=$(run_capture "$log")
  cp "$ENGINE.orig" "$ENGINE"
  echo "  failed/errored tests: $fails   (log: $log)"
  if [ "$fails" = "ERR" ]; then
    echo "MUTANT COMPILE/RUN ERROR: $name — no results.xml (not a kill)"
    exit 2
  fi
  if [ "${fails:-0}" -ge 1 ]; then
    echo "MUTANT KILLED: $name"
  else
    echo "MUTANT SURVIVED: $name — CHECK IS DEAD"
    exit 1
  fi
}

# 1. no capture writes at all
mutate "capture write disabled" \
  "if (CAPTURE && cap_armed) begin" \
  "if (1'b0 && CAPTURE && cap_armed) begin"

# 2. full flag never sets
mutate "full flag stuck low" \
  "              if (cap_wptr == 9'd255)
                cap_full <= 1'b1;" \
  "              if (cap_wptr == 9'd255)
                cap_full <= 1'b0;"

# 3. host dump read pointer never advances
mutate "read pointer stuck" \
  "if (cap_rd && (cap_rptr < cap_wptr))
            cap_rptr <= cap_rptr + 9'd1;" \
  "if (cap_rd && (cap_rptr < cap_wptr))
            cap_rptr <= cap_rptr;"

# 4. timestamps frozen
mutate "timestamp frozen" \
  "cap_now <= cap_now + 16'd1;" \
  "cap_now <= cap_now;"

# 5. start guard removed (current RTL also blocks same-cycle arm+start)
mutate "start guard removed" \
  "if (cfg_wdata[0] && !cap_armed && !(cap_arm && !running)) begin" \
  "if (cfg_wdata[0]) begin"

echo "------------------------------------------------------------------"
echo "ALL_CAPTURE_MUTANTS_KILLED"
