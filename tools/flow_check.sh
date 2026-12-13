#!/usr/bin/env bash
# =============================================================================
# flow_check.sh -- is the ASIC flow actually runnable on this machine?
#
# The GDS path has four independent prerequisites and every one of them fails
# late and expensively: the PDK is multi-GB and fetched on first use, the
# LibreLane image is GBs, `tt_tool.py` needs librelane in a venv even when the
# harden itself runs in a container, and the *native* (podman/no-docker) path
# needs the tools on PATH. A missing item is silent until 40 minutes into a
# run, so this checks all four up front and says what is missing.
#
#   bash tools/flow_check.sh          human summary, exit 1 if anything is missing
#   bash tools/flow_check.sh --json   machine-readable, always exit 0
#
# Read-only: nothing here downloads, builds or writes.
# =============================================================================
set -uo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=/dev/null
source "$REPO/env.sh" >/dev/null 2>&1 || true

JSON=0
[ "${1:-}" = "--json" ] && JSON=1

missing=0
rows=()

add() { # add <status> <name> <detail>
  rows+=("$1|$2|$3")
  # OPTIONAL is informational (the native tools a podman run could use);
  # only MISSING blocks the flow, otherwise the default nix shell would
  # always report NOT_READY despite a working dockerized path.
  if [ "$1" = MISSING ]; then missing=1; fi
  return 0
}

# 1. venv with librelane (tt_tool.py imports librelane_utils; the harden
#    container does not, so this is only needed for --create-user-config and
#    the resume path, both of which are step 1 of run_harden.sh).
venv="${PROTOEMU_VENV:-$HOME/ttsetup/venv}"
if [ -f "$venv/bin/python" ]; then
  tag=$( "$venv/bin/python" -c 'import importlib.metadata as m; print(m.version("librelane"))' 2>/dev/null )
  if [ -n "$tag" ]; then
    if [ "$tag" = "${LIBRELANE_TAG}" ]; then
      add OK "venv librelane" "$venv  ($tag)"
    else
      add MISSING "venv librelane" "$venv has $tag, config expects ${LIBRELANE_TAG}"
    fi
  else
    add MISSING "venv librelane" "$venv exists but librelane is not installed"
  fi
else
  add MISSING "venv librelane" "no venv at $venv (nix develop .#flow supplies the tools, not this package)"
fi

# 2. PDK. The flow reads $CIEL_PDK_ROOT (the pinned version dir); the TT tool
#    and precheck read either that or $PDK_ROOT. Both must resolve.
if [ -d "${CIEL_PDK_ROOT}/ihp-sg13cmos5l" ]; then
  d=$(du -sh "${CIEL_PDK_ROOT}/ihp-sg13cmos5l" 2>/dev/null | cut -f1)
  add OK "PDK" "${CIEL_PDK_ROOT}/ihp-sg13cmos5l  ($d)"
else
  add MISSING "PDK" "not at ${CIEL_PDK_ROOT}/ihp-sg13cmos5l (multi-GB, fetched by ciel on first use)"
fi
# The SRAM macro this variant instantiates comes from the same tree; a PDK
# without it makes synthesis fail with a missing .lib, not a clear message.
if [ -d "${CIEL_PDK_ROOT}/ihp-sg13cmos5l" ] && \
   [ -z "$(find "${CIEL_PDK_ROOT}/ihp-sg13cmos5l" -name 'RM_IHPSG13_2P_64x32_c2*.lib' -print -quit 2>/dev/null)" ]; then
  add MISSING "PDK SRAM macro" "no RM_IHPSG13_2P_64x32_c2 .lib under CIEL_PDK_ROOT"
fi

# 3. Container runtime + image. run_harden.sh uses LibreLane's --dockerized
#    path; tools/run_sram_harden.sh can use rootless podman instead.
engine=""
command -v docker >/dev/null 2>&1 && engine=docker
[ -z "$engine" ] && command -v podman >/dev/null 2>&1 && engine=podman
if [ -z "$engine" ]; then
  add MISSING "container runtime" "neither docker nor podman on PATH"
elif ! "$engine" info >/dev/null 2>&1; then
  add MISSING "container runtime" "$engine is installed but not answering (daemon down / no permission)"
else
  img="ghcr.io/librelane/librelane:${LIBRELANE_TAG}"
  if "$engine" image inspect "$img" >/dev/null 2>&1; then
    sz=$("$engine" image inspect "$img" --format '{{.Size}}' 2>/dev/null | awk '{printf "%.1f GB", $1/1e9}')
    add OK "image" "$img  ($sz, $engine)"
  else
    add MISSING "image" "$img not pulled ($engine pull $img)"
  fi
fi

# 4. Native toolchain, only for the no-docker path.
native=""
for t in openroad yosys klayout magic netgen; do
  command -v "$t" >/dev/null 2>&1 || native="$native $t"
done
if [ -z "$native" ]; then
  add OK "native tools" "openroad yosys klayout magic netgen on PATH"
else
  add OPTIONAL "native tools" "missing:$native (fine for the dockerized harden; nix develop .#flow supplies them)"
fi

if [ "$JSON" = 1 ]; then
  printf '{"ok": %s, "checks": [' $([ "$missing" = 0 ] && echo true || echo false)
  first=1
  for r in "${rows[@]}"; do
    IFS='|' read -r st name detail <<<"$r"
    [ $first = 1 ] || printf ','
    first=0
    printf '{"status": "%s", "name": "%s", "detail": "%s"}' \
      "$st" "$(printf '%s' "$name" | sed 's/"/\\"/g')" "$(printf '%s' "$detail" | sed 's/"/\\"/g')"
  done
  printf ']}\n'
  exit 0
fi

echo "=============================================================="
echo " ASIC FLOW CHECK  ($(hostname -s 2>/dev/null || echo host), $(nproc) cores, PDK=${PDK}, tag=${LIBRELANE_TAG})"
echo "=============================================================="
for r in "${rows[@]}"; do
  IFS='|' read -r st name detail <<<"$r"
  printf '  %-9s %-16s %s\n' "$st" "$name" "$detail"
done
echo
if [ "$missing" = 0 ]; then
  echo "FLOW_READY: the harden can run here (expect hours; see docs/TRIAGE.md)"
else
  echo "FLOW_NOT_READY: see docs/SETUP_NIX.md section 6-7 for the bootstrap commands"
fi
exit $([ "$missing" = 0 ] && echo 0 || echo 1)
