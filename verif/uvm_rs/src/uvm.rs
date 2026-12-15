//! UVM-like verification primitives in Rust.
//!
//! This is intentionally a small, readable subset of the UVM testbench
//! architecture adapted to Rust and a Verilated RTL model:
//! - transactions (`Transaction`),
//! - `Sequencer` / `Driver` / `Monitor` / `Agent`,
//! - `Scoreboard` with ordered expected-vs-observed checking,
//! - `Coverage` with explicit named bins and goals,
//! - `Env` tying scoreboard + coverage together per test.
//!
//! The concrete bus-functional models (host SPI, UART, I2C, SPI peers)
//! live in `bfm.rs` and implement `Driver` / `Monitor` / `Wire`.
use crate::bfm::{Platform, Wire};
use std::collections::{BTreeMap, VecDeque};
use std::fmt;

#[derive(Debug, Clone)]
pub enum UvmError {
    Mismatch(String),
    Protocol(String),
    Io(String),
}

impl fmt::Display for UvmError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            UvmError::Mismatch(s) => write!(f, "scoreboard mismatch: {s}"),
            UvmError::Protocol(s) => write!(f, "protocol error: {s}"),
            UvmError::Io(s) => write!(f, "i/o error: {s}"),
        }
    }
}

impl std::error::Error for UvmError {}

pub type Result<T> = std::result::Result<T, UvmError>;

/// Common transaction vocabulary observed on the chip wires and host bus.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Transaction {
    HostReg {
        write: bool,
        addr: u8,
        data: u32,
    },
    SpiMosi {
        mode: u8,
        byte: u8,
    },
    SpiMiso {
        mode: u8,
        byte: u8,
    },
    SpiFrame {
        mode: u8,
        mosi: u8,
        miso: u8,
    },
    Uart {
        byte: u8,
    },
    I2cWrite {
        addr: u8,
        byte: u8,
    },
    I2cRead {
        addr: u8,
        byte: u8,
        stretched: bool,
    },
    BridgeByte {
        src: u8,
        dst: u8,
        byte: u8,
    },
    HostRx {
        byte: u8,
    },
    Capture {
        count: u8,
    },
}

impl Transaction {
    pub fn label(&self) -> String {
        match self {
            Transaction::HostReg { write, addr, data } => {
                format!("host {} addr=0x{addr:02x} data=0x{data:08x}",
                        if *write { "WR" } else { "RD" })
            }
            Transaction::SpiMosi { mode, byte } => {
                format!("SPI{mode} MOSI=0x{byte:02x}")
            }
            Transaction::SpiMiso { mode, byte } => {
                format!("SPI{mode} MISO=0x{byte:02x}")
            }
            Transaction::SpiFrame { mode, mosi, miso } => {
                format!("SPI{mode} MOSI=0x{mosi:02x}/MISO=0x{miso:02x}")
            }
            Transaction::Uart { byte } => format!("UART=0x{byte:02x}"),
            Transaction::I2cWrite { addr, byte } => {
                format!("I2C write addr=0x{addr:02x} byte=0x{byte:02x}")
            }
            Transaction::I2cRead { addr, byte, stretched } => {
                format!("I2C read addr=0x{addr:02x} byte=0x{byte:02x} stretched={stretched}")
            }
            Transaction::BridgeByte { src, dst, byte } => {
                format!("bridge src={src} dst={dst} byte=0x{byte:02x}")
            }
            Transaction::HostRx { byte } => format!("HOST_RX=0x{byte:02x}"),
            Transaction::Capture { count } => format!("capture count={count}"),
        }
    }
}

impl fmt::Display for Transaction {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.label())
    }
}

pub trait SeqItem: Clone {
    fn kind(&self) -> &'static str;
}

impl SeqItem for Transaction {
    fn kind(&self) -> &'static str {
        match self {
            Transaction::HostReg { .. } => "HostReg",
            Transaction::SpiMosi { .. } => "SpiMosi",
            Transaction::SpiMiso { .. } => "SpiMiso",
            Transaction::SpiFrame { .. } => "SpiFrame",
            Transaction::Uart { .. } => "Uart",
            Transaction::I2cWrite { .. } => "I2cWrite",
            Transaction::I2cRead { .. } => "I2cRead",
            Transaction::BridgeByte { .. } => "BridgeByte",
            Transaction::HostRx { .. } => "HostRx",
            Transaction::Capture { .. } => "Capture",
        }
    }
}

/// Ordered item queue feeding a driver (UVM sequencer analogue).
pub struct Sequencer<T: SeqItem> {
    queue: VecDeque<T>,
}

impl<T: SeqItem> Default for Sequencer<T> {
    fn default() -> Self {
        Self::new()
    }
}

impl<T: SeqItem> Sequencer<T> {
    pub fn new() -> Self {
        Self { queue: VecDeque::new() }
    }
    pub fn push(&mut self, item: T) {
        self.queue.push_back(item);
    }
    pub fn pop(&mut self) -> Option<T> {
        self.queue.pop_front()
    }
    pub fn len(&self) -> usize {
        self.queue.len()
    }
    pub fn is_empty(&self) -> bool {
        self.queue.is_empty()
    }
}

/// Drives one sequence item onto the DUT/platform.
pub trait Driver<W: Wire> {
    type Item: SeqItem;
    fn drive(&mut self, plat: &mut Platform<W>, item: &Self::Item) -> Result<()>;
}

/// Samples completed observations from the platform and emits transactions.
pub trait Monitor<W: Wire> {
    fn sample(&mut self, plat: &Platform<W>, emit: &mut dyn FnMut(Transaction));
}

/// A driver + monitor + sequencer bundle (UVM agent analogue).
pub struct Agent<W: Wire, D: Driver<W>, M: Monitor<W>> {
    pub driver: D,
    pub monitor: M,
    pub sequencer: Sequencer<D::Item>,
}

impl<W: Wire, D: Driver<W>, M: Monitor<W>> Agent<W, D, M> {
    pub fn new(driver: D, monitor: M) -> Self {
        Self { driver, monitor, sequencer: Sequencer::new() }
    }
    pub fn schedule(&mut self, item: D::Item) {
        self.sequencer.push(item);
    }
    /// Run all queued items through the driver, then collect monitor
    /// transactions.  Returns the emitted transaction list.
    pub fn run(&mut self, plat: &mut Platform<W>) -> Result<Vec<Transaction>> {
        while let Some(item) = self.sequencer.pop() {
            self.driver.drive(plat, &item)?;
        }
        let mut out = Vec::new();
        let mut emit = |tx: Transaction| out.push(tx);
        self.monitor.sample(plat, &mut emit);
        Ok(out)
    }
}

/// Ordered expected-vs-observed transaction scoreboard.
pub struct Scoreboard<T: PartialEq + fmt::Debug + Clone> {
    expected: VecDeque<T>,
    actual: Vec<T>,
    pub matched: u64,
}

impl<T: PartialEq + fmt::Debug + Clone> Default for Scoreboard<T> {
    fn default() -> Self {
        Self::new()
    }
}

impl<T: PartialEq + fmt::Debug + Clone> Scoreboard<T> {
    pub fn new() -> Self {
        Self { expected: VecDeque::new(), actual: Vec::new(), matched: 0 }
    }
    pub fn expect(&mut self, item: T) {
        self.expected.push_back(item);
    }
    pub fn observe(&mut self, item: T) {
        self.actual.push(item);
    }
    pub fn pending_expected(&self) -> usize {
        self.expected.len()
    }
    pub fn pending_actual(&self) -> usize {
        self.actual.len()
    }
    /// Compare in order and consume both queues.  Reports the first
    /// differing index with both full lists for quick debugging.
    pub fn check(&mut self) -> Result<()> {
        let exp: Vec<T> = self.expected.drain(..).collect();
        let act: Vec<T> = std::mem::take(&mut self.actual);
        if exp == act {
            self.matched += exp.len() as u64;
            return Ok(());
        }
        for i in 0..exp.len().max(act.len()) {
            let e = exp.get(i);
            let a = act.get(i);
            if e != a {
                return Err(UvmError::Mismatch(format!(
                    "index {i}: expected {:?}, observed {:?}; expected list={:?}; observed list={:?}",
                    e, a, exp, act
                )));
            }
        }
        Err(UvmError::Mismatch(format!(
            "expected {:?}, observed {:?}", exp, act
        )))
    }
}

/// Named coverpoint bins with explicit goals.
pub struct Coverage {
    bins: BTreeMap<String, (u64, u64)>, // (hits, goal)
}

impl Default for Coverage {
    fn default() -> Self {
        Self::new()
    }
}

impl Coverage {
    pub fn new() -> Self {
        Self { bins: BTreeMap::new() }
    }
    /// Register a bin and its goal (default hit increments goal by one if a
    /// bin is created implicitly by `hit`).
    pub fn define(&mut self, name: &str, goal: u64) {
        let e = self.bins.entry(name.to_string()).or_insert((0, 0));
        if goal > e.1 {
            e.1 = goal;
        }
    }
    pub fn hit(&mut self, name: &str) {
        let e = self.bins.entry(name.to_string()).or_insert((0, 1));
        if e.1 == 0 {
            e.1 = 1;
        }
        e.0 += 1;
    }
    pub fn sample(&mut self, point: &str, value: &str) {
        let key = format!("{point}={value}");
        self.hit(&key);
    }
    pub fn hits(&self, name: &str) -> u64 {
        self.bins.get(name).map(|v| v.0).unwrap_or(0)
    }
    pub fn all_met(&self) -> bool {
        self.bins.values().all(|(h, g)| h >= g)
    }
    pub fn report(&self) -> String {
        let mut s = String::new();
        for (k, (h, g)) in &self.bins {
            s.push_str(&format!("{k}: {h}/{g} "));
        }
        s
    }
}

/// Top-level environment façade used by each Rust test.
pub struct Env {
    pub name: String,
    pub scoreboard: Scoreboard<Transaction>,
    pub coverage: Coverage,
    pub log: Vec<String>,
}

impl Env {
    pub fn new(name: &str) -> Self {
        Self {
            name: name.to_string(),
            scoreboard: Scoreboard::new(),
            coverage: Coverage::new(),
            log: Vec::new(),
        }
    }
    pub fn expect(&mut self, tx: Transaction) {
        self.log.push(format!("expect {}", tx.label()));
        self.scoreboard.expect(tx);
    }
    pub fn observe(&mut self, tx: Transaction) {
        self.log.push(format!("observe {}", tx.label()));
        self.scoreboard.observe(tx);
    }
    pub fn cover(&mut self, bin: &str) {
        self.coverage.hit(bin);
    }
    pub fn cover_goal(&mut self, bin: &str, goal: u64) {
        self.coverage.define(bin, goal);
    }
    /// Check scoreboard and coverage; returns a one-line evidence summary.
    pub fn finish(&mut self) -> Result<String> {
        self.scoreboard.check()?;
        if !self.coverage.all_met() {
            return Err(UvmError::Mismatch(format!(
                "coverage goals not met: {}",
                self.coverage.report()
            )));
        }
        Ok(format!(
            "{}: {} transactions matched; coverage [{}]",
            self.name,
            self.scoreboard.matched,
            self.coverage.report()
        ))
    }
}

#[cfg(test)]
mod unit_tests {
    use super::*;

    #[test]
    fn scoreboard_detects_order_and_value_errors() {
        let mut sb: Scoreboard<u8> = Scoreboard::new();
        sb.expect(1);
        sb.expect(2);
        sb.observe(1);
        sb.observe(2);
        assert!(sb.check().is_ok());
        sb.expect(3);
        sb.observe(4);
        assert!(sb.check().is_err());
    }

    #[test]
    fn coverage_requires_each_bin_goal() {
        let mut cov = Coverage::new();
        for mode in 0..4 {
            cov.define(&format!("spi_mode={mode}"), 1);
        }
        cov.sample("spi_mode", "0");
        assert!(!cov.all_met());
        cov.sample("spi_mode", "1");
        cov.sample("spi_mode", "2");
        cov.sample("spi_mode", "3");
        assert!(cov.all_met());
        assert_eq!(cov.hits("spi_mode=2"), 1);
    }

    #[test]
    fn coverage_goal_requires_repeated_hits() {
        let mut cov = Coverage::new();
        cov.define("burst_2", 2);
        cov.hit("burst_2");
        assert!(!cov.all_met());
        cov.hit("burst_2");
        assert!(cov.all_met());
    }
}
