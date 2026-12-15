"""
LibreLane plugin: DetailedRouting with an extra-argument string.

LibreLane's OpenROAD.DetailedRouting only passes -droute_end_iter,
-drc_report_iter_step and -or_seed 42 to detailed_route.  This subclass
uses the same LibreLane drt.tcl (copied to src/drt_opts.tcl) with one
addition: DRT_EXTRA_ARGS is split and appended to the detailed_route
argument list for the main run and the antenna-repair reruns.

Used to trial the TritonRoute pin-access / patch options that the g16-g22
cell-area congestion bottleneck points at:
  -min_access_points N
  -via_in_pin_bottom_layer L / -via_in_pin_top_layer L
  -via_access_layer L
  -clean_patches
  -disable_via_gen
"""
import os

from librelane.config import Variable
from librelane.steps import Step
from librelane.steps.openroad import DetailedRouting

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class OptionsDetailedRouting(DetailedRouting):
    id = "Project.DetailedRouting"
    name = "Detailed Routing (extra options)"

    config_vars = DetailedRouting.config_vars + [
        Variable(
            "DRT_EXTRA_ARGS",
            str,
            "Extra arguments appended to detailed_route (split on spaces).",
            default="",
        )
    ]

    def get_script_path(self):
        return os.path.join(HERE, "src", "drt_opts.tcl")
