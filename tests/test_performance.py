import json
from pathlib import Path
import unittest
from benchmarks.rr_arbiter.tests.performance import allocate, simulate, FixedPriority, RoundRobinArbiter
from uarch import validate


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads(Path('benchmarks/rr_arbiter/tests/cases/performance.json').read_text())

    def test_fairness(self):
        a, b = [allocate(self.cfg, kind) for kind in ('global', 'matrix')]
        self.assertEqual(allocate(self.cfg,'pointer'), b)
        self.assertEqual(a['destination_counts'], b['destination_counts'])
        self.assertEqual((a['worst_source_gap'], b['worst_source_gap']), (32, 0))

    def test_feedback(self):
        a, b = [simulate(self.cfg, cls(4,32).step) for cls in (FixedPriority, RoundRobinArbiter)]
        self.assertEqual(a[0]['transfers'], b[0]['transfers'])
        self.assertNotEqual([r[1] for r in a[1]], [r[1] for r in b[1]])
        self.assertGreater(a[0]['max_fifo_wait'], b[0]['max_fifo_wait'])
        self.assertEqual(a[0]['max_depth'], self.cfg['fifo_depth'])

    def test_stalled_head(self):
        self.cfg.update(read_arrival_masks=[2,1], ready_pattern=[0,1,1], repeats=1)
        metrics, trace = simulate(self.cfg, RoundRobinArbiter(4,32).step)
        self.assertEqual([sample[3]['in_ready'] for sample in trace], [0,2,1])
        self.assertEqual(metrics['total_latency'], 2)

    def test_one_candidate_both_scenarios(self):
        from benchmarks.rr_arbiter.tests.performance import Router, evaluate
        cfg = {'write': self.cfg, 'read': self.cfg}
        design = Router(self.cfg, 'pointer', 'rotate')
        metrics, traces = evaluate(cfg, design.step)
        reverse = evaluate(dict(reversed(list(cfg.items()))), design.step)
        self.assertEqual((metrics, traces), reverse)
        self.assertEqual(metrics['read']['transfers'], 136)
        self.assertEqual(metrics['write']['worst_source_gap'], 0)

    def test_binding(self):
        contract = json.loads(Path('benchmarks/rr_arbiter/contracts/arbiter.performance.json').read_text())
        validate(contract)
        contract['environments'].append(dict(contract['environments'][0],id='duplicate'))
        with self.assertRaises(ValueError):
            validate(contract)
