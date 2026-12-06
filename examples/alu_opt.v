// Optimized/rewritten 4-bit parameterized ALU (two's complement subtraction & NOR-reduction zero)
module alu_opt #(
    parameter WIDTH = 4
) (
    input  wire [1:0]       op,
    input  wire [WIDTH-1:0] a,
    input  wire [WIDTH-1:0] b,
    output wire [WIDTH-1:0] y,
    output wire             zero
);
    wire [WIDTH-1:0] b_inv;
    wire [WIDTH-1:0] sum_sub;

    assign b_inv   = (op == 2'd1) ? ~b : b;
    assign sum_sub = a + b_inv + ((op == 2'd1) ? 4'h1 : 4'h0);
    assign y       = (op == 2'd0 || op == 2'd1) ? sum_sub :
                     (op == 2'd2) ? (a ^ b) : (a & b);
    assign zero    = !(|y);
endmodule
