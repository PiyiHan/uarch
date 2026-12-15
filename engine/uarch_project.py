"""Project entry points, local asynchronous jobs and independently checked evidence."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import tempfile

import uarch_agent as agent
import uarch_check
import uarch_eda
import uarch_cases
import uarch_tree as tree
from uarch_tree import digest, digest_map, file_hashes, load


def project(path, validate):
    data = load(path)
    if not isinstance(data, dict):
        raise ValueError("expected a project object")
    for key in ("contract", "source"):
        if not agent.text(data.get(key)):
            raise ValueError(f"project requires {key}")
        data[key] = (path.parent / data[key]).resolve(strict=True)
    if data.get("level") not in tree.LEVELS:
        raise ValueError("expected project level L0 through L3")
    editable = data.get("editable")
    groups = editable if isinstance(editable, dict) else {data["level"]: editable}
    if data["level"] not in groups or any(level not in tree.LEVELS for level in groups):
        raise ValueError("editable must cover the starting level")
    for values in [*groups.values(), data.get("check")]:
        if not isinstance(values, list) or not values or not all(map(agent.text, values)):
            raise ValueError("editable and check require nonempty string lists")
    if type(data.get("check_timeout", 600)) is not int or data.get("check_timeout", 600) < 1:
        raise ValueError("check_timeout must be positive seconds")
    budget = data.get("budget", {})
    if (
        not isinstance(budget, dict)
        or set(budget) - {"max_checks", "timeout_seconds"}
        or any(type(v) is not int or v < 1 for v in budget.values())
    ):
        raise ValueError("budget accepts positive max_checks and timeout_seconds")
    names = data.get("verification_files", [])
    if not isinstance(names, list) or any(
        not agent.text(n) or Path(n).is_absolute() or ".." in Path(n).parts for n in names
    ):
        raise ValueError("verification_files must be project-relative filenames")
    checks = data.get("worker_checks", {})
    if not isinstance(checks, dict):
        raise ValueError("worker_checks must map levels to command arrays")
    for level, argv in checks.items():
        if (
            level not in tree.LEVELS
            or not isinstance(argv, list)
            or not all(map(agent.text, argv))
            or not any("{work}" in arg for arg in argv)
        ):
            raise ValueError("worker_checks require a level and an argv with {work}")
    fast = data.get("fast_rtl", {})
    if not isinstance(fast, dict) or any(k not in tree.LEVELS for k in fast):
        raise ValueError("fast_rtl must map levels to synthesis settings")
    for recipe in fast.values():
        uarch_eda.validate_fast(recipe)
    for name in (n for group in groups.values() for n in group):
        if (
            name == "."
            or Path(name).is_absolute()
            or ".." in Path(name).parts
            or str(Path(name)) != name
            or any(c in name for c in "*?[]")
            or Path(name).parts[0]
            in (
                "submission.json",
                "opencode.json",
                "opencode.jsonc",
                "uarch-check",
                ".opencode",
                ".git",
                ".ruff_cache",
            )
        ):
            raise ValueError(f"expected literal, relative design file: {name}")
    if not all(any(token in arg for arg in data["check"]) for token in ("{work}", "{out}")):
        raise ValueError("check requires {work} and {out}")
    validate(load(data["contract"]))
    return data


def check_dependencies(node, cfg, root):
    if set(cfg.get("verification_files", [])) != set(node.get("verification_files", {})) or node.get(
        "project_root", str(root)
    ) != str(root):
        raise ValueError("validation dependency list or root changed; use a new baseline")
    if cfg.get("fast_rtl", {}) != node.get("fast_rtl", {}):
        raise ValueError("fast RTL settings changed; start a new baseline")
    tree.verify_dependencies(node)


def check(store, node, cfg, manifest):
    root = manifest.parent
    info = tree.inspect(store, node)
    path = tree.node_path(store, node)
    if not info["snapshot"]:
        raise ValueError("freeze candidate before independent validation")
    expected = info["snapshot"]["sha256"]
    run = Path(tempfile.mkdtemp(dir=path, prefix="check-"))
    record = dict(
        snapshot=expected,
        manifest=str(manifest),
        contract=(info["contract"] or {}).get("sha256"),
        environments=info["environments"],
        verification_files=info.get("verification_files", {}),
        command=cfg["check"],
        log=str(run / "check.log"),
        status="running",
    )
    tree.write_json(path / "check.json", record)
    try:
        if (
            record["contract"] != digest(cfg["contract"])
            or digest(path / "contract.json") != record["contract"]
        ):
            raise ValueError("project and node contract differ")
        check_dependencies(info, cfg, root)
        tree.copy_sources(path / "snapshot/files", run / "inputs")
        before = file_hashes(run / "inputs")
        if digest_map(before) != expected:
            raise ValueError("snapshot checksum mismatch")
        argv = uarch_check.check_command(path, run, info["environments"], cfg["check"])
        fast = info.get("fast_rtl", {}).get(info["level"])
        if fast:
            record["fast_rtl"] = uarch_eda.fast_rtl(run / "inputs", run / "outputs", fast)
        result = run / "outputs/result.json"
        with (run / "check.log").open("w") as log:
            proc = subprocess.run(
                argv,
                cwd=root,
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                timeout=cfg.get("check_timeout", 600),
                env=dict(
                    os.environ,
                    PYTHONDONTWRITEBYTECODE="1",
                    PYTHONPATH=str(Path(__file__).resolve().parent),
                ),
            )
        if file_hashes(run / "inputs") != before:
            raise ValueError(f"check modified its inputs: {run}")
        if proc.returncode:
            raise ValueError(f"check exited {proc.returncode}; see {run / 'check.log'}")
        data = load(result) if result.is_file() and not result.is_symlink() else None
        if not isinstance(data, dict) or not data:
            raise ValueError(f"check must produce a nonempty result.json: {run}")
        check_dependencies(info, cfg, root)
        observed = {}
        fields = uarch_check.metrics(load(path / "contract.json"), info["level"])
        if fields and ("workloads" in data or any("levels" in f or "gate" in f for f in fields)):
            observed = uarch_check.measurements(data, fields)
        record.update(status="passed", result=str(result), sha256=digest(result))
    except Exception as exc:
        if not (run / "check.log").exists():
            (run / "check.log").write_text(str(exc) + "\n")
        record.update(status="failed", error=str(exc))
        raise
    finally:
        tree.write_json(run / "evidence.json", record)
        tree.write_json(path / "check.json", record)
    return {**record, "measurements": observed}


def start(args, store, cfg):
    task = args.task.read_text().strip()
    if not task:
        raise ValueError("empty task")
    parent = tree.inspect(store, args.parent)
    if (
        not parent["snapshot"]
        or not parent["contract"]
        or parent["contract"]["sha256"] != digest(cfg["contract"])
    ):
        raise ValueError("need frozen parent with matching contract")
    check_dependencies(parent, cfg, args.file.resolve().parent)
    level = args.level or parent["level"]
    editable = cfg["editable"]
    if isinstance(editable, dict):
        if level not in editable:
            raise ValueError(f"no editable files configured for {level}")
        editable = editable[level]
    fast = cfg.get("fast_rtl", {}).get(level)
    if fast and not cfg.get("worker_checks", {}).get(level):
        raise ValueError("configure a worker check for this fast_rtl level")
    tree.create_node(
        argparse.Namespace(
            action="fork",
            managed=True,
            node=args.node,
            parent=args.parent,
            level=args.level or parent["level"],
            contract=None,
            intent=args.intent,
        ),
        store,
    )
    path = tree.node_path(store, args.node)
    work = Path(tempfile.mkdtemp(prefix="uarch-worker-")).resolve()
    job = dict(
        id=args.node,
        backend=args.backend,
        model=args.model,
        workspace=str(work),
        editable=editable,
        status="starting",
        budget=cfg.get("budget", {}),
        inputs=file_hashes(path / "work"),
    )
    try:
        for name in editable:
            source = path / "work" / name
            if source.is_file():
                from uarch_eda import envelope

                if envelope(source):
                    raise ValueError("refusing to dispatch a marked protected source")
                dest = work / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
        info = tree.load_node(store, args.node)
        command = cfg.get("worker_checks", {}).get(info["level"])
        policy = "The controller will verify the result. No shell access."
        verification = uarch_check.setup(path, args.file.resolve().parent, command, info, fast)
        if command:
            job["verification"] = verification
            launcher = work / "uarch-check"
            launcher.write_text(
                "#!/bin/sh\nexec "
                + shlex.join(
                    [
                        sys.executable,
                        "-E",
                        "-s",
                        str(Path(uarch_check.__file__).resolve()),
                        str(path),
                    ]
                )
                + "\n"
            )
            launcher.chmod(0o500)
            policy = (
                "Run exactly ./uarch-check with no arguments using shell. Inspect failures, fix and "
                "rerun until it passes on the final files. No other shell commands. "
            )
        agent.BACKENDS[args.backend].configure(work, job["editable"], bool(command))
        job["controls"] = {
            name: digest(work / name) for name in ("opencode.json", "uarch-check") if (work / name).is_file()
        }
        if fast:
            policy += (
                "The check runs Yosys synthesis and Verilator lint before functional tests. "
                "Fix failures here. Match observable requirements, not software state or loops. "
                "Consider cheaper equivalent state/logic and overflow. Tool metrics are attached automatically. "
            )
        contract = load(path / "contract.json")
        boundary = contract.get("implementation", {}).get(level, {})
        context = dict(
            implementation=boundary,
            gates=[
                {k: m[k] for k in ("scenario_id", "id", "unit", "gate")}
                for m in uarch_check.metrics(contract, level)
                if "gate" in m
            ],
            proxy_limits=fast.get("maxima", {}) if fast else {},
            node=args.node,
            level=info["level"],
            editable=job["editable"],
            budget=job["budget"],
            environments=[
                {k: env[k] for k in ("id", "scenario_id", "version", "sha256")}
                for env in info["environments"]
            ],
        )
        prompt = (
            task
            + "\n"
            + policy
            + " Work only on the listed editable files.\n"
            + json.dumps(context)
            + "\nWrite submission.json (do not list itself): "
            + json.dumps(agent.SUBMISSION)
        )
        (path / "task.txt").write_text(prompt)
        tree.write_json(path / "job.json", job)
        with (path / "runner.log").open("w") as log:
            subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), str(path)],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
    except Exception:
        tree.write_json(path / "job.json", {**job, "status": "failed"})
        raise
    return {"id": args.node, "status": "starting", "workspace": str(work)}


def worker(path):
    job = load(path / "job.json")
    backend = agent.BACKENDS[job["backend"]]
    job.update(status="running", pid=os.getpid())
    tree.write_json(path / "job.json", job)
    try:
        with (
            (path / "events.jsonl").open("x") as out,
            (path / "worker.log").open("x") as err,
        ):
            code = backend.launch(
                Path(job["workspace"]),
                (path / "task.txt").read_text(),
                job["model"],
                out,
                err,
                path / "cancel",
                job.get("budget", {}).get("timeout_seconds"),
            )
        job.update(exit_code=code, session_id=backend.session_id(path / "events.jsonl"))
        job["status"] = (
            "discarded"
            if (path / "cancel").exists()
            else "timed_out"
            if code is None
            else "returned"
            if code == 0 and not backend.has_error(path / "events.jsonl")
            else "failed"
        )
    except Exception as exc:
        job.update(status="failed", error=str(exc))
    tree.write_json(path / "job.json", job)


def status(path):
    job = load(path / "job.json")
    backend = agent.BACKENDS[job["backend"]]
    job["session_id"] = job.get("session_id") or backend.session_id(path / "events.jsonl")
    job["checks_used"] = sum(1 for _ in path.glob("preflight-*"))
    if job["status"] == "running":
        try:
            os.kill(job["pid"], 0)
        except ProcessLookupError:
            job["status"] = "unknown"
    if (path / "cancel").exists():
        job["status"] = "stopping" if job["status"] in ("running", "starting") else "discarded"
        return job
    if job["status"] == "unknown" and job["session_id"]:
        last = backend.status(job["session_id"], job["workspace"])
        if last["outcome"]:
            job["status"] = "returned" if last["outcome"] == "succeeded" else "failed"
    return job


def collect(path):
    job = status(path)
    if job["status"] == "collected":
        return load(path / "handoff.json")
    if job["status"] != "returned":
        raise ValueError(f"job {job['id']}: {job['status']}; not ready for collection")
    work = Path(job["workspace"])
    if (
        work.is_symlink()
        or (path / "work").is_symlink()
        or (path / "snapshot").exists()
        or file_hashes(path / "work") != job["inputs"]
    ):
        raise ValueError("workspace moved, frozen or modified")
    tree.verify_dependencies(load(path / "node.json"))
    handoff = agent.collect_submission(work)
    # Language servers may create cache files; never import them. file_hashes() still rejects links.
    present = {name: h for name, h in file_hashes(work).items() if not name.startswith(".ruff_cache/")}
    artifacts = handoff["artifacts"]
    controls = job.get("controls", {})
    if any(present.get(name) != expected for name, expected in controls.items()):
        raise ValueError("worker modified a control file")
    if job.get("verification"):
        if not (path / "preflight.json").is_file():
            raise ValueError("worker did not run ./uarch-check")
        check = load(path / "preflight.json")
        if (
            digest_map(load(path / "verification.json")) != job["verification"]
            or check["status"] != "passed"
            or check["verification"] != job["verification"]
            or check["inputs"] != {name: present.get(name) for name in job["editable"]}
        ):
            raise ValueError("worker must pass preflight on the submitted files")
        if load(path / "verification.json").get("fast_rtl"):
            if not check.get("fast_rtl") or load(path / check["attempt"] / "evidence.json") != check:
                raise ValueError("missing or mismatched fast RTL evidence")
            handoff["fast_rtl"] = check["fast_rtl"]
        handoff["preflight"] = check["attempt"]
    if set(present) - set(job["editable"]) - set(controls) - {"submission.json"} or not set(artifacts) <= set(
        job["editable"]
    ):
        raise ValueError("worker exceeded editable file list")
    for name in job["editable"]:
        if name not in artifacts and present.get(name) != job["inputs"].get(name):
            raise ValueError(f"unreported change: {name}")
    with tempfile.TemporaryDirectory(dir=path) as staging:
        for name, checksum in artifacts.items():
            tmp = Path(staging) / name
            tmp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(work / name, tmp)
            if digest(tmp) != checksum:
                raise ValueError("worker output changed during collection")
        for name in artifacts:
            dest = path / "work" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            (Path(staging) / name).replace(dest)
    tree.write_json(path / "handoff.json", handoff)
    tree.write_json(path / "job.json", {**job, "status": "collected"})
    return handoff


def add_commands(commands):
    p = commands.add_parser("project", help="resolve project, validate frozen nodes or render evidence")
    p.add_argument("--file", type=Path, default=Path("uarch.project.json"))
    actions = p.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create", help="copy a template or raw design inputs to a new workspace")
    create.add_argument("template", type=Path)
    create.add_argument("destination", type=Path)
    create.add_argument(
        "--include",
        action="append",
        metavar="NAME",
        help="copy only this top-level file or directory (repeatable)",
    )
    actions.add_parser("show")
    actions.add_parser("init").add_argument("node", nargs="?", default="baseline")
    actions.add_parser("check").add_argument("node")
    actions.add_parser("report").add_argument("--node")
    export = actions.add_parser("export", help="publish one independently checked snapshot, not a promotion")
    export.add_argument("node")
    export.add_argument("--out", type=Path)
    jobs = commands.add_parser(
        "job",
        help="dispatch into a private copy and inspect or collect by candidate ID",
    )
    sub = jobs.add_subparsers(dest="action", required=True)
    launch = sub.add_parser("start")
    launch.add_argument("--file", type=Path, default=Path("uarch.project.json"))
    launch.add_argument("node")
    launch.add_argument("--parent", default="baseline")
    launch.add_argument("--level", choices=tree.LEVELS)
    launch.add_argument("--intent")
    launch.add_argument("--task", type=Path, required=True)
    launch.add_argument("--backend", choices=agent.BACKENDS, default="opencode")
    launch.add_argument("--model", required=True)
    for action in ("status", "collect", "cancel"):
        sub.add_parser(action).add_argument("node")


def run(args, store, validate):
    if args.command == "job" and args.action != "start":
        path = tree.node_path(store, args.node)
        if args.action == "status":
            return {k: v for k, v in status(path).items() if k != "inputs"}
        with (path / "collect.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.action == "cancel":
                if status(path)["status"] == "collected":
                    raise ValueError("cannot cancel an imported submission")
                (path / "cancel").touch()
                return {"id": args.node, "status": status(path)["status"]}
            return collect(path)
    if args.action == "create":
        source = args.template.resolve(strict=True)
        dest = args.destination.resolve()
        if dest.exists() or dest.is_relative_to(source) or not source.is_dir():
            raise ValueError("choose a new workspace outside the template")
        exclude = {".git", ".uarch", "reports", "exports", "__pycache__", ".ruff_cache", ".pytest_cache"}
        available = {p.name for p in source.iterdir()} - exclude
        if args.include:
            selected = set(args.include)
            if not selected <= available:
                raise ValueError(f"unknown or reserved input: {sorted(selected - available)}")
            exclude.update(available - selected)
        elif not available:
            raise ValueError("no project inputs found")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            stage = Path(tmp) / "workspace"
            tree.copy_sources(source, stage, exclude=exclude)
            configured = (stage / "uarch.project.json").exists()
            if configured:
                cfg = project(stage / "uarch.project.json", validate)
                if any(not cfg[k].is_relative_to(stage) for k in ("contract", "source")):
                    raise ValueError("template source and contract must be inside the design")
            (stage / "reports").mkdir()
            stage.rename(dest)
        return {"workspace": str(dest), "manifest": str(dest / "uarch.project.json") if configured else None}
    root = args.file.resolve().parent
    if not args.file.exists() and args.file == Path("uarch.project.json"):
        if args.command == "project" and args.action == "show":
            # Inventory only: do not guess a level, approve a design, or run an imported script.
            return {
                "entry": "unconfigured",
                "manifest": None,
                "workspace": str(root),
                "inputs": sorted(
                    p.name
                    for p in root.iterdir()
                    if not p.name.startswith(".") and p.name not in ("reports", "exports", "__pycache__")
                ),
            }
        raise ValueError("unconfigured workspace: supply uarch.project.json and a contract before running")
    cfg = project(args.file.resolve(), validate)
    if args.command == "job":
        return start(args, store, cfg)
    if args.action == "show":
        contract = load(cfg["contract"])
        return {
            **cfg,
            "source": str(cfg["source"]),
            "contract": str(cfg["contract"]),
            "store": str(store),
            "entry": "rtl-first" if cfg["level"] in ("L2", "L3") else "model-first",
            "rtl_files": sorted(
                str(p.relative_to(cfg["source"]))
                for p in cfg["source"].rglob("*")
                if p.is_file() and p.suffix in (".v", ".sv")
            ),
            "tests": uarch_cases.inventory(contract, root),
        }
    if args.action == "init":
        previous = Path.cwd()
        try:
            os.chdir(root)
            tree.create_node(
                argparse.Namespace(
                    action="init",
                    node=args.node,
                    level=cfg["level"],
                    source=cfg["source"],
                    contract=cfg["contract"],
                    intent="baseline",
                    project_info=dict(
                        project_root=str(root),
                        fast_rtl=cfg.get("fast_rtl", {}),
                        verification_files={n: digest(root / n) for n in cfg.get("verification_files", [])},
                    ),
                ),
                store,
            )
        finally:
            os.chdir(previous)
        return tree.freeze(store, args.node)
    if args.action == "check":
        return check(store, args.node, cfg, args.file.resolve())
    output = (
        root / "reports" / "index.html" if store == root / ".uarch/tree" else store.parent / "report.html"
    )
    cmd = [
        sys.executable,
        str(Path(__file__).with_name("render_report.py")),
        "--store",
        str(store),
        "--contract",
        str(cfg["contract"]),
        "--output",
        str(output),
    ]
    if args.node:
        cmd.extend(["--node", args.node])
    cmd.extend(["--project", str(args.file.resolve())])
    if args.action == "export":
        path = tree.node_path(store, args.node)
        info = tree.inspect(store, args.node)
        evidence = load(path / "check.json")
        result = tree.checked_result(path, info, evidence)
        if evidence.get("manifest") != str(args.file.resolve()):
            raise ValueError("export with the manifest used for validation")
        target = (args.out or root / "exports" / args.node).resolve()
        if target.exists() or target.is_relative_to(store) or target.is_relative_to(cfg["source"]):
            raise ValueError("export requires a new destination outside the tree and source")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            stage = Path(temp) / "export"
            stage.mkdir()
            tree.copy_sources(path / "snapshot/files", stage / "source")
            for name in ("node.json", "contract.json", "check.json", "assessment.json"):
                if (path / name).is_file():
                    shutil.copyfile(path / name, stage / name)
            shutil.copyfile(result, stage / "result.json")
            ancestry = []
            cursor = info
            while cursor:
                ancestry.append(
                    {
                        k: cursor[k]
                        for k in (
                            "id",
                            "level",
                            "intent",
                            "parent_snapshot",
                            "parent_approval",
                            "designer_decisions",
                            "agent_recommendations",
                        )
                        if k in cursor
                    }
                )
                cursor = tree.load_node(store, cursor["parent"]) if cursor["parent"] else None
            tree.write_json(stage / "decisions.json", list(reversed(ancestry)))
            if (
                digest_map(file_hashes(stage / "source")) != evidence["snapshot"]
                or digest(stage / "result.json") != evidence["sha256"]
            ):
                raise ValueError("export inputs changed during copy")
            cmd[cmd.index("--output") + 1] = str(stage / "report.html")
            subprocess.run([*cmd, "--only-node"], check=True, stdout=subprocess.DEVNULL)
            stage.rename(target)
        return {"export": str(target), "snapshot": evidence["snapshot"]}
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    return {"report": str(output)}


if __name__ == "__main__":
    worker(Path(sys.argv[1]))
