import json
from pathlib import Path
import subprocess
import shutil
from tempfile import TemporaryDirectory
import unittest

from benchmarks.rr_arbiter.tests.explore import SEEDS, compare, exercise, holdout, policy
from benchmarks.rr_arbiter.tests.performance import Router, evaluate, rtl_run


class ExplorationTests(unittest.TestCase):
    def test_illegal_decision(self):
        cfg = holdout(17)
        for decision in ((-1, 0), (0, 4), (True, 1), (4, 0)):
            with self.subTest(decision=decision), self.assertRaises(ValueError):
                exercise(cfg, lambda *args: decision)

    def test_baseline_equivalence(self):
        choose = policy(Path("benchmarks/rr_arbiter/policy/policy.py"))
        for seed in SEEDS:
            cfg = holdout(seed)
            self.assertEqual(cfg, holdout(seed))
            router = Router(cfg, "global", "fixed")
            self.assertEqual(exercise(cfg, choose), evaluate({"write": cfg, "read": cfg}, router.step))

    def test_outcome_is_opt_in_and_measures_real_policy(self):
        traffic = json.loads(Path("benchmarks/rr_arbiter/tests/cases/performance.json").read_text())
        cfg = {"write": traffic, "read": traffic}
        first = evaluate(cfg, Router(traffic, "pointer", "rotate").step)
        second = evaluate(cfg, Router(traffic, "global", "fixed").step)
        with self.assertRaises(ValueError):
            compare(first, second, {})
        with self.assertRaises(ValueError):
            compare(first, second, {"comparison": "outcome"})
        for invalid in ({"write.typo": 3}, {"write.destination_gap": True}, {"read.max_fifo_wait": -1}):
            with self.assertRaises(ValueError):
                compare(first, second, {"comparison": "outcome", "maxima": invalid})
        compare(first, second, {"comparison": "outcome", "maxima": {"write.destination_gap": 0}})
        with self.assertRaisesRegex(ValueError, "worst_source_gap=32"):
            compare(first, second, {"comparison": "outcome", "maxima": {"write.worst_source_gap": 1}})

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "Icarus required")
    def test_cycle_checks_ports_not_structure_and_outcome_still_checks_stalls(self):
        root = Path("benchmarks/rr_arbiter")
        traffic = holdout(17)
        cfg = {"write": traffic, "read": traffic}
        reference = evaluate(cfg, Router(traffic, "pointer", "rotate").step)
        guide = exercise(traffic, policy(root / "policy/policy.py"))
        with TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            rtl = tmp / "dut"
            shutil.copytree(root / "rtl", rtl)
            router = rtl / "router.sv"
            original = router.read_text()
            parallel = original.replace(".DATA_W(32)", ".DATA_W(32), .PARALLEL(1'b1)")
            self.assertNotEqual(original, parallel)
            for name, code in [("scan", original), ("split", parallel)]:
                router.write_text(code)
                dut = rtl_run(cfg, rtl, tmp / name)
                compare(reference, dut, {})
                with self.assertRaisesRegex(ValueError, "cycle="):
                    compare(guide, dut, {})
                cap = dut[0]["read"]["max_fifo_wait"]
                compare(guide, dut, {"comparison": "outcome", "maxima": {"read.max_fifo_wait": cap}})
                with self.assertRaisesRegex(ValueError, "read.max_fifo_wait="):
                    compare(guide, dut, {"comparison": "outcome", "maxima": {"read.max_fifo_wait": cap - 1}})
            # Updating the destination during backpressure must fail before policy comparison.
            router.write_text(original.replace("out_valid && out_ready", "out_valid"))
            with self.assertRaisesRegex(ValueError, "unstable destination"):
                rtl_run(cfg, rtl, tmp / "bad")

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "Icarus required")
    def test_different_rtl_policy_uses_actual_metrics(self):
        from benchmarks.rr_arbiter.tests.explore import main
        from unittest.mock import patch
        from uarch_tree import digest

        root = Path("benchmarks/rr_arbiter").resolve()
        with TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            traffic = root / "tests/cases/performance.json"
            (tmp / "env.json").write_text(
                json.dumps(
                    [
                        dict(level="L2", scenario_id=k, path=str(traffic), sha256=digest(traffic))
                        for k in ("read", "write")
                    ]
                )
            )
            (tmp / "contract.json").write_text(
                json.dumps(
                    {
                        "implementation": {
                            "L2": {
                                "comparison": "outcome",
                                "maxima": {"write.destination_gap": 4, "read.max_fifo_wait": 40},
                            }
                        }
                    }
                )
            )
            args = [
                "check",
                "--work",
                str(root / "rtl"),
                "--out",
                str(tmp),
                "--env",
                str(tmp / "env.json"),
                "--contract",
                str(tmp / "contract.json"),
                "--accept",
            ]
            from contextlib import redirect_stdout
            import io

            with patch("sys.argv", args), redirect_stdout(io.StringIO()):
                main()
            data = json.loads((tmp / "result.json").read_text())
            self.assertNotIn("matched_cycles", data)
            self.assertNotIn("policy_sha256", data)
            self.assertEqual(set(data["evaluated_cycles"]), {"public", *map(str, SEEDS)})
            self.assertEqual(data["workloads"]["public"]["write"]["worst_source_gap"], 0)
            self.assertEqual(data["workloads"]["public"]["read"]["max_fifo_wait"], 20)

    def test_template_isolation(self):
        with TemporaryDirectory() as tmp:
            first = Path(tmp) / "first"
            second = Path(tmp) / "second"

            def create(src, dst):
                return subprocess.run(
                    ["./uarch", "project", "create", src, dst], capture_output=True, timeout=10
                )

            self.assertEqual(create("benchmarks/rr_arbiter", first).returncode, 0)
            (first / "reports/old").write_text("history")
            (first / ".uarch").mkdir()
            self.assertEqual(create(first, second).returncode, 0)
            self.assertFalse((second / ".uarch").exists())
            self.assertFalse((second / "reports/old").exists())
            self.assertFalse((second / "engine").exists())
            self.assertNotEqual(create(first, second).returncode, 0)
            self.assertNotEqual(create(first, first / "nested").returncode, 0)
            (second / "policy/policy.py").write_text("changed")
            self.assertNotEqual((first / "policy/policy.py").read_text(), "changed")

    def test_independent_report(self):
        with TemporaryDirectory() as tmp:
            workspace = Path(tmp).resolve() / "new workspace"
            subprocess.check_call(
                ["./uarch", "project", "create", "benchmarks/rr_arbiter", workspace],
                stdout=subprocess.DEVNULL,
            )

            def cli(*args):
                return json.loads(
                    subprocess.check_output(["./uarch", "-C", workspace, "project", *args], timeout=10)
                )

            cli("init")
            check = cli("check", "baseline")
            result = json.loads(Path(check["result"]).read_text())
            self.assertEqual(set(result["workloads"]), {"public", *map(str, SEEDS)})
            self.assertEqual(result["workloads"]["public"]["read"]["transfers"], 136)
            report = Path(cli("report")["report"])
            self.assertEqual(report, workspace / "reports/index.html")
            self.assertIn("160 / 214", report.read_text())
            Path(check["result"]).write_text('{"changed":true}')
            cli("report")
            self.assertNotIn("160 / 214", report.read_text())
            self.assertIn("记录失配", report.read_text())
