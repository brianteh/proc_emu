# fpga/build.tcl — Vivado batch build for the A7-Lite (XC7Z010) bench.
#
#   vivado -mode batch -source fpga/build.tcl
#
# Produces fpga/build/a7lite_top.bit plus utilisation and timing reports.
# The DUT is the same tt_um_protoemu that was hardened, so nothing here
# changes the ASIC record; this is a bench vehicle only.

set part "xc7z010clg400-1"
set top  "a7lite_top"
set here [file normalize [file dirname [info script]]]
set root [file normalize [file join $here ..]]
set out  [file join $here build]

file mkdir $out

puts "== reading sources from $root"
read_verilog [glob [file join $root src *.v]]
read_verilog [file join $here a7lite_top.v]
read_xdc     [file join $here a7lite_7010.xdc]

puts "== synthesis ($part)"
synth_design -top $top -part $part -flatten_hierarchy rebuilt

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
write_bitstream -force [file join $out a7lite_top.bit]

puts "== summary"
set wns [get_property SLACK [get_timing_paths -delay_type max]]
set whs [get_property SLACK [get_timing_paths -delay_type min]]
puts "WNS = $wns ns   WHS = $whs ns"
puts "LUTs = [llength [get_cells -hier -filter {PRIMITIVE_TYPE =~ LUT*}]]"
puts "FFs  = [llength [get_cells -hier -filter {PRIMITIVE_TYPE =~ *FF*}]]"
puts "bitstream: [file join $out a7lite_top.bit]"
