#!/usr/bin/env bash
# wave.sh — capture one co-simulation as an FST and open it in GTKWave.
#
# Every test in verif/engine already runs the RTL against the Python golden
# model cycle by cycle; this script keeps the waveform of a single test so
# the same behaviour can be inspected by eye. It can capture from either
# simulator (Icarus or Verilator) with identical stimulus, which lets you
# put the two FSTs side by side.
#
# Usage (inside WSL):
#   bash tools/wave.sh uart_tx                # capture + open in GTKWave
#   bash tools/wave.sh uart_tx --no-gui       # capture only
#   bash tools/wave.sh all --no-gui           # capture all seven cases
#   bash tools/wave.sh usb_rx_good --sim verilator
#   bash tools/wave.sh --list                 # show the cases
#
# Outputs:
#   <repo>/build/waves/<case>.<sim>.fst                (WSL: the checkout env.sh resolves)
#   <repo>/build/waves/<case>.<sim>.fst               (Windows, if repo on /mnt/d)
#
# The matching GTKWave save files live in verif/engine/waves/ and group the
# signals to look at for each protocol.
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$REPO/env.sh" >/dev/null

SIM=icarus
GUI=1
WANTED=()

usage() {
  sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --sim)      SIM="${2:-}"; shift 2 ;;
    --no-gui)   GUI=0; shift ;;
    --list)     usage; exit 0 ;;
    -h|--help)  usage; exit 0 ;;
    -*)         echo "unknown option: $1" >&2; exit 2 ;;
    *)          WANTED+=("$1"); shift ;;
  esac
done

[ ${#WANTED[@]} -gt 0 ] || { usage; exit 2; }
case "$SIM" in icarus|verilator) ;; *) echo "SIM must be icarus or verilator" >&2; exit 2 ;; esac

# case -> program | cocotb module | test filter | save file | what to look for
spec_for() {
  case "$1" in
    uart_tx)        echo "uart_tx|test_engine|test_uart_tx_matches_golden|uart_tx.gtkw|start bit low, 8 data bits LSB-first, stop high; frames A7 53 00 (BP=16)" ;;
    uart_rx)        echo "uart_rx|test_engine|test_uart_rx_matches_golden|uart_rx.gtkw|each start edge, isr[7:0] byte; frames 3C C3 5A (BP=16)" ;;
    spi)            echo "spi_master|test_engine|test_spi_master_matches_golden|spi.gtkw|CS low, 8 SCLK pulses/byte, MOSI A5/5A out, MISO C3/3C in (BP=6)" ;;
    i2c)            echo "i2c_master|test_engine|test_i2c_master_matches_golden|i2c.gtkw|START, A0+ACK, write 77, repeated START, A1, read 5A, STOP, stretch (BP=24)" ;;
    usb_tx)         echo "usb_tx|test_usb|test_usb_tx_matches_golden|usb_tx.gtkw|NRZI transitions, stuffed 0 after six 1s, CRC append ends 0x56AC (BP=8)" ;;
    usb_rx_good)    echo "usb_rx|test_usb|test_usb_rx_good_packet|usb_rx_good.gtkw|edge_seen per transition, 40-bit isr, crc=0x3F9D, crc_ok_q, re-arm (BP=8)" ;;
    usb_rx_corrupt) echo "usb_rx|test_usb|test_usb_rx_corrupt_packet|usb_rx_corrupt.gtkw|same receive, crc!=0x3F9D, crc_ok_q=0, sticky_crcerr, halt (BP=8)" ;;
    *)              return 1 ;;
  esac
}

is_case() { spec_for "$1" >/dev/null 2>&1; }

if [ "${WANTED[0]}" = "all" ]; then
  WANTED=(uart_tx uart_rx spi i2c usb_tx usb_rx_good usb_rx_corrupt)
fi
for c in "${WANTED[@]}"; do
  is_case "$c" || { echo "unknown case: $c (try --list)" >&2; exit 2; }
done

# ------------------------------------------------------------------ prepare
# env.sh exports PROTOEMU_REPO (the directory holding env.sh) unless one was
# inherited; PROTOEMU_REPO wins, else the root computed above. No hard-coded
# absolute path (AGENTS.md section 6): a root that does not exist is a NAMED
# failure, not a blind `cd` into nothing.
ROOT=${PROTOEMU_REPO:-$REPO}
if [ ! -d "$ROOT" ]; then
  echo "$(basename "$0"): repo root not found: $ROOT" >&2
  echo "  set PROTOEMU_REPO to the checkout to capture from, or unset it to use $REPO" >&2
  exit 1
fi
export PROTOEMU_REPO=$ROOT
cd "$ROOT" || exit 1
bash "$REPO/sync_wsl.sh" >/dev/null || exit 1
mkdir -p build/waves

capture() {
  local case_name="$1"
  local spec prog module filter gtkw note
  spec=$(spec_for "$case_name") || return 1
  IFS='|' read -r prog module filter gtkw note <<< "$spec"

  echo ""
  echo "=================================================================="
  echo " $case_name   ($prog.asm, $SIM)"
  echo " $note"
  echo "=================================================================="

  python3 tools/asm.py "programs/$prog.asm" -o "build/$prog" >/dev/null || return 1

  (
    cd verif/engine || exit 1
    # Icarus: leave WAVES UNSET — WAVES=0 makes cocotb add -none, which
    # suppresses the tb's own $dumpvars. Verilator: WAVES=1 adds
    # --trace-fst so $dumpvars becomes an FST.
    local make_args=(SIM="$SIM" COCOTB_TEST_MODULES="$module"
                     COCOTB_TEST_FILTER="$filter")
    [ "$SIM" = verilator ] && make_args+=(WAVES=1)
    bash "$REPO/tools/with_lock.sh" verif-engine \
      sh -c "rm -rf sim_build results.xml tb_engine.fst && make -B ${make_args[*]}"
  ) > "build/waves/$case_name.$SIM.log" 2>&1
  local rc=$?

  grep -E 'TESTS=|PASS=|FAIL=' "build/waves/$case_name.$SIM.log" | tail -3
  if [ $rc -ne 0 ]; then
    echo "!! co-simulation failed — see build/waves/$case_name.$SIM.log" >&2
    return 1
  fi

  local src="verif/engine/tb_engine.fst"
  local dst="$PROTOEMU_REPO/build/waves/$case_name.$SIM.fst"
  if [ ! -s "$src" ]; then
    echo "!! no waveform produced at $src" >&2
    return 1
  fi
  cp "$src" "$dst"
  echo "  waveform: $dst  ($(stat -c %s "$dst") bytes)"

  # make it reachable from Windows GTKWave when the repo lives on /mnt/d
  if [[ "$REPO" == /mnt/d/* ]]; then
    local win_dir="$REPO/build/waves"
    mkdir -p "$win_dir"
    cp "$dst" "$win_dir/"
    echo "  Windows:  $(wslpath -w "$win_dir/$case_name.$SIM.fst")"
  fi

  if [ "$GUI" -eq 1 ]; then
    if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
      gtkwave -a "$REPO/verif/engine/waves/$gtkw" "$dst" >/dev/null 2>&1 &
      echo "  GTKWave launched with $gtkw"
    else
      echo "  no DISPLAY: open the FST above in GTKWave manually"
      echo "  save file: $REPO/verif/engine/waves/$gtkw"
    fi
  fi
}

FAILED=0
for c in "${WANTED[@]}"; do
  capture "$c" || FAILED=1
done

echo ""
if [ "$FAILED" -eq 0 ]; then
  echo "WAVE_CAPTURE_OK ($((${#WANTED[@]})) case(s))"
else
  echo "WAVE_CAPTURE_FAILED"
fi
exit "$FAILED"
