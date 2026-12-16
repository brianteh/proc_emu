//! UVM-analog testbench environment built from rustdv: driver + sequencer,
//! command/result monitors, analysis buses, scoreboard, and coverage.
use crate::bfm::PeBfm;
use crate::items::{predict, PeCmd, PeResult};
use rustdv::prelude::*;
use std::collections::HashMap;
use std::rc::Rc;

#[derive(Component, Default)]
pub struct Driver {
    #[port(seq_item)]
    seq_item_port: SeqItemPort<PeCmd, PeResult>,
}

impl Component for Driver {
    async fn run(&mut self, ctx: &mut RustdvCtx) -> Result<(), TestError> {
        let bfm: Rc<PeBfm> = ConfigDb::get(Some(ctx), "", "BFM")?;
        loop {
            let item = self.seq_item_port.get_next_item().await;
            let cmd = item.payload().clone();
            let result = bfm.run(&cmd).await?;
            bfm.cmd_q.put(cmd).await;
            bfm.result_q.put(result).await;
            self.seq_item_port.item_done(None);
        }
    }
}

#[derive(Component, Default)]
pub struct CmdMonitor {
    #[port(publish)]
    ap: PublishPort<PeCmd>,
}

impl Component for CmdMonitor {
    async fn run(&mut self, ctx: &mut RustdvCtx) -> Result<(), TestError> {
        let bfm: Rc<PeBfm> = ConfigDb::get(Some(ctx), "", "BFM")?;
        loop {
            let cmd = bfm.cmd_q.get().await;
            ctx.info(&format!("cmd_monitor: {cmd:?}"));
            self.ap.write(&cmd);
        }
    }
}

#[derive(Component, Default)]
pub struct ResultMonitor {
    #[port(publish)]
    ap: PublishPort<PeResult>,
}

impl Component for ResultMonitor {
    async fn run(&mut self, ctx: &mut RustdvCtx) -> Result<(), TestError> {
        let bfm: Rc<PeBfm> = ConfigDb::get(Some(ctx), "", "BFM")?;
        loop {
            let res = bfm.result_q.get().await;
            ctx.info(&format!("result_monitor: {res:?}"));
            self.ap.write(&res);
        }
    }
}

#[derive(Default)]
struct CmdLog {
    cmds: Vec<PeCmd>,
}

impl Subscriber<PeCmd> for CmdLog {
    fn write(&mut self, cmd: &PeCmd) {
        self.cmds.push(cmd.clone());
    }
}

#[derive(Default)]
struct ResultLog {
    results: Vec<PeResult>,
}

impl Subscriber<PeResult> for ResultLog {
    fn write(&mut self, res: &PeResult) {
        self.results.push(res.clone());
    }
}

#[derive(Component, Default)]
pub struct Scoreboard {
    #[port(subscribe)]
    cmd_in: SubscribePort<PeCmd>,
    #[port(subscribe)]
    result_in: SubscribePort<PeResult>,
    cmd_log: RustdvShared<CmdLog>,
    result_log: RustdvShared<ResultLog>,
    compared: usize,
    mismatches: usize,
}

impl Component for Scoreboard {
    fn build(&mut self, _ctx: &mut RustdvCtx) {
        self.cmd_in.subscribe(self.cmd_log.clone());
        self.result_in.subscribe(self.result_log.clone());
    }

    fn check(&mut self, ctx: &mut RustdvCtx, errors: &mut CheckSink) {
        let cmd_log = self.cmd_log.get();
        let result_log = self.result_log.get();
        for (cmd, actual) in cmd_log.cmds.iter().zip(result_log.results.iter()) {
            let expected = predict(cmd);
            self.compared += 1;
            if expected != *actual {
                self.mismatches += 1;
                ctx.info(&format!("scoreboard: in={cmd:?} out={actual:?} expected={expected:?} check=FAIL"));
                errors.error(format!("scoreboard mismatch: {cmd:?} -> got {actual:?}, expected {expected:?}"));
            } else {
                ctx.info(&format!("scoreboard: in={cmd:?} out={actual:?} expected={expected:?} check=PASS"));
            }
        }
        if cmd_log.cmds.len() != result_log.results.len() {
            errors.error(format!(
                "scoreboard: saw {} commands and {} results",
                cmd_log.cmds.len(),
                result_log.results.len()
            ));
        }
        if self.compared == 0 {
            errors.error("scoreboard: nothing was compared".to_string());
        }
    }

    fn report(&mut self, ctx: &mut RustdvCtx) {
        ctx.info(&format!("scoreboard: {} compared, {} mismatches", self.compared, self.mismatches));
    }
}

#[derive(Default)]
struct CovCollector {
    seen: HashMap<String, usize>,
}

impl Subscriber<PeCmd> for CovCollector {
    fn write(&mut self, cmd: &PeCmd) {
        for key in cmd.cov_keys() {
            *self.seen.entry(key).or_insert(0) += 1;
        }
    }
}

#[derive(Component, Default)]
pub struct Coverage {
    #[port(subscribe)]
    cmd_in: SubscribePort<PeCmd>,
    collector: RustdvShared<CovCollector>,
    required: Vec<String>,
}

impl Component for Coverage {
    fn build(&mut self, ctx: &mut RustdvCtx) {
        self.cmd_in.subscribe(self.collector.clone());
        self.required = ConfigDb::get(Some(ctx), "", "REQ_COV").unwrap_or_default();
    }

    fn check(&mut self, _ctx: &mut RustdvCtx, errors: &mut CheckSink) {
        let seen = &self.collector.get().seen;
        for key in &self.required {
            if !seen.contains_key(key) {
                errors.error(format!("coverage: required bin '{key}' was never exercised"));
            }
        }
    }

    fn report(&mut self, ctx: &mut RustdvCtx) {
        let seen = &self.collector.get().seen;
        let mut parts: Vec<String> = seen.iter().map(|(k, v)| format!("{k}={v}")).collect();
        parts.sort();
        ctx.info(&format!("coverage: {}", parts.join(" ")));
    }
}

#[derive(Component, Default)]
pub struct PeEnv {
    #[component]
    seqr: Sequencer<PeCmd, PeResult>,
    #[component]
    driver: RustdvComp,
    #[component]
    cmd_mon: RustdvComp,
    #[component]
    result_mon: RustdvComp,
    #[component]
    scoreboard: RustdvComp,
    #[component]
    coverage: RustdvComp,
    #[component]
    cmd_bus: AnalysisBus<PeCmd>,
    #[component]
    result_bus: AnalysisBus<PeResult>,
}

impl Component for PeEnv {
    fn build(&mut self, _ctx: &mut RustdvCtx) {
        self.seqr = Sequencer::new();
        ConfigDb::set(None, "*", "SEQR", self.seqr.handle());
        self.driver = Driver::create_comp();
        self.cmd_mon = CmdMonitor::create_comp();
        self.result_mon = ResultMonitor::create_comp();
        self.scoreboard = Scoreboard::create_comp();
        self.coverage = Coverage::create_comp();
        self.cmd_bus = AnalysisBus::new();
        self.result_bus = AnalysisBus::new();
    }

    fn connect(&mut self, _ctx: &mut RustdvCtx) {
        self.seqr.seq_item_export().connect(&self.driver, Driver::SEQ_ITEM_PORT);
        self.cmd_bus.pub_export().connect(&self.cmd_mon, CmdMonitor::AP);
        self.cmd_bus.sub_export().connect(&self.scoreboard, Scoreboard::CMD_IN);
        self.cmd_bus.sub_export().connect(&self.coverage, Coverage::CMD_IN);
        self.result_bus.pub_export().connect(&self.result_mon, ResultMonitor::AP);
        self.result_bus.sub_export().connect(&self.scoreboard, Scoreboard::RESULT_IN);
    }
}
