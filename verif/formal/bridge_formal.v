// SPDX-License-Identifier: Apache-2.0
// Formal harness: pe_top bridge destination exclusivity, source/destination
// handshakes, and pin-conflict detection.  Uses formal_engine_stub.v for the
// three engines so all bridge-visible states are explored symbolically.
// debug observation ports (compiled with -DFORMAL) expose the selected
// internal bridge/pin signals without hierarchical references (Yosys does
// not resolve references into child-module internals).
`default_nettype none

module bridge_formal (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [7:0]  ui_in,
    input  wire [7:0]  uio_in,
    input  wire        ena
);

  wire [7:0] uo_out, uio_out, uio_oe;
  wire [3:0] dbg_br_en;
  wire [7:0] dbg_route0, dbg_route1, dbg_route2, dbg_route3;
  wire dbg_rx_pop0, dbg_rx_pop1, dbg_rx_pop2, dbg_htx_pop;
  wire dbg_b_tx_push0, dbg_b_tx_push1, dbg_b_tx_push2, dbg_b_hrx_push;
  wire dbg_h_tx_push0, dbg_h_tx_push1, dbg_h_tx_push2;
  wire [4:0] dbg_rx_count0, dbg_rx_count1, dbg_rx_count2;
  wire [4:0] dbg_tx_count0, dbg_tx_count1, dbg_tx_count2;
  wire [4:0] dbg_htx_count, dbg_hrx_count;
  wire [4:0] dbg_om0_d, dbg_om0_c, dbg_om0_a;
  wire [4:0] dbg_om1_d, dbg_om1_c, dbg_om1_a;
  wire [4:0] dbg_om2_d, dbg_om2_c, dbg_om2_a;
  wire dbg_d_oe0, dbg_d_oe1, dbg_d_oe2;
  wire dbg_c_oe0, dbg_c_oe1, dbg_c_oe2;
  wire dbg_a_oe0, dbg_a_oe1, dbg_a_oe2;
  wire dbg_pin_conflict_next;

  pe_top dut (
      .ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in),
      .uio_out(uio_out), .uio_oe(uio_oe), .ena(ena), .clk(clk),
      .rst_n(rst_n),
      .dbg_br_en(dbg_br_en),
      .dbg_route0(dbg_route0), .dbg_route1(dbg_route1),
      .dbg_route2(dbg_route2), .dbg_route3(dbg_route3),
      .dbg_rx_pop0(dbg_rx_pop0), .dbg_rx_pop1(dbg_rx_pop1),
      .dbg_rx_pop2(dbg_rx_pop2), .dbg_htx_pop(dbg_htx_pop),
      .dbg_b_tx_push0(dbg_b_tx_push0), .dbg_b_tx_push1(dbg_b_tx_push1),
      .dbg_b_tx_push2(dbg_b_tx_push2), .dbg_b_hrx_push(dbg_b_hrx_push),
      .dbg_h_tx_push0(dbg_h_tx_push0), .dbg_h_tx_push1(dbg_h_tx_push1),
      .dbg_h_tx_push2(dbg_h_tx_push2),
      .dbg_rx_count0(dbg_rx_count0), .dbg_rx_count1(dbg_rx_count1),
      .dbg_rx_count2(dbg_rx_count2),
      .dbg_tx_count0(dbg_tx_count0), .dbg_tx_count1(dbg_tx_count1),
      .dbg_tx_count2(dbg_tx_count2),
      .dbg_htx_count(dbg_htx_count), .dbg_hrx_count(dbg_hrx_count),
      .dbg_om0_d(dbg_om0_d), .dbg_om0_c(dbg_om0_c), .dbg_om0_a(dbg_om0_a),
      .dbg_om1_d(dbg_om1_d), .dbg_om1_c(dbg_om1_c), .dbg_om1_a(dbg_om1_a),
      .dbg_om2_d(dbg_om2_d), .dbg_om2_c(dbg_om2_c), .dbg_om2_a(dbg_om2_a),
      .dbg_d_oe0(dbg_d_oe0), .dbg_d_oe1(dbg_d_oe1), .dbg_d_oe2(dbg_d_oe2),
      .dbg_c_oe0(dbg_c_oe0), .dbg_c_oe1(dbg_c_oe1), .dbg_c_oe2(dbg_c_oe2),
      .dbg_a_oe0(dbg_a_oe0), .dbg_a_oe1(dbg_a_oe1), .dbg_a_oe2(dbg_a_oe2),
      .dbg_pin_conflict_next(dbg_pin_conflict_next)
  );

  initial assume (!rst_n);

  wire sp0 = dbg_rx_pop0;
  wire sp1 = dbg_rx_pop1;
  wire sp2 = dbg_rx_pop2;
  wire sp3 = dbg_htx_pop;

  always @(posedge clk) begin
    if (rst_n) begin
      // ---- bridge destination exclusivity: never two pops to one dest ----
      if (sp0 && sp1) assert (dbg_route0[2:0] != dbg_route1[2:0]);
      if (sp0 && sp2) assert (dbg_route0[2:0] != dbg_route2[2:0]);
      if (sp0 && sp3) assert (dbg_route0[2:0] != dbg_route3[2:0]);
      if (sp1 && sp2) assert (dbg_route1[2:0] != dbg_route2[2:0]);
      if (sp1 && sp3) assert (dbg_route1[2:0] != dbg_route3[2:0]);
      if (sp2 && sp3) assert (dbg_route2[2:0] != dbg_route3[2:0]);

      // A source only pops when enabled, valid, and non-empty.
      if (sp0) assert (dbg_br_en[0] && dbg_route0[7] &&
                       (dbg_rx_count0 != 5'd0));
      if (sp1) assert (dbg_br_en[1] && dbg_route1[7] &&
                       (dbg_rx_count1 != 5'd0));
      if (sp2) assert (dbg_br_en[2] && dbg_route2[7] &&
                       (dbg_rx_count2 != 5'd0));
      if (sp3) assert (dbg_br_en[3] && dbg_route3[7] &&
                       (dbg_htx_count != 5'd0));

      // Engine-destination pushes never coincide with a full FIFO or a
      // simultaneous direct host write (which would overwrite silently).
      if (dbg_b_tx_push0) assert ((dbg_tx_count0 != 5'd8) &&
                                  !dbg_h_tx_push0);
      if (dbg_b_tx_push1) assert ((dbg_tx_count1 != 5'd8) &&
                                  !dbg_h_tx_push1);
      if (dbg_b_tx_push2) assert ((dbg_tx_count2 != 5'd8) &&
                                  !dbg_h_tx_push2);
      // Host RX push is only attempted when the host RX FIFO has room.
      if (dbg_b_hrx_push) assert (dbg_hrx_count != 5'd8);

      // Every pop maps to the destination named by its route (and never
      // disappears or pushes elsewhere).
      if (sp0) begin
        case (dbg_route0[2:0])
          3'd0: assert (dbg_b_tx_push0);
          3'd1: assert (dbg_b_tx_push1);
          3'd2: assert (dbg_b_tx_push2);
          default: assert (dbg_b_hrx_push);
        endcase
      end
      if (sp1) begin
        case (dbg_route1[2:0])
          3'd0: assert (dbg_b_tx_push0);
          3'd1: assert (dbg_b_tx_push1);
          3'd2: assert (dbg_b_tx_push2);
          default: assert (dbg_b_hrx_push);
        endcase
      end
      if (sp2) begin
        case (dbg_route2[2:0])
          3'd0: assert (dbg_b_tx_push0);
          3'd1: assert (dbg_b_tx_push1);
          3'd2: assert (dbg_b_tx_push2);
          default: assert (dbg_b_hrx_push);
        endcase
      end
      if (sp3) begin
        case (dbg_route3[2:0])
          3'd0: assert (dbg_b_tx_push0);
          3'd1: assert (dbg_b_tx_push1);
          3'd2: assert (dbg_b_tx_push2);
          default: assert (dbg_b_hrx_push);
        endcase
      end
    end
  end

  // ---- pin resolver: two engines on one output vpin => conflict ----
  genvar vp_i;
  generate
    for (vp_i = 0; vp_i < 19; vp_i = vp_i + 1) begin : g_vp
      localparam [4:0] VP = vp_i[4:0];
      wire e0 = ((dbg_om0_d == VP) && dbg_d_oe0) ||
                ((dbg_om0_c == VP) && dbg_c_oe0) ||
                ((dbg_om0_a == VP) && dbg_a_oe0);
      wire e1 = ((dbg_om1_d == VP) && dbg_d_oe1) ||
                ((dbg_om1_c == VP) && dbg_c_oe1) ||
                ((dbg_om1_a == VP) && dbg_a_oe1);
      wire e2 = ((dbg_om2_d == VP) && dbg_d_oe2) ||
                ((dbg_om2_c == VP) && dbg_c_oe2) ||
                ((dbg_om2_a == VP) && dbg_a_oe2);
      if (vp_i < 5) begin : g_input_pin
        always @(posedge clk) begin
          if (rst_n) begin
            if (e0 || e1 || e2) assert (dbg_pin_conflict_next);
          end
        end
      end else begin : g_output_pin
        always @(posedge clk) begin
          if (rst_n) begin
            if ((e0 && e1) || (e0 && e2) || (e1 && e2))
              assert (dbg_pin_conflict_next);
          end
        end
      end
    end
  endgenerate

endmodule
`default_nettype wire
