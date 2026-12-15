//! Safe Rust wrapper around the Verilated chip top (pe_top through project.v's
//! pin-compatible top module logic).
use crate::ffi::{
    pe_sim_cycles, pe_sim_free, pe_sim_new, pe_sim_step, pe_sim_uio_oe, pe_sim_uio_out,
    pe_sim_uo_out,
};
use std::ffi::c_void;

/// Outputs sampled after one rising clock edge.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Outputs {
    pub uo_out: u8,
    pub uio_out: u8,
    pub uio_oe: u8,
    pub cycle: u64,
}

/// Owns one Verilated model instance.
pub struct Sim {
    raw: *mut c_void,
}

impl Sim {
    pub fn new() -> Self {
        let raw = unsafe { pe_sim_new() };
        assert!(!raw.is_null(), "pe_sim_new returned null");
        Self { raw }
    }

    /// One clock cycle: drive inputs during the low phase, rise, sample.
    pub fn step(&mut self, ui_in: u8, uio_in: u8, rst_n: bool) -> Outputs {
        unsafe {
            pe_sim_step(self.raw, ui_in, uio_in, rst_n as u8);
            Outputs {
                uo_out: pe_sim_uo_out(self.raw),
                uio_out: pe_sim_uio_out(self.raw),
                uio_oe: pe_sim_uio_oe(self.raw),
                cycle: pe_sim_cycles(self.raw),
            }
        }
    }

    /// Hold reset for six edges, then release for four, matching bring_up()
    /// in the cocotb top harness.
    pub fn reset(&mut self) {
        for _ in 0..6 {
            self.step(0, 0, false);
        }
        for _ in 0..4 {
            self.step(0, 0, true);
        }
    }
}

impl Default for Sim {
    fn default() -> Self {
        Self::new()
    }
}

impl Drop for Sim {
    fn drop(&mut self) {
        unsafe { pe_sim_free(self.raw) };
    }
}
