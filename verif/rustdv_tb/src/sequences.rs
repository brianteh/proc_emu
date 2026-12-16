//! Sequences: stimulus programs for the rustdv tests.
use crate::items::{PeCmd, PeResult};
use rustdv::prelude::*;

async fn send(
    ctx: &mut SeqCtx<PeCmd, PeResult>,
    cmd: PeCmd,
) -> Result<(), SeqError> {
    let mut item = cmd;
    ctx.start_item(&mut item).await?;
    ctx.finish_item(item).await?;
    Ok(())
}

/// Default sequence: one host ID readback (also useful as a smoke test).
#[derive(Default)]
pub struct BaseSeq;

impl Sequence for BaseSeq {
    type Req = PeCmd;
    type Rsp = PeResult;
    async fn body(&mut self, ctx: &mut SeqCtx<PeCmd, PeResult>) -> Result<(), SeqError> {
        send(ctx, PeCmd::HostReg { write: false, addr: 0x00, data: 0x5045_0001, mask: 0xFFFF_FFFF }).await
    }
}

/// Randomized host-register write/readback checks.
#[derive(Default)]
pub struct HostRegSeq;
impl Sequence for HostRegSeq {
    type Req = PeCmd;
    type Rsp = PeResult;
    async fn body(&mut self, ctx: &mut SeqCtx<PeCmd, PeResult>) -> Result<(), SeqError> {
        let mut rng = ctx.rng();
        let addrs: [(u8, u32); 15] = [
            (0x07, 0xF), (0x08, 0xFF), (0x09, 0xFF), (0x0A, 0xFF), (0x0B, 0xFF), (0x0C, 0x7_FFFF),
            (0x10, 0xFFFF_FFFF), (0x11, 0xFFFF), (0x20, 0xFFFF_FFFF), (0x21, 0xFFFF),
            (0x30, 0xFFFF_FFFF), (0x31, 0xFFFF), (0x18, 0xFFFF), (0x28, 0xFFFF), (0x38, 0xFFFF),
        ];
        for _ in 0..64 {
            let (addr, mask) = addrs[(rng.u8() as usize) % addrs.len()];
            let data = u32::from_le_bytes([rng.u8(), rng.u8(), rng.u8(), rng.u8()]);
            send(ctx, PeCmd::HostReg { write: true, addr, data, mask }).await?;
        }
        Ok(())
    }
}

/// SPI master + slave modes 0..3 with randomized full-duplex payloads.
#[derive(Default)]
pub struct SpiModesSeq;
impl Sequence for SpiModesSeq {
    type Req = PeCmd;
    type Rsp = PeResult;
    async fn body(&mut self, ctx: &mut SeqCtx<PeCmd, PeResult>) -> Result<(), SeqError> {
        let mut rng = ctx.rng();
        for mode in 0..4u8 {
            let tx = vec![rng.u8(), rng.u8()];
            let rx = vec![rng.u8(), rng.u8()];
            send(ctx, PeCmd::SpiMaster { mode, tx, rx }).await?;
        }
        for mode in 0..4u8 {
            let mosi = vec![rng.u8(), rng.u8()];
            send(ctx, PeCmd::SpiSlave { mode, mosi }).await?;
        }
        Ok(())
    }
}

/// UART TX/RX plus I2C write/read with target clock stretch.
#[derive(Default)]
pub struct UartI2cSeq;
impl Sequence for UartI2cSeq {
    type Req = PeCmd;
    type Rsp = PeResult;
    async fn body(&mut self, ctx: &mut SeqCtx<PeCmd, PeResult>) -> Result<(), SeqError> {
        let mut rng = ctx.rng();
        send(ctx, PeCmd::UartTx { bytes: vec![rng.u8(), rng.u8(), rng.u8()] }).await?;
        send(ctx, PeCmd::UartRx { bytes: vec![rng.u8(), rng.u8(), rng.u8()] }).await?;
        send(ctx, PeCmd::I2c { write_byte: rng.u8(), read_byte: rng.u8() }).await?;
        Ok(())
    }
}

/// UART <-> SPI bridge modes 0..3 in both directions plus the two sustained
/// S5 rate cases (matched service vs unmatched buffer-then-drop).
#[derive(Default)]
pub struct BridgeSeq;
impl Sequence for BridgeSeq {
    type Req = PeCmd;
    type Rsp = PeResult;
    async fn body(&mut self, ctx: &mut SeqCtx<PeCmd, PeResult>) -> Result<(), SeqError> {
        let mut rng = ctx.rng();
        for mode in 0..4u8 {
            for direction in 0..2u8 {
                let input = rng.u8();
                let reply = rng.u8();
                send(ctx, PeCmd::BridgeUartSpi { mode, direction, input, reply }).await?;
            }
        }
        send(ctx, PeCmd::Rate { matched: true }).await?;
        send(ctx, PeCmd::Rate { matched: false }).await?;
        Ok(())
    }
}
