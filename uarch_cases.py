"""Contract test inventory and single-clock port capture. No simulator-specific API."""
import csv
import json
import re
from pathlib import Path


def environments(contract):
    """One fixed environment per (scenario, layer) in a contract revision."""
    bindings = {}
    entries = contract.get('environments', [])
    if not isinstance(entries, list):
        raise ValueError('environments must be a list')
    scenarios = {s['id'] for s in contract.get('scenarios', [])}
    for env in entries:
        if not isinstance(env, dict) or not all(isinstance(env.get(k), str) and env[k].strip()
                                                for k in ('id', 'level', 'scenario_id', 'kind', 'path')):
            raise ValueError('environment needs id, level, scenario_id, kind and path')
        key = env['scenario_id'], env['level']
        if key in bindings or key[0] not in scenarios or key[1] not in ('L0', 'L1', 'L2', 'L3'):
            raise ValueError(f'duplicate or invalid environment binding: {key}')
        if type(env.get('version')) is not int or env['version'] < 1:
            raise ValueError('environment needs a positive version')
        bindings[key] = env
    by_id = {env['id']: env for env in entries}
    if len(by_id) != len(entries):
        raise ValueError('duplicate environment ID')
    for env in entries:
        if 'derived_from' in env:
            ref = env['derived_from']
            parent = by_id.get(ref) if isinstance(ref, str) else None
            if not parent or parent['scenario_id'] != env['scenario_id'] or parent['level'] >= env['level']:
                raise ValueError('environment parent must belong to same scenario and earlier layer')
    return entries


def inventory(contract, root=None):
    envs = environments(contract)
    points = contract.get('test_points', [])
    cases = contract.get('test_cases', [])
    for group in (points, cases):
        if not isinstance(group, list):
            raise ValueError('test_points and test_cases must be lists')
        seen = set()
        for entry in group:
            if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not entry['id'].strip() or entry['id'] in seen:
                raise ValueError('missing or duplicate test ID')
            seen.add(entry['id'])
    ids = {p['id'] for p in points}
    for point in points:
        if not isinstance(point.get('requirement'), str) or not point['requirement'].strip():
            raise ValueError('test point needs a requirement')
    linked, assets = set(), []
    for case in cases:
        if 'scenario_id' in case and not any(s['id'] == case['scenario_id'] for s in contract.get('scenarios', [])):
            raise ValueError('unknown scenario on test case')
        refs = case.get('points', [])
        if not isinstance(refs, list) or any(not isinstance(x, str) or x not in ids for x in refs):
            raise ValueError(f"unknown test point in {case['id']}")
        path = case.get('path')
        if not isinstance(path, str) or not path.strip():
            raise ValueError('test case needs a path')
        present = (root / path).exists() if root else None
        if present is not False:
            linked.update(refs)
        assets.append({**case, 'present': present})
    return {'environments': [{**e, 'present': (root / e['path']).is_file() if root else None} for e in envs],
            'assets': assets, 'test_points': points, 'unlinked_points': sorted(ids-linked)}


def signals(mapping):
    names = []
    for group in ('inputs', 'observed'):
        ports = mapping.get(group, {})
        if not isinstance(ports, dict) or (group == 'inputs' and not ports):
            raise ValueError('mapping needs named inputs and optional observed ports')
        for name, signal in ports.items():
            if not re.fullmatch(r'\w+', name) or name in names:
                raise ValueError('invalid or duplicate port alias')
            names.append(name)
    for signal in [mapping.get('clock'), *mapping['inputs'].values(), *mapping.get('observed', {}).values()]:
        if not isinstance(signal, str) or not re.fullmatch(r'[A-Za-z_][\w$]*(?:\[\d+\])?(?:\.[A-Za-z_][\w$]*(?:\[\d+\])?)*', signal):
            raise ValueError(f'invalid SV signal: {signal}')
    return names


def monitor(mapping):
    names = signals(mapping)
    ports = [*mapping['inputs'].values(), *mapping.get('observed', {}).values()]
    fmt = ','.join(['%0h'] * len(names))
    return f'''// Include in a simulation scope with visible ports. Drive inputs before posedge.
initial begin : uarch_capture
    integer fd;
    fd = $fopen("uarch.csv", "w");
    if (fd == 0) $fatal(1, "cannot write uarch.csv");
    $fdisplay(fd, "{','.join(names)}");
    forever begin
        @(posedge {mapping['clock']});
        $fdisplay(fd, "{fmt}", {', '.join(ports)});
    end
end
'''


def convert(mapping, stream):
    names = signals(mapping)
    reader = csv.reader(stream)
    if next(reader, None) != names:
        raise ValueError('capture columns do not match mapping')
    count = 0
    for cycle, row in enumerate(reader):
        if len(row) != len(names) or not all(re.fullmatch('[0-9a-fA-F]+', x) for x in row):
            raise ValueError(f'cycle {cycle}: malformed sample or X/Z')
        values = dict(zip(names, (int(x, 16) for x in row)))
        yield {'cycle': cycle, **{group: {k: values[k] for k in mapping.get(group, {})}
                                 for group in ('inputs', 'observed')}}
        count += 1
    if not count:
        raise ValueError('empty capture')


def add_commands(commands):
    cases = commands.add_parser('cases').add_subparsers(dest='action', required=True)
    inspect = cases.add_parser('inspect')
    inspect.add_argument('contract', type=Path)
    inspect.add_argument('--root', type=Path, default=Path.cwd())
    for action in ('monitor', 'import'):
        cmd = cases.add_parser(action)
        cmd.add_argument('mapping', type=Path)
        if action == 'import':
            cmd.add_argument('capture', type=Path)
        cmd.add_argument('--output', type=Path, required=True)


def run(args):
    if args.action == 'inspect':
        return inventory(json.loads(args.contract.read_text()), args.root)
    mapping = json.loads(args.mapping.read_text())
    if not isinstance(mapping, dict):
        raise ValueError('expected a signal mapping')
    if args.action == 'monitor':
        args.output.write_text(monitor(mapping))
        return {'monitor': str(args.output)}
    from tempfile import NamedTemporaryFile
    with args.capture.open() as stream, NamedTemporaryFile('w', dir=args.output.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            for count, sample in enumerate(convert(mapping, stream), 1):
                print(json.dumps(sample), file=out)
            out.close()
            tmp.replace(args.output)
        finally:
            tmp.unlink(missing_ok=True)
    return {'trace': str(args.output), 'cycles': count}
