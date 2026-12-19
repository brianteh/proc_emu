"""
LibreLane plugin: Project.GlobalPlacementOpts -- global placement wrapper for
the three-engine SRAM layout.

Stock OpenROAD.GlobalPlacement runs routability-driven placement with RUDY
congestion estimates.  On the post-sram_g38 RTL increment (pair mode +
sticky overflow status) the RUDY loop stalled in a local congestion minimum
(~49 overflow, step 4) and left GRT with 100+ overflow tiles.  Evaluating
routability against the real global router (-routability_use_grt) with a
larger inflation budget walks out of that minimum and cuts the one-pass GRT
overflow by ~3.5x.  src/gpl_opts.tcl is the stock gpl.tcl script with those
two options appended.
"""
import os

from librelane.steps import Step
from librelane.steps.openroad import GlobalPlacement

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class OptionsGlobalPlacement(GlobalPlacement):
    id = "Project.GlobalPlacementOpts"
    name = "Global Placement (GRT routability + inflation budget)"

    def get_script_path(self):
        return os.path.join(HERE, "src", "gpl_opts.tcl")
