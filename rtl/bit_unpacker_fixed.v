// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// bit_unpacker_fixed
//   Feed-forward bit unpacker for streams whose field lengths are known in
//   advance. The lengths arrive on their own stream, N per beat, and each
//   length beat produces one output beat with the N fields, right-aligned and
//   zero-extended to L bits. It is the mirror of bit_packer.
//
//   Three streams
//     s_*  packed W-bit words, s_tlast on the last word of a packet.
//     l_*  N lengths per beat (0..L each), l_tlast on the last beat of a packet.
//     m_*  N fields per beat, the lengths copied through, m_tlast = l_tlast.
//
//   Packet rules. Words are fetched whole, as many as a beat needs. Once the
//   word that carries s_tlast has been fetched, further bits of that packet
//   read as zero and no word is taken. On the beat with l_tlast, words that
//   were not needed, up to and including the s_tlast word, are dropped. So the
//   padding of the last word and the all-zero terminator word of bit_packer
//   are skipped, and the two streams stay in step.
//
//   Pipeline
//     L1  prefix sums of the lengths
//     L2  stream position: start bit, whole words, words to fetch (the only
//         loop that depends on the lengths, a log2(W)-bit adder)
//     G   gather: fetch 0..K words for the beat, one per clock
//     X1  put the held word of the previous beat in front, keep the new one
//     X2  shift right by the start bit -> the beat's N*L-bit chunk
//     S   barrel_split: cut the N fields out (1 or 2 clocks)
//     O   output FIFO
//   From G on the pipeline never stalls: G waits while the output FIFO is
//   above a threshold that leaves room for every beat in flight.
//
//   Parameters
//     N           fields per beat, 1 or more.
//     L           largest field length in bits, 1 or more.
//     W           word width. Power of two, 2 or more.
//     MSB_FIRST   bit order, as in bit_packer.
//     SPLIT_PIPE  1: two-clock barrel split (default). 0: one clock.
//     FIFO_AW     log2 of the output FIFO depth, 4 or more.
//
//   Throughput: one beat (N fields) per clock while a beat needs at most one
//   new word, which is always the case for N*L <= W. A beat that needs k new
//   words takes k clocks.
//
//   Author : Omar Elsayed, 2026.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module bit_unpacker_fixed #(
    parameter integer N          = 4,
    parameter integer L          = 16,
    parameter integer W          = 32,
    parameter integer MSB_FIRST  = 1,
    parameter integer SPLIT_PIPE = 1,
    parameter integer FIFO_AW    = 4
) (
    input  wire                       clk,
    input  wire                       rst,
    // packed words in
    input  wire [W-1:0]               s_tdata,
    input  wire                       s_tvalid,
    output wire                       s_tready,
    input  wire                       s_tlast,
    // field lengths in
    input  wire [N*$clog2(L+1)-1:0]   l_tlen,    // length of field i at [i*LW +: LW]
    input  wire                       l_tvalid,
    output wire                       l_tready,
    input  wire                       l_tlast,
    // fields out
    output wire [N*L-1:0]             m_tdata,   // field i at [i*L +: L]
    output wire [N*$clog2(L+1)-1:0]   m_tlen,
    output wire                       m_tvalid,
    input  wire                       m_tready,
    output wire                       m_tlast
);
    localparam integer LW    = $clog2(L + 1);
    localparam integer SW    = $clog2(N * L + 1);
    localparam integer LGW   = $clog2(W);
    localparam integer K     = (N * L + 2 * W - 2) / W;     // ceil((N*L + W - 1) / W)
    localparam integer CW    = $clog2(K + 1);
    localparam integer EW    = $clog2(N * L + W);           // end position < N*L + W
    localparam integer NFW   = EW - LGW;
    localparam integer SL    = (SPLIT_PIPE != 0) ? 2 : 1;   // barrel_split latency
    localparam integer LATG  = SL + 3;                      // gather done edge to FIFO write edge
    localparam integer DEPTH = 1 << FIFO_AW;
    localparam integer THRESH_I = DEPTH - LATG - 1;
    localparam [FIFO_AW:0] THRESH = THRESH_I[FIFO_AW:0];

    genvar gi, gb;

    // ------------------------------------------------------------------------
    // Input FIFOs (registered s_tready / l_tready). Words are reordered to the
    // internal LSB-first bit order.
    // ------------------------------------------------------------------------
    wire [W-1:0] s_lsb;
    generate
        for (gb = 0; gb < W; gb = gb + 1) begin : g_in
            assign s_lsb[gb] = (MSB_FIRST != 0) ? s_tdata[W-1-gb] : s_tdata[gb];
        end
    endgenerate

    wire [W-1:0]    wf_data;
    wire            wf_last, wf_valid, wf_pop;
    wire [N*LW-1:0] lf_len;
    wire            lf_last, lf_valid, lf_pop;

    /* verilator lint_off PINCONNECTEMPTY */
    sync_fifo #(.DW(W + 1), .AW(2)) u_wf (
        .clk(clk), .rst(rst),
        .s_data({s_tlast, s_lsb}), .s_valid(s_tvalid), .s_ready(s_tready),
        .m_data({wf_last, wf_data}), .m_valid(wf_valid), .m_ready(wf_pop),
        .level()
    );
    sync_fifo #(.DW(N * LW + 1), .AW(2)) u_lf (
        .clk(clk), .rst(rst),
        .s_data({l_tlast, l_tlen}), .s_valid(l_tvalid), .s_ready(l_tready),
        .m_data({lf_last, lf_len}), .m_valid(lf_valid), .m_ready(lf_pop),
        .level()
    );
    /* verilator lint_on PINCONNECTEMPTY */

    // ------------------------------------------------------------------------
    // L1: prefix sums
    // ------------------------------------------------------------------------
    wire            l2_ready;
    reg             v1, last1;
    reg  [N*LW-1:0] len1;
    wire [N*SW-1:0] incl1;
    wire            l1_ready = !v1 || l2_ready;
    wire            l1_load  = lf_valid && l1_ready;
    assign lf_pop = l1_ready;

    prefix_sum #(.N(N), .MAXV(L)) u_prefix (
        .clk(clk), .ce(l1_load), .din(lf_len), .sum(incl1)
    );
    always @(posedge clk) begin
        if (l1_load) begin
            len1  <= lf_len;
            last1 <= lf_last;
        end
    end
    always @(posedge clk) begin
        if (rst)           v1 <= 1'b0;
        else if (l1_ready) v1 <= lf_valid;
    end

    wire [N*SW-1:0] sh1;
    generate
        if (MSB_FIRST != 0) begin : g_sh_incl
            assign sh1 = incl1;
        end else if (N == 1) begin : g_sh_one
            assign sh1 = {SW{1'b0}};
        end else begin : g_sh_excl
            assign sh1 = {incl1[(N-1)*SW-1:0], {SW{1'b0}}};
        end
    endgenerate
    wire [SW-1:0] total1 = incl1[(N-1)*SW +: SW];

    // ------------------------------------------------------------------------
    // L2: stream position. pos = bits of the current word already used.
    // ------------------------------------------------------------------------
    reg  [LGW-1:0]  pos;
    wire            done;                              // gather finishes the beat in L2
    reg             v2, last2, off2;
    reg  [N*SW-1:0] sh2;
    reg  [N*LW-1:0] len2;
    reg  [LGW-1:0]  pstart2;
    reg  [NFW-1:0]  nfull2;
    reg  [CW-1:0]   nfetch2;

    assign l2_ready = !v2 || done;
    wire            l2_load  = v1 && l2_ready;
    wire [EW-1:0]   endpos_c = {{(EW-LGW){1'b0}}, pos} + {{(EW-SW){1'b0}}, total1};
    wire [NFW-1:0]  nfull_c  = endpos_c[EW-1:LGW];
    wire            rem_nz_c = |endpos_c[LGW-1:0];
    wire            off_c    = |pos;                   // slot 0 is the held word
    // words to fetch = words spanned - (1 if the first one is already held)
    wire [CW-1:0]   nfetch_c = {{(CW-NFW){1'b0}}, nfull_c}
                             + {{(CW-1){1'b0}}, rem_nz_c} - {{(CW-1){1'b0}}, off_c};

    always @(posedge clk) begin
        if (l2_load) begin
            sh2     <= sh1;
            len2    <= len1;
            pstart2 <= pos;
            nfull2  <= nfull_c;
            nfetch2 <= nfetch_c;
            off2    <= off_c;
            last2   <= last1;
        end
    end
    always @(posedge clk) begin
        if (rst) begin
            pos <= {LGW{1'b0}};
            v2  <= 1'b0;
        end else begin
            if (l2_load)   v2 <= 1'b1;
            else if (done) v2 <= 1'b0;
            if (l2_load)   pos <= last1 ? {LGW{1'b0}} : endpos_c[LGW-1:0];
        end
    end

    // ------------------------------------------------------------------------
    // G: gather the words of the beat held in L2.
    // ------------------------------------------------------------------------
    wire [FIFO_AW:0] out_level;     // entries in the output FIFO
    reg              afull;         // output FIFO above the threshold
    reg  [CW-1:0]    gcnt;          // words fetched for this beat
    reg              seen_last;     // the s_tlast word of this packet has been fetched
    reg  [K-1:0]     gm;            // slots written for this beat
    reg  [K*W-1:0]   gw;            // slot j at [j*W +: W]

    wire             en        = v2 && !afull;
    wire             need_more = (gcnt != nfetch2) && !seen_last;
    wire             draining  = !need_more && last2 && !seen_last;
    assign wf_pop = en && (need_more || draining);
    wire             pop       = wf_pop && wf_valid;
    wire             store     = pop && need_more;
    wire [CW-1:0]    gcnt_p1   = gcnt + 1'b1;
    wire             got_all   = (gcnt_p1 == nfetch2) || wf_last;
    assign done = en && (need_more ? (wf_valid && got_all && (!last2 || wf_last))
                       : draining  ? (wf_valid && wf_last)
                       :             1'b1);
    wire [CW-1:0]    slot      = gcnt + {{(CW-1){1'b0}}, off2};

    reg              gv;            // a complete beat is in the G registers
    reg  [K-1:0]     gmo;
    reg              g_off, g_last;
    reg  [N*SW-1:0]  g_sh;
    reg  [N*LW-1:0]  g_len;
    reg  [LGW-1:0]   g_pstart;
    reg  [NFW-1:0]   g_nfull;

    generate
        for (gi = 0; gi < K; gi = gi + 1) begin : g_slot
            localparam integer IDX = gi;
            wire hit = store && (slot == IDX[CW-1:0]);
            always @(posedge clk) begin
                if (hit)  gw[gi*W +: W] <= wf_data;
                if (done) gmo[gi] <= gm[gi] || hit;
            end
            always @(posedge clk) begin
                if (rst || done) gm[gi] <= 1'b0;
                else if (hit)    gm[gi] <= 1'b1;
            end
        end
    endgenerate

    always @(posedge clk) begin
        if (done) begin
            g_off    <= off2;
            g_last   <= last2;
            g_sh     <= sh2;
            g_len    <= len2;
            g_pstart <= pstart2;
            g_nfull  <= nfull2;
        end
    end
    always @(posedge clk) begin
        if (rst) begin
            gcnt      <= {CW{1'b0}};
            seen_last <= 1'b0;
            gv        <= 1'b0;
            afull     <= 1'b1;
        end else begin
            gv <= done;
            if (done) begin
                gcnt      <= {CW{1'b0}};
                seen_last <= !last2 && (seen_last || (pop && wf_last));
            end else begin
                if (store)          gcnt <= gcnt_p1;
                if (pop && wf_last) seen_last <= 1'b1;
            end
            afull <= (out_level >= THRESH);
        end
    end

    // ------------------------------------------------------------------------
    // X1: assemble the K-word view of the beat. Slot 0 is the held word when
    // the beat starts inside a word. Slots that were not fetched read as zero.
    // ------------------------------------------------------------------------
    reg  [W-1:0]       held;
    wire [K*W-1:0]     acc_c;
    generate
        for (gi = 0; gi < K; gi = gi + 1) begin : g_acc
            if (gi == 0) begin : g_first
                assign acc_c[W-1:0] = g_off ? held : (gmo[0] ? gw[W-1:0] : {W{1'b0}});
            end else begin : g_rest
                assign acc_c[gi*W +: W] = gmo[gi] ? gw[gi*W +: W] : {W{1'b0}};
            end
        end
    endgenerate
    wire [(K+1)*W-1:0] acc_x = {{W{1'b0}}, acc_c};

    reg  [K*W-1:0]   x1_acc;
    reg              x1_v, x1_last;
    reg  [N*SW-1:0]  x1_sh;
    reg  [N*LW-1:0]  x1_len;
    reg  [LGW-1:0]   x1_pstart;

    always @(posedge clk) begin
        x1_acc    <= acc_c;
        x1_last   <= g_last;
        x1_sh     <= g_sh;
        x1_len    <= g_len;
        x1_pstart <= g_pstart;
        // the word that holds the end of this beat is the next held word
        if (gv) held <= acc_x[g_nfull*W +: W];
    end
    always @(posedge clk) begin
        if (rst) x1_v <= 1'b0;
        else     x1_v <= gv;
    end

    // ------------------------------------------------------------------------
    // X2: align the chunk; build the field masks.
    // ------------------------------------------------------------------------
    // only the low N*L bits of the shifted view are the chunk
    /* verilator lint_off UNUSEDSIGNAL */
    wire [K*W-1:0]   x1_shifted = x1_acc >> x1_pstart;
    /* verilator lint_on UNUSEDSIGNAL */
    wire [N*L-1:0]   mask_c;
    generate
        for (gi = 0; gi < N; gi = gi + 1) begin : g_mask
            if (MSB_FIRST != 0) begin : g_top     // top len bits (field still reversed)
                assign mask_c[gi*L +: L] = ~({L{1'b1}} >> x1_len[gi*LW +: LW]);
            end else begin : g_low                // low len bits
                assign mask_c[gi*L +: L] = ~({L{1'b1}} << x1_len[gi*LW +: LW]);
            end
        end
    endgenerate

    reg  [N*L-1:0]   x2_chunk, x2_mask;
    reg  [N*SW-1:0]  x2_sh;
    reg  [N*LW-1:0]  x2_len;
    reg              x2_v, x2_last;

    always @(posedge clk) begin
        x2_chunk <= x1_shifted[N*L-1:0];
        x2_mask  <= mask_c;
        x2_sh    <= x1_sh;
        x2_len   <= x1_len;
        x2_last  <= x1_last;
    end
    always @(posedge clk) begin
        if (rst) x2_v <= 1'b0;
        else     x2_v <= x1_v;
    end

    // ------------------------------------------------------------------------
    // S: split into fields. Lengths, last and valid ride along.
    // ------------------------------------------------------------------------
    wire [N*L-1:0] split_out;
    barrel_split #(.N(N), .L(L), .INCL((MSB_FIRST != 0) ? 1 : 0), .PIPE(SPLIT_PIPE)) u_split (
        .clk(clk), .ce(1'b1), .din(x2_chunk), .sh(x2_sh), .mask(x2_mask), .dout(split_out)
    );

    reg  [N*LW-1:0] sa_len, sb_len;
    reg             sa_last, sb_last, sa_v, sb_v;
    always @(posedge clk) begin
        sa_len  <= x2_len;
        sa_last <= x2_last;
        sb_len  <= (SPLIT_PIPE != 0) ? sa_len  : x2_len;
        sb_last <= (SPLIT_PIPE != 0) ? sa_last : x2_last;
    end
    always @(posedge clk) begin
        if (rst) begin
            sa_v <= 1'b0;
            sb_v <= 1'b0;
        end else begin
            sa_v <= x2_v;
            sb_v <= (SPLIT_PIPE != 0) ? sa_v : x2_v;
        end
    end

    wire [N*L-1:0] fields;
    generate
        for (gi = 0; gi < N; gi = gi + 1) begin : g_fld
            for (gb = 0; gb < L; gb = gb + 1) begin : g_bit
                assign fields[gi*L + gb] = (MSB_FIRST != 0) ? split_out[gi*L + L-1-gb]
                                                            : split_out[gi*L + gb];
            end
        end
    endgenerate

    // ------------------------------------------------------------------------
    // O: output FIFO
    // ------------------------------------------------------------------------
    wire             out_ready;
    sync_fifo #(.DW(N * L + N * LW + 1), .AW(FIFO_AW)) u_of (
        .clk(clk), .rst(rst),
        .s_data({sb_last, sb_len, fields}), .s_valid(sb_v), .s_ready(out_ready),
        .m_data({m_tlast, m_tlen, m_tdata}), .m_valid(m_tvalid), .m_ready(m_tready),
        .level(out_level)
    );

    // synthesis translate_off
    initial begin
        if (W != (1 << LGW) || W < 2) begin
            $display("ERROR: bit_unpacker_fixed W=%0d must be a power of two, 2 or more", W);
            $finish;
        end
        if (DEPTH < LATG + 4) begin
            $display("ERROR: bit_unpacker_fixed FIFO_AW=%0d is too small", FIFO_AW);
            $finish;
        end
    end
    always @(posedge clk) begin
        if (!rst && sb_v && !out_ready)
            $display("ERROR: bit_unpacker_fixed output FIFO overflow at %0t", $time);
    end
    // synthesis translate_on
endmodule

`default_nettype wire
