//! Rust UVM-like bridge data-rate tests: matched service rate (no drops over a
//! sustained S5->S5 stream) versus sustained unmatched rate (the buffer-then-
//! drop bridge contract loses surplus frames while continuing to deliver).
mod common;

use pe_uvm::bfm::*;
use pe_uvm::sim::Outputs;
use pe_uvm::uvm::*;
use std::collections::VecDeque;
use std::result::Result;

#[derive(Clone, Debug)]
struct S5Peer {
    tx: VecDeque<u8>,
    rx: Vec<u8>,
    sh: u8,
    bit_i: u8,
    cur: Option<u8>,
    miso: u8,
    prev_clk: u8,
    prev_cs: u8,
    frames: u32,
    clocks: u32,
}

impl S5Peer {
    fn new() -> Self {
        Self {
            tx: VecDeque::new(),
            rx: Vec::new(),
            sh: 0,
            bit_i: 0,
            cur: None,
            miso: 1,
            prev_clk: 0,
            prev_cs: 1,
            frames: 0,
            clocks: 0,
        }
    }
    fn tick(&mut self, mosi: u8, clk: u8, cs: u8) {
        if self.prev_cs == 1 && cs == 0 {
            self.frames += 1;
            self.cur = self.tx.pop_front();
            self.sh = 0;
            self.bit_i = 0;
            self.miso = match self.cur {
                Some(c) => (c >> 7) & 1,
                None => 1,
            };
        }
        if self.prev_clk == 0 && clk == 1 && cs == 0 {
            self.clocks += 1;
            self.sh = (self.sh << 1) | (mosi & 1);
            if self.bit_i == 4 {
                self.rx.push(self.sh & 0x1F);
            }
            self.bit_i += 1;
        } else if self.prev_clk == 1 && clk == 0 && cs == 0 {
            if let Some(c) = self.cur {
                if self.bit_i < 5 {
                    self.miso = (c >> (7 - self.bit_i)) & 1;
                }
            }
        }
        self.prev_clk = clk & 1;
        self.prev_cs = cs & 1;
    }
}

struct S5RateWire {
    peer: S5Peer,
    prev_prod_clk: u8,
    prod_clk_edges: u32,
}

impl S5RateWire {
    fn new() -> Self {
        Self { peer: S5Peer::new(), prev_prod_clk: 0, prod_clk_edges: 0 }
    }
}

impl Wire for S5RateWire {
    fn pins(&mut self) -> (u8, u8) {
        // Data-in vpin3 held high, no external data on bidirectional pins;
        // vpin10 CS has an external pull-up so it idles high before the sink
        // starts driving it.
        (1 << 3, 1 << (10 - 5))
    }
    fn on_cycle(&mut self, out: &Outputs, _ei: u8, eu: u8) {
        // Producer clock is on vpin5 (uio bit0); count rising edges.
        let pclk = term_level(out, 5, eu);
        if self.prev_prod_clk == 0 && pclk == 1 {
            self.prod_clk_edges += 1;
        }
        self.prev_prod_clk = pclk;
        // Sink S5 wires: DATA=vpin8, CLK=vpin9, CS=vpin10.
        let mosi = term_level(out, 8, eu);
        let clk = term_level(out, 9, eu);
        let cs = term_level(out, 10, eu);
        self.peer.tick(mosi, clk, cs);
    }
}

fn run_s5_rate_case(prod_bp: u16, sink_bp: u16, cycles: usize) -> (u32, Vec<u8>, u32) {
    let mut plat = Platform::new(S5RateWire::new());
    // Producer: madeup_sync5_gen auto-clock on CLK=vpin5, data in DIN=vpin3.
    plat.load_engine(0, "madeup_sync5_gen", Some(prod_bp),
                     Some(PinMap::new(31, 5, 31, 3, 31, 31)));
    // Sink: madeup_sync5_tx on DATA=8, CLK=9, AUX=10.
    plat.load_engine(1, "madeup_sync5_tx", Some(sink_bp),
                     Some(PinMap::new(8, 9, 10, 31, 31, 31)));
    plat.spi_write(0x08, 0x81); // source 0 -> dest 1
    plat.spi_write(0x07, 0x01); // enable source 0
    plat.start_engine(1);
    plat.start_engine(0);
    for _ in 0..cycles {
        plat.cycle();
    }
    let produced = plat.wire.prod_clk_edges / 5;
    let rx = plat.wire.peer.rx.clone();
    let frames = plat.wire.peer.frames;
    (produced, rx, frames)
}

#[test]
fn bridge_rate_matched_sustained() -> Result<(), UvmError> {
    let _g = common::lock();
    let (produced, delivered_bytes, frames) = run_s5_rate_case(16, 10, 4000);
    let delivered = delivered_bytes.len() as u32;
    let mut env = Env::new("bridge_rate_matched_sustained");
    env.cover("bridge_rate=matched");
    env.cover("bridge_drop=none");
    assert!(produced >= 15, "only {produced} producer frames in window");
    assert!(
        delivered >= produced - 4,
        "matched-rate stream dropped frames: produced {produced}, delivered {delivered}"
    );
    assert!(delivered <= produced, "delivered {delivered} > produced {produced}");
    assert!(frames - delivered <= 1, "frames {frames}, complete {delivered}");
    // With DIN held high, the unpaced S5 receiver's first 5-bit word is 0x1F
    // (funnel reset) and subsequent shifts accumulate to 0xFF in ISR[7:0];
    // the 5-bit sink therefore emits 00011 (0x03) first, then 11111 (0x1F).
    assert!(delivered_bytes.iter().all(|b| *b == 0x03 || *b == 0x1F),
            "delivered S5 words must remain intact: {delivered_bytes:?}");
    assert_eq!(delivered_bytes.last().copied(), Some(0x1F));
    env.expect(Transaction::BridgeByte { src: 0, dst: 1, byte: 0x1F });
    if let Some(b) = delivered_bytes.last() {
        env.observe(Transaction::BridgeByte { src: 0, dst: 1, byte: *b });
    }
    let summary = env.finish()?;
    println!(
        "{summary}; produced={produced} delivered={delivered} frames={frames}"
    );
    Ok(())
}

#[test]
fn bridge_rate_unmatched_sustained_drops() -> Result<(), UvmError> {
    let _g = common::lock();
    let (produced, delivered_bytes, frames) = run_s5_rate_case(6, 24, 4000);
    let delivered = delivered_bytes.len() as u32;
    let mut env = Env::new("bridge_rate_unmatched_sustained_drops");
    env.cover("bridge_rate=unmatched");
    env.cover("bridge_drop=expected");
    assert!(produced >= 60, "only {produced} producer frames in window");
    assert!(delivered > 0, "sink delivered nothing under rate mismatch");
    assert!(
        delivered < produced - 20,
        "unmatched-rate stream should drop frames: produced {produced}, delivered {delivered}"
    );
    assert!(frames - delivered <= 1, "frames {frames}, complete {delivered}");
    assert!(delivered_bytes.iter().all(|b| *b == 0x03 || *b == 0x1F),
            "delivered S5 words must remain intact under drops: {delivered_bytes:?}");
    assert_eq!(delivered_bytes.last().copied(), Some(0x1F));
    env.expect(Transaction::BridgeByte { src: 0, dst: 1, byte: 0x1F });
    if let Some(b) = delivered_bytes.last() {
        env.observe(Transaction::BridgeByte { src: 0, dst: 1, byte: *b });
    }
    let summary = env.finish()?;
    println!(
        "{summary}; produced={produced} delivered={delivered} frames={frames}"
    );
    Ok(())
}
