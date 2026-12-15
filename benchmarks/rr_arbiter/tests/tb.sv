module tb #(
    parameter int N = 8,
    parameter int DATA_W = 32,
    localparam int IDX_W = N > 1 ? $clog2(N) : 1
);
    logic clk = 0;
    logic rst, ready;
    logic [N-1:0] input_valid, input_ready [3];
    logic [N*DATA_W-1:0] input_data;
    logic output_valid [3];
    logic [DATA_W-1:0] output_data [3];
    logic [IDX_W-1:0] output_idx [3];
    logic [N-1:0] expected_ready;
    logic expected_valid;
    logic [DATA_W-1:0] expected_data;
    logic [IDX_W-1:0] expected_idx;
    int fd, row, selected, cycle;
    string trace;

    for (genvar i = 0; i < 3; i++) begin : candidates
        rr_arbiter #(.N(N), .DATA_W(DATA_W), .PARALLEL(i == 1), .HOLD_WINNER(i != 2)) dut (
            .clk(clk), .rst(rst), .in_valid(input_valid), .in_ready(input_ready[i]),
            .in_data(input_data), .out_valid(output_valid[i]), .out_ready(ready),
            .out_data(output_data[i]), .out_idx(output_idx[i])
        );
    end

    `ifdef UARCH_CAPTURE
    `include "monitor.svh"
    `endif

    initial begin
        if (!$value$plusargs("trace=%s", trace) || !$value$plusargs("variant=%d", selected))
            $fatal(1, "expected +trace and +variant");
        fd = $fopen(trace, "r");
        if (fd == 0) $fatal(1, "cannot read trace");
        row = $fscanf(fd, "%h %h %h %h %h %h %h %h\n", rst, input_valid, input_data,
                      ready, expected_ready, expected_valid, expected_data, expected_idx);
        while (row == 8) begin
            #1;
            if ({input_ready[selected], output_valid[selected], output_data[selected], output_idx[selected]}
                !== {expected_ready, expected_valid, expected_data, expected_idx}) begin
                $display("MISMATCH cycle=%0d expected=%h/%h/%h/%h observed=%h/%h/%h/%h", cycle,
                         expected_ready, expected_valid, expected_data, expected_idx,
                         input_ready[selected], output_valid[selected], output_data[selected], output_idx[selected]);
                $finish;
            end
            clk = 1;
            #1;
            clk = 0;
            cycle++;
            row = $fscanf(fd, "%h %h %h %h %h %h %h %h\n", rst, input_valid, input_data,
                          ready, expected_ready, expected_valid, expected_data, expected_idx);
        end
        if (!$feof(fd)) $fatal(1, "invalid trace row");
        $display("PASS cycles=%0d", cycle);
        $finish;
    end
endmodule
