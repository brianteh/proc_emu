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
#
# Project.RepairDesign: stock LibreLane repair_design.tcl plus two post-GPL
# fixes for the SRAM variant:
#   1. repair_design inserts sg13cmos5l_buf_1 fanout buffers after the
#      synthesis ECO has already upsized all buf_1 to buf_2.  Swap every
#      remaining buf_1/inv_1 to buf_2/inv_2 so their routed max_cap and
#      max_slew stay within the slow-corner library limits.
#   2. Pin the macro-side buffers (the buffers directly connected to every
#      SRAM macro A_DIN/B_DIN/A_DOUT/B_DOUT bit, whether inserted by the ECO
#      or by repair_design itself) to a legal row near their macro pin,
#      before detailed-placement legalization.  The macro output pins have a
#      64 fF max_cap limit and the input pins a 0.595 ns max_slew limit; a
#      pin-adjacent first stage keeps those nets short regardless of where
#      global placement puts the rest of the buffer chain.
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
source $::env(SCRIPTS_DIR)/openroad/common/resizer.tcl

proc project_upgrade_small_cells {} {
    set block [ord::get_db_block]
    set buf2 ""
    set inv2 ""
    foreach inst [$block getInsts] {
        set m [$inst getMaster]
        set nm [$m getName]
        if {$nm eq "sg13cmos5l_buf_2"} {
            set buf2 $m
        } elseif {$nm eq "sg13cmos5l_inv_2"} {
            set inv2 $m
        }
        if {$buf2 ne "" && $inv2 ne ""} {
            break
        }
    }
    if {$buf2 eq "" || $inv2 eq ""} {
        puts "\[repair-opts\] WARN: buf_2/inv_2 master not found; skipping upsize"
        return
    }
    set nb 0
    set ni 0
    foreach inst [$block getInsts] {
        set m [$inst getMaster]
        set nm [$m getName]
        if {$nm eq "sg13cmos5l_buf_1"} {
            $inst swapMaster $buf2
            incr nb
        } elseif {$nm eq "sg13cmos5l_inv_1"} {
            $inst swapMaster $inv2
            incr ni
        }
    }
    puts "\[repair-opts\] upsized $nb sg13cmos5l_buf_1 -> buf_2 and $ni sg13cmos5l_inv_1 -> inv_2"
}

proc project_place_macro_buffers {} {
    set block [ord::get_db_block]
    set moved 0
    set nomatch 0
    foreach inst [$block getInsts] {
        set m [$inst getMaster]
        set mname [$m getName]
        if {$mname ne "RM_IHPSG13_2P_256x32_c2_bm_bist"} {
            continue
        }
        set mbb [$inst getBBox]
        set mxmin [expr {double([$mbb xMin])}]
        set mxmax [expr {double([$mbb xMax])}]
        set mymin [expr {double([$mbb yMin])}]
        set mymax [expr {double([$mbb yMax])}]
        foreach it [$inst getITerms] {
            set term [$it getMTerm]
            set tname [$term getName]
            set is_sig_pin 0
            foreach pat {A_DOUT* B_DOUT* A_DIN* B_DIN* A_ADDR* B_ADDR* A_MEN A_REN A_WEN B_MEN B_REN B_WEN} {
                if {[string match $pat $tname]} {
                    set is_sig_pin 1
                    break
                }
            }
            if {!$is_sig_pin} {
                continue
            }
            set net [$it getNet]
            if {$net eq "NULL" || $net eq ""} {
                continue
            }
            set eco ""
            foreach xit [$net getITerms] {
                set xinst [$xit getInst]
                set xm [$xinst getMaster]
                set xmname [$xm getName]
                if {[string match "sg13cmos5l_buf_*" $xmname]} {
                    set eco $xinst
                    break
                }
            }
            if {$eco eq ""} {
                incr nomatch
                continue
            }
            set pbb [$it getBBox]
            set px [expr {0.5 * (double([$pbb xMin]) + double([$pbb xMax]))}]
            set py [expr {0.5 * (double([$pbb yMin]) + double([$pbb yMax]))}]
            set side "top"
            set mind [expr {abs($py - $mymax)}]
            set dbot [expr {abs($py - $mymin)}]
            set dlft [expr {abs($px - $mxmin)}]
            set drgt [expr {abs($px - $mxmax)}]
            if {$dbot < $mind} { set mind $dbot; set side "bottom" }
            if {$dlft < $mind} { set mind $dlft; set side "left" }
            if {$drgt < $mind} { set mind $drgt; set side "right" }

            set best_y ""
            set best_x ""
            set best_gap 1e18
            foreach row [$block getRows] {
                set rbb [$row getBBox]
                set rx0 [expr {double([$rbb xMin])}]
                set rx1 [expr {double([$rbb xMax])}]
                set ry0 [expr {double([$rbb yMin])}]
                set ry1 [expr {double([$rbb yMax])}]
                if {$px < $rx0 || $px > $rx1} {
                    continue
                }
                if {$side eq "top"} {
                    if {$ry0 < $mymax} { continue }
                    set gap [expr {$ry0 - $mymax}]
                } elseif {$side eq "bottom"} {
                    if {$ry1 > $mymin} { continue }
                    set gap [expr {$mymin - $ry1}]
                } else {
                    if {$ry1 <= $mymin} {
                        set gap [expr {$mymin - $ry1}]
                    } elseif {$ry0 >= $mymax} {
                        set gap [expr {$ry0 - $mymax}]
                    } else {
                        continue
                    }
                }
                if {$gap < $best_gap} {
                    set best_gap $gap
                    set best_y $ry0
                    set best_x $px
                }
            }
            if {$best_y eq ""} {
                puts "\[repair-opts\] WARN: no row near macro pin $tname (px=$px py=$py)"
                incr nomatch
                continue
            }
            set ebb [$eco getBBox]
            set ew [expr {double([$ebb xMax]) - double([$ebb xMin])}]
            if {$side eq "top" || $side eq "bottom"} {
                set tx [expr {$best_x - 0.5 * $ew}]
                set ty $best_y
            } else {
                set tx $best_x
                set ty $best_y
            }
            $eco setLocation [expr {int(round($tx))}] [expr {int(round($ty))}]
            incr moved
            if {$moved <= 6} {
                set xn [$eco getName]
                puts "\[repair-opts\] macro-side $xn near $tname ($side) at row y=$best_y"
            }
        }
    }
    puts "\[repair-opts\] placed $moved macro-side buffers at their macro pin faces ($nomatch unmatched)"
}

# ---------------------------------------------------------------------------
# Bounded tie fanout: build a real buffer tree on each singleton tie cell
# output net instead of OpenROAD's repair_tie_fanout (which clones one tie
# cell per load).  The singleton tie cells come from hilomap -singleton in
# Project.Synthesis; this is the sram_g28 tie-tree fix restored for sram_g40.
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
        # dbITerm has no getLocation; use its bbox centre (dbu), order loads
        # spatially (50 um x-bucket, then y), and place each group's buffer
        # at the group centroid.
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

read_current_odb

unset_propagated_clock [all_clocks]

set_dont_touch_objects

# set rc values
source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl

# Put the macro-side ECO buffers adjacent to their macro pins before
# estimating placement parasitics / repairing design.
project_place_macro_buffers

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

if { $::env(DESIGN_REPAIR_TIE_FANOUT) } {
    set tie_bufcell sg13cmos5l_buf_1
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

report_floating_nets -verbose

# Project.RepairDesign post-GPL fixes: swap all remaining weak buffers and
# pin any buffer inserted by repair_design adjacent to a macro pin.
project_upgrade_small_cells
project_place_macro_buffers

# Legalize
source $::env(SCRIPTS_DIR)/openroad/common/dpl.tcl

unset_dont_touch_objects

source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl
estimate_parasitics -placement


write_views
