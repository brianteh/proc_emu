//! Bus-functional models and platform for the UVM-like Rust layer.
//!
//! `Platform<W>` combines the Verilated `pe_top` (`Sim`) with a host SPI
//! register-bus BFM and a pluggable external-wire model `W`.  The wire model
//! supplies engine virtual-pin inputs and observes outputs every cycle; this
//! is what lets a behavioural SPI/I2C peer stay live even while the host SPI
//! loader is still clocking a just-starting engine.
use crate::sim::{Outputs, Sim};
use crate::uvm::{
    Driver, Monitor, Result, SeqItem, Transaction, UvmError,
};
use std::collections::VecDeque;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

// --------------------------------------------------------------- program I/O
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PinMap {
    pub data: u8,
    pub clk: u8,
    pub aux: u8,
    pub din: u8,
    pub cin: u8,
    pub ain: u8,
}

impl Default for PinMap {
    fn default() -> Self {
        Self { data: 31, clk: 31, aux: 31, din: 31, cin: 31, ain: 31 }
    }
}

impl PinMap {
    pub fn new(data: u8, clk: u8, aux: u8, din: u8, cin: u8, ain: u8) -> Self {
        Self { data, clk, aux, din, cin, ain }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ProgramCfg {
    pub bit_period: u16,
    pub codec: u16,
    pub crc_poly: u32,
    pub crc_ctrl: u16,
    pub crc_resid: u32,
    pub map: PinMap,
}

impl Default for ProgramCfg {
    fn default() -> Self {
        Self {
            bit_period: 0,
            codec: 0,
            crc_poly: 0,
            crc_ctrl: 0,
            crc_resid: 0,
            map: PinMap::default(),
        }
    }
}

pub fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .canonicalize()
        .expect("repository root")
}

fn parse_cfg_json(text: &str) -> ProgramCfg {
    let mut cfg = ProgramCfg::default();
    for line in text.lines() {
        let l = line.trim();
        if let Some((k, v)) = l.split_once(':') {
            let key = k.trim().trim_matches('"');
            let val = v.trim().trim_end_matches(',').trim_matches('"');
            match key {
                "bit_period" => cfg.bit_period = val.parse().unwrap_or(0),
                "codec" => cfg.codec = val.parse().unwrap_or(0),
                "crc_poly" => cfg.crc_poly = val.parse().unwrap_or(0),
                "crc_ctrl" => cfg.crc_ctrl = val.parse().unwrap_or(0),
                "crc_resid" => cfg.crc_resid = val.parse().unwrap_or(0),
                "DATA" => cfg.map.data = val.parse().unwrap_or(31),
                "CLK" => cfg.map.clk = val.parse().unwrap_or(31),
                "AUX" => cfg.map.aux = val.parse().unwrap_or(31),
                "DIN" => cfg.map.din = val.parse().unwrap_or(31),
                "CIN" => cfg.map.cin = val.parse().unwrap_or(31),
                "AIN" => cfg.map.ain = val.parse().unwrap_or(31),
                _ => {}
            }
        }
    }
    cfg
}

/// Load an assembled `.bin` + `.cfg.json`; if the assembler output is
/// missing, invoke `python3 tools/asm.py programs/<stem>.asm -o build/<stem>`
/// automatically so `cargo test` is self-contained.
pub fn load_program(stem: &str) -> (Vec<u32>, ProgramCfg) {
    let root = repo_root();
    let build = root.join("build");
    let bin_path = build.join(format!("{stem}.bin"));
    let cfg_path = build.join(format!("{stem}.cfg.json"));
    if !bin_path.exists() || !cfg_path.exists() {
        let _ = fs::create_dir_all(&build);
        let out_base = build.join(stem);
        let status = Command::new("python3")
            .arg(root.join("tools").join("asm.py"))
            .arg(root.join("programs").join(format!("{stem}.asm")))
            .arg("-o")
            .arg(&out_base)
            .current_dir(&root)
            .status()
            .expect("failed to launch python3 tools/asm.py");
        assert!(status.success(), "assembler failed for {stem}");
    }
    let blob = fs::read(&bin_path).unwrap_or_else(|e| panic!("read {bin_path:?}: {e}"));
    assert!(blob.len() % 4 == 0, "program {stem} size not word aligned");
    let words: Vec<u32> = blob
        .chunks_exact(4)
        .map(|c| u32::from_be_bytes([c[0], c[1], c[2], c[3]]))
        .collect();
    let cfg_text =
        fs::read_to_string(&cfg_path).unwrap_or_else(|e| panic!("read {cfg_path:?}: {e}"));
    (words, parse_cfg_json(&cfg_text))
}

pub fn in_map(cfg: &ProgramCfg) -> u32 {
    (((cfg.map.ain & 0x1F) as u32) << 10)
        | (((cfg.map.cin & 0x1F) as u32) << 5)
        | (cfg.map.din & 0x1F) as u32
}

pub fn out_map(cfg: &ProgramCfg) -> u32 {
    (((cfg.map.aux & 0x1F) as u32) << 10)
        | (((cfg.map.clk & 0x1F) as u32) << 5)
        | (cfg.map.data & 0x1F) as u32
}

// ---------------------------------------------------------------- wire model
/// External wire/pin environment seen by the DUT each cycle.
pub trait Wire {
    /// Return `(ext_in[4:0], ext_uio[7:0])` for the upcoming cycle.
    /// `ext_in` bit vp drives virtual pin vp (0..4, input-only bank) and is
    /// shifted into ui_in[7:3] by `HostPins::ui`.
    fn pins(&mut self) -> (u8, u8);
    /// Called after the rising edge with the outputs and the exact external
    /// inputs that were applied during that cycle.
    fn on_cycle(&mut self, out: &Outputs, ext_in: u8, ext_uio: u8);
}

/// Constant external pins (host-only setup/reads with idle protocol lines).
pub struct IdleWire {
    pub ext_in: u8,
    pub ext_uio: u8,
}

impl IdleWire {
    pub fn new(ext_in: u8, ext_uio: u8) -> Self {
        Self { ext_in: ext_in & 0x1F, ext_uio }
    }
}

impl Wire for IdleWire {
    fn pins(&mut self) -> (u8, u8) {
        (self.ext_in, self.ext_uio)
    }
    fn on_cycle(&mut self, _out: &Outputs, _ei: u8, _eu: u8) {}
}

/// Resolved level on a bidirectional push-pull vpin (5..12), matching the
/// top-level pin resolver used by the cocotb harness.
pub fn term_level(out: &Outputs, vp: u8, ext_uio: u8) -> u8 {
    if (5..=12).contains(&vp) {
        let idx = vp - 5;
        if ((out.uio_oe >> idx) & 1) != 0 {
            (out.uio_out >> idx) & 1
        } else {
            (ext_uio >> idx) & 1
        }
    } else {
        0
    }
}

/// Resolved level on an open-drain vpin: the engine only pulls low when it
/// drives 0 with output enable; otherwise the external pull-up/pulldown wins.
pub fn open_drain_level(out: &Outputs, vp: u8, ext_uio: u8) -> u8 {
    if (5..=12).contains(&vp) {
        let idx = vp - 5;
        let oe = (out.uio_oe >> idx) & 1;
        let lvl = (out.uio_out >> idx) & 1;
        if oe != 0 && lvl == 0 {
            0
        } else {
            (ext_uio >> idx) & 1
        }
    } else {
        1
    }
}

// --------------------------------------------------------------- host SPI BFM
#[derive(Clone, Copy, Debug)]
pub struct HostPins {
    pub cs: u8,
    pub sclk: u8,
    pub mosi: u8,
}

impl Default for HostPins {
    fn default() -> Self {
        Self { cs: 1, sclk: 0, mosi: 0 }
    }
}

impl HostPins {
    pub fn ui(&self, ext_in: u8) -> u8 {
        ((self.cs & 1) | ((self.sclk & 1) << 1) | ((self.mosi & 1) << 2)
            | ((ext_in & 0x1F) << 3)) as u8
    }
}

/// Chip platform: Verilated top + host SPI pins + pluggable wire model.
pub struct Platform<W: Wire> {
    pub sim: Sim,
    pub wire: W,
    pub host: HostPins,
    pub trace: Vec<Outputs>,
}

impl<W: Wire> Platform<W> {
    pub fn new(wire: W) -> Self {
        let mut sim = Sim::new();
        sim.reset();
        Self { sim, wire, host: HostPins::default(), trace: Vec::new() }
    }

    pub fn cycle(&mut self) -> Outputs {
        let (ei, eu) = self.wire.pins();
        let ui = self.host.ui(ei);
        let out = self.sim.step(ui, eu & 0xFF, true);
        self.trace.push(out);
        self.wire.on_cycle(&out, ei, eu);
        out
    }

    /// One 5-byte host SPI register transaction, matching harness_top.py.
    pub fn spi_xfer(&mut self, cmd: u8, data: u32, read: bool) -> Option<u32> {
        self.host.cs = 1;
        self.host.sclk = 0;
        self.host.mosi = 0;
        for _ in 0..4 {
            self.cycle();
        }
        self.host.cs = 0;
        self.host.sclk = 0;
        self.host.mosi = 0;
        for _ in 0..4 {
            self.cycle();
        }
        let mut payload = vec![((cmd & 0x7F) | if read { 0x80 } else { 0 }) & 0xFF];
        if read {
            payload.extend_from_slice(&[0, 0, 0, 0]);
        } else {
            payload.push(((data >> 24) & 0xFF) as u8);
            payload.push(((data >> 16) & 0xFF) as u8);
            payload.push(((data >> 8) & 0xFF) as u8);
            payload.push((data & 0xFF) as u8);
        }
        let mut miso: u32 = 0;
        for (bi, b) in payload.iter().enumerate() {
            for i in (0..8).rev() {
                self.host.mosi = (b >> i) & 1;
                self.host.sclk = 0;
                for _ in 0..4 {
                    self.cycle();
                }
                self.host.sclk = 1;
                let mut bit = 0u32;
                for k in 0..4 {
                    let out = self.cycle();
                    if k == 1 {
                        bit = (out.uo_out & 1) as u32;
                    }
                }
                if bi >= 1 {
                    miso = ((miso << 1) | bit) & 0xFFFF_FFFF;
                }
            }
        }
        self.host.cs = 1;
        self.host.sclk = 0;
        self.host.mosi = 0;
        for _ in 0..4 {
            self.cycle();
        }
        if read { Some(miso) } else { None }
    }

    pub fn spi_write(&mut self, addr: u8, data: u32) {
        let _ = self.spi_xfer(addr & 0x7F, data, false);
    }

    pub fn spi_read(&mut self, addr: u8) -> u32 {
        self.spi_xfer(addr & 0x7F, 0, true).unwrap_or(0)
    }

    /// Program an engine through the host SPI loader; mirrors
    /// harness_top.load_engine() including CRC/config shadow registers.
    pub fn load_engine(
        &mut self,
        eng: u8,
        stem: &str,
        bp: Option<u16>,
        maps: Option<PinMap>,
    ) -> (Vec<u32>, ProgramCfg) {
        let (words, mut cfg) = load_program(stem);
        if let Some(m) = maps {
            cfg.map = m;
        }
        let base = 0x10u8 + 0x10u8 * eng;
        self.spi_write(base + 0xD, 0);
        for w in &words {
            self.spi_write(base + 0xE, *w);
        }
        self.spi_write(base + 0x1, in_map(&cfg));
        let period = bp.unwrap_or(cfg.bit_period);
        self.spi_write(base + 0x3, period as u32);
        self.spi_write(base + 0x4, cfg.codec as u32);
        self.spi_write(base + 0x5, (cfg.crc_poly & 0xFFFF) as u32);
        self.spi_write(base + 0x6, cfg.crc_ctrl as u32);
        self.spi_write(base + 0x8, (cfg.crc_resid & 0xFFFF) as u32);
        let hi = (((cfg.crc_resid >> 16) & 0xFFFF) << 16)
            | ((cfg.crc_poly >> 16) & 0xFFFF);
        self.spi_write(base + 0x0, hi);
        self.spi_write(base + 0xF, out_map(&cfg));
        (words, cfg)
    }

    pub fn start_engine(&mut self, eng: u8) {
        let base = 0x10u8 + 0x10u8 * eng;
        self.spi_write(base + 0x7, 1);
    }

    pub fn engine_rx_status(&mut self, eng: u8) -> u32 {
        let base = 0x10u8 + 0x10u8 * eng;
        self.spi_read(base + 0xC)
    }

    pub fn drain_engine_rx(&mut self, eng: u8) -> Vec<u8> {
        let base = 0x10u8 + 0x10u8 * eng;
        let mut got = Vec::new();
        loop {
            let st = self.spi_read(base + 0xC);
            let cnt = (st >> 1) & 0x1F;
            if cnt == 0 {
                break;
            }
            got.push((self.spi_read(base + 0xA) & 0xFF) as u8);
        }
        got
    }
}

// ----------------------------------------------------------- host driver/agent
#[derive(Clone, Debug)]
pub enum HostSpiOp {
    Write { addr: u8, data: u32 },
    Read { addr: u8 },
    Expect { addr: u8, value: u32, mask: u32 },
}

impl SeqItem for HostSpiOp {
    fn kind(&self) -> &'static str {
        "HostSpiOp"
    }
}

pub struct HostSpiDriver {
    pub reads: Vec<u32>,
}

impl Default for HostSpiDriver {
    fn default() -> Self {
        Self { reads: Vec::new() }
    }
}

impl<W: Wire> Driver<W> for HostSpiDriver {
    type Item = HostSpiOp;
    fn drive(&mut self, plat: &mut Platform<W>, item: &Self::Item) -> Result<()> {
        match item {
            HostSpiOp::Write { addr, data } => plat.spi_write(*addr, *data),
            HostSpiOp::Read { addr } => {
                let v = plat.spi_read(*addr);
                self.reads.push(v);
            }
            HostSpiOp::Expect { addr, value, mask } => {
                let got = plat.spi_read(*addr);
                if (got & *mask) != (*value & *mask) {
                    return Err(UvmError::Mismatch(format!(
                        "host register 0x{:02x}: read 0x{:08x}, expected 0x{:08x} (mask 0x{:08x})",
                        addr, got, value, mask
                    )));
                }
                self.reads.push(got);
            }
        }
        Ok(())
    }
}

// --------------------------------------------------------------- UART helpers
pub fn uart_wave(byte: u8, bp: usize) -> Vec<u8> {
    let mut bits = Vec::with_capacity(10);
    bits.push(0u8);
    for b in 0..8 {
        bits.push((byte >> b) & 1);
    }
    bits.push(1);
    let mut wave = Vec::with_capacity(bits.len() * bp);
    for bit in bits {
        wave.extend(std::iter::repeat(bit).take(bp));
    }
    wave
}

/// Leading idle + 8N1 frame + trailing idle on an input-only vpin (0..4),
/// returned as cycle-by-cycle ext_in masks.
pub fn uart_mask_wave(byte: u8, bp: usize, vp: u8) -> Vec<u8> {
    let mut out = Vec::new();
    out.extend(std::iter::repeat(1u8 << vp).take(2 * bp));
    for lvl in uart_wave(byte, bp) {
        out.push((lvl & 1) << vp);
    }
    out.extend(std::iter::repeat(1u8 << vp).take(4 * bp));
    out
}

fn uart_level(out: &Outputs, vpin: u8) -> u8 {
    if (5..=12).contains(&vpin) {
        let idx = vpin - 5;
        if ((out.uio_oe >> idx) & 1) != 0 {
            (out.uio_out >> idx) & 1
        } else {
            1 // released UART TX line idles high
        }
    } else {
        1
    }
}

pub fn decode_uart_levels(levels: &[u8], bp: usize) -> Vec<u8> {
    let mut frames = Vec::new();
    let mut i = 0usize;
    let n = levels.len();
    while i + 1 < n {
        if levels[i] == 1 && levels[i + 1] == 0 {
            let start = i + 1;
            let mut byte = 0u8;
            let mut ok = true;
            for b in 0..8 {
                let idx = start + bp + b * bp + bp / 2;
                if idx >= n {
                    ok = false;
                    break;
                }
                if levels[idx] != 0 {
                    byte |= 1 << b;
                }
            }
            if ok {
                let stop = start + 9 * bp + bp / 2 + 2;
                if stop < n && levels[stop] == 1 {
                    frames.push(byte);
                    i = stop;
                    continue;
                }
            }
        }
        i += 1;
    }
    frames
}

pub fn decode_uart_trace(trace: &[Outputs], bp: usize, vpin: u8) -> Vec<u8> {
    let levels: Vec<u8> = trace.iter().map(|o| uart_level(o, vpin)).collect();
    decode_uart_levels(&levels, bp)
}

/// Monitor that decodes 8N1 frames from the platform trace and emits new
/// UART transactions.
pub struct UartTxMonitor {
    pub bp: usize,
    pub vpin: u8,
    emitted: usize,
}

impl UartTxMonitor {
    pub fn new(bp: usize, vpin: u8) -> Self {
        Self { bp, vpin, emitted: 0 }
    }
}

impl<W: Wire> Monitor<W> for UartTxMonitor {
    fn sample(&mut self, plat: &Platform<W>, emit: &mut dyn FnMut(Transaction)) {
        let frames = decode_uart_trace(&plat.trace, self.bp, self.vpin);
        for f in frames.iter().skip(self.emitted) {
            emit(Transaction::Uart { byte: *f });
        }
        self.emitted = frames.len();
    }
}

// --------------------------------------------------------------- SPI models
#[derive(Clone, Debug)]
pub struct SpiPeer {
    pub cpol: u8,
    pub cpha: u8,
    pub tx: VecDeque<u8>,
    pub rx: Vec<u8>,
    pub miso_bit: u8,
    mosi_sh: u8,
    prev_clk: u8,
    prev_cs: u8,
    bit_i: u8,
    cur_tx: Option<u8>,
    pub frames: u32,
}

impl SpiPeer {
    pub fn new(cpol: u8, cpha: u8, tx_bytes: &[u8]) -> Self {
        Self {
            cpol: cpol & 1,
            cpha: cpha & 1,
            tx: tx_bytes.iter().copied().collect(),
            rx: Vec::new(),
            miso_bit: 1,
            mosi_sh: 0,
            prev_clk: cpol & 1,
            prev_cs: 1,
            bit_i: 0,
            cur_tx: None,
            frames: 0,
        }
    }

    fn present(&mut self, idx: u8) {
        self.miso_bit = if let Some(t) = self.cur_tx {
            if idx < 8 { (t >> (7 - idx)) & 1 } else { 1 }
        } else {
            1
        };
    }

    /// Spec-level CPOL/CPHA peer tick: CPHA selects leading/trailing capture
    /// edge; data changes on the opposite (shift) edge.
    pub fn tick(&mut self, mosi: u8, clk: u8, cs: u8) {
        if self.prev_cs == 1 && cs == 0 {
            self.cur_tx = self.tx.pop_front();
            self.mosi_sh = 0;
            self.bit_i = 0;
            self.present(0);
            self.frames += 1;
        }
        if cs == 0 {
            let leading = self.prev_clk == self.cpol && clk != self.cpol;
            let trailing = self.prev_clk != self.cpol && clk == self.cpol;
            let (sample, shift) = if self.cpha == 0 {
                (leading, trailing)
            } else {
                (trailing, leading)
            };
            if sample {
                self.mosi_sh = (self.mosi_sh << 1) | (mosi & 1);
                self.bit_i += 1;
                if self.bit_i == 8 {
                    self.rx.push(self.mosi_sh);
                }
            }
            if shift {
                self.present(self.bit_i);
            }
        }
        self.prev_clk = clk & 1;
        self.prev_cs = cs & 1;
    }
}

/// Wire model wrapping a `SpiPeer` attached to a DUT SPI master engine.
pub struct SpiPeerWire {
    pub peer: SpiPeer,
    pub data_vp: u8,
    pub clk_vp: u8,
    pub aux_vp: u8,
    pub miso_vp: u8,
    pub base_ext_in: u8,
    pub base_ext_uio: u8,
}

impl SpiPeerWire {
    pub fn new(
        cpol: u8,
        cpha: u8,
        tx_bytes: &[u8],
        data_vp: u8,
        clk_vp: u8,
        aux_vp: u8,
        miso_vp: u8,
    ) -> Self {
        Self {
            peer: SpiPeer::new(cpol, cpha, tx_bytes),
            data_vp,
            clk_vp,
            aux_vp,
            miso_vp,
            base_ext_in: 0,
            base_ext_uio: 0,
        }
    }
}

impl Wire for SpiPeerWire {
    fn pins(&mut self) -> (u8, u8) {
        let ei = self.base_ext_in | ((self.peer.miso_bit & 1) << self.miso_vp);
        (ei & 0x1F, self.base_ext_uio)
    }
    fn on_cycle(&mut self, out: &Outputs, _ei: u8, eu: u8) {
        let mosi = term_level(out, self.data_vp, eu);
        let clk = term_level(out, self.clk_vp, eu);
        let cs = term_level(out, self.aux_vp, eu);
        self.peer.tick(mosi, clk, cs);
    }
}

/// External SPI-master waveform for a DUT SPI slave engine.  Four half-period
/// phases per bit keep MOSI stable at both possible capture edges.
pub fn spi_frame_masks(
    byte: u8,
    cpol: u8,
    half: usize,
    cs_vp: u8,
    sclk_vp: u8,
    mosi_vp: u8,
) -> Vec<u8> {
    let setup = 3usize;
    let hold = 2usize;
    let gap = 4usize;
    let mut out = Vec::new();
    let push = |out: &mut Vec<u8>, n: usize, mosi: u8, clk: u8, cs: u8| {
        let mask = (((cs & 1) << cs_vp)
            | ((clk & 1) << sclk_vp)
            | ((mosi & 1) << mosi_vp)) as u8;
        out.extend(std::iter::repeat(mask).take(n));
    };
    push(&mut out, setup * half, 0, cpol, 0);
    for k in (0..8).rev() {
        let bit = (byte >> k) & 1;
        push(&mut out, half, bit, cpol, 0);
        push(&mut out, half, bit, 1 - cpol, 0);
        push(&mut out, half, bit, 1 - cpol, 0);
        push(&mut out, half, bit, cpol, 0);
    }
    push(&mut out, hold * half, 0, cpol, 0);
    push(&mut out, gap * half, 0, cpol, 1);
    out
}

// --------------------------------------------------------------- I2C target
#[derive(Clone, Debug)]
pub struct I2cTarget {
    pub read_byte: u8,
    pub stretch_cycles: u32,
    pub pull_sda: bool,
    pub pull_scl: bool,
    stretch_done: bool,
    started: bool,
    prev_sda: u8,
    prev_scl: u8,
    bits: Vec<u8>,
    pub rx_bytes: Vec<u8>,
    mode: Option<char>,
    await_ack: bool,
    ack_clock: u8,
    tx_bit_i: u8,
}

impl I2cTarget {
    pub const ADDR_W: u8 = 0x50;
    pub const ADDR_R: u8 = 0x51;

    pub fn new(read_byte: u8, stretch_cycles: u32) -> Self {
        Self {
            read_byte,
            stretch_cycles,
            pull_sda: false,
            pull_scl: false,
            stretch_done: false,
            started: false,
            prev_sda: 1,
            prev_scl: 1,
            bits: Vec::new(),
            rx_bytes: Vec::new(),
            mode: None,
            await_ack: false,
            ack_clock: 0,
            tx_bit_i: 0,
        }
    }

    fn begin_ack(&mut self) {
        self.await_ack = true;
        self.tx_bit_i = 0;
    }

    pub fn tick(&mut self, sda: u8, scl: u8) {
        if self.prev_scl == 1 && scl == 1 && self.prev_sda == 1 && sda == 0 {
            self.started = true;
            self.bits.clear();
            self.mode = None;
            self.tx_bit_i = 0;
            self.pull_sda = false;
        }
        if self.prev_scl == 1 && scl == 1 && self.prev_sda == 0 && sda == 1 {
            self.started = false;
            self.pull_sda = false;
        }
        if self.started {
            if self.prev_scl == 0 && scl == 1 {
                if !(self.ack_clock > 0 || self.await_ack) {
                    self.bits.push(sda);
                    if self.bits.len() == 8 {
                        let mut b = 0u8;
                        for bit in &self.bits {
                            b = (b << 1) | (bit & 1);
                        }
                        self.rx_bytes.push(b);
                        self.bits.clear();
                        if self.mode.is_none() {
                            if (b >> 1) == Self::ADDR_W {
                                self.mode = Some(if (b & 1) == 0 { 'W' } else { 'R' });
                                self.begin_ack();
                            } else {
                                self.mode = Some('X');
                            }
                        } else if self.mode == Some('W') {
                            self.begin_ack();
                        }
                    }
                }
            }
            if self.prev_scl == 1 && scl == 0 {
                if self.await_ack {
                    self.pull_sda = true;
                    self.await_ack = false;
                    self.ack_clock = 1;
                } else if self.ack_clock > 0 {
                    self.ack_clock -= 1;
                    if self.ack_clock == 0 {
                        self.pull_sda = false;
                        if self.stretch_cycles > 0 && !self.stretch_done {
                            self.stretch_done = true;
                            self.pull_scl = true;
                        }
                    }
                }
                if self.mode == Some('R') && self.ack_clock == 0 && !self.await_ack {
                    if self.tx_bit_i < 8 {
                        let bit = (self.read_byte >> (7 - self.tx_bit_i)) & 1;
                        self.pull_sda = bit == 0;
                        self.tx_bit_i += 1;
                    } else {
                        self.pull_sda = false;
                    }
                }
            }
        }
        if self.pull_scl && scl == 0 {
            if self.stretch_cycles > 0 {
                self.stretch_cycles -= 1;
            }
            if self.stretch_cycles == 0 {
                self.pull_scl = false;
            }
        }
        self.prev_sda = sda & 1;
        self.prev_scl = scl & 1;
    }
}

/// Wire model wrapping an open-drain I2C target on two bidirectional vpins.
pub struct I2cTargetWire {
    pub target: I2cTarget,
    pub sda_vp: u8,
    pub scl_vp: u8,
    pub base_ext_in: u8,
    pub extra_ext_uio: u8,
    pub stretched_cycles: u32,
}

impl I2cTargetWire {
    pub fn new(read_byte: u8, stretch_cycles: u32, sda_vp: u8, scl_vp: u8) -> Self {
        Self {
            target: I2cTarget::new(read_byte, stretch_cycles),
            sda_vp,
            scl_vp,
            base_ext_in: 0,
            extra_ext_uio: 0,
            stretched_cycles: 0,
        }
    }
}

impl Wire for I2cTargetWire {
    fn pins(&mut self) -> (u8, u8) {
        let mut eu = self.extra_ext_uio;
        let sb = 1u8 << (self.sda_vp - 5);
        let cb = 1u8 << (self.scl_vp - 5);
        if self.target.pull_sda { eu &= !sb; } else { eu |= sb; }
        if self.target.pull_scl { eu &= !cb; } else { eu |= cb; }
        (self.base_ext_in & 0x1F, eu)
    }
    fn on_cycle(&mut self, out: &Outputs, _ei: u8, eu: u8) {
        let sda = open_drain_level(out, self.sda_vp, eu);
        let scl = open_drain_level(out, self.scl_vp, eu);
        self.target.tick(sda, scl);
        if self.target.pull_scl {
            self.stretched_cycles += 1;
        }
    }
}

// ---------------------------------------------------------- waveform wire
/// Cycle-indexed waveform for an external protocol master (UART RX or SPI
/// slave stimulus).  While inactive it holds `idle_mask`; `start()` begins
/// the waveform after program load/start has finished.
pub struct WaveWire {
    pub active: bool,
    pub masks: Vec<u8>,
    pub idx: usize,
    pub idle_mask: u8,
    pub ext_uio: u8,
}

impl WaveWire {
    pub fn new(masks: Vec<u8>, idle_mask: u8, ext_uio: u8) -> Self {
        Self { active: false, masks, idx: 0, idle_mask: idle_mask & 0x1F, ext_uio }
    }
    pub fn start(&mut self) {
        self.active = true;
        self.idx = 0;
    }
    pub fn current_mask(&self) -> u8 {
        if self.active && !self.masks.is_empty() {
            self.masks[self.idx.min(self.masks.len() - 1)]
        } else {
            self.idle_mask
        }
    }
}

impl Wire for WaveWire {
    fn pins(&mut self) -> (u8, u8) {
        (self.current_mask(), self.ext_uio)
    }
    fn on_cycle(&mut self, _out: &Outputs, _ei: u8, _eu: u8) {
        if self.active && !self.masks.is_empty() && self.idx + 1 < self.masks.len() {
            self.idx += 1;
        }
    }
}
