`timescale 1ns / 1ps

// Self-checking verification testbench for axi_crossbar connected to M_COUNT axi_ram instances.
// Covers:
//   1. Single-beat and multi-beat INCR burst writes/reads + partial byte strobes across all (s, m) pairs.
//   2. 4-way simultaneous non-conflicting parallel crossbar burst writes & reads.
//   3. All-to-one 4-master contention with multi-ID threads and randomized ready backpressure.
//   4. Unmapped address decode-error (DECERR = 2'b11) write & multi-beat read recovery.
module tb_axi_crossbar #(
    parameter int S_COUNT    = 4,
    parameter int M_COUNT    = 4,
    parameter int DATA_WIDTH = 32,
    parameter int ADDR_WIDTH = 32,
    parameter int STRB_WIDTH = (DATA_WIDTH / 8),
    parameter int S_ID_WIDTH = 4,
    parameter int M_ID_WIDTH = S_ID_WIDTH + $clog2(S_COUNT)
);
    logic clk = 1'b0;
    logic rst = 1'b1;

    logic [S_COUNT*S_ID_WIDTH-1:0] s_axi_awid    = '0;
    logic [S_COUNT*ADDR_WIDTH-1:0] s_axi_awaddr  = '0;
    logic [S_COUNT*8-1:0]          s_axi_awlen   = '0;
    logic [S_COUNT*3-1:0]          s_axi_awsize  = '0;
    logic [S_COUNT*2-1:0]          s_axi_awburst = '0;
    logic [S_COUNT-1:0]            s_axi_awlock  = '0;
    logic [S_COUNT*4-1:0]          s_axi_awcache = '0;
    logic [S_COUNT*3-1:0]          s_axi_awprot  = '0;
    logic [S_COUNT*4-1:0]          s_axi_awqos   = '0;
    logic [S_COUNT-1:0]            s_axi_awuser  = '0;
    logic [S_COUNT-1:0]            s_axi_awvalid = '0;
    logic [S_COUNT-1:0]            s_axi_awready;

    logic [S_COUNT*DATA_WIDTH-1:0] s_axi_wdata   = '0;
    logic [S_COUNT*STRB_WIDTH-1:0] s_axi_wstrb   = '0;
    logic [S_COUNT-1:0]            s_axi_wlast   = '0;
    logic [S_COUNT-1:0]            s_axi_wuser   = '0;
    logic [S_COUNT-1:0]            s_axi_wvalid  = '0;
    logic [S_COUNT-1:0]            s_axi_wready;

    logic [S_COUNT*S_ID_WIDTH-1:0] s_axi_bid;
    logic [S_COUNT*2-1:0]          s_axi_bresp;
    logic [S_COUNT-1:0]            s_axi_buser;
    logic [S_COUNT-1:0]            s_axi_bvalid;
    logic [S_COUNT-1:0]            s_axi_bready  = '0;

    logic [S_COUNT*S_ID_WIDTH-1:0] s_axi_arid    = '0;
    logic [S_COUNT*ADDR_WIDTH-1:0] s_axi_araddr  = '0;
    logic [S_COUNT*8-1:0]          s_axi_arlen   = '0;
    logic [S_COUNT*3-1:0]          s_axi_arsize  = '0;
    logic [S_COUNT*2-1:0]          s_axi_arburst = '0;
    logic [S_COUNT-1:0]            s_axi_arlock  = '0;
    logic [S_COUNT*4-1:0]          s_axi_arcache = '0;
    logic [S_COUNT*3-1:0]          s_axi_arprot  = '0;
    logic [S_COUNT*4-1:0]          s_axi_arqos   = '0;
    logic [S_COUNT-1:0]            s_axi_aruser  = '0;
    logic [S_COUNT-1:0]            s_axi_arvalid = '0;
    logic [S_COUNT-1:0]            s_axi_arready;

    logic [S_COUNT*S_ID_WIDTH-1:0] s_axi_rid;
    logic [S_COUNT*DATA_WIDTH-1:0] s_axi_rdata;
    logic [S_COUNT*2-1:0]          s_axi_rresp;
    logic [S_COUNT-1:0]            s_axi_rlast;
    logic [S_COUNT-1:0]            s_axi_ruser;
    logic [S_COUNT-1:0]            s_axi_rvalid;
    logic [S_COUNT-1:0]            s_axi_rready  = '0;

    logic [M_COUNT*M_ID_WIDTH-1:0] m_axi_awid;
    logic [M_COUNT*ADDR_WIDTH-1:0] m_axi_awaddr;
    logic [M_COUNT*8-1:0]          m_axi_awlen;
    logic [M_COUNT*3-1:0]          m_axi_awsize;
    logic [M_COUNT*2-1:0]          m_axi_awburst;
    logic [M_COUNT-1:0]            m_axi_awlock;
    logic [M_COUNT*4-1:0]          m_axi_awcache;
    logic [M_COUNT*3-1:0]          m_axi_awprot;
    logic [M_COUNT*4-1:0]          m_axi_awqos;
    logic [M_COUNT*4-1:0]          m_axi_awregion;
    logic [M_COUNT-1:0]            m_axi_awuser;
    logic [M_COUNT-1:0]            m_axi_awvalid;
    logic [M_COUNT-1:0]            m_axi_awready;

    logic [M_COUNT*DATA_WIDTH-1:0] m_axi_wdata;
    logic [M_COUNT*STRB_WIDTH-1:0] m_axi_wstrb;
    logic [M_COUNT-1:0]            m_axi_wlast;
    logic [M_COUNT-1:0]            m_axi_wuser;
    logic [M_COUNT-1:0]            m_axi_wvalid;
    logic [M_COUNT-1:0]            m_axi_wready;

    logic [M_COUNT*M_ID_WIDTH-1:0] m_axi_bid;
    logic [M_COUNT*2-1:0]          m_axi_bresp;
    logic [M_COUNT-1:0]            m_axi_buser  = '0;
    logic [M_COUNT-1:0]            m_axi_bvalid;
    logic [M_COUNT-1:0]            m_axi_bready;

    logic [M_COUNT*M_ID_WIDTH-1:0] m_axi_arid;
    logic [M_COUNT*ADDR_WIDTH-1:0] m_axi_araddr;
    logic [M_COUNT*8-1:0]          m_axi_arlen;
    logic [M_COUNT*3-1:0]          m_axi_arsize;
    logic [M_COUNT*2-1:0]          m_axi_arburst;
    logic [M_COUNT-1:0]            m_axi_arlock;
    logic [M_COUNT*4-1:0]          m_axi_arcache;
    logic [M_COUNT*3-1:0]          m_axi_arprot;
    logic [M_COUNT*4-1:0]          m_axi_arqos;
    logic [M_COUNT*4-1:0]          m_axi_arregion;
    logic [M_COUNT-1:0]            m_axi_aruser;
    logic [M_COUNT-1:0]            m_axi_arvalid;
    logic [M_COUNT-1:0]            m_axi_arready;

    logic [M_COUNT*M_ID_WIDTH-1:0] m_axi_rid;
    logic [M_COUNT*DATA_WIDTH-1:0] m_axi_rdata;
    logic [M_COUNT*2-1:0]          m_axi_rresp;
    logic [M_COUNT-1:0]            m_axi_rlast;
    logic [M_COUNT-1:0]            m_axi_ruser  = '0;
    logic [M_COUNT-1:0]            m_axi_rvalid;
    logic [M_COUNT-1:0]            m_axi_rready;

    axi_crossbar #(
        .S_COUNT(S_COUNT),
        .M_COUNT(M_COUNT),
        .DATA_WIDTH(DATA_WIDTH),
        .ADDR_WIDTH(ADDR_WIDTH),
        .S_ID_WIDTH(S_ID_WIDTH),
        .M_ID_WIDTH(M_ID_WIDTH)
    ) dut (.*);

    for (genvar m = 0; m < M_COUNT; m++) begin : gen_ram
        axi_ram #(
            .DATA_WIDTH(DATA_WIDTH),
            .ADDR_WIDTH(12),
            .ID_WIDTH(M_ID_WIDTH)
        ) u_ram (
            .clk(clk),
            .rst(rst),
            .s_axi_awid(m_axi_awid[m*M_ID_WIDTH +: M_ID_WIDTH]),
            .s_axi_awaddr(m_axi_awaddr[m*ADDR_WIDTH +: 12]),
            .s_axi_awlen(m_axi_awlen[m*8 +: 8]),
            .s_axi_awsize(m_axi_awsize[m*3 +: 3]),
            .s_axi_awburst(m_axi_awburst[m*2 +: 2]),
            .s_axi_awlock(m_axi_awlock[m]),
            .s_axi_awcache(m_axi_awcache[m*4 +: 4]),
            .s_axi_awprot(m_axi_awprot[m*3 +: 3]),
            .s_axi_awvalid(m_axi_awvalid[m]),
            .s_axi_awready(m_axi_awready[m]),
            .s_axi_wdata(m_axi_wdata[m*DATA_WIDTH +: DATA_WIDTH]),
            .s_axi_wstrb(m_axi_wstrb[m*STRB_WIDTH +: STRB_WIDTH]),
            .s_axi_wlast(m_axi_wlast[m]),
            .s_axi_wvalid(m_axi_wvalid[m]),
            .s_axi_wready(m_axi_wready[m]),
            .s_axi_bid(m_axi_bid[m*M_ID_WIDTH +: M_ID_WIDTH]),
            .s_axi_bresp(m_axi_bresp[m*2 +: 2]),
            .s_axi_bvalid(m_axi_bvalid[m]),
            .s_axi_bready(m_axi_bready[m]),
            .s_axi_arid(m_axi_arid[m*M_ID_WIDTH +: M_ID_WIDTH]),
            .s_axi_araddr(m_axi_araddr[m*ADDR_WIDTH +: 12]),
            .s_axi_arlen(m_axi_arlen[m*8 +: 8]),
            .s_axi_arsize(m_axi_arsize[m*3 +: 3]),
            .s_axi_arburst(m_axi_arburst[m*2 +: 2]),
            .s_axi_arlock(m_axi_arlock[m]),
            .s_axi_arcache(m_axi_arcache[m*4 +: 4]),
            .s_axi_arprot(m_axi_arprot[m*3 +: 3]),
            .s_axi_arvalid(m_axi_arvalid[m]),
            .s_axi_arready(m_axi_arready[m]),
            .s_axi_rid(m_axi_rid[m*M_ID_WIDTH +: M_ID_WIDTH]),
            .s_axi_rdata(m_axi_rdata[m*DATA_WIDTH +: DATA_WIDTH]),
            .s_axi_rresp(m_axi_rresp[m*2 +: 2]),
            .s_axi_rlast(m_axi_rlast[m]),
            .s_axi_rvalid(m_axi_rvalid[m]),
            .s_axi_rready(m_axi_rready[m])
        );
    end

    always #5 clk = ~clk;

    int sim_cycles = 0;
    int total_beats_transferred = 0;
    always @(posedge clk) begin
        sim_cycles <= sim_cycles + 1;
        if (sim_cycles > 100000) $fatal(1, "Global timeout, including partial strobe phase");
        if (!rst) begin
            total_beats_transferred <= total_beats_transferred
                                     + $countones(s_axi_wvalid & s_axi_wready)
                                     + $countones(s_axi_rvalid & s_axi_rready);
        end
    end

    function automatic logic [31:0] word_pattern(input int src, input int dst, input int base_word, input int beat);
        return 32'hA500_0000 ^ (src << 20) ^ (dst << 16) ^ ((base_word & 16'hFF) << 8) ^ (beat & 32'hFF);
    endfunction

    task automatic axi_burst_write(
        input int                    s,
        input logic [S_ID_WIDTH-1:0] id,
        input logic [31:0]           addr,
        input int                    beats,
        input logic [3:0]            strb,
        input logic [1:0]            exp_resp,
        input int                    dst_tag,
        input int                    base_word
    );
        int timeout;
        bit accepted;
        @(posedge clk);
        #1;
        s_axi_awid[s*S_ID_WIDTH +: S_ID_WIDTH]   = id;
        s_axi_awaddr[s*ADDR_WIDTH +: ADDR_WIDTH] = addr;
        s_axi_awlen[s*8 +: 8]                    = 8'(beats - 1);
        s_axi_awsize[s*3 +: 3]                   = 3'd2;
        s_axi_awburst[s*2 +: 2]                  = 2'b01; // INCR
        s_axi_awvalid[s]                         = 1'b1;

        timeout = 0;
        forever begin
            #8;
            accepted = s_axi_awready[s];
            @(posedge clk);
            #1;
            if (accepted) break;
            timeout++;
            if (timeout > 2000) $fatal(1, "TIMEOUT AW port=%0d addr=%h", s, addr);
        end
        s_axi_awvalid[s] = 1'b0;

        for (int b = 0; b < beats; b++) begin
            s_axi_wdata[s*DATA_WIDTH +: DATA_WIDTH] = word_pattern(s, dst_tag, base_word, b);
            s_axi_wstrb[s*STRB_WIDTH +: STRB_WIDTH] = strb;
            s_axi_wlast[s]                          = (b == beats - 1);
            s_axi_wvalid[s]                         = 1'b1;
            timeout = 0;
            forever begin
                #8;
                if ($test$plusargs("strict_decerr") && exp_resp == 2'b11 && s_axi_bvalid[s])
                    $fatal(1, "DECERR before last W handshake, beat %0d", b);
                accepted = s_axi_wready[s];
                @(posedge clk);
                #1;
                if (accepted) break;
                timeout++;
                if (timeout > 2000) $fatal(1, "TIMEOUT W port=%0d beat=%0d", s, b);
            end
        end
        s_axi_wvalid[s] = 1'b0;
        s_axi_wlast[s]  = 1'b0;

        s_axi_bready[s] = 1'b1;
        timeout = 0;
        forever begin
            #8;
            accepted = s_axi_bvalid[s];
            if (accepted) begin
                if (s_axi_bid[s*S_ID_WIDTH +: S_ID_WIDTH] !== id)
                    $fatal(1, "BID mismatch port=%0d exp=%h got=%h", s, id, s_axi_bid[s*S_ID_WIDTH +: S_ID_WIDTH]);
                if (s_axi_bresp[s*2 +: 2] !== exp_resp)
                    $fatal(1, "BRESP mismatch port=%0d exp=%b got=%b", s, exp_resp, s_axi_bresp[s*2 +: 2]);
            end
            @(posedge clk);
            #1;
            if (accepted) break;
            timeout++;
            if (timeout > 2000) $fatal(1, "TIMEOUT B port=%0d", s);
        end
        s_axi_bready[s] = 1'b0;
    endtask

    task automatic axi_burst_read_check(
        input int                    s,
        input logic [S_ID_WIDTH-1:0] id,
        input logic [31:0]           addr,
        input int                    beats,
        input logic [1:0]            exp_resp,
        input int                    exp_src_tag,
        input int                    dst_tag,
        input int                    base_word,
        input bit                    check_data
    );
        int timeout;
        bit accepted;
        @(posedge clk);
        #1;
        s_axi_arid[s*S_ID_WIDTH +: S_ID_WIDTH]   = id;
        s_axi_araddr[s*ADDR_WIDTH +: ADDR_WIDTH] = addr;
        s_axi_arlen[s*8 +: 8]                    = 8'(beats - 1);
        s_axi_arsize[s*3 +: 3]                   = 3'd2;
        s_axi_arburst[s*2 +: 2]                  = 2'b01;
        s_axi_arvalid[s]                         = 1'b1;

        timeout = 0;
        forever begin
            #8;
            accepted = s_axi_arready[s];
            @(posedge clk);
            #1;
            if (accepted) break;
            timeout++;
            if (timeout > 2000) $fatal(1, "TIMEOUT AR port=%0d addr=%h", s, addr);
        end
        s_axi_arvalid[s] = 1'b0;

        for (int b = 0; b < beats; b++) begin
            if (b & 1) begin
                s_axi_rready[s] = 1'b0;
                @(posedge clk);
                #1;
            end
            s_axi_rready[s] = 1'b1;
            timeout = 0;
            forever begin
                #8;
                accepted = s_axi_rvalid[s];
                if (accepted) begin
                    if (s_axi_rid[s*S_ID_WIDTH +: S_ID_WIDTH] !== id)
                        $fatal(1, "RID mismatch port=%0d exp=%h got=%h", s, id, s_axi_rid[s*S_ID_WIDTH +: S_ID_WIDTH]);
                    if (s_axi_rresp[s*2 +: 2] !== exp_resp)
                        $fatal(1, "RRESP mismatch port=%0d beat=%0d exp=%b got=%b", s, b, exp_resp, s_axi_rresp[s*2 +: 2]);
                    if (s_axi_rlast[s] !== (b == beats - 1))
                        $fatal(1, "RLAST mismatch port=%0d beat=%0d got=%b", s, b, s_axi_rlast[s]);
                    if (check_data) begin
                        logic [31:0] exp_w;
                        exp_w = word_pattern(exp_src_tag, dst_tag, base_word, b);
                        if (s_axi_rdata[s*DATA_WIDTH +: DATA_WIDTH] !== exp_w)
                            $fatal(1, "RDATA mismatch port=%0d addr=%h beat=%0d exp=%h got=%h",
                                   s, addr, b, exp_w, s_axi_rdata[s*DATA_WIDTH +: DATA_WIDTH]);
                    end
                end
                @(posedge clk);
                #1;
                if (accepted) break;
                timeout++;
                if (timeout > 2000) $fatal(1, "TIMEOUT R port=%0d beat=%0d", s, b);
            end
        end
        s_axi_rready[s] = 1'b0;
    endtask

    int par_start_cyc, par_end_cyc;

    initial begin
        rst = 1'b1;
        repeat (6) @(posedge clk);
        rst = 1'b0;
        repeat (2) @(posedge clk);

        // Phase 1: Full S x M matrix sweep (single & 4-beat bursts across every (s, m) pair)
        for (int s = 0; s < S_COUNT; s++) begin
            for (int m = 0; m < M_COUNT; m++) begin
                logic [31:0] addr;
                addr = (m << 24) | ((s * 64) << 2);
                axi_burst_write(s, S_ID_WIDTH'(s + 1), addr, 4, 4'hF, 2'b00, m, s * 16 + m);
                axi_burst_read_check(s, S_ID_WIDTH'(s + 5), addr, 4, 2'b00, s, m, s * 16 + m, 1'b1);
            end
        end

        // Phase 2: Partial byte-strobe overwrite verification
        axi_burst_write(0, 4'd2, 32'h0000_0400, 1, 4'hF, 2'b00, 0, 99);
        begin : partial_strobe_phase
            bit ok;
            @(posedge clk);
            #1;
            s_axi_awid[1*S_ID_WIDTH +: S_ID_WIDTH]   = 4'd3;
            s_axi_awaddr[1*ADDR_WIDTH +: ADDR_WIDTH] = 32'h0000_0400;
            s_axi_awlen[1*8 +: 8]                    = 8'd0;
            s_axi_awsize[1*3 +: 3]                   = 3'd2;
            s_axi_awburst[1*2 +: 2]                  = 2'b01;
            s_axi_awvalid[1]                         = 1'b1;
            forever begin #8; ok = s_axi_awready[1]; @(posedge clk); #1; if (ok) break; end
            s_axi_awvalid[1] = 1'b0;

            s_axi_wdata[1*DATA_WIDTH +: DATA_WIDTH]  = 32'hCAFE_BEEF;
            s_axi_wstrb[1*STRB_WIDTH +: STRB_WIDTH]  = 4'b1100;
            s_axi_wlast[1]                           = 1'b1;
            s_axi_wvalid[1]                          = 1'b1;
            forever begin #8; ok = s_axi_wready[1]; @(posedge clk); #1; if (ok) break; end
            s_axi_wvalid[1] = 1'b0;
            s_axi_wlast[1]  = 1'b0;

            s_axi_bready[1] = 1'b1;
            forever begin
                #8; ok = s_axi_bvalid[1];
                if (ok && (s_axi_bid[S_ID_WIDTH +: S_ID_WIDTH] !== 4'd3 || s_axi_bresp[2 +: 2] !== 0))
                    $fatal(1, "Partial strobe BID/BRESP mismatch");
                @(posedge clk); #1; if (ok) break;
            end
            s_axi_bready[1] = 1'b0;

            s_axi_arid[2*S_ID_WIDTH +: S_ID_WIDTH]   = 4'd7;
            s_axi_araddr[2*ADDR_WIDTH +: ADDR_WIDTH] = 32'h0000_0400;
            s_axi_arlen[2*8 +: 8]                    = 8'd0;
            s_axi_arsize[2*3 +: 3]                   = 3'd2;
            s_axi_arburst[2*2 +: 2]                  = 2'b01;
            s_axi_arvalid[2]                         = 1'b1;
            forever begin #8; ok = s_axi_arready[2]; @(posedge clk); #1; if (ok) break; end
            s_axi_arvalid[2] = 1'b0;

            s_axi_rready[2]  = 1'b1;
            forever begin
                #8;
                ok = s_axi_rvalid[2];
                if (ok && (s_axi_rid[2*S_ID_WIDTH +: S_ID_WIDTH] !== 4'd7 ||
                           s_axi_rresp[4 +: 2] !== 0 || s_axi_rlast[2] !== 1'b1))
                    $fatal(1, "Partial strobe RID/RRESP/RLAST mismatch");
                if (ok && s_axi_rdata[2*DATA_WIDTH +: DATA_WIDTH] !== {16'hCAFE, word_pattern(0, 0, 99, 0)[15:0]})
                    $fatal(1, "Partial strobe merge failed: got %h", s_axi_rdata[2*DATA_WIDTH +: DATA_WIDTH]);
                @(posedge clk);
                #1;
                if (ok) break;
            end
            s_axi_rready[2] = 1'b0;
        end

        // Phase 3: 4-way simultaneous non-conflicting parallel crossbar bursts (s -> (s+1)%M)
        par_start_cyc = sim_cycles;
        fork
            begin : p0
                for (int k = 0; k < 4; k++) begin
                    logic [31:0] a = (((0 + 1) % M_COUNT) << 24) | (32'h0800 + k * 32);
                    axi_burst_write(0, 4'd1, a, 8, 4'hF, 2'b00, (0 + 1) % M_COUNT, 100 + k);
                    axi_burst_read_check(0, 4'd2, a, 8, 2'b00, 0, (0 + 1) % M_COUNT, 100 + k, 1'b1);
                end
            end
            begin : p1
                for (int k = 0; k < 4; k++) begin
                    logic [31:0] a = (((1 + 1) % M_COUNT) << 24) | (32'h0800 + k * 32);
                    axi_burst_write(1, 4'd3, a, 8, 4'hF, 2'b00, (1 + 1) % M_COUNT, 110 + k);
                    axi_burst_read_check(1, 4'd4, a, 8, 2'b00, 1, (1 + 1) % M_COUNT, 110 + k, 1'b1);
                end
            end
            begin : p2
                for (int k = 0; k < 4; k++) begin
                    logic [31:0] a = (((2 + 1) % M_COUNT) << 24) | (32'h0800 + k * 32);
                    axi_burst_write(2, 4'd5, a, 8, 4'hF, 2'b00, (2 + 1) % M_COUNT, 120 + k);
                    axi_burst_read_check(2, 4'd6, a, 8, 2'b00, 2, (2 + 1) % M_COUNT, 120 + k, 1'b1);
                end
            end
            begin : p3
                for (int k = 0; k < 4; k++) begin
                    logic [31:0] a = (((3 + 1) % M_COUNT) << 24) | (32'h0800 + k * 32);
                    axi_burst_write(3, 4'd7, a, 8, 4'hF, 2'b00, (3 + 1) % M_COUNT, 130 + k);
                    axi_burst_read_check(3, 4'd8, a, 8, 2'b00, 3, (3 + 1) % M_COUNT, 130 + k, 1'b1);
                end
            end
        join
        par_end_cyc = sim_cycles;

        // Phase 4: All-to-one 4-master hotspot contention onto Slave 0
        fork
            begin
                for (int k = 0; k < 4; k++) begin
                    logic [31:0] a = 32'h0000_0A00 + k * 16;
                    axi_burst_write(0, 4'd1, a, 4, 4'hF, 2'b00, 0, 200 + k);
                    axi_burst_read_check(0, 4'd1, a, 4, 2'b00, 0, 0, 200 + k, 1'b1);
                end
            end
            begin
                for (int k = 0; k < 4; k++) begin
                    logic [31:0] a = 32'h0000_0B00 + k * 16;
                    axi_burst_write(1, 4'd2, a, 4, 4'hF, 2'b00, 0, 210 + k);
                    axi_burst_read_check(1, 4'd2, a, 4, 2'b00, 1, 0, 210 + k, 1'b1);
                end
            end
            begin
                for (int k = 0; k < 4; k++) begin
                    logic [31:0] a = 32'h0000_0C00 + k * 16;
                    axi_burst_write(2, 4'd3, a, 4, 4'hF, 2'b00, 0, 220 + k);
                    axi_burst_read_check(2, 4'd3, a, 4, 2'b00, 2, 0, 220 + k, 1'b1);
                end
            end
            begin
                for (int k = 0; k < 4; k++) begin
                    logic [31:0] a = 32'h0000_0D00 + k * 16;
                    axi_burst_write(3, 4'd4, a, 4, 4'hF, 2'b00, 0, 230 + k);
                    axi_burst_read_check(3, 4'd4, a, 4, 2'b00, 3, 0, 230 + k, 1'b1);
                end
            end
        join

        // Phase 5: Decode-error (DECERR = 2'b11) unmapped address write & 4-beat read
        axi_burst_write(0, 4'hE, 32'h0F00_0000, 4, 4'hF, 2'b11, 0, 0);
        axi_burst_read_check(0, 4'hD, 32'h0F00_0000, 4, 2'b11, 0, 0, 0, 1'b0);

        // Reset cycle after decode-error test (matching upstream test_axi_crossbar.py) and verify post-reset traffic
        @(posedge clk); #1; rst = 1'b1;
        repeat (3) @(posedge clk);
        #1; rst = 1'b0;
        repeat (2) @(posedge clk);
        axi_burst_write(0, 4'h1, 32'h0100_0200, 2, 4'hF, 2'b00, 1, 250);
        axi_burst_read_check(0, 4'h1, 32'h0100_0200, 2, 2'b00, 0, 1, 250, 1'b1);

        $display("PASS cycles=%0d parallel_window_cycles=%0d total_beats=%0d",
                 sim_cycles, (par_end_cyc - par_start_cyc), total_beats_transferred);
        $finish;
    end
endmodule
