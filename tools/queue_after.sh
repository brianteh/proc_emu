#!/usr/bin/env bash
# Launch the next harden as soon as the current one is gone.
#
# usage: queue_after.sh <wait_container> <new_run_tag> [max_hours]
# Waits for both the container and any launcher process of <wait_container> to
# disappear, then starts `tools/run_sram_harden.sh <new_run_tag>` detached with
# the usual podman path.  Nothing else is touched.
set -uo pipefail
WAIT_FOR=${1:?usage: queue_after.sh <wait_container> <new_run_tag> [max_hours]}
NEW=${2:?usage: queue_after.sh <wait_container> <new_run_tag> [max_hours]}
MAXH=${3:-6}
REPO=/mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template
DEADLINE=$(( $(date +%s) + MAXH * 3600 ))

say() { echo "$(date -u +%H:%M:%S) $*"; }

say "queued: start '$NEW' when '$WAIT_FOR' has exited (deadline ${MAXH}h)"
while :; do
  busy=0
  podman ps --format '{{.Names}}' 2>/dev/null | grep -qx "$WAIT_FOR" && busy=1
  pgrep -f "run_sram_harden.sh $WAIT_FOR" >/dev/null 2>&1 && busy=1
  if [ "$busy" -eq 0 ]; then
    say "'$WAIT_FOR' is gone; starting '$NEW'"
    break
  fi
  if [ "$(date +%s)" -ge "$DEADLINE" ]; then
    say "deadline reached while '$WAIT_FOR' still runs; not starting"
    exit 3
  fi
  sleep 60
done

cd "$REPO" || exit 1
setsid nohup env ENGINE=podman bash tools/run_sram_harden.sh "$NEW" \
  > "$HOME/$NEW.launcher.log" 2>&1 &
sleep 45
say "launcher started; container state:"
podman ps --format '{{.Names}} {{.Status}}' 2>/dev/null | grep -e "$NEW" || echo "  (not up yet)"
say "log: $HOME/$NEW.podman.log"
