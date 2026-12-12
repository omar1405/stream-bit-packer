// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// barrel_merge
//   Shift N fields of L bits to their bit positions and OR them into one
//   N*L-bit vector. Field i moves left by sh[i]. Bits of a field above its
//   length must already be zero, so that the OR cannot disturb a neighbour.
//
//   The shift is split in two so that neither half is deep:
//     stage A (fine)    left shift by the low F bits of sh[i], F = ceil(log2(L)),
//                       so a field then covers at most two blocks of 2^F bits;
//     stage B (coarse)  each output block ORs, over all fields, the one or two
//                       field blocks whose block index (the high bits of sh[i])
//                       selects it. This is an AND-OR plane with a decoded
//                       select, not a second multiplexer tree.
//
//   Parameters
//     N     number of fields, 1 or more.
//     L     field width in bits, 1 or more.
//     INCL  0: sh[i] is in 0..i*L and dout is the merged vector.
//           1: sh[i] is in 0..(i+1)*L and dout is the merged vector with its
//              low L bits dropped. Used for MSB-first packing, where a
//              bit-reversed field is left-aligned in its slot and is moved by
//              the sum of the lengths up to and including its own.
//     PIPE  1: register between stage A and stage B. 0: no register.
//
//   Latency: 1 + PIPE clocks. All registers load when ce is high.
//
//   Author : Omar Elsayed, 2026.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module barrel_merge #(
    parameter integer N    = 4,
    parameter integer L    = 16,
    parameter integer INCL = 0,
    parameter integer PIPE = 1
) (
    input  wire                          clk,
    input  wire                          ce,
    input  wire [N*L-1:0]                fld,   // field i at [i*L +: L]
    input  wire [N*$clog2(N*L+1)-1:0]    sh,    // shift of field i at [i*SW +: SW]
    output reg  [N*L-1:0]                dout
);
    localparam integer SW    = $clog2(N * L + 1);
    localparam integer F     = (L > 1) ? $clog2(L) : 0;      // fine shift bits
    localparam integer BS    = 1 << F;                        // block size, >= L
    localparam integer CW    = (SW > F) ? SW - F : 1;         // block index bits
    localparam integer GUARD = (INCL != 0) ? L : 0;
    localparam integer MAXC  = ((N - 1 + ((INCL != 0) ? 1 : 0)) * L) >> F;
    localparam integer YW    = (MAXC + 2) * BS;               // merged vector, whole blocks

    // ------------------------------------------------------------------------
    // Stage A: fine shift. fa = field spread over two blocks, ca = block index.
    // ------------------------------------------------------------------------
    wire [N*2*BS-1:0] fa_c;
    wire [N*CW-1:0]   ca_c;
    genvar gi;
    generate
        for (gi = 0; gi < N; gi = gi + 1) begin : g_fine
            wire [F+CW-1:0]  shx = {{(F+CW-SW){1'b0}}, sh[gi*SW +: SW]};
            wire [2*BS-1:0]  f0  = {{(2*BS-L){1'b0}}, fld[gi*L +: L]};
            if (F == 0) begin : g_f0
                assign fa_c[gi*2*BS +: 2*BS] = f0;
            end else begin : g_f
                assign fa_c[gi*2*BS +: 2*BS] = f0 << shx[F-1:0];
            end
            assign ca_c[gi*CW +: CW] = shx[F +: CW];
        end
    endgenerate

    reg  [N*2*BS-1:0] fa_r;
    reg  [N*CW-1:0]   ca_r;
    always @(posedge clk) begin
        if (ce) begin
            fa_r <= fa_c;
            ca_r <= ca_c;
        end
    end
    wire [N*2*BS-1:0] fa = (PIPE != 0) ? fa_r : fa_c;
    wire [N*CW-1:0]   ca = (PIPE != 0) ? ca_r : ca_c;

    // ------------------------------------------------------------------------
    // Stage B: decoded coarse placement and OR-merge.
    // ------------------------------------------------------------------------
    reg [YW-1:0] y;
    integer i, c;
    always @* begin
        y = {YW{1'b0}};
        for (i = 0; i < N; i = i + 1) begin
            for (c = 0; c <= (((i + ((INCL != 0) ? 1 : 0)) * L) >> F); c = c + 1) begin
                if (ca[i*CW +: CW] == c[CW-1:0])
                    y[c*BS +: 2*BS] = y[c*BS +: 2*BS] | fa[i*2*BS +: 2*BS];
            end
        end
    end

    always @(posedge clk) begin
        if (ce) dout <= y[GUARD +: N*L];
    end
endmodule

`default_nettype wire
