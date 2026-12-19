# cocotb unit bench for one pe_engine + pe_sync, co-simulated against the
# Python golden model. Run from verif/engine after tools/w1_build.sh has
# assembled the programs into build/.

SIM ?= icarus
FST ?= -fst
TOPLEVEL_LANG ?= verilog

SRC_DIR = $(CURDIR)/../../src
VERILOG_SOURCES = $(SRC_DIR)/pe_engine.v $(SRC_DIR)/pe_sram_256x32.v \
                  $(SRC_DIR)/pe_sync.v $(CURDIR)/tb_engine.v
COMPILE_ARGS += -DPE_SRAM_BEHAV

SIM_BUILD = sim_build
TOPLEVEL = tb_engine
COCOTB_TEST_MODULES = test_engine,test_usb,test_madeup,test_crc32,test_stuff_thr,test_misc,test_spi_modes

export PYTHONPATH := $(CURDIR)/../../tools$(if $(PYTHONPATH),:$(PYTHONPATH))

# Verilator: needs --timing for the tb clock generator; set BEFORE the
# include so cocotb's own COMPILE_ARGS (+ --prefix Vtop etc.) append to it.
# WAVES=1 enables FST tracing so tb_engine.v's $dumpvars becomes a file
# (Verilator ignores $dumpvar without a trace flag — see the 2b log).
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
