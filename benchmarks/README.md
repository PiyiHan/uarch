# Industrial Hardware RTL Benchmark Suite

Clean, framework-agnostic Verilog / SystemVerilog hardware design benchmarks sourced from industrial open-source silicon and FPGA repositories. None of the six industrial benchmark directories contain agent prompts, pre-authored microarchitectural contracts, or optimization hints.

---

See [review and opt-in protocol probes](../docs/benchmark-review.md) before treating a baseline PASS as full spec compliance.

## 1. Suite Summary & Baseline PPA

| Benchmark | Domain | Top Module | Upstream Source & License | Baseline Yosys Synthesis (`generic_cells` / `flops` / `path_depth`) |
| --- | --- | --- | --- | --- |
| `axi_crossbar` | 5-channel AXI4 `4×4` memory-mapped split-transaction crossbar interconnect | `axi_crossbar` | [`alexforencich/verilog-axi`](https://github.com/alexforencich/verilog-axi) (MIT) | `8,746` cells · `1,788` FFs · depth `30` |
| `axis_ram_switch` | Store-and-forward shared-RAM `4×4` AXI4-Stream packet switch with width speedup & bad-frame rollback | `axis_ram_switch` | [`alexforencich/verilog-axis`](https://github.com/alexforencich/verilog-axis) (MIT) | `35,210` cells · `15,526` FFs · depth `15` |
| `pulp_id_queue` | Multi-ID out-of-order linked-list + masked content-addressable (`exists`) tag queue | `cc_id_queue` | [`pulp-platform/common_cells`](https://github.com/pulp-platform/common_cells) (Solderpad 0.51) | `15,298` cells · `800` FFs · depth `36` |
| `pulp_omega_net` | `8×8` multi-stage logarithmic Radix-2 Omega butterfly switching network | `cc_stream_omega_net` | [`pulp-platform/common_cells`](https://github.com/pulp-platform/common_cells) (Solderpad 0.51) | `7,439` cells · `1,844` FFs · depth `9` |
| `bsg_wormhole_router` | 5-port `{P, W, E, N, S}` 2D `StrictXY` Dimension-Order Wormhole NoC router | `wormhole_router_2d` | [`bespoke-silicon-group/basejump_stl`](https://github.com/bespoke-silicon-group/basejump_stl) (BSD-3-Clause) | `2,432` cells · `386` FFs · depth `25` |
| `opentitan_hmac` | Streaming HMAC-SHA-256 & FIPS 180-4 padding/compression cryptographic engine | `hmac_sha256_top` | [`lowRISC/opentitan`](https://github.com/lowRISC/opentitan) (Apache-2.0) | `14,876` cells · `1,968` FFs · depth `53` |

`rr_arbiter` is a separate, configured exploration example. `env_probe` is a sampling fixture. Neither is part of `SUITE`. See [framework regression and partial inputs](../docs/validation.md).

---

## 2. Single Superset Layout & Strict Self-Containment

Each benchmark lives in **one unified superset folder** rather than duplicated mode-specific subfolders:

```text
benchmarks/<name>/
├── LICENSE                 # Upstream open-source hardware license
├── spec.md                 # Standalone black-box top-level specification (self-contained without rtl/)
├── rtl/                    # Standalone synthesizable baseline RTL (self-contained without spec.md)
├── tb/                     # Black-box SystemVerilog verification testbench (top-level ports only)
└── verify.py               # Optional benchmark-evaluation helper script (Verilator + Yosys)
```

Every component inside `benchmarks/<name>/` obeys **strict component-level self-containment** so you can slice out any subset for an experiment without broken dependencies:

1. **`spec.md` never assumes `rtl/` exists**: Contains the complete ANSI Verilog/SystemVerilog top-level `module` header (all parameters with exact default values, all ports with exact bit widths/packing) and complete cycle-accurate protocol/algorithm rules, with **zero** references to baseline `rtl/` filenames or internal submodule hierarchy.
2. **`rtl/` never assumes `spec.md` exists**: Compiles and synthesizes standalone with zero external repository dependencies.
3. **`tb/` and `verify.py` depend strictly on the black-box top-level module boundary**: No hierarchical signal peeking into internal submodules, and `verify.py` discovers compilation units and package import order from file contents rather than assuming baseline `rtl/` filenames.

### Slicing Subsets for Different Evaluation Modes

- **Mode A — Spec-Only (From-Scratch RTL Generation, No Baseline RTL)**:
  Copy **only** `benchmarks/<name>/spec.md` (and `tb/` only if you want the agent under test to see the testbench; keep `tb/` hidden for held-out evaluation) into a clean task workspace. Once the agent produces RTL in `<AGENT_RTL_DIR>`, score it against the benchmark harness:
  ```sh
  python3 benchmarks/<name>/verify.py --rtl-dir <AGENT_RTL_DIR> --output <OUT_DIR>
  ```
- **Mode B — RTL-Only (RTL Refactoring / PPA Optimization Without Spec)**:
  Copy **only** `benchmarks/<name>/rtl/` into the task workspace, then evaluate the modified `<AGENT_RTL_DIR>` with the exact same `verify.py` command above.
- **Mode C — Spec + RTL (Full Context)**:
  Provide both `benchmarks/<name>/spec.md` and `benchmarks/<name>/rtl/`.

---

## 3. Role of `verify.py` & `run_all.py`

Real-world hardware projects typically do **not** hand an engineer a pre-packaged `verify.py` script—do not expose `verify.py` to an agent when simulating raw project handoffs. We retain `verify.py` (and `benchmarks/run_all.py`) inside `benchmarks/` as **benchmark-suite check & automated scoring harnesses** so you can:
1. Regression-test all 6 benchmarks in one command (`python3 benchmarks/run_all.py` or `python3 benchmarks/run_all.py --sim-only`), and
2. Score any baseline or agent-generated `--rtl-dir` uniformly on functional correctness, cycle/throughput counters, and flattened Yosys synthesis (`generic_cells`, `flops`, `path_depth` written to `<OUT_DIR>/result.json`).

---

## 4. Provenance Annotations (Native Upstream vs. Supplemented Files)

To make clear what came verbatim from upstream repositories versus what was authored or adapted when constructing this standalone Verilator + Yosys benchmark suite:

| Benchmark | Native Upstream Files (Unmodified) | Supplemented / Adapted Benchmark Files |
| --- | --- | --- |
| **`axi_crossbar`** | • `LICENSE` (MIT)<br>• `rtl/*.v` (all 8 RTL modules verbatim from `alexforencich/verilog-axi`: `axi_crossbar.v`, `axi_crossbar_addr.v`, `axi_crossbar_rd.v`, `axi_crossbar_wr.v`, `axi_register_rd.v`, `axi_register_wr.v`, `arbiter.v`, `priority_encoder.v`)<br>• `tb/axi_ram.v` (verbatim upstream AXI4 slave RAM model) | • **`spec.md`** *(supplemented)*: Self-contained black-box AXI4 crossbar specification (upstream documents parameters inline in Verilog comments/README).<br>• **`tb/tb_axi_crossbar.sv`** *(supplemented)*: Standalone self-checking SystemVerilog testbench (replaces upstream Python `cocotb` + `cocotbext-axi` testbench so simulation runs natively on Verilator with zero Python cosimulation dependencies).<br>• **`verify.py`** *(supplemented)*: Benchmark evaluator script. |
| **`axis_ram_switch`** | • `LICENSE` (MIT)<br>• `rtl/*.v` (all 4 RTL modules verbatim from `alexforencich/verilog-axis`: `axis_ram_switch.v`, `axis_adapter.v`, `arbiter.v`, `priority_encoder.v`) | • **`spec.md`** *(supplemented)*: Self-contained black-box store-and-forward AXI4-Stream switch specification.<br>• **`tb/tb_axis_ram_switch.sv`** *(supplemented)*: Standalone self-checking SystemVerilog testbench (replaces upstream `cocotb` + `cocotbext-axi` testbench).<br>• **`verify.py`** *(supplemented)*: Benchmark evaluator script. |
| **`pulp_id_queue`** | • `LICENSE` (Solderpad 0.51)<br>• `rtl/cc_pkg.sv`, `rtl/cc_lzc.sv`, `rtl/cc_onehot_to_bin.sv`, `rtl/cc_id_queue.sv` and `rtl/common_cells/**.svh` (verbatim from ETH Zurich `pulp-platform/common_cells`) | • **`spec.md`** *(supplemented)*: Self-contained black-box specification derived from `cc_id_queue` interface semantics.<br>• **`tb/tb_pulp_id_queue.sv`** *(adapted from upstream `test/cc_id_queue_tb.sv`)*: Ports upstream reference queue scoreboard & test scenarios to Verilator by replacing Questasim-only SV constrained-random `rand_id_queue` classes with deterministic LFSR stimulus.<br>• **`verify.py`** *(supplemented)*: Benchmark evaluator script. |
| **`pulp_omega_net`** | • `LICENSE` (Solderpad 0.51)<br>• `rtl/*.sv` (all 8 RTL files verbatim from `pulp-platform/common_cells`: `cc_pkg.sv`, `cc_lzc.sv`, `cc_rr_arb_tree.sv`, `cc_spill_register_flushable.sv`, `cc_spill_register.sv`, `cc_stream_demux.sv`, `cc_stream_xbar.sv`, `cc_stream_omega_net.sv`) and `rtl/common_cells/**.svh` | • **`spec.md`** *(supplemented)*: Self-contained black-box Omega switching network specification.<br>• **`tb/tb_pulp_omega_net.sv`** *(adapted from upstream `test/cc_stream_omega_net_tb.sv`)*: Preserves upstream per-`(inp, out)` FIFO scoreboard & `idx_o` verification while replacing Questasim-only `stream_test` SV VIP classes with Verilator-compatible drivers and AXI stall-stability monitors.<br>• **`verify.py`** *(supplemented)*: Benchmark evaluator script. |
| **`bsg_wormhole_router`** | • `LICENSE` (BSD-3-Clause)<br>• `rtl/bsg_*.sv` and `rtl/bsg_*.svh` (all 22 core files verbatim from UW `bespoke-silicon-group/basejump_stl`) | • **`rtl/wormhole_router_2d.sv`** *(supplemented thin top wrapper, 61 lines)*: Binds concrete default 2D `StrictXY` parameters around upstream `bsg_wormhole_router` (whose `BSG_INV_PARAM` macros intentionally refuse standalone elaboration without an instantiating wrapper) and exposes flat standard SystemVerilog ports.<br>• **`spec.md`** *(supplemented)*: Self-contained black-box specification for `wormhole_router_2d`.<br>• **`tb/tb_bsg_wormhole_router.sv`** *(supplemented)*: Standalone self-checking SV testbench covering all legal `StrictXY` turns, intra-packet bubbles, backpressure, and 5-way contention (replaces upstream trace-ROM replay harness).<br>• **`verify.py`** *(supplemented)*: Benchmark evaluator script. |
| **`opentitan_hmac`** | • `LICENSE` (Apache-2.0)<br>• `theory_of_operation.md` (**verbatim native upstream documentation** from `lowRISC/opentitan/hw/ip/hmac/doc/theory_of_operation.md`)<br>• `rtl/hmac_core.sv`, `rtl/prim_*.sv`, `rtl/prim_*.svh` (core datapath/primitive files verbatim from `lowRISC/opentitan`) | • **`rtl/hmac_sha256_top.sv`** *(supplemented streaming top wrapper)*: Connects upstream `prim_packer`, `prim_fifo_sync`, `hmac_core`, and `prim_sha2_32` directly without OpenTitan's SoC-specific TileLink-UL (`tlul`) CSR bus wrapper.<br>• **`spec.md`** *(supplemented)*: Self-contained black-box specification for `hmac_sha256_top` including complete FIPS 180-4 SHA-256 constants/padding/compression and RFC 2104 HMAC equations (so Spec-only evaluation does not see TileLink CSR registers from `theory_of_operation.md`).<br>• **`tb/tb_opentitan_hmac.sv`** *(supplemented)*: Standalone Verilator SV testbench checking 6 official **NIST FIPS 180-4 & IETF RFC 4231** standard vectors (upstream OpenTitan DV requires commercial UVM simulators).<br>• **`verify.py`** *(supplemented)*: Benchmark evaluator script. |
