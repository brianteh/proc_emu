#!/usr/bin/env python3
"""
pe_asm — assembler for the protocol-emulator 32-bit microcode ISA (docs/ISA.md).

Word layout:
    [31:28] OPCODE   [27:23] COND   [22:15] TARGET   [14:7] IMM   [6:0] SIDE_SET

Timed delays (COND=TIMER_EXPIRED) are quantized in HALF-BIT units:
a full bit period is IMM=2, a half bit is IMM=1 (see docs/ISA.md).

Usage:
    python tools/asm.py programs/uart_tx.asm -o build/uart_tx
Produces: <out>.hex ($readmemh), <out>.bin (big-endian words for the host
loader), <out>.lst (listing) and <out>.cfg.json (config-register blob).

Syntax:
    ; comment
    LABEL:  MNEM  target|., imm[, COND][, [DATA=0, CLK=TOG, AUX=Z, REBASE]]
    .bit_period <cycles>          ; config: full-bit period in 60 MHz cycles
    .map DATA|CLK|AUX|DIN|CIN|AIN <vpin 0..18|31=no-pin>
    .eng <0..3>                   ; which engine slice this file targets

Side-set keys:  DATA/CLK: LOW, HIGH, TOG ;  AUX: LOW, HIGH, Z ;  REBASE
"""

import argparse
import json
import re
import sys
from pathlib import Path

PROG_DEPTH = 64  # src/pe_engine.v PROG_DEPTH / src/pe_top.v PROG_DEPTH

OPCODES = {
    "NOP_DLY": 0x0, "WAIT_COND": 0x1, "SET_PINS": 0x2, "SHIFT_OUT": 0x3,
    "SHIFT_IN": 0x4, "SHIFT_IO": 0x5, "SHIFT_IMM": 0x6, "POP_TX": 0x7,
    "PUSH_RX": 0x8, "CRC_OP": 0x9, "MATCH": 0xA, "LOAD_CNT": 0xB,
    "DEC_JNZ": 0xC, "BR_BIT": 0xD, "FLAG_SYNC": 0xE, "HALT_IRQ": 0xF,
}

CONDS = {
    "ALWAYS": 0x00, "NEVER": 0x01,
    "DATA_IN_1": 0x02, "DATA_IN_0": 0x03, "DATA_RISE": 0x04, "DATA_FALL": 0x05,
    "CLK_IN_1": 0x06, "CLK_IN_0": 0x07, "CLK_RISE": 0x08, "CLK_FALL": 0x09,
    "AUX_IN_1": 0x0A, "AUX_IN_0": 0x0B, "AUX_RISE": 0x0C, "AUX_FALL": 0x0D,
    "USB_SE0": 0x0E, "TX_EMPTY": 0x0F, "TX_NOT_EMPTY": 0x10,
    "RX_FULL": 0x11, "RX_NOT_FULL": 0x12, "CRC_OK": 0x13, "STUFF_ERR": 0x14,
    "TIMER_EXPIRED": 0x15,
}

PIN_ACTIONS = {"HOLD": 0b00, "LOW": 0b01, "HIGH": 0b10, "TOG": 0b11, "Z": 0b11}

SIDE_KEYS = {"DATA": 0, "TX": 0, "CLK": 2, "AUX": 4, "CS": 4}

IMM_RE = re.compile(r"^(?:-?(?:0[xX][0-9a-fA-F]+|\d+)|'.*')$")

DEFAULT_COND = {
    "NOP_DLY": "ALWAYS", "WAIT_COND": None, "SET_PINS": "ALWAYS",
    "SHIFT_OUT": "ALWAYS", "SHIFT_IN": "ALWAYS", "SHIFT_IO": "ALWAYS",
    "SHIFT_IMM": "ALWAYS", "POP_TX": "ALWAYS", "PUSH_RX": "ALWAYS",
    "CRC_OP": "ALWAYS", "MATCH": "ALWAYS", "LOAD_CNT": "ALWAYS",
    "DEC_JNZ": None, "BR_BIT": "ALWAYS", "FLAG_SYNC": "ALWAYS",
    "HALT_IRQ": "ALWAYS",
}


class AsmError(Exception):
    pass


def parse_int(tok: str) -> int:
    tok = tok.strip()
    if tok.startswith("'") and tok.endswith("'"):
        return ord(tok[1:-1])
    try:
        v = int(tok, 0)
    except ValueError:
        raise AsmError(f"bad literal: {tok}")
    if not 0 <= v <= 255:
        raise AsmError(f"IMM out of range 0..255: {tok}")
    return v


def parse_sideset(bracketed: str, used: set[str] | None = None) -> int:
    inner = bracketed.strip()[1:-1]
    val = 0
    for tok in inner.split(","):
        tok = tok.strip().upper()
        if not tok:
            continue
        if tok == "REBASE":
            val |= 1 << 6
            continue
        if "=" not in tok:
            raise AsmError(f"bad side-set token '{tok}' (expected KEY=ACTION or REBASE)")
        k, v = tok.split("=", 1)
        k = k.strip().upper()
        v = v.strip().upper()
        if k not in SIDE_KEYS:
            raise AsmError(f"unknown side-set pin '{k}'")
        if v not in PIN_ACTIONS:
            raise AsmError(f"unknown pin action '{v}'")
        if used is not None:
            used.add(k)
        val |= PIN_ACTIONS[v] << SIDE_KEYS[k]
    return val


class Program:
    def __init__(self):
        self.words: list[int] = []
        self.labels: dict[str, int] = {}
        self.pending: list[tuple[int, str, str]] = []  # (index, field, label)
        self.cfg = {"eng": 0, "bit_period": 0, "codec": 0,
                    "crc_poly": 0, "crc_ctrl": 0, "crc_resid": 0,
                    "chain": 0, "pin_class": 0,
                    "map": {"DATA": 31, "CLK": 31, "AUX": 31,
                            "DIN": 31, "CIN": 31, "AIN": 31}}
        self.listing: list[str] = []
        self.used_side_keys: set[str] = set()


def strip_comment(line: str) -> str:
    out = []
    for ch in line:
        if ch == ";":
            break
        out.append(ch)
    return "".join(out)


def split_args(rest: str):
    """Split on commas, keeping bracketed side-sets intact."""
    args, depth, cur = [], 0, []
    for ch in rest:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        if ch == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur:
        args.append("".join(cur).strip())
    return [a for a in args if a]


def assemble(path: Path) -> Program:
    p = Program()
    raw = []
    for lineno, line in enumerate(path.read_text().splitlines(), 1):
        text = strip_comment(line).strip()
        if not text:
            continue
        raw.append((lineno, text))

    # --- pass 1: sizes, labels, config ---
    for lineno, text in raw:
        if text.startswith("."):
            handle_directive(p, text, lineno)
            continue
        label = None
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", text)
        if m:
            label, text = m.group(1), m.group(2).strip()
        if label is not None:
            if label in p.labels:
                raise AsmError(f"line {lineno}: duplicate label {label}")
            p.labels[label] = len(p.words)
        if not text:
            continue
        mnem = text.split()[0].upper()
        if mnem not in OPCODES:
            raise AsmError(f"line {lineno}: unknown mnemonic '{mnem}'")
        p.words.append(None)  # placeholder
        p.listing.append(f"{len(p.words)-1:04X}  {lineno:4d}  {text}")
        p.pending.append((len(p.words) - 1, lineno, text))

    # --- pass 2: encode ---
    # .chain is a readable alias for CODEC_CFG[9]; apply it after all
    # directives so it works regardless of source order
    if p.cfg.get("chain"):
        p.cfg["codec"] |= 0x200
    for idx, lineno, text in p.pending:
        encode(p, idx, text, lineno)

    for i, w in enumerate(p.words):
        if w is None:
            raise AsmError(f"internal: word {i} not encoded")
    validate_chain(p)
    check_pin_class(p)
    check_unbound(p, path)
    return p


def check_pin_class(p: Program):
    """A declared open-drain pin must be a pin the program actually maps.

    `.pin_class` is a requirement the host applies before start, so it is
    inert unless it names a vpin the program drives or reads. A mask naming
    some other pin assembles, loads, runs, and does nothing - and a test that
    only writes 0x0C itself will never notice, because it never consults the
    declaration. Cheap to refuse, expensive to discover on a wire.
    """
    mask = p.cfg.get("pin_class", 0)
    if not mask:
        return
    mapped = {v for v in p.cfg["map"].values() if v != 31}
    unused = [vp for vp in range(19) if (mask >> vp) & 1 and vp not in mapped]
    if unused:
        raise AsmError(
            "pin_class names vpin(s) " + ", ".join(str(v) for v in unused)
            + " but the program maps no slot to "
            + ("that pin" if len(unused) == 1 else "those pins")
            + ": the host would configure open-drain on a line this program "
            + "never touches. Map the pin, or drop the bit from .pin_class")


def check_unbound(p: Program, path: Path):
    """Warn when a program drives a pin that maps to no pin.

    `.map AUX 31` on an unused slot is the documented way to say "nothing
    here". Driving that slot is a silent no-op: the RTL ties ids >= 19 to 0,
    so the program still assembles, still simulates, and simply never moves a
    pin. DATA/CLK/AUX are the slots a side-set can name; DIN/CIN/AIN are read
    through IN_MAP and are not checked here.
    """
    for key in sorted(p.used_side_keys):
        if p.cfg["map"].get(key) == 31:
            print(f"asm: warning: {path.name} drives {key} but .map {key} is 31 "
                  f"(no pin) -- that side-set has no effect", file=sys.stderr)


def handle_directive(p: Program, text: str, lineno: int):
    parts = text.split()
    d = parts[0].lower()
    if d == ".bit_period":
        bp = int(parts[1], 0)
        if not 1 <= bp <= 65535:
            raise AsmError(f"line {lineno}: bit_period out of range")
        p.cfg["bit_period"] = bp
    elif d == ".codec":
        p.cfg["codec"] = int(parts[1], 0) & 0xFFFF
    elif d == ".crc_poly":
        p.cfg["crc_poly"] = int(parts[1], 0) & 0xFFFF
    elif d == ".crc_ctrl":
        p.cfg["crc_ctrl"] = int(parts[1], 0) & 0xFFFF
    elif d == ".crc_resid":
        p.cfg["crc_resid"] = int(parts[1], 0) & 0xFFFF
    elif d == ".chain":
        p.cfg["chain"] = 1 if int(parts[1], 0) else 0
    elif d == ".pin_class":
        # One bit per vpin: bit i set means vpin i is open-drain (driving high
        # releases instead of driving), which is what an I2C, PS/2, 1-Wire or
        # MDIO line needs. The class is a register (PIN_CLASS, 0x0C) that no
        # program instruction can write, so the HOST must write it after load
        # (the loader does not); this directive only carries the requirement
        # into cfg.json so a loader or a test can apply it.
        #
        # Only vpins 5..12 (uio) can implement open-drain. 0..4 are ui_in
        # inputs the top cannot drive at all (raw[vp] = ui_in[vp+3], and a
        # drive is reported as a pin conflict). 13..18 are uo_out, which has
        # no output enable: with the class bit set the RTL drives them HIGH on
        # release (src/pe_top.v:640-655), so the pin fights the bus instead of
        # letting go. Accepting those masks would be a silent lie - the exact
        # failure a 1-Wire or MDIO program documents as "release the line".
        pc = int(parts[1], 0)
        if not (0 <= pc <= 0x7FFFF):
            raise AsmError(
                f"line {lineno}: pin_class 0x{pc:X} does not fit the 19-bit "
                f"register (0..0x7FFFF)")
        if pc & 0x1F:
            raise AsmError(
                f"line {lineno}: pin_class names vpins 0..4, which are ui_in "
                f"inputs the top cannot drive; open-drain needs a uio pin "
                f"(vpins 5..12)")
        if pc & 0x7E000:
            raise AsmError(
                f"line {lineno}: pin_class names vpins 13..18, which are "
                f"uo_out and have no output enable: the RTL drives them high "
                f"on release, so they cannot be open-drain; use vpins 5..12")
        p.cfg["pin_class"] = pc
    elif d == ".map":
        slot = parts[1].upper()
        if slot not in p.cfg["map"]:
            raise AsmError(f"line {lineno}: unknown map slot '{parts[1]}'")
        vp = int(parts[2], 0)
        # 0..18 are the chip's pins (ui_in[3..7], uio[0..7], uo_out[2..7]);
        # 31 is the documented "no pin" sentinel. Anything 19..30 is neither,
        # and the RTL ties ids >= 19 to 0, so it would silently read low.
        if vp != 31 and not (0 <= vp <= 18):
            raise AsmError(
                f"line {lineno}: vpin {vp} is not a pin (0..18) and is not "
                f"the 'no pin' sentinel 31")
        p.cfg["map"][slot] = vp
    elif d == ".eng":
        p.cfg["eng"] = int(parts[1], 0)
    else:
        raise AsmError(f"line {lineno}: unknown directive '{d}'")


SHIFT_LIKE_OPS = (0x3, 0x4, 0x5, 0x6)   # OUT, IN, IO, IMM


def is_shift_like(w: int) -> bool:
    op = (w >> 28) & 0xF
    imm = (w >> 7) & 0xFF
    return op in SHIFT_LIKE_OPS or (op == 0x9 and (imm & 3) == 1)


def validate_chain(p: Program):
    """Admission control for CODEC_CFG[9] (packet chaining).

    Two consecutive shift-like instructions hand over at the completion
    tick, so the earlier one's branch fields are bypassed: it must be
    unconditional and sequential. A 1-bit chained shift cannot hand over
    without an extra tick, so it is refused.
    """
    if not (p.cfg["codec"] & 0x200):
        return
    for i, w in enumerate(p.words):
        if i + 1 >= len(p.words):
            break
        if not (is_shift_like(w) and is_shift_like(p.words[i + 1])):
            continue
        cond = (w >> 23) & 0x1F
        target = (w >> 15) & 0xFF
        if cond != 0:
            raise AsmError(
                f"word {i}: a chained shift must use COND=ALWAYS "
                f"(its successor starts at the completion tick)")
        if target != i + 1:
            raise AsmError(
                f"word {i}: a chained shift must target PC+1 (sequential)")
        op = (w >> 28) & 0xF
        imm = (w >> 7) & 0xFF
        # SHIFT_IMM always shifts 8 bits; its IMM is the literal, not a count
        if op in (0x3, 0x4, 0x5) and (32 if imm == 0 else imm) <= 1:
            raise AsmError(
                f"word {i}: a chained shift needs a count > 1")


def encode(p: Program, idx: int, text: str, lineno: int):
    parts = text.split(None, 1)
    mnem = parts[0].upper()
    args = split_args(parts[1]) if len(parts) > 1 else []

    op = OPCODES[mnem]
    cond_name = DEFAULT_COND[mnem]
    sideset = 0
    imm = 0

    # pull out side-set (bracketed arg)
    pos_args = []
    for a in args:
        if a.startswith("["):
            if mnem == "SET_PINS":
                raise AsmError(f"line {lineno}: SET_PINS takes no side-set (use IMM bits)")
            sideset = parse_sideset(a, p.used_side_keys)
        else:
            pos_args.append(a)

    # target
    if mnem in ("SET_PINS",):
        if not pos_args:
            raise AsmError(f"line {lineno}: SET_PINS needs target and IMM")
    if mnem == "SHIFT_IMM":
        # SHIFT_IMM takes only IMM (target is PC+1)
        pass
    elif mnem not in ():
        if not pos_args:
            raise AsmError(f"line {lineno}: {mnem} needs a target")
    target_tok = None
    if mnem not in ("SHIFT_IMM",):
        target_tok = pos_args.pop(0) if pos_args else "."

    # imm
    if mnem == "SHIFT_IMM" and pos_args and pos_args[0] == ".":
        pos_args.pop(0)   # optional placeholder target (always PC+1)
    if pos_args:
        imm = parse_int(pos_args.pop(0))
    elif mnem not in ("HALT_IRQ",):
        if mnem in ("SHIFT_OUT", "SHIFT_IN", "SHIFT_IO", "POP_TX", "WAIT_COND",
                    "NOP_DLY", "LOAD_CNT", "MATCH", "CRC_OP", "BR_BIT",
                    "FLAG_SYNC", "SET_PINS"):
            raise AsmError(f"line {lineno}: {mnem} needs an IMM")

    # optional cond
    if pos_args:
        c = pos_args.pop(0).upper()
        if c not in CONDS:
            raise AsmError(f"line {lineno}: unknown COND '{c}'")
        cond_name = c
    if cond_name is None:
        raise AsmError(f"line {lineno}: {mnem} requires an explicit COND")

    cond = CONDS[cond_name]

    # validate per-opcode imm use
    if mnem in ("SHIFT_OUT", "SHIFT_IN", "SHIFT_IO") and imm > 32:
        raise AsmError(f"line {lineno}: shift count out of range 0..32 (0=>32)")

    # timing-admission control: a TIMED delay is ISSUE-TO-ISSUE and the
    # engine's natural dispatch spacing is 2 cycles, so a timed delay
    # must be at least 2 (and expressible): (IMM * BIT_PERIOD) >> 1 >= 2.
    if cond_name == "TIMER_EXPIRED" and p.cfg["bit_period"] > 0:
        d = (imm * p.cfg["bit_period"]) >> 1
        if d < 2:
            raise AsmError(
                f"line {lineno}: timed delay too short to schedule: "
                f"IMM={imm} x BIT_PERIOD={p.cfg['bit_period']} gives D={d} "
                f"(needs >= 2); the loop cannot meet its own timing")

    # resolve target
    target = 0
    if target_tok is not None:
        if target_tok == ".":
            target = idx + 1
        elif target_tok in p.labels:
            target = p.labels[target_tok]
        else:
            try:
                target = int(target_tok, 0)
            except ValueError:
                raise AsmError(f"line {lineno}: unknown label '{target_tok}'")
    else:
        # no target operand (SHIFT_IMM): sequential flow. TARGET must be
        # PC+1 so the universal "TARGET if COND else PC+1" branch rule
        # cannot send the program back to address 0.
        target = idx + 1

    word = (op << 28) | (cond << 23) | (target << 15) | (imm << 7) | sideset
    if not 0 <= target <= 255:
        raise AsmError(f"line {lineno}: TARGET out of range: {target}")
    p.words[idx] = word

    # annotate listing
    ss = ""
    if sideset:
        ss = " side=" + format(sideset, "07b")
    p.listing[idx] = (
        f"{idx:04X}  op={mnem:<9} cond={cond_name:<13} tgt={target:3d} "
        f"imm={imm:3d}{ss}\n      {p.listing[idx]}"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("-o", "--out", required=True)
    args = ap.parse_args()

    src = Path(args.src)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    p = assemble(src)

    # The program stores are 64 words (pe_engine.PROG_DEPTH, pe_top). There is
    # no trap on overflow: a 65th word wraps in the store and the program
    # misbehaves tens of cycles later, far from the cause. Refuse it here.
    if len(p.words) > PROG_DEPTH:
        raise SystemExit(
            f"{src}: {len(p.words)} words exceed the {PROG_DEPTH}-word program "
            f"store; the engine would wrap. Shorten the program or change "
            f"PROG_DEPTH in src/pe_engine.v and src/pe_top.v together.")
    if len(p.words) > PROG_DEPTH - 4:
        print(f"asm: warning: {src} uses {len(p.words)}/{PROG_DEPTH} words",
              file=sys.stderr)

    # .hex — $readmemh, 8 hex digits per word, depth-padded to multiple of 16
    depth = ((len(p.words) + 15) // 16) * 16
    with open(out.with_suffix(".hex"), "w") as f:
        for i in range(depth):
            w = p.words[i] if i < len(p.words) else 0
            f.write(f"{w:08x}\n")

    # .bin — big-endian 32-bit words for the RP2350 loader
    with open(out.with_suffix(".bin"), "wb") as f:
        for w in p.words:
            f.write(w.to_bytes(4, "big"))

    # .cfg.json — config-register blob for the loader/testbench
    with open(out.with_suffix(".cfg.json"), "w") as f:
        json.dump(p.cfg, f, indent=2)

    # .lst — listing
    with open(out.with_suffix(".lst"), "w") as f:
        f.write(f"; {src} — {len(p.words)} words\n")
        f.write(f"; cfg: {json.dumps(p.cfg)}\n\n")
        f.write("\n".join(p.listing) + "\n")

    print(f"{src}: {len(p.words)} words -> {out}.hex/.bin/.cfg.json/.lst")


if __name__ == "__main__":
    try:
        main()
    except AsmError as e:
        print(f"asm error: {e}", file=sys.stderr)
        sys.exit(1)
