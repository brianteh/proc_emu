# Standalone detailed_route on a saved OpenROAD database, with the router options
# LibreLane does not expose.
#
# Environment:
#   ODB       input database (a run's global-routing *.odb)
#   DRC_OUT   where detailed_route writes its DRC report
#   OUT_ODB   optional: write the routed database here
#   END_ITER  number of optimisation iterations (1 for a probe)
#   RT_MIN_LAYER / RT_MAX_LAYER   signal layers, e.g. Metal2 / Metal4
#   SCRIPTS_DIR  the image's librelane/scripts directory
#   EXTRA     extra detailed_route arguments, e.g.
#             "-via_in_pin_bottom_layer Metal2 -via_in_pin_top_layer Metal3 -min_access_points 2"
#
# This mirrors what LibreLane's own drt.tcl does at the start (read the ODB,
# set the routing layers) so the only difference is the argument set under test.
read_db $::env(ODB)

# LibreLane's own scripts wrap commands in log_cmd (defined in io.tcl); a probe
# does not need the logging, just the execution.
proc log_cmd {args} { return [eval $args] }

source "$::env(SCRIPTS_DIR)/openroad/common/set_routing_layers.tcl"

puts "\[probe\] detailed_route -droute_end_iter $::env(END_ITER) $::env(EXTRA)"
set extra_args [list]
if { [info exists ::env(EXTRA)] && [string length $::env(EXTRA)] > 0 } {
    set extra_args [split $::env(EXTRA)]
}
log_cmd detailed_route \
    -output_drc $::env(DRC_OUT) \
    -droute_end_iter $::env(END_ITER) \
    -drc_report_iter_step 1 \
    -verbose 1 \
    {*}$extra_args

if { [info exists ::env(OUT_ODB)] && [string length $::env(OUT_ODB)] > 0 } {
    write_db $::env(OUT_ODB)
}

puts "\[probe\] done"
