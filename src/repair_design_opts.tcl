# Copyright 2020-2023 Efabless Corporation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
source $::env(SCRIPTS_DIR)/openroad/common/resizer.tcl

read_current_odb

unset_propagated_clock [all_clocks]

set_dont_touch_objects

# set rc values
source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl

# CTS and detailed placement move instances, so update parastic estimates.
# estimate wire rc parasitics
estimate_parasitics -placement


# Buffer I/O
if { $::env(DESIGN_REPAIR_REMOVE_BUFFERS) } {
    remove_buffers
}

# Use SYNTH_BUFFER_CELL as buffer, since OpenROAD may select a hold/delay buffer
# See: https://github.com/librelane/librelane/pull/961

if { $::env(DESIGN_REPAIR_BUFFER_INPUT_PORTS) } {
    buffer_ports -inputs -buffer_cell [lindex [split $::env(SYNTH_BUFFER_CELL) "/"] 0]
}

if { $::env(DESIGN_REPAIR_BUFFER_OUTPUT_PORTS) } {
    buffer_ports -outputs -buffer_cell [lindex [split $::env(SYNTH_BUFFER_CELL) "/"] 0]
}

set arg_list [list]
lappend arg_list -verbose
lappend arg_list -max_wire_length $::env(DESIGN_REPAIR_MAX_WIRE_LENGTH)
lappend arg_list -slew_margin $::env(DESIGN_REPAIR_MAX_SLEW_PCT)
lappend arg_list -cap_margin $::env(DESIGN_REPAIR_MAX_CAP_PCT)
if { $::env(DESIGN_REPAIR_MAX_UTILIZATION) > 0 } {
    lappend arg_list -max_utilization $::env(DESIGN_REPAIR_MAX_UTILIZATION)
}
if { $::env(DESIGN_REPAIR_PRE_PLACEMENT) } {
    lappend arg_list -pre_placement
}
# Repair Design
log_cmd repair_design {*}$arg_list

# ---------------------------------------------------------------------------
# Bounded tie fanout: build a real buffer tree on each tie cell output net
# instead of OpenROAD's repair_tie_fanout (which always clones one tie cell
# per load).  The singleton tie cells come from hilomap -singleton in
# Project.Synthesis.
# ---------------------------------------------------------------------------
proc project_buffer_tie_net {net bufcell max_fanout} {
    set block [ord::get_db_block]
    set dbu 1000.0
    if {[catch {set dbu [expr {double([[ord::get_db_tech] getDbUnitsPerMicron])}]}]} {
        set dbu 1000.0
    }
    set level 0
    while {$level < 8} {
        set loads [get_pins -of_objects $net -filter "direction == input"]
        set n [llength $loads]
        if {$n <= $max_fanout} {
            break
        }
        # dbITerm has no getLocation in this OpenROAD; use its bbox centre
        # (dbu).  Order loads spatially (50 um x-bucket, then y) so each
        # group of max_fanout sinks is local and the buffer sits in its
        # centroid.
        set items [list]
        foreach p $loads {
            set x 0.0; set y 0.0
            set nm [get_full_name $p]
            if {![catch {set it [$block findITerm $nm]}] && $it ne "NULL" && $it ne ""} {
                if {![catch {set bb [$it getBBox]}]} {
                    set x [expr {0.5 * (double([$bb xMin]) + double([$bb xMax]))}]
                    set y [expr {0.5 * (double([$bb yMin]) + double([$bb yMax]))}]
                }
            }
            set bucket [expr {int($x / (50.0 * $dbu))}]
            set key [expr {$bucket * 1000000000 + int($y)}]
            lappend items [list $key $p $x $y]
        }
        set items [lsort -integer -index 0 $items]
        set inserted 0
        set i 0
        while {$i < $n} {
            set grp [lrange $items $i [expr {$i + $max_fanout - 1}]]
            set g [list]
            set sx 0.0; set sy 0.0; set cnt 0
            foreach item $grp {
                lappend g [lindex $item 1]
                set sx [expr {$sx + [lindex $item 2]}]
                set sy [expr {$sy + [lindex $item 3]}]
                incr cnt
            }
            if {$cnt > 0} {
                set loc [list [expr {$sx / $cnt / $dbu}] [expr {$sy / $cnt / $dbu}]]
                log_cmd insert_buffer -buffer_cell $bufcell -net $net -load_pins $g -location $loc -buffer_name "tiebuf_${level}_${inserted}" -net_name "tienet_${level}_${inserted}"
            } else {
                log_cmd insert_buffer -buffer_cell $bufcell -net $net -load_pins $g -buffer_name "tiebuf_${level}_${inserted}" -net_name "tienet_${level}_${inserted}"
            }
            incr inserted
            incr i $max_fanout
        }
        puts "\[INFO\] tie tree level $level: split $n loads into $inserted buffers on [get_full_name $net]"
        incr level
    }
}

if { $::env(DESIGN_REPAIR_TIE_FANOUT) } {
    set tie_bufcell sg13cmos5l_buf_1
    if {[catch {set _lc [lindex [get_lib_cells */sg13cmos5l_buf_1] 0]}]} {
        puts "\[WARN\] tie tree buffer cell sg13cmos5l_buf_1 not found via get_lib_cells"
    }
    puts "\[INFO\] tie tree buffer cell: $tie_bufcell"
    foreach tie_ref {sg13cmos5l_tielo sg13cmos5l_tiehi} {
        set ties [get_cells -hierarchical -filter "ref_name == $tie_ref"]
        puts "\[INFO\] tie tree: [llength $ties] $tie_ref cells"
        foreach c $ties {
            set op [get_pins -of_objects $c -filter "direction == output"]
            if {[llength $op] == 0} { continue }
            set net [get_nets -of_objects $op]
            project_buffer_tie_net $net $tie_bufcell 10
        }
    }
    report_floating_nets -verbose
}

# Legalize
source $::env(SCRIPTS_DIR)/openroad/common/dpl.tcl

unset_dont_touch_objects

source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl
estimate_parasitics -placement

write_views
