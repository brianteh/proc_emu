#!/usr/bin/env bash
# w3_mutants.sh — mutation checks for the Week-3 datapaths.
#
# Planted defects must turn the relevant suite red:
#   * engine: packet chaining disabled -> the fixed-grid TX test and the
#     no-DPLL RX test must fail;
#   * top: bridge route mis-decoded, MISO/IRQ swapped, HOST_RX_DATA dead.
#
# Same rules as w2_mutants.sh (F22): exact-string replacement verified,
# and failures counted from results.xml <failure>/<error> children.
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$REPO/env.sh" >/dev/null
cd "$HOME/asic/protoemu" || exit 1
bash "$REPO/sync_wsl.sh" >/dev/null

LOGDIR=build/logs
mkdir -p "$LOGDIR"

fail_count() {
  local xml="$1"
  python3 - "$xml" <<'PY'
import sys
import xml.etree.ElementTree as ET
try:
    root = ET.parse(sys.argv[1]).getroot()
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

run_engine_usb() {
  local log="$LOGDIR/w3_mutant_engine.log"
  ( cd verif/engine && rm -rf sim_build results.xml && \
    COCOTB_TEST_MODULES=test_usb make SIM=icarus ) > "$log" 2>&1
  fail_count verif/engine/results.xml
}

run_top() {
  local log="$LOGDIR/w3_mutant_top.log"
  ( cd verif/top && rm -rf sim_build results.xml && \
    COCOTB_TEST_MODULES=test_top make SIM=icarus ) > "$log" 2>&1
  fail_count verif/top/results.xml
}

mutate() {
  local name="$1" file="$2" old="$3" new="$4" runner="$5"
  local backup="$file.w3orig"
  local log="$LOGDIR/w3_mutant_$(echo "$name" | tr ' ' '_' | tr -cd 'A-Za-z0-9_').log"

  echo "------------------------------------------------------------------"
  echo "MUTANT: $name"
  cp "$file" "$backup"
  if ! python3 - "$file" "$old" "$new" <<'PY'
import sys
from pathlib import Path
p, old, new = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
s = p.read_text()
n = s.count(old)
if n == 0:
    sys.exit(f"FATAL: mutation pattern not found: {old!r}")
p.write_text(s.replace(old, new))
print(f"  applied: {old!r} -> {new!r} ({n} site(s))")
PY
  then
    cp "$backup" "$file"
    rm -f "$backup"
    echo "MUTANT NOT APPLIED: $name — aborting"
    exit 1
  fi

  fails=$($runner)
  cp "$backup" "$file"
  rm -f "$backup"
  echo "  failed/errored tests: $fails   (log: $log)"
  if [ "${fails:-0}" -ge 1 ]; then
    echo "MUTANT KILLED: $name"
  else
    echo "MUTANT SURVIVED: $name — CHECK IS DEAD"
    exit 1
  fi
}

# 1. chaining off: the fixed-grid TX and no-DPLL RX tests must fail
mutate "packet chaining disabled" src/pe_engine.v \
  "assign      cd_chain   = codec_cfg[9];" \
  "assign      cd_chain   = 1'b0;" \
  run_engine_usb

# 2. bridge route 1 gated by the wrong enable bit
mutate "bridge route 1 wrong enable" src/pe_top.v \
  "if (br_en[1] && route1[7]) begin" \
  "if (br_en[0] && route1[7]) begin" \
  run_top

# 3. MISO and IRQ swapped on the host pins
mutate "host MISO/IRQ swapped" src/pe_top.v \
  "uo_out_r[0] = host_miso;" \
  "uo_out_r[0] = host_irq;" \
  run_top

# 4. HOST_RX_DATA dead
mutate "HOST_RX_DATA returns zero" src/pe_top.v \
  "{24'd0, hrx_mem[hrx_rd]}" \
  "32'd0" \
  run_top

echo "------------------------------------------------------------------"
echo "ALL_W3_MUTANTS_KILLED"
