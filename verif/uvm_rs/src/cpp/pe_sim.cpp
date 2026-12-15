// C ABI bridge between the Rust UVM-like layer and the Verilated pe_top.
// The Rust side owns one opaque PeSim handle per test.
#include "Vpe_top.h"
#include "verilated.h"

#include <cstdint>
#include <new>

struct PeSim {
    VerilatedContext* ctx;
    Vpe_top* top;
    uint64_t cycles;
};

extern "C" {

void* pe_sim_new(void) {
    auto* s = new PeSim;
    s->ctx = new VerilatedContext;
    s->ctx->commandArgs(0, static_cast<char**>(nullptr));
    s->top = new Vpe_top(s->ctx, "TOP");
    s->cycles = 0;
    s->top->clk = 0;
    s->top->ena = 1;
    s->top->rst_n = 0;
    s->top->ui_in = 0;
    s->top->uio_in = 0;
    s->top->eval();
    return static_cast<void*>(s);
}

void pe_sim_free(void* p) {
    if (!p) return;
    auto* s = static_cast<PeSim*>(p);
    s->top->final();
    delete s->top;
    delete s->ctx;
    delete s;
}

// One rising edge with inputs set during the low phase.  This matches the
// cocotb harness discipline (drive before the edge, read after it).
void pe_sim_step(void* p, uint8_t ui_in, uint8_t uio_in, uint8_t rst_n) {
    auto* s = static_cast<PeSim*>(p);
    Vpe_top* t = s->top;
    t->clk = 0;
    t->ena = 1;
    t->ui_in = ui_in;
    t->uio_in = uio_in;
    t->rst_n = rst_n;
    t->eval();
    t->clk = 1;
    t->eval();
    s->cycles++;
}

uint8_t pe_sim_uo_out(void* p) {
    return static_cast<PeSim*>(p)->top->uo_out;
}

uint8_t pe_sim_uio_out(void* p) {
    return static_cast<PeSim*>(p)->top->uio_out;
}

uint8_t pe_sim_uio_oe(void* p) {
    return static_cast<PeSim*>(p)->top->uio_oe;
}

uint64_t pe_sim_cycles(void* p) {
    return static_cast<PeSim*>(p)->cycles;
}

}  // extern "C"
