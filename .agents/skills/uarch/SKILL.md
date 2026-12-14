---
name: uarch
description: Use for designer-led uarch exploration, preparing candidate workspaces, dispatching OpenCode workers, collecting artifacts, and comparing tested design snapshots.
---

Work from the project root. With `uarch.project.json`, use `./uarch.py project show` and inspect its contract and test points. Ask the designer about ambiguous requirements or promotion; do not invent approval.

1. `project init` creates a frozen baseline. `project check baseline` runs the trusted project command from a snapshot copy. Never treat a snapshot alone as a pass.
2. For each authorized complete candidate, call `job start ID --parent PARENT --level LEVEL --task TASK --model MODEL` once. Specify intent, constraints and deliverables in TASK; only approved editable files are staged. Never send proprietary data to an external model. When a level has worker_checks, workers iterate using ./uarch-check; never send hidden acceptance cases. Keep final verification on the controller.
3. `job status ID` reports lifecycle. `job collect ID` imports a returned handoff. Review changes, then `tree freeze ID`, `project check ID`, `project report --node ID`. A timeout is not cancellation; resolve unknown sessions before retrying. `job cancel ID` discards a pending result.

Commands use `./uarch.py` with consistent `--store` across a run. For legacy projects see README.md and CLI help. Worker folders and provider policy are not OS sandboxes.
