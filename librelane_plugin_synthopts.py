"""
LibreLane plugin: Project.Synthesis -- stock Yosys synthesis followed by the
post-synthesis timing/DRC ECO in src/post_synth_eco.py.

The ECO (see src/post_synth_eco.py) upsizes buf_1/inv_1 to drive 2, buffers
the remaining long-slew nets, and puts three buffer stages on every SRAM
macro output bit so the 64 fF macro output-pin cap limit is met after
routing.  It fixes the slow-corner setup WNS (-2.81 -> +3.74 ns on the g32
routed SPEF) and the post-route max_cap/max_slew violations that the
default post-GRT repair steps (not run in Classic) would otherwise leave.
"""
import os
import sys

from librelane.steps import Step
from librelane.steps.pyosys import Synthesis

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class OptionsSynthesis(Synthesis):
    id = "Project.Synthesis"
    name = "Yosys Synthesis + post-synthesis ECO"

    def get_script_path(self) -> str:
        return os.path.join(HERE, "src", "synthesize_opts.py")

    def run(self, state_in, **kwargs):
        out_file = os.path.join(
            self.step_dir, f"{self.config['DESIGN_NAME']}.nl.v"
        )
        views_updates, metrics_updates = super().run(state_in, **kwargs)
        src_dir = os.path.join(HERE, "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        from post_synth_eco import transform_netlist

        stats = transform_netlist(out_file)
        print(f"[eco] post-synthesis ECO applied: {stats}")
        return views_updates, metrics_updates
