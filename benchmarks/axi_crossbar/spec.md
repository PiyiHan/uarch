# AXI4 Non-Blocking Memory-Mapped Crossbar Specification (`axi_crossbar`)

## 1. Functional Summary

`axi_crossbar` is a parameterized `S_COUNT × M_COUNT` non-blocking AXI4 memory-mapped interconnect fabric. It connects `S_COUNT` upstream AXI4 initiators (driving the `s_axi_*` slave ports of the interconnect) to `M_COUNT` downstream AXI4 completers (connected to the `m_axi_*` master ports of the interconnect), with independent read (`AR`, `R`) and write (`AW`, `W`, `B`) datapaths.

All multi-port signals pack port `k` (`0 <= k < S_COUNT` or `M_COUNT`) into bit slice `[k*FIELD_W +: FIELD_W]`.

---

## 2. Top-Level Module Interface

```verilog
module axi_crossbar #
(
    parameter S_COUNT         = 4,
    parameter M_COUNT         = 4,
    parameter DATA_WIDTH      = 32,
    parameter ADDR_WIDTH      = 32,
    parameter STRB_WIDTH      = (DATA_WIDTH/8),
    parameter S_ID_WIDTH      = 8,
    parameter M_ID_WIDTH      = S_ID_WIDTH+$clog2(S_COUNT),
    parameter AWUSER_ENABLE   = 0,
    parameter AWUSER_WIDTH    = 1,
    parameter WUSER_ENABLE    = 0,
    parameter WUSER_WIDTH     = 1,
    parameter BUSER_ENABLE    = 0,
    parameter BUSER_WIDTH     = 1,
    parameter ARUSER_ENABLE   = 0,
    parameter ARUSER_WIDTH    = 1,
    parameter RUSER_ENABLE    = 0,
    parameter RUSER_WIDTH     = 1,
    parameter S_THREADS       = {S_COUNT{32'd2}},
    parameter S_ACCEPT        = {S_COUNT{32'd16}},
    parameter M_REGIONS       = 1,
    parameter M_BASE_ADDR     = 0,
    parameter M_ADDR_WIDTH    = {M_COUNT{{M_REGIONS{32'd24}}}},
    parameter M_CONNECT_READ  = {M_COUNT{{S_COUNT{1'b1}}}},
    parameter M_CONNECT_WRITE = {M_COUNT{{S_COUNT{1'b1}}}},
    parameter M_ISSUE         = {M_COUNT{32'd4}},
    parameter M_SECURE        = {M_COUNT{1'b0}},
    parameter S_AW_REG_TYPE   = {S_COUNT{2'd0}},
    parameter S_W_REG_TYPE    = {S_COUNT{2'd0}},
    parameter S_B_REG_TYPE    = {S_COUNT{2'd1}},
    parameter S_AR_REG_TYPE   = {S_COUNT{2'd0}},
    parameter S_R_REG_TYPE    = {S_COUNT{2'd2}},
    parameter M_AW_REG_TYPE   = {M_COUNT{2'd1}},
    parameter M_W_REG_TYPE    = {M_COUNT{2'd2}},
    parameter M_B_REG_TYPE    = {M_COUNT{2'd0}},
    parameter M_AR_REG_TYPE   = {M_COUNT{2'd1}},
    parameter M_R_REG_TYPE    = {M_COUNT{2'd0}}
)
(
    input  wire                             clk,
    input  wire                             rst,

    // Upstream AXI4 slave interfaces (S_COUNT packed ports)
    input  wire [S_COUNT*S_ID_WIDTH-1:0]    s_axi_awid,
    input  wire [S_COUNT*ADDR_WIDTH-1:0]    s_axi_awaddr,
    input  wire [S_COUNT*8-1:0]             s_axi_awlen,
    input  wire [S_COUNT*3-1:0]             s_axi_awsize,
    input  wire [S_COUNT*2-1:0]             s_axi_awburst,
    input  wire [S_COUNT-1:0]               s_axi_awlock,
    input  wire [S_COUNT*4-1:0]             s_axi_awcache,
    input  wire [S_COUNT*3-1:0]             s_axi_awprot,
    input  wire [S_COUNT*4-1:0]             s_axi_awqos,
    input  wire [S_COUNT*AWUSER_WIDTH-1:0]  s_axi_awuser,
    input  wire [S_COUNT-1:0]               s_axi_awvalid,
    output wire [S_COUNT-1:0]               s_axi_awready,
    input  wire [S_COUNT*DATA_WIDTH-1:0]    s_axi_wdata,
    input  wire [S_COUNT*STRB_WIDTH-1:0]    s_axi_wstrb,
    input  wire [S_COUNT-1:0]               s_axi_wlast,
    input  wire [S_COUNT*WUSER_WIDTH-1:0]   s_axi_wuser,
    input  wire [S_COUNT-1:0]               s_axi_wvalid,
    output wire [S_COUNT-1:0]               s_axi_wready,
    output wire [S_COUNT*S_ID_WIDTH-1:0]    s_axi_bid,
    output wire [S_COUNT*2-1:0]             s_axi_bresp,
    output wire [S_COUNT*BUSER_WIDTH-1:0]   s_axi_buser,
    output wire [S_COUNT-1:0]               s_axi_bvalid,
    input  wire [S_COUNT-1:0]               s_axi_bready,
    input  wire [S_COUNT*S_ID_WIDTH-1:0]    s_axi_arid,
    input  wire [S_COUNT*ADDR_WIDTH-1:0]    s_axi_araddr,
    input  wire [S_COUNT*8-1:0]             s_axi_arlen,
    input  wire [S_COUNT*3-1:0]             s_axi_arsize,
    input  wire [S_COUNT*2-1:0]             s_axi_arburst,
    input  wire [S_COUNT-1:0]               s_axi_arlock,
    input  wire [S_COUNT*4-1:0]             s_axi_arcache,
    input  wire [S_COUNT*3-1:0]             s_axi_arprot,
    input  wire [S_COUNT*4-1:0]             s_axi_arqos,
    input  wire [S_COUNT*ARUSER_WIDTH-1:0]  s_axi_aruser,
    input  wire [S_COUNT-1:0]               s_axi_arvalid,
    output wire [S_COUNT-1:0]               s_axi_arready,
    output wire [S_COUNT*S_ID_WIDTH-1:0]    s_axi_rid,
    output wire [S_COUNT*DATA_WIDTH-1:0]    s_axi_rdata,
    output wire [S_COUNT*2-1:0]             s_axi_rresp,
    output wire [S_COUNT-1:0]               s_axi_rlast,
    output wire [S_COUNT*RUSER_WIDTH-1:0]   s_axi_ruser,
    output wire [S_COUNT-1:0]               s_axi_rvalid,
    input  wire [S_COUNT-1:0]               s_axi_rready,

    // Downstream AXI4 master interfaces (M_COUNT packed ports)
    output wire [M_COUNT*M_ID_WIDTH-1:0]    m_axi_awid,
    output wire [M_COUNT*ADDR_WIDTH-1:0]    m_axi_awaddr,
    output wire [M_COUNT*8-1:0]             m_axi_awlen,
    output wire [M_COUNT*3-1:0]             m_axi_awsize,
    output wire [M_COUNT*2-1:0]             m_axi_awburst,
    output wire [M_COUNT-1:0]               m_axi_awlock,
    output wire [M_COUNT*4-1:0]             m_axi_awcache,
    output wire [M_COUNT*3-1:0]             m_axi_awprot,
    output wire [M_COUNT*4-1:0]             m_axi_awqos,
    output wire [M_COUNT*4-1:0]             m_axi_awregion,
    output wire [M_COUNT*AWUSER_WIDTH-1:0]  m_axi_awuser,
    output wire [M_COUNT-1:0]               m_axi_awvalid,
    input  wire [M_COUNT-1:0]               m_axi_awready,
    output wire [M_COUNT*DATA_WIDTH-1:0]    m_axi_wdata,
    output wire [M_COUNT*STRB_WIDTH-1:0]    m_axi_wstrb,
    output wire [M_COUNT-1:0]               m_axi_wlast,
    output wire [M_COUNT*WUSER_WIDTH-1:0]   m_axi_wuser,
    output wire [M_COUNT-1:0]               m_axi_wvalid,
    input  wire [M_COUNT-1:0]               m_axi_wready,
    input  wire [M_COUNT*M_ID_WIDTH-1:0]    m_axi_bid,
    input  wire [M_COUNT*2-1:0]             m_axi_bresp,
    input  wire [M_COUNT*BUSER_WIDTH-1:0]   m_axi_buser,
    input  wire [M_COUNT-1:0]               m_axi_bvalid,
    output wire [M_COUNT-1:0]               m_axi_bready,
    output wire [M_COUNT*M_ID_WIDTH-1:0]    m_axi_arid,
    output wire [M_COUNT*ADDR_WIDTH-1:0]    m_axi_araddr,
    output wire [M_COUNT*8-1:0]             m_axi_arlen,
    output wire [M_COUNT*3-1:0]             m_axi_arsize,
    output wire [M_COUNT*2-1:0]             m_axi_arburst,
    output wire [M_COUNT-1:0]               m_axi_arlock,
    output wire [M_COUNT*4-1:0]             m_axi_arcache,
    output wire [M_COUNT*3-1:0]             m_axi_arprot,
    output wire [M_COUNT*4-1:0]             m_axi_arqos,
    output wire [M_COUNT*4-1:0]             m_axi_arregion,
    output wire [M_COUNT*ARUSER_WIDTH-1:0]  m_axi_aruser,
    output wire [M_COUNT-1:0]               m_axi_arvalid,
    input  wire [M_COUNT-1:0]               m_axi_arready,
    input  wire [M_COUNT*M_ID_WIDTH-1:0]    m_axi_rid,
    input  wire [M_COUNT*DATA_WIDTH-1:0]    m_axi_rdata,
    input  wire [M_COUNT*2-1:0]             m_axi_rresp,
    input  wire [M_COUNT-1:0]               m_axi_rlast,
    input  wire [M_COUNT*RUSER_WIDTH-1:0]   m_axi_ruser,
    input  wire [M_COUNT-1:0]               m_axi_rvalid,
    output wire [M_COUNT-1:0]               m_axi_rready
);
```

---

## 3. Detailed Functional & Protocol Specification

### 3.1 Clocking, Reset, and Handshake Rules
- **Clock & Reset**: All state updates occur on `posedge clk`. `rst` is an active-high synchronous reset; asserting `rst` clears all in-flight transaction counters, arbitration locks, and register slices, driving all output `*valid` signals to `0`.
- **AXI4 Handshake Stability**: A beat transfers on `posedge clk` when `valid && ready`. Once the interconnect asserts `*valid` on any output channel (`m_axi_awvalid`, `m_axi_wvalid`, `m_axi_arvalid`, `s_axi_bvalid`, `s_axi_rvalid`), `*valid` and all associated channel payload/control fields must remain unchanged until the corresponding `*ready` is observed high on `posedge clk` (or `rst` is asserted).
- **Sideband Enable Parameters**: When `*USER_ENABLE == 0`, the corresponding outgoing `*user` bus is driven to `'0` and incoming `*user` bits are ignored.

### 3.2 Address Region Decoding & Auto-Base Calculation
- Each downstream master port `m` (`0 <= m < M_COUNT`) supports `M_REGIONS` address apertures (`0 <= r < M_REGIONS`). Let `idx = m * M_REGIONS + r`:
  - Aperture bit-width `W = M_ADDR_WIDTH[idx*32 +: 32]`. If `W == 0`, aperture `(m, r)` is disabled.
  - **Explicit Base Mode (`M_BASE_ADDR != 0`)**: `base = M_BASE_ADDR[idx*ADDR_WIDTH +: ADDR_WIDTH]`.
  - **Automatic Base Mode (`M_BASE_ADDR == 0`)**: Enabled apertures are assigned non-overlapping base addresses in ascending `(m, r)` order starting from address `0`. For each enabled aperture of width `W`, `base` is aligned upward to the next multiple of `2^W` (`mask = (1 << W) - 1`; if `(cur & mask) != 0`, `cur = (cur | mask) + 1`), assigned `base = cur`, and `cur` advances to `cur + (1 << W)`. (For the default `M_COUNT = 4, M_REGIONS = 1, W = 24`, ports `0..3` map to `0x0000_0000..0x00FF_FFFF`, `0x0100_0000..0x01FF_FFFF`, `0x0200_0000..0x02FF_FFFF`, `0x0300_0000..0x03FF_FFFF`).
- **Match Qualification**: Request from upstream port `s` with address `A` and protection `prot` matches `(m, r)` iff:
  1. `W > 0` and `(A >> W) == (base >> W)`,
  2. Connectivity bit `M_CONNECT_WRITE[m*S_COUNT + s]` (for `AW`) or `M_CONNECT_READ[m*S_COUNT + s]` (for `AR`) is `1'b1`, and
  3. `!M_SECURE[m] || !prot[1]` (non-secure access rejected when `M_SECURE[m] == 1`).
  When matched, `m_axi_awregion` / `m_axi_arregion` outputs `4'(r)`.

### 3.3 ID Expansion, Thread Ordering, and Concurrency Limits
- **ID Prefixing**: When forwarding `AW` or `AR` from upstream port `s` to downstream port `m`, the downstream ID (`M_ID_WIDTH >= S_ID_WIDTH + $clog2(S_COUNT)`) carries `s_axi_*id` in `[S_ID_WIDTH-1:0]` and `s` in `[S_ID_WIDTH +: $clog2(S_COUNT)]` (zero-extended if `M_ID_WIDTH` is wider). Responses (`B`, `R`) use the embedded source index to route back to upstream port `s` and restore `s_axi_bid` / `s_axi_rid = m_axi_*id[S_ID_WIDTH-1:0]`.
- **Same-ID Ordering & `S_THREADS` / `S_ACCEPT` / `M_ISSUE`**:
  - Upstream port `s` allows up to `S_ACCEPT[s*32 +: 32]` total outstanding read (respectively write) bursts and up to `S_THREADS[s*32 +: 32]` distinct active IDs simultaneously.
  - A new transaction from port `s` with ID `id` targeting downstream `(m, r)` must stall at address decode if an in-flight transaction from port `s` with the **same** `id` is currently active toward a **different** target `(m', r')`, preserving strict AXI4 same-ID response ordering without re-order buffers.
  - Downstream port `m` accepts at most `M_ISSUE[m*32 +: 32]` concurrent outstanding bursts.
  - Non-conflicting pairs `(s_1 -> m_1)` and `(s_2 -> m_2)` (`m_1 != m_2`) must be capable of transferring `AW`/`W`/`B` and `AR`/`R` concurrently without serializing through a single shared bus.

### 3.4 Write Data Ordering & Contention Arbitration
- Contention among multiple upstream ports requesting the same downstream port `m` (or multiple downstream ports returning `B`/`R` to the same upstream port `s`) is arbitrated fairly using round-robin priority.
- **Write Burst Atomicity**: On each downstream port `m`, `W` beats (`m_axi_wdata`, `m_axi_wstrb`, `m_axi_wlast`) must be routed from upstream ports in the exact sequence in which their corresponding `AW` requests were granted on port `m`, holding each burst connection until `wvalid && wready && wlast`.

### 3.5 Decode-Error (`DECERR`) Completer
- If an `AW` or `AR` request fails address/connectivity/security matching:
  - **Unmapped Write**: Do not issue `AW`/`W` to any `m_axi_*` port. Absorb all `awlen + 1` incoming `W` beats from upstream port `s` until `s_axi_wvalid[s] && s_axi_wready[s] && s_axi_wlast[s]`, then return a single write response on `s_axi_b*` with `s_axi_bid = awid` and `s_axi_bresp = 2'b11` (`DECERR`).
  - **Unmapped Read**: Do not issue `AR` to any `m_axi_*` port. Return `arlen + 1` read beats on `s_axi_r*` with `s_axi_rid = arid`, `s_axi_rresp = 2'b11` (`DECERR`), and `s_axi_rlast = 1'b1` on the final beat (`arlen + 1`-th beat).

### 3.6 Register Slice Modes (`*_REG_TYPE`)
- Each 2-bit slice field in `S_*_REG_TYPE` and `M_*_REG_TYPE` selects `2'd0` (combinational bypass), `2'd1` (single-stage register buffer), or `2'd2` (two-entry full-bandwidth skid buffer); any latency-compliant register slice preserving AXI4 handshake invariants is functionally valid.
