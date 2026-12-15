"""Exercise a worker's L1 policy in the existing closed-loop two-scenario harness."""

import argparse
import ast
import builtins
import json
from pathlib import Path
import random

from .model import IDLE, Outputs
from .performance import evaluate, rtl_run
from uarch_tree import digest

SEEDS = (17, 41, 97, 131, 257)


def policy(path):
    # Small expression subset for this public benchmark, not an OS sandbox.
    tree = ast.parse(path.read_text())
    allowed = {
        name: fn
        for name, fn in vars(builtins).items()
        if name in ("min", "max", "range", "len", "sum", "abs", "int")
    }
    for node in ast.walk(tree):
        if isinstance(
            node,
            (
                ast.Import,
                ast.ImportFrom,
                ast.Attribute,
                ast.ClassDef,
                ast.Global,
                ast.Nonlocal,
                ast.With,
                ast.AsyncFunctionDef,
                ast.Lambda,
            ),
        ):
            raise ValueError(f"not supported in policy: {type(node).__name__}")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in allowed):
            raise ValueError("only the provided integer helpers may be called")
    namespace = {"__builtins__": allowed}
    exec(compile(tree, "policy.py", "exec"), namespace)
    if not callable(namespace.get("choose")):
        raise ValueError("policy must define choose(valid, state, n, m)")
    return namespace["choose"]


def exercise(cfg, choose):
    n, m = cfg["sources"], cfg["destinations"]
    state, held = {}, None

    def step(*, rst, in_valid, in_data, out_ready):
        nonlocal held
        if rst:
            state.clear()
            held = None
        if rst or not in_valid:
            return IDLE, 0
        src, dst = held if held is not None else choose(in_valid, state, n, m)
        if type(src) is not int or type(dst) is not int or not 0 <= src < n or not (1 << src) & in_valid:
            raise ValueError(f"illegal source/destination {src}/{dst} for mask {in_valid}")
        held = None if out_ready else (src, dst)
        return Outputs(1 << src if out_ready else 0, True, in_data[src], src), dst

    return evaluate({"write": cfg, "read": cfg}, step)


def holdout(seed):
    rng = random.Random(seed)
    return dict(
        sources=4,
        destinations=4,
        fifo_depth=4,
        repeats=1,
        write_pattern=rng.choices(range(4), weights=[6, 3, 2, 1], k=193),
        read_arrival_masks=[
            sum(1 << i for i, p in enumerate((0.47, 0.24, 0.14, 0.08)) if rng.random() < p)
            for _ in range(160)
        ],
        ready_pattern=[int(rng.random() > 0.3) for _ in range(63)] + [1],
    )


def compare(reference, actual, boundary):
    """Cycle equality is the safe default. Relax only with explicit observable bounds."""
    mode = boundary.get("comparison", "cycle")
    if mode == "cycle":
        if reference != actual:
            for scenario, rows in reference[1].items():
                for i, (expected, got) in enumerate(zip(rows, actual[1][scenario])):
                    if expected != got:
                        raise ValueError(f"{scenario} cycle={i}: expected {expected}, got {got}")
            raise ValueError("RTL length or metric mismatch")
        return
    bounds = boundary.get("maxima")
    if mode != "outcome" or not isinstance(bounds, dict) or not bounds:
        raise ValueError("outcome comparison requires explicit scenario.metric maxima")
    for key, limit in bounds.items():
        scenario, _, metric = key.partition(".")
        value = actual[0].get(scenario, {}).get(metric)
        if type(value) is not int or type(limit) is not int or limit < 0 or value > limit:
            raise ValueError(f"outcome bound failed: {key}={value}, limit={limit}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--env", type=Path, required=True)
    ap.add_argument("--accept", action="store_true")
    ap.add_argument("--contract", type=Path)
    ap.add_argument(
        "--compare-rtl",
        type=Path,
        help="check this router RTL directory against the contract (default: cycle)",
    )
    args = ap.parse_args()
    contract = json.loads(args.contract.read_text()) if args.contract else {}
    boundary = contract.get("implementation", {}).get("L2", {})
    envs = json.loads(args.env.read_text())
    if (
        len(envs) != 2
        or {e["scenario_id"] for e in envs} != {"write", "read"}
        or len({e["sha256"] for e in envs}) != 1
    ):
        raise ValueError("expected shared read/write configuration")
    if any(digest(Path(e["path"])) != e["sha256"] for e in envs):
        raise ValueError("environment digest mismatch")
    if envs[0]["level"] == "L2":
        args.compare_rtl = args.work
    cfg = json.loads(Path(envs[0]["path"]).read_text())
    source = args.work / "policy.py"
    mode = boundary.get("comparison", "cycle")
    choose = None if args.compare_rtl and mode == "outcome" else policy(source)
    workloads = {"public": cfg}
    if args.accept:
        workloads.update({str(seed): holdout(seed) for seed in SEEDS})
    results, cycles = {}, {}
    for key, traffic in workloads.items():
        reference = exercise(traffic, choose) if choose else None
        if args.compare_rtl:
            rtl = rtl_run({"write": traffic, "read": traffic}, args.compare_rtl, args.out / key)
            compare(reference, rtl, boundary)
            metrics, traces = rtl  # always measure the DUT, not its software guide
            cycles[key] = {scenario: len(trace) for scenario, trace in traces.items()}
        else:
            metrics, traces = reference
        results[key] = metrics
    data = dict(environment_sha256=envs[0]["sha256"], workloads=results)
    if choose:
        data["policy_sha256"] = digest(source)
    if args.compare_rtl:
        data["comparison"] = mode
        data["matched_cycles" if mode == "cycle" else "evaluated_cycles"] = cycles
        data["matched_rtl" if mode == "cycle" else "evaluated_rtl"] = {
            name: digest(args.compare_rtl / name)
            for name in ("rr_arbiter.sv", "router.sv")
            if (args.compare_rtl / name).is_file()
        }
    (args.out / "result.json").write_text(json.dumps(data, indent=2) + "\n")
    print(json.dumps(results))


if __name__ == "__main__":
    main()
