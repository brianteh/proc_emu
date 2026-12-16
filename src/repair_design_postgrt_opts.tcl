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
# Project.PostGRTRepair: post-GRT repair for the SRAM variant.
#
# Stock repair_design cannot resize the weak complex gates with no stronger
# library variant (a22oi_1, o21ai_1, a221oi_1, nand3/4_1, xor/xnor...), and on
# this design those gates drive very long global wires.  This script instead:
#   1. swaps any remaining buf_1/inv_1 to buf_2/inv_2;
#   2. finds every slow-corner net whose GRT-estimated slew exceeds 40 % of
#      its limit (2.5074 ns stdcells, 0.5952 ns macro inputs) or that violates
#      the GRT max-cap check;
#   3. inserts one sg13cmos5l_buf_4 close to the driver pin (a legal row at the
#      driver x/y), so the weak driver only sees a short wire + buffer input
#      and the buf_4 drives the original wire/loads; for top-output port nets
#      the output BTerms are moved to the new buffer output net so the port
#      wire is also driven by the buf_4;
#   4. inserts two sg13cmos5l_dlygate4sd3_1 hold-delay cells in series on the
#      D pin of each of the 24 g34 hold-critical flop endpoints (after the
#      low-slew scan so the scan candidate set is identical to g34, while
#      keeping the g34 global-placement trajectory; inserting these cells at
#      synthesis in g35 perturbed GPL and made DRT converge much slower);
#   5. legalizes with DPL, re-runs GRT and writes the step views.
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
source $::env(SCRIPTS_DIR)/openroad/common/resizer.tcl

proc project_postgrt_upgrade_small_cells {} {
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
        puts "\[postgrt\] WARN: buf_2/inv_2 master not found; skipping upsize"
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
    puts "\[postgrt\] upsized $nb buf_1 -> buf_2 and $ni inv_1 -> inv_2"
}

proc project_pin_xy {block pin_obj} {
    set nm [get_full_name $pin_obj]
    set it [$block findITerm $nm]
    if {$it eq "NULL" || $it eq ""} {
        return ""
    }
    set bb [$it getBBox]
    set x [expr {0.5 * (double([$bb xMin]) + double([$bb xMax]))}]
    set y [expr {0.5 * (double([$bb yMin]) + double([$bb yMax]))}]
    return [list $x $y]
}

proc project_nearest_row_y {block x y} {
    set best ""
    set bestd 1e18
    foreach row [$block getRows] {
        set rbb [$row getBBox]
        set x0 [expr {double([$rbb xMin])}]
        set x1 [expr {double([$rbb xMax])}]
        if {$x < $x0 || $x > $x1} {
            continue
        }
        set y0 [expr {double([$rbb yMin])}]
        set y1 [expr {double([$rbb yMax])}]
        set cy [expr {0.5 * ($y0 + $y1)}]
        set d [expr {abs($y - $cy)}]
        if {$d < $bestd} {
            set bestd $d
            set best $y0
        }
    }
    return $best
}

proc project_buffer_high_slew_nets {} {
    set block [ord::get_db_block]
    set tech [ord::get_db_tech]
    set dbu 1000.0
    if {![catch {set dbu [expr {double([$tech getDbUnitsPerMicron])}]}]} {
        set dbu 1000.0
    }
    set slow_corner ""
    if {[info exists ::env(STA_CORNERS)]} {
        foreach cname $::env(STA_CORNERS) {
            if {[string match "*slow*" $cname]} {
                set slow_corner $cname
                if {[catch {sta::set_scene $cname} err]} {
                    puts "\[postgrt\] WARN: sta::set_scene $cname failed: $err"
                } else {
                    puts "\[postgrt\] slow scene: $cname"
                }
                break
            }
        }
    }

    array set net_max {}
    array set net_macro {}
    set pins [get_pins -hierarchical *]
    puts "\[postgrt\] scanning [llength $pins] pins for high GRT slew"
    foreach pin $pins {
        if {[catch {set sr [get_property $pin slew_max_rise]} e]} { continue }
        if {[catch {set sf [get_property $pin slew_max_fall]} e2]} { continue }
        if {$sr eq "" || $sf eq ""} { continue }
        set v [expr {$sr > $sf ? $sr : $sf}]
        if {[catch {set netcoll [get_nets -of_objects $pin]} e3]} { continue }
        if {[llength $netcoll] != 1} { continue }
        set net [lindex $netcoll 0]
        if {$net eq "" || $net eq "NULL"} { continue }
        if {[catch {set isobj [sta::is_object $net]} e4]} { set isobj 0 }
        if {!$isobj} { continue }
        if {[catch {set nn [get_full_name $net]} e5]} { continue }
        if {$nn eq ""} { continue }
        if {![info exists net_max($nn)] || $v > $net_max($nn)} {
            set net_max($nn) $v
        }
        set pnm [get_full_name $pin]
        if {[string match "*u_store.u_macro/*" $pnm]} {
            if {[string match "*A_DIN*" $pnm] || [string match "*B_DIN*" $pnm] || [string match "*A_ADDR*" $pnm] || [string match "*B_ADDR*" $pnm] || [string match "*A_MEN*" $pnm] || [string match "*B_MEN*" $pnm] || [string match "*A_REN*" $pnm] || [string match "*B_REN*" $pnm] || [string match "*A_WEN*" $pnm] || [string match "*B_WEN*" $pnm]} {
                set net_macro($nn) 1
            }
        }
    }

    # Also add nets with an actual GRT max-cap violator (report_check_types).
    array set capnets {}
    set capfile ""
    if {[info exists ::env(STEP_DIR)]} {
        set capfile "$::env(STEP_DIR)/max_cap_viol.rpt"
    } else {
        set capfile "/tmp/max_cap_viol.rpt"
    }
    if {![catch {report_check_types -max_capacitance -violators -digits 3 > $capfile} rerr]} {
        if {[file exists $capfile]} {
            set fh [open $capfile r]
            set ctxt [read $fh]
            close $fh
            foreach line [split $ctxt "\n"] {
                if {[string first "(VIOLATED)" $line] < 0} { continue }
                set pname [lindex $line 0]
                if {$pname eq ""} { continue }
                if {[catch {set pcol [get_pins $pname]} ep]} { continue }
                if {[llength $pcol] != 1} { continue }
                set pobj [lindex $pcol 0]
                if {[catch {set ncol [get_nets -of_objects $pobj]} en]} { continue }
                if {[llength $ncol] != 1} { continue }
                set nobj [lindex $ncol 0]
                if {$nobj eq "" || $nobj eq "NULL"} { continue }
                if {[catch {set isobj [sta::is_object $nobj]} eo]} { set isobj 0 }
                if {!$isobj} { continue }
                if {[catch {set nname [get_full_name $nobj]} eg]} { continue }
                if {$nname ne ""} {
                    set capnets($nname) 1
                    if {![info exists net_max($nname)]} { set net_max($nname) 0.0 }
                }
            }
        }
    } else {
        puts "\[postgrt\] WARN: max-cap report failed: $rerr"
    }

    set candidates {}
    foreach nn [array names net_max] {
        set th 1.00296
        if {[info exists net_macro($nn)]} {
            set th 0.23808
        }
        set is_cand [expr {$net_max($nn) > $th}]
        if {[info exists capnets($nn)]} { set is_cand 1 }
        if {!$is_cand} { continue }
        if {$nn eq "clk" || [string match "*clk*" $nn] || $nn eq "VPWR" || $nn eq "VGND"} {
            continue
        }
        lappend candidates [list $nn $net_max($nn) $th]
    }
    set candidates [lsort -real -decreasing -index 1 $candidates]
    puts "\[postgrt\] [llength $candidates] candidate nets above 40% slew limit or max-cap violators ([array size capnets] cap nets)"

    set idx 0
    set inserted 0
    foreach item $candidates {
        set nn [lindex $item 0]
        set sv [lindex $item 1]
        set net [get_nets $nn]
        if {[llength $net] != 1} { continue }
        set drv [get_pins -of_objects $net -filter {direction == output}]
        set loads [get_pins -of_objects $net -filter {direction == input}]
        if {[llength $drv] != 1 || [llength $loads] == 0} {
            puts "\[postgrt\] skip $nn: drivers=[llength $drv] loads=[llength $loads]"
            continue
        }
        set pnames {}
        if {![catch {set ports [get_ports -of_objects $net]} e]} {
            foreach port $ports {
                lappend pnames [get_full_name $port]
            }
        }
        set dxy [project_pin_xy $block [lindex $drv 0]]
        if {$dxy eq ""} {
            puts "\[postgrt\] skip $nn: no driver coordinates"
            continue
        }
        set dx [lindex $dxy 0]
        set dy [lindex $dxy 1]
        set row_y [project_nearest_row_y $block $dx $dy]
        if {$row_y eq ""} {
            set row_y $dy
        }
        incr idx
        set bname "proj_pg_buf_$idx"
        set nname "proj_pg_net_$idx"
        if {[catch {set ret [insert_buffer -buffer_cell sg13cmos5l_buf_4 -net $net -load_pins $loads -buffer_name $bname -net_name $nname -location [list [expr {$dx / $dbu}] [expr {$dy / $dbu}]]]} err]} {
            puts "\[postgrt\] insert failed for $nn: $err"
            continue
        }
        set full ""
        if {![catch {set full [get_property $ret full_name]} e]} {
            # ok
        } else {
            set full ""
        }
        if {$full eq ""} {
            puts "\[postgrt\] buffered $nn (slew [format %.3f $sv]) but could not get new inst name"
            incr inserted
            continue
        }
        set bi [$block findInst $full]
        if {$bi eq "NULL" || $bi eq ""} {
            puts "\[postgrt\] buffered $nn (slew [format %.3f $sv]) with $full (ODB inst not found)"
            incr inserted
            continue
        }
        # place the new buffer directly beside the driver pin (same/nearest row)
        $bi setLocation [expr {int(round($dx))}] [expr {int(round($row_y))}]
        # If this is a top-output net, move the output BTerm(s) to the new
        # buffer output net so the buffer drives the port wire too.  Rename
        # the old driver-side net away from the port name and give the port
        # name to the new buffer output net; otherwise the Verilog writer
        # emits `assign uio_out[3] = proj_pg_net_...`, shorting both sides
        # in the LVS source netlist (seen on sram_g34).
        if {[llength $pnames] > 0} {
            set newdbnet ""
            set olddbnet ""
            foreach it [$bi getITerms] {
                set mterm [$it getMTerm]
                set tn [$mterm getName]
                if {$tn eq "X" || $tn eq "Y"} {
                    set newdbnet [$it getNet]
                    break
                }
            }
            if {$newdbnet ne "" && $newdbnet ne "NULL"} {
                foreach pname $pnames {
                    set bt [$block findBTerm $pname]
                    if {$bt eq "NULL" || $bt eq ""} { continue }
                    if {$olddbnet eq ""} {
                        set olddbnet [$bt getNet]
                    }
                    if {[catch {$bt disconnect} ed]} {
                        puts "\[postgrt\] WARN disconnect $pname failed: $ed"
                    }
                    if {[catch {$bt connect $newdbnet} ec]} {
                        puts "\[postgrt\] WARN connect $pname failed: $ec"
                    } else {
                        puts "\[postgrt\] moved port $pname to [$newdbnet getName]"
                    }
                }
                if {$olddbnet ne "" && $olddbnet ne "NULL" && $olddbnet ne $newdbnet} {
                    set oldname [$olddbnet getName]
                    if {[catch {$olddbnet rename "${oldname}__pg_drv"} er1]} {
                        puts "\[postgrt\] WARN rename old net $oldname failed: $er1"
                    }
                    if {[catch {$newdbnet rename $oldname} er2]} {
                        puts "\[postgrt\] WARN rename new net to $oldname failed: $er2"
                    } else {
                        puts "\[postgrt\] renamed driver-side net to ${oldname}__pg_drv and port net to $oldname"
                    }
                }
            }
        }
        puts "\[postgrt\] buffered $nn (slew [format %.3f $sv]) with $full beside driver at [expr {int(round($dx))}],[expr {int(round($row_y))}]"
        incr inserted
    }
    puts "\[postgrt\] inserted $inserted low-slew buffers"
}

proc project_insert_hold_delays {} {
    set block [ord::get_db_block]
    set tech [ord::get_db_tech]
    set dbu 1000.0
    if {![catch {set dbu [expr {double([$tech getDbUnitsPerMicron])}]}]} {
        set dbu 1000.0
    }
    set endpoints {
        _78830_ _78386_ _78382_ _78343_ _78541_ _78389_
        _78208_ _78384_ _78581_ _78556_ _78129_ _76257_
        _78752_ _78750_ _76247_ _76253_ _78321_ _78545_
        _78485_ _78324_ _77589_ _78719_ _78573_ _78034_
    }
    set idx 0
    set inserted 0
    foreach ep $endpoints {
        set inst [$block findInst $ep]
        if {$inst eq "NULL" || $inst eq ""} {
            puts "\[postgrt\] WARN: hold endpoint $ep instance not found"
            incr idx
            continue
        }
        set pinname "${ep}/D"
        if {[catch {set pin [get_pins $pinname]} perr]} {
            puts "\[postgrt\] WARN: hold endpoint pin $pinname lookup failed: $perr"
            incr idx
            continue
        }
        if {[llength $pin] != 1} {
            puts "\[postgrt\] WARN: hold endpoint pin $pinname count [llength $pin]"
            incr idx
            continue
        }
        set it [$block findITerm $pinname]
        if {$it eq "NULL" || $it eq ""} {
            puts "\[postgrt\] WARN: hold endpoint iterm $pinname not found"
            incr idx
            continue
        }
        set bb [$it getBBox]
        set x [expr {0.5 * (double([$bb xMin]) + double([$bb xMax]))}]
        set y [expr {0.5 * (double([$bb yMin]) + double([$bb yMax]))}]
        set ok 1
        for {set stage 1} {$stage <= 2} {incr stage} {
            set bname "eco_hold_dly_${idx}_${stage}"
            set nname "eco_hold_net_${idx}_${stage}"
            if {[catch {set ret [insert_buffer -buffer_cell sg13cmos5l_dlygate4sd3_1 -load_pins $pin -buffer_name $bname -net_name $nname -location [list [expr {$x / $dbu}] [expr {$y / $dbu}]]]} err]} {
                puts "\[postgrt\] WARN: hold delay insert failed for $pinname stage $stage: $err"
                set ok 0
                break
            }
            incr inserted
        }
        if {$ok} {
            puts "\[postgrt\] hold delay inserted on $pinname at [format %.2f [expr {$x / $dbu}]] [format %.2f [expr {$y / $dbu}]]"
        }
        incr idx
    }
    puts "\[postgrt\] inserted $inserted hold delay cells on [llength $endpoints] hold-critical flop endpoints"
}

read_current_odb

set_propagated_clock [all_clocks]

set_dont_touch_objects

# set rc values
source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl

# (Re-)GRT and Estimate Parasitics
source $::env(SCRIPTS_DIR)/openroad/common/grt.tcl
project_postgrt_upgrade_small_cells
estimate_parasitics -global_routing

# Initialize OpenDP's grid before insert_buffer (otherwise insert_buffer's
# post-process legalization dereferences an uninitialized detail-placement
# grid and crashes).  This placement is already legalized; the call is a
# no-op placement pass.
source $::env(SCRIPTS_DIR)/openroad/common/dpl.tcl

project_buffer_high_slew_nets
project_insert_hold_delays

# Re-DPL and GRT
source $::env(SCRIPTS_DIR)/openroad/common/dpl.tcl
unset_dont_touch_objects
if { $::env(GRT_DESIGN_REPAIR_RUN_GRT) } {
    source $::env(SCRIPTS_DIR)/openroad/common/grt.tcl
}


write_views
