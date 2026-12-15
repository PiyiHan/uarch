"""Compare policies on exogenous arrivals, then independently drive the RR RTL."""
from collections import deque
from pathlib import Path
from dataclasses import asdict
from .model import FixedPriority, Outputs, RoundRobinArbiter
import uarch_eda as eda


class Router:
    """One policy pair, same step interface for every traffic scenario."""
    def __init__(self, config, allocation, arbitration):
        n, m = config['sources'], config['destinations']
        self.arb = (FixedPriority if arbitration == 'fixed' else RoundRobinArbiter)(n, 32)
        self.policy = allocation
        self.m = m
        self.state = [[0] * (1 if allocation == 'pointer' else m)
                      for _ in range(1 if allocation == 'global' else n)]

    def step(self, **inputs):
        if inputs['rst']:
            for row in self.state:
                row[:] = [0] * len(row)
        out = self.arb.step(**inputs)
        if not out.out_valid:
            return out, 0
        row = self.state[0 if self.policy == 'global' else out.out_idx]
        if self.policy == 'pointer':
            target = row[0]
            if out.in_ready:
                row[0] = (target + 1) % self.m
        else:
            target = min(range(self.m), key=row.__getitem__)
            if out.in_ready:
                row[target] += 1
        return out, target


def allocate(config, policy):
    return evaluate({'write': config}, Router(config, policy, 'rotate').step)[0]['write']


def simulate(config, step):
    n = config['sources']
    capacity = config['fifo_depth']
    arrivals = config['read_arrival_masks'] * config['repeats']
    ready = config['ready_pattern']
    if not any(ready) or capacity < 1:
        raise ValueError('workload cannot drain')
    pending = [deque() for _ in range(n)]
    fifos = [deque() for _ in range(n)]
    total = sum(mask.bit_count() for mask in arrivals)
    events, samples = [], []
    peak = blocked = serial = 0
    held = None
    step(rst=True, in_valid=0, in_data=[0]*n, out_ready=False)
    for cycle in range(len(arrivals) + (total+1)*len(ready)):
        mask = arrivals[cycle] if cycle < len(arrivals) else 0
        for i in range(n):
            if mask & (1 << i):
                serial += 1
                pending[i].append((serial, cycle))
            if pending[i] and len(fifos[i]) < capacity:
                fifos[i].append((*pending[i].popleft(), cycle))
            elif pending[i]:
                blocked += 1
            peak = max(peak, len(fifos[i]))
        valid = sum(1 << i for i, q in enumerate(fifos) if q)
        data = [q[0][0] if q else 0 for q in fifos]
        sink = bool(ready[cycle % len(ready)])
        out = step(rst=False, in_valid=valid, in_data=data, out_ready=sink)
        i = out.out_idx
        if (out.out_valid != bool(valid) or not 0 <= i < n or
                (valid and (not fifos[i] or data[i] != out.out_data)) or
                out.in_ready != (1 << i if valid and sink else 0) or
                (held is not None and held != (i, out.out_data))):
            raise ValueError(f'protocol violation at cycle {cycle}')
        held = (i, out.out_data) if valid and not sink else None
        samples.append([valid, data, sink, asdict(out)])
        if out.in_ready:
            tag, arrival, enqueue = fifos[i].popleft()
            events.append((tag, arrival, enqueue, cycle))
        if cycle+1 >= len(arrivals) and not any(pending) and not any(fifos):
            break
    if sorted(x[0] for x in events) != list(range(1, total+1)):
        raise ValueError('incomplete drain or duplicate transfer')
    waits = [done-enqueue for _, _, enqueue, done in events]
    result = {'transfers': len(events), 'max_depth': peak, 'blocked_source_cycles': blocked,
              'max_fifo_wait': max(waits, default=0), 'total_fifo_wait': sum(waits),
              'total_latency': sum(done-arrival for _, arrival, _, done in events),
              'max_latency': max((done-arrival for _, arrival, _, done in events), default=0)}
    return result, samples


def evaluate(configs, step):
    metrics, traces = {}, {}
    for scenario, cfg in configs.items():
        n, m = cfg['sources'], cfg['destinations']
        matrix = [[0]*m for _ in range(n)]
        trace = []
        held = None
        def drive(**inputs):
            nonlocal held
            out, dest = step(**inputs)
            if inputs['rst'] and (out != Outputs(0, False, 0, 0) or dest != 0):
                raise ValueError('invalid reset response')
            if not 0 <= dest < m or (held is not None and dest != held):
                raise ValueError('illegal or unstable destination')
            held = dest if out.out_valid and not inputs['out_ready'] else None
            if out.in_ready:
                matrix[out.out_idx][dest] += 1
            trace.append([inputs, asdict(out), dest])
            return out
        if scenario == 'write':
            drive(rst=True, in_valid=0, in_data=[0]*n, out_ready=False)
            for tag, src in enumerate(cfg['write_pattern'] * cfg['repeats'], 1):
                data = [0]*n
                data[src] = tag
                out = drive(rst=False, in_valid=1 << src, in_data=data, out_ready=True)
                if out != Outputs(1 << src, True, tag, src):
                    raise ValueError('incorrect write transfer')
            counts = list(map(sum, zip(*matrix)))
            metrics[scenario] = dict(destination_counts=counts, allocation_matrix=matrix,
                destination_gap=max(counts)-min(counts), worst_source_gap=max(max(r)-min(r) for r in matrix))
        else:
            metrics[scenario], _ = simulate(cfg, drive)
        traces[scenario] = trace
    return metrics, traces


def rtl_run(configs, work, root):
    config = configs['read']
    files = [work/'router.sv', Path(__file__).with_name('interactive.sv')]
    if (work/'rr_arbiter.sv').is_file():
        files.insert(0,work/'rr_arbiter.sv')
    params = {'N':config['sources'], 'D':config['destinations']}
    with eda.interactive('interactive',files,params,root) as proc:
        def step(*, rst, in_valid, in_data, out_ready):
            packed = sum(tag << (32*i) for i, tag in enumerate(in_data))
            print(f'{int(rst)} {in_valid:x} {packed:x} {int(out_ready)}',file=proc.stdin,flush=True)
            row = [int(v,16) for v in proc.stdout.readline().split()]
            return Outputs(*row[:4]), row[4]
        result = evaluate(configs, step)
        proc.stdin.close()
        if proc.wait(timeout=10):
            raise RuntimeError('RTL simulator failed')
        return result
