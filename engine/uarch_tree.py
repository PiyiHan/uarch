"""Local exploration nodes with independent workspaces and frozen sources."""

from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shutil

from uarch_cases import environments
from tempfile import NamedTemporaryFile, TemporaryDirectory


LEVELS = ("L0", "L1", "L2", "L3")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def file_hashes(work):
    result = {}
    for path in work.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"not a regular file: {path.name}")
        if path.is_file():
            result[str(path.relative_to(work))] = digest(path)
    return result


def digest_map(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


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
    return load(path / "node.json")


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


def copy_sources(source, destination, exclude=()):
    def ignored(directory, names):
        skip = {".git", "__pycache__"} & set(names)
        if Path(directory) == source:
            skip.update(set(exclude) & set(names))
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
        entries = file_hashes(files)
        write_json(staging / "manifest.json", {"sha256": digest_map(entries), "file_count": len(entries)})
        staging.rename(snapshot)
    return inspect(store, node)


def verify_dependencies(record):
    """Fingerprint project-owned files in place; never copy them to a model."""
    for name, expected in record.get('verification_files', {}).items():
        path = Path(record['project_root']) / name
        if not path.is_file() or digest(path) != expected:
            raise ValueError(f'validation dependency changed: {name}; restore it or start a new baseline')


def checked_result(directory, node, check):
    """One evidence rule for the report, designer selection and level transition."""
    if check.get('status') != 'passed' or not node['snapshot'] or not node['contract']:
        raise ValueError('independent check required')
    result = Path(check['result'])
    verify_dependencies(node)
    if 'manifest' in check:
        manifest = Path(check['manifest'])
        cfg = load(manifest)
        if (cfg.get('fast_rtl',{}) != node.get('fast_rtl',{}) or cfg['check'] != check['command'] or set(cfg.get('verification_files', [])) != set(node.get('verification_files', {}))
                or digest(manifest.parent/cfg['contract']) != check['contract']):
            raise ValueError('project verification settings changed')
    if node.get('fast_rtl',{}).get(node['level']):
        if not check.get('fast_rtl') or check != load(result.parent.parent/'evidence.json'):
            raise ValueError('missing or mismatched fast RTL evidence')
    if (check['snapshot'] != node['snapshot']['sha256']
            or digest_map(file_hashes(directory/'snapshot/files')) != check['snapshot']
            or check['contract'] != node['contract']['sha256'] or digest(directory/'contract.json') != check['contract']
            or check.get('environments', []) != node.get('environments', [])
            or check.get('verification_files', {}) != node.get('verification_files', {})
            or not result.resolve().is_relative_to(directory.resolve()) or digest(result) != check['sha256']):
        raise ValueError('stale independent check')
    for env in node['environments']:
        if digest(directory.parent/'.assets'/env['sha256']) != env['sha256']:
            raise ValueError('environment digest mismatch')
    return result


def evidence_key(directory, node):
    check = directory/'check.json'
    if not check.is_file():
        raise ValueError('independent check required before promotion')
    data = load(check)
    checked_result(directory, node, data)
    fields = ('snapshot','contract','command','sha256','environments','verification_files')
    if 'fast_rtl' in data:
        fields += ('fast_rtl',)
    return digest_map({k: data.get(k) for k in fields})


def decide(args, store):
    path = node_path(store, args.node)
    if not args.reason.strip() or (args.by == 'designer' and not (args.source or '').strip()):
        raise ValueError('provide a reason and, for designer decisions, --source with the explicit instruction')
    with (path/'decision.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        node = inspect(store, args.node)
        if not node['snapshot']:
            raise ValueError('freeze the candidate first')
        field = 'designer_decisions' if args.by == 'designer' else 'agent_recommendations'
        entry = dict(action=args.choice, reason=args.reason, source=args.source,
                     snapshot=node['snapshot']['sha256'], contract=(node['contract'] or {}).get('sha256'),
                     time=datetime.now(timezone.utc).isoformat())
        if args.by == 'designer' and args.choice == 'promote':
            entry['evidence'] = evidence_key(path, node)
        record = load_node(store, args.node)
        record.setdefault(field, []).append(entry)
        write_json(path/'node.json', record)
        return {field: [entry]}


def create_node(args, store):
    parent = args.parent if args.action == "fork" else None
    contract_source = args.contract
    inherited = False
    parent_snapshot = None
    project_info = getattr(args, "project_info", {})
    approval = None
    if parent:
        parent_record = inspect(store, parent)
        parent_snapshot = parent_record["snapshot"]
        if parent_snapshot is None:
            raise ValueError(f"freeze parent {parent} before forking")
        offset = LEVELS.index(args.level) - LEVELS.index(parent_record["level"])
        if offset not in (0, 1):
            raise ValueError("child level must match its parent or advance one level")
        verify_dependencies(parent_record)
        project_info = {key: parent_record[key] for key in ('project_root','verification_files','fast_rtl') if key in parent_record}
        decision = (parent_record.get('designer_decisions') or [{}])[-1]
        if decision.get('action') in ('hold', 'prune'):
            raise ValueError('designer paused or pruned this branch')
        if offset and (project_info or decision or getattr(args, 'managed', False)):
            # Older stores used trial for the same reversible permission.
            if decision.get('action') not in ('promote','trial') or decision['evidence'] != evidence_key(node_path(store, parent), parent_record):
                raise ValueError('level transition needs current evidence and designer promotion')
            approval = decision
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
        if parent and digest_map(file_hashes(staging / "work")) != parent_snapshot["sha256"]:
            raise ValueError("parent snapshot changed")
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
            **project_info, "parent_approval": approval,
            "environments": active,
            "id": args.node, "level": args.level, "parent": parent, "contract": contract,
            "intent": args.intent,
            "parent_snapshot": parent_snapshot["sha256"] if parent_snapshot else None,
        })
        staging.rename(path)
    return inspect(store, args.node)


def add_commands(commands):
    tree = commands.add_parser("tree").add_subparsers(dest="action", required=True)
    for action in ("init", "fork", "freeze", "inspect", "assess", "decide"):
        command = tree.add_parser(action)
        command.add_argument("node")
        if action in ("init", "fork"):
            command.add_argument("--level", choices=LEVELS, required=True)
            command.add_argument("--intent")
            command.add_argument("--contract", type=Path)
        if action == "decide":
            command.add_argument('choice', choices=('promote','hold','prune','continue'))
            command.add_argument('--by', choices=('designer','agent'), required=True)
            command.add_argument('--reason', required=True)
            command.add_argument('--source', help='explicit designer instruction or reference')
        if action == "assess":
            command.add_argument("--file", type=Path, required=True)
        if action == "init":
            command.add_argument("--source", type=Path, required=True)
        if action == "fork":
            command.add_argument("--parent", required=True)


def run(args, store):
    if args.action in ("init", "fork"):
        return create_node(args, store)
    if args.action == 'decide':
        return decide(args, store)
    if args.action == 'assess':
        node = inspect(store, args.node)
        if not node['snapshot']:
            raise ValueError('freeze the assessed design first')
        note = json.loads(args.file.read_text())
        fields = ['area', 'timing', 'assumptions', 'recommendation']
        if isinstance(note, dict) and 'power' in note:
            fields.append('power')
        if not isinstance(note, dict) or not all(isinstance(note.get(k), str) and note[k].strip() for k in fields):
            raise ValueError('assessment needs area, timing, assumptions and recommendation')
        write_json(node_path(store, args.node) / 'assessment.json',
                   {**note, 'kind': 'estimate', 'snapshot': node['snapshot']['sha256']})
        return inspect(store, args.node)
    if args.action == "freeze":
        return freeze(store, args.node)
    return inspect(store, args.node)
