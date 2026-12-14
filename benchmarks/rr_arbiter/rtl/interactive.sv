// Drive before the active edge and report combinational handshake signals.
module interactive;
    parameter int N = 4, D = 4;
    logic clk = 0, rst, out_ready, out_valid;
    logic [N-1:0] in_valid, in_ready;
    logic [N*32-1:0] in_data;
    logic [31:0] out_data;
    logic [(N > 1 ? $clog2(N) : 1)-1:0] out_idx;
    logic [(D > 1 ? $clog2(D) : 1)-1:0] destination;
    router #(.N(N), .D(D)) dut(.*);
    initial begin
        while ($fscanf(32'h8000_0000, "%h %h %h %h", rst, in_valid, in_data, out_ready) == 4) begin
            #1;
            $display("%h %h %h %h %h", in_ready, out_valid, out_data, out_idx, destination);
            $fflush();
            clk = 1;
            #1;
            clk = 0;
        end
        $finish;
    end
endmodule
