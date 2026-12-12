// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// tb_bit_packer
//   Drives bit_packer with the beats in IN_FILE and writes every output word
//   to OUT_FILE. scripts/run_tests.py compares the words with the Python model.
//
//   IN_FILE   one beat per line, hex of {last, len[N-1..0], data[N-1..0]}
//   OUT_FILE  one word per line, hex of {last, vbits, data}
//
//   GAP_PCT / STALL_PCT are the chance, in percent per clock, of an idle input
//   cycle and of m_tready being low. The testbench also checks that the output
//   holds its value while it waits for m_tready, and prints the counters that
//   the throughput tests use.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module tb_bit_packer;
    parameter integer N          = 4;
    parameter integer L          = 16;
    parameter integer W          = 32;
    parameter integer MSB_FIRST  = 1;
    parameter integer MERGE_PIPE = 1;
    parameter integer FIFO_AW    = 4;
    parameter integer NBEATS     = 1;
    parameter integer NWORDS     = 1;
    parameter integer GAP_PCT    = 0;
    parameter integer STALL_PCT  = 0;
    parameter integer SEED       = 1;
    parameter IN_FILE  = "in.hex";
    parameter OUT_FILE = "out.hex";

    localparam integer LW = $clog2(L + 1);
    localparam integer VW = $clog2(W) + 1;
    localparam integer IW = 1 + N * LW + N * L;

    reg clk = 1'b0;
    reg rst = 1'b1;
    always #5 clk = ~clk;

    reg  [IW-1:0]   beats [0:NBEATS-1];
    reg  [IW-1:0]   s_cur;
    reg             s_tvalid;
    wire            s_tready;
    wire [W-1:0]    m_tdata;
    wire            m_tvalid, m_tlast;
    wire [VW-1:0]   m_tvbits;
    reg             m_tready;

    bit_packer #(.N(N), .L(L), .W(W), .MSB_FIRST(MSB_FIRST), .MERGE_PIPE(MERGE_PIPE),
                 .FIFO_AW(FIFO_AW)) dut (
        .clk(clk), .rst(rst),
        .s_tdata(s_cur[N*L-1:0]), .s_tlen(s_cur[N*L +: N*LW]),
        .s_tvalid(s_tvalid), .s_tready(s_tready), .s_tlast(s_cur[IW-1]),
        .m_tdata(m_tdata), .m_tvalid(m_tvalid), .m_tready(m_tready),
        .m_tlast(m_tlast), .m_tvbits(m_tvbits)
    );

    integer sd_in, sd_out, fd, bi, errors;
    integer cyc, n_acc, n_out, first_acc, last_acc, first_out, last_out, in_stall, out_idle;
    reg     started_in, started_out;
    reg     p_valid, p_ready, p_last;
    reg [W-1:0]  p_data;
    reg [VW-1:0] p_vbits;

    function integer pct;
        input integer r;
        begin
            pct = (r & 32'h7fffffff) % 100;
        end
    endfunction

    initial begin
        $readmemh(IN_FILE, beats);
        fd = $fopen(OUT_FILE, "w");
        sd_in = SEED; sd_out = SEED + 12345;
        bi = 0; errors = 0; cyc = 0;
        n_acc = 0; n_out = 0; first_acc = 0; last_acc = 0; first_out = 0; last_out = 0;
        in_stall = 0; out_idle = 0; started_in = 1'b0; started_out = 1'b0;
        s_tvalid = 1'b0; m_tready = 1'b0; p_valid = 1'b0; p_ready = 1'b0;
        repeat (4) @(posedge clk);
        rst <= 1'b0;
    end

    // input driver
    always @(posedge clk) begin
        if (!rst) begin
            if (s_tvalid && s_tready) s_tvalid <= 1'b0;
            if ((!s_tvalid || s_tready) && bi < NBEATS && pct($random(sd_in)) >= GAP_PCT) begin
                s_tvalid <= 1'b1;
                s_cur    <= beats[bi];
                bi       <= bi + 1;
            end
        end
    end

    // output sink
    always @(posedge clk) begin
        if (rst) m_tready <= 1'b0;
        else     m_tready <= (pct($random(sd_out)) >= STALL_PCT);
    end

    // monitor, protocol check and counters
    always @(posedge clk) begin
        cyc <= cyc + 1;
        if (!rst) begin
            if (s_tvalid && s_tready) begin
                if (!started_in) first_acc <= cyc;
                started_in <= 1'b1;
                last_acc   <= cyc;
                n_acc      <= n_acc + 1;
            end
            if (started_in && n_acc < NBEATS && s_tvalid && !s_tready) in_stall <= in_stall + 1;
            if (m_tvalid && m_tready) begin
                $fdisplay(fd, "%h", {m_tlast, m_tvbits, m_tdata});
                if (!started_out) first_out <= cyc;
                started_out <= 1'b1;
                last_out    <= cyc;
                n_out       <= n_out + 1;
            end
            if (started_out && n_out < NWORDS && !m_tvalid) out_idle <= out_idle + 1;
            // a waiting output must not change
            if (p_valid && !p_ready) begin
                if (!m_tvalid || m_tdata !== p_data || m_tlast !== p_last || m_tvbits !== p_vbits) begin
                    $display("ERROR: output changed while waiting for m_tready at %0t", $time);
                    errors = errors + 1;
                end
            end
            p_valid <= m_tvalid; p_ready <= m_tready;
            p_data  <= m_tdata;  p_last  <= m_tlast; p_vbits <= m_tvbits;
        end
    end

    // watchdog: cycles without any transfer
    integer wd;
    wire    progress = (s_tvalid && s_tready) || (m_tvalid && m_tready);
    always @(posedge clk) begin
        if (rst || progress) wd <= 0;
        else                 wd <= wd + 1;
    end

    // end of test
    initial begin
        wait (!rst);
        while (!(n_acc == NBEATS && n_out >= NWORDS)) begin
            @(posedge clk);
            if (wd > 5000) begin
                $display("FAIL: timeout, %0d/%0d beats in, %0d/%0d words out", n_acc, NBEATS, n_out, NWORDS);
                $fclose(fd);
                $finish;
            end
        end
        repeat (40) @(posedge clk);     // catch words that should not exist
        $fclose(fd);
        $display("STAT acc=%0d in_stall=%0d words=%0d out_idle=%0d first_acc=%0d last_acc=%0d first_out=%0d last_out=%0d",
                 n_acc, in_stall, n_out, out_idle, first_acc, last_acc, first_out, last_out);
        if (errors == 0 && n_out == NWORDS) $display("PASS");
        else $display("FAIL: %0d protocol errors, %0d words (expected %0d)", errors, n_out, NWORDS);
        $finish;
    end
endmodule

`default_nettype wire
