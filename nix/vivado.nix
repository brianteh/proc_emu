# SPDX-License-Identifier: Apache-2.0
#
# nix/vivado.nix — run AMD Vivado on NixOS through an FHS environment.
#
# Vivado's launcher and its bundled tools assume a normal FHS layout
# (/lib64/ld-linux-x86-64.so.2, /usr/lib, ...), which NixOS does not provide.
# buildFHSEnv gives it one. Nothing here is packaged: point `vivadoDir` at an
# installation you made yourself with AMD's installer.
#
#   nix-build nix/vivado.nix --argstr vivadoDir "$HOME/Xilinx/Vivado/2024.1" \
#       -o vivado-fhs
#   ./vivado-fhs/bin/vivado -mode batch -source fpga/build.tcl
#   ./vivado-fhs/bin/vivado -mode batch -source fpga/build.tcl -tclargs full
#
# `vivadoDir` defaults to /opt/Xilinx/Vivado/2024.1. The part used by this
# repository (xc7z010clg400-1) is a WebPACK device, so no licence file is
# needed; Vivado ML Standard is the installer to fetch.
#
# If the AMD installer itself refuses to run on NixOS (it is a Qt
# self-extracting binary), the same wrapper can host it: install with
#   ./vivado-fhs/bin/bash -c 'patchelf ...'  # or run the installer under
# an Ubuntu container/VM and copy the installed tree here. Installing on a
# normal distro and copying `~/Xilinx` across is the least surprising route.
{ pkgs ? import <nixpkgs> { }, vivadoDir ? "/opt/Xilinx/Vivado/2024.1" }:

pkgs.buildFHSEnv {
  # The wrapper is $out/bin/<name>: this must be "vivado" for the documented
  # ./result/bin/vivado invocations to exist.
  name = "vivado";

  # The libraries Vivado links against on a stock Ubuntu install.
  targetPkgs =
    pkgs:
    with pkgs;
    [
      zlib
      zstd
      ncurses5
      ncurses
      libuuid
      libX11
      libXext
      libXrender
      libXtst
      libXi
      libXft
      libICE
      libSM
      libpng
      libjpeg
      freetype
      fontconfig
      glib
      gtk2
      gtk3
      cairo
      pango
      atk
      gdk-pixbuf
      xorgproto
      libxml2
      libxcrypt
      openssl
      bash
      coreutils
      procps
      which
      findutils
      gnumake
      stdenv.cc.cc.lib # libstdc++.so.6
    ];

  profile = ''
    export XILINX_VIVADO="${vivadoDir}"
    export XILINX_HLS="${vivadoDir}"
    # Vivado writes its own settings under $HOME; keep them there.
    export PATH="${vivadoDir}/bin:$PATH"
    export LD_LIBRARY_PATH="${vivadoDir}/lib/lnx64.o:$LD_LIBRARY_PATH"
  '';

  # The wrapper's argv is forwarded to runScript, so
  #   ./result/bin/vivado -mode batch -source fpga/build.tcl
  # works unchanged.
  runScript = "${vivadoDir}/bin/vivado";
}
