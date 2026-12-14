"""Exercise the normal SV and protected DPI paths with identical external probes."""
import argparse
import hashlib
from uarch import collect_submission
import json
from pathlib import Path
import random
import subprocess
import sys
import uarch_eda as eda
from tempfile import mkdtemp

HERE = Path(__file__).resolve().parent


def probe(root, command, stimulus):
    (root/'stim.txt').write_text(''.join(f'{rst} {ready}\n' for rst, ready in stimulus))
    log = eda.run(command,root,timeout=30)
    rows = [list(map(int, line.split()[1:])) for line in log.splitlines() if line.startswith('SAMPLE ')]
    if [r[:2] for r in rows] != stimulus:
        raise ValueError('incomplete or misaligned samples')
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', type=Path, help='score worker submissions in an existing run')
    args = parser.parse_args()
    if args.check:
        result = {}
        evidence = {}
        root = args.check.resolve()
        for task in ('translate','infer'):
            work = root/task
            handoff = collect_submission(work)
            if 'model.py' not in handoff['artifacts']:
                raise ValueError('missing model.py in handoff')
            scores = {}
            evidence[task] = {'handoff': handoff, 'datasets': {}}
            for dataset in ('train','heldout'):
                raw = (root/f'{dataset}.json').read_bytes()
                rows = json.loads(raw)
                inputs = [r[:2] for r in rows]
                # Only expose inputs to the submitted program. Use a sandbox for untrusted code.
                reply = subprocess.check_output([sys.executable,'-I','model.py'], cwd=work,
                        input=json.dumps(inputs), text=True, timeout=10)
                actual = json.loads(reply)
                if not isinstance(actual, list) or len(actual) != len(rows) or any(
                        not isinstance(pair, list) or len(pair) != 2 or pair[0] not in (0,1) or
                        type(pair[1]) is not int or not 0 <= pair[1] < 256 for pair in actual):
                    raise ValueError('invalid response length or sample')
                wrong = [i for i,row in enumerate(rows) if actual[i] != row[2:]]
                semantic = [i for i in wrong if rows[i][2] or actual[i][0] != rows[i][2]]
                scores[dataset] = {'cycles':len(rows),'mismatches':len(wrong),
                                   'valid_or_payload_mismatches':len(semantic),'first':next(iter(wrong),None)}
                evidence[task]['datasets'][dataset] = {
                    'sha256': hashlib.sha256(raw).hexdigest(), **scores[dataset],
                    'differences': [{'cycle':i, 'rst':rows[i][0], 'ready':rows[i][1],
                        'observed':rows[i][2:], 'predicted':actual[i],
                        'classification':'valid_or_payload' if i in semantic else 'invalid_data'}
                        for i in wrong]}
            if collect_submission(work) != handoff:
                raise ValueError('submission changed during evaluation')
            result[task] = scores
        history = root/'evidence'
        history.mkdir(exist_ok=True)
        encoded = json.dumps(evidence, ensure_ascii=False, sort_keys=True, indent=2).encode()
        record = history/(hashlib.sha256(encoded).hexdigest()+'.json')
        if not record.exists():
            record.write_bytes(encoded)
        print(f'evidence: {record}', file=sys.stderr)
        (root/'scores.json').write_text(json.dumps(result, indent=2))
        print(json.dumps(result))
        return int(any(s['mismatches'] for scores in result.values() for s in scores.values()))
    Path('.uarch').mkdir(exist_ok=True)
    root = Path(mkdtemp(dir='.uarch',prefix='observer-')).resolve()
    print(root,flush=True)
    plain, protected = eda.protected_probe(root,HERE/'source.sv',HERE/'probe.sv')
    rng = random.Random(9173)
    train = [[1,0],[1,0]] + [[0,1]]*24 + [[0, int(i%7 not in (0,1,5))] for i in range(90)]
    heldout = [[1,0],[1,1]] + [[int(i==47),rng.randrange(2)] for i in range(800)]
    for name, stimulus in [('train',train),('heldout',heldout)]:
        original = probe(root,plain,stimulus)
        captured = probe(root,protected,stimulus)
        if original != captured:
            raise ValueError(f'plain and protected traces differ: {name}')
        (root/f'{name}.json').write_text(json.dumps(captured))
    for task in ('translate','infer'):
        work = root/task
        work.mkdir()
        if task == 'infer':
            (work/'samples.json').write_text((root/'train.json').read_text())
            brief = 'Infer the behavior only from samples.json, rows [rst,ready,valid,data] immediately before each positive edge. The data port is unsigned 8-bit. Treat power-on state as zero and input sequences as starting with reset.'
        else:
            (work/'source.sv').write_text((HERE/'source.sv').read_text())
            brief = 'Translate source.sv into a cycle model. Observe current outputs immediately BEFORE updating state on each positive edge. Start with state zero.'
        (root/f'{task}.md').write_text(brief+' Stay inside the current directory. Create model.py: read a JSON list of [rst,ready] integer pairs from stdin, print only a JSON list of [valid,data] integer pairs, one per cycle. No external dependencies. Also write submission.json with keys summary (string), assumptions (string), artifacts (["model.py"]). For inferred behavior include inferences: list of objects with string id, claim, evidence and probe. Finish immediately after writing the files.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
