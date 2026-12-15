//! Rust UVM-like tests: host register bus, UART TX/RX, I2C master with
//! target clock stretching, plus a small host/register agent sequence.
mod common;

use pe_uvm::bfm::*;
use pe_uvm::uvm::*;

#[test]
fn host_register_agent_roundtrip() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    let mut plat = Platform::new(IdleWire::new(0, 0));
    let mut env = Env::new("host_register_agent");

    let id = plat.spi_read(0x00);
    assert_eq!(id, 0x5045_0001, "chip ID readback");
    env.expect(Transaction::HostReg { write: false, addr: 0x00, data: 0x5045_0001 });
    env.observe(Transaction::HostReg { write: false, addr: 0x00, data: id });
    env.cover("bus=host_spi");

    // Exercise the UVM agent/sequencer/driver path for route + bridge regs.
    let mut agent = Agent::new(HostSpiDriver::default(), UartTxMonitor::new(16, 8));
    agent.schedule(HostSpiOp::Write { addr: 0x07, data: 0x5 });
    agent.schedule(HostSpiOp::Expect { addr: 0x07, value: 0x5, mask: 0xF });
    agent.schedule(HostSpiOp::Write { addr: 0x0B, data: 0x83 });
    agent.schedule(HostSpiOp::Expect { addr: 0x0B, value: 0x83, mask: 0xFF });
    let _ = agent.run(&mut plat)?;
    assert_eq!(agent.driver.reads, vec![0x5, 0x83]);
    env.cover("agent=host_spi");

    let summary = env.finish()?;
    println!("{summary}");
    Ok(())
}

#[test]
fn uart_tx_test() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    let mut plat = Platform::new(IdleWire::new(0, 0));
    let tx_map = PinMap::new(8, 31, 31, 31, 31, 31);
    plat.load_engine(0, "uart_tx", Some(16), Some(tx_map));
    // Preload two bytes into the engine TX FIFO, then start.
    plat.spi_write(0x19, 0xA7);
    plat.spi_write(0x19, 0x53);
    plat.start_engine(0);
    for _ in 0..1500 {
        plat.cycle();
    }

    let mut env = Env::new("uart_tx_uvm");
    env.cover("protocol=uart");
    env.cover("uart_dir=tx");
    env.expect(Transaction::Uart { byte: 0xA7 });
    env.expect(Transaction::Uart { byte: 0x53 });

    let mut mon = UartTxMonitor::new(16, 8);
    let mut observed = Vec::new();
    mon.sample(&plat, &mut |tx| observed.push(tx));
    assert_eq!(observed.len(), 2, "two UART frames decoded");
    for tx in observed {
        env.observe(tx);
    }
    let summary = env.finish()?;
    println!("{summary}");
    Ok(())
}

#[test]
fn uart_rx_test() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    let masks = uart_mask_wave(0x3C, 64, 3);
    let total = masks.len();
    let mut plat = Platform::new(WaveWire::new(masks, 1 << 3, 0));
    let rx_map = PinMap::new(31, 31, 31, 3, 31, 31);
    plat.load_engine(1, "uart_rx", Some(64), Some(rx_map));
    plat.start_engine(1);
    plat.wire.start();
    for _ in 0..(total + 300) {
        plat.cycle();
    }
    let got = plat.drain_engine_rx(1);

    let mut env = Env::new("uart_rx_uvm");
    env.cover("protocol=uart");
    env.cover("uart_dir=rx");
    env.expect(Transaction::Uart { byte: 0x3C });
    for b in &got {
        env.observe(Transaction::Uart { byte: *b });
    }
    assert_eq!(got, vec![0x3C], "RTL RX FIFO holds the decoded UART byte");
    let summary = env.finish()?;
    println!("{summary}");
    Ok(())
}

#[test]
fn i2c_master_write_read_with_stretch() -> std::result::Result<(), UvmError> {
    let _g = common::lock();
    let mut plat = Platform::new(I2cTargetWire::new(0x5A, 3, 5, 6));
    let i2c_map = PinMap::new(5, 6, 31, 5, 6, 31);
    plat.load_engine(1, "i2c_master", Some(24), Some(i2c_map));
    // Open-drain pin class for SDA=vpin5, SCL=vpin6, then TX write byte.
    plat.spi_write(0x0C, (1 << 5) | (1 << 6));
    plat.spi_write(0x29, 0x77); // engine 1 TX_DATA
    plat.start_engine(1);
    for _ in 0..2200 {
        plat.cycle();
    }
    let got = plat.drain_engine_rx(1);
    let target_bytes = plat.wire.target.rx_bytes.clone();
    let stretched = plat.wire.stretched_cycles > 0;

    let mut env = Env::new("i2c_master_uvm");
    env.cover("protocol=i2c");
    env.cover("i2c_role=master");
    env.cover("i2c_stretch=yes");
    // Target received: address byte 0xA0 (0x50 write) then data 0x77;
    // master read byte 0x5A with clock stretching.
    assert_eq!(&target_bytes[..2], &[0xA0, 0x77], "I2C target saw address+write byte");
    env.expect(Transaction::I2cWrite { addr: 0x50, byte: 0x77 });
    env.observe(Transaction::I2cWrite { addr: 0x50, byte: target_bytes[1] });
    env.expect(Transaction::I2cRead { addr: 0x50, byte: 0x5A, stretched: true });
    assert_eq!(got, vec![0x5A], "I2C master read byte into RX FIFO");
    for b in &got {
        env.observe(Transaction::I2cRead { addr: 0x50, byte: *b, stretched });
    }
    assert!(stretched, "scripted clock stretch fired");
    let summary = env.finish()?;
    println!("{summary}");
    Ok(())
}
