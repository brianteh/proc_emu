{
  description = "proc_emu — microcoded protocol emulator (Tiny Tapeout IHP CMOS5L): RTL co-sim, FPGA bench, LibreLane flow";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f (import nixpkgs { inherit system; }));

      # The suites are pinned to cocotb 2.1.0 (test/requirements.txt). nixpkgs
      # carries that version today; `make check-tools` refuses to run under
      # anything but cocotb 2.x, so a `nix flake update` that moves it fails
      # loudly instead of silently running every test with the wrong flag names.
      simPython =
        pkgs:
        pkgs.python3.withPackages (ps: with ps; [
          cocotb
          pytest
        ]);

      simTools =
        pkgs:
        with pkgs;
        [
          iverilog
          verilator
          yosys
          gtkwave # also provides fst2vcd
          surfer # fast waveform viewer (better than GTKWave for long traces)
          sigrok-cli # external UART/SPI/I2C decode of dumps
          rsync # sync_wsl.sh, when a Windows mirror is configured
          util-linux # flock: serialize suite runs (tools/with_lock.sh)
          verible
          gnumake
          gcc
          ccache
          bash
          coreutils
          git
          which
          jq
          ripgrep
          less
          findutils
          diffutils
        ];

      flowTools =
        pkgs:
        with pkgs;
        [
          klayout # GDS/DRC viewer: the nix package replaces the ~10 fix_klayout_*.sh scripts
          openroad
          magic-vlsi
          netgen
          uv # for the pinned LibreLane venv (pip path)
          python3Packages.pip
          python3Packages.virtualenv
          docker-client
          rsync
          gnugrep
          gawk
        ];

      banner = cocotbVersion: ''
        echo "—— proc_emu dev shell ————————————————————————————————"
        echo "  repo      $PROTOEMU_REPO"
        echo "  cocotb    ${cocotbVersion}   python $(python3 -V 2>&1 | cut -d' ' -f2)"
        echo "  sim       iverilog $(iverilog -V 2>/dev/null | head -1 | awk '{print $4}')   verilator $(verilator --version | awk '{print $2}')   yosys $(yosys -V | awk '{print $2}')"
        echo "  loops     make help          # every fast target"
        echo "            make engine        # one-engine co-sim, Icarus"
        echo "            make engine SIM=verilator"
        echo "            make top           # whole chip emulated (host SPI + 3 engines + bridge)"
        echo "            make one MODULE=test_top TEST=test_uart_tx_from_engine_fifo"
        echo "            make emu PROG=uart_tx ...   # scripted chip emulation"
        echo "  flow      nix develop .#flow    # + klayout/openroad/magic/netgen/uv"
        echo "———————————————————————————————————————————————————————"
      '';

      commonShellHook = pkgs: ''
        export PROTOEMU_REPO="''${PROTOEMU_REPO:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
        export PROTOEMU_NIX=1
        # env.sh skips ~/ttsetup/venv; nix supplies cocotb itself.
        export PROTOEMU_SKIP_VENV=1
        export PYTHONDONTWRITEBYTECODE=1
        # Verilator's generated makefile honours OBJCACHE: a re-run of the
        # same design (test edits, no RTL change) reuses the cached objects
        # instead of spending ~20 s in g++.
        export OBJCACHE=ccache
        ${banner pkgs.python3Packages.cocotb.version}
      '';
    in
    {
      devShells = forAll (
        pkgs:
        let
          py = simPython pkgs;
        in
        {
          default = pkgs.mkShell {
            packages = [ py ] ++ simTools pkgs;
            shellHook = commonShellHook pkgs;
          };

          # Everything in `default` plus the ASIC flow side (GDS/DRC tools and
          # the pip/uv path LibreLane needs). Kept separate: Qt + OpenROAD are
          # not needed for the RTL loop and are slow to evaluate.
          flow = pkgs.mkShell {
            packages = [ py ] ++ simTools pkgs ++ flowTools pkgs;
            shellHook = commonShellHook pkgs;
          };
        }
      );

      apps = forAll (
        pkgs:
        let
          py = simPython pkgs;
          runtime = [ py ] ++ simTools pkgs;
          # `nix run` must mutate the caller's checkout (build/, sim_build/),
          # never the read-only store copy of `self`, so the script is found
          # from the working directory instead.
          repoRun =
            script: ''
              repo=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
              exec bash "$repo/${script}" "$@"'';
          mkApp =
            name: text:
            let
              drv = pkgs.writeShellApplication {
                inherit name text;
                runtimeInputs = runtime;
              };
            in
            {
              type = "app";
              program = "${drv}/bin/${name}";
            };
        in
        {
          verify = mkApp "verify" (repoRun "tools/verify_w1w2.sh");
          verify-w3 = mkApp "verify-w3" (repoRun "tools/w3_build.sh");
          rtl-test = mkApp "rtl-test" (repoRun "run_rtl_test.sh");
          board-selftest = mkApp "board-selftest" (repoRun "tools/board_selftest.sh");
        }
      );

      formatter = forAll (pkgs: pkgs.nixfmt-rfc-style);
    };
}
