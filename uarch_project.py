"""Project entry points, local asynchronous jobs and independently checked evidence."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import uarch_check
import subprocess
import sys
import tempfile

import uarch_agent as agent
import uarch_tree as tree


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def files(work):
    result = {}
    for path in work.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"not a regular file: {path.name}")
        if path.is_file():
            result[str(path.relative_to(work))] = digest(path)
    return result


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
    for key in ("editable", "check"):
        values = data.get(key)
        if not isinstance(values, list) or not values or not all(map(agent.text, values)):
            raise ValueError(f"{key} must be a nonempty string list")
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
    for name in data["editable"]:
        if (
            name == "."
            or Path(name).is_absolute()
            or ".." in Path(name).parts
            or str(Path(name)) != name
            or any(c in name for c in "*?[]")
            or Path(name).parts[0]
            in ("submission.json", "opencode.json", "opencode.jsonc", "uarch-check", ".opencode", ".git")
        ):
            raise ValueError(f"expected literal, relative design file: {name}")
    if not all(any(token in arg for arg in data["check"]) for token in ("{work}", "{out}")):
        raise ValueError("check requires {work} and {out}")
    validate(load(data["contract"]))
    return data


def check(store, node, cfg, root):
    info = tree.inspect(store, node)
    path = tree.node_path(store, node)
    if not info["contract"] or info["contract"]["sha256"] != digest(cfg["contract"]):
        raise ValueError("project and node contract differ")
    if digest(path / "contract.json") != info["contract"]["sha256"]:
        raise ValueError("node contract changed")
    if not info["snapshot"]:
        raise ValueError("freeze candidate before independent validation")
    frozen = path / "snapshot/files"
    expected = info["snapshot"]["sha256"]
    run = Path(tempfile.mkdtemp(dir=path, prefix="check-"))
    tree.copy_sources(frozen, run / "inputs")
    before = files(run / "inputs")
    if hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest() != expected:
        raise ValueError("snapshot checksum mismatch")
    out = run / "outputs"
    out.mkdir()
    argv = [arg.replace("{work}", str(run / "inputs")).replace("{out}", str(out)) for arg in cfg["check"]]
    result = out / "result.json"
    record = dict(
        snapshot=expected,
        contract=info["contract"]["sha256"],
        command=cfg["check"],
        log=str(run / "check.log"),
        status="running",
    )
    tree.write_json(path / "check.json", record)
    try:
        with (run / "check.log").open("w") as log:
            proc = subprocess.run(argv, cwd=root, stdout=log, stderr=subprocess.STDOUT)
        if proc.returncode or files(run / "inputs") != before:
            raise ValueError(f"check failed or modified its inputs: {run}")
        if (
            not result.is_file()
            or result.is_symlink()
            or not isinstance(load(result), dict)
            or not load(result)
        ):
            raise ValueError(f"check must produce a nonempty result.json: {run}")
        record.update(status="passed", result=str(result), sha256=digest(result))
    except Exception:
        record.update(status="failed")
        raise
    finally:
        tree.write_json(run / "evidence.json", record)
        tree.write_json(path / "check.json", record)
    return record


def start(args, store, cfg):
    if not args.task.read_text().strip():
        raise ValueError("empty task")
    parent = tree.inspect(store, args.parent)
    if (
        not parent["snapshot"]
        or not parent["contract"]
        or parent["contract"]["sha256"] != digest(cfg["contract"])
    ):
        raise ValueError("need frozen parent with matching contract")
    tree.create_node(
        argparse.Namespace(
            action="fork",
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
        editable=cfg["editable"],
        status="starting",
        inputs=files(path / "work"),
    )
    try:
        if (
            hashlib.sha256(json.dumps(job["inputs"], sort_keys=True).encode()).hexdigest()
            != parent["snapshot"]["sha256"]
        ):
            raise ValueError("parent snapshot changed")
        for name in cfg["editable"]:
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
        verification = uarch_check.setup(path, args.file.resolve().parent, command, info)
        if command:
            job["verification"] = verification
            launcher = work / "uarch-check"
            launcher.write_text(
                "#!/bin/sh\nexec "
                + shlex.join(
                    [sys.executable, "-E", "-s", str(Path(uarch_check.__file__).resolve()), str(path)]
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
        context = dict(
            node=args.node,
            level=info["level"],
            editable=job["editable"],
            environments=[
                {k: env[k] for k in ("id", "scenario_id", "version", "sha256")}
                for env in info["environments"]
            ],
        )
        prompt = (
            args.task.read_text()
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
        with (path / "events.jsonl").open("x") as out, (path / "worker.log").open("x") as err:
            code = backend.launch(
                Path(job["workspace"]),
                (path / "task.txt").read_text(),
                job["editable"],
                job["model"],
                out,
                err,
                path / "cancel",
            )
        job.update(exit_code=code, session_id=backend.session_id(path / "events.jsonl"))
        job["status"] = (
            "discarded"
            if (path / "cancel").exists()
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
        or files(path / "work") != job["inputs"]
    ):
        raise ValueError("workspace moved, frozen or modified")
    handoff = agent.collect_submission(work)
    present = files(work)
    artifacts = handoff["artifacts"]
    controls = job.get("controls", {})
    if any(present.get(name) != expected for name, expected in controls.items()):
        raise ValueError("worker modified a control file")
    if job.get("verification"):
        if not (path / "preflight.json").is_file():
            raise ValueError("worker did not run ./uarch-check")
        check = load(path / "preflight.json")
        if (
            uarch_check.digest_map(load(path / "verification.json")) != job["verification"]
            or check["status"] != "passed"
            or check["verification"] != job["verification"]
            or check["inputs"] != {name: present.get(name) for name in job["editable"]}
        ):
            raise ValueError("worker must pass preflight on the submitted files")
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
    actions.add_parser("show")
    actions.add_parser("init").add_argument("node", nargs="?", default="baseline")
    actions.add_parser("check").add_argument("node")
    actions.add_parser("report").add_argument("--node")
    jobs = commands.add_parser(
        "job", help="dispatch into a private copy and inspect or collect by candidate ID"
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
    root = args.file.resolve().parent
    cfg = project(args.file.resolve(), validate)
    if args.command == "job":
        return start(args, store, cfg)
    if args.action == "show":
        return {**cfg, "source": str(cfg["source"]), "contract": str(cfg["contract"]), "store": str(store)}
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
                ),
                store,
            )
        finally:
            os.chdir(previous)
        return tree.freeze(store, args.node)
    if args.action == "check":
        return check(store, args.node, cfg, root)
    output = store.parent / "report.html"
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
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    return {"report": str(output)}


if __name__ == "__main__":
    worker(Path(sys.argv[1]))
