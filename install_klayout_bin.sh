#!/usr/bin/env bash
# Install a klayout launcher into ~/tools/klayout-bin so `klayout` resolves to
# the deb-extracted build (with Ruby interpreter for .drc decks).
set -euo pipefail
mkdir -p "$HOME/tools/klayout-bin"

cat > "$HOME/tools/klayout-bin/klayout" <<'EOF'
#!/usr/bin/env bash
R="$HOME/tools/klayout-deb"
export LD_LIBRARY_PATH="$R/lib/x86_64-linux-gnu:$R/usr/lib/x86_64-linux-gnu:$R/usr/lib/klayout${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$R/usr/bin/klayout" "$@"
EOF
chmod +x "$HOME/tools/klayout-bin/klayout"

"$HOME/tools/klayout-bin/klayout" -v
echo KLAYOUT_BIN_OK
