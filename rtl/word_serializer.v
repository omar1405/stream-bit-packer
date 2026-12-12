// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// word_serializer
//   FIFO of word groups with a one-word-per-clock AXI4-Stream output.
//
//   The packer can finish up to K words in one clock. Each such group (1..K
//   words, word 0 first) is written here in one clock and read out one word per
//   clock, with no idle cycle between words or between groups.
//
//   Parameters
//     W   word width.
//     K   largest number of words in a group, 1 or more.
//     AW  address width of the group FIFO, depth = 2^AW groups.
//
//   s_last marks the group that ends a packet; m_tlast is then set on its last
//   word and m_tvbits carries s_vbits. On all other words m_tvbits = W.
//   level is the number of groups waiting in the FIFO RAM.
//
//   Author : Omar Elsayed, 2026.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module word_serializer #(
    parameter integer W  = 32,
    parameter integer K  = 2,
    parameter integer AW = 4
) (
    input  wire                     clk,
    input  wire                     rst,
    // group in
    input  wire [K*W-1:0]           s_words,    // word j at [j*W +: W]
    input  wire [$clog2(K+1)-1:0]   s_nwords,   // 1..K
    input  wire                     s_last,
    input  wire [$clog2(W):0]       s_vbits,    // valid bits of the last word when s_last
    input  wire                     s_valid,
    output wire                     s_ready,
    output wire [AW:0]              level,
    // words out
    output wire [W-1:0]             m_tdata,
    output reg                      m_tvalid,
    input  wire                     m_tready,
    output reg                      m_tlast,
    output reg  [$clog2(W):0]       m_tvbits
);
    localparam integer CW = $clog2(K + 1);
    localparam integer VW = $clog2(W) + 1;
    localparam integer DW = K * W + CW + 1 + VW;
    localparam [CW-1:0] ONE = 1;
    localparam [CW:0]   TWO = 2;   // one bit wider: CW is 1 when K = 1
    localparam [VW-1:0] FULL = W[VW-1:0];

    wire [DW-1:0] f_data;
    wire          f_valid;
    wire          f_ready;

    sync_fifo #(.DW(DW), .AW(AW)) u_fifo (
        .clk(clk), .rst(rst),
        .s_data({s_vbits, s_last, s_nwords, s_words}),
        .s_valid(s_valid), .s_ready(s_ready),
        .m_data(f_data), .m_valid(f_valid), .m_ready(f_ready),
        .level(level)
    );

    wire [K*W-1:0] f_words = f_data[K*W-1:0];
    wire [CW-1:0]  f_n     = f_data[K*W +: CW];
    wire           f_last  = f_data[K*W+CW];
    wire [VW-1:0]  f_vbits = f_data[K*W+CW+1 +: VW];

    // Current group. Its low word is the output register.
    reg [K*W-1:0] cur;
    reg [CW-1:0]  cur_n;       // words left, including the one on the output
    reg           cur_last;
    reg [VW-1:0]  cur_vbits;

    wire take = m_tvalid && m_tready;
    wire done = take && (cur_n == ONE);
    assign f_ready = !m_tvalid || done;
    wire load = f_valid && f_ready;

    assign m_tdata = cur[W-1:0];

    always @(posedge clk) begin
        if (load) begin
            cur       <= f_words;
            cur_n     <= f_n;
            cur_last  <= f_last;
            cur_vbits <= f_vbits;
            m_tlast   <= f_last && (f_n == ONE);
            m_tvbits  <= (f_last && (f_n == ONE)) ? f_vbits : FULL;
        end else if (take) begin
            cur       <= cur >> W;
            cur_n     <= cur_n - 1'b1;
            m_tlast   <= cur_last && ({1'b0, cur_n} == TWO);
            m_tvbits  <= (cur_last && ({1'b0, cur_n} == TWO)) ? cur_vbits : FULL;
        end
    end

    always @(posedge clk) begin
        if (rst)       m_tvalid <= 1'b0;
        else if (load) m_tvalid <= 1'b1;
        else if (done) m_tvalid <= 1'b0;
    end
endmodule

`default_nettype wire
