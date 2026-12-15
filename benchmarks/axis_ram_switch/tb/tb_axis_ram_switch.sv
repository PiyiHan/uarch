`timescale 1ns / 1ps

// Self-checking verification testbench for axis_ram_switch.
// Covers:
//   1. Variable-length frames (1..19 bytes, including partial final-beat tkeep) across all (s, m) pairs.
//   2. Bad-frame atomic rollback & discard (DROP_BAD_FRAME=1, tuser=1 on tlast) + status_bad_frame telemetry.
//   3. 4-way simultaneous non-conflicting permutation packet streams + all-to-one contention with backpressure.
module tb_axis_ram_switch #(
    parameter int S_COUNT        = 4,
    parameter int M_COUNT        = 4,
    parameter int FIFO_DEPTH     = 128,
    parameter int CMD_FIFO_DEPTH = 16,
    parameter int S_DATA_WIDTH   = 16,
    parameter int M_DATA_WIDTH   = 16,
    parameter int S_KEEP_WIDTH   = S_DATA_WIDTH / 8,
    parameter int M_KEEP_WIDTH   = M_DATA_WIDTH / 8,
    parameter int S_ID_WIDTH     = 4,
    parameter int M_ID_WIDTH     = S_ID_WIDTH + $clog2(S_COUNT),
    parameter int M_DEST_WIDTH   = 1,
    parameter int S_DEST_WIDTH   = M_DEST_WIDTH + $clog2(M_COUNT),
    parameter int USER_WIDTH     = 1
);
    logic clk = 1'b0;
    logic rst = 1'b1;

    logic [S_COUNT*S_DATA_WIDTH-1:0] s_axis_tdata  = '0;
    logic [S_COUNT*S_KEEP_WIDTH-1:0] s_axis_tkeep  = '0;
    logic [S_COUNT-1:0]              s_axis_tvalid = '0;
    logic [S_COUNT-1:0]              s_axis_tready;
    logic [S_COUNT-1:0]              s_axis_tlast  = '0;
    logic [S_COUNT*S_ID_WIDTH-1:0]   s_axis_tid    = '0;
    logic [S_COUNT*S_DEST_WIDTH-1:0] s_axis_tdest  = '0;
    logic [S_COUNT*USER_WIDTH-1:0]   s_axis_tuser  = '0;

    logic [M_COUNT*M_DATA_WIDTH-1:0] m_axis_tdata;
    logic [M_COUNT*M_KEEP_WIDTH-1:0] m_axis_tkeep;
    logic [M_COUNT-1:0]              m_axis_tvalid;
    logic [M_COUNT-1:0]              m_axis_tready = '1;
    logic [M_COUNT-1:0]              m_axis_tlast;
    logic [M_COUNT*M_ID_WIDTH-1:0]   m_axis_tid;
    logic [M_COUNT*M_DEST_WIDTH-1:0] m_axis_tdest;
    logic [M_COUNT*USER_WIDTH-1:0]   m_axis_tuser;

    logic [S_COUNT-1:0]              status_overflow;
    logic [S_COUNT-1:0]              status_bad_frame;
    logic [S_COUNT-1:0]              status_good_frame;

    axis_ram_switch #(
        .FIFO_DEPTH(FIFO_DEPTH),
        .CMD_FIFO_DEPTH(CMD_FIFO_DEPTH),
        .SPEEDUP(0),
        .S_COUNT(S_COUNT),
        .M_COUNT(M_COUNT),
        .S_DATA_WIDTH(S_DATA_WIDTH),
        .S_KEEP_ENABLE(1),
        .S_KEEP_WIDTH(S_KEEP_WIDTH),
        .M_DATA_WIDTH(M_DATA_WIDTH),
        .M_KEEP_ENABLE(1),
        .M_KEEP_WIDTH(M_KEEP_WIDTH),
        .ID_ENABLE(1),
        .S_ID_WIDTH(S_ID_WIDTH),
        .M_ID_WIDTH(M_ID_WIDTH),
        .M_DEST_WIDTH(M_DEST_WIDTH),
        .S_DEST_WIDTH(S_DEST_WIDTH),
        .USER_ENABLE(1),
        .USER_WIDTH(USER_WIDTH),
        .DROP_BAD_FRAME(1),
        .DROP_WHEN_FULL(0),
        .UPDATE_TID(1),
        .ARB_TYPE_ROUND_ROBIN(1),
        .RAM_PIPELINE(2)
    ) dut (.*);

    always #5 clk = ~clk;

    int sim_cycles = 0;
    int good_pulses = 0;
    int bad_pulses  = 0;

    always @(posedge clk) begin
        sim_cycles <= sim_cycles + 1;
        if (!rst) begin
            good_pulses <= good_pulses + $countones(status_good_frame);
            bad_pulses  <= bad_pulses  + $countones(status_bad_frame);
            if (|status_overflow) $fatal(1, "Unexpected status_overflow: %b", status_overflow);
        end
    end

    function automatic logic [7:0] byte_val(input int src, input int dst, input int seq, input int idx);
        return 8'((src * 53 + dst * 19 + seq * 7 + idx) & 8'hFF);
    endfunction

    // Scoreboard queues per (src, dst): stores expected (seq, byte_len)
    int exp_seq_q [0:S_COUNT-1][0:M_COUNT-1][$];
    int exp_len_q [0:S_COUNT-1][0:M_COUNT-1][$];
    int total_rx_frames = 0;
    int total_exp_frames = 0;

    // Egress monitors with randomized/periodic backpressure
    for (genvar m = 0; m < M_COUNT; m++) begin : gen_sink
        // A stalled beat, including sidebands, must survive until accepted.
        assert property (@(posedge clk) disable iff (rst)
            m_axis_tvalid[m] && !m_axis_tready[m] |=> m_axis_tvalid[m] &&
            $stable({m_axis_tdata[m*M_DATA_WIDTH +: M_DATA_WIDTH],
                     m_axis_tkeep[m*M_KEEP_WIDTH +: M_KEEP_WIDTH], m_axis_tlast[m],
                     m_axis_tid[m*M_ID_WIDTH +: M_ID_WIDTH],
                     m_axis_tdest[m*M_DEST_WIDTH +: M_DEST_WIDTH],
                     m_axis_tuser[m*USER_WIDTH +: USER_WIDTH]}))
            else $fatal(1, "Egress %0d changed a stalled beat", m);
        int cur_byte_idx = 0;
        int active_src   = -1;
        int active_seq   = -1;
        int active_len   = 0;
        int lfsr         = 32'h1357_2468 ^ (m * 32'h1111);

        always @(posedge clk) begin
            if (rst) begin
                m_axis_tready[m] <= 1'b0;
                cur_byte_idx      = 0;
                active_src        = -1;
            end else begin
                lfsr = {lfsr[30:0], lfsr[31] ^ lfsr[21] ^ lfsr[1] ^ lfsr[0]};
                m_axis_tready[m] <= (lfsr[1:0] != 2'b00); // 75% ready

                if (m_axis_tvalid[m] && m_axis_tready[m]) begin
                    logic [M_ID_WIDTH-1:0]   rx_tid;
                    logic [M_DATA_WIDTH-1:0] rx_data;
                    logic [M_KEEP_WIDTH-1:0] rx_keep;
                    int                      src_port;
                    int                      seq_tag;

                    rx_tid   = m_axis_tid[m*M_ID_WIDTH +: M_ID_WIDTH];
                    rx_data  = m_axis_tdata[m*M_DATA_WIDTH +: M_DATA_WIDTH];
                    rx_keep  = m_axis_tkeep[m*M_KEEP_WIDTH +: M_KEEP_WIDTH];
                    src_port = int'(rx_tid >> S_ID_WIDTH);
                    seq_tag  = int'(rx_tid[S_ID_WIDTH-1:0]);

                    if (active_src == -1) begin
                        if (src_port < 0 || src_port >= S_COUNT || exp_seq_q[src_port][m].size() == 0)
                            $fatal(1, "Unexpected frame at egress %0d from src=%0d tid=%h", m, src_port, rx_tid);
                        active_src   = src_port;
                        active_seq   = exp_seq_q[src_port][m].pop_front();
                        active_len   = exp_len_q[src_port][m].pop_front();
                        cur_byte_idx = 0;
                        if ((active_seq & ((1 << S_ID_WIDTH) - 1)) != seq_tag)
                            $fatal(1, "TID sequence mismatch at egress %0d src=%0d exp_seq=%0d got_tag=%0d",
                                   m, src_port, active_seq, seq_tag);
                    end else if (src_port != active_src) begin
                        $fatal(1, "Frame interleaving on egress %0d: active_src=%0d new_src=%0d", m, active_src, src_port);
                    end

                    if (seq_tag != (active_seq & ((1 << S_ID_WIDTH) - 1)) ||
                        m_axis_tdest[m*M_DEST_WIDTH +: M_DEST_WIDTH] !== '0 ||
                        (m_axis_tlast[m] && m_axis_tuser[m*USER_WIDTH +: USER_WIDTH] !== '0))
                        $fatal(1, "Unexpected sideband at egress %0d seq=%0d expected=%0d dest=%h user=%h", m, seq_tag, active_seq, m_axis_tdest[m*M_DEST_WIDTH +: M_DEST_WIDTH], m_axis_tuser[m*USER_WIDTH +: USER_WIDTH]);
                    for (int b = 0; b < M_KEEP_WIDTH; b++) begin
                        if (rx_keep[b]) begin
                            logic [7:0] exp_b;
                            exp_b = byte_val(active_src, m, active_seq, cur_byte_idx);
                            if (rx_data[b*8 +: 8] !== exp_b)
                                $fatal(1, "Payload mismatch egress=%0d src=%0d seq=%0d byte=%0d exp=%h got=%h",
                                       m, active_src, active_seq, cur_byte_idx, exp_b, rx_data[b*8 +: 8]);
                            cur_byte_idx++;
                        end
                    end

                    if (m_axis_tlast[m]) begin
                        if (cur_byte_idx != active_len)
                            $fatal(1, "Frame length mismatch egress=%0d src=%0d exp=%0d got=%0d",
                                   m, active_src, active_len, cur_byte_idx);
                        active_src = -1;
                        total_rx_frames++;
                    end
                end
            end
        end
    end

    task automatic send_frame(
        input int s,
        input int m,
        input int seq,
        input int byte_len,
        input bit mark_bad
    );
        int beats;
        bit accepted;
        int timeout;
        beats = (byte_len + S_KEEP_WIDTH - 1) / S_KEEP_WIDTH;

        if (!mark_bad) begin
            exp_seq_q[s][m].push_back(seq);
            exp_len_q[s][m].push_back(byte_len);
            total_exp_frames++;
        end

        @(posedge clk);
        #1;
        for (int beat = 0; beat < beats; beat++) begin
            logic [S_DATA_WIDTH-1:0] d_word;
            logic [S_KEEP_WIDTH-1:0] k_word;
            d_word = '0;
            k_word = '0;
            for (int lane = 0; lane < S_KEEP_WIDTH; lane++) begin
                int b_idx = beat * S_KEEP_WIDTH + lane;
                if (b_idx < byte_len) begin
                    d_word[lane*8 +: 8] = byte_val(s, m, seq, b_idx);
                    k_word[lane]        = 1'b1;
                end
            end
            s_axis_tdata[s*S_DATA_WIDTH +: S_DATA_WIDTH] = d_word;
            s_axis_tkeep[s*S_KEEP_WIDTH +: S_KEEP_WIDTH] = k_word;
            s_axis_tid[s*S_ID_WIDTH +: S_ID_WIDTH]       = S_ID_WIDTH'(seq);
            s_axis_tdest[s*S_DEST_WIDTH +: S_DEST_WIDTH] = S_DEST_WIDTH'(m << M_DEST_WIDTH);
            s_axis_tlast[s]                              = (beat == beats - 1);
            s_axis_tuser[s*USER_WIDTH +: USER_WIDTH]     = (beat == beats - 1) && mark_bad ? 1'b1 : 1'b0;
            s_axis_tvalid[s]                             = 1'b1;

            timeout = 0;
            forever begin
                #8;
                accepted = s_axis_tready[s];
                @(posedge clk);
                #1;
                if (accepted) break;
                timeout++;
                if (timeout > 2000) $fatal(1, "TIMEOUT s_axis_tready port=%0d", s);
            end
        end
        s_axis_tvalid[s]                         = 1'b0;
        s_axis_tlast[s]                          = 1'b0;
        s_axis_tuser[s*USER_WIDTH +: USER_WIDTH] = '0;
    endtask

    int drain_wait;

    initial begin
        rst = 1'b1;
        repeat (6) @(posedge clk);
        #1;
        rst = 1'b0;
        repeat (2) @(posedge clk);

        // Phase 1: Variable-length frames (1, 2, 5, 11 bytes) + bad-frame drops across all ports
        for (int s = 0; s < S_COUNT; s++) begin
            for (int m = 0; m < M_COUNT; m++) begin
                int len = 1 + ((s * 3 + m * 5) % 13);
                send_frame(s, m, s * 8 + m + 1, len, 1'b0);
            end
            // Inject a bad frame (must be rolled back & dropped!) followed by a good frame
            send_frame(s, (s + 1) % M_COUNT, 15, 9, 1'b1);
            send_frame(s, (s + 2) % M_COUNT, 14, 7, 1'b0);
        end

        // Phase 2: 4-way concurrent multi-frame streams (permutation + hotspot mix)
        fork
            begin
                for (int k = 0; k < 8; k++)
                    send_frame(0, (k % 2 == 0) ? 1 : 0, k + 1, 8 + k, 1'b0);
            end
            begin
                for (int k = 0; k < 8; k++)
                    send_frame(1, (k % 2 == 0) ? 2 : 0, k + 1, 6 + k, 1'b0);
            end
            begin
                for (int k = 0; k < 8; k++)
                    send_frame(2, (k % 2 == 0) ? 3 : 0, k + 1, 10 + k, 1'b0);
            end
            begin
                for (int k = 0; k < 8; k++)
                    send_frame(3, 0, k + 1, 4 + k, 1'b0);
            end
        join

        // Wait for all frames to drain out of shared RAM
        drain_wait = 0;
        while (total_rx_frames < total_exp_frames) begin
            @(posedge clk);
            drain_wait++;
            if (drain_wait > 4000)
                $fatal(1, "Drain timeout: rx=%0d exp=%0d", total_rx_frames, total_exp_frames);
        end
        repeat (10) @(posedge clk);

        if (bad_pulses != S_COUNT)
            $fatal(1, "Expected %0d status_bad_frame pulses, got %0d", S_COUNT, bad_pulses);
        if (good_pulses != total_exp_frames)
            $fatal(1, "Expected %0d status_good_frame pulses, got %0d", total_exp_frames, good_pulses);

        $display("PASS cycles=%0d frames=%0d bad_dropped=%0d", sim_cycles, total_rx_frames, bad_pulses);
        $finish;
    end
endmodule
