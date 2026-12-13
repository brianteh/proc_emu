# fpga/build.tcl — Vivado 2024.1 batch build for the Z7-Lite (XC7Z010-CLG400).
#
#   vivado -mode batch -source fpga/build.tcl                  # self-test build
#   vivado -mode batch -source fpga/build.tcl -tclargs full     # header build
#
# self-test (default) needs only N18/P15/U12 (clk50, led_heartbeat, led_status)
# and drives the host SPI on-chip;
# a steady LED2 means the hardened netlist works in the bitstream.
#
# full needs fpga/z7010_pins.csv filled in from the board's own 7010 schematic
# (the vendor table in fpga_board/7010 is the 7020-CLG484 map).
#
# Both runs write utilisation, timing and DRC reports into fpga/build/.

set part  "xc7z010clg400-1"
set mode  "selftest"
if {[llength $argv] > 0} { set mode [lindex $argv 0] }

set here [file normalize [file dirname [info script]]]
set root [file normalize [file join $here ..]]
set out  [file join $here build]
file mkdir $out

set srcs [concat [glob [file join $root src *.v]] [glob [file join $here *.v]]]

if {$mode eq "selftest"} {
    set top  "z7010_selftest_top"
    set xdc  [file join $here z7010_selftest.xdc]
    set bit  [file join $out z7010_selftest.bit]
    puts "== mode: self-test (3 pins, on-chip host SPI)"
} elseif {$mode eq "full"} {
    set top  "z7010_top"
    set xdc  [file join $here z7010_header.xdc]
    set bit  [file join $out z7010_header.bit]
    puts "== mode: full header bench"
} else {
    error "unknown mode '$mode' (use selftest or full)"
}

puts "== reading sources"
read_verilog $srcs
read_xdc $xdc

puts "== synthesis ($part)"
synth_design -top $top -part $part -flatten_hierarchy rebuilt

# N18 (PL_CLK_50M) is clock-capable on the 7010-CLG400, so the clock uses the
# dedicated IO->BUFG route and needs no CLOCK_DEDICATED_ROUTE waiver.

puts "== implementation"
opt_design
place_design
phys_opt_design
route_design

puts "== reports"
report_utilization    -file [file join $out utilization.rpt]
report_timing_summary -file [file join $out timing.rpt] -warn_on_violation
report_drc            -file [file join $out drc.rpt]

puts "== bitstream"
write_bitstream -force $bit

puts "== summary"
set wns "-"
set whs "-"
if {![catch {set p [get_timing_paths -delay_type max -max_paths 1]}] && $p ne ""} {
    set wns [get_property SLACK $p]
}
if {![catch {set p [get_timing_paths -delay_type min -max_paths 1]}] && $p ne ""} {
    set whs [get_property SLACK $p]
}
puts "WNS = $wns ns   WHS = $whs ns"
puts "bitstream: $bit"
puts "DONE"
