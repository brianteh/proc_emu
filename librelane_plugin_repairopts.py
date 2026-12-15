"""
LibreLane plugin: Project.RepairDesign -- post-GPL repair with the SRAM ECO
fixes (buf_1/inv_1 -> buf_2/inv_2 upsize and macro-pin-adjacent placement of
the macro-side eco buffers).  src/repair_design_opts.tcl is the stock
LibreLane repair_design.tcl with those two additions before DPL legalization.
"""
import os

from librelane.steps import Step
from librelane.steps.openroad import RepairDesignPostGPL

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class OptionsRepairDesign(RepairDesignPostGPL):
    id = "Project.RepairDesign"
    name = "Repair Design (ECO buffer upsize and macro pin placement)"

    def get_script_path(self):
        return os.path.join(HERE, "src", "repair_design_opts.tcl")
