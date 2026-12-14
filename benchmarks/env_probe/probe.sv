module probe;
  logic clk = 0, rst, ready, valid;
  logic [7:0] data;
  integer fd;
  source env(.*);
  initial begin
    rst = 1; ready = 0; #2; clk = 1; #2; clk = 0; #2;
    fd = $fopen("stim.txt", "r");
    if (fd == 0) $fatal(1, "missing stimulus");
    while ($fscanf(fd, "%d %d", rst, ready) == 2) begin
        #2; $display("SAMPLE %0d %0d %0d %0d", rst, ready, valid, data);
        clk = 1; #2; clk = 0; #2;
    end
    $finish;
  end
endmodule
