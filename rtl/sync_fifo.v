// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// sync_fifo
//   Small single-clock FIFO with registered outputs on both sides.
//
//   * 2^AW entries in an inferred RAM (LUT RAM at the depths used here), plus
//     one output register, so m_data comes straight from flip-flops.
//   * s_ready and m_valid are registers. One word per clock in and out.
//   * level is the number of entries in the RAM (0..2^AW). The parent blocks
//     use it for an almost-full threshold.
//
//   Parameters
//     DW  data width.
//     AW  address width, depth = 2^AW, 1 or more.
//
//   Latency: a word written into an empty FIFO is on m_data 2 clocks later.
//
//   Author : Omar Elsayed, 2026.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module sync_fifo #(
    parameter integer DW = 8,
    parameter integer AW = 4
) (
    input  wire            clk,
    input  wire            rst,
    input  wire [DW-1:0]   s_data,
    input  wire            s_valid,
    output reg             s_ready,
    output reg  [DW-1:0]   m_data,
    output reg             m_valid,
    input  wire            m_ready,
    output reg  [AW:0]     level
);
    localparam [AW:0] DEPTH = {1'b1, {AW{1'b0}}};

    reg [DW-1:0] mem [0:(1<<AW)-1];
    reg [AW-1:0] wp;
    reg [AW-1:0] rp;

    wire        wr      = s_valid && s_ready;
    wire        rd      = (level != {(AW+1){1'b0}}) && (!m_valid || m_ready);
    wire [AW:0] level_n = level + {{AW{1'b0}}, wr} - {{AW{1'b0}}, rd};

    // RAM: write port and registered read (no reset on the data path)
    always @(posedge clk) begin
        if (wr) mem[wp] <= s_data;
        if (rd) m_data <= mem[rp];
    end

    always @(posedge clk) begin
        if (rst) begin
            wp      <= {AW{1'b0}};
            rp      <= {AW{1'b0}};
            level   <= {(AW+1){1'b0}};
            s_ready <= 1'b0;
            m_valid <= 1'b0;
        end else begin
            if (wr) wp <= wp + 1'b1;
            if (rd) rp <= rp + 1'b1;
            level   <= level_n;
            s_ready <= (level_n != DEPTH);
            if (rd)           m_valid <= 1'b1;
            else if (m_ready) m_valid <= 1'b0;
        end
    end
endmodule

`default_nettype wire
