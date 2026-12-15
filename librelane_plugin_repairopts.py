"""
LibreLane plugin: RepairDesignPostGPL with -max_fanout on repair_tie_fanout.

LibreLane's repair_design.tcl calls repair_tie_fanout without -max_fanout;
OpenROAD then clones a tie cell per sink (3,154 tiehi cells on this design).
src/repair_design_opts.tcl is the same script with `-max_fanout 16` added so
the single singleton tiehi from Project.Synthesis is cloned to a bounded
fanout tree instead of one cell per flop or one unbounded global net.
"""
import os

from librelane.steps import Step
from librelane.steps.openroad import RepairDesignPostGPL

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class OptionsRepairDesign(RepairDesignPostGPL):
    id = "Project.RepairDesign"
    name = "Repair Design (bounded tie fanout)"

    def get_script_path(self):
        return os.path.join(HERE, "src", "repair_design_opts.tcl")
