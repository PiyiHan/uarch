module rr_arbiter #(
    parameter int N = 8,
    parameter int DATA_W = 32,
    parameter bit PARALLEL = 0,
    parameter bit HOLD_WINNER = 1,
    localparam int IDX_W = N > 1 ? $clog2(N) : 1
) (
    input  logic clk,
    input  logic rst,
    input  logic [N-1:0] in_valid,
    output logic [N-1:0] in_ready,
    input  logic [N*DATA_W-1:0] in_data,
    output logic out_valid,
    input  logic out_ready,
    output logic [DATA_W-1:0] out_data,
    output logic [IDX_W-1:0] out_idx
);
    logic [IDX_W-1:0] start_q, locked_idx_q, selected;
    logic locked_q, found;

    if (PARALLEL) begin : split_priority
        logic high_found, low_found;
        logic [IDX_W-1:0] high_idx, low_idx;
        always_comb begin
            high_found = 0;
            low_found = 0;
            high_idx = '0;
            low_idx = '0;
            for (int i = N-1; i >= 0; i--) begin
                if (in_valid[i]) begin
                    low_found = 1;
                    low_idx = IDX_W'(i);
                    if (i >= int'(start_q)) begin
                        high_found = 1;
                        high_idx = IDX_W'(i);
                    end
                end
            end
            found = high_found || low_found;
            selected = high_found ? high_idx : low_idx;
        end
    end else begin : cyclic_scan
        int index;
        always_comb begin
            found = 0;
            selected = '0;
            for (int offset = 0; offset < N; offset++) begin
                index = int'(start_q) + offset;
                if (index >= N) index = index - N;
                if (!found && in_valid[index]) begin
                    found = 1;
                    selected = IDX_W'(index);
                end
            end
        end
    end

    always_comb begin
        in_ready = '0;
        out_valid = 0;
        out_data = '0;
        out_idx = '0;
        if (!rst && (locked_q || found)) begin
            out_valid = 1;
            out_idx = locked_q ? locked_idx_q : selected;
            out_data = in_data[out_idx*DATA_W +: DATA_W];
            if (out_ready) in_ready[out_idx] = 1;
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            start_q <= '0;
            locked_idx_q <= '0;
            locked_q <= 0;
        end else if (out_valid) begin
            if (out_ready) begin
                start_q <= out_idx == IDX_W'(N-1) ? '0 : out_idx + 1'b1;
                locked_q <= 0;
            end else if (HOLD_WINNER) begin
                locked_idx_q <= out_idx;
                locked_q <= 1;
            end
        end
    end
endmodule
