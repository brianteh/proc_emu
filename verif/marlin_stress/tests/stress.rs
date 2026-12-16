//! High-volume Marlin stress suite over the real Verilated `pe_top`.
//!
//! Each test repeats many randomized cases on the cached Verilator model with
//! no Python/VPI per-cycle overhead.  Counts and wall time are printed so the
//! throughput can be compared with the cocotb suites.
use pe_marlin_stress::*;
use std::path::Path;
use std::time::Instant;

fn rng_next(s: &mut u32) -> u32 {
    let mut x = *s;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *s = x;
    x
}

struct UartToSpiWire {
    peer: SpiPeer,
    stim: Vec<u8>,
    idx: usize,
    active: bool,
    idle_uart: u8,
    cs_uio: u8,
}

impl Wire for UartToSpiWire {
    fn pins(&mut self) -> (u8, u8) {
        let u = if self.active && self.idx < self.stim.len() {
            self.stim[self.idx]
        } else {
            self.idle_uart
        };
        let ei = (u & 0x1F) | ((self.peer.miso_bit & 1) << 4);
        (ei & 0x1F, self.cs_uio)
    }
    fn on_cycle(&mut self, out: &Out, _ei: u8, eu: u8) {
        let mosi = term_level(out, 5, eu);
        let clk = term_level(out, 6, eu);
        let cs = term_level(out, 7, eu);
        self.peer.tick(mosi, clk, cs);
        if self.active && self.idx + 1 < self.stim.len() {
            self.idx += 1;
        }
    }
}

fn manifest() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
}

#[test]
fn host_register_stress_many_cases() -> Result<(), Box<dyn std::error::Error>> {
    let runtime = make_runtime(manifest())?;
    let mut plat = Platform::new(runtime.create_model_simple::<PeTop>()?, IdleWire::new(0, 0));
    let start = Instant::now();
    let mut rng = 0x1234_5678u32;
    let mut cases = 0u32;
    let mut checks = 0u32;
    for _ in 0..256 {
        plat.reset();
        assert_eq!(plat.spi_read(0x00), 0x5045_0001);
        cases += 1;
        checks += 1;
        for _ in 0..6 {
            let addr = 0x07 + (rng_next(&mut rng) % 6) as u8; // 0x07..0x0C global rw
            let data = rng_next(&mut rng);
            let expect = match addr {
                0x07 => data & 0xF,
                0x08..=0x0B => data & 0xFF,
                0x0C => data & 0x7_FFFF,
                _ => unreachable!(),
            };
            plat.spi_write(addr, data);
            assert_eq!(plat.spi_read(addr), expect);
            cases += 1;
            checks += 1;
            // Per-engine CRC_HI (full 32-bit) and IN_MAP (16-bit shadow).
            let eng = (rng_next(&mut rng) % 3) as u8;
            let base = 0x10 + 0x10 * eng;
            let crc_hi = rng_next(&mut rng);
            plat.spi_write(base, crc_hi);
            assert_eq!(plat.spi_read(base), crc_hi);
            let in_map_val = rng_next(&mut rng) & 0xFFFF;
            plat.spi_write(base + 1, in_map_val);
            assert_eq!(plat.spi_read(base + 1), in_map_val);
            cases += 2;
            checks += 2;
        }
    }
    let ms = start.elapsed().as_secs_f64() * 1000.0;
    println!(
        "HOST_STRESS cases={cases} checks={checks} elapsed_ms={ms:.1}"
    );
    assert!(cases >= 3000 && checks >= 3000);
    Ok(())
}

#[test]
fn spi_mode_matrix_stress() -> Result<(), Box<dyn std::error::Error>> {
    let runtime = make_runtime(manifest())?;
    let start = Instant::now();
    let mut rng = 0xCAFE_BABEu32;
    let mut cases = 0u32;
    let mut bytes = 0u32;
    let mut wire = SpiPeerWire::new(0, 0, &[0], 5, 6, 7, 4);
    wire.base_ext_uio = 1 << (7 - 5);
    let mut plat = Platform::new(runtime.create_model_simple::<PeTop>()?, wire);
    for mode in 0..4u8 {
        let cpol = (mode >> 1) & 1;
        let cpha = mode & 1;
        let stem = format!("spi_master_mode{mode}");
        for _seed in 0..8 {
            plat.reset();
            plat.wire.peer = SpiPeer::new(cpol, cpha, &[0; 8]);
            plat.wire.base_ext_uio = 1 << (7 - 5);
            let mut sent = Vec::new();
            let mut reply = Vec::new();
            for _ in 0..8 {
                sent.push((rng_next(&mut rng) & 0xFF) as u8);
                reply.push((rng_next(&mut rng) & 0xFF) as u8);
            }
            plat.load_engine(0, &stem, Some(16), Some(PinMap::new(5, 6, 7, 4, 31, 31)));
            for b in &sent {
                plat.spi_write(0x19, *b as u32);
            }
            plat.wire.peer.tx = reply.iter().copied().collect();
            plat.start_engine(0);
            for _ in 0..30000 {
                plat.cycle();
                if plat.wire.peer.rx.len() >= 8 {
                    break;
                }
            }
            for _ in 0..80 {
                plat.cycle();
            }
            assert_eq!(plat.wire.peer.rx, sent, "mode {mode} seed {:?}", _seed);
            let got = plat.drain_engine_rx(0);
            assert_eq!(got, reply, "mode {mode} seed {:?}", _seed);
            cases += 1;
            bytes += 8;
        }
    }
    let ms = start.elapsed().as_secs_f64() * 1000.0;
    println!(
        "SPI_MODE_STRESS cases={cases} bytes_each_dir={bytes} elapsed_ms={ms:.1}"
    );
    assert_eq!(cases, 32);
    assert_eq!(bytes, 256);
    Ok(())
}

#[test]
fn uart_to_spi_bridge_stress() -> Result<(), Box<dyn std::error::Error>> {
    let runtime = make_runtime(manifest())?;
    let start = Instant::now();
    let mut rng = 0x0BAD_F00Du32;
    let mut cases = 0u32;
    let wire = UartToSpiWire {
        peer: SpiPeer::new(0, 0, &[0]),
        stim: Vec::new(),
        idx: 0,
        active: false,
        idle_uart: 1 << 3,
        cs_uio: 1 << (7 - 5),
    };
    let mut plat = Platform::new(runtime.create_model_simple::<PeTop>()?, wire);
    // Direction 1: UART RX -> bridge -> SPI master TX (modes 0..3).
    for mode in 0..4u8 {
        let cpol = (mode >> 1) & 1;
        let cpha = mode & 1;
        for _ in 0..5 {
            let uart_byte = (rng_next(&mut rng) & 0xFF) as u8;
            let peer_reply = (rng_next(&mut rng) & 0xFF) as u8;
            plat.reset();
            plat.wire = UartToSpiWire {
                peer: SpiPeer::new(cpol, cpha, &[peer_reply]),
                stim: uart_mask_wave(uart_byte, 64, 3),
                idx: 0,
                active: false,
                idle_uart: 1 << 3,
                cs_uio: 1 << (7 - 5),
            };
            let stem = format!("spi_master_mode{mode}");
            plat.load_engine(0, &stem, Some(16), Some(PinMap::new(5, 6, 7, 4, 31, 31)));
            plat.load_engine(1, "uart_rx", Some(64), Some(PinMap::new(31, 31, 31, 3, 31, 31)));
            plat.spi_write(0x09, 0x80 | 0);
            plat.spi_write(0x07, 0x02);
            plat.start_engine(0);
            plat.start_engine(1);
            plat.wire.active = true;
            for _ in 0..15000 {
                plat.cycle();
                if plat.wire.peer.rx == vec![uart_byte] {
                    break;
                }
            }
            for _ in 0..100 {
                plat.cycle();
            }
            assert_eq!(plat.wire.peer.rx, vec![uart_byte], "mode {mode}");
            assert_eq!(plat.drain_engine_rx(0), vec![peer_reply], "mode {mode}");
            cases += 1;
        }
    }
    let ms = start.elapsed().as_secs_f64() * 1000.0;
    println!("UART_TO_SPI_BRIDGE_STRESS cases={cases} elapsed_ms={ms:.1}");
    assert_eq!(cases, 4 * 5);
    Ok(())
}

#[test]
fn spi_to_uart_bridge_stress() -> Result<(), Box<dyn std::error::Error>> {
    let runtime = make_runtime(manifest())?;
    let start = Instant::now();
    let mut rng = 0x55AA_1234u32;
    let mut cases = 0u32;
    let mut wire = SpiPeerWire::new(0, 0, &[0], 5, 6, 7, 4);
    wire.base_ext_uio = 1 << (7 - 5);
    let mut plat = Platform::new(runtime.create_model_simple::<PeTop>()?, wire);
    // Direction 2: SPI master RX (MISO) -> bridge -> UART TX (modes 0..3).
    for mode in 0..4u8 {
        let cpol = (mode >> 1) & 1;
        let cpha = mode & 1;
        for _ in 0..4 {
            let mosi_byte = (rng_next(&mut rng) & 0xFF) as u8;
            let miso_byte = (rng_next(&mut rng) & 0xFF) as u8;
            plat.reset();
            plat.wire = SpiPeerWire::new(cpol, cpha, &[miso_byte], 5, 6, 7, 4);
            plat.wire.base_ext_uio = 1 << (7 - 5);
            let stem = format!("spi_master_mode{mode}");
            plat.load_engine(0, &stem, Some(16), Some(PinMap::new(5, 6, 7, 4, 31, 31)));
            plat.load_engine(1, "uart_tx", Some(16), Some(PinMap::new(8, 31, 31, 31, 31, 31)));
            plat.spi_write(0x08, 0x80 | 1);
            plat.spi_write(0x07, 0x01);
            plat.spi_write(0x19, mosi_byte as u32);
            plat.start_engine(1);
            plat.start_engine(0);
            for _ in 0..15000 {
                plat.cycle();
                if !plat.wire.peer.rx.is_empty()
                    && decode_uart_trace(&plat.trace, 16, 8).contains(&miso_byte)
                {
                    break;
                }
            }
            for _ in 0..80 {
                plat.cycle();
            }
            assert_eq!(plat.wire.peer.rx, vec![mosi_byte], "mode {mode}");
            let frames = decode_uart_trace(&plat.trace, 16, 8);
            assert_eq!(frames.first().copied(), Some(miso_byte), "mode {mode}");
            cases += 1;
        }
    }
    let ms = start.elapsed().as_secs_f64() * 1000.0;
    println!("SPI_TO_UART_BRIDGE_STRESS cases={cases} elapsed_ms={ms:.1}");
    assert_eq!(cases, 4 * 4);
    Ok(())
}

#[test]
fn smoke_direct_model() -> Result<(), Box<dyn std::error::Error>> {
    let runtime = make_runtime(manifest())?;
    let start = Instant::now();
    let mut plat = Platform::new(runtime.create_model_simple::<PeTop>()?, IdleWire::new(0, 0));
    assert_eq!(plat.spi_read(0x00), 0x5045_0001);
    let ms = start.elapsed().as_secs_f64() * 1000.0;
    println!("MARLIN_SMOKE_OK elapsed_ms={ms:.1}");
    Ok(())
}

#[test]
fn host_overflow_sticky_flags() -> Result<(), Box<dyn std::error::Error>> {
    let runtime = make_runtime(manifest())?;
    let start = Instant::now();
    let mut plat = Platform::new(
        runtime.create_model_simple::<PeTop>()?,
        IdleWire::new(0, 0),
    );
    let mut checks = 0u32;

    // Host TX FIFO overflow: 8 accepted, 9th dropped and sticky.
    for i in 0..8u32 {
        plat.spi_write(0x03, 0x40 + i);
    }
    let st = plat.spi_read(0x05);
    assert_eq!((st >> 1) & 0x1F, 8);
    assert_eq!(st & 1, 1);
    assert_eq!((st >> 6) & 1, 0);
    checks += 3;
    plat.spi_write(0x03, 0xEE);
    let st = plat.spi_read(0x05);
    assert_eq!((st >> 1) & 0x1F, 8);
    assert_eq!((st >> 6) & 1, 1);
    let fl = plat.spi_read(0x0E);
    assert_eq!(fl & 0xF, 0);
    assert_eq!((fl >> 4) & 1, 1);
    checks += 4;
    plat.spi_write(0x02, 0);
    assert_eq!((plat.spi_read(0x05) >> 6) & 1, 0);
    assert_eq!((plat.spi_read(0x05) >> 1) & 0x1F, 8);
    assert_eq!((plat.spi_read(0x0E) >> 4) & 1, 0);
    checks += 3;

    // Per-engine TX overflow: direct host push into full engine 0 TX FIFO.
    for i in 0..8u32 {
        plat.spi_write(0x19, 0x10 + i);
    }
    let st = plat.spi_read(0x1B);
    assert_eq!(((st >> 1) & 0x1F, st & 1, (st >> 6) & 1), (8, 1, 0));
    checks += 3;
    plat.spi_write(0x19, 0xEE);
    let st = plat.spi_read(0x1B);
    assert_eq!((st >> 6) & 1, 1);
    assert_eq!((plat.spi_read(0x0E) >> 11) & 1, 1);
    assert_eq!((plat.spi_read(0x0E) >> 12) & 1, 0);
    checks += 3;
    plat.spi_write(0x02, 0);
    assert_eq!((plat.spi_read(0x1B) >> 6) & 1, 0);
    assert_eq!((plat.spi_read(0x1B) >> 1) & 0x1F, 8);
    assert_eq!((plat.spi_read(0x0E) >> 11) & 1, 0);
    checks += 3;

    let ms = start.elapsed().as_secs_f64() * 1000.0;
    println!("HOST_STICKY_FLAGS checks={checks} elapsed_ms={ms:.1}");
    assert!(checks >= 19);
    Ok(())
}
