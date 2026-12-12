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

  # tt_tool writes these two side files after LibreLane and the precheck
  # packaging needs them; a resumed run has to reproduce them itself.
  python - <<'PY'
import json, os, subprocess, sys
sys.path.insert(0, "tt")
from tech import tech_map
from librelane_utils import write_pdk_json

run_dir = "runs/wokwi"
resolved = json.load(open(os.path.join(run_dir, "resolved.json")))
write_pdk_json(tech_map[resolved["PDK"]], resolved, os.path.join(run_dir, "pdk.json"))

def git(*args):
    try:
        return subprocess.check_output(["git", *args], text=True).strip()
    except Exception:
        return ""

os.makedirs(os.path.join(run_dir, "final"), exist_ok=True)
with open(os.path.join(run_dir, "final", "commit_id.json"), "w") as f:
    json.dump({
        "app": "Tiny Tapeout",
        "repo": git("config", "--get", "remote.origin.url"),
        "commit": git("rev-parse", "HEAD"),
        "workflow_url": "",
    }, f, indent=2)
    f.write("\n")
print("resume: wrote pdk.json and final/commit_id.json")
PY

  echo HARDEN_DONE
  exit 0
fi

./tt/tt_tool.py --pdk "$PDK" --harden 2>&1 | tee ~/harden.log | tail -40
echo HARDEN_DONE
