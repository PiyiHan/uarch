"""Extract elaborated RTL connections and attach designer notes by object path."""

import hashlib
import json
from pathlib import Path
import re
import uarch_eda
from tempfile import TemporaryDirectory

from uarch_tree import load_node, node_path, write_json


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def escaped(name):
    return name.replace("~", "~0").replace("/", "~1")


def topology_objects(modules, module, scope):
    content = modules[module]
    for field, kind in (("ports", "port"), ("netnames", "net"), ("cells", "instance"),
                        ("memories", "memory")):
        for name, value in content.get(field, {}).items():
            if value.get("hide_name") and kind in ("net", "memory"):
                continue
            path = f"{scope}/{escaped(name)}"
            payload = {k: v for k, v in value.items() if k not in ("attributes", "hide_name")}
            if "bits" in payload:
                payload["width"] = len(payload["bits"])
            payload["module"] = module
            if "src" in value.get("attributes", {}):
                payload["source"] = value["attributes"]["src"]
            yield f"{kind}:{path}", payload
            if kind == "instance" and value["type"] in modules:
                yield from topology_objects(modules, value["type"], path)


def source_state(workspace, sources):
    return {name: hashlib.sha256((workspace / name).read_bytes()).hexdigest()
            if (workspace / name).is_file() else None for name in sources}


def freshness(structure, workspace):
    expected = structure.get("source_hashes")
    if expected is None:
        return "unknown"
    return "current" if source_state(workspace, expected) == expected else "stale"


def extract(args, path):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", args.top):
        raise ValueError("top must be a simple SystemVerilog identifier")
    workspace = (path / "work").resolve()
    sources = []
    for source in args.sources:
        candidate = (workspace / source).resolve(strict=True)
        relative = candidate.relative_to(workspace).as_posix()
        if not candidate.is_file() or not re.fullmatch(r"[A-Za-z0-9_. /-]+", relative):
            raise ValueError(f"unsupported RTL source path: {source}")
        sources.append(relative)
    initial_hashes = source_state(workspace, sources)
    with TemporaryDirectory(dir=path, prefix=".topology-") as temp:
        response = Path(temp) / "sources.f"
        response.write_text("\n".join(json.dumps(f"./{source}") for source in sources) + "\n",
                            encoding="utf-8")
        output = Path(temp) / "structure.json"
        # The output follows a restricted relative path even if the store path contains spaces.
        output_arg = f"../{output.relative_to(path)}"
        response_arg = f"../{response.relative_to(path)}"
        if any(uarch_eda.envelope(workspace / src) for src in sources):
            raise ValueError('protected RTL: extract the public wrapper only')
        uarch_eda.topology(workspace, args.top, response_arg, output_arg)
        netlist = json.loads(output.read_text(encoding="utf-8"))
    if source_state(workspace, sources) != initial_hashes:
        raise ValueError("listed RTL sources changed during extraction; retry")

    objects = dict(topology_objects(netlist["modules"], args.top, args.top))
    structure = {"top": args.top, "sources": sources, "source_hashes": initial_hashes,
                 "objects": objects, "sha256": fingerprint(objects)}
    write_json(path / "structure.json", structure)
    return structure


def object_fingerprint(obj):
    return fingerprint({key: value for key, value in obj.items() if key != "source"})


def notes_for(store, node, structure):
    notes = {}
    while node:
        path = node_path(store, node)
        for file in sorted((path / "annotations").glob("*.json")):
            note = json.loads(file.read_text(encoding="utf-8"))
            target = note["object"]
            if target in notes:
                continue
            obj = structure["objects"].get(target)
            status = "missing" if obj is None else "attached"
            if obj is not None and object_fingerprint(obj) != note["object_sha256"]:
                status = "changed"
            notes[target] = {**note, "node": node, "status": status}
        node = load_node(store, node)["parent"]
    return list(notes.values())


def add_commands(commands):
    topology = commands.add_parser("topology").add_subparsers(dest="action", required=True)
    for action in ("extract", "show", "annotate"):
        command = topology.add_parser(action)
        command.add_argument("node")
        if action == "extract":
            command.add_argument("--top", required=True)
            command.add_argument("sources", type=Path, nargs="+")
        if action == "annotate":
            command.add_argument("object")
            command.add_argument("note")


def run(args, store):
    load_node(store, args.node)
    path = node_path(store, args.node)
    if args.action == "extract":
        structure = extract(args, path)
    else:
        structure = json.loads((path / "structure.json").read_text(encoding="utf-8"))
    state = freshness(structure, path / "work")
    if args.action == "annotate":
        if state == "stale":
            raise ValueError("listed RTL sources changed; extract topology again before annotating")
        obj = structure["objects"].get(args.object)
        if obj is None or not args.note.strip():
            raise ValueError("annotation requires an existing object and nonempty note")
        directory = path / "annotations"
        directory.mkdir(exist_ok=True)
        write_json(directory / f"{fingerprint(args.object)}.json", {
            "object": args.object, "note": args.note,
            "object_sha256": object_fingerprint(obj), "structure_sha256": structure["sha256"],
        })
    return {**structure, "source_status": state, "annotations": notes_for(store, args.node, structure)}
