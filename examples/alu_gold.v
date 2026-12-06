// Behavioral 4-bit parameterized ALU reference model
module alu_gold #(
    parameter WIDTH = 4
) (
    input  wire [1:0]       op,
    input  wire [WIDTH-1:0] a,
    input  wire [WIDTH-1:0] b,
    output reg  [WIDTH-1:0] y,
    output wire             zero
);
    always @(*) begin
        case (op)
            2'd0: y = a + b;
            2'd1: y = a - b;
            2'd2: y = a ^ b;
            default: y = a & b;
        endcase
    end

    assign zero = (y == 4'h0);
endmodule
