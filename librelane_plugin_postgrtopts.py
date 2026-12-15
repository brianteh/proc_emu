"""
LibreLane plugin: Project.PostGRTRepair -- global-routing design repair with
the SRAM slow-corner fixes.

Stock OpenROAD.RepairDesignPostGRT resizes drivers where a stronger library
cell exists.  On this design the remaining slow-corner max-slew nets are
driven by logic cells that have no stronger variant (a22oi_1, o21ai_1,
a221oi_1, nand3_1/nand4_1, xor/xnor...) and span very long global-route
wires.  src/repair_design_postgrt_opts.tcl runs repair_design with a 60 %
slew/cap margin, swaps any buf_1/inv_1 inserted by repair_design to
buf_2/inv_2, and then inserts one sg13cmos5l_buf_4 on every remaining net
whose GRT-estimated slew is above 40 % of its library max transition
threshold.  Insertion is placement-aware (midpoint of driver and loads in a
legal row) and the script re-legalizes with DPL and re-runs GRT before
writing views.
"""
import os

from librelane.steps import Step
from librelane.steps.openroad import RepairDesignPostGRT

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class OptionsPostGRTRepair(RepairDesignPostGRT):
    id = "Project.PostGRTRepair"
    name = "Post-GRT Repair (margin resize + low-slew buffers)"

    def get_script_path(self):
        return os.path.join(HERE, "src", "repair_design_postgrt_opts.tcl")
