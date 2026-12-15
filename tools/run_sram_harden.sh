#!/usr/bin/env bash
# SRAM program-store variant: RTL -> GDS.
#
#   tools/run_sram_harden.sh [run-tag] [resume-from-step]
#
# ENGINE=docker (default) runs LibreLane's --dockerized wrapper; ENGINE=podman
# runs the same image directly, with no Docker Desktop VM in the path.  Podman
# exists because the Docker Desktop Linux VM died seven times mid-flow
# (error waiting for container: unexpected EOF) with memory, disk and API
# polling all ruled out; containers then run on the WSL2 kernel itself.
#
# Layout (2026-12-13): the tightly stacked macros that measured the best
# global route on this design (GRT 64.2 %), rather than the spread layouts,
# which measured worse (66.5 % / 67.9 %).
#
# The gate (tools/drt_watchdog.sh) stops the flow only when the violation
# count has STOPPED FALLING over a lookback window -- a fixed pass number is
# the wrong test, because this design read 16,197 -> 15,177 -> 5,507 and was
# still converging.
#
# WHICH STEP TO RESUME FROM: one that CHANGES THE NETLIST invalidates the
# global-route guides, and resuming straight into DetailedRouting then dies
# with [DRT-0218] Guide is not connected to design.  Antenna diode insertion
# is such a step, so after a crash in or after RepairAntennas resume from
# OpenROAD.GlobalRouting.
set -uo pipefail
RUN=${1:-sram_g8}
FROM=${2:-}
ENGINE=${ENGINE:-docker}
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

export PDK_ROOT="$HOME/ttsetup/pdk"
export PDK=ihp-sg13cmos5l
source "$HOME/ttsetup/venv/bin/activate"
cd "$HOME/asic/protoemu" || exit 1

bash "$REPO/sync_wsl.sh"
./tt/tt_tool.py --pdk "$PDK" --no-docker --create-user-config

# tt_tool writes user_config.json (and config_merged.json) with the tech
# default RT_MAX_LAYER=Metal4 and user_config overrides src/config.json.
# Let an explicit RT_MAX_LAYER in src/config.json win so TopMetal1 routing
# can be enabled from config.
python3 - <<'PY'
import json, os
if os.path.exists("src/config.json") and os.path.exists("src/config_merged.json"):
    c = json.load(open("src/config.json"))
    if "RT_MAX_LAYER" in c:
        v = c["RT_MAX_LAYER"]
        u = json.load(open("src/user_config.json"))
        u["RT_MAX_LAYER"] = v
        json.dump(u, open("src/user_config.json", "w"), indent=2)
        m = json.load(open("src/config_merged.json"))
        m["RT_MAX_LAYER"] = v
        json.dump(m, open("src/config_merged.json", "w"), indent=2)
        print(f"config override: RT_MAX_LAYER = {v}")
PY

mkdir -p "runs/$RUN"
LOG="$HOME/$RUN.$ENGINE.log"
ARGS=()
if [ -n "$FROM" ]; then
  for d in runs/$RUN/[0-9][0-9]-*/; do
    if [ -f "$d/state_in.json" ] && [ ! -f "$d/state_out.json" ]; then
      echo "resume: dropping incomplete step $d"
      rm -rf "$d"
    fi
  done
  ARGS+=(--from "$FROM")
fi

# The trend gate is OPT-IN (GATE=1).  By default the flow is left alone to run
# all DRT_OPT_ITERS passes: the count can rise for a pass or two while DRT rips
# up and re-routes, and stopping on that throws away hours.
if [ "${GATE:-0}" = "1" ]; then
  ENGINE="$ENGINE" nohup bash tools/drt_watchdog.sh "runs/$RUN" "$LOG" \
    > "$HOME/$RUN.watchdog.log" 2>&1 &
else
  echo "gate: disabled (set GATE=1 to arm the trend gate)" \
    >> "$HOME/$RUN.watchdog.log"
fi

IMG=ghcr.io/librelane/librelane:3.1.0.dev8
if [ "$ENGINE" = "podman" ]; then
  export PODMAN_IGNORE_CGROUPSV1_WARNING=1
  # DETACHED on purpose: a previous run reached pass 17 and then died with
  # EXIT=137 (SIGKILL) when the shell that launched it went away.  A detached
  # container is owned by conmon, not by this script, so the flow survives the
  # launcher; the script only *waits* on it.
  podman rm -f "$RUN" > /dev/null 2>&1 || true
  podman run -d --name "$RUN" --userns=keep-id \
    -v "$HOME:$HOME" \
    -e PDK_ROOT="$PDK_ROOT" \
    -w "$PWD" --network host --security-opt seccomp=unconfined \
    "$IMG" \
    python3 -m librelane --pdk-root "$PDK_ROOT" --pdk "$PDK" \
      --run-tag "$RUN" --force-run-dir "runs/$RUN" "${ARGS[@]}" \
      src/config_merged.json > /dev/null
  # A reader, not the owner: if this dies the container keeps running.
  setsid nohup podman logs -f "$RUN" > "$LOG" 2>&1 &
  RC=$(podman wait "$RUN" 2>/dev/null | tail -1)
  echo "EXIT=${RC:-unknown}" >> "$LOG"
  podman rm -f "$RUN" > /dev/null 2>&1 || true
else
  python -m librelane --pdk-root "$PDK_ROOT" --docker-no-tty --dockerized \
    --pdk-root "$PDK_ROOT" --pdk "$PDK" \
    --run-tag "$RUN" --force-run-dir "runs/$RUN" "${ARGS[@]}" \
    src/config_merged.json > "$LOG" 2>&1
fi
echo "EXIT=$?" >> "$LOG"
