"""Worker handoffs and the OpenCode adapter. No project or EDA policy here."""

import hashlib
import json
import os
import signal
import sys
from pathlib import Path
import subprocess
import uarch_tree


def text(value):
    return isinstance(value, str) and bool(value.strip())


SUBMISSION = {
    "summary": "what changed",
    "assumptions": "limits and open questions",
    "artifacts": ["relative/path/to/file"],
}


def collect_submission(workspace):
    report = workspace / "submission.json"
    if report.is_symlink():
        raise ValueError("submission must be a local file")
    data = json.loads(report.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(text(data.get(k)) for k in ("summary", "assumptions")):
        raise ValueError("submission needs summary and assumptions")
    files = data.get("artifacts")
    if not isinstance(files, list) or not files:
        raise ValueError("submission needs artifacts")
    hashes = {}
    for name in files:
        if not text(name) or Path(name).is_absolute():
            raise ValueError("artifact must be a relative file")
        path = (workspace / name).resolve(strict=True)
        if path == report:
            continue  # Some workers include the manifest in their deliverable list.
        if not path.is_relative_to(workspace) or not path.is_file():
            raise ValueError(f"invalid artifact: {name}")
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not hashes:
        raise ValueError("artifacts must include a file other than submission.json")
    points = data.get("inferences", [])
    seen = set()
    if not isinstance(points, list):
        raise ValueError("inferences must be a list")
    for point in points:
        if (
            not isinstance(point, dict)
            or not all(text(point.get(k)) for k in ("id", "claim", "evidence", "probe"))
            or point["id"] in seen
        ):
            raise ValueError("each inference needs a unique id, claim, evidence and probe")
        seen.add(point["id"])
    return {
        "summary": data["summary"],
        "assumptions": data["assumptions"],
        "artifacts": hashes,
        "inferences": points,
    }


def session_status(session, cwd):
    """Report OpenCode's last observed outcome without returning its transcript."""
    if not session.startswith("ses_") or not session.replace("_", "").isalnum():
        raise ValueError("expected an OpenCode session ID")
    proc = subprocess.run(
        ["opencode", "session", "export", session], cwd=cwd, capture_output=True, text=True, timeout=15
    )
    if proc.returncode:
        raise ValueError("cannot query OpenCode session in this workspace")
    messages = json.loads(proc.stdout).get("messages", [])
    last = messages[-1] if messages else {}
    return {
        "session_id": session,
        "last_event": last.get("type"),
        "outcome": last.get("outcome") if last.get("type") == "idle" else None,
    }


def run_agent(args, store):
    context = uarch_tree.inspect(store, args.node) if args.node else None
    directory = Path(context["workspace"]) if context else args.cwd
    workspace = directory.resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("worker workspace must be a directory")
    task = args.task.read_text(encoding="utf-8")
    if not task.strip():
        raise ValueError("worker task is empty")

    if args.submit:
        if (workspace / "submission.json").exists():
            raise ValueError("use a fresh workspace for a new submission")
        task += (
            "\nDeliver submission.json in this directory with these fields: "
            + json.dumps(SUBMISSION)
            + ". Do not list submission.json as an artifact. For inferred behavior include inferences: a list of "
            "objects with id, claim, evidence and probe (a discriminating test), all strings. "
            "Do not edit the contract, other nodes or the tree."
        )
    command = [args.backend, "run", "--format", "json"]
    if args.model:
        command.extend(["--model", args.model])
    environment = dict(os.environ)
    if context:
        record = uarch_tree.node_path(store, args.node) / "node.json"
        environment.update(UARCH_NODE=args.node, UARCH_LEVEL=context["level"], UARCH_NODE_FILE=str(record))
        context_fields = ("id", "level", "parent", "intent", "contract", "workspace")
        metadata = {field: context[field] for field in context_fields}
        metadata["environments"] = [
            {**e, "frozen_file": str(store / ".assets" / e["sha256"])}
            for e in context.get("environments", [])
        ]
        topology_node = args.node
        while topology_node:
            candidate = uarch_tree.node_path(store, topology_node) / "structure.json"
            if candidate.is_file():
                metadata["topology_command"] = [
                    sys.executable,
                    str(Path(__file__).resolve().with_name("uarch.py")),
                    "--store",
                    str(store),
                    "topology",
                    "show",
                    topology_node,
                ]
                break
            topology_node = uarch_tree.load_node(store, topology_node)["parent"]
        task = f"Node context:\n{json.dumps(metadata, ensure_ascii=False)}\n\nTask:\n{task}"
    command.extend(["--", task])
    result = {"backend": args.backend, "cwd": str(workspace), "task": str(args.task.resolve())}
    if context:
        result["node"] = args.node
    if args.dry_run:
        return {**result, "status": "dry_run", "argv": command}, 0

    options = {
        "cwd": workspace,
        "env": environment,
        "stdin": subprocess.DEVNULL,
        "stderr": subprocess.PIPE,
        "text": True,
        "timeout": args.timeout,
    }
    timed_out = False
    try:
        if args.event_log:
            with args.event_log.open("x", encoding="utf-8") as event_log:
                process = subprocess.run(command, stdout=event_log, **options)
        else:
            process = subprocess.run(command, stdout=subprocess.PIPE, **options)
        stdout, stderr, exit_code = process.stdout, process.stderr, process.returncode
    except subprocess.TimeoutExpired as error:
        timed_out = True
        stdout, stderr, exit_code = error.stdout, error.stderr, None
    if args.event_log:
        result["event_log"] = str(args.event_log.resolve())
        stdout = args.event_log.read_text(encoding="utf-8")
    if isinstance(stdout, bytes):
        stdout = stdout.decode(errors="replace")
    if isinstance(stderr, bytes):
        stderr = stderr.decode(errors="replace")
    events = []
    for line in (stdout or "").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            events.append(line)
    session_id = next(
        (event["sessionID"] for event in events if isinstance(event, dict) and text(event.get("sessionID"))),
        None,
    )
    failed = exit_code != 0 or any(
        isinstance(event, dict) and event.get("type") == "error" for event in events
    )
    if args.submit and not failed:
        try:
            result["submission"] = collect_submission(workspace)
        except (OSError, ValueError) as error:
            result["submission_error"] = str(error)
            failed = True
    if args.submit and args.event_log:
        events = []  # full events remain in the requested JSONL log
    return {
        **result,
        "status": "timeout" if timed_out else "failed" if failed else "completed",
        "session_id": session_id,
        "exit_code": exit_code,
        "events": events,
        "stderr": stderr,
    }, 124 if timed_out else int(failed)


class OpenCode:
    """The job runner only requires launch(), session_id() and status()."""

    @staticmethod
    def configure(work, editable, checks):
        rules = [{"action": "*", "effect": "deny", "resource": "*"}]
        for action in ("read", "edit"):
            for name in [*editable, "submission.json"]:
                rules.append({"action": action, "effect": "allow", "resource": name})
        if checks:
            rules.append({"action": "shell", "resource": "./uarch-check", "effect": "allow"})
        for action in ("external_directory", "webfetch", "websearch", "subagent"):
            rules.append({"action": action, "resource": "*", "effect": "deny"})
        config = work / "opencode.json"
        config.write_text(json.dumps({"permissions": rules, "agents": {"build": {"permissions": rules}}}))
        config.chmod(0o400)

    @staticmethod
    def launch(work, prompt, editable, model, event_log, errors, cancel):
        env = {
            k: os.environ[k]
            for k in (
                "HOME",
                "PATH",
                "USER",
                "LANG",
                "TMPDIR",
                "XDG_CONFIG_HOME",
                "XDG_DATA_HOME",
                "XDG_CACHE_HOME",
                "XDG_STATE_HOME",
            )
            if k in os.environ
        }
        if cancel.exists():
            return 1
        argv = [
            "opencode",
            "run",
            "--standalone",
            "--agent",
            "build",
            "--format",
            "json",
            "--model",
            model,
            "--",
            prompt,
        ]
        with subprocess.Popen(
            argv,
            cwd=work,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=event_log,
            stderr=errors,
            start_new_session=True,
        ) as proc:
            while True:
                try:
                    return proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    if cancel.exists():
                        os.killpg(proc.pid, signal.SIGTERM)
                        try:
                            return proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            os.killpg(proc.pid, signal.SIGKILL)
                            return proc.wait()

    @staticmethod
    def has_error(log):
        with log.open(errors="replace") as events:
            for line in events:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and event.get("type") == "error":
                    return True
        return False

    @staticmethod
    def session_id(log):
        if log.is_file():
            with log.open(errors="replace") as events:
                for line in events:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and text(event.get("sessionID")):
                        return event["sessionID"]
        return None

    status = staticmethod(session_status)


BACKENDS = {"opencode": OpenCode}
