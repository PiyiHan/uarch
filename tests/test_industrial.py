"""Real handoffs. Only the controller receives the independent benchmark evaluator."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from benchmarks.run_all import SUITE

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks"


class IndustrialTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def cli(self, *args, ok=True):
        proc = subprocess.run([ROOT / "uarch", *args], capture_output=True, text=True, timeout=240)
        self.assertEqual(proc.returncode == 0, ok, (args, proc.stdout, proc.stderr))
        return json.loads(proc.stdout if ok else proc.stderr)

    def test_incomplete_handoffs(self):
        for design in SUITE:
            for parts in [("spec.md",), ("rtl",), ("spec.md", "tb"), ("spec.md", "rtl"), ("rtl", "tb")]:
                with self.subTest(design=design, parts=parts):
                    ws = self.tmp / (design + "-" + "-".join(parts))
                    flags = [arg for part in parts for arg in ("--include", part)]
                    result = self.cli("project", "create", BENCH / design, ws, *flags)
                    self.assertIsNone(result["manifest"])
                    self.assertEqual(set(p.name for p in ws.iterdir()), {*parts, "reports"})
                    info = self.cli("-C", ws, "project", "show")
                    self.assertEqual(info["entry"], "unconfigured")
                    self.assertEqual(info["inputs"], sorted(parts))
                    self.assertIn("unconfigured", self.cli("-C", ws, "project", "init", ok=False)["error"])
                    self.assertFalse((ws / ".uarch").exists())

    def test_unknown_input_never_falls_back_to_full_copy(self):
        src = BENCH / "pulp_id_queue"
        dest = self.tmp / "task"
        for name in ("missing", "../rtl", "rtl/..", ".uarch"):
            self.cli("project", "create", src, dest, "--include", name, ok=False)
            self.assertFalse(dest.exists())
        self.cli("project", "create", src, dest)
        self.assertTrue((dest / "verify.py").is_file())
        self.assertFalse((dest / "uarch.project.json").exists())

    @unittest.skipUnless(os.getenv("UARCH_INDUSTRIAL") == "1", "opt in to Verilator + Yosys/Slang")
    def test_rtl_only_external_oracle(self):
        for design in SUITE:
            with self.subTest(design=design):
                src = BENCH / design
                ws = self.tmp / design
                self.cli("project", "create", src, ws, "--include", "rtl")
                # No spec, baseline RTL or bundled utilities in the evaluator directory.
                oracle = ws / "oracle"
                shutil.copytree(src / "tb", oracle / "tb")
                shutil.copyfile(src / "verify.py", oracle / "verify.py")
                contract = dict(
                    design=design,
                    status="draft",
                    spec_ref="unavailable",
                    revision=1,
                    constraints=[],
                    objectives=[],
                    scenarios=[],
                    open_questions=[dict(id="spec", question="Confirm intended behavior with the designer.")],
                )
                manifest = dict(
                    level="L2",
                    source="rtl",
                    contract="contract.json",
                    editable=[str(p.relative_to(ws / "rtl")) for p in (ws / "rtl").rglob("*") if p.is_file()],
                    verification_files=[str(p.relative_to(ws)) for p in oracle.rglob("*") if p.is_file()],
                    check=[sys.executable, "oracle/verify.py", "--rtl-dir", "{work}", "--output", "{out}"],
                )
                (ws / "contract.json").write_text(json.dumps(contract))
                (ws / "uarch.project.json").write_text(json.dumps(manifest))
                project = ("-C", ws, "project")
                self.cli(*project, "init")
                shutil.rmtree(ws / "rtl")
                (ws / "rtl").mkdir()  # the only working DUT must come from the frozen snapshot
                checked = self.cli(*project, "check", "baseline")
                data = json.loads(Path(checked["result"]).read_text())
                self.assertEqual(data["benchmark"], design)
                self.assertTrue(data["functional"]["passed"])
                self.assertGreater(data["functional"]["total_cycles"], 0)
                for key in ("generic_cells", "flops", "path_depth"):
                    self.assertGreater(data["synthesis"][key], 0)
                report = Path(self.cli(*project, "report")["report"]).read_text()
                self.assertIn("generic_cells", report)
                if design == "pulp_id_queue":
                    self.assertGreater(data["functional"]["exists_queries_verified"], 0)
                    self.cli("-C", ws, "tree", "fork", "broken", "--parent", "baseline", "--level", "L2")
                    node = ws / ".uarch/tree/broken"
                    dut = node / "work/cc_id_queue.sv"
                    original = dut.read_text()
                    dut.write_text(original.replace("exists_gnt_o[k] = 1'b1;", "exists_gnt_o[k] = 1'b0;"))
                    self.assertNotEqual(original, dut.read_text())
                    self.cli("-C", ws, "tree", "freeze", "broken")
                    self.cli(*project, "check", "broken", ok=False)
                    failure = json.loads((node / "check.json").read_text())
                    self.assertIn("exists handshake mismatch", Path(failure["log"]).read_text())
                    self.cli(*project, "export", "broken", ok=False)
