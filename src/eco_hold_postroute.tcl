# Post-route incremental hold ECO used to close sram_g39 (run sram_vC).
#
# Context:
#   After full routing/antenna repair and fill, the final fast-corner STA had
#   one hold violation:
#     _77502_/Q -> u_top.u_e1.u_store.u_macro/B_WEN : -0.014063 ns
#   The violating path runs through:
#     hold4353/X -> net4352 -> eco_buf_1192/A (sg13cmos5l_buf_8) -> macro/B_WEN
#   This script runs against the routed pre-fill ODB (step 46) and inserts one
#   additional sg13cmos5l_dlygate4sd3_1 cell on net4352 before eco_buf_1192/A,
#   preserving eco_buf_1192 at the macro pin face.  OpenROAD's sanctioned
#   incremental ECO bracket keeps all existing routes and reroutes only the
#   modified nets:
#     global_route -start_incremental
#     insert_buffer (splits net4352 -> eco_hold_fix_net4643)
#     global_route -end_incremental
#     detailed_route (routes only the unrouted modified nets)
#
# Result on sram_vC:
#   eco_hold_fix4644 at (1320.48, 154.98) um, R0, legal free site;
#   detailed_route runtime 344.41 s, 0 DRC violations; check_placement clean;
#   check_antennas 0 nets / 0 pins; after FillInsertion->RCX->STA->streamout->
#   KLayout XOR/DRC->Magic extraction->Netgen LVS->checkers, fast hold WNS
#   improved from -0.014063 ns to +0.036964 ns with 0 violations, and
#   setup/max-slew/max-cap/DRC/XOR/LVS/antenna remained clean.
#
# Environment expected (set by the LibreLane OpenROAD step environment):
#   SCRIPTS_DIR, _TCL_ENV_IN, _SDC_IN, _LIB_CORNER_0, _PNR_EXCLUDED_CELLS,
#   CURRENT_ODB pointing at the routed pre-fill ODB.
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
file mkdir /home/twj/tmp/eco_hold
read_current_odb
puts "=== ECO READ OK ==="
puts "CURRENT_ODB=$::env(CURRENT_ODB)"
source $::env(SCRIPTS_DIR)/openroad/common/set_routing_layers.tcl
source $::env(SCRIPTS_DIR)/openroad/common/set_layer_adjustments.tcl
if {[info exists ::env(GRT_MACRO_EXTENSION)]} { set_macro_extension $::env(GRT_MACRO_EXTENSION) }

puts "=== BEFORE: cell/net lookup ==="
set block [ord::get_db_block]
set i_eco [$block findInst eco_buf_1192]
puts "eco_buf_1192 bbox=[$i_eco getBBox]"
set i_hold [$block findInst hold4353]
puts "hold4353 bbox=[$i_hold getBBox]"
set n_net [$block findNet net4352]
puts "net4352 iterms=[llength [$n_net getITerms]]"

puts "=== START INCREMENTAL GRT ==="
if {[catch {global_route -start_incremental -allow_congestion -congestion_iterations 100 -verbose} e]} {
  puts "START_INC_ERR: $e"
} else { puts "START_INC_OK" }

puts "=== INSERT BUFFER ==="
if {[catch {
  set net_obj [get_nets net4352]
  set load_pin [get_pins eco_buf_1192/A]
  puts "net_obj=$net_obj load_pin=$load_pin"
  set ret [insert_buffer -buffer_cell sg13cmos5l_dlygate4sd3_1 -net $net_obj -load_pins $load_pin -buffer_name eco_hold_fix -net_name eco_hold_fix_net -location {1320.48 154.98}]
  puts "INSERT_RET=$ret"
} e]} {
  puts "INSERT_ERR: $e"
}

puts "=== CHECK PLACEMENT ==="
if {[catch {check_placement -verbose -report_file_name /home/twj/tmp/eco_hold/check_pre.rpt} ce]} { puts "CHECK_PRE_ERR: $ce" } else { puts "CHECK_PRE_OK" }

puts "=== END INCREMENTAL GRT ==="
if {[catch {global_route -end_incremental -allow_congestion -congestion_iterations 100 -verbose} e]} {
  puts "END_INC_ERR: $e"
} else { puts "END_INC_OK" }

puts "=== DETAILED ROUTE INCREMENTAL ==="
if {[catch {detailed_route -droute_end_iter 64 -or_seed 42 -verbose 1 -min_access_points 1 -clean_patches} e]} {
  puts "DRT_ERR: $e"
} else { puts "DRT_OK" }

puts "=== CHECK PLACEMENT AFTER ==="
catch {check_placement -verbose -report_file_name /home/twj/tmp/eco_hold/check_post.rpt} ce2
puts "CHECK_POST_MSG=$ce2"
puts "=== CHECK ANTENNAS AFTER ==="
if {[catch {check_antennas} e]} { puts "ANT_ERR: $e" } else { puts "ANT_DONE=$e" }

puts "=== WRITE OUTPUT DB ==="
if {[catch {write_db /home/twj/tmp/eco_hold/out.odb} e]} { puts "WRITE_ERR: $e" } else { puts "WRITE_OK" }
exit
