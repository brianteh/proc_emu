use marlin::verilator::{AsDynamicVerilatedModel, VerilatorRuntime, VerilatorRuntimeOptions};
use pe_marlin_stress::PeTop;
use std::path::PathBuf;

#[test]
fn host_id_smoke() -> Result<(), Box<dyn std::error::Error>> {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repo = manifest.join("..").join("..").canonicalize()?;
    let src_dir = repo.join("src");
    let sources = vec![
        src_dir.join("pe_top.v"),
        src_dir.join("pe_engine.v"),
        src_dir.join("pe_sync.v"),
        src_dir.join("spi_slave.v"),
        manifest.join("src").join("pe_sram_256x32_marin.v"),
    ];
    let includes: Vec<PathBuf> = Vec::new();
    let artifact = manifest.join("target").join("marlin_artifacts");
    let runtime = VerilatorRuntime::new(
        &artifact,
        &sources.iter().map(|p| p.as_path()).collect::<Vec<_>>(),
        &includes.iter().map(|p| p.as_path()).collect::<Vec<_>>(),
        [],
        VerilatorRuntimeOptions { force_verilator_rebuild: true, ..Default::default() },
    )?;
    let mut top = runtime.create_model_simple::<PeTop>()?;
    top.clk = 0;
    top.rst_n = 0;
    top.ena = 1;
    top.ui_in = 0;
    top.uio_in = 0;
    top.eval();
    println!("smoke ok");
    Ok(())
}
