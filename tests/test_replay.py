"""Exercise the benchmark directly; no saved jobs, generated policies or test tree."""

import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from benchmarks.rr_arbiter.tests.model import FixedPriority
from benchmarks.rr_arbiter.tests.performance import Router, evaluate, rtl_run
from benchmarks.rr_arbiter.tests.replay import replay
from benchmarks.rr_arbiter.tests.run import RTL
from uarch_cases import convert, monitor
import uarch_eda as eda

CASES = RTL.parent / "tests/cases"


class ReplayTests(unittest.TestCase):
    def test_negative_control(self):
        with self.assertRaisesRegex(ValueError, "cycle 4:"):
            replay(CASES / "directed.jsonl", 3, 8, FixedPriority)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "Icarus required")
    def test_router(self):
        cfg = json.loads((CASES / "performance.json").read_text())
        scenarios = {"write": cfg, "read": cfg}
        expected = evaluate(scenarios, Router(cfg, "pointer", "rotate").step)
        with TemporaryDirectory() as tmp:
            self.assertEqual(rtl_run(scenarios, RTL, Path(tmp)), expected)

    @unittest.skipUnless(shutil.which("verilator"), "Verilator required")
    def test_port_capture(self):
        mapping = json.loads((CASES / "ports.json").read_text())
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            expected = replay(CASES / "directed.jsonl", 3, 8, export=work / "trace.hex")
            (work / "monitor.svh").write_text(monitor(mapping))
            launch = eda.compile_sim(
                "tb",
                [RTL.parent / "tests/tb.sv", RTL / "rr_arbiter.sv"],
                work,
                params={"N": 3, "DATA_W": 8},
                defines=["UARCH_CAPTURE"],
                include_dirs=[work],
            )
            self.assertIn(
                "PASS cycles=12", eda.run([*launch, "+trace=trace.hex", "+variant=0"], work, timeout=20)
            )
            with (work / "uarch.csv").open() as f:
                observed = list(convert(mapping, f))
            rows = [json.loads(line) for line in (CASES / "directed.jsonl").read_text().splitlines()]
            self.assertEqual(
                observed, [dict(cycle=r["cycle"], inputs=r["inputs"], observed=r["expected"]) for r in rows]
            )
            trace = work / "captured.jsonl"
            trace.write_text("".join(json.dumps(row) + "\n" for row in observed))
            self.assertEqual(replay(trace, 3, 8), expected)
