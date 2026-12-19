// SPDX-License-Identifier: Apache-2.0
// Lightweight pe_engine stub for the pe_top bridge/pin formal harness.
// Every engine output is a free symbolic value each cycle, so the proof
// covers every possible FIFO occupancy, head byte, route table and drive
// state the three engines could present to the bridge and pin resolver.
`default_nettype none

module pe_engine #(
    parameter PROG_DEPTH = 256,
    parameter FIFO_DEPTH = 16,
    parameter AW         = 8,
    parameter CAPTURE    = 0
) (
    input  wire           clk,
    input  wire           rst_n,
    input  wire           prog_wr,
    input  wire [AW-1:0]  prog_waddr,
    input  wire [31:0]    prog_wdata,
    input  wire           cfg_wr,
    input  wire [3:0]     cfg_waddr,
    input  wire [31:0]    cfg_wdata,
    input  wire [18:0]    vpin_in,
    input  wire [18:0]    vpin_rise,
    input  wire [18:0]    vpin_fall,
    input  wire           cap_arm,
    input  wire           cap_clear,
    input  wire           cap_stop,
    input  wire [15:0]    cap_levels,
    input  wire           cap_edge,
    input  wire           cap_rd,
    output wire [31:0]    cap_rdata,
    output wire [8:0]     cap_count,
    output wire           cap_full,
    output wire           cap_overrun,
    output wire           cap_armed,
    input  wire           tx_push,
    input  wire [7:0]     tx_byte,
    output wire [4:0]     tx_count,
    output wire           tx_full,
    input  wire           rx_pop,
    output wire [4:0]     rx_count,
    output wire           rx_full,
    output wire [7:0]     rx_head,
    output wire           drv_data_lvl,
    output wire           drv_data_oe,
    output wire           drv_clk_lvl,
    output wire           drv_clk_oe,
    output wire           drv_aux_lvl,
    output wire           drv_aux_oe,
    output wire           running,
    output wire           sticky_timeout,
    output wire           sticky_rxovr,
    output wire           sticky_config,
    output wire           sticky_stuff,
    output wire           sticky_crcerr,
    output wire           irq
);

  (* anyseq *) wire [31:0] f_cap_rdata;
  (* anyseq *) wire [8:0]  f_cap_count;
  (* anyseq *) wire        f_cap_full, f_cap_overrun, f_cap_armed;
  (* anyseq *) wire [4:0]  f_tx_count, f_rx_count;
  (* anyseq *) wire        f_tx_full, f_rx_full;
  (* anyseq *) wire [7:0]  f_rx_head;
  (* anyseq *) wire        f_dl, f_doe, f_cl, f_coe, f_al, f_aoe;
  (* anyseq *) wire        f_run, f_sto, f_sro, f_scf, f_sst, f_sce, f_irq;

  assign cap_rdata     = f_cap_rdata;
  assign cap_count     = f_cap_count;
  assign cap_full      = f_cap_full;
  assign cap_overrun   = f_cap_overrun;
  assign cap_armed     = f_cap_armed;
  assign tx_count      = f_tx_count;
  assign tx_full       = f_tx_full;
  assign rx_count      = f_rx_count;
  assign rx_full       = f_rx_full;
  assign rx_head       = f_rx_head;
  assign drv_data_lvl  = f_dl;
  assign drv_data_oe   = f_doe;
  assign drv_clk_lvl   = f_cl;
  assign drv_clk_oe    = f_coe;
  assign drv_aux_lvl   = f_al;
  assign drv_aux_oe    = f_aoe;
  assign running       = f_run;
  assign sticky_timeout= f_sto;
  assign sticky_rxovr  = f_sro;
  assign sticky_config = f_scf;
  assign sticky_stuff  = f_sst;
  assign sticky_crcerr = f_sce;
  assign irq           = f_irq;

endmodule
`default_nettype wire
