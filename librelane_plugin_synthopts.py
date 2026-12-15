"""
LibreLane plugin: Yosys.Synthesis with hilomap -singleton (Project.Synthesis).

LibreLane's synthesize.py runs `hilomap -hicell ... -locell ...` without
-singleton, which in Yosys creates one tie cell per constant bit.  On this
design every no-reset flop's RESET_B is tied high, producing 3,148 tiehi
cells (each driving one flop) plus 6 more = 3,154 tie cells, ~7 % of all
stdcells and one extra net/pin each.  src/synthesize_opts.py is the stock
synthesize.py with -singleton added and DESIGN_REPAIR_TIE_FANOUT turned off
in config so OpenROAD's repair_tie_fanout does not re-expand it.
"""
import os

from librelane.steps import Step
from librelane.steps.pyosys import Synthesis

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class OptionsSynthesis(Synthesis):
    id = "Project.Synthesis"
    name = "Yosys Synthesis (singleton tie cells)"

    def get_script_path(self) -> str:
        return os.path.join(HERE, "src", "synthesize_opts.py")
