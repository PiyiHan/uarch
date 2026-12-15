# Multi-ID Out-of-Order Linked Queue & Content-Addressable Tracker Specification (`cc_id_queue`)

## 1. Functional Summary

`cc_id_queue` is a parameterized multi-ID hardware queue with total shared storage capacity `Capacity` across `2^IdWidth` logical IDs. Every pushed element carries an `IdWidth`-bit ID tag and a `data_t` payload. Elements sharing the **same** ID are strictly maintained and dequeued in FIFO order, whereas elements bearing **different** IDs can be inspected (peeked) or popped in arbitrary out-of-order sequence. In addition, `NumCmpPorts` parallel masked content-addressable (`exists_*`) query ports check whether any currently stored entry matches a masked value.

---

## 2. Top-Level Module Interface

```systemverilog
module cc_id_queue #(
    parameter int unsigned IdWidth         = 1,
    parameter int unsigned Capacity        = 1,
    parameter bit          FullBw          = 0,
    parameter bit          CutOupPopInpGnt = 0,
    parameter int unsigned NumCmpPorts     = 1,
    parameter type         data_t          = logic[31:0],
    // Dependent parameter (do not override)
    localparam type        id_t            = logic[IdWidth-1:0]
) (
    input  logic                    clk_i,
    input  logic                    rst_ni,
    input  logic                    clr_i,

    // Push port
    input  id_t                     inp_id_i,
    input  data_t                   inp_data_i,
    input  logic                    inp_req_i,
    output logic                    inp_gnt_o,

    // Masked content-addressable existence query port(s)
    input  data_t [NumCmpPorts-1:0] exists_data_i,
    input  data_t [NumCmpPorts-1:0] exists_mask_i,
    input  logic  [NumCmpPorts-1:0] exists_req_i,
    output logic  [NumCmpPorts-1:0] exists_o,
    output logic  [NumCmpPorts-1:0] exists_gnt_o,

    // Per-ID peek / pop port
    input  id_t                     oup_id_i,
    input  logic                    oup_pop_i,
    input  logic                    oup_req_i,
    output data_t                   oup_data_o,
    output logic                    oup_data_valid_o,
    output logic                    oup_gnt_o,

    // Occupancy flags
    output logic                    full_o,
    output logic                    empty_o
);
```

---

## 3. Cycle-Accurate Timing & Behavioral Rules

Let `Q[id]` (`0 <= id < 2^IdWidth`) denote the ordered FIFO list of elements stored under `id` at the **start** of the current clock cycle (reflecting all state updates committed on prior `posedge clk_i` edges), and let `N_occ = sum_{id} |Q[id]|` (`0 <= N_occ <= Capacity`).

### 3.1 Reset and Synchronous Clear
- `rst_ni` is an **active-low asynchronous reset**: when `rst_ni == 1'b0`, all `Q[id]` immediately reset to empty (`N_occ = 0`).
- `clr_i` is an **active-high synchronous clear**: if `clr_i == 1'b1` at `posedge clk_i` (with `rst_ni == 1'b1`), all `Q[id]` are cleared to empty (`N_occ = 0`), overriding any `inp_req_i` or `oup_req_i` in that cycle.

### 3.2 Status Flags (`full_o`, `empty_o`)
- Driven combinationally from current stored occupancy `N_occ`:
  - `empty_o = (N_occ == 0)`
  - `full_o  = (N_occ == Capacity)`

### 3.3 Masked Content-Addressable Search (`exists_*`)
- Operates combinationally and independently of `inp_*` and `oup_*` against the entries currently stored at the start of the cycle:
  - For each query port `p` (`0 <= p < NumCmpPorts`):
    - `exists_gnt_o[p] = exists_req_i[p]`
    - When `exists_req_i[p] == 1'b1`, `exists_o[p] = 1'b1` iff there exists at least one stored element `E` across any `Q[id]` such that `(E & exists_mask_i[p]) == (exists_data_i[p] & exists_mask_i[p])`; otherwise `exists_o[p] = 1'b0` (when `!exists_req_i[p]`, `exists_o[p] = 1'b0`).

### 3.4 Output Peek / Pop (`oup_*`) and Input Push (`inp_*`) Bandwidth Modes

All grants (`inp_gnt_o`, `oup_gnt_o`) and read outputs (`oup_data_o`, `oup_data_valid_o`) resolve **combinationally in the same clock cycle**, and state mutations commit on `posedge clk_i`:

1. **Half-Bandwidth Mode (`FullBw == 1'b0`)**:
   - Input push has priority when space is available:
     - `inp_gnt_o = !full_o`
     - If `inp_req_i && !full_o`: `oup_gnt_o = 1'b0`, `oup_data_valid_o = 1'b0`, `oup_data_o = '0`. On `posedge clk_i` (when `!clr_i`), `inp_data_i` is appended to the tail of `Q[inp_id_i]`.
     - Else if `oup_req_i`:
       - `oup_gnt_o = 1'b1`.
       - If `|Q[oup_id_i]| > 0`: `oup_data_valid_o = 1'b1`, `oup_data_o = Q[oup_id_i].head`. If `oup_pop_i == 1'b1`, `Q[oup_id_i].head` is removed on `posedge clk_i` (when `!clr_i`); if `oup_pop_i == 1'b0`, `Q[oup_id_i]` is unchanged (non-destructive peek).
       - If `|Q[oup_id_i]| == 0`: `oup_data_valid_o = 1'b0`, `oup_data_o = '0` (no element removed even if `oup_pop_i == 1'b1`).

2. **Full-Bandwidth Mode (`FullBw == 1'b1`)**:
   - Output lookup/dequeue and input push operate concurrently in the same cycle:
     - `oup_gnt_o = oup_req_i`.
     - When `oup_req_i == 1'b1`:
       - Output inspects `Q[oup_id_i]` as stored at the start of the cycle (a same-cycle push on `inp_*` does **not** bypass combinationally to `oup_data_o` in that cycle):
       - If `|Q[oup_id_i]| > 0`: `oup_data_valid_o = 1'b1`, `oup_data_o = Q[oup_id_i].head`. Let `oup_data_popped = oup_pop_i`.
       - If `|Q[oup_id_i]| == 0`: `oup_data_valid_o = 1'b0`, `oup_data_o = '0`, `oup_data_popped = 1'b0`.
     - Else (`!oup_req_i`): `oup_data_valid_o = 1'b0`, `oup_data_o = '0`, `oup_data_popped = 1'b0`.
     - **Input Grant & Same-Cycle Cell Reuse**:
       - `inp_gnt_o = !full_o || (oup_data_popped && !CutOupPopInpGnt)`.
       - When `CutOupPopInpGnt == 1'b0` and the queue is completely full (`full_o == 1'b1`), an active pop (`oup_data_popped == 1'b1`) frees a cell that can be immediately reallocated to a simultaneous push (`inp_req_i == 1'b1`) on the same `posedge clk_i` (including when `inp_id_i == oup_id_i` and `|Q[oup_id_i]| == 1`, replacing the sole element of that ID cleanly).
       - When `CutOupPopInpGnt == 1'b1`, `inp_gnt_o = !full_o`, severing the combinational path from `oup_pop_i`/`oup_id_i` to `inp_gnt_o`.
     - On `posedge clk_i` (when `!clr_i`):
       - If `oup_data_popped`, remove `Q[oup_id_i].head`;
       - If `inp_req_i && inp_gnt_o`, append `inp_data_i` to the tail of `Q[inp_id_i]`.
