#!/usr/bin/env bash
# Canonical env for the deb-extracted KLayout (jammy build with Ruby support).
# Source this (or call the wrapper) to run klayout on Kali without root.
export KLAYOUT_DEB_ROOT="$HOME/tools/klayout-deb"
export LD_LIBRARY_PATH="$KLAYOUT_DEB_ROOT/lib/x86_64-linux-gnu:$KLAYOUT_DEB_ROOT/usr/lib/x86_64-linux-gnu:$KLAYOUT_DEB_ROOT/usr/lib/klayout${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

if [ "$1" = "-v" ] || [ -z "$1" ]; then
  exec "$KLAYOUT_DEB_ROOT/usr/bin/klayout" -v
else
  exec "$KLAYOUT_DEB_ROOT/usr/bin/klayout" "$@"
fi
