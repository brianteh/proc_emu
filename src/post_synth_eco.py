"""Post-synthesis timing/DRC ECO for the SRAM variant netlist.

Applied by Project.Synthesis after Yosys writes tt_um_protoemu.nl.v.

1. Upsize every sg13cmos5l_buf_1 -> buf_2 and inv_1 -> inv_2.  With the
   routed SPEF this moves slow-corner setup WNS from -2.81 ns to +3.74 ns,
   clears the buf_1 max_cap/max_slew violations, and has no extra cells.
   One long output-port net driver is also upsized (nor3_1 -> nor3_2).

2. Buffer the long nets that still violate max slew after (1): the
   point-to-point logic nets with weak drivers and all macro address,
   control and data inputs (A/B ADDR, A/B MEN/REN/WEN, A/B DIN), using
   sg13cmos5l_buf_4/8 as the new driver.  The macro-side input buffers are
   placed next to their macro pins by Project.RepairDesign.

3. Three-stage buffer every SRAM macro A_DOUT/B_DOUT bit net (3 macros x
   64 bits).  The macro output pin has a 64 fF max_cap limit and the routed
   nets reach 70-104 fF; three buf_4 stages plus macro-pin-adjacent placement
   of the first stage keep the macro-side wire well under the limit.
"""
import re
import sys

BUF_SMALL = "sg13cmos5l_buf_2"
BUF_MED = "sg13cmos5l_buf_4"
BUF_BIG = "sg13cmos5l_buf_8"

LOGIC_BUFFER_NETS = [
    "_24271_",
    "_21857_",
    "_07745_",
    "_02967_",
    "_08754_",
    "_21861_",
    "_11660_",
    "_34730_",
    "_07550_",
    "_03673_",
    # residual weak nor4_1 point-to-point nets observed on sram_g33
    "_11610_",
    "_34560_",
]

# weak -> strong library drive pairs (all cells that exist in the stdcell LEF)
UPSIZE_PAIRS = {
    "sg13cmos5l_a21o_1": "sg13cmos5l_a21o_2",
    "sg13cmos5l_a21oi_1": "sg13cmos5l_a21oi_2",
    "sg13cmos5l_and2_1": "sg13cmos5l_and2_2",
    "sg13cmos5l_and3_1": "sg13cmos5l_and3_2",
    "sg13cmos5l_and4_1": "sg13cmos5l_and4_2",
    "sg13cmos5l_mux2_1": "sg13cmos5l_mux2_2",
    "sg13cmos5l_nand2_1": "sg13cmos5l_nand2_2",
    "sg13cmos5l_nand2b_1": "sg13cmos5l_nand2b_2",
    "sg13cmos5l_nor2_1": "sg13cmos5l_nor2_2",
    "sg13cmos5l_nor2b_1": "sg13cmos5l_nor2b_2",
    "sg13cmos5l_nor3_1": "sg13cmos5l_nor3_2",
    "sg13cmos5l_nor4_1": "sg13cmos5l_nor4_2",
    "sg13cmos5l_or2_1": "sg13cmos5l_or2_2",
    "sg13cmos5l_or3_1": "sg13cmos5l_or3_2",
    "sg13cmos5l_or4_1": "sg13cmos5l_or4_2",
}

# fixed library pins that are outputs (everything else is a load)
OUTPUT_PINS = {"X", "Y", "Q", "Q_N", "L_HI", "L_LO"}
MACRO_OUTPUT_PORTS = {"A_DOUT", "B_DOUT"}


def _tie_output_nets(text):
    """Nets driven by sg13cmos5l_tiehi/tielo cells (singleton constant nets).

    Yosys hilomap -singleton turns every constant into one tiehi/tielo cell
    output net; those nets must stay unbuffered here so Project.RepairDesign
    can build the spatial tie buffer tree over all constant loads.  Buffering
    the shared tie net as a "macro data input" would move all BIST/BM/constant
    macro pins onto one huge-fanout eco net.
    """
    out = set()
    for m in re.finditer(
        r"\bsg13cmos5l_tie(?:hi|lo)\s+\S+\s*\((.*?)\n\s*\);", text, re.S
    ):
        pm = re.search(
            r"\.(?:L_HI|L_LO)\(\s*(\\\S+|[A-Za-z_][A-Za-z0-9_]*)\s*\)",
            m.group(1),
        )
        if pm:
            out.add(pm.group(1))
    return out

CELL_RE = re.compile(
    r"(?m)^([ \t]*)(sg13cmos5l_\w+|RM_IHPSG13_2P_256x32_c2_bm_bist)([ \t]+)(\\\S+|\S+)([ \t]*\()(.*?)(\n[ \t]*\);)",
    re.S,
)
PIN_RE = re.compile(r"\.(\w+)\(\s*([^()]*?)\s*\)", re.S)


def _token_re(net):
    if net.startswith("\\"):
        return re.compile(re.escape(net) + r"(?=\s|[,}\)]|$)")
    return re.compile(r"(?<![A-Za-z0-9_])" + re.escape(net) + r"(?![A-Za-z0-9_])")


def _fmt(net):
    return net + " " if net.startswith("\\") else net


def _collect_macro_nets(text):
    out_nets = []
    addr_nets = []
    ctrl_nets = []
    din_nets = []
    for m in re.finditer(
        r"RM_IHPSG13_2P_256x32_c2_bm_bist\s+(\\\S+)\s*\((.*?)\n[ \t]*\);",
        text,
        re.S,
    ):
        body = m.group(2)
        pins = {pm.group(1): pm.group(2) for pm in PIN_RE.finditer(body)}
        for port in ("A_DOUT", "B_DOUT"):
            expr = pins.get(port, "")
            for tok in re.findall(r"\\\S+", expr):
                out_nets.append(tok)
        for port in ("A_DIN", "B_DIN"):
            expr = pins.get(port, "")
            # drop Verilog constants before tokenizing
            expr = re.sub(r"\d+'[bh][0-9a-fA-FxXzZ_]+", "", expr)
            for tok in re.findall(r"\\\S+|[A-Za-z_][A-Za-z0-9_]*", expr):
                if tok not in ("A_DIN", "B_DIN"):
                    din_nets.append(tok)
        for port in ("A_ADDR", "B_ADDR"):
            expr = pins.get(port, "")
            for tok in re.findall(r"\\\S+", expr):
                addr_nets.append(tok)
        for port in ("A_MEN", "A_REN", "A_WEN", "B_MEN", "B_REN", "B_WEN"):
            expr = pins.get(port, "").strip()
            if expr and not expr.startswith("1'b"):
                for tok in re.findall(r"\\\S+|[A-Za-z_][A-Za-z0-9_]*", expr):
                    if tok not in ("A_MEN", "A_REN", "A_WEN", "B_MEN", "B_REN", "B_WEN"):
                        ctrl_nets.append(tok)
    # preserve order, unique
    def uniq(seq):
        seen = set()
        res = []
        for x in seq:
            if x not in seen:
                seen.add(x)
                res.append(x)
        return res
    return uniq(out_nets), uniq(addr_nets), uniq(ctrl_nets), uniq(din_nets)


def _top_output_nets(text):
    nets = set()
    for m in re.finditer(
        r"(?m)^\s*output\s+(?:\[\s*(\d+)\s*:\s*(\d+)\s*\]\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*;",
        text,
    ):
        msb, lsb, name = m.groups()
        if msb is not None:
            for i in range(int(lsb), int(msb) + 1):
                nets.add(f"{name}[{i}]")
        else:
            nets.add(name)
    return nets


def transform_netlist(path):
    text = open(path, encoding="utf8").read()

    # 1. global drive-strength upsizing
    text = re.sub(r"\bsg13cmos5l_buf_1\b", BUF_SMALL, text)
    text = re.sub(r"\bsg13cmos5l_inv_1\b", "sg13cmos5l_inv_2", text)

    # upsize weak logic gates that directly drive top-level output ports
    out_nets = _top_output_nets(text)
    out_drivers = []  # (master, inst, new_master)
    if out_nets:
        for cm in CELL_RE.finditer(text):
            master = cm.group(2)
            new_master = UPSIZE_PAIRS.get(master)
            if not new_master:
                continue
            body = cm.group(6)
            for pm in PIN_RE.finditer(body):
                pn, expr = pm.group(1), pm.group(2).strip()
                if pn in OUTPUT_PINS and expr in out_nets:
                    out_drivers.append((master, cm.group(4), new_master))
                    break
    for old, inst, new in out_drivers:
        pat = re.compile(
            r"(?m)^([ \t]*)" + re.escape(old) + r"([ \t]+" + re.escape(inst) + r"[ \t]*\()"
        )
        text, n = pat.subn(r"\1" + new + r"\2", text)
        if n != 1:
            raise RuntimeError(f"output upsize: expected 1 {inst}, got {n}")

    macro_dout, macro_addr, macro_ctrl, macro_din = _collect_macro_nets(text)
    # Keep singleton tie-cell nets out of the macro Data/Address/Control
    # buffer insertion (they are split by the RepairDesign tie tree instead).
    tie_nets = _tie_output_nets(text)
    if tie_nets:
        print(f"[eco] shared tie nets skipped: {sorted(tie_nets)}")
    macro_dout = [n for n in macro_dout if n not in tie_nets]
    macro_addr = [n for n in macro_addr if n not in tie_nets]
    macro_ctrl = [n for n in macro_ctrl if n not in tie_nets]
    macro_din = [n for n in macro_din if n not in tie_nets]
    single_buffers = []  # (net, celltype)
    for n in LOGIC_BUFFER_NETS:
        if n in tie_nets:
            continue
        # only buffer nets that actually exist in this synthesized netlist
        # (driver + at least one load); net names shift when RTL changes.
        if len(_token_re(n).findall(text)) >= 2:
            single_buffers.append((n, BUF_MED))
    for n in macro_ctrl:
        single_buffers.append((n, BUF_BIG))
    for n in macro_addr:
        single_buffers.append((n, BUF_MED))
    for n in macro_din:
        single_buffers.append((n, BUF_MED))

    # net -> map of load net replacement; macro_dout gets 2 stages
    load_map = {}
    new_wires = []
    new_cells = []
    counter = 0

    def next_name(prefix):
        nonlocal counter
        counter += 1
        return f"{prefix}{counter}"

    for net in macro_dout:
        mid1 = next_name("eco_mid_")
        mid2 = next_name("eco_mid_")
        out = next_name("eco_net_")
        b1 = next_name("eco_buf_")
        b2 = next_name("eco_buf_")
        b3 = next_name("eco_buf_")
        new_wires.extend([mid1, mid2, out])
        new_cells.append(
            f"  {BUF_MED} {b1} (\n    .A({_fmt(net)}),\n    .X({mid1})\n  );"
        )
        new_cells.append(
            f"  {BUF_MED} {b2} (\n    .A({mid1}),\n    .X({mid2})\n  );"
        )
        new_cells.append(
            f"  {BUF_MED} {b3} (\n    .A({mid2}),\n    .X({out})\n  );"
        )
        load_map[net] = out

    for net, celltype in single_buffers:
        out = next_name("eco_net_")
        b = next_name("eco_buf_")
        new_wires.append(out)
        new_cells.append(
            f"  {celltype} {b} (\n    .A({_fmt(net)}),\n    .X({out})\n  );"
        )
        load_map[net] = out

    compiled = {net: _token_re(net) for net in load_map}

    # apply load replacements inside cell pin expressions
    edits = []
    for m in CELL_RE.finditer(text):
        master = m.group(2)
        body = m.group(6)
        body_off = m.start(6)
        parts = []
        last = 0
        changed = False
        for pm in PIN_RE.finditer(body):
            pn = pm.group(1)
            expr = pm.group(2)
            is_out = pn in OUTPUT_PINS or (
                master.startswith("RM_") and pn in MACRO_OUTPUT_PORTS
            )
            new_expr = expr
            if not is_out:
                for net, repl in load_map.items():
                    rx = compiled[net]
                    if rx.search(new_expr):
                        new_expr = rx.sub(repl, new_expr)
            if new_expr != expr:
                # replace inside expr (positions relative to body)
                es, ee = pm.span(2)
                parts.append((es, ee, new_expr))
                changed = True
        if changed:
            new_body = body
            for es, ee, ne in sorted(parts, reverse=True):
                new_body = new_body[:es] + ne + new_body[ee:]
            edits.append((body_off, body_off + len(body), new_body))
    for s, e, nb in sorted(edits, reverse=True):
        text = text[:s] + nb + text[e:]

    # add wire declarations just before first cell instance
    first = CELL_RE.search(text)
    if not first:
        raise RuntimeError("no cells found in netlist")
    wire_text = "".join(f"  wire {w} ;\n" for w in new_wires)
    text = text[: first.start()] + wire_text + text[first.start() :]

    # add buffer instances before endmodule
    end = text.rfind("endmodule")
    if end < 0:
        raise RuntimeError("no endmodule")
    cell_text = "\n".join(new_cells) + "\n"
    text = text[:end] + cell_text + text[end:]
    open(path, "w", encoding="utf8").write(text)
    return {
        "dout": len(macro_dout),
        "addr": len(macro_addr),
        "ctrl": len(macro_ctrl),
        "din": len(macro_din),
        "single": len(single_buffers),
        "buffers": len(new_cells),
        "new_wires": len(new_wires),
    }


if __name__ == "__main__":
    print(transform_netlist(sys.argv[1]))
