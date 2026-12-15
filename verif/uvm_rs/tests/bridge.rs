//! Rust UVM-like tests for protocol-to-protocol translation through the
//! on-chip 4x4 bridge, with the host out of the byte path.
//!
//! Mirrors verif/top/test_protocol_bridge.py:
//!   * SPI master RX -> UART TX (modes 0..3)
//!   * UART RX -> SPI master TX (modes 0..3)
//!   * external SPI master -> SPI slave -> UART TX (modes 0..3)
//!   * UART <-> I2C master (bidirectional, target clock stretch)
//!   * SPI slave <-> I2C master <-> SPI master (modes 0..3)
mod common;

use pe_uvm::bfm::*;
use pe_uvm::sim::Outputs;
use pe_uvm::uvm::{Env, Transaction, UvmError};
use std::result::Result;

// ------------------------------------------------------------- composite wires
struct UartToSpiWire {
    peer: SpiPeer,
    data_vp: u8,
    clk_vp: u8,
    aux_vp: u8,
    miso_vp: u8,
    cs_uio: u8,
    stim: Vec<u8>,
    idx: usize,
    active: bool,
    idle_uart: u8,
}

impl Wire for UartToSpiWire {
    fn pins(&mut self) -> (u8, u8) {
        let u = if self.active && self.idx < self.stim.len() {
            self.stim[self.idx]
        } else {
            self.idle_uart
        };
        let ei = (u & 0x1F) | ((self.peer.miso_bit & 1) << self.miso_vp);
        (ei & 0x1F, self.cs_uio)
    }
    fn on_cycle(&mut self, out: &Outputs, _ei: u8, eu: u8) {
        let mosi = term_level(out, self.data_vp, eu);
        let clk = term_level(out, self.clk_vp, eu);
        let cs = term_level(out, self.aux_vp, eu);
        self.peer.tick(mosi, clk, cs);
        if self.active && self.idx + 1 < self.stim.len() {
            self.idx += 1;
        }
    }
}

struct UartI2cWire {
    target: I2cTarget,
    stim: Vec<u8>,
    idx: usize,
    active: bool,
    idle_uart: u8,
    stretched: u32,
}

impl Wire for UartI2cWire {
    fn pins(&mut self) -> (u8, u8) {
        let u = if self.active && self.idx < self.stim.len() {
            self.stim[self.idx]
        } else {
            self.idle_uart
        };
        let eu = (if self.target.pull_sda { 0u8 } else { 1 << 0 })
            | (if self.target.pull_scl { 0u8 } else { 1 << 1 });
        (u & 0x1F, eu)
    }
    fn on_cycle(&mut self, out: &Outputs, _ei: u8, eu: u8) {
        let sda = open_drain_level(out, 5, eu);
        let scl = open_drain_level(out, 6, eu);
        self.target.tick(sda, scl);
        if self.target.pull_scl {
            self.stretched += 1;
        }
        if self.active && self.idx + 1 < self.stim.len() {
            self.idx += 1;
        }
    }
}

struct SpiI2cWire {
    peer: SpiPeer,
    target: I2cTarget,
    stim: Vec<u8>,
    idx: usize,
    active: bool,
    idle_slv: u8,
    cpol: u8,
    stretched: u32,
}

impl Wire for SpiI2cWire {
    fn pins(&mut self) -> (u8, u8) {
        let slv = if self.active && self.idx < self.stim.len() {
            self.stim[self.idx]
        } else {
            self.idle_slv
        };
        let mut eu = (if self.target.pull_sda { 0u8 } else { 1 << 0 })
            | (if self.target.pull_scl { 0u8 } else { 1 << 1 });
        eu |= 1 << (10 - 5); // engine-2 SPI master CS external pull-up
        eu |= (self.cpol & 1) << (9 - 5); // idle clock level before SET_PINS
        let ei = (slv & 0x1F) | ((self.peer.miso_bit & 1) << 4);
        (ei & 0x1F, eu)
    }
    fn on_cycle(&mut self, out: &Outputs, _ei: u8, eu: u8) {
        let sda = open_drain_level(out, 5, eu);
        let scl = open_drain_level(out, 6, eu);
        self.target.tick(sda, scl);
        if self.target.pull_scl {
            self.stretched += 1;
        }
        let mosi = term_level(out, 8, eu);
        let clk = term_level(out, 9, eu);
        let cs = term_level(out, 10, eu);
        self.peer.tick(mosi, clk, cs);
        if self.active && self.idx + 1 < self.stim.len() {
            self.idx += 1;
        }
    }
}

// ------------------------------------------------------ SPI master <-> UART
fn bridge_spi_master_to_uart(cpol: u8, cpha: u8) -> Result<(), UvmError> {
    let mode = (cpol << 1) | cpha;
    let mut wire = SpiPeerWire::new(cpol, cpha, &[0x3C], 5, 6, 7, 4);
    wire.base_ext_uio = 1 << (7 - 5);
    let mut plat = Platform::new(wire);
    plat.load_engine(0, &format!("spi_master_mode{mode}"), Some(16),
                     Some(PinMap::new(5, 6, 7, 4, 31, 31)));
    plat.load_engine(1, "uart_tx", Some(16), Some(PinMap::new(8, 31, 31, 31, 31, 31)));
    plat.spi_write(0x08, 0x80 | 1);
    plat.spi_write(0x07, 0x01);
    plat.spi_write(0x19, 0xA5);
    plat.start_engine(1);
    plat.start_engine(0);
    for _ in 0..12000 {
        plat.cycle();
        if !plat.wire.peer.rx.is_empty()
            && decode_uart_trace(&plat.trace, 16, 8).contains(&0x3C)
        {
            break;
        }
    }
    for _ in 0..100 {
        plat.cycle();
    }
    let frames = decode_uart_trace(&plat.trace, 16, 8);
    let peer_rx = plat.wire.peer.rx.clone();
    let frames_peer = plat.wire.peer.frames;

    let mut env = Env::new(&format!("bridge_spi_master_mode{mode}_to_uart"));
    env.cover(&format!("spi_mode={mode}"));
    env.cover("bridge=spi_master_to_uart");
    assert_eq!(frames_peer, 1);
    assert_eq!(peer_rx, vec![0xA5]);
    assert_eq!(frames.first().copied(), Some(0x3C), "UART decoded {frames:?}");
    env.expect(Transaction::SpiMosi { mode, byte: 0xA5 });
    env.observe(Transaction::SpiMosi { mode, byte: peer_rx[0] });
    env.expect(Transaction::Uart { byte: 0x3C });
    env.observe(Transaction::Uart { byte: frames[0] });
    println!("{}", env.finish()?);
    Ok(())
}

fn bridge_uart_to_spi_master(cpol: u8, cpha: u8) -> Result<(), UvmError> {
    let mode = (cpol << 1) | cpha;
    let stim = uart_mask_wave(0x77, 64, 3);
    let wire = UartToSpiWire {
        peer: SpiPeer::new(cpol, cpha, &[0x5A]),
        data_vp: 5,
        clk_vp: 6,
        aux_vp: 7,
        miso_vp: 4,
        cs_uio: 1 << (7 - 5),
        stim,
        idx: 0,
        active: false,
        idle_uart: 1 << 3,
    };
    let mut plat = Platform::new(wire);
    plat.load_engine(0, &format!("spi_master_mode{mode}"), Some(16),
                     Some(PinMap::new(5, 6, 7, 4, 31, 31)));
    plat.load_engine(1, "uart_rx", Some(64), Some(PinMap::new(31, 31, 31, 3, 31, 31)));
    plat.spi_write(0x09, 0x80 | 0);
    plat.spi_write(0x07, 0x02);
    plat.start_engine(0);
    plat.start_engine(1);
    plat.wire.active = true;
    for _ in 0..12000 {
        plat.cycle();
        if plat.wire.peer.rx == vec![0x77] {
            break;
        }
    }
    for _ in 0..100 {
        plat.cycle();
    }
    let peer_rx = plat.wire.peer.rx.clone();
    let peer_frames = plat.wire.peer.frames;
    let eng_rx = plat.drain_engine_rx(0);

    let mut env = Env::new(&format!("bridge_uart_to_spi_master_mode{mode}"));
    env.cover(&format!("spi_mode={mode}"));
    env.cover("bridge=uart_to_spi_master");
    assert_eq!(peer_frames, 1);
    assert_eq!(peer_rx, vec![0x77], "SPI peer captured UART byte");
    assert_eq!(eng_rx, vec![0x5A], "engine 0 RX FIFO holds peer MISO");
    env.expect(Transaction::SpiMosi { mode, byte: 0x77 });
    env.observe(Transaction::SpiMosi { mode, byte: peer_rx[0] });
    env.expect(Transaction::SpiMiso { mode, byte: 0x5A });
    env.observe(Transaction::SpiMiso { mode, byte: eng_rx[0] });
    println!("{}", env.finish()?);
    Ok(())
}

// ------------------------------------------------------ SPI slave -> UART
fn bridge_spi_slave_to_uart(cpol: u8, cpha: u8) -> Result<(), UvmError> {
    let mode = (cpol << 1) | cpha;
    let half = 24usize;
    let idle = (1u8 << 1) | (cpol << 2);
    let sent = [0xA5u8, 0x3C];
    let mut masks = Vec::new();
    masks.extend(std::iter::repeat(idle).take(4 * half));
    for b in sent {
        masks.extend(spi_frame_masks(b, cpol, half, 1, 2, 3));
    }
    let total = masks.len();
    let mut plat = Platform::new(WaveWire::new(masks, idle, 0));
    plat.load_engine(0, &format!("spi_slave_mode{mode}"), Some(16),
                     Some(PinMap::new(31, 31, 31, 3, 2, 1)));
    plat.load_engine(1, "uart_tx", Some(16), Some(PinMap::new(8, 31, 31, 31, 31, 31)));
    plat.spi_write(0x08, 0x80 | 1);
    plat.spi_write(0x07, 0x01);
    plat.start_engine(1);
    plat.start_engine(0);
    plat.wire.start();
    for _ in 0..(total + 400) {
        plat.cycle();
    }
    let frames = decode_uart_trace(&plat.trace, 16, 8);

    let mut env = Env::new(&format!("bridge_spi_slave_mode{mode}_to_uart"));
    env.cover(&format!("spi_mode={mode}"));
    env.cover("bridge=spi_slave_to_uart");
    assert_eq!(&frames[..2], &sent, "UART decoded {frames:?}");
    for b in sent {
        env.expect(Transaction::SpiMosi { mode, byte: b });
        env.observe(Transaction::SpiMosi { mode, byte: b });
    }
    env.expect(Transaction::Uart { byte: sent[0] });
    env.expect(Transaction::Uart { byte: sent[1] });
    env.observe(Transaction::Uart { byte: frames[0] });
    env.observe(Transaction::Uart { byte: frames[1] });
    println!("{}", env.finish()?);
    Ok(())
}

// ------------------------------------------------------- UART <-> I2C
fn bridge_uart_i2c_bidirectional() -> Result<(), UvmError> {
    let stim = uart_mask_wave(0x77, 64, 3);
    let wire = UartI2cWire {
        target: I2cTarget::new(0x5A, 3),
        stim,
        idx: 0,
        active: false,
        idle_uart: 1 << 3,
        stretched: 0,
    };
    let mut plat = Platform::new(wire);
    plat.load_engine(0, "uart_tx", Some(16), Some(PinMap::new(8, 31, 31, 31, 31, 31)));
    plat.load_engine(1, "uart_rx", Some(64), Some(PinMap::new(31, 31, 31, 3, 31, 31)));
    plat.load_engine(2, "i2c_master", Some(24), Some(PinMap::new(5, 6, 31, 5, 6, 31)));
    plat.spi_write(0x0C, (1 << 5) | (1 << 6));
    plat.spi_write(0x09, 0x80 | 2);
    plat.spi_write(0x0A, 0x80 | 0);
    plat.spi_write(0x07, 0x06);
    for eng in [0u8, 1, 2] {
        plat.start_engine(eng);
    }
    plat.wire.active = true;
    for _ in 0..6000 {
        plat.cycle();
        let frames = decode_uart_trace(&plat.trace, 16, 8);
        if plat.wire.target.rx_bytes.len() >= 2 && frames.contains(&0x5A) {
            break;
        }
    }
    for _ in 0..100 {
        plat.cycle();
    }
    let frames = decode_uart_trace(&plat.trace, 16, 8);
    let target_bytes = plat.wire.target.rx_bytes.clone();
    let stretched = plat.wire.stretched > 0;

    let mut env = Env::new("bridge_uart_i2c_bidirectional");
    env.cover("bridge=uart_i2c");
    env.cover("i2c_stretch=yes");
    assert_eq!(&target_bytes[..2], &[0xA0, 0x77], "target got UART byte as I2C write");
    assert_eq!(frames.first().copied(), Some(0x5A), "UART got I2C read byte");
    assert!(stretched, "target clock stretch fired");
    env.expect(Transaction::I2cWrite { addr: 0x50, byte: 0x77 });
    env.observe(Transaction::I2cWrite { addr: 0x50, byte: target_bytes[1] });
    env.expect(Transaction::I2cRead { addr: 0x50, byte: 0x5A, stretched: true });
    env.observe(Transaction::I2cRead { addr: 0x50, byte: frames[0], stretched });
    println!("{}", env.finish()?);
    Ok(())
}

// ------------------------------------------------------- SPI <-> I2C
fn bridge_spi_i2c(cpol: u8, cpha: u8) -> Result<(), UvmError> {
    let mode = (cpol << 1) | cpha;
    let half = 24usize;
    let idle_slv = (1u8 << 1) | (cpol << 2);
    let mut stim = Vec::new();
    stim.extend(std::iter::repeat(idle_slv).take(4 * half));
    stim.extend(spi_frame_masks(0x77, cpol, half, 1, 2, 3));
    let wire = SpiI2cWire {
        peer: SpiPeer::new(cpol, cpha, &[0xEE]),
        target: I2cTarget::new(0x5A, 2),
        stim,
        idx: 0,
        active: false,
        idle_slv,
        cpol,
        stretched: 0,
    };
    let mut plat = Platform::new(wire);
    plat.load_engine(0, &format!("spi_slave_mode{mode}"), Some(16),
                     Some(PinMap::new(31, 31, 31, 3, 2, 1)));
    plat.load_engine(1, "i2c_master", Some(24), Some(PinMap::new(5, 6, 31, 5, 6, 31)));
    plat.load_engine(2, &format!("spi_master_mode{mode}"), Some(16),
                     Some(PinMap::new(8, 9, 10, 4, 31, 31)));
    plat.spi_write(0x0C, (1 << 5) | (1 << 6));
    plat.spi_write(0x08, 0x80 | 1);
    plat.spi_write(0x09, 0x80 | 2);
    plat.spi_write(0x07, 0x03);
    for eng in [2u8, 1, 0] {
        plat.start_engine(eng);
    }
    plat.wire.active = true;
    for _ in 0..10000 {
        plat.cycle();
        if plat.wire.peer.rx == vec![0x5A] && plat.wire.target.rx_bytes.len() >= 2 {
            break;
        }
    }
    for _ in 0..160 {
        plat.cycle();
    }
    let target_bytes = plat.wire.target.rx_bytes.clone();
    let peer_rx = plat.wire.peer.rx.clone();
    let peer_frames = plat.wire.peer.frames;
    let eng_rx = plat.drain_engine_rx(2);

    let mut env = Env::new(&format!("bridge_spi_i2c_mode{mode}"));
    env.cover(&format!("spi_mode={mode}"));
    env.cover("bridge=spi_i2c");
    assert_eq!(&target_bytes[..2], &[0xA0, 0x77], "I2C target got SPI slave byte");
    assert_eq!(peer_frames, 1);
    assert_eq!(peer_rx, vec![0x5A], "SPI master sent I2C read byte over MOSI");
    assert_eq!(eng_rx, vec![0xEE], "SPI master RX FIFO got peer MISO");
    env.expect(Transaction::I2cWrite { addr: 0x50, byte: 0x77 });
    env.observe(Transaction::I2cWrite { addr: 0x50, byte: target_bytes[1] });
    env.expect(Transaction::SpiMosi { mode, byte: 0x5A });
    env.observe(Transaction::SpiMosi { mode, byte: peer_rx[0] });
    env.expect(Transaction::SpiMiso { mode, byte: 0xEE });
    env.observe(Transaction::SpiMiso { mode, byte: eng_rx[0] });
    println!("{}", env.finish()?);
    Ok(())
}

// ------------------------------------------------------------------- tests
macro_rules! mode_test {
    ($name:ident => $func:ident($cpol:expr, $cpha:expr)) => {
        #[test]
        fn $name() -> Result<(), UvmError> {
            let _g = common::lock();
            $func($cpol, $cpha)
        }
    };
}

mode_test!(bridge_spi_master_mode0_to_uart => bridge_spi_master_to_uart(0, 0));
mode_test!(bridge_spi_master_mode1_to_uart => bridge_spi_master_to_uart(0, 1));
mode_test!(bridge_spi_master_mode2_to_uart => bridge_spi_master_to_uart(1, 0));
mode_test!(bridge_spi_master_mode3_to_uart => bridge_spi_master_to_uart(1, 1));

mode_test!(bridge_uart_to_spi_master_mode0 => bridge_uart_to_spi_master(0, 0));
mode_test!(bridge_uart_to_spi_master_mode1 => bridge_uart_to_spi_master(0, 1));
mode_test!(bridge_uart_to_spi_master_mode2 => bridge_uart_to_spi_master(1, 0));
mode_test!(bridge_uart_to_spi_master_mode3 => bridge_uart_to_spi_master(1, 1));

mode_test!(bridge_spi_slave_mode0_to_uart => bridge_spi_slave_to_uart(0, 0));
mode_test!(bridge_spi_slave_mode1_to_uart => bridge_spi_slave_to_uart(0, 1));
mode_test!(bridge_spi_slave_mode2_to_uart => bridge_spi_slave_to_uart(1, 0));
mode_test!(bridge_spi_slave_mode3_to_uart => bridge_spi_slave_to_uart(1, 1));

mode_test!(bridge_spi_i2c_mode0 => bridge_spi_i2c(0, 0));
mode_test!(bridge_spi_i2c_mode1 => bridge_spi_i2c(0, 1));
mode_test!(bridge_spi_i2c_mode2 => bridge_spi_i2c(1, 0));
mode_test!(bridge_spi_i2c_mode3 => bridge_spi_i2c(1, 1));

#[test]
fn bridge_uart_i2c() -> Result<(), UvmError> {
    let _g = common::lock();
    bridge_uart_i2c_bidirectional()
}
