module source(input logic clk, rst, ready, output logic valid, output logic [7:0] data);
    logic [7:0] count;
    logic pause;
    assign valid = !rst && !pause;
    assign data = count;
    always_ff @(posedge clk) begin
        if (rst) begin
            count <= 0;
            pause <= 0;
        end else begin
            pause <= 0;
            if (ready && valid) begin
                count <= count + 1'b1;
                pause <= count[1:0] == 3;
            end
        end
    end
endmodule
