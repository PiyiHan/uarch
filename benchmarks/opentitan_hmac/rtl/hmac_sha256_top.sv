// SPDX-License-Identifier: Apache-2.0
// Streaming HMAC / SHA-256 subsystem top connecting OpenTitan prim_packer,
// prim_fifo_sync, hmac_core, and prim_sha2_32.

`include "prim_assert.sv"

module hmac_sha256_top import prim_sha2_pkg::*; #(
    parameter int unsigned MSG_FIFO_DEPTH = 16,
    parameter bit          MULTIMODE_EN   = 1'b0
) (
    input  logic          clk_i,
    input  logic          rst_ni,

    // Session configuration & control pulses
    input  logic          sha_en_i,
    input  logic          hmac_en_i,
    input  logic [511:0]  secret_key_i,
    input  logic          hash_start_i,
    input  logic          hash_process_i,
    input  logic          abort_i,

    // Big-endian streaming message input ([31:24] is first byte, msg_mask_i[3] its enable)
    input  logic          msg_valid_i,
    output logic          msg_ready_o,
    input  logic [31:0]   msg_data_i,
    input  logic [3:0]    msg_mask_i,

    // Status & 256-bit big-endian digest output (digest_o[255:224] = H0 .. digest_o[31:0] = H7)
    output logic          hash_done_o,
    output logic          idle_o,
    output logic [255:0]  digest_o
);
    function automatic logic [31:0] swap_bytes32(input logic [31:0] v);
        return {v[7:0], v[15:8], v[23:16], v[31:24]};
    endfunction

    logic [31:0] msg_mask_bits, packer_in_data, packer_in_mask;
    assign msg_mask_bits  = {{8{msg_mask_i[3]}}, {8{msg_mask_i[2]}}, {8{msg_mask_i[1]}}, {8{msg_mask_i[0]}}};
    assign packer_in_data = swap_bytes32(msg_data_i);
    assign packer_in_mask = swap_bytes32(msg_mask_bits);

    logic        packer_ready, reg_fifo_wvalid, packer_flush_done;
    logic [31:0] reg_fifo_wdata, reg_fifo_wmask;
    logic        hmac_fifo_wsel, hmac_fifo_wvalid, fifo_wready, fifo_wvalid;
    logic [3:0]  hmac_fifo_wdata_sel;

    assign msg_ready_o = sha_en_i && !hmac_fifo_wsel && packer_ready;

    prim_packer #(
        .InW(32),
        .OutW(32),
        .EnProtection(1'b0)
    ) u_packer (
        .clk_i(clk_i),
        .rst_ni(rst_ni),
        .valid_i(msg_valid_i && sha_en_i && !hmac_fifo_wsel),
        .data_i(packer_in_data),
        .mask_i(packer_in_mask),
        .ready_o(packer_ready),
        .valid_o(reg_fifo_wvalid),
        .data_o(reg_fifo_wdata),
        .mask_o(reg_fifo_wmask),
        .ready_i(fifo_wready && !hmac_fifo_wsel),
        .flush_i(hash_process_i || abort_i),
        .flush_done_o(packer_flush_done),
        .err_o()
    );

    logic process_pending_q, msg_flush_done;
    always_ff @(posedge clk_i or negedge rst_ni) begin
        if (!rst_ni) begin
            process_pending_q <= 1'b0;
        end else if (hash_process_i) begin
            process_pending_q <= 1'b1;
        end else if (packer_flush_done || abort_i) begin
            process_pending_q <= 1'b0;
        end
    end
    assign msg_flush_done = packer_flush_done && process_pending_q && !abort_i;

    logic [63:0] message_length_q;
    logic [5:0]  byte_bits;
    assign byte_bits = ({2'b0, msg_mask_i[3]} + {2'b0, msg_mask_i[2]}
                      + {2'b0, msg_mask_i[1]} + {2'b0, msg_mask_i[0]}) << 3;

    always_ff @(posedge clk_i or negedge rst_ni) begin
        if (!rst_ni) begin
            message_length_q <= 64'd0;
        end else if (hash_start_i || abort_i) begin
            message_length_q <= 64'd0;
        end else if (msg_valid_i && msg_ready_o) begin
            message_length_q <= message_length_q + {58'd0, byte_bits};
        end
    end

    sha_fifo32_t reg_fifo_wentry, fifo_wdata, fifo_rdata, shaf_rdata;
    assign reg_fifo_wentry.data = swap_bytes32(reg_fifo_wdata);
    assign reg_fifo_wentry.mask = {reg_fifo_wmask[0], reg_fifo_wmask[8], reg_fifo_wmask[16], reg_fifo_wmask[24]};

    sha_word64_t [7:0] sha_digest;
    assign fifo_wvalid = (hmac_fifo_wsel && fifo_wready) ? hmac_fifo_wvalid : reg_fifo_wvalid;

    always_comb begin
        fifo_wdata = reg_fifo_wentry;
        if (hmac_fifo_wsel) begin
            fifo_wdata = '{data: sha_digest[hmac_fifo_wdata_sel[2:0]][31:0], mask: 4'hF};
        end
    end

    logic fifo_rvalid, fifo_rready;
    prim_fifo_sync #(
        .Width($bits(sha_fifo32_t)),
        .Pass(1'b1),
        .Depth(MSG_FIFO_DEPTH),
        .NeverClears(1'b0)
    ) u_msg_fifo (
        .clk_i(clk_i),
        .rst_ni(rst_ni),
        .clr_i(abort_i),
        .wvalid_i(fifo_wvalid && sha_en_i),
        .wready_o(fifo_wready),
        .wdata_i(fifo_wdata),
        .depth_o(),
        .full_o(),
        .rvalid_o(fifo_rvalid),
        .rready_i(fifo_rready),
        .rdata_o(fifo_rdata),
        .err_o()
    );

    logic        sha_hash_start, sha_hash_continue, sha_hash_process, sha_hash_done;
    logic        shaf_rvalid, shaf_rready, hmac_core_idle, sha_core_idle;
    logic [63:0] sha_message_length;

    hmac_core u_hmac (
        .clk_i(clk_i),
        .rst_ni(rst_ni),
        .secret_key_i({secret_key_i, 512'd0}),
        .hmac_en_i(hmac_en_i),
        .digest_size_i(SHA2_256),
        .key_length_i(Key_512),
        .reg_hash_start_i(hash_start_i),
        .reg_hash_stop_i(1'b0),
        .reg_hash_continue_i(1'b0),
        .reg_hash_process_i(msg_flush_done),
        .abort_i(abort_i),
        .hash_done_o(hash_done_o),
        .sha_hash_start_o(sha_hash_start),
        .sha_hash_continue_o(sha_hash_continue),
        .sha_hash_process_o(sha_hash_process),
        .sha_hash_done_i(sha_hash_done),
        .sha_rvalid_o(shaf_rvalid),
        .sha_rdata_o(shaf_rdata),
        .sha_rready_i(shaf_rready),
        .fifo_rvalid_i(fifo_rvalid),
        .fifo_rdata_i(fifo_rdata),
        .fifo_rready_o(fifo_rready),
        .fifo_wsel_o(hmac_fifo_wsel),
        .fifo_wvalid_o(hmac_fifo_wvalid),
        .fifo_wdata_sel_o(hmac_fifo_wdata_sel),
        .fifo_wready_i(fifo_wready),
        .message_length_i(message_length_q),
        .sha_message_length_o(sha_message_length),
        .idle_o(hmac_core_idle)
    );

    prim_sha2_32 #(
        .MultimodeEn(MULTIMODE_EN)
    ) u_prim_sha2 (
        .clk_i(clk_i),
        .rst_ni(rst_ni),
        .wipe_secret_i(1'b0),
        .wipe_v_i(32'd0),
        .fifo_rvalid_i(shaf_rvalid),
        .fifo_rdata_i(shaf_rdata),
        .fifo_rready_o(shaf_rready),
        .sha_en_i(sha_en_i),
        .hash_start_i(sha_hash_start),
        .hash_stop_i(1'b0),
        .hash_continue_i(sha_hash_continue),
        .digest_mode_i(SHA2_256),
        .hash_process_i(sha_hash_process),
        .message_length_i(sha_message_length),
        .digest_i('0),
        .digest_we_i('0),
        .digest_o(sha_digest),
        .digest_on_blk_o(),
        .hash_running_o(),
        .hash_done_o(sha_hash_done),
        .idle_o(sha_core_idle)
    );

    assign idle_o = !reg_fifo_wvalid && !fifo_rvalid && hmac_core_idle && sha_core_idle;
    assign digest_o = {
        sha_digest[0][31:0], sha_digest[1][31:0], sha_digest[2][31:0], sha_digest[3][31:0],
        sha_digest[4][31:0], sha_digest[5][31:0], sha_digest[6][31:0], sha_digest[7][31:0]
    };
endmodule
