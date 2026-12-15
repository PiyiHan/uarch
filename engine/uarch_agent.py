"""Worker handoffs and the OpenCode adapter. No project or EDA policy here."""

import json
import os
import signal
import time
from tempfile import TemporaryDirectory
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
        hashes[name] = uarch_tree.digest(path)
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


def run_agent(args):
    """Standalone compatibility entry for non-node tasks, using the same backend."""
    work = args.cwd.resolve(strict=True)
    task = args.task.read_text().strip()
    if not work.is_dir() or not task:
        raise ValueError("expected an existing workspace and a nonempty task")
    if args.submit:
        if (work / "submission.json").exists():
            raise ValueError("use a fresh workspace for a new submission")
        task += "\nWrite submission.json: " + json.dumps(SUBMISSION)
    backend = BACKENDS[args.backend]
    if args.dry_run:
        return {"cwd": str(work), "argv": backend.argv(task, args.model)}, 0
    with TemporaryDirectory() as temp:
        log = args.event_log or Path(temp) / "events.jsonl"
        errors = Path(temp) / "errors"
        with log.open("x") as out, errors.open("w") as err:
            code = backend.launch(work, task, args.model, out, err, timeout=args.timeout)
        status = "timeout" if code is None else "failed" if code or backend.has_error(log) else "completed"
        result = dict(
            status=status, session_id=backend.session_id(log), exit_code=code, stderr=errors.read_text()
        )
        if args.event_log:
            result["event_log"] = str(log.resolve())
        else:
            result["events"] = list(backend.events(log))
        if args.submit and status == "completed":
            result["submission"] = collect_submission(work)
        return result, 124 if code is None else int(status != "completed")


class OpenCode:
    """OpenCode provider configuration, process lifecycle and event decoding."""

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
    def argv(prompt, model):
        argv = ["opencode", "run", "--standalone", "--agent", "build", "--format", "json"]
        if model:
            argv += ["--model", model]
        return [*argv, "--", prompt]

    @staticmethod
    def launch(work, prompt, model, event_log, errors, cancel=None, timeout=None):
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
        if cancel and cancel.exists():
            return 1
        deadline = time.monotonic() + timeout if timeout else None
        with subprocess.Popen(
            OpenCode.argv(prompt, model),
            cwd=work,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=event_log,
            stderr=errors,
            start_new_session=True,
        ) as proc:
            while True:
                remaining = deadline - time.monotonic() if deadline else 1
                if remaining <= 0 or (cancel and cancel.exists()):
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                    return None if remaining <= 0 else proc.returncode
                try:
                    return proc.wait(timeout=min(1, remaining))
                except subprocess.TimeoutExpired:
                    continue

    @staticmethod
    def events(log):
        if log.is_file():
            with log.open(errors="replace") as events:
                for line in events:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict):
                        yield event

    @staticmethod
    def has_error(log):
        return any(e.get("type") == "error" for e in OpenCode.events(log))

    @staticmethod
    def session_id(log):
        return next((e["sessionID"] for e in OpenCode.events(log) if text(e.get("sessionID"))), None)

    status = staticmethod(session_status)


BACKENDS = {"opencode": OpenCode}
