// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// tb_bit_unpacker
//   Feeds bit_unpacker with the words in IN_FILE and plays the consumer.
//   Every peek/consume transfer is written to OUT_FILE and compared with the
//   Python model by scripts/run_tests.py.
//
//   IN_FILE   one word per line, hex of {last, vbits, data}
//   OPS_FILE  CODE = 0: one consume length per line (hex)
//   OUT_FILE  one transfer per line: last avail window consumed (hex)
//
//   CODE = 0  the consumer takes the lengths of OPS_FILE in order.
//   CODE = 1  the consumer decodes the length from the window in the same
//             clock: a token is a PFX-bit prefix n followed by n payload bits,
//             and it takes PFX + n bits. This is the single-cycle
//             peek -> consume loop of a variable-length decoder.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module tb_bit_unpacker;
    parameter integer W         = 32;
    parameter integer PEEK      = 16;
    parameter integer MSB_FIRST = 1;
    parameter integer NWORDS    = 1;
    parameter integer NOPS      = 1;
    parameter integer CODE      = 0;
    parameter integer PFX       = 3;
    parameter integer GAP_PCT   = 0;
    parameter integer STALL_PCT = 0;
    parameter integer SEED      = 1;
    parameter IN_FILE  = "in.hex";
    parameter OPS_FILE = "ops.hex";
    parameter OUT_FILE = "out.hex";

    localparam integer VW = $clog2(W) + 1;
    localparam integer PW = $clog2(PEEK + 1);
    localparam integer IW = 1 + VW + W;

    reg clk = 1'b0;
    reg rst = 1'b1;
    always #5 clk = ~clk;

    reg  [IW-1:0]   words [0:NWORDS-1];
    reg  [PW-1:0]   ops   [0:NOPS-1];
    reg  [IW-1:0]   s_cur;
    reg             s_tvalid;
    wire            s_tready;
    wire [PEEK-1:0] peek_data;
    wire            peek_valid, peek_last;
    wire [PW-1:0]   peek_avail;
    reg             willing;

    integer sd_in, sd_out, fd, wi, oi, errors, cyc, idle, first_x, last_x;
    reg     started;

    // consumer: combinational answer in the same clock as the window
    wire [PW-1:0] pfx_val = (MSB_FIRST != 0) ? peek_data[PEEK-1 -: PFX] : peek_data[PFX-1:0];
    wire [PW-1:0] code_len = (peek_avail == 0) ? {PW{1'b0}} : pfx_val + PFX[PW-1:0];
    wire [PW-1:0] consume_len = (CODE != 0) ? code_len : ops[(oi < NOPS) ? oi : 0];
    wire          consume_en  = peek_valid && willing && (oi < NOPS);

    bit_unpacker #(.W(W), .PEEK(PEEK), .MSB_FIRST(MSB_FIRST)) dut (
        .clk(clk), .rst(rst),
        .s_tdata(s_cur[W-1:0]), .s_tvalid(s_tvalid), .s_tready(s_tready),
        .s_tlast(s_cur[IW-1]), .s_tvbits(s_cur[W +: VW]),
        .peek_data(peek_data), .peek_valid(peek_valid), .peek_avail(peek_avail),
        .peek_last(peek_last), .consume_len(consume_len), .consume_en(consume_en)
    );

    function integer pct;
        input integer r;
        begin
            pct = (r & 32'h7fffffff) % 100;
        end
    endfunction

    reg             p_wait;
    reg [PEEK-1:0]  p_data;
    reg [PW-1:0]    p_avail;
    reg             p_last;

    initial begin
        $readmemh(IN_FILE, words);
        if (CODE == 0) $readmemh(OPS_FILE, ops);
        fd = $fopen(OUT_FILE, "w");
        sd_in = SEED; sd_out = SEED + 777;
        wi = 0; oi = 0; errors = 0; cyc = 0; idle = 0; first_x = 0; last_x = 0;
        started = 1'b0; s_tvalid = 1'b0; willing = 1'b0; p_wait = 1'b0;
        repeat (4) @(posedge clk);
        rst <= 1'b0;
    end

    always @(posedge clk) begin
        if (!rst) begin
            if (s_tvalid && s_tready) s_tvalid <= 1'b0;
            if ((!s_tvalid || s_tready) && wi < NWORDS && pct($random(sd_in)) >= GAP_PCT) begin
                s_tvalid <= 1'b1;
                s_cur    <= words[wi];
                wi       <= wi + 1;
            end
        end
    end

    always @(posedge clk) begin
        if (rst) willing <= 1'b0;
        else     willing <= (pct($random(sd_out)) >= STALL_PCT);
    end

    always @(posedge clk) begin
        cyc <= cyc + 1;
        if (!rst) begin
            if (consume_en) begin
                $fdisplay(fd, "%h %h %h %h", peek_last, peek_avail, peek_data, consume_len);
                if (!started) first_x <= cyc;
                started <= 1'b1;
                last_x  <= cyc;
                oi      <= oi + 1;
            end
            if (started && oi < NOPS && !peek_valid) idle <= idle + 1;
            // a window that is not consumed must not change
            if (p_wait) begin
                if (!peek_valid || peek_data !== p_data || peek_avail !== p_avail || peek_last !== p_last) begin
                    $display("ERROR: window changed without a consume at %0t", $time);
                    errors = errors + 1;
                end
            end
            p_wait  <= peek_valid && !consume_en;
            p_data  <= peek_data; p_avail <= peek_avail; p_last <= peek_last;
        end
    end

    // watchdog: cycles without any transfer
    integer wd;
    wire    progress = (s_tvalid && s_tready) || consume_en;
    always @(posedge clk) begin
        if (rst || progress) wd <= 0;
        else                 wd <= wd + 1;
    end

    initial begin
        wait (!rst);
        while (oi < NOPS) begin
            @(posedge clk);
            if (wd > 5000) begin
                $display("FAIL: timeout, %0d/%0d words in, %0d/%0d transfers", wi, NWORDS, oi, NOPS);
                $fclose(fd);
                $finish;
            end
        end
        repeat (40) @(posedge clk);
        $fclose(fd);
        $display("STAT xfers=%0d idle=%0d first=%0d last=%0d words_in=%0d", oi, idle, first_x, last_x, wi);
        if (peek_valid) begin
            $display("ERROR: peek_valid still high after the last packet");
            errors = errors + 1;
        end
        if (wi != NWORDS || s_tvalid) begin
            $display("ERROR: not all input words were taken");
            errors = errors + 1;
        end
        if (errors == 0) $display("PASS");
        else $display("FAIL: %0d errors", errors);
        $finish;
    end
endmodule

`default_nettype wire
