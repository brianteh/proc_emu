//! Transaction items and the scoreboard predictor.

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum PeCmd {
    HostReg { write: bool, addr: u8, data: u32, mask: u32 },
    SpiMaster { mode: u8, tx: Vec<u8>, rx: Vec<u8> },
    SpiSlave { mode: u8, mosi: Vec<u8> },
    UartTx { bytes: Vec<u8> },
    UartRx { bytes: Vec<u8> },
    I2c { write_byte: u8, read_byte: u8 },
    BridgeUartSpi { mode: u8, direction: u8, input: u8, reply: u8 },
    Rate { matched: bool },
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PeResult {
    HostReg(u32),
    SpiFrame { mode: u8, mosi: Vec<u8>, miso: Vec<u8> },
    Uart(Vec<u8>),
    I2c { addr: u8, write: u8, master: Vec<u8>, stretched: bool },
    Bridge { mode: u8, direction: u8, a: Vec<u8>, b: Vec<u8> },
    Rate { matched: bool, produced: u32, delivered: u32, frames: u32 },
}

/// Golden prediction from the stimulus item (the scoreboard's predictor).
pub fn predict(cmd: &PeCmd) -> PeResult {
    match cmd {
        PeCmd::HostReg { data, mask, .. } => PeResult::HostReg(data & mask),
        PeCmd::SpiMaster { mode, tx, rx } => PeResult::SpiFrame {
            mode: *mode,
            mosi: tx.clone(),
            miso: rx.clone(),
        },
        PeCmd::SpiSlave { mode, mosi } => PeResult::SpiFrame {
            mode: *mode,
            mosi: mosi.clone(),
            miso: mosi.clone(),
        },
        PeCmd::UartTx { bytes } => PeResult::Uart(bytes.clone()),
        PeCmd::UartRx { bytes } => PeResult::Uart(bytes.clone()),
        PeCmd::I2c { write_byte, read_byte } => PeResult::I2c {
            addr: 0xA0,
            write: *write_byte,
            master: vec![*read_byte],
            stretched: true,
        },
        PeCmd::BridgeUartSpi { mode, direction, input, reply } => PeResult::Bridge {
            mode: *mode,
            direction: *direction,
            a: vec![*input],
            b: vec![*reply],
        },
        PeCmd::Rate { matched: true } => PeResult::Rate {
            matched: true,
            produced: 45,
            delivered: 44,
            frames: 44,
        },
        PeCmd::Rate { matched: false } => PeResult::Rate {
            matched: false,
            produced: 102,
            delivered: 22,
            frames: 23,
        },
    }
}

impl PeCmd {
    pub fn cov_keys(&self) -> Vec<String> {
        match self {
            PeCmd::HostReg { .. } => vec!["host_reg".into()],
            PeCmd::SpiMaster { mode, .. } => vec![format!("spi_master_mode{mode}")],
            PeCmd::SpiSlave { mode, .. } => vec![format!("spi_slave_mode{mode}")],
            PeCmd::UartTx { .. } => vec!["uart_tx".into()],
            PeCmd::UartRx { .. } => vec!["uart_rx".into()],
            PeCmd::I2c { .. } => vec!["i2c_master".into(), "i2c_stretch".into()],
            PeCmd::BridgeUartSpi { mode, direction, .. } => {
                let dir = if *direction == 0 { "uart_to_spi" } else { "spi_to_uart" };
                vec![format!("bridge_{dir}_mode{mode}")]
            }
            PeCmd::Rate { matched } => {
                vec![if *matched { "rate_matched".into() } else { "rate_unmatched".into() }]
            }
        }
    }
}
