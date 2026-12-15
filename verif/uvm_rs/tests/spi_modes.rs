//! Rust UVM-like tests for SPI modes 0..3, both master and slave programs.
mod common;

use pe_uvm::bfm::*;
use pe_uvm::uvm::*;

fn run_spi_master(cpol: u8, cpha: u8) -> std::result::Result<(), UvmError> {
    let mode = (cpol << 1) | cpha;
    let mut wire = SpiPeerWire::new(cpol, cpha, &[0xC3, 0x3C], 5, 6, 7, 4);
    // CS idles high via the external pull-up when the engine is not driving.
    wire.base_ext_uio = 1 << (7 - 5);
    let mut plat = Platform::new(wire);
    let map = PinMap::new(5, 6, 7, 4, 31, 31);
    plat.load_engine(0, &format!("spi_master_mode{mode}"), Some(16), Some(map));
    plat.spi_write(0x19, 0xA5);
    plat.spi_write(0x19, 0x5A);
    plat.start_engine(0);
    for _ in 0..12000 {
        plat.cycle();
        if plat.wire.peer.rx.len() >= 2 {
            break;
        }
    }
    for _ in 0..120 {
        plat.cycle();
    }
    let frames = plat.wire.peer.frames;
    let peer_rx = plat.wire.peer.rx.clone();
    let eng_rx = plat.drain_engine_rx(0);

    let mut env = Env::new(&format!("spi_master_mode{mode}"));
    env.cover(&format!("spi_mode={mode}"));
    env.cover("spi_role=master");
    assert_eq!(frames, 2, "mode {mode}: two CS frames / transactions");
    assert_eq!(peer_rx, vec![0xA5, 0x5A], "mode {mode}: peer captured MOSI");
    assert_eq!(eng_rx, vec![0xC3, 0x3C], "mode {mode}: engine RX FIFO holds MISO");
    for (tx, rx) in [(0xA5u8, 0xC3u8), (0x5Au8, 0x3Cu8)] {
        env.expect(Transaction::SpiMosi { mode, byte: tx });
        env.expect(Transaction::SpiMiso { mode, byte: rx });
    }
    for i in 0..peer_rx.len() {
        env.observe(Transaction::SpiMosi { mode, byte: peer_rx[i] });
        env.observe(Transaction::SpiMiso { mode, byte: eng_rx[i] });
    }
    let summary = env.finish()?;
    println!("{summary}");
    Ok(())
}

fn run_spi_slave(cpol: u8, cpha: u8) -> std::result::Result<(), UvmError> {
    let mode = (cpol << 1) | cpha;
    let half = 48usize;
    let idle = (1u8 << 1) | (cpol << 2); // CS high, SCLK idle at CPOL
    let sent = [0xA5u8, 0x3C, 0x81];
    let mut masks = Vec::new();
    masks.extend(std::iter::repeat(idle).take(4 * half));
    for b in sent {
        masks.extend(spi_frame_masks(b, cpol, half, 1, 2, 3));
    }
    let total = masks.len();
    let mut plat = Platform::new(WaveWire::new(masks, idle, 0));
    let map = PinMap::new(31, 31, 31, 3, 2, 1);
    plat.load_engine(0, &format!("spi_slave_mode{mode}"), Some(16), Some(map));
    plat.start_engine(0);
    plat.wire.start();
    for _ in 0..(total + 300) {
        plat.cycle();
    }
    let got = plat.drain_engine_rx(0);

    let mut env = Env::new(&format!("spi_slave_mode{mode}"));
    env.cover(&format!("spi_mode={mode}"));
    env.cover("spi_role=slave");
    for b in sent {
        env.expect(Transaction::SpiMosi { mode, byte: b });
    }
    for b in &got {
        env.observe(Transaction::SpiMosi { mode, byte: *b });
    }
    assert_eq!(got, sent.to_vec(), "mode {mode}: slave RX FIFO matches waveform");
    let summary = env.finish()?;
    println!("{summary}");
    Ok(())
}

#[test]
fn spi_master_mode0() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    run_spi_master(0, 0)
}

#[test]
fn spi_master_mode1() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    run_spi_master(0, 1)
}

#[test]
fn spi_master_mode2() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    run_spi_master(1, 0)
}

#[test]
fn spi_master_mode3() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    run_spi_master(1, 1)
}

#[test]
fn spi_slave_mode0() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    run_spi_slave(0, 0)
}

#[test]
fn spi_slave_mode1() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    run_spi_slave(0, 1)
}

#[test]
fn spi_slave_mode2() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    run_spi_slave(1, 0)
}

#[test]
fn spi_slave_mode3() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    run_spi_slave(1, 1)
}
