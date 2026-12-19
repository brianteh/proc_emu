# fpga/build.tcl — Vivado 2024.1 batch build for the Z7-Lite (XC7Z010-CLG400).
#
#   vivado -mode batch -source fpga/build.tcl                  # self-test build
#   vivado -mode batch -source fpga/build.tcl -tclargs full     # header build
#
# self-test (default) needs only N18/P15/U12 and drives the host SPI on-chip;
# a steady LED2 means the self-test in the bitstream passed.
#
# full uses the 24-pin JP1 map in fpga/z7010_header.xdc.
#
# The committed fpga/build/ reports and bitstreams were produced from the
# earlier 2-engine flop RTL. A rebuild against the current three-engine SRAM
# RTL must define PE_SRAM_BEHAV (behavioural two-port SRAM, e.g. with
# `set_property verilog_define {PE_SRAM_BEHAV} [current_fileset]`) or supply
# the PDK macro model; it has not been re-run here.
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
# Current RTL has three behavioural 64x32 two-port SRAM stores
# (src/pe_sram_256x32.v with PE_SRAM_BEHAV); without this define Vivado would
# try to resolve the PDK macro RM_IHPSG13_2P_256x32_c2_bm_bist.
set_property verilog_define {PE_SRAM_BEHAV} [current_fileset]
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
