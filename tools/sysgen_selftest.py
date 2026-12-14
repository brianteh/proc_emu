#!/usr/bin/env python3
"""sysgen_selftest.py — positive and negative tests for tools/sysgen.py.

The negative cases are the W3 bridge rules: two subscribers to one source,
two producers on one destination, two engines driving one pin, and the
range/self-loop checks. A rule that cannot fail is not a rule.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import sysgen  # noqa: E402

BUILD = ROOT / "build"
BUILD.mkdir(exist_ok=True)


def write(name, text):
    path = BUILD / name
    path.write_text(text)
    return path


def expect_error(sys_path, needle):
    try:
        sysgen.build_manifest(sys_path, str(BUILD / "selftest_bad"))
    except sysgen.SysError as e:
        assert needle in str(e), f"wrong error: {e}"
        return
    raise AssertionError(f"expected SysError containing {needle!r}")


def main():
    # valid system
    m, out = sysgen.build_manifest(
        ROOT / "systems" / "spi_uart_bridge.sys",
        str(BUILD / "selftest_good"))
    assert len(m["engines"]) == 2
    assert {e["index"] for e in m["engines"]} == {0, 1}
    assert {(r["src"], r["dst"]) for r in m["routes"]} == {(3, 0), (1, 3)}
    assert m["pin_class"] == {"3": 0, "8": 0}
    assert out.exists()

    # bit-period override
    p = write("selftest_bp.sys",
              ".engine 0 programs/uart_tx.asm\n.bp 0 16\n")
    m, _ = sysgen.build_manifest(p, str(BUILD / "selftest_bp"))
    assert m["engines"][0]["bit_period"] == 16

    # two subscribers on one source
    p = write("selftest_2sub.sys",
              ".engine 0 programs/uart_tx.asm\n"
              ".engine 1 programs/uart_rx.asm\n"
              ".bridge 3 0\n.bridge 3 1\n")
    expect_error(p, "one subscriber per source")

    # two producers on one destination
    p = write("selftest_2prod.sys",
              ".engine 0 programs/uart_tx.asm\n"
              ".engine 1 programs/uart_rx.asm\n"
              ".bridge 0 1\n.bridge 2 1\n")
    expect_error(p, "no arbitration")

    # self loop
    p = write("selftest_loop.sys",
              ".engine 0 programs/uart_tx.asm\n.bridge 3 3\n")
    expect_error(p, "self-loop")

    # open-drain is a uio-pin property only. 0..4 are ui_in (undrivable) and
    # 13..18 are uo_out, whose release path drives high - declaring od there
    # would promise a release the chip cannot perform. Push-pull stays legal
    # everywhere because it is the reset value.
    p = write("selftest_od_ui.sys",
              ".engine 0 programs/uart_tx.asm\n.pin_class 2 open_drain\n")
    expect_error(p, "ui_in")
    p = write("selftest_od_uo.sys",
              ".engine 0 programs/uart_tx.asm\n.pin_class 14 od\n")
    expect_error(p, "uo_out")
    p = write("selftest_od_uio.sys",
              ".engine 0 programs/uart_tx.asm\n.pin_class 6 od\n")
    m, _ = sysgen.build_manifest(p, str(BUILD / "selftest_od_uio"))
    assert m["pin_class"] == {"6": 1}, m["pin_class"]

    # engine out of range
    p = write("selftest_eng.sys", ".engine 5 programs/uart_tx.asm\n")
    expect_error(p, "out of range")

    # two engines driving the same output pin (both uart_tx DATA=8)
    p = write("selftest_pin.sys",
              ".engine 0 build/selftest_dup.asm\n"
              ".engine 1 build/selftest_dup.asm\n")
    write("selftest_dup.asm",
          (ROOT / "programs" / "uart_tx.asm").read_text())
    expect_error(p, "one driver per pin")

    print("SYSGEN_SELFTEST_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
