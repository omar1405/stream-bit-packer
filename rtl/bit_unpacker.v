// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// bit_unpacker
//   Consumer-driven bit unpacker for codes whose length depends on the data.
//   W-bit words come in; the block shows the next PEEK bits of the stream, and
//   the consumer answers in the same clock with the number of bits it used.
//
//   Peek / consume handshake
//     peek_valid   the window is usable.
//     peek_data    next PEEK bits. MSB_FIRST = 1: the next bit is
//                  peek_data[PEEK-1]. MSB_FIRST = 0: the next bit is
//                  peek_data[0]. Bits past the end of the packet are zero.
//     peek_avail   valid bits in the window = min(bits left in the packet, PEEK).
//     peek_last    the window holds the end of the packet (bits left <= PEEK).
//     consume_en   with peek_valid: the consumer takes consume_len bits
//                  (0..peek_avail). The window moves at the next clock edge.
//   A packet ends on the transfer that has peek_last set and takes all
//   peek_avail bits. A packet without bits ends on one transfer of 0 bits.
//
//   The window is only shown when the block knows what follows it: either
//   more than PEEK bits are buffered, or the last word of the packet is in.
//   This makes peek_avail and peek_last a function of the stream alone, not of
//   the arrival time of the words.
//
//   Input words: s_tlast marks the last word of a packet and s_tvbits gives its
//   number of valid bits (0..W); bits above that are ignored. s_tvbits is not
//   used on other words.
//
//   Bit buffer: win holds cnt bits, next bit at win[0] (the block works
//   LSB-first inside; MSB-first only reverses wires). A word is added at bit
//   cnt whenever cnt <= 2*PEEK, a decision that uses registers only, and the
//   sum is then shifted right by consume_len. So the only logic between
//   consume_len and the window register is one barrel shifter, and the count
//   loop is one subtractor.
//
//   Parameters
//     W          input word width. Power of two, 2 or more.
//     PEEK       window width and largest consume_len, 1 or more.
//     MSB_FIRST  bit order.
//
//   Throughput: up to PEEK bits per clock when W >= PEEK, otherwise limited by
//   the input to W bits per clock. One idle clock between packets.
//
//   Author : Omar Elsayed, 2026.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module bit_unpacker #(
    parameter integer W         = 32,
    parameter integer PEEK      = 16,
    parameter integer MSB_FIRST = 1
) (
    input  wire                        clk,
    input  wire                        rst,
    // words in
    input  wire [W-1:0]                s_tdata,
    input  wire                        s_tvalid,
    output wire                        s_tready,
    input  wire                        s_tlast,
    input  wire [$clog2(W):0]          s_tvbits,
    // peek / consume
    output wire [PEEK-1:0]             peek_data,
    output reg                         peek_valid,
    output reg  [$clog2(PEEK+1)-1:0]   peek_avail,
    output reg                         peek_last,
    input  wire [$clog2(PEEK+1)-1:0]   consume_len,
    input  wire                        consume_en
);
    localparam integer LGW = $clog2(W);
    localparam integer VW  = LGW + 1;
    localparam integer PW  = $clog2(PEEK + 1);
    localparam integer B   = W + 2 * PEEK;           // buffer bits
    localparam integer BW  = $clog2(B + 1);
    localparam integer PEEK2 = 2 * PEEK;
    localparam [BW-1:0] PEEK_C  = PEEK[BW-1:0];
    localparam [BW-1:0] PEEK2_C = PEEK2[BW-1:0];
    localparam [VW-1:0] FULL    = W[VW-1:0];

    // ------------------------------------------------------------------------
    // Input: reorder to LSB-first, clear the bits above the valid count of the
    // last word, then a small FIFO so that s_tready is a register.
    // ------------------------------------------------------------------------
    wire [W-1:0]  s_lsb;
    genvar gb;
    generate
        for (gb = 0; gb < W; gb = gb + 1) begin : g_in
            assign s_lsb[gb] = (MSB_FIRST != 0) ? s_tdata[W-1-gb] : s_tdata[gb];
        end
    endgenerate
    wire [VW-1:0] s_nb   = s_tlast ? s_tvbits : FULL;
    wire [W-1:0]  s_mask = ~({W{1'b1}} << s_nb);

    wire [W-1:0]  f_word;
    wire [VW-1:0] f_nb;
    wire          f_last;
    wire          f_valid;
    wire          take;
    /* verilator lint_off PINCONNECTEMPTY */
    sync_fifo #(.DW(W + VW + 1), .AW(2)) u_in (
        .clk(clk), .rst(rst),
        .s_data({s_tlast, s_nb, s_lsb & s_mask}), .s_valid(s_tvalid), .s_ready(s_tready),
        .m_data({f_last, f_nb, f_word}), .m_valid(f_valid), .m_ready(take),
        .level()
    );
    /* verilator lint_on PINCONNECTEMPTY */

    // ------------------------------------------------------------------------
    // Bit buffer
    // ------------------------------------------------------------------------
    reg  [B-1:0]  win;      // bits [cnt-1:0] valid, the rest zero
    reg  [BW-1:0] cnt;
    reg           eos;      // the last word of the current packet is in win

    assign take = f_valid && !eos && (cnt <= PEEK2_C);

    wire          xfer  = peek_valid && consume_en;
    wire [PW-1:0] c     = xfer ? consume_len : {PW{1'b0}};
    wire          close = xfer && peek_last && (consume_len == peek_avail);

    // refill at bit cnt (registers only), then drop the consumed bits
    wire [B-1:0]  ins   = take ? ({{(B-W){1'b0}}, f_word} << cnt) : {B{1'b0}};
    wire [B-1:0]  full  = win | ins;

    wire [BW-1:0] cnt_p = cnt + (take ? {{(BW-VW){1'b0}}, f_nb} : {BW{1'b0}});
    wire [BW-1:0] cnt_n = cnt_p - {{(BW-PW){1'b0}}, c};
    wire          eos_n = (eos && !close) || (take && f_last);
    wire          more  = (cnt_n > PEEK_C);          // bits beyond the window

    always @(posedge clk) begin
        if (rst) begin
            win        <= {B{1'b0}};
            cnt        <= {BW{1'b0}};
            eos        <= 1'b0;
            peek_valid <= 1'b0;
            peek_avail <= {PW{1'b0}};
            peek_last  <= 1'b0;
        end else begin
            win        <= full >> c;
            cnt        <= cnt_n;
            eos        <= eos_n;
            peek_valid <= more || eos_n;
            peek_avail <= more ? PEEK_C[PW-1:0] : cnt_n[PW-1:0];
            peek_last  <= eos_n && !more;
        end
    end

    generate
        for (gb = 0; gb < PEEK; gb = gb + 1) begin : g_out
            assign peek_data[gb] = (MSB_FIRST != 0) ? win[PEEK-1-gb] : win[gb];
        end
    endgenerate

    // synthesis translate_off
    initial begin
        if (W != (1 << LGW) || W < 2) begin
            $display("ERROR: bit_unpacker W=%0d must be a power of two, 2 or more", W);
            $finish;
        end
    end
    always @(posedge clk) begin
        if (!rst && xfer && (consume_len > peek_avail))
            $display("ERROR: bit_unpacker consume_len %0d > peek_avail %0d at %0t",
                     consume_len, peek_avail, $time);
    end
    // synthesis translate_on
endmodule

`default_nettype wire
