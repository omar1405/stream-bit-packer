// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// bit_packer
//   Streaming variable-length bit packer. Every input beat carries N fields of
//   0..L bits each; the fields are concatenated, field 0 first, into a
//   continuous bitstream that leaves as W-bit words.
//
//   * A field is {len, data}: the len low bits of data are packed, len = 0
//     means the field is absent, and data bits above len are ignored.
//   * s_tlast ends a packet. The residue is flushed in a zero-padded last word
//     with m_tlast set and m_tvbits = number of valid bits in that word
//     (1..W). If the last beat adds no bits and no residue is pending, the
//     last word is an all-zero word with m_tvbits = 0, because the word before
//     it has already left. On words that are not last, m_tvbits = W.
//   * MSB_FIRST = 1: the first bit of the stream is the MSB of the first word
//     and a field is sent from its MSB down. MSB_FIRST = 0: the first bit is
//     bit 0 of the first word and a field is sent from bit 0 up.
//
//   Pipeline (free running, no stall inside)
//     S1  mask the fields to their length, prefix-sum the lengths
//     S2  barrel-shift every field to its offset and OR-merge (1 or 2 clocks)
//         and, next to it, add the beat's bit count to the stream position
//     S3  shift the merged chunk by the position inside the current word
//     S4  OR in the residue, cut whole words, keep the new residue
//     S5  word_serializer: FIFO of 1..K-word groups, one word per clock out
//
//   One beat can complete up to K = ceil((N*L + W - 1) / W) words, so S4 emits
//   a group of up to K words and the serializer turns groups into a plain
//   W-bit stream. Backpressure does not stall the pipeline: s_tready drops
//   when the group FIFO passes a threshold that leaves room for every beat
//   already in flight.
//
//   Feedback loops: the position register (a log2(W)-bit adder) and the
//   residue register (one OR and a word multiplexer). Everything else is
//   feed-forward.
//
//   Parameters
//     N           fields per beat, 1 or more.
//     L           largest field length in bits, 1 or more. A length is
//                 $clog2(L+1) bits wide; values above L are not allowed.
//     W           output word width. Power of two, 2 or more.
//     MSB_FIRST   bit order, see above.
//     MERGE_PIPE  1: two-clock barrel merge (default). 0: one clock.
//     FIFO_AW     log2 of the group FIFO depth, 4 or more.
//
//   Latency: 6 + MERGE_PIPE clocks from an accepted beat to m_tvalid of the
//   first word it completes.
//
//   Author : Omar Elsayed, 2026.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module bit_packer #(
    parameter integer N          = 4,
    parameter integer L          = 16,
    parameter integer W          = 32,
    parameter integer MSB_FIRST  = 1,
    parameter integer MERGE_PIPE = 1,
    parameter integer FIFO_AW    = 4
) (
    input  wire                       clk,
    input  wire                       rst,
    // fields in
    input  wire [N*L-1:0]             s_tdata,   // field i at [i*L +: L]
    input  wire [N*$clog2(L+1)-1:0]   s_tlen,    // length of field i at [i*LW +: LW]
    input  wire                       s_tvalid,
    output reg                        s_tready,
    input  wire                       s_tlast,
    // words out
    output wire [W-1:0]               m_tdata,
    output wire                       m_tvalid,
    input  wire                       m_tready,
    output wire                       m_tlast,
    output wire [$clog2(W):0]         m_tvbits   // valid bits in this word
);
    localparam integer LW    = $clog2(L + 1);
    localparam integer SW    = $clog2(N * L + 1);
    localparam integer LGW   = $clog2(W);
    localparam integer VW    = LGW + 1;
    localparam integer K     = (N * L + 2 * W - 2) / W;     // ceil((N*L + W - 1) / W)
    localparam integer CW    = $clog2(K + 1);
    localparam integer EW    = $clog2(N * L + W);           // end position < N*L + W
    localparam integer NFW   = EW - LGW;                    // whole-word count bits
    localparam integer ML    = (MERGE_PIPE != 0) ? 2 : 1;   // barrel_merge latency
    localparam integer LAT   = ML + 3;                      // accept edge to FIFO write edge
    localparam integer DEPTH = 1 << FIFO_AW;
    localparam integer THRESH_I = DEPTH - LAT - 1;
    localparam [FIFO_AW:0] THRESH = THRESH_I[FIFO_AW:0];
    localparam [VW-1:0]    FULL   = W[VW-1:0];

    // ------------------------------------------------------------------------
    // S1: mask (and for MSB-first, bit-reverse) the fields; prefix sums.
    // ------------------------------------------------------------------------
    wire [N*L-1:0] fld_c;
    genvar gi, gb;
    generate
        for (gi = 0; gi < N; gi = gi + 1) begin : g_fld
            wire [L-1:0] dm = s_tdata[gi*L +: L] & ~({L{1'b1}} << s_tlen[gi*LW +: LW]);
            for (gb = 0; gb < L; gb = gb + 1) begin : g_bit
                assign fld_c[gi*L + gb] = (MSB_FIRST != 0) ? dm[L-1-gb] : dm[gb];
            end
        end
    endgenerate

    wire          acc_in = s_tvalid && s_tready;
    wire [N*SW-1:0] incl1;
    reg  [N*L-1:0]  fld1;
    reg             v1, last1;

    prefix_sum #(.N(N), .MAXV(L)) u_prefix (
        .clk(clk), .ce(1'b1), .din(s_tlen), .sum(incl1)
    );

    always @(posedge clk) begin
        fld1  <= fld_c;
        last1 <= s_tlast;
    end
    always @(posedge clk) begin
        if (rst) v1 <= 1'b0;
        else     v1 <= acc_in;
    end

    // LSB-first: a field moves by the sum of the lengths before it.
    // MSB-first: the reversed field sits at the top of its slot and moves by
    //            the sum up to and including its own length (see barrel_merge).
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
    // S2: barrel merge, and the stream position in parallel.
    // ------------------------------------------------------------------------
    wire [N*L-1:0] chunk2;
    barrel_merge #(.N(N), .L(L), .INCL((MSB_FIRST != 0) ? 1 : 0), .PIPE(MERGE_PIPE)) u_merge (
        .clk(clk), .ce(1'b1), .fld(fld1), .sh(sh1), .dout(chunk2)
    );

    // total/last/valid delayed to the last merge stage
    reg  [SW-1:0] total_r;
    reg           last_r, v_r;
    always @(posedge clk) begin
        total_r <= total1;
        last_r  <= last1;
    end
    always @(posedge clk) begin
        if (rst) v_r <= 1'b0;
        else     v_r <= v1;
    end
    wire [SW-1:0] total_d = (MERGE_PIPE != 0) ? total_r : total1;
    wire          last_d  = (MERGE_PIPE != 0) ? last_r  : last1;
    wire          v_d     = (MERGE_PIPE != 0) ? v_r     : v1;

    // Position loop: pos = bits already in the current word (0..W-1).
    reg  [LGW-1:0] pos;
    wire [EW-1:0]  endpos_c = {{(EW-LGW){1'b0}}, pos} + {{(EW-SW){1'b0}}, total_d};
    reg  [LGW-1:0] pstart2;
    reg  [EW-1:0]  endpos2;
    reg            last2, v2;

    always @(posedge clk) begin
        pstart2 <= pos;
        endpos2 <= endpos_c;
        last2   <= last_d;
    end
    always @(posedge clk) begin
        if (rst) begin
            pos <= {LGW{1'b0}};
            v2  <= 1'b0;
        end else begin
            v2 <= v_d;
            if (v_d) pos <= last_d ? {LGW{1'b0}} : endpos_c[LGW-1:0];
        end
    end

    // ------------------------------------------------------------------------
    // S3: move the chunk to its place in the K-word accumulator.
    // ------------------------------------------------------------------------
    reg  [K*W-1:0]   sv3;
    reg  [NFW-1:0]   nfull3;
    reg  [LGW-1:0]   rem3;
    reg              last3, v3;
    wire [K*W-1:0]   chunk_x = {{(K*W-N*L){1'b0}}, chunk2};

    always @(posedge clk) begin
        sv3    <= chunk_x << pstart2;
        nfull3 <= endpos2[EW-1:LGW];
        rem3   <= endpos2[LGW-1:0];
        last3  <= last2;
    end
    always @(posedge clk) begin
        if (rst) v3 <= 1'b0;
        else     v3 <= v2;
    end

    // ------------------------------------------------------------------------
    // S4: merge the residue, emit whole words, keep the new residue.
    // ------------------------------------------------------------------------
    reg  [W-1:0]     res;                          // residue, bits [pos-1:0] used
    wire [K*W-1:0]   acc     = sv3 | {{(K*W-W){1'b0}}, res};
    wire [(K+1)*W-1:0] acc_x = {{W{1'b0}}, acc};
    wire [CW-1:0]    nfull   = {{(CW-NFW){1'b0}}, nfull3};
    wire             rem_nz  = |rem3;
    wire             nf_zero = (nfull3 == {NFW{1'b0}});
    // words to send: whole words, plus on tlast the padded residue, or the
    // all-zero terminator word when there is nothing else to mark as last
    wire [CW-1:0]    nw      = (last3 && (rem_nz || nf_zero)) ? nfull + 1'b1 : nfull;

    reg  [K*W-1:0]   g_words;
    reg  [CW-1:0]    g_n;
    reg              g_last;
    reg  [VW-1:0]    g_vbits;
    reg              g_valid;

    always @(posedge clk) begin
        g_words <= acc;
        g_n     <= nw;
        g_last  <= last3;
        g_vbits <= rem_nz ? {1'b0, rem3} : (nf_zero ? {VW{1'b0}} : FULL);
    end
    always @(posedge clk) begin
        if (rst) begin
            g_valid <= 1'b0;
            res     <= {W{1'b0}};
        end else begin
            g_valid <= v3 && (nw != {CW{1'b0}});
            if (v3) res <= last3 ? {W{1'b0}} : acc_x[nfull*W +: W];
        end
    end

    // ------------------------------------------------------------------------
    // S5: group FIFO and serializer. Internal bit order is LSB-first, so for
    // MSB-first the output word is bit-reversed (wires only).
    // ------------------------------------------------------------------------
    wire [W-1:0]       ser_data;
    wire [FIFO_AW:0]   level;
    wire               ser_ready;

    word_serializer #(.W(W), .K(K), .AW(FIFO_AW)) u_ser (
        .clk(clk), .rst(rst),
        .s_words(g_words), .s_nwords(g_n), .s_last(g_last), .s_vbits(g_vbits),
        .s_valid(g_valid), .s_ready(ser_ready), .level(level),
        .m_tdata(ser_data), .m_tvalid(m_tvalid), .m_tready(m_tready),
        .m_tlast(m_tlast), .m_tvbits(m_tvbits)
    );

    generate
        for (gb = 0; gb < W; gb = gb + 1) begin : g_out
            assign m_tdata[gb] = (MSB_FIRST != 0) ? ser_data[W-1-gb] : ser_data[gb];
        end
    endgenerate

    // Accept new beats only while the FIFO has room for everything in flight.
    always @(posedge clk) begin
        if (rst) s_tready <= 1'b0;
        else     s_tready <= (level < THRESH);
    end

    // synthesis translate_off
    initial begin
        if (W != (1 << LGW) || W < 2) begin
            $display("ERROR: bit_packer W=%0d must be a power of two, 2 or more", W);
            $finish;
        end
        if (DEPTH < LAT + 4) begin
            $display("ERROR: bit_packer FIFO_AW=%0d is too small", FIFO_AW);
            $finish;
        end
    end
    always @(posedge clk) begin
        if (!rst && g_valid && !ser_ready)
            $display("ERROR: bit_packer group FIFO overflow at %0t", $time);
    end
    // synthesis translate_on
endmodule

`default_nettype wire
