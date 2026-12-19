//! Marlin bindings and lean BFMs for fast protocol-emulator stress testing.
//!
//! Marlin invokes Verilator directly (no Python/VPI loop), caches the shared
//! model, and exposes every `pe_top` port as a typed Rust struct field.  The
//! helpers here implement only what the stress suite needs: host SPI loader,
//! program/config parser, SPI CPOL/CPHA peer, UART waveform/decode, and an
//! external wire hook so peers stay live while host transactions clock.
use marlin::verilog::prelude::*;
use marlin::verilator::{AsDynamicVerilatedModel, VerilatorRuntime, VerilatorRuntimeOptions};
use std::collections::VecDeque;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

#[verilog(src = "../../src/pe_top.v", name = "pe_top")]
pub struct PeTop;

pub fn make_runtime(manifest: &Path) -> Result<VerilatorRuntime, Box<dyn std::error::Error>> {
    let repo = manifest.join("..").join("..").canonicalize().expect("repo root");
    let src = repo.join("src");
    let sources = vec![
        src.join("pe_top.v"),
        src.join("pe_engine.v"),
        src.join("pe_sync.v"),
        src.join("spi_slave.v"),
        manifest.join("src").join("pe_sram_256x32_marin.v"),
    ];
    let includes: Vec<PathBuf> = Vec::new();
    let artifact = manifest.join("target").join("marlin_artifacts");
    let source_refs: Vec<&Path> = sources.iter().map(|p| p.as_path()).collect();
    let include_refs: Vec<&Path> = includes.iter().map(|p| p.as_path()).collect();
    Ok(VerilatorRuntime::new(
        &artifact,
        &source_refs,
        &include_refs,
        [],
        VerilatorRuntimeOptions::default(),
    )?)
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Out {
    pub uo_out: u8,
    pub uio_out: u8,
    pub uio_oe: u8,
    pub cycle: u64,
}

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

fn parse_cfg_json(text: &str) -> ProgramCfg {
    let mut cfg = ProgramCfg::default();
    for line in text.lines() {
        if let Some((k, v)) = line.trim().split_once(':') {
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

pub fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .canonicalize()
        .expect("repo root")
}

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
            .expect("launch assembler");
        assert!(status.success(), "assembler failed for {stem}");
    }
    let blob = fs::read(&bin_path).unwrap_or_else(|e| panic!("read {bin_path:?}: {e}"));
    let words: Vec<u32> = blob
        .chunks_exact(4)
        .map(|c| u32::from_be_bytes([c[0], c[1], c[2], c[3]]))
        .collect();
    let cfg_text = fs::read_to_string(&cfg_path).unwrap_or_else(|e| panic!("read {cfg_path:?}: {e}"));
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
pub trait Wire {
    fn pins(&mut self) -> (u8, u8);
    fn on_cycle(&mut self, out: &Out, ext_in: u8, ext_uio: u8);
}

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
    fn on_cycle(&mut self, _out: &Out, _ei: u8, _eu: u8) {}
}

pub fn term_level(out: &Out, vp: u8, ext_uio: u8) -> u8 {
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

// ----------------------------------------------------------------- platform
pub struct Platform<'a, W: Wire> {
    pub top: PeTop<'a>,
    pub wire: W,
    pub host: HostPins,
    pub trace: Vec<Out>,
    pub cycle: u64,
}

impl<'a, W: Wire> Platform<'a, W> {
    pub fn new(top: PeTop<'a>, wire: W) -> Self {
        let mut p = Self { top, wire, host: HostPins::default(), trace: Vec::new(), cycle: 0 };
        p.reset();
        p
    }

    fn raw_step(&mut self, ui_in: u8, uio_in: u8, rst_n: bool) {
        let t = &mut self.top;
        t.clk = 0;
        t.ena = 1;
        t.ui_in = ui_in;
        t.uio_in = uio_in;
        t.rst_n = rst_n as u8;
        t.eval();
        t.clk = 1;
        t.eval();
    }

    pub fn reset(&mut self) {
        for _ in 0..6 {
            self.raw_step(0, 0, false);
        }
        for _ in 0..4 {
            self.raw_step(0, 0, true);
        }
        self.host = HostPins::default();
        self.trace.clear();
        self.cycle = 0;
    }

    pub fn cycle(&mut self) -> Out {
        let (ei, eu) = self.wire.pins();
        let ui = self.host.ui(ei);
        self.raw_step(ui, eu, true);
        let out = Out {
            uo_out: self.top.uo_out as u8,
            uio_out: self.top.uio_out as u8,
            uio_oe: self.top.uio_oe as u8,
            cycle: self.cycle,
        };
        self.trace.push(out);
        self.wire.on_cycle(&out, ei, eu);
        self.cycle += 1;
        out
    }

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
        self.spi_write(base + 0x3, bp.unwrap_or(cfg.bit_period) as u32);
        self.spi_write(base + 0x4, cfg.codec as u32);
        self.spi_write(base + 0x5, (cfg.crc_poly & 0xFFFF) as u32);
        self.spi_write(base + 0x6, cfg.crc_ctrl as u32);
        self.spi_write(base + 0x8, (cfg.crc_resid & 0xFFFF) as u32);
        let hi = (((cfg.crc_resid >> 16) & 0xFFFF) << 16) | ((cfg.crc_poly >> 16) & 0xFFFF);
        self.spi_write(base + 0x0, hi);
        self.spi_write(base + 0xF, out_map(&cfg));
        (words, cfg)
    }

    pub fn start_engine(&mut self, eng: u8) {
        let base = 0x10u8 + 0x10u8 * eng;
        self.spi_write(base + 0x7, 1);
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

// --------------------------------------------------------------- SPI peer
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
        self.miso_bit = match self.cur_tx {
            Some(t) if idx < 8 => (t >> (7 - idx)) & 1,
            _ => 1,
        };
    }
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
            let (sample, shift) = if self.cpha == 0 { (leading, trailing) } else { (trailing, leading) };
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
    pub fn new(cpol: u8, cpha: u8, tx: &[u8], data_vp: u8, clk_vp: u8, aux_vp: u8, miso_vp: u8) -> Self {
        Self {
            peer: SpiPeer::new(cpol, cpha, tx),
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
    fn on_cycle(&mut self, out: &Out, _ei: u8, eu: u8) {
        let mosi = term_level(out, self.data_vp, eu);
        let clk = term_level(out, self.clk_vp, eu);
        let cs = term_level(out, self.aux_vp, eu);
        self.peer.tick(mosi, clk, cs);
    }
}

pub fn spi_frame_masks(byte: u8, cpol: u8, half: usize, cs_vp: u8, sclk_vp: u8, mosi_vp: u8) -> Vec<u8> {
    let mut out = Vec::new();
    let mut push = |n: usize, mosi: u8, clk: u8, cs: u8| {
        let mask = (((cs & 1) << cs_vp) | ((clk & 1) << sclk_vp) | ((mosi & 1) << mosi_vp)) as u8;
        out.extend(std::iter::repeat(mask).take(n));
    };
    push(3 * half, 0, cpol, 0);
    for k in (0..8).rev() {
        let bit = (byte >> k) & 1;
        push(half, bit, cpol, 0);
        push(half, bit, 1 - cpol, 0);
        push(half, bit, 1 - cpol, 0);
        push(half, bit, cpol, 0);
    }
    push(2 * half, 0, cpol, 0);
    push(4 * half, 0, cpol, 1);
    out
}

// --------------------------------------------------------------- UART helpers
pub fn uart_wave(byte: u8, bp: usize) -> Vec<u8> {
    let mut bits = vec![0u8];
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

pub fn uart_mask_wave(byte: u8, bp: usize, vp: u8) -> Vec<u8> {
    let mut out = Vec::new();
    out.extend(std::iter::repeat(1u8 << vp).take(2 * bp));
    for lvl in uart_wave(byte, bp) {
        out.push((lvl & 1) << vp);
    }
    out.extend(std::iter::repeat(1u8 << vp).take(4 * bp));
    out
}

fn uart_level(out: &Out, vpin: u8) -> u8 {
    if (5..=12).contains(&vpin) {
        let idx = vpin - 5;
        if ((out.uio_oe >> idx) & 1) != 0 {
            (out.uio_out >> idx) & 1
        } else {
            1
        }
    } else {
        1
    }
}

pub fn decode_uart_trace(trace: &[Out], bp: usize, vpin: u8) -> Vec<u8> {
    let levels: Vec<u8> = trace.iter().map(|o| uart_level(o, vpin)).collect();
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
    fn on_cycle(&mut self, _out: &Out, _ei: u8, _eu: u8) {
        if self.active && !self.masks.is_empty() && self.idx + 1 < self.masks.len() {
            self.idx += 1;
        }
    }
}
