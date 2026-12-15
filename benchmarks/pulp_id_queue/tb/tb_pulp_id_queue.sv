`timescale 1ns / 1ps

// Self-checking verification testbench adapted from upstream ETH Zurich cc_id_queue_tb.sv
// for standalone execution on Verilator without proprietary SV randomization libraries.
// Covers:
//   1. Capacity fill, full_o/empty_o flags, single-ID & multi-ID linked-list chaining.
//   2. Non-destructive peek (oup_pop_i=0) vs destructive pop (oup_pop_i=1), empty-ID lookup (oup_data_valid_o=0).
//   3. Masked content-addressable exists_* CAM queries (exact & wildcard bitmasks).
//   4. Simultaneous push + pop (FullBw=1), including full-capacity cell reuse and synchronous clr_i flush.
//   5. 2,500+ pseudo-random concurrent push / pop / peek / exists cycles verified against golden per-ID queues.
module tb_pulp_id_queue #(
    parameter int unsigned IdWidth  = 4,
    parameter int unsigned Capacity = 16,
    parameter bit          FullBw   = 1'b1,
    parameter bit          CutOupPopInpGnt = 1'b0
);
    localparam int unsigned N_IDS = 1 << IdWidth;
    typedef logic [IdWidth-1:0] id_t;
    typedef logic [31:0]        data_t;

    logic  clk   = 1'b0;
    logic  rst_n = 1'b0;
    logic  clr   = 1'b0;

    id_t   inp_id   = '0;
    data_t inp_data = '0;
    logic  inp_req  = 1'b0;
    logic  inp_gnt;

    data_t exists_data = '0;
    data_t exists_mask = '0;
    logic  exists_req  = 1'b0;
    logic  exists_out;
    logic  exists_gnt;

    id_t   oup_id  = '0;
    logic  oup_pop = 1'b0;
    logic  oup_req = 1'b0;
    data_t oup_data;
    logic  oup_data_valid;
    logic  oup_gnt;

    logic  full_out, empty_out;

    cc_id_queue #(
        .IdWidth(IdWidth),
        .Capacity(Capacity),
        .FullBw(FullBw),
        .CutOupPopInpGnt(CutOupPopInpGnt),
        .data_t(data_t)
    ) dut (
        .clk_i(clk),
        .rst_ni(rst_n),
        .clr_i(clr),
        .inp_id_i(inp_id),
        .inp_data_i(inp_data),
        .inp_req_i(inp_req),
        .inp_gnt_o(inp_gnt),
        .exists_data_i(exists_data),
        .exists_mask_i(exists_mask),
        .exists_req_i(exists_req),
        .exists_o(exists_out),
        .exists_gnt_o(exists_gnt),
        .oup_id_i(oup_id),
        .oup_pop_i(oup_pop),
        .oup_req_i(oup_req),
        .oup_data_o(oup_data),
        .oup_data_valid_o(oup_data_valid),
        .oup_gnt_o(oup_gnt),
        .full_o(full_out),
        .empty_o(empty_out)
    );

    always #5 clk = ~clk;

    int sim_cycles = 0;
    always @(posedge clk) sim_cycles <= sim_cycles + 1;

    // Golden reference model: per-ID FIFO queues
    data_t ref_q [0:N_IDS-1][$];
    int    total_count = 0;
    int    total_pushes = 0;
    int    total_pops   = 0;
    int    total_exists = 0;

    function automatic void ref_clear();
        for (int i = 0; i < N_IDS; i++) ref_q[i].delete();
        total_count = 0;
    endfunction

    function automatic bit ref_exists(input data_t val, input data_t mask);
        data_t target = val & mask;
        for (int id = 0; id < N_IDS; id++) begin
            for (int k = 0; k < ref_q[id].size(); k++) begin
                if ((ref_q[id][k] & mask) == target) return 1'b1;
            end
        end
        return 1'b0;
    endfunction

    // Step one clock cycle: apply inputs at +1ns, sample/verify combinational grants & outputs at +9ns, commit at posedge
    task automatic step_cycle(
        input logic  do_clr,
        input logic  do_inp,
        input id_t   id_in,
        input data_t data_in,
        input logic  do_oup,
        input id_t   id_out,
        input logic  do_pop,
        input logic  do_ex,
        input data_t ex_val,
        input data_t ex_msk
    );
        bit in_accepted, out_accepted, out_valid_s, ex_match_s;
        bit expected_in, expected_out, will_pop;
        data_t out_data_s;

        #1;
        clr         = do_clr;
        inp_req     = do_inp;
        inp_id      = id_in;
        inp_data    = data_in;
        oup_req     = do_oup;
        oup_id      = id_out;
        oup_pop     = do_pop;
        exists_req  = do_ex;
        exists_data = ex_val;
        exists_mask = ex_msk;

        #8;
        // Verify full/empty status flags
        if (empty_out !== (total_count == 0))
            $fatal(1, "cycle=%0d empty_o=%b expected=%b count=%0d", sim_cycles, empty_out, (total_count == 0), total_count);
        if (full_out !== (total_count == Capacity))
            $fatal(1, "cycle=%0d full_o=%b expected=%b count=%0d", sim_cycles, full_out, (total_count == Capacity), total_count);

        in_accepted  = inp_req && inp_gnt;
        out_accepted = oup_req && oup_gnt;
        out_valid_s  = oup_data_valid;
        out_data_s   = oup_data;
        ex_match_s   = exists_out;

        if (!do_clr) begin
            // Derive grants from the reference queues, never from the DUT's acceptance.
            expected_out = do_oup && (FullBw || !do_inp || total_count == Capacity);
            will_pop = expected_out && do_pop && ref_q[id_out].size() != 0;
            expected_in = total_count < Capacity || (FullBw && !CutOupPopInpGnt && will_pop);
            if (exists_gnt !== do_ex || (!do_ex && exists_out !== 1'b0))
                $fatal(1, "cycle=%0d exists handshake mismatch", sim_cycles);
            if (inp_gnt !== expected_in || oup_gnt !== expected_out)
                $fatal(1, "cycle=%0d push/pop grant mismatch", sim_cycles);
            if ((!expected_out || ref_q[id_out].size() == 0) &&
                (oup_data_valid !== 1'b0 || oup_data !== '0))
                $fatal(1, "cycle=%0d expected idle output", sim_cycles);
            if (do_ex) begin
                bit exp_ex = ref_exists(ex_val, ex_msk);
                if (ex_match_s !== exp_ex)
                    $fatal(1, "cycle=%0d EXISTS mismatch val=%h mask=%h exp=%b got=%b",
                           sim_cycles, ex_val, ex_msk, exp_ex, ex_match_s);
                total_exists++;
            end

            if (out_accepted) begin
                if (ref_q[id_out].size() > 0) begin
                    data_t exp_head = ref_q[id_out][0];
                    if (!out_valid_s)
                        $fatal(1, "cycle=%0d expected valid output for ID=%0d", sim_cycles, id_out);
                    if (out_data_s !== exp_head)
                        $fatal(1, "cycle=%0d DATA mismatch ID=%0d exp=%h got=%h", sim_cycles, id_out, exp_head, out_data_s);
                end else begin
                    if (out_valid_s)
                        $fatal(1, "cycle=%0d unexpected oup_data_valid_o=1 on empty ID=%0d", sim_cycles, id_out);
                end
            end
        end

        @(posedge clk);

        // Update golden model at clock edge
        if (do_clr) begin
            ref_clear();
        end else begin
            if (out_accepted && do_pop && ref_q[id_out].size() > 0) begin
                void'(ref_q[id_out].pop_front());
                total_count--;
                total_pops++;
            end
            if (in_accepted) begin
                if (total_count >= Capacity)
                    $fatal(1, "cycle=%0d overflow accepted beyond Capacity=%0d", sim_cycles, Capacity);
                ref_q[id_in].push_back(data_in);
                total_count++;
                total_pushes++;
            end
        end
    endtask

    logic [31:0] rng = 32'hC0DE_CAFE;
    function automatic logic [31:0] next_rand();
        rng = {rng[30:0], rng[31] ^ rng[21] ^ rng[1] ^ rng[0]};
        return rng;
    endfunction

    initial begin
        rst_n = 1'b0;
        repeat (4) @(posedge clk);
        #1;
        rst_n = 1'b1;
        @(posedge clk);

        // 1. Fill to exact Capacity across interleaved IDs, testing CAM exists & peek along the way
        for (int k = 0; k < Capacity; k++) begin
            step_cycle(1'b0, 1'b1, id_t'(k % 5), 32'h1000_0000 + k,
                       1'b0, '0, 1'b0,
                       1'b1, 32'h1000_0000 + (k > 0 ? k - 1 : 0), 32'hFFFF_FFFF);
        end

        // 2. At full capacity: test FullBw simultaneous push + pop reuse!
        step_cycle(1'b0, 1'b1, 4'd7, 32'hDEAD_0001,
                   1'b1, 4'd0, 1'b1,
                   1'b1, 32'h1000_0000, 32'hFFFF_FF00);

        // 3. Non-destructive peek followed by destructive pop on ID 7, and empty ID 15 lookup
        step_cycle(1'b0, 1'b0, '0, '0, 1'b1, 4'd7, 1'b0, 1'b0, '0, '0);
        step_cycle(1'b0, 1'b0, '0, '0, 1'b1, 4'd15, 1'b1, 1'b0, '0, '0);
        step_cycle(1'b0, 1'b0, '0, '0, 1'b1, 4'd7, 1'b1, 1'b0, '0, '0);

        // 4. Test mid-occupancy synchronous clear (clr_i = 1)
        step_cycle(1'b1, 1'b0, '0, '0, 1'b0, '0, 1'b0, 1'b0, '0, '0);
        step_cycle(1'b0, 1'b0, '0, '0, 1'b1, 4'd1, 1'b1, 1'b1, 32'h1000_0000, 32'hFFFF_0000);

        // 5. 2,500 cycles of randomized concurrent push / pop / peek / masked-exists stress
        for (int c = 0; c < 2500; c++) begin
            logic [31:0] r1 = next_rand();
            logic [31:0] r2 = next_rand();
            logic [31:0] r3 = next_rand();
            id_t         pick_out_id;

            // Bias oup_id toward occupied IDs 75% of the time so pops stay active
            pick_out_id = id_t'(r2[3:0]);
            if (total_count > 0 && r2[7:6] != 2'b00) begin
                for (int off = 0; off < N_IDS; off++) begin
                    id_t cand = id_t'((int'(r2[3:0]) + off) % N_IDS);
                    if (ref_q[cand].size() > 0) begin
                        pick_out_id = cand;
                        break;
                    end
                end
            end

            step_cycle(
                1'b0,
                (r1[1:0] != 2'b00),             // 75% push attempt
                id_t'(r1[7:4]),
                {16'hA500 | r1[23:16], 16'(c)},
                (r2[9:8] != 2'b00),             // 75% oup attempt
                pick_out_id,
                r2[10],                         // 50% pop vs 50% peek
                r3[0],                          // 50% masked exists query
                {16'hA500 | r3[23:16], r3[15:0]},
                r3[1] ? 32'hFFFF_0000 : 32'hFFFF_FFF0
            );
        end

        // 6. Drain all remaining entries across all IDs
        for (int id = 0; id < N_IDS; id++) begin
            while (ref_q[id].size() > 0) begin
                step_cycle(1'b0, 1'b0, '0, '0, 1'b1, id_t'(id), 1'b1, 1'b0, '0, '0);
            end
        end

        #1;
        if (!empty_out || total_count != 0)
            $fatal(1, "Queue not empty after full drain");

        $display("PASS cycles=%0d pushes=%0d pops=%0d exists_checks=%0d",
                 sim_cycles, total_pushes, total_pops, total_exists);
        $finish;
    end
endmodule
