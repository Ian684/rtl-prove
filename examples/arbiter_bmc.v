// Sequential 2-client arbiter with a latent mutual-exclusion bug after 3 grants
module arbiter_bmc (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       req0,
    input  wire       req1,
    output reg  [3:0] cnt,
    output reg        gnt0,
    output reg        gnt1
);
    // rtl-prove: assert !(gnt0 && gnt1)

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cnt  <= 4'd0;
            gnt0 <= 1'b0;
            gnt1 <= 1'b0;
        end else begin
            cnt <= cnt + 4'd1;
            if (cnt == 4'd3 && req0 && req1) begin
                // Subtle bug triggered only at cnt == 3 when both request
                gnt0 <= 1'b1;
                gnt1 <= 1'b1;
            end else if (req0) begin
                gnt0 <= 1'b1;
                gnt1 <= 1'b0;
            end else if (req1) begin
                gnt0 <= 1'b0;
                gnt1 <= 1'b1;
            end else begin
                gnt0 <= 1'b0;
                gnt1 <= 1'b0;
            end
        end
    end
endmodule
