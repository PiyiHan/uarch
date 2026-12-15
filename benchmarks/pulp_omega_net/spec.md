# Multi-Stage Logarithmic Stream Switching Network Specification (`cc_stream_omega_net`)

## 1. Functional Summary

`cc_stream_omega_net` is a parameterized `NumInp × NumOut` multi-stage stream switching network with `valid`/`ready` flow control, destination selection (`sel_i`), and source-port index reporting (`idx_o`). Rather than requiring a single-stage `NumInp × NumOut` full crossbar when port counts exceed `Radix`, it routes transactions through a logarithmic radix-`Radix` Omega (perfect-shuffle butterfly) multi-stage network of `Radix × Radix` switch nodes with optional per-stage spill registers (`SpillReg`).

---

## 2. Top-Level Module Interface

```systemverilog
module cc_stream_omega_net #(
    parameter int unsigned NumInp      = 32'd1,
    parameter int unsigned NumOut      = 32'd1,
    parameter int unsigned Radix       = 32'd2,
    parameter int unsigned DataWidth   = 32'd1,
    parameter type         payload_t   = logic [DataWidth-1:0],
    parameter bit          SpillReg    = 1'b0,
    parameter bit          ExtPrio     = 1'b0,
    parameter bit          AxiVldRdy   = 1'b1,
    parameter bit          LockIn      = 1'b1,
    parameter payload_t    AxiVldMask  = '1,
    // Derived parameters (do not override)
    localparam int unsigned SelWidth   = (NumOut > 32'd1) ? unsigned'($clog2(NumOut)) : 32'd1,
    localparam type         sel_oup_t  = logic [SelWidth-1:0],
    localparam int unsigned IdxWidth   = (NumInp > 32'd1) ? unsigned'($clog2(NumInp)) : 32'd1,
    localparam type         idx_inp_t  = logic [IdxWidth-1:0]
) (
    input  logic                  clk_i,
    input  logic                  rst_ni,
    input  logic                  clr_i,
    input  logic                  clr_arb_i,
    input  idx_inp_t [NumOut-1:0] rr_i,
    input  payload_t [NumInp-1:0] data_i,
    input  sel_oup_t [NumInp-1:0] sel_i,
    input  logic     [NumInp-1:0] valid_i,
    output logic     [NumInp-1:0] ready_o,
    output payload_t [NumOut-1:0] data_o,
    output idx_inp_t [NumOut-1:0] idx_o,
    output logic     [NumOut-1:0] valid_o,
    input  logic     [NumOut-1:0] ready_i
);
```

### Parameter Constraints
- `NumInp >= 1`, `NumOut >= 1`.
- `Radix` is a power of two greater than `1` (e.g., `2` or `4`).
- `DataWidth >= 1` defines the bit width of `payload_t` when `payload_t` uses its default definition.

---

## 3. Cycle-Accurate Timing & Behavioral Rules

### 3.1 Reset and Clear Signals
- **`rst_ni` (Active-Low Asynchronous Reset)**: When `rst_ni == 1'b0`, all internal registers, spill buffers, and round-robin arbitration pointers reset immediately, clearing buffered valid bits. For a combinational path, the source must keep `valid_i` low during reset.
- **`clr_i` (Active-High Synchronous Flush)**: When `clr_i == 1'b1` at `posedge clk_i`, any internal spill-register storage stages synchronously clear to empty.
- **`clr_arb_i` (Active-High Synchronous Arbiter Reset)**: When `clr_arb_i == 1'b1` at `posedge clk_i` (asserted only while no `valid_i` transfers are active), internal round-robin priority states reset to `'0`.

### 3.2 Switching, Routing, and Origin Tracking
- Each input lane `i` (`0 <= i < NumInp`) presents a beat consisting of payload `data_i[i]` and destination index `sel_i[i]` (`0 <= sel_i[i] < NumOut`) qualified by `valid_i[i]`.
- An input beat is accepted on `posedge clk_i` iff `valid_i[i] && ready_o[i]`.
- Every beat accepted on input `i` with destination `j = sel_i[i]` must eventually be presented on output lane `j` (`0 <= j < NumOut`) with:
  - `valid_o[j] == 1'b1`
  - `data_o[j] == data_i[i]` (unmodified payload)
  - `idx_o[j]  == idx_inp_t'(i)` (index of the originating input port)
- An output beat completes on `posedge clk_i` iff `valid_o[j] && ready_i[j]`. No beats may be dropped, duplicated, or corrupted.
- **Per-`(i, j)` FIFO Ordering**: All beats injected at input `i` targeting the same output `j` must emerge from output `j` in strict FIFO arrival order (because an Omega network provides a unique stage-by-stage path between any `(i, j)` pair).

### 3.3 Logarithmic Multi-Stage Network Structure
- **Degenerate Single-Stage Case (`NumInp <= Radix && NumOut <= Radix`)**: Operates as a single `NumInp × NumOut` crossbar switch stage (using `rr_i` when `ExtPrio == 1'b1`).
- **Multi-Stage Omega Case (`NumInp > Radix || NumOut > Radix`)**:
  - Let `SelW = $clog2(Radix)`, `MaxPorts = (NumOut > NumInp) ? NumOut : NumInp`, and let `NumLevels = max(1, ceil(ceil(log2(MaxPorts)) / SelW))` so that `NumLanes = Radix ** NumLevels >= MaxPorts` and `$clog2(NumLanes)` is an exact multiple of `SelW`.
  - The network comprises `NumLevels` stages, each containing `NumRouters = NumLanes / Radix` switch boxes of size `Radix × Radix`. For external input `i`, set `lane = NumLanes - 1 - i`; connect to first-stage router `lane % NumRouters`, port `lane / NumRouters`. Unused ingress ports have valid zero; unused egress lanes (`>= NumOut`) have ready zero.
  - Adjacent stages are wired via perfect-shuffle permutation (`lane = Radix * router + port` at stage `s` connects to router `lane % NumRouters`, input `lane / NumRouters` at stage `s + 1`), and stage `s` (`0 <= s < NumLevels`) routes using base-`Radix` destination digit `sel[SelW * (NumLevels - 1 - s) +: SelW]`.

### 3.4 AXI Valid/Ready Handshaking, Lock-In Arbitration, and Spill Registers
1. **Strict Valid/Ready Stall Stability (`AxiVldRdy == 1'b1`, `LockIn == 1'b1`)**:
   - Upstream senders keep `valid_i[i]`, `data_i[i] & AxiVldMask`, and `sel_i[i]` stable across `posedge clk_i` whenever `valid_i[i] && !ready_o[i]`.
   - Whenever `valid_o[j] && !ready_i[j]` at `posedge clk_i`, the network must lock its arbitration/output state so that on the following cycle `valid_o[j]` remains `1'b1`, `(data_o[j] & AxiVldMask)` is unchanged, and `idx_o[j]` is unchanged until `ready_i[j] == 1'b1`.
2. **Fair Arbitration (`ExtPrio`)**:
   - When `ExtPrio == 1'b0`, switch outputs arbitrate fairly (round-robin / tournament round-robin) among contending inputs so no active input suffers indefinite starvation (`rr_i` is ignored).
   - When `ExtPrio == 1'b1` (applicable in single-stage mode), `rr_i[j]` supplies the external priority pointer for output `j`.
3. **Stage Spill Registers (`SpillReg`)**:
   - When `SpillReg == 1'b0`, switch stages pass `valid`, `data`, and `ready` combinationally through the network.
   - When `SpillReg == 1'b1`, every stage output is decoupled by a full-bandwidth two-entry spill register (skid buffer) that breaks both forward (`valid`/`data`) and backward (`ready`) combinational paths across stage boundaries while sustaining 1 beat/cycle throughput per non-conflicting path.
