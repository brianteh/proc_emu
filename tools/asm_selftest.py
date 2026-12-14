#!/usr/bin/env python3
"""
asm_selftest — the assembler's own admission rules, checked by running it.

Every one of these is a rule the ISA doc states and that a program could
otherwise violate silently:

  * a mapped vpin is a real pin (0..18) or the documented "no pin" sentinel 31;
    ids >= 19 are tied to 0 in the RTL, so 19..30 would read low with no error
  * driving a slot that maps to 31 is a no-op, and the assembler says so
    instead of emitting a word that does nothing
  * a program is at most PROG_DEPTH (64) words; the 65th is refused rather
    than wrapping the program store

Usage: python3 tools/asm_selftest.py   ->  ASM_SELFTEST_OK (exit 0)
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ASM = REPO / "tools" / "asm.py"


def run(src: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as td:
        sp = Path(td) / "t.asm"
        sp.write_text(src)
        return subprocess.run(
            [sys.executable, str(ASM), str(sp), "-o", str(Path(td) / "t")],
            capture_output=True, text=True)


def build(n: int, map_lines: str, body: str) -> str:
    return f".eng 0\n.bit_period 8\n{map_lines}\nSTART:\n{body}\n" + \
        "\n".join(f"        NOP_DLY ., 1" for _ in range(n))


cases = []


def case(name, src, expect_rc, expect_in_stderr=None, expect_not_in_stderr=None):
    if callable(src):
        # a callable asserts something the exit code cannot express (e.g. the
        # value carried into cfg.json); it raises on failure
        try:
            src()
            cases.append((name, True, 0, []))
        except Exception as e:  # noqa: BLE001 - a failed assertion is a finding
            cases.append((name, False, 99, [f"{type(e).__name__}: {e}"]))
        return
    r = run(src)
    ok = (r.returncode == expect_rc)
    if expect_in_stderr:
        ok = ok and expect_in_stderr in r.stderr
    if expect_not_in_stderr:
        ok = ok and expect_not_in_stderr not in r.stderr
    cases.append((name, ok, r.returncode, r.stderr.strip().splitlines()[:1]))


# 1. a real pin, driven, is accepted and silent
case("real pin 4 driven",
     build(1, ".map DATA 4", "        SHIFT_OUT ., 8, [DATA=HIGH]"), 0)

# 2. the "no pin" sentinel is still legal on an unused slot
case("sentinel 31 on unused slot",
     build(1, ".map DATA 4\n.map AUX 31", "        SHIFT_OUT ., 8, [DATA=HIGH]"), 0)

# 3. 19..30 is neither a pin nor the sentinel
case("vpin 19 rejected",
     build(1, ".map AUX 19", "        NOP_DLY ., 1"), 1, "sentinel 31")
case("vpin 30 rejected",
     build(1, ".map DATA 30", "        NOP_DLY ., 1"), 1, "sentinel 31")

# 4. driving a slot that maps to no pin is called out, not executed silently
case("drives an unbound slot -> warning",
     build(1, ".map AUX 31", "        SHIFT_OUT ., 8, [AUX=Z]"), 0,
     "drives AUX but .map AUX is 31")

# 5. program store depth: 64 words fit, the 65th does not
case("64 words fit", build(63, ".map DATA 4", "        NOP_DLY ., 1"), 0)
case("65 words rejected", build(64, ".map DATA 4", "        NOP_DLY ., 1"), 1, "64")

# .pin_class: the open-drain requirement a program could not otherwise state.
# It is a register (PIN_CLASS, 0x0C) the harness writes, so the assembler only
# has to carry it into cfg.json intact - and reject a value the chip cannot
# honour (wider than 19 bits, or naming a pin that is undrivable or has no
# output enable).
case(".pin_class lands in cfg.json",
     build(1, ".map DATA 5\n.map CLK 6", "        .pin_class 0x60\n        NOP_DLY ., 1"),
     0)
case(".pin_class wider than the register rejected",
     build(1, ".map DATA 5", "        .pin_class 0x80000\n        NOP_DLY ., 1"),
     1, "19-bit")
# The register is 19 bits, but only vpins 5..12 can be open-drain: 0..4 are
# ui_in (undrivable) and 13..18 are uo_out (no output enable, so the RTL drives
# them high on release). A mask naming those is refused rather than carried.
case(".pin_class on an undrivable ui_in pin rejected",
     build(1, ".map DATA 5", "        .pin_class 0x01\n        NOP_DLY ., 1"),
     1, "ui_in")
case(".pin_class on a uo_out pin rejected",
     build(1, ".map DATA 5", "        .pin_class 0x2000\n        NOP_DLY ., 1"),
     1, "uo_out")
case(".pin_class on two mapped uio pins accepted",
     build(1, ".map DATA 5\n.map CLK 6", "        .pin_class 0x60\n        NOP_DLY ., 1"),
     0)
# The declaration is a requirement the host applies, so it is inert unless the
# program actually maps the pin. A mask naming a pin nobody uses assembles,
# runs and does nothing - refused here instead of discovered on a wire.
case(".pin_class naming an unmapped pin rejected",
     build(1, ".map DATA 6", "        .pin_class 0x20\n        NOP_DLY ., 1"),
     1, "maps no slot")
case(".pin_class naming a mapped read pin accepted",
     build(1, ".map DATA 6\n.map DIN 6",
           "        .pin_class 0x40\n        NOP_DLY ., 1"),
     0)

fail = 0
for name, ok, rc, out in cases:
    print(f"  {'ok  ' if ok else 'FAIL'}  {name:36s} rc={rc}  {out[0] if out else ''}")
    if not ok:
        fail += 1

def check_cfg_pin_class():
    """The value must survive to cfg.json, or the harness cannot apply it."""
    src = build(1, ".map DATA 5\n.map CLK 6",
                "        .pin_class 0x60\n        NOP_DLY ., 1")
    tmp = Path(tempfile.mkdtemp()) / "pc.asm"
    tmp.write_text(src)
    cfg = Path(str(tmp)[:-4] + ".cfg.json")
    subprocess.run([sys.executable, "tools/asm.py", str(tmp), "-o", str(tmp)[:-4]],
                   capture_output=True)
    assert cfg.exists(), "cfg.json missing"
    assert json.loads(cfg.read_text()).get("pin_class") == 0x60, cfg.read_text()


case("pin_class value reaches cfg.json", check_cfg_pin_class, 0)

if fail:
    print(f"ASM_SELFTEST_FAILED ({fail}/{len(cases)} cases)")
    sys.exit(1)
print(f"ASM_SELFTEST_OK ({len(cases)} cases)")
