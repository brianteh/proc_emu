#!/usr/bin/env bash
# Fetch python3.10-minimal and libpython3.10-stdlib (jammy builds) so the
# KLayout-embedded Python interpreter finds its stdlib, then update the
# klayout launcher to export PYTHONHOME and verify with a real Ruby macro.
set -euo pipefail
cd "$HOME/tools"

fetch_pkg () {  # fetch_pkg <package-name>
  P=$(zcat Packages.all.gz | awk -v p="$1" '$0 == "Package: " p, /^$/ {if ($1 == "Filename:") print $2}' | tail -1)
  if [ -z "$P" ]; then echo "package $1 not found in index"; return 1; fi
  echo "fetching $1 -> $P"
  curl -sS -L -f -A "Mozilla/5.0" -o "$1.deb" "https://archive.ubuntu.com/ubuntu/$P"
  dpkg-deb -x "$1.deb" klayout-deb
}

fetch_pkg python3.10-minimal
fetch_pkg libpython3.10-stdlib

# Refresh the launcher with PYTHONHOME for the embedded interpreter
cat > "$HOME/tools/klayout-bin/klayout" <<'EOF'
#!/usr/bin/env bash
R="$HOME/tools/klayout-deb"
export LD_LIBRARY_PATH="$R/lib/x86_64-linux-gnu:$R/usr/lib/x86_64-linux-gnu:$R/usr/lib/klayout${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PYTHONHOME="$R/usr"
exec "$R/usr/bin/klayout" "$@"
EOF
chmod +x "$HOME/tools/klayout-bin/klayout"

# Prove the interpreters load: run a trivial Ruby macro
cat > /tmp/probe.rb <<'EOF'
puts "RUBY_MACRO_OK"
EOF
"$HOME/tools/klayout-bin/klayout" -b -r /tmp/probe.rb
echo KLAYOUT_MACROS_OK
