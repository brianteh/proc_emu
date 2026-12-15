//! pe_uvm — a UVM-like Rust verification layer for the protocol emulator.
//!
//! Layers:
//! - `sim`: safe Verilator FFI wrapper around the real `pe_top` RTL;
//! - `bfm`: host SPI BFM, program loader, UART/SPI/I2C wire peers and
//!   drivers/monitors;
//! - `uvm`: transactions, sequencer, driver/monitor/agent, scoreboard,
//!   coverage and environment.
pub mod bfm;
pub mod ffi;
pub mod sim;
pub mod uvm;
