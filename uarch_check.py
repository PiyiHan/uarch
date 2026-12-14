"""Fixed worker-side preflight. The controller supplies the recipe, never the worker."""

import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

from uarch_tree import copy_sources, write_json


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest_map(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def setup(node, root, command, info):
    """Pin one recipe + environment set per parent and level, shared by siblings."""
    recipe = dict(
        command=command,
        level=info["level"],
        contract=info["contract"]["sha256"],
        environments=info["environments"],
        root=str(root),
    )
    key = digest_map(recipe)
    binding = node.parent / info["parent"] / ("verification-" + info["level"] + ".json")
    # Publish only a fully written file, even when two siblings start together.
    with tempfile.NamedTemporaryFile(dir=node, mode="w") as f:
        json.dump(recipe, f)
        f.flush()
        try:
            os.link(f.name, binding)
        except FileExistsError:
            if json.loads(binding.read_text()) != recipe:
                raise ValueError("verification recipe changed; use a new baseline")
    write_json(node / "verification.json", recipe)
    return key


def prepare(node, run):
    job = json.loads((node / "job.json").read_text())
    work = Path(job["workspace"])
    recipe = json.loads((node / "verification.json").read_text())
    if digest_map(recipe) != job["verification"]:
        raise ValueError("verification configuration changed")
    if any(sha(work / name) != expected for name, expected in job.get("controls", {}).items()):
        raise ValueError("worker control file changed")
    if work.resolve() != Path.cwd() or job["status"] != "running" or (node / "cancel").exists():
        raise ValueError("inactive or mismatched job")
    inputs = run / "inputs"
    copy_sources(node / "work", inputs)
    if {str(p.relative_to(inputs)): sha(p) for p in inputs.rglob("*") if p.is_file()} != job["inputs"]:
        raise ValueError("node inputs changed")
    for name in job["editable"]:
        source = work / name
        if source.is_symlink() or source.resolve() != source or not source.is_file():
            raise ValueError(f"not a regular candidate file: {name}")
        dest = inputs / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    identity = {name: sha(inputs / name) for name in job["editable"]}
    bindings = []
    for i, env in enumerate(recipe["environments"]):
        target = run / f"asset-{i}"
        shutil.copyfile(node.parent / ".assets" / env["sha256"], target)
        if sha(target) != env["sha256"]:
            raise ValueError("environment digest mismatch")
        bindings.append({**env, "path": str(target)})
    env_file = run / "environment.json"
    write_json(env_file, bindings)
    out = run / "outputs"
    out.mkdir()
    argv = [
        arg.replace("{work}", str(inputs)).replace("{out}", str(out)).replace("{env}", str(env_file))
        for arg in recipe["command"]
    ]
    return recipe["root"], argv, identity


def preflight(node):
    run = Path(tempfile.mkdtemp(dir=node, prefix="preflight-"))
    root, argv, identity = prepare(node, run)
    log = run / "check.log"
    record = dict(
        inputs=identity,
        verification=json.loads((node / "job.json").read_text())["verification"],
        status="failed",
        attempt=run.name,
    )
    try:
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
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
        if proc.returncode == 0:
            record["status"] = "passed"
        # Only the project-approved worker test's output goes back to the model.
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 2500))
            record["feedback"] = (
                stream.read().decode(errors="replace").replace(str(run), "<run>").replace(root, "<project>")
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        record["feedback"] = type(exc).__name__
    write_json(run / "evidence.json", record)
    write_json(node / "preflight.json", record)
    return record


if __name__ == "__main__":
    try:
        result = preflight(Path(sys.argv[1]))
    except (ValueError, OSError) as exc:
        sys.exit(f"check unavailable: {exc}")
    print(result["status"], result["feedback"])
    sys.exit(0 if result["status"] == "passed" else 1)
