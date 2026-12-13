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

fail = 0
for name, ok, rc, out in cases:
    print(f"  {'ok  ' if ok else 'FAIL'}  {name:36s} rc={rc}  {out[0] if out else ''}")
    if not ok:
        fail += 1

if fail:
    print(f"ASM_SELFTEST_FAILED ({fail}/{len(cases)} cases)")
    sys.exit(1)
print(f"ASM_SELFTEST_OK ({len(cases)} cases)")
