// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// tb_bit_unpacker_fixed
//   Feeds bit_unpacker_fixed with the words in W_FILE and the length beats in
//   L_FILE, and writes every output beat to OUT_FILE. scripts/run_tests.py
//   compares the beats with the Python model.
//
//   W_FILE    one word per line, hex of {last, data}
//   L_FILE    one beat per line, hex of {last, len[N-1..0]}
//   OUT_FILE  one beat per line, hex of {last, len[N-1..0], data[N-1..0]}
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module tb_bit_unpacker_fixed;
    parameter integer N          = 4;
    parameter integer L          = 16;
    parameter integer W          = 32;
    parameter integer MSB_FIRST  = 1;
    parameter integer SPLIT_PIPE = 1;
    parameter integer FIFO_AW    = 4;
    parameter integer NWORDS     = 1;
    parameter integer NBEATS     = 1;
    parameter integer GAP_PCT    = 0;
    parameter integer LGAP_PCT   = 0;
    parameter integer STALL_PCT  = 0;
    parameter integer SEED       = 1;
    parameter W_FILE   = "w.hex";
    parameter L_FILE   = "l.hex";
    parameter OUT_FILE = "out.hex";

    localparam integer LW  = $clog2(L + 1);
    localparam integer WIW = 1 + W;
    localparam integer LIW = 1 + N * LW;

    reg clk = 1'b0;
    reg rst = 1'b1;
    always #5 clk = ~clk;

    reg  [WIW-1:0]  words [0:NWORDS-1];
    reg  [LIW-1:0]  lens  [0:NBEATS-1];
    reg  [WIW-1:0]  s_cur;
    reg  [LIW-1:0]  l_cur;
    reg             s_tvalid, l_tvalid, m_tready;
    wire            s_tready, l_tready, m_tvalid, m_tlast;
    wire [N*L-1:0]  m_tdata;
    wire [N*LW-1:0] m_tlen;

    bit_unpacker_fixed #(.N(N), .L(L), .W(W), .MSB_FIRST(MSB_FIRST), .SPLIT_PIPE(SPLIT_PIPE),
                         .FIFO_AW(FIFO_AW)) dut (
        .clk(clk), .rst(rst),
        .s_tdata(s_cur[W-1:0]), .s_tvalid(s_tvalid), .s_tready(s_tready), .s_tlast(s_cur[W]),
        .l_tlen(l_cur[N*LW-1:0]), .l_tvalid(l_tvalid), .l_tready(l_tready), .l_tlast(l_cur[N*LW]),
        .m_tdata(m_tdata), .m_tlen(m_tlen), .m_tvalid(m_tvalid), .m_tready(m_tready),
        .m_tlast(m_tlast)
    );

    integer sd_w, sd_l, sd_out, fd, wi, li, errors, cyc, n_out, n_pop, out_idle, first_out, last_out;
    reg     started;
    reg     p_valid, p_ready;
    reg [N*L+N*LW:0] p_bus;
    wire [N*L+N*LW:0] m_bus = {m_tlast, m_tlen, m_tdata};

    function integer pct;
        input integer r;
        begin
            pct = (r & 32'h7fffffff) % 100;
        end
    endfunction

    initial begin
        $readmemh(W_FILE, words);
        $readmemh(L_FILE, lens);
        fd = $fopen(OUT_FILE, "w");
        sd_w = SEED; sd_l = SEED + 4242; sd_out = SEED + 999;
        wi = 0; li = 0; errors = 0; cyc = 0; n_out = 0; n_pop = 0; out_idle = 0; first_out = 0; last_out = 0;
        started = 1'b0; s_tvalid = 1'b0; l_tvalid = 1'b0; m_tready = 1'b0; p_valid = 1'b0; p_ready = 1'b0;
        repeat (4) @(posedge clk);
        rst <= 1'b0;
    end

    always @(posedge clk) begin
        if (!rst) begin
            if (s_tvalid && s_tready) s_tvalid <= 1'b0;
            if ((!s_tvalid || s_tready) && wi < NWORDS && pct($random(sd_w)) >= GAP_PCT) begin
                s_tvalid <= 1'b1;
                s_cur    <= words[wi];
                wi       <= wi + 1;
            end
            if (l_tvalid && l_tready) l_tvalid <= 1'b0;
            if ((!l_tvalid || l_tready) && li < NBEATS && pct($random(sd_l)) >= LGAP_PCT) begin
                l_tvalid <= 1'b1;
                l_cur    <= lens[li];
                li       <= li + 1;
            end
        end
    end

    always @(posedge clk) begin
        if (rst) m_tready <= 1'b0;
        else     m_tready <= (pct($random(sd_out)) >= STALL_PCT);
    end

    always @(posedge clk) begin
        cyc <= cyc + 1;
        if (!rst) begin
            if (dut.pop) n_pop <= n_pop + 1;      // words the block really used or dropped
            if (m_tvalid && m_tready) begin
                $fdisplay(fd, "%h", m_bus);
                if (!started) first_out <= cyc;
                started  <= 1'b1;
                last_out <= cyc;
                n_out    <= n_out + 1;
            end
            if (started && n_out < NBEATS && !m_tvalid) out_idle <= out_idle + 1;
            if (p_valid && !p_ready) begin
                if (!m_tvalid || m_bus !== p_bus) begin
                    $display("ERROR: output changed while waiting for m_tready at %0t", $time);
                    errors = errors + 1;
                end
            end
            p_valid <= m_tvalid; p_ready <= m_tready; p_bus <= m_bus;
        end
    end

    // watchdog: cycles without any transfer
    integer wd;
    wire    progress = (s_tvalid && s_tready) || (l_tvalid && l_tready) || (m_tvalid && m_tready);
    always @(posedge clk) begin
        if (rst || progress) wd <= 0;
        else                 wd <= wd + 1;
    end

    initial begin
        wait (!rst);
        while (n_out < NBEATS) begin
            @(posedge clk);
            if (wd > 5000) begin
                $display("FAIL: timeout, %0d/%0d words in, %0d/%0d length beats in, %0d beats out",
                         wi, NWORDS, li, NBEATS, n_out);
                $fclose(fd);
                $finish;
            end
        end
        repeat (60) @(posedge clk);
        $fclose(fd);
        $display("STAT beats=%0d out_idle=%0d first_out=%0d last_out=%0d words_in=%0d words_used=%0d",
                 n_out, out_idle, first_out, last_out, wi, n_pop);
        if (wi != NWORDS || s_tvalid) begin
            $display("ERROR: %0d of %0d input words were taken", wi - (s_tvalid ? 1 : 0), NWORDS);
            errors = errors + 1;
        end
        if (errors == 0 && n_out == NBEATS) $display("PASS");
        else $display("FAIL: %0d errors, %0d beats (expected %0d)", errors, n_out, NBEATS);
        $finish;
    end
endmodule

`default_nettype wire
