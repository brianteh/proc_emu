
Floorplanning Tips for 3 Macros

• Leave wide routing channels. Dual-port 32-bit SRAMs have high pin density (separate A/B data, address, write-enable, and bit-mask buses). Space the three macros at least 30–50 µm apart so the router does not hit congestion bottlenecks between them.
• Pin orientation. Place them so the pin edges face open standard-cell areas rather than facing directly into a narrow gap against a tile boundary or another macro's pin edge.
• Power grid (FP_PDN_MACRO_HOOKS). Make sure all three instance names are explicitly hooked up to VDD/VDDARRAY and VSS in your config.json (or wildcard-matched) so OpenLane/LibreLane generates power straps over each macro cleanly.
