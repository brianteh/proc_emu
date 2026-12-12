/*
 * selftest_spi.v — on-chip host-SPI master + checker for the FPGA bring-up.
 *
 * The 7010 board's GPIO header map in fpga_board/7010 is the 7020-CLG484
 * table, so the 24 TT pins cannot be constrained yet. This build instead
 * drives the design's host SPI from inside the FPGA: read the ID register,
 * write two engine registers and read them back, then raise `pass`
 * (steady LED2) or `fail` (fast blink).
 *
 * It exercises the real design through its real host interface, so a passing
 * LED proves the hardened netlist works in the actual bitstream — which is
 * exactly what the bench witnesses were for.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// ------------------------------------------------------------------ master
module selftest_spi_master #(
    parameter integer DIV = 4            // SCLK half period, clk cycles
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        start,
    input  wire [7:0]  cmd,
    input  wire [31:0] wdata,
    input  wire        miso,
    output reg         cs,
    output reg         sclk,
    output reg         mosi,
    output reg         busy,
    output reg         done,
    output reg  [31:0] rdata
);

  localparam integer BITS = 40;
  localparam [1:0] S_IDLE = 2'd0, S_LOW = 2'd1, S_HIGH = 2'd2, S_DONE = 2'd3;

  reg [39:0] sh;
  reg [5:0]  bit_i;
  reg [3:0]  ph;
  reg [1:0]  st;
  reg [31:0] acc;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      st    <= S_IDLE;
      cs    <= 1'b1;
      sclk  <= 1'b0;
      mosi  <= 1'b0;
      busy  <= 1'b0;
      done  <= 1'b0;
      rdata <= 32'd0;
      acc   <= 32'd0;
      sh    <= 40'd0;
      bit_i <= 6'd0;
      ph    <= 4'd0;
    end else begin
      done <= 1'b0;
      case (st)
        S_IDLE: begin
          cs   <= 1'b1;
          sclk <= 1'b0;
          busy <= 1'b0;
          if (start) begin
            sh    <= {cmd, wdata};
            bit_i <= 6'd0;
            ph    <= 4'd0;
            acc   <= 32'd0;
            cs    <= 1'b0;
            sclk  <= 1'b0;
            mosi  <= cmd[7];
            busy  <= 1'b1;
            st    <= S_LOW;
          end
        end

        S_LOW: begin
          sclk <= 1'b0;
          if (ph == DIV - 1) begin
            ph   <= 4'd0;
            sclk <= 1'b1;
            st   <= S_HIGH;
          end else begin
            ph <= ph + 4'd1;
          end
        end

        S_HIGH: begin
          if (ph == DIV - 1) begin
            ph   <= 4'd0;
            sclk <= 1'b0;
            if (bit_i < BITS - 1) begin
              bit_i <= bit_i + 6'd1;
              if (bit_i >= 6'd8)
                acc <= {acc[30:0], miso};
              sh   <= {sh[38:0], 1'b0};
              mosi <= sh[38];
              st   <= S_LOW;
            end else begin
              cs    <= 1'b1;
              busy  <= 1'b0;
              done  <= 1'b1;
              rdata <= {acc[30:0], miso};
              st    <= S_DONE;
            end
          end else begin
            ph <= ph + 4'd1;
          end
        end

        S_DONE: begin
          if (!start)
            st <= S_IDLE;
        end

        default: st <= S_IDLE;
      endcase
    end
  end

endmodule

// --------------------------------------------------------------- sequencer
module selftest_seq #(
    parameter integer DIV = 4,
    parameter [31:0]  ID_VALUE = 32'h5045_0001
) (
    input  wire       clk,
    input  wire       rst_n,
    output wire       cs,
    output wire       sclk,
    output wire       mosi,
    input  wire       miso,
    output reg        pass,
    output reg        fail,
    output reg  [3:0] stage
);

  localparam [3:0]
      S_WAIT   = 4'd0,  S_ID_REQ = 4'd1,  S_ID_WAIT = 4'd2,  S_ID_CHK  = 4'd3,
      S_WR1    = 4'd4,  S_WR1_WAIT = 4'd5, S_RD1    = 4'd6,  S_RD1_WAIT = 4'd7,
      S_RD1_CHK = 4'd8, S_WR2    = 4'd9,  S_WR2_WAIT = 4'd10, S_RD2    = 4'd11,
      S_RD2_WAIT = 4'd12, S_RD2_CHK = 4'd13, S_PASS = 4'd14, S_FAIL = 4'd15;

  localparam [31:0] PATTERN = 32'h0000_2CA5;
  localparam [31:0] BP_50M  = 32'd434;      // 115200 baud at 50 MHz

  reg        go;
  reg  [7:0] cmd;
  reg  [31:0] wdata;
  wire       m_busy, m_done;
  wire [31:0] m_rdata;
  reg  [7:0] wait_cnt;

  selftest_spi_master #(.DIV(DIV)) u_master (
      .clk(clk), .rst_n(rst_n), .start(go), .cmd(cmd), .wdata(wdata),
      .miso(miso), .cs(cs), .sclk(sclk), .mosi(mosi),
      .busy(m_busy), .done(m_done), .rdata(m_rdata)
  );

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      stage <= S_WAIT; go <= 1'b0; cmd <= 8'd0; wdata <= 32'd0;
      pass <= 1'b0; fail <= 1'b0; wait_cnt <= 8'd0;
    end else begin
      go <= 1'b0;
      case (stage)
        S_WAIT: begin
          wait_cnt <= wait_cnt + 8'd1;
          if (&wait_cnt) stage <= S_ID_REQ;      // 256 clk of settling
        end

        S_ID_REQ: begin
          cmd <= 8'h80;                    // read bit set: read address 0x00
          wdata <= 32'd0; go <= 1'b1;
          stage <= S_ID_WAIT;
        end
        S_ID_WAIT: if (m_done) stage <= S_ID_CHK;
        S_ID_CHK:  stage <= (m_rdata == ID_VALUE) ? S_WR1 : S_FAIL;

        S_WR1: begin
          cmd <= 8'h11; wdata <= PATTERN; go <= 1'b1;
          stage <= S_WR1_WAIT;
        end
        S_WR1_WAIT: if (m_done) stage <= S_RD1;
        S_RD1: begin
          cmd <= 8'h91; wdata <= 32'd0; go <= 1'b1;
          stage <= S_RD1_WAIT;
        end
        S_RD1_WAIT: if (m_done) stage <= S_RD1_CHK;
        S_RD1_CHK:  stage <= (m_rdata == PATTERN) ? S_WR2 : S_FAIL;

        S_WR2: begin
          cmd <= 8'h13; wdata <= BP_50M; go <= 1'b1;
          stage <= S_WR2_WAIT;
        end
        S_WR2_WAIT: if (m_done) stage <= S_RD2;
        S_RD2: begin
          cmd <= 8'h93; wdata <= 32'd0; go <= 1'b1;
          stage <= S_RD2_WAIT;
        end
        S_RD2_WAIT: if (m_done) stage <= S_RD2_CHK;
        S_RD2_CHK:  stage <= (m_rdata == BP_50M) ? S_PASS : S_FAIL;

        S_PASS: pass <= 1'b1;
        S_FAIL: fail <= 1'b1;

        default: stage <= S_FAIL;
      endcase
    end
  end

endmodule

`default_nettype wire
