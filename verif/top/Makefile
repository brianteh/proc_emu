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

SRC_DIR = $(PWD)/../../src
TB = $(PWD)/tb_top.v

ifeq ($(GATES),yes)
SIM_BUILD = sim_build/gl
COMPILE_ARGS += -DGL_TEST
ifeq ($(SDF_ANNOTATE),yes)
SIM_BUILD = sim_build/pls
COMPILE_ARGS += -DSDF_ANNOTATE -gspecify
endif
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES = $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v
else
SIM_BUILD = sim_build/rtl
VERILOG_SOURCES = $(SRC_DIR)/pe_engine.v $(SRC_DIR)/pe_sram_64x32.v \
                  $(SRC_DIR)/pe_sync.v \
                  $(SRC_DIR)/spi_slave.v $(SRC_DIR)/pe_top.v \
                  $(SRC_DIR)/project.v
COMPILE_ARGS += -DPE_SRAM_BEHAV
endif
VERILOG_SOURCES += $(TB)

TOPLEVEL = tb_top
COCOTB_TEST_MODULES = test_top,test_translate,test_cpu_port,test_match,test_capture,test_protocol_bridge

export PYTHONPATH := $(PWD)/../../tools:$(PWD)$(if $(PYTHONPATH),:$(PYTHONPATH))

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
