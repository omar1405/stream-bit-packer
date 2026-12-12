// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// prefix_sum
//   Registered running sums of N small unsigned numbers:
//       sum[i] = din[0] + din[1] + ... + din[i]
//
//   The sums are built by a Sklansky parallel-prefix network, so the logic
//   depth is ceil(log2(N)) adders and not N-1. The last sum is the total. The
//   exclusive sums (start offsets) are the same wires shifted by one index:
//   start[0] = 0, start[i] = sum[i-1].
//
//   Parameters
//     N     number of inputs, 1 or more.
//     MAXV  largest legal input value. One input is $clog2(MAXV+1) bits wide
//           and one sum is $clog2(N*MAXV+1) bits wide.
//
//   Latency: 1 clock (output register, loaded when ce is high).
//
//   Author : Omar Elsayed, 2026.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module prefix_sum #(
    parameter integer N    = 4,
    parameter integer MAXV = 16
) (
    input  wire                              clk,
    input  wire                              ce,
    input  wire [N*$clog2(MAXV+1)-1:0]       din,   // input i at [i*IW +: IW]
    output reg  [N*$clog2(N*MAXV+1)-1:0]     sum    // sum i at [i*SW +: SW]
);
    localparam integer IW = $clog2(MAXV + 1);
    localparam integer SW = $clog2(N * MAXV + 1);
    localparam integer LV = (N > 1) ? $clog2(N) : 0;    // adder levels

    genvar lv, i;
    generate
        for (lv = 0; lv <= LV; lv = lv + 1) begin : g_lv
            // y[i] after level lv: sum of the inputs from the start of the
            // 2^lv-aligned block that holds i, up to i.
            wire [N*SW-1:0] y;
            for (i = 0; i < N; i = i + 1) begin : g_n
                if (lv == 0) begin : g_in
                    assign y[i*SW +: SW] = {{(SW-IW){1'b0}}, din[i*IW +: IW]};
                end else if (((i >> (lv - 1)) & 1) != 0) begin : g_add
                    // add the last node of the block to the left
                    assign y[i*SW +: SW] = g_lv[lv-1].y[i*SW +: SW]
                        + g_lv[lv-1].y[(((i >> (lv - 1)) << (lv - 1)) - 1)*SW +: SW];
                end else begin : g_pass
                    assign y[i*SW +: SW] = g_lv[lv-1].y[i*SW +: SW];
                end
            end
        end
    endgenerate

    always @(posedge clk) begin
        if (ce) sum <= g_lv[LV].y;
    end
endmodule

`default_nettype wire
