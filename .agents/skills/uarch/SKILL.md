---
name: uarch
description: Orchestrate designer-led exploration, bounded workers, evidence review and approved level transitions with uarch.
---

Create only if needed: `./uarch project create benchmarks/DESIGN WORKSPACE`. For partial inputs repeat `--include NAME`; otherwise the whole template is copied. Never run in a template. Prefix commands with `./uarch -C WORKSPACE`; use a consistent store. Reports default to `reports/index.html`. `project --file MANIFEST show` gives the contract, inputs and budgets. Use the same `--file` after `project` and `job start` (default `uarch.project.json`).

1. Use the designer's request and `project show` inventory to choose the starting point and tests. For `unconfigured` inputs, agree on a contract and prepare the project manifest before initialization. Preserve existing baselines. Mark inferred behavior as a hypothesis.
2. Clarify intent and test points. Separate hard gates, preferences and optional scoring. Propose per-scenario metrics with units, direction and `levels`; leave uncertainties in the draft. Changed criteria require a new contract revision, not edits to frozen records. `project init`, then `project check baseline`.
3. `job start ID --parent PARENT --level LEVEL --task TASK --model MODEL` once per authorized candidate. Share only approved files and public constraints; never send secrets or held-out inputs. The worker iterates via `./uarch-check` within budget. `job status ID` or `job cancel ID`; resolve unknown or timed-out sessions before retrying.
4. On `returned`, `job collect ID`, review changes, `tree freeze ID`, `project check ID`. Compare independent `measurements` by level, scenario and workload, not a worker score. `tree assess ID --file FILE` records area, timing, optional power, assumptions and recommendation as estimates, not measurements.
5. `tree decide ID promote --by agent --reason TEXT` is advice only. Use `--by designer --source QUOTE_OR_REFERENCE` **only** on explicit instruction. Choices: `continue`, `hold`, `prune`, `promote` (reversible permission, not signoff). Require current evidence and explicit designer authorization for level changes. A new decision supersedes the prior one for future forks. Revisit ancestors without deleting earlier branches. `fast_rtl` adds Yosys/lint to both checks; confirm `fast_rtl` evidence, not just functional success. Treat implementation hints as nonbinding, never relax cycle equivalence without an approved alternative checker. `tree inspect ID` and `project report --node ID` show history. Never infer approval from a pass.

Use `project export ID` for a local review package of a checked candidate. It may contain sensitive sources; export is not permission to send it anywhere.
