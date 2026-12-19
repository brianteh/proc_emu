# Proposal: one program memory for the three engines

> **Status:** proposal only — **not implemented and not adopted.**
> **Current state:** the three-engine SRAM configuration signed off as
> `sram_g38` on 2026-12-16 using three separate 64×32 macros
> (`docs/SRAM_VARIANT.md`, `docs/DRT_CONVERGENCE.md` §18.28).
>
> 2026-12-14, written before routing closed. Kept so the decision can be
> revisited on numbers instead of intuition.
>
> Context at the time: the three-macro floorplan did not detail-route
> (`docs/DRT_CONVERGENCE.md`), and the cause was the macro pin faces and their
> corridors, not the cells (`docs/IHP_SRAM_INTEGRATION.md`). The cheapest fix
> proved to be a floorplan with real channels (2 + 1 layout, adopted in
> `sram_g12` and carried through `sram_g38`); this proposal is the structural
> alternative that was not needed.

## 1. The proposal

Replace

```
3 x RM_IHPSG13_2P_64x32_c2      (702.83 x 74.87 each, 150 signal pins each)
```

with

```
1 x RM_IHPSG13_2P_256x32_c2_bm_bist   (702.83 x 136.97, 218 active signal pins)
```

and give each engine a 64-word window inside it. Address is a **concatenation,
not an adder**:

```
store_addr[7:0] = { engine[1:0], pc[5:0] }
```

because the engines already address 64 words (`assign a_addr = pc[5:0]` in
`pe_engine.v`), and 3 × 64 = 192 of the macro's 256 words. Nothing in the ISA
changes.

## 2. What the engines demand today

From `pe_engine.v` (lines 150–193), per instruction:

| port | when | what |
|---|---|---|
| A | `S_FETCH` | read `prog[pc]` — the instruction itself |
| B | `S_FETCH2` | read `prog[pc+1]` — chain successor |
| B | `S_EXEC` | read `prog[pc+2]` — lookahead successor |
| B | `pf_issue` | read `pf_addr` — prefetch issue |
| B | `prog_wr` | host program write |

So the steady-state cost is **1 A access + 2 B accesses per instruction**. That
is trivial with a macro per engine and decisive with one macro — see §5.

## 3. The macro options, measured from the PDK LEFs

| candidate | size (µm) | area (µm²) | signal pins | active (non-BIST) | faces |
|---|---|---|---|---|---|
| 3 × `2P_64x32_c2` (today) | 702.83 × 74.87 each | **157,863** | 450 | 450 | **3** |
| **1 × `2P_256x32_c2_bm_bist`** | 702.83 × 136.97 | **96,267** | 372 | **218** | **1** |
| 1 × `2P_512x32_c2_bm_bist` | 685.49 × 219.77 | 150,650 | 376 | 220 | 1 |
| 1 × `2P_1024x32_c2_bm_bist` | 685.49 × 385.37 | 264,167 | 380 | 222 | 1 |

Two facts the table makes obvious:

- **256×32 is the sweet spot**: it is the smallest dual-port macro that holds
  192 words, and it is **39 % smaller** than the three macros it replaces.
- **Only the `_bm_bist` variant exists** at that size. 154 of its 372 pins are
  BIST and would be tied off — that costs tie-off routing and makes the single
  face denser than the active count implies. Our current macro has no BIST pins
  at all, which is why it was a clean choice.

## 4. What it buys

| | today | proposed |
|---|---|---|
| macro area | 157,863 µm² | 96,267 µm² (**−61,596 µm²**) |
| pin faces to escape | 3 | **1** |
| macro band height | 225 µm (3 × 74.87) | **137 µm** |
| corridors needed | 2 shared 15.37 µm slots | **1**, into ~88 µm of freed band height |
| PDN footprints | three, at one x | one |
| words | 192 | 256 (64 spare) |

Against the routing problem that actually blocks us: the channel class (1,113
violations at pass 14) disappears because there is no second pin face in a slot,
and the array-crossing class (1,856) disappears once the single footprint is
obstructed on Metal2–Metal4 and the face has a real corridor. The freed 88 µm of
band height is exactly the space to give that face.

## 5. The obstacle: port bandwidth

Assume the best case the ISA allows, one instruction per three cycles (S_FETCH,
S_FETCH2, S_EXEC each one cycle). Then per engine:

- port A: 1/3 access per cycle
- port B: 2/3 access per cycle

Three engines:

| port | demand at peak | macro capacity | verdict |
|---|---|---|---|
| A | 1.0 access/cycle | 1/cycle | exactly full, no margin |
| B | **2.0 accesses/cycle** | 1/cycle | **2× oversubscribed** |

So a single 2P macro cannot feed the *current* fetch scheme at peak, before any
host loading. The average is much lower — real protocol code sits in
`WAIT_COND`/`S_SHIFT`, where fetch stops — but the design must be correct and
deterministic at the peak, and tight loops (`LOAD_CNT`/`DEC_JNZ`) reach it.

### Ways to close the gap

| # | change | effect on port B | cost |
|---|---|---|---|
| 1 | make the `pc+2` lookahead **conditional** on chain mode (it exists for the USB chained grid) | 2/3 → 1/3 per engine, i.e. 2.0 → 1.0 access/cycle | small RTL change; chain behaviour unchanged because the read only happens when chaining is armed |
| 2 | give each engine a **1-deep instruction buffer** (the existing `pf_next` mechanism generalised) | decouples fetch grant from execution; smooths the peak | moderate RTL: one register + valid per engine already mostly exists |
| 3 | **arbitration policy**: port A round-robin over the three engines; port B gives host loads priority, lookahead otherwise | makes contention deterministic | needed anyway |
| 4 | if 1+2 still leave a peak, **accept and model one-cycle fetch stalls** under contention | — | the golden model must implement the arbiter, and the cycle-exact tests must use the same policy |

Option 1 alone is arithmetically sufficient at peak (A 1.0, B 1.0), with the host
load stealing B slots while the engines are being programmed — which is before
they run. That is the version worth prototyping.

## 6. Address map and the host interface

| window | words | engine |
|---|---|---|
| `0x00–0x3F` | 64 | engine 0 |
| `0x40–0x7F` | 64 | engine 1 |
| `0x80–0xBF` | 64 | engine 2 |
| `0xC0–0xFF` | 64 | spare (scratch or chain staging) |

- `pc[5:0]` already addresses a 64-word store, so the upper two bits are free to
  be the window. Fetch, chain successor (`pc+1`) and lookahead (`pc+2`) all stay
  inside the window as long as images are ≤ 63 words — the largest shipped image
  is 54.
- The host program-load path does not change shape: `prog_waddr[5:0]` becomes
  `{engine, prog_waddr[5:0]}` at the store, so the existing per-engine register
  decode still means "write into engine *n*'s program".
- Keep the macro's `A_DLY`/`B_DLY` tied high and the BIST pins tied low, as the
  datasheet requires and as `pe_sram_256x32.v` already does for the current macro.

## 7. Verification

| item | plan |
|---|---|
| existing suites | `verif/engine` 25 + `verif/top` 22 must pass **unchanged** if arbitration is transparent (option 1 + 2) |
| window isolation | write engine 1's window, run engine 0, confirm engine 0's store unchanged and vice versa |
| concurrent fetch | three engines in tight loops at once, confirm no corruption and no lost instructions |
| load during run | host writes while engines fetch; the load must not corrupt or hang a fetch |
| arbiter liveness | no engine starves; measure worst-case fetch wait over a long run |
| access budget | instrument `a_en`/`b_en` per engine per cycle in the existing tests; report peak and 99th percentile accesses/cycle — this is the number that decides the design |
| golden model | if any stall is possible, `tools/golden.py` implements the same arbiter; otherwise document why it cannot stall |

## 8. What it does to the claims

`docs/DIFFERENTIATION.md` currently leans on "separate engines and stores, no
scheduling argument needed". With one store that becomes:

> one program memory, three disjoint 64-word windows, deterministic port
> access, and no engine can write another's window (writes exist only on the
> host port).

The isolation that matters is preserved — program *space* is disjoint and only
the host writes — but **bandwidth** becomes a shared resource, which is a weaker
statement than three private memories. The reference project runs five lanes from
one shared store, so this is a normal architecture for the class, not a
regression in kind.

## 9. Risks

1. **Peak bandwidth** — solved arithmetically by dropping the unconditional
   lookahead, but that is an assumption to verify with the instrumentation, not
   to take on faith.
2. **BIST pin clutter** — the 256×32 exists only with a BIST port; 154 tie-off
   pins on the same face the signals use.
3. **One macro is a single point of failure** for all three engines (it is a hard
   macro either way; the failure modes are the same, the blast radius differs).
4. **Re-verification cost** — 47 tests plus a new arbiter model, and the current
   DRT run is discarded either way.
5. **Timing** — two address bits of extra fanout on the macro inputs; at 60 MHz
   with a 16.67 ns period this is not expected to matter, but it is a new
   critical path from `engine[1:0]` into the macro address.

## 10. Decision gates

Do it only if all four hold:

1. Instrumented aggregate fetch is ≤ ~1.0 access/cycle per port at peak with the
   lookahead made conditional.
2. An arbiter exists that provably never stalls a shipped program, or the golden
   model implements it and the suites still pass.
3. Window isolation tests pass and the 47 existing tests are unchanged.
4. The floorplan that follows gives the single face ≥ 50 µm of corridor and the
   footprint is obstructed on Metal2–Metal4.

If gate 1 fails, the honest alternatives are the floorplan options in
`docs/IHP_SRAM_INTEGRATION.md` §6 (2 + 1 or 85 µm channels with the three
existing macros), or accepting the two-engine harden as the GDS of record.

## 11. Effort, roughly

| step | estimate |
|---|---|
| instrumentation + access budget across the suites | half a day |
| store module + arbiter + address map, RTL | half a day to a day |
| golden model + tests | a day |
| re-harden (synthesis, one macro, obstructed footprint, DRT) | overnight |

It is a day of engineering and a night of compute — comparable to three floorplan
experiments, but it removes a pin face instead of rearranging the ones we have.
