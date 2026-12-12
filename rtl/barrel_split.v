// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// barrel_split
//   The reverse of barrel_merge: cut N fields of up to L bits out of one N*L-bit
//   vector. Field i is din shifted right by sh[i], truncated to L bits and
//   ANDed with mask[i].
//
//   The shift is split in two:
//     stage A (coarse)  a decoded AND-OR plane picks the two blocks of 2^F bits
//                       that hold the field, F = ceil(log2(L));
//     stage B (fine)    right shift by the low F bits of sh[i], then the mask.
//
//   Parameters
//     N     number of fields, 1 or more.
//     L     field width in bits, 1 or more.
//     INCL  0: sh[i] is in 0..i*L and is applied to din.
//           1: sh[i] is in 0..(i+1)*L and is applied to {din, L zero bits}.
//              Used for MSB-first unpacking: the result is the field left-
//              aligned and bit-reversed, found from the END of the field.
//     PIPE  1: register between stage A and stage B. 0: no register.
//
//   Latency: 1 + PIPE clocks. All registers load when ce is high.
//
//   Author : Omar Elsayed, 2026.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module barrel_split #(
    parameter integer N    = 4,
    parameter integer L    = 16,
    parameter integer INCL = 0,
    parameter integer PIPE = 1
) (
    input  wire                          clk,
    input  wire                          ce,
    input  wire [N*L-1:0]                din,
    input  wire [N*$clog2(N*L+1)-1:0]    sh,    // shift of field i at [i*SW +: SW]
    input  wire [N*L-1:0]                mask,  // AND mask of field i at [i*L +: L]
    output reg  [N*L-1:0]                dout   // field i at [i*L +: L]
);
    localparam integer SW    = $clog2(N * L + 1);
    localparam integer F     = (L > 1) ? $clog2(L) : 0;      // fine shift bits
    localparam integer FW    = (F > 0) ? F : 1;
    localparam integer BS    = 1 << F;                        // block size, >= L
    localparam integer CW    = (SW > F) ? SW - F : 1;         // block index bits
    localparam integer GUARD = (INCL != 0) ? L : 0;
    localparam integer MAXC  = ((N - 1 + ((INCL != 0) ? 1 : 0)) * L) >> F;
    localparam integer XW    = (MAXC + 2) * BS;               // padded input, whole blocks

    wire [XW-1:0] x = {{(XW-N*L-GUARD){1'b0}}, din, {GUARD{1'b0}}};

    // ------------------------------------------------------------------------
    // Stage A: decoded coarse select of two blocks per field.
    // ------------------------------------------------------------------------
    wire [N*CW-1:0] ca;
    wire [N*FW-1:0] fine_c;
    genvar gi;
    generate
        for (gi = 0; gi < N; gi = gi + 1) begin : g_idx
            wire [F+CW-1:0] shx = {{(F+CW-SW){1'b0}}, sh[gi*SW +: SW]};
            assign ca[gi*CW +: CW] = shx[F +: CW];
            if (F == 0) begin : g_f0
                assign fine_c[gi*FW +: FW] = 1'b0;
            end else begin : g_f
                assign fine_c[gi*FW +: FW] = shx[F-1:0];
            end
        end
    endgenerate

    reg [N*2*BS-1:0] seg_c;
    integer i, c;
    always @* begin
        seg_c = {(N*2*BS){1'b0}};
        for (i = 0; i < N; i = i + 1) begin
            for (c = 0; c <= (((i + ((INCL != 0) ? 1 : 0)) * L) >> F); c = c + 1) begin
                if (ca[i*CW +: CW] == c[CW-1:0])
                    seg_c[i*2*BS +: 2*BS] = seg_c[i*2*BS +: 2*BS] | x[c*BS +: 2*BS];
            end
        end
    end

    reg [N*2*BS-1:0] seg_r;
    reg [N*FW-1:0]   fine_r;
    reg [N*L-1:0]    mask_r;
    always @(posedge clk) begin
        if (ce) begin
            seg_r  <= seg_c;
            fine_r <= fine_c;
            mask_r <= mask;
        end
    end
    wire [N*2*BS-1:0] seg  = (PIPE != 0) ? seg_r  : seg_c;
    wire [N*FW-1:0]   fine = (PIPE != 0) ? fine_r : fine_c;
    wire [N*L-1:0]    msk  = (PIPE != 0) ? mask_r : mask;

    // ------------------------------------------------------------------------
    // Stage B: fine shift and mask.
    // ------------------------------------------------------------------------
    wire [N*L-1:0] y;
    generate
        for (gi = 0; gi < N; gi = gi + 1) begin : g_fine
            // only the low L bits of the shifted pair of blocks are the field
            /* verilator lint_off UNUSEDSIGNAL */
            wire [2*BS-1:0] s = seg[gi*2*BS +: 2*BS] >> fine[gi*FW +: FW];
            /* verilator lint_on UNUSEDSIGNAL */
            assign y[gi*L +: L] = s[L-1:0] & msk[gi*L +: L];
        end
    endgenerate

    always @(posedge clk) begin
        if (ce) dout <= y;
    end
endmodule

`default_nettype wire
