# SPDX-License-Identifier: Apache-2.0
#
# Top-level fast loop. The authoritative procedures stay in tools/*.sh and
# verif/*/Makefile — this file only exposes them with short, uniform names so
# a person (or an agent) can iterate without remembering the layout.
#
#   make help                    this list
#   make engine                  assemble + one-engine co-sim (Icarus)
#   make engine SIM=verilator
#   make top                     assemble + whole-chip suite (Icarus)
#   make test                    engine + top, Icarus
#   make one MODULE=test_top TEST=test_uart_tx_from_engine_fifo
#   make one SUITE=verif/engine MODULE=test_engine TEST=test_uart_tx_matches_golden
#   make emu PROG=uart_tx PUSH=A7,53        scripted chip emulation (JSON out)
#   make emu SYS=systems/spi_uart_bridge.sys HOST=5A,A5,00
#   make board                   FPGA self-test build, simulated (no Vivado)
#   make lint                    verilator lint of the RTL (fast, no sim)
#   make synth                   yosys elaboration + generic area
#   make synth PDK=1             same, mapped to IHP cells (real area)
#   make mutants                 the planted-defect suites
#   make smoke                   two tests, ~1 min: is the loop alive at all?
#   make results                 suite verdicts from results.xml (JSON: --json)
#   make w3                      the full Week-3 build (both sims, mutants, synth)
#   make verify                  Week-1/2 one-command re-verification
#   make wave CASE=uart_tx      (WAVE_GUI=0 by default under nix)
#   make flow-check             can the ASIC flow run here? (PDK/image/venv)
#   make clean
#
# Everything runs in-tree; no ~/asic/protoemu copy is needed.

REPO := $(CURDIR)
SIM ?= icarus
SUITE ?= verif/top
MODULE ?= test_top
TEST ?=
BP ?= 16
CYCLES ?=

# Programs the suites load. run_rtl_test.sh assembles every .asm; the
# targeted targets only need the ones under test, so they stay quick.
PROGRAMS := $(notdir $(basename $(wildcard programs/*.asm)))

.DEFAULT_GOAL := help
.PHONY: help asm engine top test one smoke emu board lint synth mutants w3 \
        verify wave rtl-test results fmt clean check-tools flow-check

help:
	@sed -n '/^#   /p' $(MAKEFILE_LIST) | sed 's/^#   /  /'

check-tools:
	@command -v iverilog >/dev/null || { \
	  echo "iverilog missing: run 'nix develop' (or source env.sh) first" >&2; exit 2; }
	@python3 -c 'import cocotb' 2>/dev/null || { \
	  echo "python cocotb missing: run 'nix develop' (or source env.sh) first" >&2; exit 2; }
	@sh -c 'm=$$(cocotb-config --makefiles 2>/dev/null) || { \
	    echo "cocotb-config missing: run inside the dev shell" >&2; exit 2; }; \
	  grep -q COCOTB_TEST_MODULES "$$m/Makefile.inc" || { \
	    echo "cocotb 1.x makefiles: this tree uses COCOTB_TEST_MODULES / COCOTB_TEST_FILTER (cocotb 2.x, pinned 2.1.0). Under 1.x those are ignored and every test runs." >&2; exit 2; }'

# Assemble every program once. Idempotent and cheap (~1 s for 22 programs).
asm: check-tools
	@mkdir -p build
	@set -e; for p in $(PROGRAMS); do \
	  python3 tools/asm.py programs/$$p.asm -o build/$$p >/dev/null; done
	@echo "asm: $(words $(PROGRAMS)) programs -> build/"
	@python3 tools/asm_selftest.py
	@python3 tools/linecode_selftest.py

engine: asm
	@cd verif/engine && bash ../../tools/with_lock.sh verif-engine $(MAKE) -B SIM=$(SIM)

top: asm
	@cd verif/top && bash ../../tools/with_lock.sh verif-top $(MAKE) -B SIM=$(SIM)

# Protocol coverage: every wire-protocol test, without the system-level ones.
# The list is DISCOVERED, so a new verif/top/test_<protocol>.py is included by
# existing: the system suites (host SPI, translation, the cpu port) and the
# `make emu` bench are excluded by name.
PROTOCOL_MODULES := $(shell ls verif/top/test_*.py 2>/dev/null \
  | sed 's|.*/||;s|\.py$$||' \
  | grep -v -E '^(test_emu|test_top|test_translate|test_cpu_port)$$' \
  | paste -sd, -)

protocols: asm
	@echo "protocols: $(PROTOCOL_MODULES)"
	@cd verif/top && bash ../../tools/with_lock.sh verif-top $(MAKE) -B SIM=$(SIM) \
	  COCOTB_TEST_MODULES=$(PROTOCOL_MODULES)

test: engine top

# The fastest useful signal that the whole loop works: assemble, one engine
# test (RTL vs golden) and one chip-top test (host SPI). Two compiles, ~1 min.
smoke: asm
	@cd verif/engine && bash ../../tools/with_lock.sh verif-engine $(MAKE) -B SIM=$(SIM) \
	  COCOTB_TEST_MODULES=test_engine COCOTB_TEST_FILTER=test_uart_tx_matches_golden
	@cd verif/top && bash ../../tools/with_lock.sh verif-top $(MAKE) -B SIM=$(SIM) \
	  COCOTB_TEST_MODULES=test_top COCOTB_TEST_FILTER=test_top_id_and_registers
	@python3 tools/results.py --strict

# Suite verdicts from cocotb's own JUnit XML. Never greps logs.
results:
	@python3 tools/results.py $(if $(JSON),--json,)$(if $(STRICT), --strict,)

# One test, one module. The build is still -B (cocotb re-verilates the
# design in ~20 s), but only the named test runs.
one: asm
	@test -n "$(TEST)" || { echo "usage: make one MODULE=<module> TEST=<name> [SUITE=verif/engine]" >&2; exit 2; }
	@cd $(SUITE) && bash ../../tools/with_lock.sh $(subst /,-,$(SUITE)) $(MAKE) -B SIM=$(SIM) \
	  COCOTB_TEST_MODULES=$(MODULE) COCOTB_TEST_FILTER=$(TEST)

# Re-run an already-built test without re-elaborating the design: cocotb's
# build is dependency-tracked, and only -B/`rm -rf sim_build` force a rebuild.
# Use this while editing a test file; use `make one` when the RTL changed.
retest:
	@test -n "$(TEST)" || { echo "usage: make retest MODULE=<module> TEST=<name> [SUITE=verif/engine]" >&2; exit 2; }
	@cd $(SUITE) && bash ../../tools/with_lock.sh $(subst /,-,$(SUITE)) $(MAKE) SIM=$(SIM) \
	  COCOTB_TEST_MODULES=$(MODULE) COCOTB_TEST_FILTER=$(TEST)

# Chip emulation: load a system (or one program) into the whole chip, drive
# the host SPI, run N cycles, report the pins as JSON. Not a proof - a bench.
# The EMU_* variables must reach make, so they are env assignments on the make
# process itself (an assignment list in front of `cd` would only apply to cd).
emu: asm
	@set -e; if [ -n "$(SYS)" ]; then \
	  python3 tools/sysgen.py "$(SYS)" -o "build/$$(basename "$(SYS)" .sys)"; fi
	@cd verif/top && env \
	 EMU_SYS="$(if $(SYS),$(abspath build/$(basename $(notdir $(SYS))).sys.json))" \
	 EMU_PROG="$(PROG)" EMU_ENG="$(ENG)" EMU_BP="$(BP)" \
	 EMU_HOST="$(HOST)" EMU_PUSH="$(PUSH)" EMU_DRIVE="$(DRIVE)" \
	 EMU_CYCLES="$(CYCLES)" EMU_LOOPBACK="$(LOOPBACK)" \
	 EMU_EXT_IN="$(EXT_IN)" EMU_EXT_UIO="$(EXT_UIO)" \
	 EMU_EXPECT_FRAMES="$(EXPECT_FRAMES)" \
	 EMU_OUT="$(if $(OUT),$(abspath $(OUT)))" \
	 bash ../../tools/with_lock.sh verif-top $(MAKE) -B SIM=$(SIM) \
	   COCOTB_TEST_MODULES=test_emu COCOTB_TEST_FILTER=test_chip_emulation

# FPGA board bench, simulated: the 3-pin Z7-Lite self-test build (ID,
# IN_MAP and BIT_PERIOD round-trips) under iverilog. This is what LED2
# proves on real hardware, without needing Vivado.
board: check-tools
	bash tools/board_selftest.sh $(ARGS)

lint: check-tools
	verilator --lint-only --timing -Wno-fatal -Wall \
	  -DPE_SRAM_BEHAV -Isrc \
	  src/project.v src/pe_top.v src/pe_engine.v src/pe_sram_64x32.v \
	  src/pe_sync.v src/spi_slave.v --top-module tt_um_protoemu

# Generic yosys elaboration and cell count. The pinned-corner probe (IHP
# slow liberty) is tools/w1_build.sh --synth and needs the PDK.
# `make synth` is the cheap elaboration check (generic cells). `make synth PDK=1`
# maps to the real IHP standard-cell library instead, which is what the harden's
# first step does and the only local stand-in for it: the SRAM macro stays
# behavioural (PE_SRAM_BEHAV), so this is a cell-area estimate, not a netlist.
synth: check-tools
	@mkdir -p build
	@. ./env.sh >/dev/null 2>&1; \
	 LIB="$${CIEL_PDK_ROOT}/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_slow_1p08V_125C.lib"; \
	 if [ -n "$(PDK)" ]; then \
	   [ -f "$$LIB" ] || { echo "SYNTH: PDK=1 but no liberty at $$LIB"; echo "       (make flow-check says whether the PDK is fetched)"; exit 1; }; \
	   yosys -p "read_verilog -DPE_SRAM_BEHAV src/pe_engine.v src/pe_sram_64x32.v \
	     src/pe_sync.v src/spi_slave.v src/pe_top.v src/project.v; \
	     synth -top tt_um_protoemu -flatten; dfflibmap -liberty $$LIB; \
	     abc -liberty $$LIB; stat -liberty $$LIB" \
	     > build/synth.log 2>&1 || { \
	     echo "SYNTH FAILED — last lines:"; tail -30 build/synth.log; exit 1; }; \
	   echo "SYNTH OK (IHP sg13cmos5l slow_1p08V_125C cells; SRAM behavioural):"; \
	   grep -E "Chip area|sequential elements" build/synth.log | tail -2; \
	 else \
	   yosys -p "read_verilog -DPE_SRAM_BEHAV src/pe_engine.v src/pe_sram_64x32.v \
	     src/pe_sync.v src/spi_slave.v src/pe_top.v src/project.v; \
	     synth -top tt_um_protoemu -flatten; stat" \
	     > build/synth.log 2>&1 || { \
	     echo "SYNTH FAILED — last lines:"; tail -30 build/synth.log; exit 1; }; \
	   echo "SYNTH OK (generic cells, no PDK — pass PDK=1 for cell areas):"; \
	   grep -E "^[[:space:]]+[0-9]+ cells|Number of cells" build/synth.log | tail -1 || true; \
	 fi
	@echo "  full log: build/synth.log"

mutants: asm
	bash tools/w2_mutants.sh
	bash tools/w3_mutants.sh

w3: asm
	bash tools/w3_build.sh $(if $(NO_SYNTH),--no-synth,) $(if $(NO_MUTANTS),--no-mutants,)

verify: asm
	bash tools/verify_w1w2.sh $(if $(NO_SYNTH),--no-synth,) $(if $(NO_MUTANTS),--no-mutants,)

# The four prerequisites of the GDS path fail late and expensively (a missing
# PDK surfaces 40 minutes into a run), so check all of them up front.
flow-check:
	@bash tools/flow_check.sh $(if $(JSON),--json)

rtl-test:
	bash run_rtl_test.sh

wave: asm
	WAVE_GUI=$(or $(WAVE_GUI),0) bash tools/wave.sh $(CASE) $(if $(filter 0,$(or $(WAVE_GUI),0)),--no-gui,)

# verible is advisory: the RTL predates it, so this reports, never fails.
fmt: check-tools
	@verible-verilog-lint src/*.v 2>&1 | tail -30 || true

clean:
	rm -rf build verif/engine/sim_build verif/engine/results.xml \
	  verif/engine/tb_engine.fst verif/top/sim_build verif/top/results.xml \
	  verif/top/tb_top.fst test/sim_build test/results.xml
	@echo "clean: build/ and all sim_build/ removed"
