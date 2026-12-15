"""
LibreLane plugin: use OpenROAD's CUGR global router instead of FastRoute.

Why: with GRT_ADJUSTMENT 0.0 the FastRoute guides put only ~7 % of their
demand on Metal4 (g18: M2 132k, M3 216k, M4 13k) because M2/M3 are cheap;
DRT then starts from ~100k cell-area M2/M3 shorts.  CUGR on the same g18
post-CTS database, same GRT_ADJUSTMENT 0.0, puts 34.9k demand on Metal4
(18.3 %, like sram_g12's 0.3-adjustment FastRoute guides) at a similar
total demand (388k vs 361k) and wirelength (3.39M vs 3.44M um), with 12
macro-crossing nets.  This step only swaps the global router invocation;
layer adjustments, routing layers, macro extension and the written guide
are unchanged.
"""
import os

from librelane.steps import Step
from librelane.steps.openroad import GlobalRouting

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class CugrGlobalRouting(GlobalRouting):
    id = "Project.GlobalRouting"
    name = "Global Routing (CUGR)"

    def get_script_path(self):
        return os.path.join(HERE, "src", "grt_cugr.tcl")
