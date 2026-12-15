// Build the Verilated pe_top model and the small C ABI bridge used by the
// Rust UVM-like layer.  Runs in the WSL/Linux environment where Verilator,
// g++ and make are on PATH (tools/verify/run_rust_uvm.sh sets this up).
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

fn run(cmd: &mut Command, what: &str) {
    let status = cmd.status().unwrap_or_else(|e| {
        panic!("failed to launch {what}: {e}");
    });
    if !status.success() {
        panic!("{what} failed with status {status}");
    }
}

fn main() {
    let manifest = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    let root = manifest.join("..").join("..").canonicalize().unwrap();
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());
    let gen = out.join("verilated");
    let _ = fs::remove_dir_all(&gen);
    fs::create_dir_all(&gen).unwrap();

    let srcs = [
        "src/pe_engine.v",
        "src/pe_sram_64x32.v",
        "src/pe_sync.v",
        "src/spi_slave.v",
        "src/pe_top.v",
    ];
    for s in srcs {
        println!("cargo:rerun-if-changed={}", root.join(s).display());
    }
    println!(
        "cargo:rerun-if-changed={}",
        manifest.join("src/cpp/pe_sim.cpp").display()
    );

    let verilator = env::var("VERILATOR").unwrap_or_else(|_| "verilator".to_string());
    let mut v = Command::new(&verilator);
    v.current_dir(&root)
        .arg("--cc")
        .arg("-Wno-fatal")
        .arg("-Wno-TIMESCALEMOD")
        .arg("-Wno-DECLFILENAME")
        .arg("-DPE_SRAM_BEHAV")
        .arg("--top-module")
        .arg("pe_top")
        .arg("-Mdir")
        .arg(&gen);
    for s in srcs {
        v.arg(s);
    }
    run(&mut v, "verilator --cc pe_top");

    let jobs = env::var("NUM_JOBS").unwrap_or_else(|_| "4".to_string());
    let mut mk = Command::new("make");
    mk.current_dir(&gen)
        .arg("-f")
        .arg("Vpe_top.mk")
        .arg(format!("-j{jobs}"))
        .arg("libverilated.a")
        .arg("libVpe_top.a");
    run(&mut mk, "make Verilator runtime/model archives");

    // Find the Verilator include directory from the generated makefile.
    let mk_text = fs::read_to_string(gen.join("Vpe_top.mk")).unwrap();
    let vroot = mk_text
        .lines()
        .find_map(|l| l.strip_prefix("VERILATOR_ROOT ="))
        .map(|s| s.trim().to_string())
        .expect("VERILATOR_ROOT missing from Vpe_top.mk");
    let inc = Path::new(&vroot).join("include");
    let wrapper = manifest.join("src").join("cpp").join("pe_sim.cpp");
    let obj = out.join("pe_sim.o");
    let mut cc = Command::new("g++");
    cc.arg("-O2")
        .arg("-std=c++17")
        .arg("-fPIC")
        .arg("-c")
        .arg(format!("-I{}", gen.display()))
        .arg(format!("-I{}", inc.display()))
        .arg(&wrapper)
        .arg("-o")
        .arg(&obj);
    run(&mut cc, "compile pe_sim.cpp");
    let mut ar = Command::new("ar");
    ar.arg("rcs")
        .arg(out.join("libpe_sim.a"))
        .arg(&obj);
    run(&mut ar, "archive libpe_sim.a");

    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rustc-link-search=native={}", gen.display());
    println!("cargo:rustc-link-lib=static=pe_sim");
    println!("cargo:rustc-link-lib=static=Vpe_top");
    println!("cargo:rustc-link-lib=static=verilated");
    println!("cargo:rustc-link-lib=dylib=stdc++");
    println!("cargo:rustc-link-lib=dylib=m");
    println!("cargo:rustc-link-lib=dylib=pthread");
}
