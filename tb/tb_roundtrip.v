// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// tb_roundtrip
//   bit_packer -> bit_unpacker_fixed and bit_packer -> bit_unpacker, all three
//   blocks in one simulation.
//
//   The beats of IN_FILE go into the packer. Its words are copied to both
//   unpackers. The fixed unpacker gets the lengths of the same beats on its
//   length stream. The peek unpacker is read by a consumer that takes the
//   lengths of OPS_FILE, one field per transfer.
//
//   IN_FILE    one beat per line, hex of {last, len[N-1..0], data[N-1..0]}
//   OPS_FILE   one consume length per line (hex)
//   PK_FILE    packer words, hex of {last, vbits, data}
//   FX_FILE    fixed unpacker beats, hex of {last, len[N-1..0], data[N-1..0]}
//   PU_FILE    peek transfers: last avail window consumed (hex)
//
//   scripts/run_tests.py compares the three output files with the Python model
//   and checks that the unpacked fields equal the fields that went in.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module tb_roundtrip;
    parameter integer N          = 4;
    parameter integer L          = 16;
    parameter integer W          = 32;
    parameter integer MSB_FIRST  = 1;
    parameter integer MERGE_PIPE = 1;
    parameter integer SPLIT_PIPE = 1;
    parameter integer PEEK       = 16;
    parameter integer NBEATS     = 1;
    parameter integer NWORDS     = 1;
    parameter integer NOPS       = 1;
    parameter integer GAP_PCT    = 0;
    parameter integer STALL_PCT  = 0;
    parameter integer SEED       = 1;
    parameter IN_FILE  = "in.hex";
    parameter OPS_FILE = "ops.hex";
    parameter PK_FILE  = "pk.hex";
    parameter FX_FILE  = "fx.hex";
    parameter PU_FILE  = "pu.hex";

    localparam integer LW = $clog2(L + 1);
    localparam integer VW = $clog2(W) + 1;
    localparam integer PW = $clog2(PEEK + 1);
    localparam integer IW = 1 + N * LW + N * L;

    reg clk = 1'b0;
    reg rst = 1'b1;
    always #5 clk = ~clk;

    reg  [IW-1:0]   beats [0:NBEATS-1];
    reg  [PW-1:0]   ops   [0:NOPS-1];

    function integer pct;
        input integer r;
        begin
            pct = (r & 32'h7fffffff) % 100;
        end
    endfunction

    integer sd_in, sd_len, sd_fx, sd_pu;
    integer bi, li, oi, n_acc, n_pk, n_fx, cyc, errors;
    integer fd_pk, fd_fx, fd_pu;

    // ------------------------------------------------------------------------
    // packer
    // ------------------------------------------------------------------------
    reg  [IW-1:0]   s_cur;
    reg             s_tvalid;
    wire            s_tready;
    wire [W-1:0]    p_tdata;
    wire            p_tvalid, p_tlast, p_tready;
    wire [VW-1:0]   p_tvbits;

    bit_packer #(.N(N), .L(L), .W(W), .MSB_FIRST(MSB_FIRST), .MERGE_PIPE(MERGE_PIPE)) u_pack (
        .clk(clk), .rst(rst),
        .s_tdata(s_cur[N*L-1:0]), .s_tlen(s_cur[N*L +: N*LW]),
        .s_tvalid(s_tvalid), .s_tready(s_tready), .s_tlast(s_cur[IW-1]),
        .m_tdata(p_tdata), .m_tvalid(p_tvalid), .m_tready(p_tready),
        .m_tlast(p_tlast), .m_tvbits(p_tvbits)
    );

    always @(posedge clk) begin
        if (!rst) begin
            if (s_tvalid && s_tready) begin
                s_tvalid <= 1'b0;
                n_acc    <= n_acc + 1;
            end
            if ((!s_tvalid || s_tready) && bi < NBEATS && pct($random(sd_in)) >= GAP_PCT) begin
                s_tvalid <= 1'b1;
                s_cur    <= beats[bi];
                bi       <= bi + 1;
            end
        end
    end

    // ------------------------------------------------------------------------
    // copy the packer words to both unpackers (each branch takes a word once)
    // ------------------------------------------------------------------------
    reg  da, db;
    wire a_ready, b_ready;
    wire a_valid = p_tvalid && !da;
    wire b_valid = p_tvalid && !db;
    wire a_fire  = a_valid && a_ready;
    wire b_fire  = b_valid && b_ready;
    assign p_tready = (da || a_fire) && (db || b_fire);

    always @(posedge clk) begin
        if (rst) begin
            da <= 1'b0;
            db <= 1'b0;
        end else if (p_tvalid && p_tready) begin
            da <= 1'b0;
            db <= 1'b0;
            $fdisplay(fd_pk, "%h", {p_tlast, p_tvbits, p_tdata});
            n_pk <= n_pk + 1;
        end else begin
            if (a_fire) da <= 1'b1;
            if (b_fire) db <= 1'b1;
        end
    end

    // ------------------------------------------------------------------------
    // fixed unpacker, with the lengths of the same beats
    // ------------------------------------------------------------------------
    reg  [IW-1:0]   l_cur;
    reg             l_tvalid, fx_ready;
    wire            l_tready, fx_valid, fx_last;
    wire [N*L-1:0]  fx_data;
    wire [N*LW-1:0] fx_len;

    bit_unpacker_fixed #(.N(N), .L(L), .W(W), .MSB_FIRST(MSB_FIRST), .SPLIT_PIPE(SPLIT_PIPE)) u_fixed (
        .clk(clk), .rst(rst),
        .s_tdata(p_tdata), .s_tvalid(a_valid), .s_tready(a_ready), .s_tlast(p_tlast),
        .l_tlen(l_cur[N*L +: N*LW]), .l_tvalid(l_tvalid), .l_tready(l_tready), .l_tlast(l_cur[IW-1]),
        .m_tdata(fx_data), .m_tlen(fx_len), .m_tvalid(fx_valid), .m_tready(fx_ready),
        .m_tlast(fx_last)
    );

    always @(posedge clk) begin
        if (rst) fx_ready <= 1'b0;
        else begin
            fx_ready <= (pct($random(sd_fx)) >= STALL_PCT);
            if (l_tvalid && l_tready) l_tvalid <= 1'b0;
            if ((!l_tvalid || l_tready) && li < NBEATS && pct($random(sd_len)) >= GAP_PCT) begin
                l_tvalid <= 1'b1;
                l_cur    <= beats[li];
                li       <= li + 1;
            end
            if (fx_valid && fx_ready) begin
                $fdisplay(fd_fx, "%h", {fx_last, fx_len, fx_data});
                n_fx <= n_fx + 1;
            end
        end
    end

    // ------------------------------------------------------------------------
    // peek unpacker and a consumer that knows the lengths
    // ------------------------------------------------------------------------
    wire [PEEK-1:0] peek_data;
    wire            peek_valid, peek_last;
    wire [PW-1:0]   peek_avail;
    reg             willing;
    wire [PW-1:0]   consume_len = ops[(oi < NOPS) ? oi : 0];
    wire            consume_en  = peek_valid && willing && (oi < NOPS);

    bit_unpacker #(.W(W), .PEEK(PEEK), .MSB_FIRST(MSB_FIRST)) u_peek (
        .clk(clk), .rst(rst),
        .s_tdata(p_tdata), .s_tvalid(b_valid), .s_tready(b_ready),
        .s_tlast(p_tlast), .s_tvbits(p_tvbits),
        .peek_data(peek_data), .peek_valid(peek_valid), .peek_avail(peek_avail),
        .peek_last(peek_last), .consume_len(consume_len), .consume_en(consume_en)
    );

    always @(posedge clk) begin
        if (rst) willing <= 1'b0;
        else begin
            willing <= (pct($random(sd_pu)) >= STALL_PCT);
            if (consume_en) begin
                $fdisplay(fd_pu, "%h %h %h %h", peek_last, peek_avail, peek_data, consume_len);
                oi <= oi + 1;
            end
        end
    end

    // ------------------------------------------------------------------------
    initial begin
        $readmemh(IN_FILE, beats);
        $readmemh(OPS_FILE, ops);
        fd_pk = $fopen(PK_FILE, "w");
        fd_fx = $fopen(FX_FILE, "w");
        fd_pu = $fopen(PU_FILE, "w");
        sd_in = SEED; sd_len = SEED + 101; sd_fx = SEED + 202; sd_pu = SEED + 303;
        bi = 0; li = 0; oi = 0; n_acc = 0; n_pk = 0; n_fx = 0; cyc = 0; errors = 0;
        s_tvalid = 1'b0; l_tvalid = 1'b0; fx_ready = 1'b0; willing = 1'b0;
        repeat (4) @(posedge clk);
        rst <= 1'b0;
    end

    // watchdog: cycles without any transfer
    integer wd;
    wire    progress = (s_tvalid && s_tready) || (p_tvalid && p_tready) || (l_tvalid && l_tready) ||
                       (fx_valid && fx_ready) || consume_en;
    always @(posedge clk) begin
        if (rst || progress) wd <= 0;
        else                 wd <= wd + 1;
    end

    always @(posedge clk) cyc <= cyc + 1;

    initial begin
        wait (!rst);
        while (!(n_acc == NBEATS && n_pk >= NWORDS && n_fx >= NBEATS && oi >= NOPS)) begin
            @(posedge clk);
            if (wd > 5000) begin
                $display("FAIL: timeout, beats %0d/%0d, words %0d/%0d, fixed %0d/%0d, peek %0d/%0d",
                         n_acc, NBEATS, n_pk, NWORDS, n_fx, NBEATS, oi, NOPS);
                $fclose(fd_pk); $fclose(fd_fx); $fclose(fd_pu);
                $finish;
            end
        end
        repeat (60) @(posedge clk);     // catch transfers that should not exist
        $fclose(fd_pk); $fclose(fd_fx); $fclose(fd_pu);
        if (peek_valid || fx_valid || p_tvalid) begin
            $display("ERROR: a block still has output after the last packet");
            errors = errors + 1;
        end
        if (errors == 0 && n_pk == NWORDS && n_fx == NBEATS) $display("PASS");
        else $display("FAIL: %0d errors, %0d words, %0d fixed beats", errors, n_pk, n_fx);
        $finish;
    end
endmodule

`default_nettype wire
