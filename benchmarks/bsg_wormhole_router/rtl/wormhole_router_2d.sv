// SPDX-License-Identifier: BSD-3-Clause
// 2D 5-port ({P, W, E, N, S}) Dimension-Order Wormhole Router top wrapper
// around BaseJump STL bsg_wormhole_router with concrete default synthesis parameters.

`include "bsg_defines.sv"
`include "bsg_noc_links.svh"
`include "bsg_wormhole_router.svh"

module wormhole_router_2d #(
    parameter int FLIT_WIDTH    = 32,
    parameter int CORD_X_W      = 2,
    parameter int CORD_Y_W      = 2,
    parameter int LEN_WIDTH     = 3,
    parameter bit HOLD_ON_VALID = 1'b1,
    localparam int DIRS         = 5
) (
    input  logic                        clk_i,
    input  logic                        reset_i,
    input  logic [CORD_X_W-1:0]         my_x_i,
    input  logic [CORD_Y_W-1:0]         my_y_i,

    input  logic [DIRS-1:0]             in_valid_i,
    output logic [DIRS-1:0]             in_ready_o,
    input  logic [DIRS*FLIT_WIDTH-1:0]  in_data_i,

    output logic [DIRS-1:0]             out_valid_o,
    input  logic [DIRS-1:0]             out_ready_i,
    output logic [DIRS*FLIT_WIDTH-1:0]  out_data_o
);
    localparam int CORD_W = CORD_X_W + CORD_Y_W;
    localparam int cord_markers_pos_p [2:0] = '{CORD_W, CORD_X_W, 0};

    `declare_bsg_ready_and_link_sif_s(FLIT_WIDTH, link_sif_s);
    link_sif_s [DIRS-1:0] link_li, link_lo;

    for (genvar d = 0; d < DIRS; d++) begin : gen_links
        assign link_li[d].v             = in_valid_i[d];
        assign link_li[d].data          = in_data_i[d*FLIT_WIDTH +: FLIT_WIDTH];
        assign link_li[d].ready_and_rev = out_ready_i[d];

        assign in_ready_o[d]                        = link_lo[d].ready_and_rev;
        assign out_valid_o[d]                       = link_lo[d].v;
        assign out_data_o[d*FLIT_WIDTH +: FLIT_WIDTH] = link_lo[d].data;
    end

    bsg_wormhole_router #(
        .flit_width_p(FLIT_WIDTH),
        .dims_p(2),
        .cord_markers_pos_p(cord_markers_pos_p),
        .routing_matrix_p(bsg_wormhole_router_pkg::StrictXY),
        .reverse_order_p(0),
        .len_width_p(LEN_WIDTH),
        .hold_on_valid_p(HOLD_ON_VALID)
    ) u_router (
        .clk_i(clk_i),
        .reset_i(reset_i),
        .my_cord_i({my_y_i, my_x_i}),
        .link_i(link_li),
        .link_o(link_lo)
    );
endmodule
