//! pe_top BFM for rustdv: signal handles, clocked cycle engine, host SPI
//! register-bus loader, and behavioural protocol wire peers.
use crate::items::{PeCmd, PeResult};
use rustdv::prelude::*;
use std::cell::RefCell;
use std::collections::VecDeque;
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::rc::Rc;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Out {
    pub uo_out: u8,
    pub uio_out: u8,
    pub uio_oe: u8,
    pub cycle: u64,
}

pub struct PeSignals {
    pub clk: LogicHandle,
    pub rst_n: LogicHandle,
    pub ena: LogicHandle,
    pub ui_in: LogicHandle,
    pub uio_in: LogicHandle,
    pub uo_out: LogicHandle,
    pub uio_out: LogicHandle,
    pub uio_oe: LogicHandle,
}

impl PeSignals {
    pub fn new(dut: &HierarchyHandle) -> Result<Self, HandleError> {
        Ok(Self {
            clk: dut.signal("clk")?,
            rst_n: dut.signal("rst_n")?,
            ena: dut.signal("ena")?,
            ui_in: dut.signal("ui_in")?,
            uio_in: dut.signal("uio_in")?,
            uo_out: dut.signal("uo_out")?,
            uio_out: dut.signal("uio_out")?,
            uio_oe: dut.signal("uio_oe")?,
        })
    }
}

// --------------------------------------------------------------- protocol peers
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
    pub fn new(cpol: u8, cpha: u8, tx: &[u8]) -> Self {
        Self {
            cpol: cpol & 1,
            cpha: cpha & 1,
            tx: tx.iter().copied().collect(),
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

#[derive(Clone, Debug)]
pub struct S5Peer {
    pub rx: Vec<u8>,
    pub frames: u32,
    sh: u8,
    bit_i: u8,
    prev_clk: u8,
    prev_cs: u8,
}

impl S5Peer {
    pub fn new() -> Self {
        Self { rx: Vec::new(), frames: 0, sh: 0, bit_i: 0, prev_clk: 0, prev_cs: 1 }
    }
    pub fn tick(&mut self, mosi: u8, clk: u8, cs: u8) {
        if self.prev_cs == 1 && cs == 0 {
            self.frames += 1;
            self.sh = 0;
            self.bit_i = 0;
        }
        if self.prev_clk == 0 && clk == 1 && cs == 0 {
            self.sh = (self.sh << 1) | (mosi & 1);
            if self.bit_i == 4 {
                self.rx.push(self.sh & 0x1F);
            }
            self.bit_i += 1;
        }
        self.prev_clk = clk & 1;
        self.prev_cs = cs & 1;
    }
}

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
            if self.prev_scl == 0 && scl == 1 && !(self.ack_clock > 0 || self.await_ack) {
                self.bits.push(sda);
                if self.bits.len() == 8 {
                    let mut b = 0u8;
                    for bit in &self.bits {
                        b = (b << 1) | (bit & 1);
                    }
                    self.rx_bytes.push(b);
                    self.bits.clear();
                    if self.mode.is_none() {
                        if (b >> 1) == 0x50 {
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

// --------------------------------------------------------------- wire states
pub enum WireKind {
    Idle { ext_in: u8, ext_uio: u8 },
    SpiPeer {
        peer: SpiPeer,
        data_vp: u8,
        clk_vp: u8,
        aux_vp: u8,
        miso_vp: u8,
        base_ext_uio: u8,
    },
    Wave {
        active: bool,
        masks: Vec<u8>,
        idx: usize,
        idle_mask: u8,
        ext_uio: u8,
    },
    UartToSpi {
        peer: SpiPeer,
        stim: Vec<u8>,
        idx: usize,
        active: bool,
    },
    I2cTarget {
        target: I2cTarget,
        stretched: u32,
    },
    S5Rate {
        peer: S5Peer,
        prev_prod_clk: u8,
        prod_clk_edges: u32,
    },
}

fn term_level(out: &Out, vp: u8, ext_uio: u8) -> u8 {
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

fn open_drain_level(out: &Out, vp: u8, ext_uio: u8) -> u8 {
    if (5..=12).contains(&vp) {
        let idx = vp - 5;
        if ((out.uio_oe >> idx) & 1) != 0 && ((out.uio_out >> idx) & 1) == 0 {
            0
        } else {
            (ext_uio >> idx) & 1
        }
    } else {
        1
    }
}

impl WireKind {
    fn pins(&mut self) -> (u8, u8) {
        match self {
            WireKind::Idle { ext_in, ext_uio } => (*ext_in & 0x1F, *ext_uio),
            WireKind::SpiPeer { peer, miso_vp, base_ext_uio, .. } => {
                (((peer.miso_bit & 1) << *miso_vp) & 0x1F, *base_ext_uio)
            }
            WireKind::Wave { active, masks, idx, idle_mask, ext_uio } => {
                let ei = if *active && !masks.is_empty() {
                    masks[(*idx).min(masks.len() - 1)]
                } else {
                    *idle_mask
                };
                (ei & 0x1F, *ext_uio)
            }
            WireKind::UartToSpi { peer, stim, idx, active } => {
                let u = if *active && *idx < stim.len() { stim[*idx] } else { 1 << 3 };
                (((u & 0x1F) | ((peer.miso_bit & 1) << 4)) & 0x1F, 1 << (7 - 5))
            }
            WireKind::I2cTarget { target, .. } => {
                let mut eu = 0u8;
                if target.pull_sda { eu &= !1; } else { eu |= 1; }
                if target.pull_scl { eu &= !2; } else { eu |= 2; }
                (0, eu)
            }
            WireKind::S5Rate { .. } => (1 << 3, 1 << (10 - 5)),
        }
    }
    fn on_cycle(&mut self, out: &Out, _ei: u8, eu: u8) {
        match self {
            WireKind::Idle { .. } => {}
            WireKind::SpiPeer { peer, data_vp, clk_vp, aux_vp, .. } => {
                peer.tick(term_level(out, *data_vp, eu), term_level(out, *clk_vp, eu), term_level(out, *aux_vp, eu));
            }
            WireKind::Wave { active, masks, idx, .. } => {
                if *active && !masks.is_empty() && *idx + 1 < masks.len() {
                    *idx += 1;
                }
            }
            WireKind::UartToSpi { peer, stim, idx, active } => {
                peer.tick(term_level(out, 5, eu), term_level(out, 6, eu), term_level(out, 7, eu));
                if *active && *idx + 1 < stim.len() {
                    *idx += 1;
                }
            }
            WireKind::I2cTarget { target, stretched } => {
                let sda = open_drain_level(out, 5, eu);
                let scl = open_drain_level(out, 6, eu);
                target.tick(sda, scl);
                if target.pull_scl {
                    *stretched += 1;
                }
            }
            WireKind::S5Rate { peer, prev_prod_clk, prod_clk_edges } => {
                let pclk = term_level(out, 5, eu);
                if *prev_prod_clk == 0 && pclk == 1 {
                    *prod_clk_edges += 1;
                }
                *prev_prod_clk = pclk;
                peer.tick(term_level(out, 8, eu), term_level(out, 9, eu), term_level(out, 10, eu));
            }
        }
    }
}

struct State {
    cycle: u64,
    host_cs: u8,
    host_sclk: u8,
    host_mosi: u8,
    trace: Vec<Out>,
    wire: WireKind,
}

pub struct PeBfm {
    sig: PeSignals,
    state: RefCell<State>,
    pub cmd_q: Queue<crate::items::PeCmd>,
    pub result_q: Queue<crate::items::PeResult>,
}

impl std::fmt::Debug for PeBfm {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("PeBfm")
    }
}

impl PeBfm {
    pub fn new(dut: &HierarchyHandle) -> Result<Rc<Self>, HandleError> {
        Ok(Rc::new(Self {
            sig: PeSignals::new(dut)?,
            state: RefCell::new(State {
                cycle: 0,
                host_cs: 1,
                host_sclk: 0,
                host_mosi: 0,
                trace: Vec::new(),
                wire: WireKind::Idle { ext_in: 0, ext_uio: 0 },
            }),
            cmd_q: Queue::unbounded(),
            result_q: Queue::unbounded(),
        }))
    }
    pub async fn wait_drained(&self) {
        for _ in 0..4 {
            self.sig.clk.falling_edge().await;
        }
    }
    pub fn start_clock(&self) {
        Clock::new(&self.sig.clk, SimDuration::ns(10)).start();
        self.sig.ena.set_u64(1);
    }
    async fn step(&self, ui: u8, uio: u8, rst_n: bool, read: bool) -> Result<Option<Out>, TestError> {
        self.sig.ui_in.set_u64(ui as u64);
        self.sig.uio_in.set_u64(uio as u64);
        self.sig.rst_n.set_u64(rst_n as u64);
        self.sig.clk.falling_edge().await;
        if !read {
            return Ok(None);
        }
        let out = Out {
            uo_out: self.sig.uo_out.get_u64()? as u8,
            uio_out: self.sig.uio_out.get_u64()? as u8,
            uio_oe: self.sig.uio_oe.get_u64()? as u8,
            cycle: self.state.borrow().cycle,
        };
        let mut st = self.state.borrow_mut();
        st.cycle += 1;
        st.trace.push(out);
        Ok(Some(out))
    }
    pub async fn reset(&self) -> Result<(), TestError> {
        for _ in 0..6 {
            self.step(0, 0, false, false).await?;
        }
        for _ in 0..4 {
            self.step(0, 0, true, false).await?;
        }
        let mut st = self.state.borrow_mut();
        st.host_cs = 1;
        st.host_sclk = 0;
        st.host_mosi = 0;
        st.cycle = 0;
        st.trace.clear();
        Ok(())
    }
    pub fn clear_trace(&self) {
        self.state.borrow_mut().trace.clear();
    }
    pub fn set_wire(&self, wire: WireKind) {
        self.state.borrow_mut().wire = wire;
    }
    pub async fn cycle(&self) -> Result<Out, TestError> {
        let (ei, eu, cs, sclk, mosi) = {
            let mut st = self.state.borrow_mut();
            let (ei, eu) = st.wire.pins();
            (ei, eu, st.host_cs, st.host_sclk, st.host_mosi)
        };
        let ui = ((cs & 1) | ((sclk & 1) << 1) | ((mosi & 1) << 2) | ((ei & 0x1F) << 3)) as u8;
        self.step(ui, eu, true, false).await?;
        // Re-read outputs now that the falling edge settled; step(read=true)
        // would wait another cycle, so sample directly.
        let out = Out {
            uo_out: self.sig.uo_out.get_u64()? as u8,
            uio_out: self.sig.uio_out.get_u64()? as u8,
            uio_oe: self.sig.uio_oe.get_u64()? as u8,
            cycle: self.state.borrow().cycle,
        };
        let mut st = self.state.borrow_mut();
        st.cycle += 1;
        st.trace.push(out);
        st.wire.on_cycle(&out, ei, eu);
        Ok(out)
    }
    async fn cycles(&self, n: usize) -> Result<(), TestError> {
        for _ in 0..n {
            self.cycle().await?;
        }
        Ok(())
    }
    pub async fn spi_xfer(&self, cmd: u8, data: u32, read: bool) -> Result<Option<u32>, TestError> {
        let set_host = |cs: u8, sclk: u8, mosi: u8| {
            let mut st = self.state.borrow_mut();
            st.host_cs = cs;
            st.host_sclk = sclk;
            st.host_mosi = mosi;
        };
        set_host(1, 0, 0);
        self.cycles(4).await?;
        set_host(0, 0, 0);
        self.cycles(4).await?;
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
                set_host(0, 0, (b >> i) & 1);
                self.cycles(4).await?;
                set_host(0, 1, (b >> i) & 1);
                let mut bit = 0u32;
                for k in 0..4 {
                    let out = self.cycle().await?;
                    if k == 1 {
                        bit = (out.uo_out & 1) as u32;
                    }
                }
                if bi >= 1 {
                    miso = ((miso << 1) | bit) & 0xFFFF_FFFF;
                }
            }
        }
        set_host(1, 0, 0);
        self.cycles(4).await?;
        Ok(if read { Some(miso) } else { None })
    }
    pub async fn spi_write(&self, addr: u8, data: u32) -> Result<(), TestError> {
        let _ = self.spi_xfer(addr & 0x7F, data, false).await?;
        Ok(())
    }
    pub async fn spi_read(&self, addr: u8) -> Result<u32, TestError> {
        Ok(self.spi_xfer(addr & 0x7F, 0, true).await?.unwrap_or(0))
    }
    pub async fn load_engine(&self, eng: u8, stem: &str, bp: Option<u16>, maps: Option<PinMap>) -> Result<(), TestError> {
        let (words, mut cfg) = load_program(stem);
        if let Some(m) = maps {
            cfg.map = m;
        }
        let base = 0x10u8 + 0x10u8 * eng;
        self.spi_write(base + 0xD, 0).await?;
        for w in &words {
            self.spi_write(base + 0xE, *w).await?;
        }
        self.spi_write(base + 0x1, in_map(&cfg)).await?;
        self.spi_write(base + 0x3, bp.unwrap_or(cfg.bit_period) as u32).await?;
        self.spi_write(base + 0x4, cfg.codec as u32).await?;
        self.spi_write(base + 0x5, (cfg.crc_poly & 0xFFFF) as u32).await?;
        self.spi_write(base + 0x6, cfg.crc_ctrl as u32).await?;
        self.spi_write(base + 0x8, (cfg.crc_resid & 0xFFFF) as u32).await?;
        self.spi_write(base + 0x0, (((cfg.crc_resid >> 16) & 0xFFFF) << 16) | ((cfg.crc_poly >> 16) & 0xFFFF)).await?;
        self.spi_write(base + 0xF, out_map(&cfg)).await?;
        Ok(())
    }
    pub async fn start_engine(&self, eng: u8) -> Result<(), TestError> {
        let base = 0x10u8 + 0x10u8 * eng;
        self.spi_write(base + 0x7, 1).await
    }
    pub async fn drain_engine_rx(&self, eng: u8) -> Result<Vec<u8>, TestError> {
        let base = 0x10u8 + 0x10u8 * eng;
        let mut got = Vec::new();
        loop {
            let st = self.spi_read(base + 0xC).await?;
            if ((st >> 1) & 0x1F) == 0 {
                break;
            }
            got.push((self.spi_read(base + 0xA).await? & 0xFF) as u8);
        }
        Ok(got)
    }

    // ------------------------------------------------------------ scenarios
    pub async fn run(&self, cmd: &PeCmd) -> Result<PeResult, TestError> {
        match cmd {
            PeCmd::HostReg { write, addr, data, .. } => {
                self.reset().await?;
                if *write {
                    self.spi_write(*addr, *data).await?;
                }
                Ok(PeResult::HostReg(self.spi_read(*addr).await?))
            }
            PeCmd::SpiMaster { mode, tx, rx } => {
                self.reset().await?;
                let cpol = (mode >> 1) & 1;
                let cpha = mode & 1;
                self.set_wire(WireKind::SpiPeer {
                    peer: SpiPeer::new(cpol, cpha, rx),
                    data_vp: 5, clk_vp: 6, aux_vp: 7, miso_vp: 4,
                    base_ext_uio: 1 << (7 - 5),
                });
                self.load_engine(0, &format!("spi_master_mode{mode}"), Some(16), Some(PinMap::new(5, 6, 7, 4, 31, 31))).await?;
                for b in tx {
                    self.spi_write(0x19, *b as u32).await?;
                }
                self.start_engine(0).await?;
                for _ in 0..30000 {
                    self.cycle().await?;
                    if let WireKind::SpiPeer { peer, .. } = &self.state.borrow().wire {
                        if peer.rx.len() >= tx.len() {
                            break;
                        }
                    }
                }
                self.cycles(80).await?;
                let mosi = match &self.state.borrow().wire {
                    WireKind::SpiPeer { peer, .. } => peer.rx.clone(),
                    _ => unreachable!(),
                };
                let miso = self.drain_engine_rx(0).await?;
                Ok(PeResult::SpiFrame { mode: *mode, mosi, miso })
            }
            PeCmd::SpiSlave { mode, mosi } => {
                self.reset().await?;
                let cpol = (mode >> 1) & 1;
                let idle = (1u8 << 1) | (cpol << 2);
                let half = 24usize;
                let mut masks: Vec<u8> = std::iter::repeat(idle).take(4 * half).collect();
                for b in mosi {
                    masks.extend(spi_frame_masks(*b, cpol, half, 1, 2, 3));
                }
                self.set_wire(WireKind::Wave { active: false, masks, idx: 0, idle_mask: idle, ext_uio: 0 });
                self.load_engine(0, &format!("spi_slave_mode{mode}"), Some(16), Some(PinMap::new(31, 31, 31, 3, 2, 1))).await?;
                self.start_engine(0).await?;
                if let WireKind::Wave { active, .. } = &mut self.state.borrow_mut().wire {
                    *active = true;
                }
                let total = match &self.state.borrow().wire {
                    WireKind::Wave { masks, .. } => masks.len(),
                    _ => unreachable!(),
                };
                self.cycles(total + 300).await?;
                let miso = self.drain_engine_rx(0).await?;
                Ok(PeResult::SpiFrame { mode: *mode, mosi: mosi.clone(), miso })
            }
            PeCmd::UartTx { bytes } => {
                self.reset().await?;
                self.set_wire(WireKind::Idle { ext_in: 0, ext_uio: 0 });
                self.load_engine(0, "uart_tx", Some(16), Some(PinMap::new(8, 31, 31, 31, 31, 31))).await?;
                for b in bytes {
                    self.spi_write(0x19, *b as u32).await?;
                }
                self.start_engine(0).await?;
                self.cycles(4 * 11 * 16 + 40).await?;
                let trace = self.state.borrow().trace.clone();
                Ok(PeResult::Uart(decode_uart_trace(&trace, 16, 8)))
            }
            PeCmd::UartRx { bytes } => {
                self.reset().await?;
                let mut masks = Vec::new();
                for b in bytes {
                    masks.extend(uart_mask_wave(*b, 64, 3));
                }
                self.set_wire(WireKind::Wave { active: false, masks, idx: 0, idle_mask: 1 << 3, ext_uio: 0 });
                self.load_engine(1, "uart_rx", Some(64), Some(PinMap::new(31, 31, 31, 3, 31, 31))).await?;
                self.start_engine(1).await?;
                let total = match &self.state.borrow().wire {
                    WireKind::Wave { masks, .. } => masks.len(),
                    _ => unreachable!(),
                };
                if let WireKind::Wave { active, .. } = &mut self.state.borrow_mut().wire {
                    *active = true;
                }
                self.cycles(total + 300).await?;
                Ok(PeResult::Uart(self.drain_engine_rx(1).await?))
            }
            PeCmd::I2c { write_byte, read_byte } => {
                self.reset().await?;
                self.set_wire(WireKind::I2cTarget { target: I2cTarget::new(*read_byte, 3), stretched: 0 });
                self.load_engine(1, "i2c_master", Some(24), Some(PinMap::new(5, 6, 31, 5, 6, 31))).await?;
                self.spi_write(0x0C, (1 << 5) | (1 << 6)).await?;
                self.spi_write(0x29, *write_byte as u32).await?;
                self.start_engine(1).await?;
                self.cycles(2200).await?;
                let master = self.drain_engine_rx(1).await?;
                let (target_bytes, stretched) = match &self.state.borrow().wire {
                    WireKind::I2cTarget { target, stretched } => (target.rx_bytes.clone(), *stretched > 0),
                    _ => unreachable!(),
                };
                Ok(PeResult::I2c {
                    addr: target_bytes.first().copied().unwrap_or(0),
                    write: target_bytes.get(1).copied().unwrap_or(0),
                    master,
                    stretched,
                })
            }
            PeCmd::BridgeUartSpi { mode, direction, input, reply } => {
                self.reset().await?;
                let cpol = (mode >> 1) & 1;
                let cpha = mode & 1;
                if *direction == 0 {
                    // UART RX -> SPI master TX (mode 0..3)
                    let uart_byte = *input;
                    let peer_reply = *reply;
                    self.set_wire(WireKind::UartToSpi {
                        peer: SpiPeer::new(cpol, cpha, &[peer_reply]),
                        stim: uart_mask_wave(uart_byte, 64, 3),
                        idx: 0,
                        active: false,
                    });
                    self.load_engine(0, &format!("spi_master_mode{mode}"), Some(16), Some(PinMap::new(5, 6, 7, 4, 31, 31))).await?;
                    self.load_engine(1, "uart_rx", Some(64), Some(PinMap::new(31, 31, 31, 3, 31, 31))).await?;
                    self.spi_write(0x09, 0x80).await?;
                    self.spi_write(0x07, 0x02).await?;
                    self.start_engine(0).await?;
                    self.start_engine(1).await?;
                    if let WireKind::UartToSpi { active, .. } = &mut self.state.borrow_mut().wire {
                        *active = true;
                    }
                    for _ in 0..15000 {
                        self.cycle().await?;
                        if let WireKind::UartToSpi { peer, .. } = &self.state.borrow().wire {
                            if peer.rx == vec![uart_byte] {
                                break;
                            }
                        }
                    }
                    self.cycles(100).await?;
                    let mosi = match &self.state.borrow().wire {
                        WireKind::UartToSpi { peer, .. } => peer.rx.clone(),
                        _ => unreachable!(),
                    };
                    let miso = self.drain_engine_rx(0).await?;
                    Ok(PeResult::Bridge { mode: *mode, direction: *direction, a: mosi, b: miso })
                } else {
                    // SPI master RX -> UART TX
                    let mosi_byte = *input;
                    let miso_byte = *reply;
                    self.set_wire(WireKind::SpiPeer {
                        peer: SpiPeer::new(cpol, cpha, &[miso_byte]),
                        data_vp: 5, clk_vp: 6, aux_vp: 7, miso_vp: 4,
                        base_ext_uio: 1 << (7 - 5),
                    });
                    self.load_engine(0, &format!("spi_master_mode{mode}"), Some(16), Some(PinMap::new(5, 6, 7, 4, 31, 31))).await?;
                    self.load_engine(1, "uart_tx", Some(16), Some(PinMap::new(8, 31, 31, 31, 31, 31))).await?;
                    self.spi_write(0x08, 0x81).await?;
                    self.spi_write(0x07, 0x01).await?;
                    self.spi_write(0x19, mosi_byte as u32).await?;
                    self.start_engine(1).await?;
                    self.start_engine(0).await?;
                    for _ in 0..15000 {
                        self.cycle().await?;
                        let done = {
                            let st = self.state.borrow();
                            let got = match &st.wire {
                                WireKind::SpiPeer { peer, .. } => !peer.rx.is_empty(),
                                _ => false,
                            };
                            got && decode_uart_levels_trace(&st.trace, 16, 8).contains(&miso_byte)
                        };
                        if done {
                            break;
                        }
                    }
                    self.cycles(80).await?;
                    let mosi = match &self.state.borrow().wire {
                        WireKind::SpiPeer { peer, .. } => peer.rx.clone(),
                        _ => unreachable!(),
                    };
                    let frames = decode_uart_levels_trace(&self.state.borrow().trace, 16, 8);
                    Ok(PeResult::Bridge { mode: *mode, direction: *direction, a: mosi, b: frames })
                }
            }
            PeCmd::Rate { matched } => {
                self.reset().await?;
                self.set_wire(WireKind::S5Rate { peer: S5Peer::new(), prev_prod_clk: 0, prod_clk_edges: 0 });
                let (p_bp, s_bp) = if *matched { (16, 10) } else { (6, 24) };
                self.load_engine(0, "madeup_sync5_gen", Some(p_bp), Some(PinMap::new(31, 5, 31, 3, 31, 31))).await?;
                self.load_engine(1, "madeup_sync5_tx", Some(s_bp), Some(PinMap::new(8, 9, 10, 31, 31, 31))).await?;
                self.spi_write(0x08, 0x81).await?;
                self.spi_write(0x07, 0x01).await?;
                self.start_engine(1).await?;
                self.start_engine(0).await?;
                self.cycles(4000).await?;
                let (produced, delivered, frames) = match &self.state.borrow().wire {
                    WireKind::S5Rate { peer, prod_clk_edges, .. } => (prod_clk_edges / 5, peer.rx.len() as u32, peer.frames),
                    _ => unreachable!(),
                };
                Ok(PeResult::Rate { matched: *matched, produced, delivered, frames })
            }
        }
    }
}

// --------------------------------------------------------------- program cfg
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

#[derive(Clone, Debug, Default)]
pub struct ProgramCfg {
    pub bit_period: u16,
    pub codec: u16,
    pub crc_poly: u32,
    pub crc_ctrl: u16,
    pub crc_resid: u32,
    pub map: PinMap,
}

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..").canonicalize().expect("repo root")
}

pub fn load_program(stem: &str) -> (Vec<u32>, ProgramCfg) {
    let root = repo_root();
    let build = root.join("build");
    let bin_path = build.join(format!("{stem}.bin"));
    let cfg_path = build.join(format!("{stem}.cfg.json"));
    if !bin_path.exists() || !cfg_path.exists() {
        let _ = fs::create_dir_all(&build);
        let status = Command::new("python3")
            .arg(root.join("tools").join("asm.py"))
            .arg(root.join("programs").join(format!("{stem}.asm")))
            .arg("-o")
            .arg(build.join(stem))
            .current_dir(&root)
            .status()
            .expect("launch assembler");
        assert!(status.success(), "assembler failed for {stem}");
    }
    let blob = fs::read(&bin_path).unwrap_or_else(|e| panic!("read {bin_path:?}: {e}"));
    let words = blob.chunks_exact(4).map(|c| u32::from_be_bytes([c[0], c[1], c[2], c[3]])).collect();
    let text = fs::read_to_string(&cfg_path).unwrap_or_else(|e| panic!("read {cfg_path:?}: {e}"));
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
    (words, cfg)
}

fn in_map(cfg: &ProgramCfg) -> u32 {
    (((cfg.map.ain & 0x1F) as u32) << 10) | (((cfg.map.cin & 0x1F) as u32) << 5) | (cfg.map.din & 0x1F) as u32
}
fn out_map(cfg: &ProgramCfg) -> u32 {
    (((cfg.map.aux & 0x1F) as u32) << 10) | (((cfg.map.clk & 0x1F) as u32) << 5) | (cfg.map.data & 0x1F) as u32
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
pub fn uart_wave(byte: u8, bp: usize) -> Vec<u8> {
    let mut bits = vec![0u8];
    for b in 0..8 { bits.push((byte >> b) & 1); }
    bits.push(1);
    let mut wave = Vec::with_capacity(bits.len() * bp);
    for bit in bits { wave.extend(std::iter::repeat(bit).take(bp)); }
    wave
}
pub fn uart_mask_wave(byte: u8, bp: usize, vp: u8) -> Vec<u8> {
    let mut out: Vec<u8> = std::iter::repeat(1u8 << vp).take(2 * bp).collect();
    for lvl in uart_wave(byte, bp) { out.push((lvl & 1) << vp); }
    out.extend(std::iter::repeat(1u8 << vp).take(4 * bp));
    out
}
pub fn decode_uart_trace(trace: &[Out], bp: usize, vpin: u8) -> Vec<u8> {
    decode_uart_levels_trace(trace, bp, vpin)
}
fn decode_uart_levels_trace(trace: &[Out], bp: usize, vpin: u8) -> Vec<u8> {
    let levels: Vec<u8> = trace.iter().map(|o| {
        let idx = vpin - 5;
        if ((o.uio_oe >> idx) & 1) != 0 { (o.uio_out >> idx) & 1 } else { 1 }
    }).collect();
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
                if idx >= n { ok = false; break; }
                if levels[idx] != 0 { byte |= 1 << b; }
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
