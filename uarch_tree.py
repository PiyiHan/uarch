"""Local exploration nodes with independent workspaces and frozen sources."""

import hashlib
import json
from pathlib import Path
import re
import shutil

from uarch_cases import environments
from tempfile import NamedTemporaryFile, TemporaryDirectory


LEVELS = ("L0", "L1", "L2", "L3")


def write_json(path, value):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as staged:
        tmp = Path(staged.name)
        try:
            json.dump(value, staged, ensure_ascii=False, indent=2, sort_keys=True)
            staged.write("\n")
            staged.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def node_path(store, node):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", node):
        raise ValueError(f"invalid node ID: {node!r}")
    return store / node


def load_node(store, node):
    path = node_path(store, node)
    if not (path / "node.json").is_file():
        raise ValueError(f"unknown node: {node}")
    return json.loads((path / "node.json").read_text(encoding="utf-8"))


def inspect(store, node):
    path = node_path(store, node)
    record = load_node(store, node)
    manifest = path / "snapshot" / "manifest.json"
    children = sorted(p.parent.name for p in store.glob("*/node.json")
                      if not p.parent.name.startswith(".")
                      and load_node(store, p.parent.name)["parent"] == node)
    assessment = path / 'assessment.json'
    return {
        'assessment': json.loads(assessment.read_text()) if assessment.exists() else None,
        **record, "workspace": str(path / "work"), "children": children,
        "snapshot": json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else None,
    }


def copy_sources(source, destination):
    def ignored(directory, names):
        skip = {".git", "__pycache__"} & set(names)
        for name in set(names) - skip:
            entry = Path(directory) / name
            if entry.is_symlink() or not (entry.is_dir() or entry.is_file()):
                raise ValueError(f"source snapshot requires regular files and directories: {entry}")
        return skip

    shutil.copytree(source, destination, ignore=ignored, symlinks=True)


def freeze(store, node):
    path = node_path(store, node)
    load_node(store, node)
    job = path/'job.json'
    if job.is_file() and json.loads(job.read_text())['status'] != 'collected':
        raise ValueError('collect the worker submission before freezing this node')
    snapshot = path / "snapshot"
    if snapshot.exists():
        raise ValueError(f"node {node} already has a frozen snapshot")
    with TemporaryDirectory(dir=path, prefix=".freeze-") as temp:
        staging = Path(temp) / "snapshot"
        staging.mkdir()
        files = staging / "files"
        copy_sources(path / "work", files)
        entries = {str(p.relative_to(files)): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted(files.rglob("*")) if p.is_file()}
        digest = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
        write_json(staging / "manifest.json", {"sha256": digest, "file_count": len(entries)})
        staging.rename(snapshot)
    return inspect(store, node)


def create_node(args, store):
    parent = args.parent if args.action == "fork" else None
    contract_source = args.contract
    inherited = False
    parent_snapshot = None
    if parent:
        parent_record = inspect(store, parent)
        parent_snapshot = parent_record["snapshot"]
        if parent_snapshot is None:
            raise ValueError(f"freeze parent {parent} before forking")
        offset = LEVELS.index(args.level) - LEVELS.index(parent_record["level"])
        if offset not in (0, 1):
            raise ValueError("child level must match its parent or advance one level")
        source = node_path(store, parent) / "snapshot" / "files"
        if contract_source is None and parent_record["contract"]:
            contract_source = node_path(store, parent) / "contract.json"
            inherited = True
    else:
        source = args.source.resolve(strict=True)
        if not source.is_dir() or store.is_relative_to(source):
            raise ValueError("source must be a directory outside the tree store's ancestors")

    path = node_path(store, args.node)
    if path.exists():
        raise ValueError(f"node already exists: {args.node}")
    store.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=store, prefix=".node-") as temp:
        staging = Path(temp) / "node"
        staging.mkdir()
        copy_sources(source, staging / "work")
        contract = None
        bindings = []
        if contract_source is not None:
            data = contract_source.read_bytes()
            value = json.loads(data)
            if not isinstance(value, dict):
                raise ValueError("contract must be a JSON object")
            if inherited and hashlib.sha256(data).hexdigest() != parent_record["contract"]["sha256"]:
                raise ValueError('parent contract changed; use a new revision')
            for env in environments(value):
                if inherited:
                    digest = parent_record['contract']['assets'][env['id']]
                else:
                    content = Path(env['path']).read_bytes()
                    digest = hashlib.sha256(content).hexdigest()
                    assets = store / '.assets'
                    assets.mkdir(exist_ok=True)
                    dest = assets / digest
                    if not dest.exists():
                        with NamedTemporaryFile(dir=assets, delete=False) as tmp:
                            tmp.write(content)
                        Path(tmp.name).replace(dest)
                if hashlib.sha256((store / '.assets' / digest).read_bytes()).hexdigest() != digest:
                    raise ValueError('environment file changed in store')
                bindings.append({**env, 'sha256': digest})
            (staging / "contract.json").write_bytes(data)
            contract = {"file": str(path / "contract.json"), "revision": value.get("revision"),
                        "assets": {e["id"]: e["sha256"] for e in bindings},
                        "sha256": hashlib.sha256(data).hexdigest()}
        active = [e for e in bindings if e['level'] == args.level]
        if parent and args.level == parent_record['level'] and active != parent_record.get('environments', []):
            raise ValueError('same-level fork must preserve environment bindings')
        write_json(staging / "node.json", {
            "environments": active,
            "id": args.node, "level": args.level, "parent": parent, "contract": contract,
            "intent": args.intent,
            "parent_snapshot": parent_snapshot["sha256"] if parent_snapshot else None,
        })
        staging.rename(path)
    return inspect(store, args.node)


def add_commands(commands):
    tree = commands.add_parser("tree").add_subparsers(dest="action", required=True)
    for action in ("init", "fork", "freeze", "inspect", "assess"):
        command = tree.add_parser(action)
        command.add_argument("node")
        if action in ("init", "fork"):
            command.add_argument("--level", choices=LEVELS, required=True)
            command.add_argument("--intent")
            command.add_argument("--contract", type=Path)
        if action == "assess":
            command.add_argument("--file", type=Path, required=True)
        if action == "init":
            command.add_argument("--source", type=Path, required=True)
        if action == "fork":
            command.add_argument("--parent", required=True)


def run(args, store):
    if args.action in ("init", "fork"):
        return create_node(args, store)
    if args.action == 'assess':
        node = inspect(store, args.node)
        if not node['snapshot']:
            raise ValueError('freeze the assessed design first')
        note = json.loads(args.file.read_text())
        if not isinstance(note, dict) or not all(isinstance(note.get(k), str) and note[k].strip()
                                                for k in ('area', 'timing', 'assumptions', 'recommendation')):
            raise ValueError('assessment needs area, timing, assumptions and recommendation')
        write_json(node_path(store, args.node) / 'assessment.json',
                   {**note, 'kind': 'estimate', 'snapshot': node['snapshot']['sha256']})
        return inspect(store, args.node)
    if args.action == "freeze":
        return freeze(store, args.node)
    return inspect(store, args.node)
