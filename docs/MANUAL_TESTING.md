# Manual Test Guide — current verification layers + history

> **Status:** current guide (updated 2026-12-16; current three-engine SRAM
> tree / `sram_g38`). The scripts below run in the WSL/Linux working copy
> `~/asic/protoemu` (`sync_wsl.sh` mirrors the canonical Windows checkout into
> it; on this machine the active WSL distro is **Ubuntu-22.04**). The old
> `kali-linux` references in dated sections describe the earlier parallel
> hardening environment; prefer `tools/verify/run_all.sh` for current runs.
> Current verification map and counts: `verif/README.md`; architecture:
> `docs/VERIFICATION.md`.

This guide has three layers:

1. **One command** that re-runs the entire Week-1/Week-2 verification
   (assembly, both simulators, mutation checks, synthesis).
2. **Step-by-step protocol checks** so you can run one suite at a time and
   see exactly what it proves.
3. **GTKWave** capture/validation, so the behaviour is confirmed by eye as
   well as by the cycle-exact assertion.

---

## 0. What "verified" means here

Every test is two checks in one:

| Check | What it trusts |
|---|---|
| `harness.compare()` — RTL vs `tools/golden.py`, **every cycle**, on drive slots, FIFO counts, PC, state, ISR/OSR, CRC and sticky flags | neither implementation: two independent implementations must agree |
| wire decode / behavioural peer — UART frame decoder, SPI responder, I²C target, NRZI+CRC decode against `binascii.crc_hqx` | neither implementation: a third, spec-written model |

A change counts only when the suite is green on **both** Icarus and Verilator
(the F6 policy), and when planted defects turn the suite red (mutation
checks). The one-command script enforces all of that.

Current expected summary (printed by `tools/verify/run_all.sh` / `verif/README.md`):

| Gate | Expected (current tree, 2026-12-16/17) |
|---|---|
| Engine cocotb (Icarus + Verilator) | `44/44` each |
| Chip-top cocotb (Icarus + Verilator) | `49/49` each |
| rustdv UVM-analog testbench (Icarus VPI, `run_rustdv.sh`) | `4/4` test components (85 scoreboarded transactions), `REGRESSION: PASS` |
| Marlin stress layer (`run_marlin_stress.sh`) | `5/5` tests (~4,932 cases), `MARLIN_STRESS_ALL_PASS` |
| SymbiYosys formal | `4/4` proofs pass |
| Mutation suites | all six suites killed (`tools/verify/run_mutants.sh`) |
| Lint | Verilator no WIDTH/LATCH/MULTIDRIVEN/UNOPTFLAT/CASEINCOMPLETE |
| Synthesis probe (if enabled) | `SYNTH_PROBE_OK` (numbers depend on current RTL) |
| Overall | `RESULT: ALL GREEN` |

Historical counts in the Week-1/Week-2/Week-3 steps below (`TESTS=9`, `TESTS=5`)
are snapshots of those weeks; use the counts printed by the current run.

---

## 1. Environment check (one minute)

Open WSL and source the environment:

```bash
wsl -d Ubuntu-22.04
source /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/env.sh
```

Expected first line:

```text
env ready: PDK=ihp-sg13cmos5l PDK_ROOT=/home/twj/ttsetup/pdk librelane=3.1.0.dev8
```

Then confirm the tools (all except `gtkwave` are needed for the checks):

```bash
iverilog -V | head -1
verilator --version
gtkwave --version
yosys -V | head -1
python3 -V
```

Expected (versions may drift slightly):

```text
Icarus Verilog version 14.0 (devel)
Verilator 5.055 devel
GTKWave Analyzer v4.0.0-prealpha
Yosys 0.63
Python 3.11.x
```

`env.sh` puts the OSS CAD Suite on `PATH`, which is where
`iverilog`, `verilator`, `yosys`, `gtkwave`, `fst2vcd` and `xvfb-run`
come from. If `gtkwave` is missing, re-source `env.sh`; do not install a
second copy.

---

## 2. One-command re-verification

```bash
bash /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/tools/verify/run_all.sh
```

It runs, in order:

1. Verilator lint gate (`tools/verify/run_lint.sh`);
2. assembly of all `programs/*.asm` and the engine + chip-top cocotb suites on
   Icarus and Verilator (`tools/verify/run_cocotb.sh`);
3. the rustdv UVM-analog testbench on Icarus VPI (`tools/verify/run_rustdv.sh`);
4. the Marlin stress layer, direct Verilator via `cargo test --release`
   (`tools/verify/run_marlin_stress.sh`);
5. the four SymbiYosys formal proofs (`tools/verify/run_formal.sh`);
6. all six mutation suites (`tools/verify/run_mutants.sh`);
7. optional synthesis probes (`tools/w1_build.sh --synth` + top synth) unless
   `--no-synth` is passed.

Useful options:

```bash
bash .../tools/verify/run_all.sh --no-mutants --no-synth
bash .../tools/verify/run_cocotb.sh engine both
bash .../tools/verify/run_cocotb.sh top icarus
bash .../tools/verify/run_rustdv.sh
bash .../tools/verify/run_marlin_stress.sh
bash .../tools/verify/run_formal.sh
```

Each runner prints a machine-readable summary line (`COCOTB PASS ...`,
`RUSTDV_TB_ALL_PASS`, `MARLIN_STRESS_ALL_PASS`, `FORMAL_ALL_PASS`,
`ALL_MUTATION_SUITES_PASS`, `VERILATOR_LINT_PASS`) and keeps logs under
`build/logs/` in the WSL copy.
`build/` is excluded from the sync, so logs are not overwritten by
`sync_wsl.sh`.

Legacy Week-1/2/3 commands (`tools/verify_w1w2.sh`, `tools/w3_build.sh`) still
work for old records but print historical suite totals; the counts above are
authoritative for the current tree.

---

## 3. Week 1 checks, step by step

Week 1 covers the ISA, assembler, golden model, the engine's UART path,
the two-simulator co-simulation and the synthesis decision. The engine
tests live in `verif/engine/`; the stale Tiny Tapeout template smoke bench
was removed (`test/` is now a pointer README to `verif/`).

### 3.1 Assemble a program and inspect the output

```bash
cd ~/asic/protoemu
python3 tools/asm.py programs/uart_tx.asm -o build/uart_tx
cat build/uart_tx.lst
cat build/uart_tx.cfg.json
```

Expected:

```text
programs/uart_tx.asm: 5 words -> build/uart_tx.hex/.bin/.cfg.json/.lst
```

`build/uart_tx.lst` shows the addresses, opcodes and resolved labels
(`START`, `IDLE`). `build/uart_tx.cfg.json` carries the configuration the
testbench loads: `bit_period: 521`, `map.DATA: 8`, the other slots 31
(unmapped), codec 0.

The assembler also enforces the timing-admission rules (shift counts
0..32, timed delays schedulable, no invalid side-sets) and refuses a
program that violates them.

### 3.2 UART TX suite (Icarus)

```bash
cd ~/asic/protoemu/verif/engine
rm -rf sim_build results.xml
make -B SIM=icarus \
     COCOTB_TEST_MODULES=test_engine \
     COCOTB_TEST_FILTER=test_uart_tx_matches_golden
```

Expected:

```text
uart_tx co-sim start
decoded frames: ['0xa7', '0x53', '0x0']
test_engine.test_uart_tx_matches_golden   PASS
TESTS=1 PASS=1 FAIL=0
```

What it proves:

- the RTL and `tools/golden.py` agree on every cycle of a three-byte
  transfer (drive bits, FIFO counts, PC, state, OSR/ISR);
- an independent UART decoder (not the golden model) reads the pin and
  recovers `A7 53 00`. Two bytes are preloaded, the third is pushed
  mid-run; the zero byte is deliberate.

### 3.3 UART RX suite (Icarus)

```bash
rm -rf sim_build results.xml
make -B SIM=icarus \
     COCOTB_TEST_MODULES=test_engine \
     COCOTB_TEST_FILTER=test_uart_rx_matches_golden
```

Expected:

```text
uart_rx co-sim start
RTL received: ['0x3c', '0xc3', '0x5a']
test_engine.test_uart_rx_matches_golden   PASS
TESTS=1 PASS=1 FAIL=0
```

The stimulus includes a **false-start glitch** (a low pulse shorter than
half a bit) between the second and third frames. The program rejects it
and still receives `5A`; `sticky_timeout` and `sticky_config` stay 0.
This is the Week-1 receive walk: sample at 1.5T, 2.5T, … (half-bit
delays), check the stop bit, push `isr[7:0]`.

### 3.4 The same two suites on Verilator

```bash
rm -rf sim_build results.xml
make -B SIM=verilator \
     COCOTB_TEST_MODULES=test_engine \
     COCOTB_TEST_FILTER=test_uart_tx_matches_golden
rm -rf sim_build results.xml
make -B SIM=verilator \
     COCOTB_TEST_MODULES=test_engine \
     COCOTB_TEST_FILTER=test_uart_rx_matches_golden
```

Both must pass. Verilator is the lint/second-implementation gate: the F6
width bug was invisible to Icarus and caught only here, which is why a
change that passes one simulator does not count.

---

## 4. Week 2 checks, step by step

Week 2 adds auto-clock/Mode-0 phasing, MSB-first, the clock-stretch
wait, I²C START/STOP, the codecs (NRZI, Manchester TX), USB/CAN bit
stuffing, DPLL re-anchor and the multi-poly serial CRC.

Run one suite at a time with the same pattern. The expected wire/peer
results are listed with each command.

### 4.1 SPI master (Mode 0, full duplex)

```bash
cd ~/asic/protoemu/verif/engine
rm -rf sim_build results.xml
make -B SIM=icarus \
     COCOTB_TEST_MODULES=test_engine \
     COCOTB_TEST_FILTER=test_spi_master_matches_golden
```

Expected: `PASS`, with the behavioural responder having captured
`[0xa5, 0x5a]` and the engine having received `[0xc3, 0x3c]`.

Proves: auto-clock mode-0 phasing (MOSI changes on the falling edge, the
peer samples on the rising edge), MSB-first ordering, CS on AUX, and
full-duplex `SHIFT_IO` at 6 cycles/bit (scaled).

### 4.2 I²C master (write, repeated START, read, stretch)

```bash
rm -rf sim_build results.xml
make -B SIM=icarus \
     COCOTB_TEST_MODULES=test_engine \
     COCOTB_TEST_FILTER=test_i2c_master_matches_golden
```

Expected: `PASS`; the target saw address `0xa0`, the write byte `0x77`,
the engine read `[0x5a]`, and the scripted stretch actually fired
(`stretched_cycles > 0`).

Proves: open-drain semantics (drive-high means release), START/repeated
START/STOP, ACK sampling on the 9th clock, and the stretch wait (the
engine stalls in `S_STRETCH` until the synced SCL is high again).

### 4.3 USB-style TX (NRZI + stuffing + CRC append)

```bash
rm -rf sim_build results.xml
make -B SIM=icarus \
     COCOTB_TEST_MODULES=test_usb \
     COCOTB_TEST_FILTER=test_usb_tx_matches_golden
```

Expected line:

```text
wire decode ok: sync, pid=0x03, payload=0xff, crc=0x56ac (crc_hqx=0x56ac)
```

The wire decoder is independent of both the RTL and the golden model; the
CRC oracle is `binascii.crc_hqx`, a third implementation. A payload of
`0xFF` forces stuff inserts, so the check also proves the stuffer.

### 4.4 USB-style RX, good packet

```bash
rm -rf sim_build results.xml
make -B SIM=icarus \
     COCOTB_TEST_MODULES=test_usb \
     COCOTB_TEST_FILTER=test_usb_rx_good_packet
```

Expected: `PASS`; `rx_log == [0x03, 0xff]`, `sticky_crcerr == 0`,
`sticky_stuff == 0`, `crc_ok == 1`, and the engine is running again
(re-armed for the next packet).

Proves: transition-based NRZI decode, destuffing, the 40-bit receive
(24 + 16 logical-count shifts), CRC residue verification, and the
`PUSH_RX` lane select.

### 4.5 USB-style RX, corrupt packet

```bash
rm -rf sim_build results.xml
make -B SIM=icarus \
     COCOTB_TEST_MODULES=test_usb \
     COCOTB_TEST_FILTER=test_usb_rx_corrupt_packet
```

Expected: `PASS`; the same PID/payload are received, but
`sticky_crcerr == 1`, `crc_ok == 0`, and `running == 0` (the bad-packet
path halts).

The corrupt test verifies against the **good** packet's residue; only
the wire carries the flipped CRC bit (F18 — a check that cannot fail is
worse than no check).

### 4.6 The whole suite on both simulators

```bash
rm -rf sim_build results.xml
make -B SIM=icarus          # all engine modules
rm -rf sim_build results.xml
make -B SIM=verilator       # all engine modules
```

Expected current result: `TESTS=44 PASS=44 FAIL=0` on both (earlier Week-2
notes recorded `TESTS=9`; modules were added since).

### 4.7 Mutation checks — planted defects must turn the suite red

```bash
cd ~/asic/protoemu
bash /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/tools/w2_mutants.sh
```

Expected:

```text
MUTANT: USB stuff threshold off-by-one
  applied: "3'd6   // USB: after six 1s" -> "3'd5   // USB: after six 1s"  (1 site(s))
  failed/errored tests: 3
MUTANT KILLED: USB stuff threshold off-by-one
MUTANT: NRZI decode inverted
  applied: 'decoded = ~edge_seen;' -> 'decoded = edge_seen;'  (1 site(s))
  failed/errored tests: 2
MUTANT KILLED: NRZI decode inverted
MUTANT: CRC feed inverted
  applied: ... (1 site(s))
  failed/errored tests: 1
MUTANT KILLED: CRC feed inverted
MUTANT: destuffer threshold off-by-one
  applied: ... (2 site(s))
  failed/errored tests: 2
MUTANT KILLED: destuffer threshold off-by-one
ALL_MUTANTS_KILLED
```

Exit status is 0 only if all four are killed. Per-mutant logs are in
`~/asic/protoemu/build/logs/mutant_*.log`.

How the harness decides (F22): the mutation is exact-string replacement
verified to have occurred (a missing/ambiguous pattern aborts the run),
and a kill is counted from `results.xml` `<failure>`/`<error>` children.
It does **not** grep the log for `FAIL`, because every passing run prints
`FAIL=0`. The first mutant was previously never applied and was reported
killed by that grep bug; the corrected run above is the genuine result.

### 4.8 Synthesis probe (IHP CMOS5L worst corner)

```bash
cd ~/asic/protoemu
bash /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/tools/w1_build.sh --synth
```

Expected:

```text
--- variant A: engine with 64-word FLOP program store ---
   Chip area for module '\pe_engine': 228798.372600
     of which used for sequential elements: 127321.891200 (55.65%)
--- variant B: engine core only (PROG_DEPTH=4, store cost removed) ---
   Chip area for module '\pe_engine': 84399.651000
     of which used for sequential elements: 36202.723200 (42.89%)
SYNTH_PROBE_OK
```

This is the budget gate: the core grew 61.4k (W1) → 68.9k (2a) → 84.4k µm²
(2b). Re-run it after any datapath change. It also catches plain-Verilog
portability problems that the simulators forgive (F20).

---

## 4A. Week 3 checks (host bus, bridge, chaining)

Week 3 adds the chip top: host SPI slave, register file, program loader,
three engines, host FIFOs, the 4×4 bridge and the system toolchain; plus
packet chaining for the USB packet. The suites have since grown to **44
engine tests** and **49 chip-top tests** (including the SPI-mode and bridge
matrix, capture, CPU port, match, and rate tests).

### 4A.1 One command

```bash
bash /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/tools/verify/run_all.sh
```

Expected current verdict highlights:

```text
VERILATOR_LINT_PASS
COCOTB PASS engine/icarus TESTS=44 PASS=44 FAIL=0 SKIP=0
COCOTB PASS engine/verilator TESTS=44 PASS=44 FAIL=0 SKIP=0
COCOTB PASS top/icarus TESTS=49 PASS=49 FAIL=0 SKIP=0
COCOTB PASS top/verilator TESTS=49 PASS=49 FAIL=0 SKIP=0
RUSTDV_TB_ALL_PASS
FORMAL_ALL_PASS (4/4 harnesses: capture, fifo, config_crc, bridge)
ALL_MUTATION_SUITES_PASS
RESULT: ALL GREEN
```

Options: `--no-synth`, `--no-mutants`, `--no-rust`, `--no-formal`. The full
log is `~/asic/protoemu/build/logs/verify_all.log`. `tools/w3_build.sh` is the
legacy Week-3 package and still prints the old suite counts when run alone.

### 4A.2 Chip-top suite one test at a time

Assemble the programs first (the top reads `build/<stem>.hex`):

```bash
cd ~/asic/protoemu
for p in uart_tx uart_rx; do
  python3 tools/asm.py programs/$p.asm -o build/$p
done
cd verif/top
rm -rf sim_build results.xml
make -B SIM=icarus COCOTB_TEST_MODULES=test_top \
     COCOTB_TEST_FILTER=test_uart_tx_from_engine_fifo
```

The five tests:

| Test | What it proves |
|---|---|
| `test_top_id_and_registers` | SPI slave, ID read, register readback |
| `test_uart_tx_from_engine_fifo` | loader + config + engine 0 UART TX on the mapped pin |
| `test_bridge_host_tx_to_uart` | HOST_TX → engine 0 TX, host out of the byte path |
| `test_bridge_uart_rx_to_host` | engine 1 RX → HOST_RX, wire-level UART stimulus |
| `test_spi_uart_zero_host_bridge` | full loop: host SPI → E0 UART TX → wire → E1 UART RX → host SPI |

Repeat with `SIM=verilator`.

### 4A.3 System toolchain

```bash
cd ~/asic/protoemu
python3 tools/sysgen.py systems/spi_uart_bridge.sys -o build/spi_uart_bridge
python3 tools/sysgen_selftest.py
```

Expected: the manifest with two engines and two routes, then
`SYSGEN_SELFTEST_OK`. The self-test also proves the refusals: two
subscribers on one source, two producers on one destination, two engines
on one output pin, an out-of-range engine, and a self-loop.

### 4A.4 Week-3 mutants

```bash
bash /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/tools/w3_mutants.sh
```

Expected: `packet chaining disabled` (engine suite), `bridge route 1
wrong enable`, `host MISO/IRQ swapped`, `HOST_RX_DATA returns zero` — all
`MUTANT KILLED`, then `ALL_W3_MUTANTS_KILLED`.

### 4A.5 Top synthesis

`w3_build.sh` runs it; standalone:

```bash
cd ~/asic/protoemu
yosys -p "read_verilog src/pe_engine.v src/pe_sync.v src/spi_slave.v src/pe_top.v; synth -top pe_top -flatten; stat" \
  | grep -E 'Chip area|sequential'
```

The three flop stores dominate this number (~819k µm²). The ASIC
replaces them with SRAM macros in Week 4; the core-only engine figure is
the budget number (91.8k µm² after chaining).

### 4A.6 GTKWave for the top

The top testbench dumps `verif/top/tb_top.fst`. Capture one test:

```bash
cd ~/asic/protoemu/verif/top
rm -rf sim_build results.xml
make -B SIM=icarus COCOTB_TEST_MODULES=test_top \
     COCOTB_TEST_FILTER=test_spi_uart_zero_host_bridge
gtkwave tb_top.fst
```

Signals to add (under `tb_top.dut`): `ui_in[7:0]`, `uio_in[7:0]`,
`uio_out[7:0]`, `uio_oe[7:0]`, `uo_out[7:0]`, `u_spi.state[2:0]`,
`u_spi.addr[6:0]`, `u_spi.bit_cnt[2:0]`, `u_spi.rd_sh[31:0]`,
`route1[7:0]`, `route3[7:0]`, `htx_count[4:0]`, `hrx_count[4:0]`,
`bridge_active`, `u_e0.pc[7:0]`, `u_e0.drv_data_lvl`, `u_e0.drv_data_oe`,
`u_e1.pc[7:0]`, `u_e1.din_map[4:0]`, `u_e1.isr[31:0]`,
`u_e1.rx_count[4:0]`.

What to look for in the zero-host demo: `ui_in[0]` (CS) low for each SPI
transaction; `u_spi.addr` walks the register map; `htx_count` rises as
the host pushes and falls as the bridge moves bytes to engine 0;
`u_e0.pc`/`drv_data_lvl` show the UART frame on `uio_out[3]`; the
testbench loopback puts it on `ui_in[6]`; `u_e1.pc`/`isr` receive it;
`hrx_count` rises and the host SPI reads the bytes back.

---

## 5. GTKWave — visual verification

The testbench already dumps `tb_engine.fst`; `tools/wave.sh` keeps the
waveform of **one** test, names it by case and simulator, and opens it
with the matching signal layout.

### 5.1 Capture a waveform

```bash
cd ~/asic/protoemu
bash /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template/tools/wave.sh --list
```

Cases: `uart_tx`, `uart_rx`, `spi`, `i2c`, `usb_tx`, `usb_rx_good`,
`usb_rx_corrupt`.

Capture one case and open GTKWave:

```bash
bash /mnt/d/.../tools/wave.sh uart_tx
```

Capture all seven without opening windows:

```bash
bash /mnt/d/.../tools/wave.sh all --no-gui
```

Capture the same case from Verilator (for a side-by-side comparison):

```bash
bash /mnt/d/.../tools/wave.sh usb_rx_good --sim verilator --no-gui
```

Each run prints the co-simulation result, then:

```text
  waveform: /home/twj/asic/protoemu/build/waves/uart_tx.icarus.fst  (5585 bytes)
  Windows:  D:\asic_workspace\protocol_emulator_janestreet\ttihp-verilog-template\build\waves\uart_tx.icarus.fst
  GTKWave launched with uart_tx.gtkw
```

Notes:

- Icarus writes the FST directly; `WAVES` must stay **unset** (cocotb's
  `WAVES=0` adds `-none` and suppresses the dump).
- Verilator needs `WAVES=1`, which adds `--trace-fst`; the Makefile does
  this automatically.
- The script copies each FST to the repo's `build/waves/` so Windows
  GTKWave can open it; `build/` is excluded from the sync.

### 5.2 Open it manually

WSL (WSLg is available; `DISPLAY=:0`):

```bash
source /mnt/d/.../ttihp-verilog-template/env.sh
gtkwave -a /mnt/d/.../ttihp-verilog-template/verif/engine/waves/uart_tx.gtkw \
        ~/asic/protoemu/build/waves/uart_tx.icarus.fst
```

Windows GTKWave:

1. `File → Open`, choose
   `D:\asic_workspace\protocol_emulator_janestreet\ttihp-verilog-template\build\waves\uart_tx.icarus.fst`.
2. `File → Read Save File`, choose
   `D:\asic_workspace\protocol_emulator_janestreet\ttihp-verilog-template\verif\engine\waves\uart_tx.gtkw`.

The `[dumpfile]` line inside a `.gtkw` is informational; the FST you pass
on the command line (or open first) wins.

### 5.3 Validate the save files after RTL changes

```bash
cd ~/asic/protoemu
python3 /mnt/d/.../tools/wave_check.py
python3 /mnt/d/.../tools/wave_check.py --fst build/waves/usb_rx_good.verilator.fst
```

Expected:

```text
FST: /home/twj/asic/protoemu/build/waves/uart_tx.icarus.fst
signals in FST: 225
i2c.gtkw               signals= 23  OK
spi.gtkw               signals= 25  OK
uart_rx.gtkw           signals= 17  OK
uart_tx.gtkw           signals= 17  OK
usb_rx_corrupt.gtkw    signals= 22  OK
usb_rx_good.gtkw       signals= 25  OK
usb_tx.gtkw            signals= 25  OK
WAVE_CHECK_OK
```

It checks every signal name against the FST's variable table and loads
each save file headlessly with `gtkwave -x` (via `xvfb-run`). Run it
whenever a signal is renamed.

### 5.4 What to look at, per case

Common signals: `tb_engine.clk` (10 ns period), `tb_engine.rst_n`,
`tb_engine.dut.state[3:0]`, `.pc[7:0]`, `.instr[31:0]`, `.running`.
State encoding: `0 FETCH`, `1 EXEC`, `2 WAIT_DLY`, `3 WAIT_COND`,
`4 SHIFT`, `5 POP_WAIT`, `6 HALTED`, `7 WAIT_FLAG`, `8 STRETCH`.

| Case | Bit period | What to confirm |
|---|---:|---|
| `uart_tx` | 16 cycles = 160 ns | `drv_data_lvl` falls for the start bit, 8 data bits LSB-first, stop high; frames `A7 53 00`; `tx_count` 2→0; `state=4` during data |
| `uart_rx` | 160 ns | `raw[3]`/`sync[3]` carry the stimulus; `isr[7:0]` becomes each byte (3C, C3, 5A); the short glitch is rejected; `rx_count` steps |
| `spi` | 6 cycles = 60 ns | `drv_aux_lvl` (CS) low for the transfer; `drv_clk_lvl` 8 pulses/byte; `drv_data_lvl` (MOSI) changes on the falling edge; `sync[3]` (MISO) sampled mid-high; `bit_cnt` 8→0 |
| `i2c` | 24 cycles = 240 ns | `raw[4]` (SDA) / `raw[5]` (SCL): START = SDA falls while SCL high, STOP = SDA rises while SCL high; address A0/ACK, write 77/ACK, repeated START, A1, read 5A, master ACK; a stretch holds SCL low and `state` sits in 8 |
| `usb_tx` | 8 cycles = 80 ns | NRZI: a 0 bit toggles `drv_data_lvl`, a 1 holds; `tx_rle` reaches 6 then `tx_stuff_pend` inserts a 0; `crc_app` high for exactly 16 bit periods; the wire decode gives CRC `0x56AC` |
| `usb_rx_good` | 80 ns | `edge_seen` sets on every transition and clears at each sample (gap-proof); `rx_rle` reaches 6 and the next sample is discarded without decrementing `bit_cnt`; `isr[31:24]=03`, `[23:16]=FF`; `crc=0x3F9D`; `crc_ok_q` pulses; `running` returns to 1 |
| `usb_rx_corrupt` | 80 ns | same receive, `crc != 0x3F9D`, `crc_ok_q=0`, `sticky_crcerr=1`, `running=0` (halt) |

#### UART TX timing arithmetic

With `BP=16` and a 10 ns clock, one bit is 160 ns and one 8N1 frame is
10 bits = 1600 ns. Put the cursor on the first falling edge of
`drv_data_lvl`; sample at +80 ns (bit 0), +240 ns (bit 1), … +1200 ns
(bit 7), +1360 ns (stop). `A7 = 1010_0111` goes LSB-first as
`1 1 1 0 0 1 0 1`. The third byte (`00`) is pushed while the second is
shifting, so the FIFO count is the thing to watch there.

#### Side-by-side Icarus vs Verilator

Capture both (`--sim icarus`, `--sim verilator`) and open the two FSTs in
two GTKWave windows. The co-simulation already asserts each against the
same golden model every cycle, so the visible traces should agree; a
difference would be exactly the simulator-specific defect class F6 warns
about. Keep the two windows on the same time range (the total run time is
identical: 9320 ns for `uart_tx`, etc.).

---

## 6. Week-4 flow: harden, GL, precheck

These are the ASIC signoff steps. `src/project.v` is now the real
`tt_um_protoemu` wrapper around `pe_top` (three engines + host bus +
bridge), and the harden targets 60 MHz on the 8×4 tile.

| Check | Command | Time |
|---|---|---|
| RTL test of the real top | `bash run_rtl_test.sh` | seconds |
| Full harden (LibreLane, RTL→GDS) | `bash run_harden.sh` | ~82 min |
| Gate-level sim on the hardened netlist | `bash run_gl_test.sh` (after the harden) | minutes |
| Local precheck (incl. KLayout DRC) | `bash run_precheck.sh` | ~83 min for the DRC |

Prerequisites:
- Docker Desktop must be running; the `ghcr.io/librelane/librelane:3.1.0.dev8`
  image is cached locally. The local non-Docker LibreLane path is not
  supported here because the venv lacks `pyosys`.
- `run_harden.sh` regenerates `src/user_config.json` from `src/config.json`
  + `info.yaml`; `sync_wsl.sh` preserves that generated file.
- `run_gl_test.sh` expects `PDK_ROOT` to point at the CIEL version
  directory and copies `runs/wokwi/final/nl/tt_um_protoemu.nl.v` into
  `verif/top/gate_level_netlist.v`.

The Week-1 smoke-design harden record is in `docs/W1_MILESTONES.md`; the
Week-4 record (timing, area, DRC/LVS, GL, precheck) is in
`docs/W4_PROGRESS.md`.

---

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `no waveform produced` | `WAVES=0` was passed to Icarus; leave `WAVES` unset (only Verilator uses `WAVES=1`) |
| Verilator says `$dumpvar ignored` | `WAVES=1` missing; it adds `--trace-fst` |
| `X/Z on RTL signal <name>` | a real uninitialised/undriven signal; the harness names it and the time |
| `RTL/golden mismatch on <field>` | the RTL and golden model disagree; the cycle and both values are printed |
| `MUTANT NOT APPLIED` | the exact pattern is gone (RTL drifted); the run aborts rather than faking a kill |
| GTKWave does not open (WSL) | `DISPLAY` unset; use Windows GTKWave on `D:\...\build\waves\*.fst` |
| `wave_check.py` says missing signal | a signal was renamed; update the matching `verif/engine/waves/*.gtkw` |
| Sync wiped WSL files | `sync_wsl.sh --delete` preserves `build/`, `runs/`, `tt/`, `src/user_config.json` and `src/config_merged.json`; keep other generated work there |

---

## 8. Checklist

- [ ] `source env.sh` prints the PDK banner
- [ ] `bash tools/verify/run_all.sh` → `RESULT: ALL GREEN` (or run layers individually)
- [ ] Engine cocotb: **44/44** on Icarus and Verilator (same for chip top **49/49**)
- [ ] SPI modes 0..3 master/slave pass; bridge matrix 17/17 in cocotb; rustdv covers UART↔SPI modes 0–3 + rates; Marlin stress adds randomized cases
- [ ] UART `uart_tx` decodes `A7 53 00`; `uart_rx` receives `3C C3 5A`
- [ ] I²C `A0`/`77`/`5A` + stretch; USB TX wire CRC `0x56AC`, RX good `0x3F9D`, corrupt halts
- [ ] `bash tools/verify/run_rustdv.sh` → `REGRESSION: PASS`, `RUSTDV_TB_ALL_PASS` (4/4 components)
- [ ] `bash tools/verify/run_marlin_stress.sh` → `MARLIN_STRESS_ALL_PASS` (5/5 tests)
- [ ] `bash tools/verify/run_formal.sh` → `FORMAL_ALL_PASS` (4/4)
- [ ] `bash tools/verify/run_mutants.sh` → `ALL_MUTATION_SUITES_PASS`
- [ ] `python3 tools/sysgen_selftest.py` → `SYSGEN_SELFTEST_OK`
- [ ] `bash tools/verify/run_lint.sh` → `VERILATOR_LINT_PASS`
- [ ] Week 3: chained TX = 41 wire bits on an exact 8-cycle grid; chained RX verifies DPLL off
- [ ] Optional synthesis probe → `SYNTH_PROBE_OK` / top synth area logged
- [ ] `bash tools/wave.sh all --no-gui` → `WAVE_CAPTURE_OK (7 cases)`
- [ ] `python3 tools/wave_check.py` → `WAVE_CHECK_OK`
- [ ] Open at least one FST in GTKWave and match the table in §5.4
