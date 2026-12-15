`timescale 1ns / 1ps

// Self-checking verification testbench adapted from upstream ETH Zurich cc_stream_omega_net_tb.sv
// for standalone execution on Verilator.
// Tests an 8x8 Radix-2 3-stage Omega network under:
//   1. Non-conflicting permutation traffic (bit-reversal & shift permutations).
//   2. Hotspot all-to-one contention with heavy downstream backpressure & AXI stall stability monitoring.
//   3. 2,000+ randomized concurrent transactions across all 8 inputs/outputs verifying per-(inp, out)
//      FIFO ordering and idx_o origin tracking.
module tb_pulp_omega_net #(
    parameter int unsigned NumInp    = 8,
    parameter int unsigned NumOut    = 8,
    parameter int unsigned Radix     = 2,
    parameter int unsigned DataWidth = 32,
    parameter bit          SpillReg  = 1'b1
);
    localparam int unsigned SelWidth = (NumOut > 1) ? $clog2(NumOut) : 1;
    localparam int unsigned IdxWidth = (NumInp > 1) ? $clog2(NumInp) : 1;

    typedef logic [DataWidth-1:0] payload_t;
    typedef logic [SelWidth-1:0]  sel_t;
    typedef logic [IdxWidth-1:0]  idx_t;

    logic                   clk     = 1'b0;
    logic                   rst_n   = 1'b0;
    payload_t [NumInp-1:0]  inp_data  = '0;
    sel_t     [NumInp-1:0]  out_sel   = '0;
    logic     [NumInp-1:0]  inp_valid = '0;
    logic     [NumInp-1:0]  inp_ready;

    payload_t [NumOut-1:0]  out_data;
    idx_t     [NumOut-1:0]  out_idx;
    logic     [NumOut-1:0]  out_valid;
    logic     [NumOut-1:0]  out_ready = '0;

    cc_stream_omega_net #(
        .NumInp(NumInp),
        .NumOut(NumOut),
        .Radix(Radix),
        .DataWidth(DataWidth),
        .SpillReg(SpillReg),
        .ExtPrio(1'b0),
        .AxiVldRdy(1'b1),
        .LockIn(1'b1)
    ) dut (
        .clk_i(clk),
        .rst_ni(rst_n),
        .clr_i(1'b0),
        .clr_arb_i(1'b0),
        .rr_i('0),
        .data_i(inp_data),
        .sel_i(out_sel),
        .valid_i(inp_valid),
        .ready_o(inp_ready),
        .data_o(out_data),
        .idx_o(out_idx),
        .valid_o(out_valid),
        .ready_i(out_ready)
    );

    always #5 clk = ~clk;

    int sim_cycles = 0;
    always @(posedge clk) sim_cycles <= sim_cycles + 1;

    // Scoreboard queues per (src, dst), matching upstream cc_stream_omega_net_tb.sv
    payload_t exp_fifo [0:NumInp-1][0:NumOut-1][$];
    int total_sent = 0;
    int total_rcvd = 0;

    // Outgoing transaction queues per input port
    typedef struct packed {
        sel_t     dst;
        payload_t data;
        logic [3:0] gap;
    } tx_item_t;
    tx_item_t tx_q [0:NumInp-1][$];

    // AXI stall stability shadow registers on egress
    logic     [NumOut-1:0] prev_valid = '0;
    logic     [NumOut-1:0] prev_ready = '0;
    payload_t [NumOut-1:0] prev_data  = '0;
    idx_t     [NumOut-1:0] prev_idx   = '0;

    logic [31:0] sink_rng = 32'h9E37_79B9;
    logic [3:0]  in_gap_cnt [0:NumInp-1];

    task automatic enqueue_tx(input int src, input int dst, input int seq, input int gap);
        tx_item_t item;
        item.dst  = sel_t'(dst);
        item.data = {8'(src), 8'(dst), 16'(seq)};
        item.gap  = 4'(gap);
        tx_q[src].push_back(item);
        total_sent++;
    endtask

    task automatic run_until_drained(input int max_cycles);
        for (int i = 0; i < NumInp; i++) begin
            inp_valid[i]  = 1'b0;
            in_gap_cnt[i] = (tx_q[i].size() > 0) ? tx_q[i][0].gap : 4'd0;
        end
        prev_valid = '0;
        prev_ready = '1;

        for (int c = 0; c < max_cycles; c++) begin
            bit [NumInp-1:0] accepted;
            #1;
            // Drive inputs maintaining strict AXI valid stability once asserted
            for (int i = 0; i < NumInp; i++) begin
                if (!inp_valid[i]) begin
                    if (tx_q[i].size() > 0) begin
                        if (in_gap_cnt[i] == 0) begin
                            inp_valid[i] = 1'b1;
                            inp_data[i]  = tx_q[i][0].data;
                            out_sel[i]   = tx_q[i][0].dst;
                        end else begin
                            in_gap_cnt[i] = in_gap_cnt[i] - 4'd1;
                        end
                    end
                end
            end

            // Randomize sink ready (75% ready)
            sink_rng = {sink_rng[30:0], sink_rng[31] ^ sink_rng[21] ^ sink_rng[1] ^ sink_rng[0]};
            for (int j = 0; j < NumOut; j++) begin
                out_ready[j] = ((sink_rng >> (j * 2)) & 2'b11) != 2'b00;
            end

            #8;
            // Queue accepted inputs first: a bypassed stage can also deliver this beat now.
            accepted = '0;
            for (int i = 0; i < NumInp; i++) begin
                if (inp_valid[i] && inp_ready[i]) begin
                    tx_item_t sent = tx_q[i].pop_front();
                    accepted[i] = 1'b1;
                    exp_fifo[i][int'(sent.dst)].push_back(sent.data);
                end
            end

            // Verify AXI egress stall stability & dequeue handshakes
            for (int j = 0; j < NumOut; j++) begin
                if (prev_valid[j] && !prev_ready[j]) begin
                    if (!out_valid[j] || (out_data[j] !== prev_data[j]) || (out_idx[j] !== prev_idx[j]))
                        $fatal(1, "Egress %0d violated AXI stall stability at cycle %0d", j, sim_cycles);
                end

                if (out_valid[j] && out_ready[j]) begin
                    int src_idx = int'(out_idx[j]);
                    payload_t exp_val;
                    if (src_idx < 0 || src_idx >= NumInp || exp_fifo[src_idx][j].size() == 0)
                        $fatal(1, "Unexpected output on port %0d from idx_o=%0d data=%h", j, src_idx, out_data[j]);
                    exp_val = exp_fifo[src_idx][j].pop_front();
                    if (out_data[j] !== exp_val)
                        $fatal(1, "Payload mismatch on out=%0d src=%0d exp=%h got=%h", j, src_idx, exp_val, out_data[j]);
                    if (out_data[j][31:24] !== 8'(src_idx))
                        $fatal(1, "Embedded index %0d != idx_o %0d", out_data[j][31:24], src_idx);
                    total_rcvd++;
                end
            end

            prev_valid = out_valid;
            prev_ready = out_ready;
            prev_data  = out_data;
            prev_idx   = out_idx;

            @(posedge clk);

            // Drop valid on inputs that handshook at posedge and load next gap
            #1;
            for (int i = 0; i < NumInp; i++) begin
                if (accepted[i]) begin
                    inp_valid[i]  = 1'b0;
                    in_gap_cnt[i] = (tx_q[i].size() > 0) ? tx_q[i][0].gap : 4'd0;
                end
            end

            if (total_rcvd == total_sent) begin
                bit any_pending = 1'b0;
                for (int i = 0; i < NumInp; i++) if (tx_q[i].size() > 0) any_pending = 1'b1;
                if (!any_pending && (out_valid == '0)) return;
            end
        end
        $fatal(1, "Drain timeout: sent=%0d rcvd=%0d", total_sent, total_rcvd);
    endtask

    logic [31:0] stim_rng = 32'hCAFE_1234;
    function automatic logic [31:0] rand32();
        stim_rng = {stim_rng[30:0], stim_rng[31] ^ stim_rng[21] ^ stim_rng[1] ^ stim_rng[0]};
        return stim_rng;
    endfunction

    initial begin
        rst_n = 1'b0;
        repeat (5) @(posedge clk);
        #1;
        rst_n = 1'b1;
        repeat (2) @(posedge clk);

        // Phase 1: Bit-reversal & cyclic shift permutations across all 8 inputs
        for (int s = 0; s < NumInp; s++) begin
            for (int k = 0; k < 16; k++) begin
                int bit_rev = ((s & 1) << 2) | (s & 2) | ((s >> 2) & 1);
                int dst = (k & 1) ? ((s + k) % NumOut) : (bit_rev % NumOut);
                enqueue_tx(s, dst, k, 0);
            end
        end
        run_until_drained(2000);

        // Phase 2: All-to-one hotspot contention onto output 0 and output NumOut-1
        for (int s = 0; s < NumInp; s++) begin
            for (int k = 0; k < 16; k++) begin
                enqueue_tx(s, (k & 1) ? (NumOut - 1) : 0, 100 + k, s % 2);
            end
        end
        run_until_drained(3000);

        // Phase 3: 2,048 randomized packets with random inter-packet gaps
        for (int s = 0; s < NumInp; s++) begin
            for (int k = 0; k < 256; k++) begin
                logic [31:0] r = rand32();
                enqueue_tx(s, int'(r[7:0]) % NumOut, 300 + k, int'(r[11:10]));
            end
        end
        run_until_drained(8000);

        $display("PASS cycles=%0d packets=%0d", sim_cycles, total_rcvd);
        $finish;
    end
endmodule
