# cocotb unit bench for one pe_engine + pe_sync, co-simulated against the
# Python golden model. Run from verif/engine after tools/w1_build.sh has
# assembled the programs into build/.

SIM ?= icarus
FST ?= -fst
TOPLEVEL_LANG ?= verilog

SRC_DIR = $(CURDIR)/../../src
VERILOG_SOURCES = $(SRC_DIR)/pe_engine.v $(SRC_DIR)/pe_sram_64x32.v \
                  $(SRC_DIR)/pe_sync.v $(CURDIR)/tb_engine.v
COMPILE_ARGS += -DPE_SRAM_BEHAV

SIM_BUILD ?= sim_build
# SIM_BUILD isolates the compile; by itself it must not leave the verdict
# shared too. Two lanes that set only SIM_BUILD would still race on
# results.xml, which is exactly what the lock protects. The default dir keeps
# the canonical name every driver reads; every other dir gets its own. An
# explicit COCOTB_RESULTS_FILE (w3_mutants' lane) still wins.
COCOTB_RESULTS_FILE ?= $(if $(filter sim_build,$(SIM_BUILD)),results.xml,results_$(notdir $(SIM_BUILD)).xml)
TOPLEVEL = tb_engine
# Discovered, not listed: a new test_*.py is collected automatically. A
# hard-coded list silently never runs a test an agent just added. cocotb wants
# one comma-separated string.
COCOTB_TEST_MODULES := $(shell ls $(CURDIR)/test_*.py 2>/dev/null | \
  sed 's|.*/||;s|\.py$$||' | paste -sd, -)

export PYTHONPATH := $(CURDIR)/../../tools$(if $(PYTHONPATH),:$(PYTHONPATH))

# Verilator: needs --timing for the tb clock generator; set BEFORE the
# include so cocotb's own COMPILE_ARGS (+ --prefix Vtop etc.) append to it.
# It must APPEND, not `:=`: -DPE_SRAM_BEHAV above selects the behavioural
# program store, and `:=` dropped it, so Verilator tried to elaborate the
# PDK macro that only the flow provides (RM_IHPSG13_2P_64x32_c2).
# WAVES=1 enables FST tracing so tb_engine.v's $dumpvars becomes a file
# (Verilator ignores $dumpvar without a trace flag — see the 2b log).
ifeq ($(SIM),verilator)
COMPILE_ARGS += --timing -Wno-fatal
ifeq ($(WAVES),1)
COMPILE_ARGS += --trace-fst
endif
endif

include $(shell cocotb-config --makefiles)/Makefile.sim
