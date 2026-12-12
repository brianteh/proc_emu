# cocotb bench for the chip top (pe_top + spi_slave + three pe_engine).
# Run from verif/top after tools/w3_build.sh (or tools/w1_build.sh) has
# assembled the programs into build/.

SIM ?= icarus
FST ?= -fst
TOPLEVEL_LANG ?= verilog

SRC_DIR = $(PWD)/../../src
VERILOG_SOURCES = $(SRC_DIR)/pe_engine.v $(SRC_DIR)/pe_sync.v \
                  $(SRC_DIR)/spi_slave.v $(SRC_DIR)/pe_top.v \
                  $(PWD)/tb_top.v

SIM_BUILD = sim_build
TOPLEVEL = tb_top
COCOTB_TEST_MODULES = test_top

export PYTHONPATH := $(PWD)/../../tools:$(PWD)$(if $(PYTHONPATH),:$(PYTHONPATH))

ifeq ($(SIM),verilator)
COMPILE_ARGS := --timing -Wno-fatal
ifeq ($(WAVES),1)
COMPILE_ARGS += --trace-fst
endif
endif

include $(shell cocotb-config --makefiles)/Makefile.sim
