# cocotb bench for the chip top (tt_um_protoemu -> pe_top + three engines).
# RTL: make SIM=icarus / SIM=verilator
# GL : PDK_ROOT=<ciel version dir> make -B GATES=yes SIM=icarus
#      after copying runs/wokwi/final/nl/tt_um_protoemu.nl.v here.

SIM ?= icarus
FST ?= -fst
TOPLEVEL_LANG ?= verilog
GATES ?= no
# SDF_ANNOTATE=yes: post-layout timing simulation. run_pls_test.sh writes
# sdf_annotate.vh (the $sdf_annotate call for one corner); the cell models
# carry specify blocks, so iverilog needs -gspecify to honour them.
SDF_ANNOTATE ?= no

SRC_DIR = $(CURDIR)/../../src
TB = $(CURDIR)/tb_top.v

# One default, applied once. Chained `SIM_BUILD ?=` was a no-op after the
# first: the RTL branch defines it, so GATES=yes SDF_ANNOTATE=yes kept the
# GL dir and an SDF run silently reused a non-SDF $(SIM_BUILD)/sim.vvp
# (cocotb's icarus target does not depend on COMPILE_ARGS).
SIM_BUILD_DFLT := sim_build/rtl
ifeq ($(GATES),yes)
SIM_BUILD_DFLT := sim_build/gl
COMPILE_ARGS += -DGL_TEST
ifeq ($(SDF_ANNOTATE),yes)
SIM_BUILD_DFLT := sim_build/pls
COMPILE_ARGS += -DSDF_ANNOTATE -gspecify
endif
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES = $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
VERILOG_SOURCES += $(CURDIR)/gate_level_netlist.v
else
VERILOG_SOURCES = $(SRC_DIR)/pe_engine.v $(SRC_DIR)/pe_sram_64x32.v \
                  $(SRC_DIR)/pe_sync.v \
                  $(SRC_DIR)/spi_slave.v $(SRC_DIR)/pe_top.v \
                  $(SRC_DIR)/project.v
COMPILE_ARGS += -DPE_SRAM_BEHAV
endif
VERILOG_SOURCES += $(TB)

SIM_BUILD ?= $(SIM_BUILD_DFLT)
# SIM_BUILD isolates the compile; by itself it must not leave the verdict
# shared too. Two lanes that set only SIM_BUILD would still race on
# results.xml, which is exactly what the lock protects. The canonical default
# dirs keep the canonical name every driver reads; every other dir gets its
# own. An explicit COCOTB_RESULTS_FILE (w3_mutants' lane) still wins.
COCOTB_RESULTS_FILE ?= $(if $(filter sim_build sim_build/rtl,$(SIM_BUILD)),results.xml,results_$(notdir $(SIM_BUILD)).xml)

TOPLEVEL = tb_top
# Discovered, not listed (test_emu is a bench, run only via `make emu`).
COCOTB_TEST_MODULES := $(shell ls $(CURDIR)/test_*.py 2>/dev/null | \
  sed 's|.*/||;s|\.py$$||' | grep -v '^test_emu$$' | paste -sd, -)

export PYTHONPATH := $(CURDIR)/../../tools:$(CURDIR)$(if $(PYTHONPATH),:$(PYTHONPATH))

ifeq ($(SIM),verilator)
# Append, do not reset: -DPE_SRAM_BEHAV (RTL) and -DGL_TEST (gates) above
# must survive the Verilator block.
COMPILE_ARGS += --timing -Wno-fatal
ifeq ($(WAVES),1)
COMPILE_ARGS += --trace-fst
endif
endif

include $(shell cocotb-config --makefiles)/Makefile.sim
