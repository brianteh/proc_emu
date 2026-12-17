# fpga/program_bench.tcl — program fpga/build/z7010_bench.bit over USB-JTAG.
#
#   vivado -mode batch -source fpga/program_bench.tcl
#
# Leaves the board running the JTAG/AXI hardware bench; then use
# `python fpga/bench_hw.py id` and `python fpga/hw_bench_tests.py`.

set here [file normalize [file dirname [info script]]]
set bit  [file join $here build z7010_bench.bit]
if {![file exists $bit]} {
    error "missing $bit — run: vivado -mode batch -source fpga/build_bench.tcl"
}
open_hw_manager
connect_hw_server
set targets [get_hw_targets]
if {[llength $targets] == 0} {
    error "no JTAG target found (is the Z7-Lite connected?)"
}
current_hw_target [lindex $targets 0]
open_hw_target
set dev [lindex [get_hw_devices xc7z010_1] 0]
if {$dev eq ""} {
    error "xc7z010_1 not found on the JTAG chain"
}
current_hw_device $dev
refresh_hw_device $dev
set_property PROGRAM.FILE $bit $dev
program_hw_devices $dev
refresh_hw_device $dev
puts "PROGRAMMED $bit on $dev"
close_hw_target
close_hw_manager
exit
