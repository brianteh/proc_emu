//! rustdv UVM-analog testbench for the protocol-emulator chip top (`pe_top`).
//!
//! Loaded by Icarus as a VPI library.  `rustdv` supplies the UVM analog:
//! component tree/phases, objections, ConfigDb, factory, TLM analysis ports,
//! sequencer/sequences, scoreboard, coverage and the test runner.  This crate
//! supplies the pe_top BFM, protocol peers and four UVM tests.
pub mod bfm;
pub mod env;
pub mod items;
pub mod sequences;

use crate::bfm::PeBfm;
use crate::env::PeEnv;
use crate::sequences::{BaseSeq, BridgeSeq, HostRegSeq, SpiModesSeq, UartI2cSeq};
use rustdv::prelude::*;
use std::rc::Rc;

#[cfg(test)]
use rustdv_vpi_stubs as _;

rustdv::vpi_bootstrap!();

#[derive(Component, Default)]
pub struct BaseTest {
    #[component]
    env: RustdvComp,
}

impl Component for BaseTest {
    fn build(&mut self, ctx: &mut RustdvCtx) {
        let bfm = PeBfm::new(&ctx.dut()).expect("pe_top signals");
        ConfigDb::set(None, "*", "BFM", bfm);
        self.env = PeEnv::new_comp();
    }

    async fn run(&mut self, ctx: &mut RustdvCtx) -> Result<(), TestError> {
        let _obj = ctx.raise_objection("stimulus");
        let bfm: Rc<PeBfm> = ConfigDb::get(Some(ctx), "", "BFM")?;
        bfm.start_clock();
        let seqr: Sequencer<crate::items::PeCmd, crate::items::PeResult> =
            ConfigDb::get(Some(ctx), "", "SEQR")?;
        let mut seq = create_seq::<BaseSeq>();
        seq.start(&seqr).await?;
        bfm.wait_drained().await;
        ctx.info("sequence complete");
        Ok(())
    }
}

#[rustdv::test(timeout_time = 60, timeout_unit = "ms")]
#[derive(Component, Default)]
struct HostRegisterTest {
    #[component]
    inner: RustdvComp,
}

impl Component for HostRegisterTest {
    fn build(&mut self, _ctx: &mut RustdvCtx) {
        set_seq_override::<BaseSeq, HostRegSeq>();
        ConfigDb::set(None, "*", "REQ_COV", vec!["host_reg".to_string()]);
        self.inner = BaseTest::new_comp();
    }
}

#[rustdv::test(timeout_time = 120, timeout_unit = "ms")]
#[derive(Component, Default)]
struct SpiModesTest {
    #[component]
    inner: RustdvComp,
}

impl Component for SpiModesTest {
    fn build(&mut self, _ctx: &mut RustdvCtx) {
        set_seq_override::<BaseSeq, SpiModesSeq>();
        let mut req = Vec::new();
        for mode in 0..4 {
            req.push(format!("spi_master_mode{mode}"));
            req.push(format!("spi_slave_mode{mode}"));
        }
        ConfigDb::set(None, "*", "REQ_COV", req);
        self.inner = BaseTest::new_comp();
    }
}

#[rustdv::test(timeout_time = 120, timeout_unit = "ms")]
#[derive(Component, Default)]
struct UartI2cTest {
    #[component]
    inner: RustdvComp,
}

impl Component for UartI2cTest {
    fn build(&mut self, _ctx: &mut RustdvCtx) {
        set_seq_override::<BaseSeq, UartI2cSeq>();
        ConfigDb::set(
            None,
            "*",
            "REQ_COV",
            vec!["uart_tx".to_string(), "uart_rx".to_string(), "i2c_master".to_string(), "i2c_stretch".to_string()],
        );
        self.inner = BaseTest::new_comp();
    }
}

#[rustdv::test(timeout_time = 180, timeout_unit = "ms")]
#[derive(Component, Default)]
struct BridgeTest {
    #[component]
    inner: RustdvComp,
}

impl Component for BridgeTest {
    fn build(&mut self, _ctx: &mut RustdvCtx) {
        set_seq_override::<BaseSeq, BridgeSeq>();
        let mut req = Vec::new();
        for mode in 0..4 {
            req.push(format!("bridge_uart_to_spi_mode{mode}"));
            req.push(format!("bridge_spi_to_uart_mode{mode}"));
        }
        req.push("rate_matched".to_string());
        req.push("rate_unmatched".to_string());
        ConfigDb::set(None, "*", "REQ_COV", req);
        self.inner = BaseTest::new_comp();
    }
}
