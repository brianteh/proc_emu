#!/usr/bin/env bash
# w3_mutants.sh — mutation checks for the Week-3 datapaths.
#
# Planted defects must turn the relevant suite red:
#   * engine: packet chaining disabled -> the fixed-grid TX test and the
#     no-DPLL RX test must fail;
#   * top: bridge route mis-decoded, MISO/IRQ swapped, HOST_RX_DATA dead;
#   * SPI phasing: CODEC_CFG[10] (CPOL) or [11] (CPHA) ignored, so the
#     auto-clock path silently reverts to mode 0 and every non-mode-0 case
#     of test_spi_modes plus the engine co-sim test_codec_cpol must fail.
#     Those two mutants run BOTH suites on purpose: the peer BFM and the
#     cycle-exact model must each independently catch a lost phasing bit.
#   * the protocol microcode added in the same batch: the CAN receiver's
#     DPLL re-anchor, the CAN transmitter's ACK-slot sample, the JTAG IR
#     decode and the BYPASS capture level, MDIO's turnaround release, and
#     the 1-Wire read sample instant, the MIDI receiver's stop check, the
#     IR NEC leader-mark lower bound, the WS2812 byte-boundary cell and the
#     I2S one-bit-delay cell. The last three are the *historical* defects:
#     each re-plants the bug test_ir_nec / test_ws2812 / test_i2s was written
#     to catch, which is why they are the most valuable mutants here.
#     Each is a program-file mutant, which
#     is legitimate here: the file is backed up per mutation and the trap
#     below also snapshots programs/, so an interrupt cannot leave a
#     half-written .asm behind. A program mutant is assembled into
#     build/<stem>.bin before its suite runs and the pristine image is
#     rebuilt afterwards (AGENTS §3b, §3d) -- a suite reads the image, not
#     the source.
#
# Same rules as w2_mutants.sh (F22): exact-string replacement verified,
# and failures counted from results.xml <failure>/<error> children.
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$REPO/env.sh" >/dev/null

# env.sh sets PROTOEMU_REPO from its own location; an inherited value wins,
# else the root computed above is used. No hard-coded absolute path
# (AGENTS.md section 6): a root that does not exist is a named failure.
ROOT=${PROTOEMU_REPO:-$REPO}
if [ ! -d "$ROOT" ]; then
  echo "$(basename "$0"): repo root not found: $ROOT" >&2
  echo "  set PROTOEMU_REPO to the checkout to mutate, or unset it to use $REPO" >&2
  exit 1
fi
export PROTOEMU_REPO=$ROOT
cd "$ROOT" || exit 1
bash "$REPO/sync_wsl.sh" >/dev/null

LOGDIR=build/logs
mkdir -p "$LOGDIR"
# Absolute from here on: the runners copy results.xml from inside a shell that
# has already cd'd into verif/ (a relative path would land nowhere).
LOGDIR=$(cd "$LOGDIR" && pwd)
# The baseline's failing-test set for the protocol suites; filled in below.
BASE_FAILING=""

# This script replaces files in src/ and in programs/ in place. w2_mutants
# restored from a trap; this one historically did not, so an interrupt left
# mutated RTL behind. Snapshot both trees (the basenames are disjoint: *.v
# vs *.asm) and restore on any exit.
SNAPSHOT=$(mktemp -d)
cp src/*.v "$SNAPSHOT"/ 2>/dev/null
cp programs/*.asm "$SNAPSHOT"/ 2>/dev/null
restore_all() {
  cp "$SNAPSHOT"/*.v src/ 2>/dev/null
  cp "$SNAPSHOT"/*.asm programs/ 2>/dev/null
  rm -f src/*.w3orig src/*.orig programs/*.w3orig
}
trap restore_all EXIT INT TERM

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
  local snap="$LOGDIR/w3_mutant_engine.results.xml"
  rm -f "$snap"
  ( cd verif/engine && bash "$REPO/tools/with_lock.sh" verif-engine \
      sh -c "rm -rf sim_build results.xml && make SIM=icarus COCOTB_TEST_MODULES=test_usb; cp results.xml '$snap' 2>/dev/null" ) \
    > "$log" 2>&1
  fail_count "$snap"
}

run_spi_modes() {
  local log="$LOGDIR/w3_mutant_spi_modes.log"
  local n_top n_eng
  # results.xml is copied inside the lock: the suite runs are serialized, the
  # reads were not, and the next run deletes the file (AGENTS §3.2).
  ( cd verif/top && bash "$REPO/tools/with_lock.sh" verif-top \
      sh -c "rm -rf sim_build results.xml && make SIM=icarus COCOTB_TEST_MODULES=test_spi_modes; cp results.xml '$LOGDIR/w3_mutant_spi_modes.results.xml' 2>/dev/null" ) \
    > "$log" 2>&1
  n_top=$(fail_count "$LOGDIR/w3_mutant_spi_modes.results.xml")
  ( cd verif/engine && bash "$REPO/tools/with_lock.sh" verif-engine \
      sh -c "rm -rf sim_build results.xml && make SIM=icarus COCOTB_TEST_MODULES=test_codec_cpol; cp results.xml '$LOGDIR/w3_mutant_cpol.results.xml' 2>/dev/null" ) \
    >> "$log" 2>&1
  n_eng=$(fail_count "$LOGDIR/w3_mutant_cpol.results.xml")
  echo $(( ${n_top:-99} + ${n_eng:-99} ))
}

run_top() {
  local log="$LOGDIR/w3_mutant_top.log"
  local snap="$LOGDIR/w3_mutant_top.results.xml"
  rm -f "$snap"
  ( cd verif/top && bash "$REPO/tools/with_lock.sh" verif-top \
      sh -c "rm -rf sim_build results.xml && make SIM=icarus COCOTB_TEST_MODULES=test_top; cp results.xml '$snap' 2>/dev/null" ) \
    > "$log" 2>&1
  fail_count "$snap"
}

# Generic runner for one or more chip-level cocotb modules: $1 is the
# COCOTB_TEST_MODULES list, $2 a short label for the log/verdict files.
# The timeout sits INSIDE with_lock, as the locked command, so waiting for a
# busy suite is not charged to the run under test; a timeout that does fire
# is reported as MUTANT ERROR (124 -> 99), never as a kill. The first failing
# test name is written next to the log for the report. A module that refuses
# the mutant at import time (a module-level assert -> cocotb writes no
# results.xml) is counted as one failure of that module and named `<mod>::IMPORT`.
#
# $3 (optional) is the simulator, `icarus` by default. $4 (optional) is a
# lane name: with a lane this run gets a private SIM_BUILD and results file
# (AGENTS §3.2, the escape hatch for a tree several agents share) and takes
# NO shared lock, so a module whose cost is the compile does not wait behind
# a full suite in the other lane. A lane run never deletes the shared
# sim_build/results.xml, and because the RTL is not touched between two
# mutants the lane build is reused after the first compile. The timeout still
# bounds the whole run (MUTANT_TIMEOUT, default 1800 s) and still reports
# 124 -> 99: a timeout is MUTANT ERROR, never a kill.
run_module() {   # $1 = comma-separated cocotb modules for verif/top
  local sim="${3:-icarus}"
  local lane="${4:-}"
  local log="$LOGDIR/w3_mutant_$2.log"
  local first="$LOGDIR/w3_mutant_$2.failing"
  local snap="$LOGDIR/w3_mutant_$2.results.xml"
  local rc
  rm -f "$first" "$snap"
  if [ -n "$lane" ]; then
    local build="$REPO/verif/top/sim_build/$lane"
    local vres="results_$lane.xml"
    ( cd verif/top && \
        timeout "${MUTANT_TIMEOUT:-1800}" \
        sh -c "rm -f '$vres' && make SIM=$sim SIM_BUILD='$build' COCOTB_RESULTS_FILE='$vres' COCOTB_TEST_MODULES=$1; rc=\$?; cp '$vres' '$snap' 2>/dev/null; exit \$rc" ) \
      > "$log" 2>&1
  else
    # The results.xml is copied inside the lock: two suites share one
    # results.xml and the next run deletes it (AGENTS §3.2), so the verdict
    # and the test names have to be captured while the lock is still held.
    ( cd verif/top && bash "$REPO/tools/with_lock.sh" verif-top \
        timeout "${MUTANT_TIMEOUT:-1800}" \
        sh -c "rm -rf sim_build results.xml && make SIM=$sim COCOTB_TEST_MODULES=$1; rc=\$?; cp results.xml '$snap' 2>/dev/null; exit \$rc" ) \
      > "$log" 2>&1
  fi
  rc=$?
  if [ "$rc" -eq 124 ]; then
    echo "TIMEOUT after ${MUTANT_TIMEOUT:-1800}s" >> "$log"
    echo 99
    return
  fi
  failing_tests "$snap" > "$first"
  if [ ! -e "$snap" ] && [ ! -s "$first" ]; then
    # A suite can refuse a mutant before discovery finishes: test_can asserts
    # at module level that both programs carry the documented CODEC_CFG, and
    # a module-level assert means cocotb never writes results.xml at all. That
    # is the suite rejecting the mutant (its own guard, in its own file), not
    # a broken environment, so report it as one failure and name it.
    local imp
    imp=$(grep -o 'verif/top/test_[a-z0-9_]*\.py"' "$log" | tail -1 \
          | tr -d '"' | sed 's|.*/||; s|\.py$||')
    if [ -n "$imp" ] && grep -q 'AssertionError' "$log"; then
      printf '%s::IMPORT (module-level assert, no results.xml)\n' "$imp" > "$first"
      echo 1
      return
    fi
  fi
  fail_count "$snap"
}

failing_tests() {   # $1 = results.xml; every failing test, "module::test"
  local xml="$1"
  python3 - "$xml" <<'PY'
import sys
import xml.etree.ElementTree as ET
try:
    root = ET.parse(sys.argv[1]).getroot()
except Exception:
    raise SystemExit
for tc in root.iter("testcase"):
    if tc.find("failure") is not None or tc.find("error") is not None:
        print(f"{tc.get('classname') or '?'}::{tc.get('name') or '?'}")
PY
}

mutate() {
  local name="$1" file="$2" old="$3" new="$4" runner="$5"
  local backup="$file.w3orig"
  local stem=""
  local label="${6:-$(echo "$name" | tr ' ' '_' | tr -cd 'A-Za-z0-9_')}"
  local log="$LOGDIR/w3_mutant_$label.log"

  echo "------------------------------------------------------------------"
  echo "MUTANT: $name"
  case "$file" in programs/*.asm) stem="$(basename "${file%.asm}")" ;; esac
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

  # A program mutant has to reach the assembled image the suites load
  # (AGENTS §3b): build/<stem>.bin and .cfg.json, never the .asm itself.
  if [ -n "$stem" ]; then
    if ! python3 tools/asm.py "$file" -o "build/$stem" >/dev/null 2>&1; then
      cp "$backup" "$file"
      rm -f "$backup"
      echo "MUTANT NOT APPLIED: $name — the mutated program does not assemble"
      exit 1
    fi
  fi

  fails=$($runner)
  cp "$backup" "$file"
  rm -f "$backup"
  # ... and restore the pristine image too, or the next mutant of the same
  # program is judged against a stale mutant image.
  if [ -n "$stem" ]; then
    python3 tools/asm.py "$file" -o "build/$stem" >/dev/null 2>&1 || \
      echo "  WARN: could not rebuild build/$stem after the restore"
  fi
  echo "  failed/errored tests: $fails   (log: $log)"
  local fx="$LOGDIR/w3_mutant_$label.failing"
  local newn=""
  if [ -e "$fx" ]; then
    if [ -s "$fx" ]; then
      echo "  first failing test:  $(head -1 "$fx")"
    fi
    # A module mutant is judged on what it ADDED. The protocol suites are
    # live (other lanes are still landing tests in them), so "one test failed"
    # alone would call a dead check killed by somebody else's red test.
    newn=$(comm -23 <(sort -u "$fx") <(cat "$BASE_FAILING" 2>/dev/null | sort -u) \
           | grep -c . )
    echo "  new failures vs baseline: $newn"
    comm -23 <(sort -u "$fx") <(cat "$BASE_FAILING" 2>/dev/null | sort -u) \
      | sed 's/^/    /'
  fi
  if [ "${fails:-99}" -eq 99 ]; then
    echo "MUTANT ERROR: $name — no results.xml (build or environment failure)"
    exit 1
  elif [ -n "$newn" ] && [ "$newn" -eq 0 ]; then
    echo "MUTANT NOT KILLED BY A LIVE CHECK: $name — every failing test was"
    echo "  already failing in the baseline, so nothing new bit"
    exit 1
  elif [ "${fails:-0}" -ge 1 ]; then
    echo "MUTANT KILLED: $name"
  else
    echo "MUTANT SURVIVED: $name — CHECK IS DEAD"
    exit 1
  fi
}

# Baseline: the unmutated suites must be green first, or every mutant below
# is "killed" by a broken environment rather than by the check under test.
# The program mutants run last, so assemble the sources they touch first: a
# suite loads build/<stem>.bin, and a stale image makes their kill meaningless.
echo "=== baseline: unmutated suites must be green ==="
for p in can_rx can_tx jtag_tap mdio_master onewire_master midi_rx midi_tx; do
  python3 tools/asm.py "programs/$p.asm" -o "build/$p" >/dev/null 2>&1 || {
    echo "BASELINE ASM FAILED: programs/$p.asm — aborting"
    exit 1
  }
done
base_e=$(run_engine_usb); base_t=$(run_top)
base_p=$(run_module test_can,test_jtag,test_mdio,test_onewire,test_midi proto)
if [ "${base_e:-99}" -ne 0 ] || [ "${base_t:-99}" -ne 0 ]; then
  echo "BASELINE NOT GREEN (engine=$base_e top=$base_t) — aborting"
  exit 1
fi
echo "baseline: engine 0, top 0 failed tests"

# The protocol suites are live files in this tree, so the proto baseline may
# legitimately carry failures that are not this script's business. Record
# them instead of aborting, and judge each protocol mutant on the failures it
# ADDS to that set: a mutant that reproduces someone else's red test is
# reported as NOT KILLED BY A LIVE CHECK, never as killed.
BASE_FAILING="$LOGDIR/w3_baseline_proto.failing"
cp "$LOGDIR/w3_mutant_proto.failing" "$BASE_FAILING" 2>/dev/null
if [ "${base_p:-99}" -eq 99 ]; then
  echo "BASELINE ERROR (proto) — aborting"
  exit 1
elif [ "$base_p" -ne 0 ]; then
  echo "WARNING: proto baseline is NOT green ($base_p failing test(s), not this"
  echo "  script's to fix; every mutant below is judged on NEW failures only):"
  sed 's/^/    /' "$BASE_FAILING"
else
  echo "baseline: proto (can/jtag/mdio/onewire) 0 failed tests"
fi

# 1. chaining off: the fixed-grid TX and no-DPLL RX tests must fail
mutate "packet chaining disabled" src/pe_engine.v \
  "cd_chain   = codec_cfg[9];" \
  "cd_chain   = 1'b0;" \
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

# 5. CPOL ignored: SCK always idles low, so modes 2 and 3 must fail
mutate "CPOL ignored" src/pe_engine.v \
  "wire        cd_cpol    = codec_cfg[10];" \
  "wire        cd_cpol    = 1'b0;" \
  run_spi_modes

# 6. CPHA ignored: sample and change land on mode-0 edges, so modes 1 and 3 fail
mutate "CPHA ignored" src/pe_engine.v \
  "wire        cd_cpha    = codec_cfg[11];" \
  "wire        cd_cpha    = 1'b0;" \
  run_spi_modes

# 7. mode-0 edge hard-wired: the trailing half of S_SHIFT drives the
#    wrong level for CPOL=1, so modes 2 and 3 must fail on the wire
mutate "CPOL edge level hard-wired" src/pe_engine.v \
  "drv_clk_lvl <= ~sck_idle;" \
  "drv_clk_lvl <= sck_idle;" \
  run_spi_modes

# 8. CPHA launch compensation dropped: under CPHA=1 the first bit is
#    launched a bit early, so the sample grid slips by one half bit
mutate "CPHA launch compensation dropped" src/pe_engine.v \
  "ac_cnt - (cd_cpha ? 6'd0 : 6'd1)" \
  "ac_cnt - 6'd1" \
  run_spi_modes

# ---- protocol microcode mutants (program files; see the header) ----

# 9. CAN receiver loses its DPLL re-anchor. With CODEC_CFG[5]=0 the receiver
#    never rebases on the observed edge, so its 16th sample lands 3 cycles
#    early every bit, re-reads bit 15 and turns DLC[2] into 1: the well-formed
#    frame is destuffed into the wrong layout and rejected (RX count stays 0).
mutate "CAN RX DPLL re-anchor lost" programs/can_rx.asm \
  ".codec     0x0038         ; [5]=DPLL, [4]=MSB first, [3:2]=2 CAN destuffing" \
  ".codec     0x0018         ; MUTANT: [5]=0, the receiver never re-anchors" \
  "run_module test_can can_rx" can_rx

# 10. CAN transmitter samples NACK instead of ACK: the ACK slot's WAIT_COND
#     window waits for DATA_IN_1 (a RECESSIVE line) instead of DATA_IN_0
#     (dominant), so an acknowledged frame times out into NAK and a frame
#     nobody acknowledges "succeeds".
mutate "CAN TX samples NACK for ACK" programs/can_tx.asm \
  "WAIT_COND NAK, 1, DATA_IN_0, [DATA=HIGH]          ; centre..end: window" \
  "WAIT_COND NAK, 1, DATA_IN_1, [DATA=HIGH]          ; MUTANT: NAK on recessive" \
  "run_module test_can can_tx" can_tx

# 11. JTAG IR bit 0 compared against the wrong level: IR=0x1 (the only non-
#     BYPASS code) now routes to BYPASS, so the decode table and the IDCODE
#     read after an IR update both break.
mutate "JTAG IR decode inverted" programs/jtag_tap.asm \
  "BR_BIT    SHBY0, 0x24            ; isr[4] = IR0 = 0 -> BYPASS" \
  "BR_BIT    SHBY0, 0x64            ; MUTANT: IR0 == 1 -> BYPASS" \
  "run_module test_jtag jtag_ir" jtag_ir

# 12. JTAG BYPASS drives the captured 0 instead of releasing: the shift-DR
#     capture must put the DR's one bit (0) on TDO, and driving high inverts
#     the first shifted-out bit and the by-one-clock delay around it.
mutate "JTAG BYPASS drives instead of releasing" programs/jtag_tap.asm \
  "NOP_DLY   SHBY_H, 0, ALWAYS, [DATA=LOW]    ; ... and the TDI=0 path" \
  "NOP_DLY   SHBY_H, 0, ALWAYS, [DATA=HIGH]   ; MUTANT: BYPASS captures 1" \
  "run_module test_jtag jtag_bypass" jtag_bypass

# 13. MDIO never releases for the turnaround: the SET_PINS that drops the
#     drive before TA0 is deleted (replaced by a NOP_DLY of the same one-word
#     length, so the program still fits), MDIO stays driven and the PHY has
#     no window to take the bus over.
mutate "MDIO never releases for turnaround" programs/mdio_master.asm \
  "        ; with MDC low, so the PHY's take-over lands inside the bit cell.
        SET_PINS  ., 0x0B               ; imm per slot = {oe,level}: DATA high (release), CLK low" \
  "        ; with MDC low, so the PHY's take-over lands inside the bit cell.
        ; MUTANT: the turnaround release was deleted; MDIO stays driven.
        NOP_DLY   ., 0                  ; imm per slot = {oe,level}: no release" \
  "run_module test_mdio mdio" mdio

# 14. 1-Wire: the read sample is moved off the slot. The timed instruction
#     that sets the sample instant becomes NOP_DLY IMM 200, i.e. ~55 us after
#     the falling edge instead of 10.0 us (the 15 us ceiling the test enforces
#     is 4x below that). A slave that releases its 0 bit at 7 us must break
#     every byte when the master samples where the program documents it; a
#     master sampling after the release reads 1 for every 0.
mutate "1-Wire read sample moved off the slot" programs/onewire_master.asm \
  "NOP_DLY   ., 29, TIMER_EXPIRED  ; +7.7 us -> sample at 10.0 us" \
  "NOP_DLY   ., 200, TIMER_EXPIRED ; MUTANT: sample ~55 us after the fall" \
  "run_module test_onewire onewire" onewire

echo "------------------------------------------------------------------"

# 15. MIDI receiver's stop check inverted: the framing-error branch now
#     fires when the stop slot is HIGH instead of when it is LOW. Every good
#     frame is refused (its bytes never reach the FIFO) and a frame with a
#     missing stop would be pushed as a byte. test_midi is the only module
#     that reads the MIDI receive path, and it is in the proto baseline, so
#     the run is judged on failures this mutant ADDS -- a green test_midi
#     here means the stop check is untested.
mutate "MIDI RX stop check inverted" programs/midi_rx.asm \
  "        NOP_DLY   FRERR, 0, DATA_IN_0   ; stop must be high, else frame error" \
  "        NOP_DLY   FRERR, 0, DATA_IN_1   ; MUTANT: framing error on a HIGH stop" \
  "run_module test_midi midi" midi

# ---- the three protocol modules that had no mutant (WS2812 / IR NEC / I2S) ----
# Run discipline for these three: each mutates ONE module, runs ONLY that
# module on Verilator, and uses a private lane (run_module's $3/$4): no
# shared results.xml, no shared lock, no baseline. The three share ONE lane
# on purpose -- the RTL is identical for all of them, so the Verilator build
# is compiled once and the next two mutants reuse it. The cost is the compile
# and test_ir_nec alone (~394 s under Verilator); a full-suite baseline would
# buy nothing the failing test names do not already prove.

# 16. WS2812: the byte-boundary LOW wait back to its PRE-FIX value. The last
#     wire bit of a byte targets BYTE (POP_TX) instead of the next bit's
#     BR_BIT, so its cell is 3 cycles short of the interior ones: 41 / 17
#     keep every cell at 72 rise-to-rise (23+41 = 47+17 = 64, and the POP_TX
#     dispatch supplies the missing 3). Planting 44 -- the value the program
#     carried before the fix, which measured 75 cycles -- makes the cell that
#     straddles a byte boundary 75 cycles whenever the byte's last wire bit
#     is a 0. That is exactly what verif/top/test_ws2812.py asserts away ("the
#     rise-to-rise distance of every bit cell in the frame is exactly 72"),
#     and every frame that module sends carries at least one byte whose last
#     wire bit is a 0 (0x12 / 0x34 / 0x56, 0x00, 0xAA), so the mutant cannot
#     slip through on a frame of LSB-1 bytes only. Only the 0-symbol constant
#     is moved: one edit, one defect, and the 1-symbol boundary constant 17
#     stays correct.
mutate "WS2812 byte-boundary cell back to 44" programs/ws2812_tx.asm \
  "        NOP_DLY   BYTE, 41, ALWAYS, [DATA=LOW]   ; LOW 48 cyc (2 units, -3 for POP_TX)" \
  "        NOP_DLY   BYTE, 44, ALWAYS, [DATA=LOW]   ; MUTANT: 75-cycle boundary cell" \
  "run_module test_ws2812 ws2812 verilator w3_protocols" ws2812

# 17. IR NEC: the leader-MARK lower bound back to a data-bit-length value.
#     The receiver's leader test is one two-phase bound: 18 units of 421.5 us
#     is the lower bound (7.588 ms) and the fixed +7 in the second phase is
#     the upper one (25 units = 10.54 ms). Lowering 18 to 10 accepts a mark
#     of 4.215 ms, so the 4.5 ms pulse of the refusal case is taken as a
#     leader and the 32 slots behind it are decoded and pushed as a frame.
#     The companion 7 -> 15 keeps the upper bound at 25 units, so this mutant
#     changes exactly ONE class of frame -- a short leader -- and nothing
#     else; without the compensation the 9 ms leader of every good frame
#     would also fall past the (shrunken) upper bound and the kill would be
#     a receiver that rejects everything rather than one that misses a bound.
#     test_ir_nec's only exercised leader case is test_rx_rejects_wrong_leader
#     (a 4.5 ms mark: push nothing, raise no IRQ, resync on a good frame), and
#     this is the defect that case was written for. The upper mark bound and
#     BOTH leader-space bounds (LSP 8 / LSD 5, i.e. 3.37..5.48 ms) are
#     computed by the program but no case drives them -- docs/IR_NEC.md and
#     docs/LIMITATIONS.md record the cut (each extra case is ~0.5 s of
#     simulated NEC time) -- so they are deliberately NOT mutated here: a
#     mutant nothing exercises would be a fake kill. Note this is the MARK
#     bound; the space-length classification that decides a bit (the 843 us
#     SW2 threshold) is not mutated because one unit is 421.5 us and a
#     valid space sits 281/844 us either side of that decision point, so a
#     one-unit shift cannot change a bit and a larger one would be a new
#     format, not a regression.
mutate "IR NEC short leader mark accepted" programs/ir_nec_rx.asm \
  "LMARK:  LOAD_CNT  ., 18                         ; 18 x 421.5 us = 7.588 ms
LMA:    WAIT_COND LMA2, 3, DATA_IN_1            ; line HIGH inside this window
        NOP_DLY   SYNC, 0, ALWAYS               ;   -> mark shorter than a leader
LMA2:   DEC_JNZ   LMA, 0, ALWAYS
        LOAD_CNT  ., 7                          ; + 7 x 421.5 = 10.54 ms" \
  "LMARK:  LOAD_CNT  ., 10                         ; MUTANT: 10 x 421.5 us = 4.215 ms
LMA:    WAIT_COND LMA2, 3, DATA_IN_1            ; line HIGH inside this window
        NOP_DLY   SYNC, 0, ALWAYS               ;   -> mark shorter than a leader
LMA2:   DEC_JNZ   LMA, 0, ALWAYS
        LOAD_CNT  ., 15                         ; + 15 x 421.5 = 10.54 ms (upper bound kept)" \
  "run_module test_ir_nec ir_nec verilator w3_protocols" ir_nec

# 18. I2S: the one-bit delay cell back to a half-bit-period value. docs/I2S.md
#     and the program make IMM = BIT_PERIOD-1 load bearing: NOP_DLY IMM waits
#     IMM+1 *cycles*, not bit periods, so at BIT_PERIOD=32 the delay must be
#     31 (32 cycles = one BCLK period). At 16 the WS-to-MSB delay is 17 cycles
#     = 0.53 bit periods, every channel window loses 15 cycles, and the BCLK
#     gap across a WS edge changes from 73 to 58. test_i2s checks both
#     halves: the assembled image (four delay cells, each IMM == BP-1, the
#     structural case test_delay_cell_is_one_bit_period) and the wire (a
#     1065-cycle window and a 73-cycle inter-channel gap, decoded by a peer
#     that knows only I2S). The 31 -> 16 replacement hits all four cells
#     (left/right, data path and silence path); the helper reports the site
#     count, and a count other than 4 means the correction stopped being one
#     constant and this mutant needs revisiting.
mutate "I2S one-bit delay cell shortened" programs/i2s_tx.asm \
  "NOP_DLY   ., 31, ALWAYS" \
  "NOP_DLY   ., 16, ALWAYS" \
  "run_module test_i2s i2s verilator w3_protocols" i2s

# Byte-identical to the starting tree, regardless of git state.
for f in src/*.v programs/*.asm; do
  cmp -s "$f" "$SNAPSHOT/$(basename "$f")" || {
    echo "NOT RESTORED: $f — copying the baseline back"
    cp "$SNAPSHOT/$(basename "$f")" "$f"
  }
done
rm -rf "$SNAPSHOT"
echo "--- files this script mutates, and their git view:"
md5sum src/*.v programs/can_rx.asm programs/can_tx.asm programs/jtag_tap.asm \
  programs/mdio_master.asm programs/onewire_master.asm programs/midi_rx.asm \
  programs/ws2812_tx.asm programs/ir_nec_rx.asm programs/i2s_tx.asm
git diff --stat -- src/ programs/
echo "ALL_W3_MUTANTS_KILLED"
