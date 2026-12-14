#!/usr/bin/env bash
# Run detailed_route directly on a run's global-routing database.
#
# Why: LibreLane's DRT step exposes only -droute_end_iter, -drc_report_iter_step
# and -or_seed.  The router's own pin-access surface (-via_in_pin_bottom_layer,
# -via_in_pin_top_layer, -via_access_layer, -min_access_points, -disable_via_gen,
# -repair_pdn_vias, detailed_route_debug) is not reachable from its config.  All
# of it exists in the image's OpenROAD 26Q4 -- this runs it, unchanged input,
# unchanged routing layers, only the argument set differs.
#
# usage: tools/or_probe.sh <run_dir> <end_iter> [extra detailed_route args...]
#   e.g. tools/or_probe.sh runs/sram_g8 1
#        tools/or_probe.sh runs/sram_g8 4 "-via_in_pin_bottom_layer Metal2 -via_in_pin_top_layer Metal3 -min_access_points 2"
#
# Output goes to <run_dir>/probe-<stamp>/: the log, the DRC report per pass and,
# on request (PROBE_ODB=1), the routed database.  Nothing in the run is touched.
set -euo pipefail
RUN=${1:?usage: or_probe.sh <run_dir> <end_iter> [extra args]}
END=${2:-1}
shift 2 || true
EXTRA=${*:-}
IMG=ghcr.io/librelane/librelane:3.1.0.dev8
STAMP=$(date +%Y%m%d-%H%M%S)
OUT="$RUN/probe-$STAMP"
ODB=$(ls -t "$RUN"/*openroad-globalrouting/*.odb 2>/dev/null | head -1)
[ -z "$ODB" ] && { echo "no global-routing ODB under $RUN"; exit 1; }
mkdir -p "$OUT"
HERE=$(cd "$(dirname "$0")" && pwd)
cp "$HERE/or_probe.tcl" "$OUT/or_probe.tcl"
echo "ODB:   $ODB"
echo "OUT:   $OUT"
echo "EXTRA: ${EXTRA:-<none>}"
export PODMAN_IGNORE_CGROUPSV1_WARNING=1
podman run --rm --userns=keep-id -v "$HOME:$HOME" \
  -v "$(dirname "$RUN"):$(dirname "$RUN")" \
  -e ODB="$ODB" \
  -e DRC_OUT="$OUT/probe.drc" \
  -e END_ITER="$END" \
  -e EXTRA="$EXTRA" \
  -e RT_MIN_LAYER=Metal2 -e RT_MAX_LAYER=Metal4 \
  -e SCRIPTS_DIR=/nix/store/ni2qafajx9cb0qcqlrxyvp84850ymj5i-python3-3.13.13-env/lib/python3.13/site-packages/librelane/scripts \
  -e OUT_ODB="${PROBE_ODB:+$OUT/probe.odb}" \
  "$IMG" openroad -no_splash -exit "$OUT/or_probe.tcl" 2>&1 | tee "$OUT/probe.log" | tail -25
echo "=== violations left in $OUT/probe.drc* ==="
grep -c 'violation type' "$OUT"/probe.drc* 2>/dev/null | tail -5 || echo "(no drc report)"
