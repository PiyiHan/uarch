#!/usr/bin/env python3
"""Minimal CLI for a versioned design contract and a worker invocation."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

import uarch_topology
import uarch_tree
import uarch_cases
import uarch_eda
import uarch_project
from uarch_agent import collect_submission, run_agent, session_status


COLLECTIONS = ("constraints", "objectives", "scenarios", "metrics", "open_questions")


def read_contract(path):
    source = path.read_bytes()
    contract = json.loads(source)
    if not isinstance(contract, dict):
        raise ValueError("contract must be a JSON object")
    return contract, hashlib.sha256(source).hexdigest()


def positive_integer(value):
    return type(value) is int and value > 0


def text(value):
    return isinstance(value, str) and bool(value.strip())


def validate(contract):
    for field in ("design", "spec_ref"):
        if not text(contract.get(field)):
            raise ValueError(f"{field} must be a nonempty string")
    revision = contract.get("revision")
    if not positive_integer(revision):
        raise ValueError("revision must be a positive integer")
    if "parent_revision" in contract:
        parent = contract["parent_revision"]
        if not positive_integer(parent) or parent >= revision:
            raise ValueError("parent_revision must be positive and less than revision")
    status = contract.get("status")
    if status not in ("draft", "approved"):
        raise ValueError("status must be draft or approved")

    ids = {}
    for field in COLLECTIONS:
        items = contract.get(field, [] if field == "metrics" and status == "draft" else None)
        if not isinstance(items, list):
            raise ValueError(f"{field} must be a list")
        ids[field] = set()
        for item in items:
            if not isinstance(item, dict) or not text(item.get("id")):
                raise ValueError(f"each item in {field} must have a nonempty id")
            if item["id"] in ids[field]:
                raise ValueError(f"duplicate id in {field}: {item['id']}")
            ids[field].add(item["id"])

    for scenario in contract["scenarios"]:
        if not positive_integer(scenario.get("version")):
            raise ValueError(f"scenario {scenario['id']} needs a positive version")
    for metric in contract.get("metrics", []):
        levels = metric.get("levels", list(uarch_tree.LEVELS))
        if not isinstance(levels, list) or not levels or any(x not in uarch_tree.LEVELS for x in levels) or len(set(levels)) != len(levels):
            raise ValueError(f"invalid levels for metric {metric['id']}")
        if not text(metric.get("scenario_id")) or metric["scenario_id"] not in ids["scenarios"]:
            raise ValueError(f"metric {metric['id']} references an unknown scenario")
        if not text(metric.get("unit")) or metric.get("direction") not in ("minimize", "maximize"):
            raise ValueError(f"metric {metric['id']} needs a unit and direction")

        if "gate" in metric:
            gate = metric["gate"]
            if (not isinstance(gate, dict) or not gate or gate.keys() - {"min", "max"}
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in gate.values())
                    or gate.get("min", -math.inf) > gate.get("max", math.inf)):
                raise ValueError(f"invalid gate for metric {metric['id']}: expected finite min and/or max")
    if "scoring" in contract and not text(contract["scoring"]):
        raise ValueError("scoring must describe a formula or reference a project scorer")
    boundary = contract.get('implementation',{})
    if not isinstance(boundary,dict) or any(k not in uarch_tree.LEVELS or not isinstance(v,dict) for k,v in boundary.items()):
        raise ValueError('implementation must map levels to objects')
    tests = uarch_cases.inventory(contract)
    unresolved = []
    for objective in contract["objectives"]:
        if not text(objective.get("intent")):
            raise ValueError(f"objective {objective['id']} needs an intent")
        if "metric_id" not in objective:
            unresolved.append(objective["id"])
        elif not text(objective["metric_id"]) or objective["metric_id"] not in ids["metrics"]:
            raise ValueError(f"objective {objective['id']} references an unknown metric")
    return {
        "valid": True,
        "unlinked_test_points": tests["unlinked_points"],
        "ready_for_comparison": status == "approved" and bool(contract["objectives"]) and not unresolved,
        "objectives_without_metrics": unresolved,
        "open_questions": contract["open_questions"],
    }


def contract_command(args):
    contract, _ = read_contract(args.contract)
    report = validate(contract)
    if args.action == "show":
        return contract, 0
    if args.action == "validate":
        return report, 0
    other, _ = read_contract(args.other)
    validate(other)
    if contract["design"] != other["design"]:
        raise ValueError("contract diff requires two revisions of the same design")
    changes = {
        field: {"before": contract.get(field), "after": other.get(field)}
        for field in contract.keys() | other.keys()
        if (field in contract) != (field in other) or contract.get(field) != other.get(field)
    }
    return {"design": contract["design"], "changes": changes}, 0




def main():
    parser = argparse.ArgumentParser(prog="uarch")
    parser.add_argument("-C", "--workspace", type=Path, help="resolve commands in this workspace")
    parser.add_argument("--store", type=Path, default=Path(".uarch/tree"))
    commands = parser.add_subparsers(dest="command", required=True)
    contract = commands.add_parser("contract").add_subparsers(dest="action", required=True)
    for action in ("show", "validate", "diff"):
        command = contract.add_parser(action)
        command.add_argument("contract", type=Path)
        if action == "diff":
            command.add_argument("other", type=Path)
    worker = commands.add_parser("agent").add_subparsers(dest="action", required=True)
    status = worker.add_parser('status', help='check OpenCode outcome after client timeout')
    status.add_argument('session')
    status.add_argument('--cwd', type=Path, default=Path.cwd())
    collect = worker.add_parser('collect', help='validate an existing worker handoff without launching a model')
    collect.add_argument('--cwd', type=Path, required=True)
    run = worker.add_parser("run")
    run.add_argument('--submit', action='store_true', help='request and validate submission.json')
    run.add_argument("--backend", choices=("opencode",), default="opencode")
    run.add_argument('--cwd', type=Path, required=True, help='standalone task only; use job start for nodes')
    run.add_argument("--task", type=Path, required=True)
    run.add_argument("--model")
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--timeout", type=int, metavar="SECONDS")
    run.add_argument("--event-log", type=Path, metavar="NEW_JSONL_FILE")

    uarch_project.add_commands(commands)
    uarch_eda.add_commands(commands)
    uarch_cases.add_commands(commands)
    uarch_tree.add_commands(commands)
    uarch_topology.add_commands(commands)
    args = parser.parse_args()
    if args.command == "agent" and args.action == "run" and args.timeout is not None and args.timeout < 1:
        parser.error("--timeout must be positive")
    try:
        if args.workspace:
            import os
            os.chdir(args.workspace)
        store = args.store.resolve()
        if args.command in ("project", "job"):
            result, code = uarch_project.run(args, store, validate), 0
        elif args.command == "contract":
            result, code = contract_command(args)
        elif args.command == "eda":
            result, code = uarch_eda.cli(args), 0
        elif args.command == "cases":
            result, code = uarch_cases.run(args), 0
        elif args.command == "agent":
            if args.action == 'status':
                result, code = session_status(args.session, args.cwd), 0
            elif args.action == 'collect':
                result, code = collect_submission(args.cwd.resolve(strict=True)), 0
            else:
                result, code = run_agent(args)
        else:
            handler = uarch_tree if args.command == "tree" else uarch_topology
            result, code = handler.run(args, store), 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
