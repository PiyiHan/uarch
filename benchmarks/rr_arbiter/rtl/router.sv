// Experimental shared DUT: the granted source selects its next destination.
module router #(
    parameter int N = 4, D = 4,
    localparam int IW = N > 1 ? $clog2(N) : 1,
    localparam int DW = D > 1 ? $clog2(D) : 1
) (
    input logic clk, rst, out_ready,
    input logic [N-1:0] in_valid,
    input logic [N*32-1:0] in_data,
    output logic [N-1:0] in_ready,
    output logic out_valid,
    output logic [31:0] out_data,
    output logic [IW-1:0] out_idx,
    output logic [DW-1:0] destination
);
    logic [DW-1:0] next_dest [N];
    rr_arbiter #(.N(N), .DATA_W(32)) arb(.*);
    assign destination = out_valid ? next_dest[out_idx] : '0;
    always_ff @(posedge clk) begin
        if (rst) begin
            for (int i=0; i<N; i++) next_dest[i] <= '0;
        end else if (out_valid && out_ready) begin
            next_dest[out_idx] <= destination == DW'(D-1) ? '0 : destination + 1'b1;
        end
    end
endmodule
