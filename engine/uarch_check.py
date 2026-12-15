"""Fixed worker-side preflight. The controller supplies the recipe, never the worker."""

import fcntl
import uarch_eda
import json
import math
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

from uarch_tree import (
    copy_sources,
    digest,
    digest_map,
    file_hashes,
    load,
    verify_dependencies,
    write_json,
)


def metrics(contract, level):
    return [m for m in contract.get("metrics", []) if level in m.get("levels", [level])]


def measurements(data, fields):
    """Return only the contract's numeric observations; no worker scores or commentary."""
    workloads = data.get("workloads") if isinstance(data, dict) else None
    if not isinstance(workloads, dict) or not workloads:
        raise ValueError("expected nonempty workloads keyed by case and scenario")
    result = {}
    for case, scenarios in workloads.items():
        values = {}
        for field in fields:
            name, scenario = field["id"], field["scenario_id"]
            sample = scenarios.get(scenario) if isinstance(scenarios, dict) else None
            value = sample.get(name) if isinstance(sample, dict) else None
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"missing or invalid metric {case}/{scenario}/{name}")
            gate = field.get("gate", {})
            if value < gate.get("min", -math.inf) or value > gate.get("max", math.inf):
                raise ValueError(f"gate failed: {case}/{scenario}/{name}={value}, expected {gate}")
            values.setdefault(scenario, {})[name] = value
        result[case] = values
    return result


def setup(node, root, command, info, fast=None):
    """Pin one recipe + environment set per parent and level, shared by siblings."""
    recipe = dict(
        command=command,
        level=info["level"],
        contract=info["contract"]["sha256"],
        environments=info["environments"],
        root=str(root),
        verification_files=info.get("verification_files", {}),
    )
    if fast:
        recipe["fast_rtl"] = fast
    key = digest_map(recipe)
    binding = node.parent / info["parent"] / ("verification-" + info["level"] + ".json")
    # Publish only a fully written file, even when two siblings start together.
    with tempfile.NamedTemporaryFile(dir=node, mode="w") as f:
        json.dump(recipe, f)
        f.flush()
        try:
            os.link(f.name, binding)
        except FileExistsError:
            if load(binding) != recipe:
                raise ValueError("verification recipe changed; use a new baseline")
    write_json(node / "verification.json", recipe)
    return key


def check_command(node, run, environments, command):
    bindings = []
    for i, env in enumerate(environments):
        target = run / f"asset-{i}"
        shutil.copyfile(node.parent / ".assets" / env["sha256"], target)
        if digest(target) != env["sha256"]:
            raise ValueError("environment digest mismatch")
        bindings.append({**env, "path": str(target)})
    env_file = run / "environment.json"
    write_json(env_file, bindings)
    out = run / "outputs"
    out.mkdir()
    return [
        arg.replace("{work}", str(run / "inputs"))
        .replace("{out}", str(out))
        .replace("{env}", str(env_file))
        .replace("{contract}", str(node / "contract.json"))
        for arg in command
    ]


def prepare(node, run):
    job = load(node / "job.json")
    work = Path(job["workspace"])
    recipe = load(node / "verification.json")
    if digest_map(recipe) != job["verification"]:
        raise ValueError("verification configuration changed")
    if any(digest(work / name) != expected for name, expected in job.get("controls", {}).items()):
        raise ValueError("worker control file changed")
    if work.resolve() != Path.cwd() or job["status"] != "running" or (node / "cancel").exists():
        raise ValueError("inactive or mismatched job")
    inputs = run / "inputs"
    copy_sources(node / "work", inputs)
    if file_hashes(inputs) != job["inputs"]:
        raise ValueError("node inputs changed")
    for name in job["editable"]:
        source = work / name
        if source.is_symlink() or source.resolve() != source or not source.is_file():
            raise ValueError(f"not a regular candidate file: {name}")
        dest = inputs / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    identity = {name: digest(inputs / name) for name in job["editable"]}
    argv = check_command(node, run, recipe["environments"], recipe["command"])
    return recipe["root"], argv, identity, recipe.get("fast_rtl")


def preflight(node):
    # Serialize reservations and publication: a concurrent retry cannot exceed the cap
    # or overwrite newer evidence with an older result.
    with (node / "preflight.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        job = load(node / "job.json")
        limit = job.get("budget", {}).get("max_checks")
        used = sum(1 for _ in node.glob("preflight-*"))
        if limit and used >= limit:
            raise ValueError("check budget exhausted; submit the last passing files or stop")
        run = Path(tempfile.mkdtemp(dir=node, prefix="preflight-"))
        record = attempt(node, run, job)
        if limit:
            record["remaining"] = limit - used - 1
        write_json(run / "evidence.json", record)
        write_json(node / "preflight.json", record)
        return record


def attempt(node, run, job):
    log = run / "check.log"
    record = dict(
        inputs={},
        verification=job["verification"],
        status="failed",
        attempt=run.name,
    )
    try:
        info = load(node / "node.json")
        verify_dependencies(info)
        if digest(node / "contract.json") != info["contract"]["sha256"]:
            raise ValueError("contract changed")
        root, argv, record["inputs"], fast = prepare(node, run)
        if fast:
            record["fast_rtl"] = uarch_eda.fast_rtl(run / "inputs", run / "outputs", fast)
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent)
        with log.open("w") as stream:
            proc = subprocess.run(
                argv,
                cwd=root,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=120,
                stdin=subprocess.DEVNULL,
                env=env,
            )
        verify_dependencies(info)
        if proc.returncode == 0 and all(
            digest(run / "inputs" / name) == h for name, h in record["inputs"].items()
        ):
            gates = [m for m in metrics(load(node / "contract.json"), info["level"]) if "gate" in m]
            if gates:
                result = run / "outputs/result.json"
                if result.is_symlink() or not result.is_file():
                    raise ValueError("gated worker check requires result.json")
                measurements(load(result), gates)
            record["status"] = "passed"
        # Only the project-approved worker test's output goes back to the model.
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 2500))
            record["feedback"] = (
                stream.read().decode(errors="replace").replace(str(run), "<run>").replace(root, "<project>")
            )
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        record["feedback"] = (
            str(exc).replace(str(run), "<run>")[-1800:] if isinstance(exc, ValueError) else type(exc).__name__
        )
    return record


if __name__ == "__main__":
    try:
        result = preflight(Path(sys.argv[1]))
    except (ValueError, OSError) as exc:
        sys.exit(f"check unavailable: {exc}")
    print(result["status"], result["feedback"])
    if "fast_rtl" in result:
        print(json.dumps(result["fast_rtl"]))
    if "remaining" in result:
        print("Checks remaining:", result["remaining"])
    sys.exit(0 if result["status"] == "passed" else 1)
