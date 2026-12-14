# AGENTS — working in this repository

Read this before touching anything. It is written for an agent (or a person in
a hurry) driving an edit → simulate → assert loop. The authoritative
specifications stay in `docs/`; this file is the operational contract.

`docs/INDEX.md` is the map. If you only read two more things: `docs/ISA.md`
(the instruction the microcode is written in) and `docs/VERIFICATION.md` (what
any "it works" claim means here).

## 1. Get a working shell (one command)

```bash
direnv allow          # or: nix develop
```

That is the whole setup on NixOS: cocotb 2.1.0, iverilog, verilator, yosys,
gtkwave, surfer, sigrok-cli, verible, ccache. `env.sh` still works and is what
the `.sh` drivers use; it no longer assumes `~/asic/protoemu`.
Full details, including the flow and Vivado: `docs/SETUP_NIX.md`.
Older WSL/Linux paths: `docs/SETUP_WINDOWS.md`, `docs/SETUP_LINUX.md`.

## 2. The loop, and what each step costs

| Command | Cost | Use it when |
|---|---|---|
| `make asm` | ~1 s | after editing `programs/*.asm` |
| `make lint` | ~5 s | after editing `src/*.v` — catches most syntax/elaboration errors before a 20 s compile |
| `make retest MODULE=<m> TEST=<t>` | seconds | only the test `.py` changed (no re-elaboration) |
| `make one MODULE=<m> TEST=<t>` | ~20 s | iterating on one behaviour, RTL included |
| `make engine` | 1–2 min | before declaring an engine/program change done |
| `make top` | 2–4 min | before declaring a chip-level change done |
| `make engine SIM=verilator` | similar, ~2.5× faster sim | long suites, big loops |
| `make emu …` | seconds | "what does this program actually put on the pins?" |
| `make board` | ~10 s | FPGA wrapper/self-test path |
| `make synth` | ~20 s | does the RTL elaborate/synthesise at all (generic cells, no PDK) |
| `make results` | instant | suite verdicts from `results.xml` (`JSON=1`, `STRICT=1`) |
| `make mutants` | ~10 min | after changing anything a mutant is supposed to catch |
| `make w3` / `make verify` | ~15 min | the full gate |
| `make wave CASE=<case>` | ~1 min | you need to see a waveform |

The compile dominates every run: cocotb re-verilates the whole design on `-B`,
and neither simulator caches elaboration. `OBJCACHE=ccache` is exported by the
nix shell, so a re-run with *no RTL change* reuses the compiled objects and
returns in seconds. Batch RTL edits; do not micro-edit and re-run.

## 3. Hazards that will bite you

0. **`make emu` is observed-only unless you pass `EXPECT_FRAMES`.** It reports
   pins and can warn (`no edge on TX pin N`) but exits 0 for a dead engine.
   Add `EXPECT_FRAMES=A7,53` (or read `verdict`/`warnings` from `EMU_REPORT`)
   when you want it to fail. Driving a receive line needs `DRIVE=3,... BP>=32`:
   below that `pe_sync`'s latency eats a bit (0x3C → 0x9E at BP=16).
1. **The mutant scripts edit `src/` in place.** `tools/w2_mutants.sh` and
   `tools/w3_mutants.sh` rewrite `src/pe_engine.v`, run the suite, and restore
   it from a trap. While any of them (or `make mutants`, `make w3`) is running:
   do **not** `git add`, commit, checkout, or read `src/` as evidence. A
   concurrent `git add -A` staged the *mutant* on this branch once; the only
   reliable check before committing is
   `git diff --stat -- src/` → empty, and `git diff HEAD -- src/` → empty.
   Both scripts now snapshot `src/` and restore on `EXIT/INT/TERM`, and both
   run a green baseline first — a missing `results.xml` is `MUTANT ERROR`,
   never a kill.
2. **`build/` and `sim_build/` are shared** by the two suites and by the
   assembly step. `results.xml` is overwritten per run: a stale file is a
   stale verdict. Suite runs now take a per-directory `flock`
   (`tools/with_lock.sh`, `.locks/verif-{engine,top}.lock`) in every caller
   (make targets, `w1_build`, `verify_w1w2`, the mutant scripts, `w3_build`,
   `wave.sh`), so a second run waits instead of deleting a verdict. It is a
   wait, not a pass: a lock timeout fails the run.
3. **`make emu` is a bench, not a proof.** `verif/top/test_emu.py` asserts
   nothing by design — it reports pins. A green cocotb line there means "the
   simulation finished", not "the behaviour is correct". Correctness lives in
   `verif/` and in the mutant kills.
3b. **A test loads the *assembled* image, so editing a program proves nothing
   until `make asm`.** `verif/top/harness_top.py:load_program` reads
   `build/<stem>.bin` and `build/<stem>.cfg.json`; it does not assemble. Edit
   `programs/x.asm`, run a suite, and you have tested the previous bytes and
   will read a stale verdict as evidence. `make asm` is ~1 s — run it, or use
   `make one`/`make retest` after a `make asm`. This bit twice on this branch:
   a one-word fix to `programs/spi_master.asm` looked like a no-op until the
   image was rebuilt.
3c. **A killed child process can silently revert `src/`.** The mutant scripts
   restore `src/` from a snapshot on `EXIT/INT/TERM` (§3.1). That trap also
   fires when an agent is interrupted mid-run, so a *restore* can undo an
   edit made by a different process after the snapshot was taken. Nothing in
   `git status` shows it, and `make lint` is not the culprit. After an
   interruption or a stopped subagent, verify `src/` by content —
   `md5sum src/*.v` compared with the value recorded before the interruption
   — not by remembering what you wrote.
3a. **`make synth` is generic cells, not area.** It fails loudly on a yosys
   error now, but it has no liberty mapping: the pinned-corner numbers come
   from `tools/w1_build.sh --synth` and need the PDK.
4. **A skip is not a pass.** Without the PDK, the synthesis probes print
   `SYNTH_PROBE_SKIPPED_NO_PDK` / `TOP_SYNTH_SKIPPED_NO_PDK` and the drivers
   report `SKIPPED (no PDK)`. Do not record that as verified area/timing.
5. **Every number carries its configuration and clock.** The tree builds the
   *3-engine SRAM* variant; the signed-off harden is the *2-engine flop*
   variant. The sim bench is 100 MHz, the ASIC target 60 MHz, the FPGA 50 MHz.
   `BIT_PERIOD` (BP) is in clock cycles: a program at BP=521 is 115200 baud at
   60 MHz and 96 kbaud at 50 MHz. Quote the configuration, or do not quote.
6. **The RTL is the source of truth.** If a doc disagrees with `src/`, the doc
   is stale — say so and fix it, do not "fix" the RTL to match prose.
7. **`info.yaml` `source_files` is load-bearing.** It feeds the TT flow and
   `test/Makefile` compiles the same list; a new `src/*.v` must be added there
   and in `test/Makefile`, or the CI gate breaks while your suite passes.
8. **A test that cannot fail is not a test.** Every assertion in `verif/` is
   paired with a check that trusts neither implementation (a wire decode or a
   behavioural peer), and the mutant suites exist to prove the checks bite. If
   you add a test, add the reason it can fail.

## 4. Where things go

| You are changing | Edit | Prove it with |
|---|---|---|
| microcode / a protocol | `programs/<name>.asm` (+ `systems/<name>.sys` for multi-engine) | `make engine`, or `make emu PROG=<name>` first |
| the engine datapath | `src/pe_engine.v` | `make engine` **and** `make mutants` |
| the chip top / host SPI / bridge | `src/pe_top.v`, `src/spi_slave.v` | `make top` |
| pin map / registers | `src/pe_top.v`, `docs/HOST_INTERFACE.md`, `info.yaml` | `make top`, `make emu` |
| the golden model | `tools/golden.py` | both suites: the model is the reference, so a model bug makes the RTL "pass" wrongly |
| the FPGA wrapper | `fpga/z7010_*.v`, `.xdc` | `make board` (self-test) then Vivado |

New tests are **discovered** (`test_*.py` in each suite directory), so adding
a file is enough — but `test_emu.py` is a bench and is excluded from the top
suite; run it only through `make emu`. `tools/asm.py` refuses a program over
the 64-word store, so a microcode overflow fails at assembly instead of
wrapping at runtime.

New tests: engine-level in `verif/engine/test_*.py` (one engine +
`pe_sync`), chip-level in `verif/top/test_*.py` (host SPI, three engines,
bridge). Use the existing harness (`load_and_start` + `CoSim`,
`harness_top.load_engine` + `spi_xfer`) so all 17 observables are compared
cycle-for-cycle. The discipline is non-negotiable and documented in
`verif/engine/harness.py` and `verif/top/harness_top.py`: inputs written on the
**falling** edge, outputs read after `RisingEdge` + `ReadOnly`, exactly one
clock driver in the testbench (never a second `cocotb Clock()`).

## 5. Signals you can trust

- `EMU_REPORT {json}` — one machine-readable line per `make emu` run:
  `observed.tx_frames` (decoded 8N1 per TX pin), `observed.host_rx`,
  `pins.transitions`, per-engine maps. Use it to assert on behaviour without
  writing a cocotb test.
- `verif/*/results.xml` — JUnit XML from cocotb. Prefer it over grepping logs;
  the mutant scripts already decide "killed" from it for this reason.
- `build/logs/*.log` — full logs of `make verify` / `make w3`.
- `verif/*/tb_*.fst` — waveforms; open with `surfer` (fast) or `gtkwave`.

## 6. Do not

- Do not hard-code `~/asic/protoemu` or any absolute repo path. `env.sh`
  exports `PROTOEMU_REPO`; use it.
- Do not edit `build/` or `sim_build/` by hand; `make clean` removes them.
- Do not run the harden casually: it needs the PDK, `tt/`, a pinned LibreLane,
  and hours. See `docs/SETUP_NIX.md` §6.
- Do not commit while mutants are running (§3.1).
- Do not weaken an assertion to make a run green; find the bug or write down
  the limitation in `docs/LIMITATIONS.md`.
