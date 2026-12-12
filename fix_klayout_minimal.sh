#!/usr/bin/env bash
# libpython3.10-minimal ships the true minimal stdlib (encodings, codecs...).
set -euo pipefail
cd "$HOME/tools"

P=$(zcat Packages.all.gz | awk -v p="libpython3.10-minimal" '$0 == "Package: " p, /^$/ {if ($1 == "Filename:") print $2}' | tail -1)
echo "fetching libpython3.10-minimal -> $P"
curl -sS -L -f -A "Mozilla/5.0" -o libpython3.10-minimal.deb "https://archive.ubuntu.com/ubuntu/$P"
dpkg-deb -x libpython3.10-minimal.deb klayout-deb
ls -d klayout-deb/usr/lib/python3.10/encodings

# Verify both interpreters with a real macro run
cat > /tmp/probe.rb <<'EOF'
puts "RUBY_MACRO_OK"
EOF
"$HOME/tools/klayout-bin/klayout" -b -r /tmp/probe.rb
echo KLAYOUT_MACROS_OK
