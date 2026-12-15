`timescale 1ns / 1ps

// Self-checking verification testbench for wormhole_router_2d (BaseJump STL bsg_wormhole_router)
// placed at interior coordinate (my_x = 1, my_y = 1) of a 4x4 2D mesh.
// Covers:
//   1. Every legal StrictXY turn across all 5 ports {P=0, W=1, E=2, N=3, S=4}.
//   2. Variable-length wormhole packets (1..6 flits, len=0..5) with intra-packet source bubbles
//      and downstream backpressure, verifying zero flit interleaving and stall stability.
//   3. 5-way simultaneous non-conflicting wormhole streams + multi-port contention onto local port P.
module tb_bsg_wormhole_router #(
    parameter int FLIT_WIDTH = 32,
    parameter int CORD_X_W   = 2,
    parameter int CORD_Y_W   = 2,
    parameter int LEN_WIDTH  = 3,
    localparam int DIRS      = 5
);
    localparam logic [CORD_X_W-1:0] MY_X = 2'd1;
    localparam logic [CORD_Y_W-1:0] MY_Y = 2'd1;
    localparam int HDR_META_W = CORD_X_W + CORD_Y_W + LEN_WIDTH; // 7 bits

    logic                       clk   = 1'b0;
    logic                       reset = 1'b1;
    logic [DIRS-1:0]            in_valid  = '0;
    logic [DIRS-1:0]            in_ready;
    logic [DIRS*FLIT_WIDTH-1:0] in_data   = '0;
    logic [DIRS-1:0]            out_valid;
    logic [DIRS-1:0]            out_ready = '0;
    logic [DIRS*FLIT_WIDTH-1:0] out_data;

    wormhole_router_2d #(
        .FLIT_WIDTH(FLIT_WIDTH),
        .CORD_X_W(CORD_X_W),
        .CORD_Y_W(CORD_Y_W),
        .LEN_WIDTH(LEN_WIDTH),
        .HOLD_ON_VALID(1'b1)
    ) dut (
        .clk_i(clk),
        .reset_i(reset),
        .my_x_i(MY_X),
        .my_y_i(MY_Y),
        .in_valid_i(in_valid),
        .in_ready_o(in_ready),
        .in_data_i(in_data),
        .out_valid_o(out_valid),
        .out_ready_i(out_ready),
        .out_data_o(out_data)
    );

    always #5 clk = ~clk;

    int sim_cycles = 0;
    always @(posedge clk) sim_cycles <= sim_cycles + 1;

    function automatic int expected_out_dir(input logic [1:0] dx, input logic [1:0] dy);
        if (dx < MY_X)      return 1; // W
        else if (dx > MY_X) return 2; // E
        else if (dy < MY_Y) return 3; // N
        else if (dy > MY_Y) return 4; // S
        else                return 0; // P
    endfunction

    localparam int MAX_Q = 2048;
    logic [FLIT_WIDTH-1:0] tx_flit_buf [0:DIRS-1][0:MAX_Q-1];
    logic [2:0]            tx_gap_buf  [0:DIRS-1][0:MAX_Q-1];
    int                    tx_head     [0:DIRS-1];
    int                    tx_tail     [0:DIRS-1];

    logic [FLIT_WIDTH-1:0] exp_flit_buf [0:DIRS*DIRS-1][0:MAX_Q-1];
    int                    exp_head     [0:DIRS*DIRS-1];
    int                    exp_tail     [0:DIRS*DIRS-1];

    int total_pkts_sent  = 0;
    int total_pkts_rcvd  = 0;
    int total_flits_rcvd = 0;

    task automatic push_tx(input int d, input logic [FLIT_WIDTH-1:0] f, input logic [2:0] g);
        tx_flit_buf[d][tx_tail[d]] = f;
        tx_gap_buf[d][tx_tail[d]]  = g;
        tx_tail[d]                 = tx_tail[d] + 1;
    endtask

    task automatic push_exp(input int s, input int o, input logic [FLIT_WIDTH-1:0] f);
        int idx = s * DIRS + o;
        exp_flit_buf[idx][exp_tail[idx]] = f;
        exp_tail[idx]                    = exp_tail[idx] + 1;
    endtask

    task automatic enqueue_packet(
        input int         in_dir,
        input logic [1:0] dest_x,
        input logic [1:0] dest_y,
        input int         body_len,
        input int         seq_id,
        input int         body_bubble
    );
        int out_dir = expected_out_dir(dest_x, dest_y);
        logic [FLIT_WIDTH-1:0] hdr_flit;

        hdr_flit = {3'(in_dir), 22'(seq_id), LEN_WIDTH'(body_len), dest_y, dest_x};
        push_tx(in_dir, hdr_flit, 3'd0);
        push_exp(in_dir, out_dir, hdr_flit);

        for (int b = 0; b < body_len; b++) begin
            logic [FLIT_WIDTH-1:0] b_flit;
            b_flit = {3'(in_dir), 5'(b + 1), 8'(out_dir), 16'(seq_id ^ (b * 16'h0101))};
            push_tx(in_dir, b_flit, (b == 0) ? 3'(body_bubble) : 3'd0);
            push_exp(in_dir, out_dir, b_flit);
        end
        total_pkts_sent++;
    endtask

    int active_owner [0:DIRS-1];
    int rem_body     [0:DIRS-1];
    logic [DIRS-1:0]       prev_v;
    logic [DIRS-1:0]       prev_r;
    logic [FLIT_WIDTH-1:0] prev_d [0:DIRS-1];
    logic [2:0]            gap_cnt [0:DIRS-1];
    logic [31:0]           bp_rng = 32'hA5A5_5A5A;

    task automatic run_until_drained(input int max_cycles);
        for (int d = 0; d < DIRS; d++) begin
            in_valid[d]     = 1'b0;
            gap_cnt[d]      = (tx_head[d] < tx_tail[d]) ? tx_gap_buf[d][tx_head[d]] : 3'd0;
            active_owner[d] = -1;
            rem_body[d]     = 0;
        end
        prev_v = '0;
        prev_r = '1;

        for (int c = 0; c < max_cycles; c++) begin
            #1;
            for (int d = 0; d < DIRS; d++) begin
                if (!in_valid[d] && (tx_head[d] < tx_tail[d])) begin
                    if (gap_cnt[d] == 0) begin
                        in_valid[d]                         = 1'b1;
                        in_data[d*FLIT_WIDTH +: FLIT_WIDTH] = tx_flit_buf[d][tx_head[d]];
                    end else begin
                        gap_cnt[d] = gap_cnt[d] - 3'd1;
                    end
                end
            end

            bp_rng = {bp_rng[30:0], bp_rng[31] ^ bp_rng[21] ^ bp_rng[1] ^ bp_rng[0]};
            for (int d = 0; d < DIRS; d++) begin
                out_ready[d] = ((bp_rng >> (d * 2)) & 2'b11) != 2'b00;
            end

            #8;
            for (int out_d = 0; out_d < DIRS; out_d++) begin
                logic [FLIT_WIDTH-1:0] obs_f = out_data[out_d*FLIT_WIDTH +: FLIT_WIDTH];
                if (prev_v[out_d] && !prev_r[out_d]) begin
                    if (!out_valid[out_d] || (obs_f !== prev_d[out_d]))
                        $fatal(1, "Stall stability violated on out_dir=%0d cycle=%0d", out_d, sim_cycles);
                end

                if (out_valid[out_d] && out_ready[out_d]) begin
                    int src_d, q_idx;
                    logic [FLIT_WIDTH-1:0] exp_f;
                    total_flits_rcvd++;
                    if (active_owner[out_d] == -1) begin
                        src_d = int'(obs_f[31:29]);
                        q_idx = src_d * DIRS + out_d;
                        if (src_d < 0 || src_d >= DIRS || exp_head[q_idx] >= exp_tail[q_idx])
                            $fatal(1, "Unexpected header on out=%0d from src=%0d flit=%h", out_d, src_d, obs_f);
                        exp_f = exp_flit_buf[q_idx][exp_head[q_idx]];
                        exp_head[q_idx] = exp_head[q_idx] + 1;
                        if (obs_f !== exp_f)
                            $fatal(1, "Header mismatch out=%0d src=%0d exp=%h got=%h", out_d, src_d, exp_f, obs_f);
                        rem_body[out_d] = int'(obs_f[HDR_META_W-1 : CORD_X_W + CORD_Y_W]);
                        if (rem_body[out_d] == 0) begin
                            total_pkts_rcvd++;
                        end else begin
                            active_owner[out_d] = src_d;
                        end
                    end else begin
                        src_d = active_owner[out_d];
                        q_idx = src_d * DIRS + out_d;
                        if (exp_head[q_idx] >= exp_tail[q_idx])
                            $fatal(1, "Unexpected extra body flit on out=%0d owner=%0d", out_d, src_d);
                        exp_f = exp_flit_buf[q_idx][exp_head[q_idx]];
                        exp_head[q_idx] = exp_head[q_idx] + 1;
                        if (obs_f !== exp_f)
                            $fatal(1, "Wormhole flit interleaving/corruption on out=%0d owner=%0d exp=%h got=%h",
                                   out_d, src_d, exp_f, obs_f);
                        rem_body[out_d]--;
                        if (rem_body[out_d] == 0) begin
                            active_owner[out_d] = -1;
                            total_pkts_rcvd++;
                        end
                    end
                end
                prev_d[out_d] = obs_f;
            end
            prev_v = out_valid;
            prev_r = out_ready;

            for (int d = 0; d < DIRS; d++) begin
                if (in_valid[d] && in_ready[d]) begin
                    tx_head[d] = tx_head[d] + 1;
                end
            end

            @(posedge clk);
            #1;
            for (int d = 0; d < DIRS; d++) begin
                if (in_valid[d]) begin
                    if (tx_head[d] >= tx_tail[d]) begin
                        in_valid[d] = 1'b0;
                    end else if (in_data[d*FLIT_WIDTH +: FLIT_WIDTH] != tx_flit_buf[d][tx_head[d]]) begin
                        if (tx_gap_buf[d][tx_head[d]] == 0) begin
                            in_valid[d]                         = 1'b1;
                            in_data[d*FLIT_WIDTH +: FLIT_WIDTH] = tx_flit_buf[d][tx_head[d]];
                        end else begin
                            in_valid[d] = 1'b0;
                            gap_cnt[d]  = tx_gap_buf[d][tx_head[d]] - 3'd1;
                        end
                    end
                end
            end

            if (total_pkts_rcvd == total_pkts_sent && (out_valid == '0)) begin
                bit rem = 1'b0;
                for (int d = 0; d < DIRS; d++) if (tx_head[d] < tx_tail[d]) rem = 1'b1;
                if (!rem) return;
            end
        end
        $fatal(1, "Wormhole drain timeout: sent=%0d rcvd=%0d", total_pkts_sent, total_pkts_rcvd);
    endtask

    initial begin
        reset = 1'b1;
        repeat (5) @(posedge clk);
        #1;
        reset = 1'b0;
        repeat (2) @(posedge clk);

        // Phase 1: Exhaustive legal StrictXY turn verification with multi-flit & single-flit packets
        // From P(0) -> P(1,1), W(0,1), E(2,1), N(1,0), S(1,2)
        enqueue_packet(0, 2'd1, 2'd1, 0, 1, 0);
        enqueue_packet(0, 2'd0, 2'd1, 3, 2, 2);
        enqueue_packet(0, 2'd3, 2'd2, 4, 3, 1);
        enqueue_packet(0, 2'd1, 2'd0, 2, 4, 0);
        enqueue_packet(0, 2'd1, 2'd3, 5, 5, 2);
        // From W(1) -> P(1,1), E(2,1), N(1,0), S(1,2)
        enqueue_packet(1, 2'd1, 2'd1, 2, 10, 1);
        enqueue_packet(1, 2'd3, 2'd0, 3, 11, 2);
        enqueue_packet(1, 2'd1, 2'd0, 1, 12, 0);
        enqueue_packet(1, 2'd1, 2'd2, 4, 13, 1);
        // From E(2) -> P(1,1), W(0,1), N(1,0), S(1,2)
        enqueue_packet(2, 2'd1, 2'd1, 3, 20, 2);
        enqueue_packet(2, 2'd0, 2'd3, 2, 21, 0);
        enqueue_packet(2, 2'd1, 2'd0, 4, 22, 1);
        enqueue_packet(2, 2'd1, 2'd3, 1, 23, 0);
        // From N(3) -> P(1,1), S(1,3)
        enqueue_packet(3, 2'd1, 2'd1, 5, 30, 3);
        enqueue_packet(3, 2'd1, 2'd3, 2, 31, 0);
        // From S(4) -> P(1,1), N(1,0)
        enqueue_packet(4, 2'd1, 2'd1, 3, 40, 2);
        enqueue_packet(4, 2'd1, 2'd0, 4, 41, 1);
        run_until_drained(2000);

        // Phase 2: 5-way simultaneous non-conflicting full-bandwidth wormhole streams
        // P->W(0,1), W->E(3,1), E->S(1,3), N->P(1,1), S->N(1,0)
        for (int k = 0; k < 20; k++) begin
            enqueue_packet(0, 2'd0, 2'd1, 3, 100 + k, 0);
            enqueue_packet(1, 2'd3, 2'd1, 3, 200 + k, 0);
            enqueue_packet(2, 2'd1, 2'd3, 3, 300 + k, 0);
            enqueue_packet(3, 2'd1, 2'd1, 3, 400 + k, 0);
            enqueue_packet(4, 2'd1, 2'd0, 3, 500 + k, 0);
        end
        run_until_drained(3000);

        // Phase 3: Heavy 5-to-1 contention onto local ejection port P (1,1) with intra-packet bubbles
        for (int k = 0; k < 12; k++) begin
            for (int d = 0; d < DIRS; d++) begin
                enqueue_packet(d, 2'd1, 2'd1, (k % 5), 700 + d * 32 + k, (d + k) % 3);
            end
        end
        run_until_drained(4000);

        $display("PASS cycles=%0d packets=%0d flits=%0d", sim_cycles, total_pkts_rcvd, total_flits_rcvd);
        $finish;
    end
endmodule
