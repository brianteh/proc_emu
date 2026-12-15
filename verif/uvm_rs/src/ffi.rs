// Raw C ABI declarations for the Verilated pe_top wrapper (src/cpp/pe_sim.cpp).
use std::ffi::c_void;

extern "C" {
    pub fn pe_sim_new() -> *mut c_void;
    pub fn pe_sim_free(p: *mut c_void);
    pub fn pe_sim_step(p: *mut c_void, ui_in: u8, uio_in: u8, rst_n: u8);
    pub fn pe_sim_uo_out(p: *mut c_void) -> u8;
    pub fn pe_sim_uio_out(p: *mut c_void) -> u8;
    pub fn pe_sim_uio_oe(p: *mut c_void) -> u8;
    pub fn pe_sim_cycles(p: *mut c_void) -> u64;
}
