use std::sync::{Mutex, MutexGuard};

// The Verilated model itself is single-threaded in this layer; serialize test
// bodies so `cargo test` is deterministic even with the default harness.
static SIM_LOCK: Mutex<()> = Mutex::new(());

pub fn lock() -> MutexGuard<'static, ()> {
    SIM_LOCK.lock().unwrap_or_else(|e| e.into_inner())
}
