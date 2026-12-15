# AXI4-Stream Store-and-Forward Shared-RAM Packet Switch Specification (`axis_ram_switch`)

## 1. Functional Summary

`axis_ram_switch` is a parameterized `S_COUNT × M_COUNT` store-and-forward AXI4-Stream packet switch. Incoming frames on each slave port (`s_axis_*`) are buffered completely inside per-input packet memory before being scheduled for transmission onto the target master port (`m_axis_*`), supporting frame-level bad-packet rollback, full-buffer packet dropping, data-width conversion, source-port `tid` tagging, and concurrent multi-port switching.

All multi-port buses pack port `k` (`0 <= k < S_COUNT` or `M_COUNT`) into bit slice `[k*FIELD_W +: FIELD_W]`.

---

## 2. Top-Level Module Interface

```verilog
module axis_ram_switch #
(
    parameter FIFO_DEPTH            = 4096,
    parameter CMD_FIFO_DEPTH        = 32,
    parameter SPEEDUP               = 0,
    parameter S_COUNT               = 4,
    parameter M_COUNT               = 4,
    parameter S_DATA_WIDTH          = 8,
    parameter S_KEEP_ENABLE         = (S_DATA_WIDTH>8),
    parameter S_KEEP_WIDTH          = ((S_DATA_WIDTH+7)/8),
    parameter M_DATA_WIDTH          = 8,
    parameter M_KEEP_ENABLE         = (M_DATA_WIDTH>8),
    parameter M_KEEP_WIDTH          = ((M_DATA_WIDTH+7)/8),
    parameter ID_ENABLE             = 0,
    parameter S_ID_WIDTH            = 8,
    parameter M_ID_WIDTH            = S_ID_WIDTH+$clog2(S_COUNT),
    parameter M_DEST_WIDTH          = 1,
    parameter S_DEST_WIDTH          = M_DEST_WIDTH+$clog2(M_COUNT),
    parameter USER_ENABLE           = 1,
    parameter USER_WIDTH            = 1,
    parameter USER_BAD_FRAME_VALUE  = 1'b1,
    parameter USER_BAD_FRAME_MASK   = 1'b1,
    parameter DROP_BAD_FRAME        = 0,
    parameter DROP_WHEN_FULL        = 0,
    parameter M_BASE                = 0,
    parameter M_TOP                 = 0,
    parameter M_CONNECT             = {M_COUNT{{S_COUNT{1'b1}}}},
    parameter UPDATE_TID            = 0,
    parameter ARB_TYPE_ROUND_ROBIN  = 1,
    parameter ARB_LSB_HIGH_PRIORITY = 1,
    parameter RAM_PIPELINE          = 2
)
(
    input  wire                             clk,
    input  wire                             rst,

    // AXI4-Stream slave inputs (S_COUNT packed ports)
    input  wire [S_COUNT*S_DATA_WIDTH-1:0]  s_axis_tdata,
    input  wire [S_COUNT*S_KEEP_WIDTH-1:0]  s_axis_tkeep,
    input  wire [S_COUNT-1:0]               s_axis_tvalid,
    output wire [S_COUNT-1:0]               s_axis_tready,
    input  wire [S_COUNT-1:0]               s_axis_tlast,
    input  wire [S_COUNT*S_ID_WIDTH-1:0]    s_axis_tid,
    input  wire [S_COUNT*S_DEST_WIDTH-1:0]  s_axis_tdest,
    input  wire [S_COUNT*USER_WIDTH-1:0]    s_axis_tuser,

    // AXI4-Stream master outputs (M_COUNT packed ports)
    output wire [M_COUNT*M_DATA_WIDTH-1:0]  m_axis_tdata,
    output wire [M_COUNT*M_KEEP_WIDTH-1:0]  m_axis_tkeep,
    output wire [M_COUNT-1:0]               m_axis_tvalid,
    input  wire [M_COUNT-1:0]               m_axis_tready,
    output wire [M_COUNT-1:0]               m_axis_tlast,
    output wire [M_COUNT*M_ID_WIDTH-1:0]    m_axis_tid,
    output wire [M_COUNT*M_DEST_WIDTH-1:0]  m_axis_tdest,
    output wire [M_COUNT*USER_WIDTH-1:0]    m_axis_tuser,

    // Per-input frame status pulses
    output wire [S_COUNT-1:0]               status_overflow,
    output wire [S_COUNT-1:0]               status_bad_frame,
    output wire [S_COUNT-1:0]               status_good_frame
);
```

---

## 3. Detailed Functional & Protocol Specification

### 3.1 Clocking, Reset, and AXI4-Stream Handshake
- **Clock & Reset**: Rising-edge `clk` with active-high synchronous `rst`. Reset clears all virtual packet buffers, command queues, and arbiter locks, driving `m_axis_tvalid = '0` and `status_* = '0`.
- **Handshake Stability**: Beats transfer on `posedge clk` when `tvalid && tready`. Once `m_axis_tvalid[m]` is asserted, `m_axis_tvalid[m]` and all enabled signals (`tdata`, `tkeep`, `tlast`, `tid`, `tdest`, `tuser`) on port `m` must remain unchanged until `m_axis_tready[m]` is sampled high.
- **Byte Lanes & Width Adaptation**:
  - Word size is `S_DATA_WIDTH / (S_KEEP_ENABLE ? S_KEEP_WIDTH : 1)` (typically 8 bits/byte) and matches `M_DATA_WIDTH / (M_KEEP_ENABLE ? M_KEEP_WIDTH : 1)`.
  - Valid bytes within a beat are packed contiguously from LSB lane `0` (`tdata[0 +: WORD_SIZE]`, `tkeep[0]`) upward. Partial `tkeep` masks (e.g., `2'b01` on `tlast` for odd-length frames on a 16-bit bus) preserve exact byte length across width adaptation (`S_DATA_WIDTH` <-> internal RAM width <-> `M_DATA_WIDTH`).

### 3.2 Destination Routing (`s_axis_tdest`) & Sideband Mapping
- Let `CL_M_COUNT = (M_COUNT > 1) ? $clog2(M_COUNT) : 1` and `CL_S_COUNT = (S_COUNT > 1) ? $clog2(S_COUNT) : 1`.
- **Default Routing (`M_BASE == 0`)**:
  - For `M_COUNT > 1`, target output index `m` is selected by the `CL_M_COUNT` most-significant bits of `s_axis_tdest` (`m = s_axis_tdest[S_DEST_WIDTH - 1 -: CL_M_COUNT]`); for `M_COUNT == 1`, `m = 0`.
  - The route from input `s` to output `m` is permitted iff `M_CONNECT[m*S_COUNT + s] == 1'b1`.
  - Outgoing `m_axis_tdest` carries the lower `M_DEST_WIDTH` bits of the frame's `s_axis_tdest`.
- **Range-Table Routing (`M_BASE != 0`)**:
  - Output `m` matches when `M_CONNECT[m*S_COUNT + s]` is set and `s_axis_tdest >= M_BASE[m*S_DEST_WIDTH +: S_DEST_WIDTH]` and (`M_TOP == 0` ? `s_axis_tdest == M_BASE[...]` : `s_axis_tdest <= M_TOP[m*S_DEST_WIDTH +: S_DEST_WIDTH]`).
- **Stream Identifier (`tid`)**:
  - When `ID_ENABLE == 0`: `m_axis_tid = '0`.
  - When `ID_ENABLE != 0` and `UPDATE_TID == 0`: `m_axis_tid` zero-extends/truncates the frame's `s_axis_tid`.
  - When `ID_ENABLE != 0` and `UPDATE_TID != 0`: `m_axis_tid[S_ID_WIDTH-1:0] = s_axis_tid`, and for `S_COUNT > 1` the originating input port index `s[CL_S_COUNT-1:0]` is placed at `m_axis_tid[M_ID_WIDTH-1 -: CL_S_COUNT]`. Use `M_ID_WIDTH >= S_ID_WIDTH + CL_S_COUNT` to retain the full source ID.
- **User Sideband (`tuser`)**:
  - Forwarded on the final beat (`tlast`) when `USER_ENABLE != 0`; driven to `'0` when `USER_ENABLE == 0`.

### 3.3 Store-and-Forward Buffering, Bad-Frame Rollback, and Overflow Drop
- Each input `s` owns a virtual data buffer of capacity `FIFO_DEPTH` words (bytes when `KEEP_ENABLE` is active) and a frame descriptor FIFO of depth `CMD_FIFO_DEPTH`.
- **Store-and-Forward Commit**: Bytes of an incoming frame are written sequentially starting from the current frame base pointer. A frame becomes visible to output arbitration **only after** its `s_axis_tlast` beat is accepted without bad-frame or overflow drop.
- **Bad-Frame Rollback (`DROP_BAD_FRAME != 0` and `USER_ENABLE != 0`)**:
  - If on the `s_axis_tlast` beat handshake `(s_axis_tuser[s*USER_WIDTH +: USER_WIDTH] & USER_BAD_FRAME_MASK) == (USER_BAD_FRAME_VALUE & USER_BAD_FRAME_MASK)`:
    - The write pointer rolls back to the frame base pointer, discarding the entire frame from memory so zero beats of the bad frame ever appear on `m_axis_*`;
    - `status_bad_frame[s]` pulses `1'b1` for **1 clock cycle** (while `status_good_frame[s]` stays `0`).
- **Unroutable destinations**: Discard the frame through its last beat without committing a descriptor. A routing miss alone is not a bad-user-tag pulse.
- **Overflow Handling**:
  - When `DROP_WHEN_FULL == 0`: `s_axis_tready[s]` deasserts whenever the virtual data buffer or command FIFO for input `s` lacks space, applying backpressure for frames that fit. An oversized frame filling the buffer before its own final beat must instead be drained and dropped, with overflow reported.
  - When `DROP_WHEN_FULL != 0`: data-buffer fullness alone does not block acceptance; command space, routing and RAM arbitration may still cause backpressure. On data overflow, the entire incoming frame is dropped/rolled back through `s_axis_tlast` and `status_overflow[s]` pulses `1'b1` for **1 clock cycle**.
- **Good-Frame Telemetry**:
  - Every frame committed to the descriptor queue pulses `status_good_frame[s] = 1'b1` for **1 clock cycle**.

### 3.4 Output Frame Arbitration & Ordering
- Each output port `m` arbitrates at **complete-frame granularity** across inputs holding committed descriptors targeting `m`:
  - `ARB_TYPE_ROUND_ROBIN != 0`: Round-robin arbitration (`ARB_LSB_HIGH_PRIORITY != 0` scans ascending `0 .. S_COUNT-1`; `0` scans descending).
  - `ARB_TYPE_ROUND_ROBIN == 0`: Fixed-priority arbitration.
- Once output `m` selects a frame from input `s`, all beats of that frame through `m_axis_tlast[m]` are transmitted contiguously without interleaving beats from any other frame.
- All committed frames sharing the same `(input s, output m)` pair are delivered strictly in FIFO arrival order.
- Internal shared-RAM multiplexing (scaled automatically when `SPEEDUP == 0`, or by factor `SPEEDUP > 0`, with `RAM_PIPELINE` read stages) must sustain concurrent transfers across non-conflicting output ports without deadlock or frame corruption.
