# fpga/build_bench.tcl — Vivado 2024.1 build for the JTAG/AXI hardware bench.
#
#   vivado -mode batch -source fpga/build_bench.tcl
#
# Builds z7010_bench_top with the Xilinx JTAG-to-AXI Master IP configured for
# AXI4-Lite. The PC drives the bench registers with XSDB (`mrd`/`mwr` on the
# JTAG2AXI target); no JP1 wiring or Pico is needed.
#
# Writes fpga/build/z7010_bench.bit plus bench_utilization/timing/drc reports.
# Current RTL needs PE_SRAM_BEHAV for the three behavioural 64x32 SRAMs.

set part "xc7z010clg400-1"
set here [file normalize [file dirname [info script]]]
set root [file normalize [file join $here ..]]
set out  [file join $here build]
file mkdir $out
set proj [file join $out bench_proj]

set srcs [concat \
    [glob [file join $root src *.v]] \
    [list \
        [file join $here bench_bram_1w1r.v] \
        [file join $here bench_host_spi.v] \
        [file join $here bench_pattern_gen.v] \
        [file join $here bench_recorder.v] \
        [file join $here bench_core.v] \
        [file join $here z7010_bench_top.v]]]

file delete -force $proj
create_project -force bench $proj -part $part
add_files -norecurse $srcs
add_files -fileset constrs_1 -norecurse [file join $here z7010_bench.xdc]

create_ip -name jtag_axi -vendor xilinx.com -library ip -module_name jtag_axi_0
set_property -dict [list \
    CONFIG.PROTOCOL {2} \
    CONFIG.M_AXI_ADDR_WIDTH {32} \
    CONFIG.M_AXI_DATA_WIDTH {32} \
    CONFIG.SIGNAL_CLOCK.FREQ_HZ {50000000}] [get_ips jtag_axi_0]
generate_target all [get_ips jtag_axi_0]

set_property verilog_define {PE_SRAM_BEHAV} [get_filesets sources_1]
set_property top z7010_bench_top [current_fileset]
update_compile_order -fileset sources_1

puts "== synthesis"
launch_runs synth_1 -jobs 4
wait_on_run synth_1
if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} {
    error "synthesis failed: see [get_property DIRECTORY [get_runs synth_1]]"
}

puts "== implementation"
launch_runs impl_1 -to_step write_bitstream -jobs 4
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} {
    error "implementation failed: see [get_property DIRECTORY [get_runs impl_1]]"
}

open_run impl_1
report_utilization    -file [file join $out bench_utilization.rpt]
report_timing_summary -file [file join $out bench_timing.rpt] -warn_on_violation
report_drc            -file [file join $out bench_drc.rpt]

set bit [file join $out z7010_bench.bit]
file copy -force [file join $proj bench.runs impl_1 z7010_bench_top.bit] $bit
puts "bitstream: $bit"
puts "DONE"
exit
