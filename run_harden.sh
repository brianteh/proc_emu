#!/usr/bin/env bash
# Local hardening: RTL -> GDS via LibreLane in Docker (matches ttihp27a action).
#
# HARDEN_RESUME=1 resumes an interrupted harden instead of starting over:
# tt_tool.py --harden deletes runs/wokwi before it calls LibreLane, so the
# resume path invokes LibreLane directly with the same arguments and only
# changes the starting step. HARDEN_FROM picks that step (default Magic.DRC,
# the first gate after detailed routing). Completed steps are loaded from
# their state_out.json, so PnR is not repeated.
set -euo pipefail
source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh

# The TT tool needs src/user_config.json, generated from src/config.json +
# info.yaml. It is a WSL-side generated file and is excluded from sync.
./tt/tt_tool.py --pdk "$PDK" --no-docker --create-user-config

if [ "${HARDEN_RESUME:-0}" = "1" ]; then
  from_step="${HARDEN_FROM:-Magic.DRC}"
  if ! ls runs/wokwi/*/state_out.json >/dev/null 2>&1; then
    echo "HARDEN_RESUME=1 but runs/wokwi has no completed step to resume from" >&2
    exit 2
  fi
  # An interrupted step leaves a directory without state_out.json; the flow
  # skips its ordinal and would land the replacement in a new stage number.
  # Drop the incomplete directory so the step keeps its canonical name.
  for d in runs/wokwi/*/; do
    if [ -f "$d/state_in.json" ] && [ ! -f "$d/state_out.json" ]; then
      echo "resume: removing incomplete step $(basename "$d")"
      rm -rf "$d"
    fi
  done
  echo "resume: keeping runs/wokwi, starting at $from_step"
  # LibreLane forwards only the arguments that follow --dockerized to the
  # container (__main__.py: argv = sys.argv[index("--dockerized") + 1:]).
  # --pdk must therefore come after it, or the container run silently falls
  # back to the sky130A default and runs sky130 tools on the IHP layout.
  python -m librelane --pdk-root "$PDK_ROOT" --docker-no-tty --dockerized \
    --pdk-root "$PDK_ROOT" --pdk "$PDK" \
    --run-tag wokwi --force-run-dir runs/wokwi \
    --from "$from_step" src/config_merged.json 2>&1 | tee ~/harden.log | tail -40
  echo HARDEN_DONE
  exit 0
fi

./tt/tt_tool.py --pdk "$PDK" --harden 2>&1 | tee ~/harden.log | tail -40
echo HARDEN_DONE
