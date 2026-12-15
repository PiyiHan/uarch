"""Replay single-clock arbiter JSONL using only the software model."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
from .model import RoundRobinArbiter


def replay(path, ports, width, model_cls=RoundRobinArbiter, export=None):
    model = model_cls(ports, width)
    checked = 0
    rows = []
    with path.open() as samples:
        for cycle, line in enumerate(samples):
            sample = json.loads(line)
            inputs = sample['inputs']
            if sample['cycle'] != cycle or (not cycle and inputs['rst'] != 1):
                raise ValueError('expected continuous cycles starting with reset')
            packed = inputs['in_data']
            if not 0 <= packed < 1 << (ports*width) or any(inputs[k] not in (0,1) for k in ('rst','out_ready')):
                raise ValueError(f'cycle {cycle}: invalid input')
            data = [(packed >> (i*width)) & ((1 << width)-1) for i in range(ports)]
            out = model.step(**{**inputs, 'in_data': data})
            expected = sample.get('expected') or sample.get('observed')
            if expected:
                if expected != asdict(out):
                    raise ValueError(f'cycle {cycle}: trace {expected}, model {asdict(out)}')
                checked += 1
            values = (inputs['rst'], inputs['in_valid'], packed, inputs['out_ready'],
                      out.in_ready, out.out_valid, out.out_data, out.out_idx)
            rows.append(' '.join(format(v, 'x') for v in values))
    if not rows:
        raise ValueError('empty trace')
    if export:
        export.write_text('\n'.join(rows)+'\n')
    return {'cycles':len(rows), 'compared':checked}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', type=Path)
    parser.add_argument('--ports', type=int, required=True)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--hex', type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.trace, args.ports, args.width, export=args.hex)))
