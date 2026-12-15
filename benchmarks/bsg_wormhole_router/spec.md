# 2D Mesh Dimension-Order Wormhole Packet Router Specification (`wormhole_router_2d`)

## 1. Functional Summary

`wormhole_router_2d` is a parameterized 5-port (`{P, W, E, N, S}`) wormhole packet router for a 2D mesh Network-on-Chip (NoC). Multi-flit packets are routed deterministically using strict XY dimension-order routing (`StrictXY`: X dimension first, then Y dimension, then local port `P`). Once a packet header flit acquires an output port, wormhole circuit lock holds that input-to-output path exclusively until all trailing body flits of the packet have transferred, preventing flit interleaving even across intra-packet source bubbles and downstream backpressure stalls.

---

## 2. Top-Level Module Interface

```systemverilog
module wormhole_router_2d #(
    parameter int FLIT_WIDTH    = 32,
    parameter int CORD_X_W      = 2,
    parameter int CORD_Y_W      = 2,
    parameter int LEN_WIDTH     = 3,
    parameter bit HOLD_ON_VALID = 1'b1,
    // Derived constant (do not override)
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
```

### Parameter Constraints
- `CORD_X_W >= 1`, `CORD_Y_W >= 1`, `LEN_WIDTH >= 1`.
- `FLIT_WIDTH >= CORD_X_W + CORD_Y_W + LEN_WIDTH`.

---

## 3. Port Indexing, Packet Format, and Routing Rules

### 3.1 Directional Port Mapping & Packed Slicing
All 5 bidirectional links are indexed as follows:

| Port Index `d` | Direction | Mesh Axis | Packed Data Bit Slice |
| --- | --- | --- | --- |
| `0` | `P` | Local processor / tile | `[0*FLIT_WIDTH +: FLIT_WIDTH]` |
| `1` | `W` | West (`dest_x < my_x_i`) | `[1*FLIT_WIDTH +: FLIT_WIDTH]` |
| `2` | `E` | East (`dest_x > my_x_i`) | `[2*FLIT_WIDTH +: FLIT_WIDTH]` |
| `3` | `N` | North (`dest_y < my_y_i`) | `[3*FLIT_WIDTH +: FLIT_WIDTH]` |
| `4` | `S` | South (`dest_y > my_y_i`) | `[4*FLIT_WIDTH +: FLIT_WIDTH]` |

For each port `d` (`0 <= d < 5`):
- An ingress flit transfers on `posedge clk_i` iff `in_valid_i[d] && in_ready_o[d]`.
- An egress flit transfers on `posedge clk_i` iff `out_valid_o[d] && out_ready_i[d]`.

### 3.2 Wormhole Packet & Header Flit Encoding
- Each packet consists of **1 header flit** immediately followed on the same port by **`len` body flits**, for a total packet length of `len + 1` flits (`0 <= len < 2^LEN_WIDTH`). When `len == 0`, the packet consists solely of the single header flit.
- **Header Flit Bit Layout** (`flit[FLIT_WIDTH-1:0]`):
  - `flit[CORD_X_W - 1 : 0]` — `dest_x`: unsigned target X coordinate.
  - `flit[CORD_X_W + CORD_Y_W - 1 : CORD_X_W]` — `dest_y`: unsigned target Y coordinate.
  - `flit[CORD_X_W + CORD_Y_W + LEN_WIDTH - 1 : CORD_X_W + CORD_Y_W]` — `len`: unsigned count of trailing body flits.
  - `flit[FLIT_WIDTH - 1 : CORD_X_W + CORD_Y_W + LEN_WIDTH]` — upper header payload bits.
- **Body Flits**: All `FLIT_WIDTH` bits are opaque user payload.
- **Bit-Exact Preservation**: Neither header flits nor body flits are modified by the router; every flit emerges on `out_data_o` bit-for-bit identical to `in_data_i`.

### 3.3 Strict XY Dimension-Order Routing (`StrictXY`)
Given the router's static coordinates `(my_x_i, my_y_i)` and a packet header's `(dest_x, dest_y)` (unsigned comparisons):

1. If `dest_x < my_x_i` -> target output port is `W` (`1`).
2. Else if `dest_x > my_x_i` -> target output port is `E` (`2`).
3. Else if `dest_y < my_y_i` -> target output port is `N` (`3`).
4. Else if `dest_y > my_y_i` -> target output port is `S` (`4`).
5. Else (`dest_x == my_x_i && dest_y == my_y_i`) -> target output port is `P` (`0`).

Legal turn coverage required:
- From `P` (`0`): may route to `P` (`0`, local loopback), `W` (`1`), `E` (`2`), `N` (`3`), or `S` (`4`).
- From `W` (`1`): may route to `E` (`2`), `N` (`3`), `S` (`4`), or `P` (`0`).
- From `E` (`2`): may route to `W` (`1`), `N` (`3`), `S` (`4`), or `P` (`0`).
- From `N` (`3`): packets arriving on Y links already satisfy `dest_x == my_x_i`, so they route only to `S` (`4`) or `P` (`0`).
- From `S` (`4`): packets arriving on Y links already satisfy `dest_x == my_x_i`, so they route only to `N` (`3`) or `P` (`0`).

---

## 4. Cycle-Accurate Timing, Buffering & Flow-Control Rules

### 4.1 Synchronous Reset
- `reset_i` is an **active-high synchronous reset**: when `reset_i == 1'b1` at `posedge clk_i`, all input FIFOs, wormhole channel locks, body-flit counters, and round-robin arbitration pointers reset cleanly, and `out_valid_o` clears to `'0`.

### 4.2 Input Buffering & Full-Bandwidth Concurrency
- Each input direction buffers incoming flits (at least 2 flits deep so back-to-back streaming achieves 1 flit/cycle without bubble penalty) and breaks combinational loops between `out_ready_i` and `in_ready_o`.
- Up to 5 non-conflicting wormhole streams across the 5 ports can transfer concurrently at 1 flit/cycle per port.

### 4.3 Wormhole Channel Lock & Contention Arbitration
- An idle output port `out_d` arbitrates fairly using **round-robin** priority among all input ports whose head-of-line flit is a packet header targeting `out_d`.
- Once input `in_d` wins output `out_d` (or holds it when `HOLD_ON_VALID == 1'b1` upon asserting `out_valid_o[out_d]`), `out_d` remains **exclusively locked** to `in_d` until the header flit and all `len` body flits of that packet have handshook (`out_valid_o[out_d] && out_ready_i[out_d]`) on `posedge clk_i`.
- During an active multi-flit wormhole lock:
  - If `in_d` temporarily pauses (`in_valid_i[in_d] == 1'b0`, intra-packet bubble), `out_valid_o[out_d]` simply deasserts once buffered flits from `in_d` drain while preserving the lock for `in_d`'s remaining body flits; **no flit from any other input port may interleave**.
  - Once the final body flit handshakes (or immediately upon header handshake when `len == 0`), `out_d` releases the lock and advances round-robin priority so the next contending packet header can be granted on the very next cycle without losing throughput.

### 4.4 Output Stall Stability (`HOLD_ON_VALID`)
- When `HOLD_ON_VALID == 1'b1`, if `out_valid_o[out_d] == 1'b1` and `out_ready_i[out_d] == 1'b0` at `posedge clk_i`, then on the following cycle `out_valid_o[out_d]` **must remain `1'b1`** and `out_data_o[out_d*FLIT_WIDTH +: FLIT_WIDTH]` **must remain strictly unchanged** until `out_ready_i[out_d] == 1'b1`.
