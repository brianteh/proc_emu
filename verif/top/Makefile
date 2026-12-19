# cocotb bench for the chip top (tt_um_protoemu -> pe_top + three engines).
# RTL: make SIM=icarus / SIM=verilator
# GL : PDK_ROOT=<ciel version dir> make -B GATES=yes SIM=icarus
#      after copying runs/sram_g38/final/nl/tt_um_protoemu.nl.v here
#      (the earlier 2-engine flop record used runs/wokwi/final/nl/).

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

ifeq ($(GATES),yes)
SIM_BUILD = sim_build/gl
# Zero-delay gate-level simulation: functional cell models and behavioral
# SRAM macros (`FUNCTIONAL` selects the direct SRAM model path rather than
# specify-delay placeholders).  The hardened netlist instantiates the PDK
# RM_IHPSG13_2P_256x32_c2_bm_bist macro three times, so include its behavioral core.
COMPILE_ARGS += -DGL_TEST -DFUNCTIONAL -DSYNTHESIS
ifeq ($(SDF_ANNOTATE),yes)
SIM_BUILD = sim_build/pls
COMPILE_ARGS += -DSDF_ANNOTATE -gspecify -ginterconnect
endif
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES = $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_sram/verilog/RM_IHPSG13_2P_core_behavioral_bm_bist_ideal.v
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_sram/verilog/RM_IHPSG13_2P_256x32_c2_bm_bist.v
VERILOG_SOURCES += $(CURDIR)/gate_level_netlist.v
else
SIM_BUILD = sim_build/rtl
VERILOG_SOURCES = $(SRC_DIR)/pe_engine.v $(SRC_DIR)/pe_sram_256x32.v \
                  $(SRC_DIR)/pe_sync.v \
                  $(SRC_DIR)/spi_slave.v $(SRC_DIR)/pe_top.v \
                  $(SRC_DIR)/project.v
COMPILE_ARGS += -DPE_SRAM_BEHAV
endif
VERILOG_SOURCES += $(TB)

TOPLEVEL = tb_top
COCOTB_TEST_MODULES = test_top,test_translate,test_cpu_port,test_match,test_capture,test_protocol_bridge

export PYTHONPATH := $(CURDIR)/../../tools:$(CURDIR)$(if $(PYTHONPATH),:$(PYTHONPATH))

ifeq ($(SIM),verilator)
# -DPE_SRAM_BEHAV must be repeated here: this assignment resets COMPILE_ARGS
# (deliberately, so cocotb appends to it), which would drop the define set
# above and leave the PDK macro as an unresolved module (F66).
COMPILE_ARGS := --timing -Wno-fatal -DPE_SRAM_BEHAV
ifeq ($(WAVES),1)
COMPILE_ARGS += --trace-fst
endif
endif

include $(shell cocotb-config --makefiles)/Makefile.sim
