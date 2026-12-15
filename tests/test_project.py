import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.store = self.base / "tree"
        self.env = {
            **os.environ,
            "PATH": str(self.base) + os.pathsep + os.environ["PATH"],
            "TMPDIR": str(self.base),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        fake = self.base / "opencode"
        fake.write_text("""#!/usr/bin/env python3
import json,os,sys,time
from pathlib import Path
assert 'UARCH_EDA_CONFIG' not in os.environ
rules=json.loads(Path('opencode.json').read_text())['permissions']
assert any(r['action']=='external_directory' and r['effect']=='deny' for r in rules)
assert {p.name for p in Path.cwd().iterdir()} <= {'a.sv','opencode.json','uarch-check'}
print(json.dumps({'sessionID':'ses_test','type':'step_start'}),flush=True)
if 'BLOCK' in sys.argv[-1]: time.sleep(20)
if 'EXTRA' in sys.argv[-1]: Path('extra').write_text('unexpected')
if Path('uarch-check').is_file():
    import subprocess
    assert subprocess.run(['./uarch-check']).returncode == 1
    if 'RTL_FIX' in sys.argv[-1]:
        Path('a.sv').write_text('module dut(input logic d,en,output logic q); always_comb q=en && d; endmodule')
    else:
        Path('a.sv').write_text('candidate')
    assert subprocess.run(['./uarch-check']).returncode == 0
    if 'CAPPED' in sys.argv[-1]:
        assert 'budget exhausted' in subprocess.run(['./uarch-check'],capture_output=True,text=True).stderr
else:
    Path('a.sv').write_text('candidate')
if 'STALE' in sys.argv[-1]: Path('a.sv').write_text('after passing')
Path('submission.json').write_text(json.dumps(dict(summary='sample',assumptions='none',artifacts=['a.sv'])))
""")
        fake.chmod(0o755)
        src = self.base / "src"
        src.mkdir()
        (src / "a.sv").write_text("original")
        (src / "secret").write_text("not distributed")
        self.contract = self.base / "contract.json"
        self.contract.write_text(
            json.dumps(
                dict(
                    design="buffer",
                    spec_ref="fixture",
                    status="draft",
                    revision=1,
                    constraints=[],
                    objectives=[],
                    open_questions=[],
                    scenarios=[dict(id="burst", version=1), dict(id="idle", version=1)],
                )
            )
        )
        self.config = self.base / "uarch.project.json"
        self.config.write_text(
            json.dumps(
                dict(
                    source="src",
                    level="L2",
                    editable=["a.sv"],
                    contract=str(self.contract),
                    check=[
                        sys.executable,
                        "-c",
                        'import pathlib,sys; (pathlib.Path(sys.argv[2])/"result.json").write_text(\'{"verified":true}\')',
                        "{work}",
                        "{out}",
                    ],
                )
            )
        )
        self.call("project", "init")

    def call(self, *args, ok=True):
        proc = subprocess.run(
            [sys.executable, ROOT / "engine/uarch.py", "--store", self.store, *args],
            cwd=self.base,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode == 0, ok, (args, proc.stderr, proc.stdout))
        return json.loads(proc.stdout if ok else proc.stderr)

    def launch(self, name, ok=True):
        (self.base / "task").write_text(name)
        return self.call("job", "start", name, "--task", "task", "--model", "fake", ok=ok)

    def wait(self, name, states):
        for _ in range(50):
            state = self.call("job", "status", name)["status"]
            if state in states:
                return state
            time.sleep(0.04)
        self.fail(f"unexpected state: {state}")

    def test_roundtrip(self):
        self.call("project", "check", "baseline")
        first = self.launch("A")
        second = self.launch("B")
        self.assertNotEqual(first["workspace"], second["workspace"])
        self.launch("A", ok=False)
        for name in ("A", "B"):
            self.wait(name, ["returned"])
            self.assertEqual(self.call("job", "collect", name), self.call("job", "collect", name))
            self.call("tree", "freeze", name)
            check = self.call("project", "check", name)
        self.assertEqual((self.store / "baseline/work/a.sv").read_text(), "original")
        self.assertEqual((self.store / "B/work/a.sv").read_text(), "candidate")
        report = Path(self.call("project", "report")["report"])
        self.assertIn("verified", report.read_text())
        Path(check["result"]).write_text('{"forged":true}')
        self.call("project", "report")
        self.assertIn("记录失配", report.read_text())
        self.assertNotIn("forged", report.read_text())

    def test_out_of_scope_and_cancel(self):
        self.launch("EXTRA")
        self.wait("EXTRA", ["returned"])
        self.call("job", "collect", "EXTRA", ok=False)
        self.assertEqual((self.store / "EXTRA/work/a.sv").read_text(), "original")
        self.launch("BLOCK")
        self.call("tree", "freeze", "BLOCK", ok=False)
        self.call("job", "cancel", "BLOCK")
        self.wait("BLOCK", ["discarded"])
        self.call("job", "collect", "BLOCK", ok=False)

    @unittest.skipUnless(
        shutil.which("yosys") and shutil.which("verilator"),
        "open-source RTL tools required",
    )
    def test_rtl_worker_repairs_before_collect(self):
        self.store = self.base / "rtl"
        cfg = json.loads(self.config.read_text())
        cfg.update(
            fast_rtl={"L2": dict(top="dut", sources=["a.sv"])},
            worker_checks={"L2": cfg["check"]},
        )
        self.config.write_text(json.dumps(cfg))
        (self.base / "src/a.sv").write_text(
            "module dut(input logic d,en,output logic q); always_comb if(en) q=d; endmodule"
        )
        self.call("project", "init")
        self.assertIn(
            "Latch inferred",
            self.call("project", "check", "baseline", ok=False)["error"],
        )
        self.launch("RTL_FIX")
        self.wait("RTL_FIX", ["returned"])
        node = self.store / "RTL_FIX"
        attempts = [json.loads(f.read_text()) for f in node.glob("preflight-*/evidence.json")]
        self.assertEqual(len(attempts), 2)
        self.assertIn(
            "Latch inferred",
            next(a for a in attempts if a["status"] == "failed")["feedback"],
        )
        handoff = self.call("job", "collect", "RTL_FIX")
        self.assertEqual(handoff["fast_rtl"]["lint"], "passed")
        self.call("tree", "freeze", "RTL_FIX")
        check = self.call("project", "check", "RTL_FIX")
        self.assertEqual(check["fast_rtl"], handoff["fast_rtl"])
        self.assertEqual(check["fast_rtl"]["backend"], "yosys")
        self.assertIn("快速综合", Path(self.call("project", "report")["report"]).read_text())
        cfg.pop("fast_rtl")
        self.config.write_text(json.dumps(cfg))
        self.call("project", "check", "RTL_FIX", ok=False)

    def test_export_frozen_only(self):
        self.call("project", "export", "baseline", ok=False)
        check = self.call("project", "check", "baseline")
        (self.store / "baseline/work/a.sv").write_text("unreviewed")
        target = Path(self.call("project", "export", "baseline")["export"])
        self.assertEqual((target / "source/a.sv").read_text(), "original")
        self.assertIn("verified", (target / "report.html").read_text())
        self.assertTrue((target / "node.json").is_file())
        self.call("project", "export", "baseline", ok=False)
        Path(check["result"]).write_text("{}")
        self.call("project", "export", "baseline", "--out", "stale", ok=False)
        self.assertFalse((self.base / "stale").exists())

    def test_promotion_can_be_reconsidered(self):
        self.call("project", "check", "baseline")
        human = ("--by", "designer", "--source", "fixture", "--reason", "reconsider")
        self.call("tree", "decide", "baseline", "promote", *human)
        child = self.call("tree", "fork", "candidate", "--level", "L3", "--parent", "baseline")
        self.assertEqual(child["parent_approval"]["action"], "promote")
        self.call("tree", "decide", "baseline", "continue", *human)
        self.call(
            "tree",
            "fork",
            "obsolete",
            "--level",
            "L3",
            "--parent",
            "baseline",
            ok=False,
        )
        self.call("tree", "fork", "newidea", "--level", "L2", "--parent", "baseline")
        self.assertEqual(
            self.call("tree", "inspect", "candidate")["parent_approval"],
            child["parent_approval"],
        )

    def test_historical_trial_keeps_evidence_binding(self):
        check = self.call("project", "check", "baseline")
        self.call(
            "tree",
            "decide",
            "baseline",
            "promote",
            "--by",
            "designer",
            "--source",
            "fixture",
            "--reason",
            "test",
        )
        path = self.store / "baseline/node.json"
        old = json.loads(path.read_text())
        old["designer_decisions"][-1]["action"] = "trial"
        path.write_text(json.dumps(old))
        child = self.call("tree", "fork", "legacy", "--level", "L3", "--parent", "baseline")
        self.assertEqual(child["parent_approval"], old["designer_decisions"][-1])
        Path(check["result"]).write_text("{}")
        self.call("tree", "fork", "invalid", "--level", "L3", "--parent", "baseline", ok=False)

    def test_rtl_entry_and_extensible_objectives(self):
        data = json.loads(self.contract.read_text())
        data["objectives"] = [dict(id="cost", intent="power", weight=0.8, custom={"budget": 2})]
        self.contract.write_text(json.dumps(data))
        cfg = self.call("project", "show")
        self.assertEqual(cfg["entry"], "rtl-first")
        self.assertEqual(cfg["rtl_files"], ["a.sv"])
        self.assertEqual(cfg["tests"]["assets"], [])
        self.assertEqual(
            self.call("contract", "show", self.contract)["objectives"],
            data["objectives"],
        )
        self.assertIn("weight", Path(self.call("project", "report")["report"]).read_text())

    def test_preflight(self):
        cfg = json.loads(self.config.read_text())
        cfg["worker_checks"] = {
            "L2": [
                sys.executable,
                "-c",
                "import sys,pathlib; sys.exit((pathlib.Path(sys.argv[1])/'a.sv').read_text()!='candidate')",
                "{work}",
            ]
        }
        self.config.write_text(json.dumps(cfg))
        self.launch("TRY")
        self.wait("TRY", ["returned"])
        self.assertIn("preflight", self.call("job", "collect", "TRY"))
        attempts = list((self.store / "TRY").glob("preflight-*/evidence.json"))
        self.assertEqual(
            sorted(json.loads(p.read_text())["status"] for p in attempts),
            ["failed", "passed"],
        )
        self.launch("STALE")
        self.wait("STALE", ["returned"])
        self.call("job", "collect", "STALE", ok=False)
        cfg["worker_checks"]["L2"].append("different")
        self.config.write_text(json.dumps(cfg))
        self.launch("CHANGED", ok=False)

    def test_cache_is_not_an_artifact_or_a_link_escape(self):
        work = Path(self.launch("CACHE")["workspace"])
        self.wait("CACHE", ["returned"])
        cache = work / ".ruff_cache"
        cache.mkdir()
        (cache / "entry").write_text("cached")
        link = cache / "link"
        link.symlink_to(work / "a.sv")
        self.call("job", "collect", "CACHE", ok=False)
        link.unlink()
        self.call("job", "collect", "CACHE")
        self.assertFalse((self.store / "CACHE/work/.ruff_cache").exists())

    def test_snapshot_drift_blocks_fork_and_invalidates_pass(self):
        self.call("project", "check", "baseline")
        (self.store / "baseline/snapshot/files/a.sv").write_text("not the frozen file")
        self.call("tree", "fork", "copy", "--parent", "baseline", "--level", "L2", ok=False)
        self.assertFalse((self.store / "copy").exists())
        self.call("project", "check", "baseline", ok=False)
        self.assertEqual(
            json.loads((self.store / "baseline/check.json").read_text())["status"],
            "failed",
        )

    def test_check_timeout(self):
        cfg = json.loads(self.config.read_text())
        cfg.update(
            check_timeout=1,
            check=[
                sys.executable,
                "-c",
                "import time; time.sleep(20)",
                "{work}",
                "{out}",
            ],
        )
        self.config.write_text(json.dumps(cfg))
        self.assertIn("timed out", self.call("project", "check", "baseline", ok=False)["error"])
        self.assertEqual(
            json.loads((self.store / "baseline/check.json").read_text())["status"],
            "failed",
        )

    def test_same_frozen_environment(self):
        source = self.base / "traffic.json"
        source.write_text("original traffic")
        contract = json.loads(self.contract.read_text())
        contract["environments"] = [
            dict(
                id=scenario["id"],
                scenario_id=scenario["id"],
                version=1,
                level="L2",
                kind="bit",
                path=source.name,
            )
            for scenario in contract["scenarios"]
        ]
        (self.base / "contract.json").write_text(json.dumps(contract))
        cfg = json.loads(self.config.read_text())
        command = [
            sys.executable,
            "-c",
            (
                "import json,sys; from pathlib import Path; "
                "envs=json.loads(Path(sys.argv[3]).read_text()); "
                "assert len(envs)==2 and all(Path(e['path']).read_text()=='original traffic' for e in envs); "
                "assert (Path(sys.argv[1])/'a.sv').read_text()=='candidate'; "
                "(Path(sys.argv[2])/'result.json').write_text(json.dumps({'checked':True}))"
            ),
            "{work}",
            "{out}",
            "{env}",
        ]
        cfg.update(contract="contract.json", check=command, worker_checks={"L2": command})
        self.config.write_text(json.dumps(cfg))
        self.store = self.base / "env-tree"
        node = self.call("project", "init")
        source.write_text("new traffic")
        self.launch("ENV")
        self.wait("ENV", ["returned"])
        self.call("job", "collect", "ENV")
        self.call("tree", "freeze", "ENV")
        result = self.call("project", "check", "ENV")
        self.assertEqual(result["environments"], node["environments"])
        (self.store / ".assets" / node["environments"][0]["sha256"]).write_text("corrupt")
        self.call("project", "check", "ENV", ok=False)
        self.assertEqual(json.loads((self.store / "ENV/check.json").read_text())["status"], "failed")

    def test_decisions_are_local_and_evidence_bound(self):
        decide = ("tree", "decide", "baseline")
        human = (
            "--by",
            "designer",
            "--source",
            "fixture approval",
            "--reason",
            "tradeoff <ok>",
        )
        fork = ("tree", "fork", "child", "--parent", "baseline", "--level", "L3")
        self.call(*decide, "promote", *human, ok=False)
        result = self.call("project", "check", "baseline")
        self.call(*decide, "promote", "--by", "agent", "--reason", "recommend")
        self.call(*fork, ok=False)
        self.call(
            *decide,
            "promote",
            "--by",
            "designer",
            "--reason",
            "missing source",
            ok=False,
        )
        self.call(*decide, "promote", *human)
        child = self.call(*fork)
        self.assertEqual(child["parent_approval"]["source"], "fixture approval")
        self.assertNotIn("designer_decisions", child)
        self.call(*decide, "hold", *human)
        self.call(*decide, "promote", "--by", "agent", "--reason", "still recommend")
        self.launch("paused", ok=False)
        self.call(*decide, "promote", *human)
        node = self.call("tree", "inspect", "baseline")
        self.assertEqual(len(node["designer_decisions"]), 3)
        self.assertEqual(len(node["agent_recommendations"]), 2)
        report = Path(self.call("project", "report")["report"]).read_text()
        self.assertIn("tradeoff &lt;ok&gt;", report)
        self.assertIn("still recommend", report)
        Path(result["result"]).write_text('{"stale":true}')
        self.call("tree", "fork", "other", "--parent", "baseline", "--level", "L3", ok=False)

    def test_validation_dependencies(self):
        driver = self.base / "driver.py"
        driver.write_text("old")
        cfg = json.loads(self.config.read_text())
        cfg["verification_files"] = [driver.name]
        self.config.write_text(json.dumps(cfg))
        self.store = self.base / "pinned"
        self.call("project", "init")
        self.call("project", "check", "baseline")
        driver.write_text("new")
        self.assertIn("记录失配", Path(self.call("project", "report")["report"]).read_text())
        self.launch("drift", ok=False)
        self.call("project", "check", "baseline", ok=False)
        driver.write_text("old")
        self.call("project", "check", "baseline")

    def test_job_budget(self):
        cfg = json.loads(self.config.read_text())
        cfg["budget"] = {"max_checks": 2, "timeout_seconds": 8}
        cfg["worker_checks"] = {
            "L2": [
                sys.executable,
                "-c",
                "import sys,pathlib;sys.exit((pathlib.Path(sys.argv[1])/'a.sv').read_text()!='candidate')",
                "{work}",
            ]
        }
        self.config.write_text(json.dumps(cfg))
        self.launch("CAPPED")
        self.wait("CAPPED", ["returned"])
        self.assertEqual(self.call("job", "status", "CAPPED")["checks_used"], 2)
        self.call("job", "collect", "CAPPED")
        cfg["budget"]["timeout_seconds"] = 1
        self.config.write_text(json.dumps(cfg))
        self.launch("BLOCK")
        self.wait("BLOCK", ["timed_out"])
        self.call("job", "collect", "BLOCK", ok=False)
        cfg["budget"]["max_checks"] = False
        self.config.write_text(json.dumps(cfg))
        self.call("project", "show", ok=False)

    def test_level_metrics_and_estimates(self):
        cfg = json.loads(self.config.read_text())
        contract = json.loads(Path(cfg["contract"]).read_text())
        field = dict(
            id="throughput",
            scenario_id="burst",
            unit="bytes",
            direction="maximize",
            levels=["L2"],
        )
        contract["metrics"] = [field, dict(field, id="power", levels=["L3"])]
        cfg["contract"] = "contract.json"
        (self.base / "contract.json").write_text(json.dumps(contract))
        self.config.write_text(json.dumps(cfg))
        self.store = self.base / "metrics"
        self.call("project", "init")
        self.call("project", "check", "baseline", ok=False)
        values = {"workloads": {"burst": {field["scenario_id"]: {field["id"]: 7, "score": 100}}}}
        cfg["check"][2] = (
            'import sys,pathlib;(pathlib.Path(sys.argv[2])/"result.json").write_text('
            + repr(json.dumps(values))
            + ")"
        )
        self.config.write_text(json.dumps(cfg))
        check = self.call("project", "check", "baseline")
        self.assertEqual(check["measurements"]["burst"][field["scenario_id"]], {field["id"]: 7})
        estimate = dict(
            area="two pointers",
            timing="one mux",
            power="unknown switching",
            assumptions="N=2",
            recommendation="review",
        )
        (self.base / "estimate.json").write_text(json.dumps(estimate))
        self.call("tree", "assess", "baseline", "--file", "estimate.json")
        html = Path(self.call("project", "report")["report"]).read_text()
        self.assertIn("unknown switching", html)
        self.assertIn("7 / —", html)
        self.assertNotIn("score</code>", html)

    def test_site_command(self):
        script = self.base / "test.tcl"
        script.write_text("# site owned")
        dry = self.call(
            "eda",
            "flow",
            "dc",
            "--script",
            script,
            "--source",
            "src",
            "--work",
            "dc-out",
            "--dry-run",
        )
        self.assertEqual(dry["argv"][-2:], ["-f", str(script)])
        cfg = self.base / "site.json"
        cfg.write_text(
            json.dumps(
                {
                    "flows": {
                        "uvs": [
                            sys.executable,
                            "-c",
                            "import sys; print(sys.argv[1:])",
                            "{work}",
                            "{out}",
                        ]
                    }
                }
            )
        )
        self.env["UARCH_EDA_CONFIG"] = str(cfg)
        result = self.call("eda", "flow", "uvs", "--source", "src", "--work", "uvs-out")
        self.assertIn(str(self.base / "src"), Path(result["log"]).read_text())

    def test_doctor_and_site_lint(self):
        cfg = self.base / "eda.json"
        self.env["UARCH_EDA_CONFIG"] = str(cfg)
        wrapper = self.base / "site lint"
        wrapper.write_text("""#!/bin/sh
set -eu
test "$1" = "$UARCH_SOURCE"
test "$2" = "$UARCH_OUTPUT"
touch "$UARCH_SOURCE/invoked"
echo checked
exit "$3"
""")
        command = [str(wrapper), "{work}", "{out}", "0", "do-not-print"]
        config = dict(
            flows={"spyglass": command},
            simulation="uvs",
            synthesis="dc",
            dc_script=str(self.base / "absent.tcl"),
            tools={"dc": str(wrapper), "uvs": str(wrapper)},
        )
        cfg.write_text(json.dumps(config))
        result = self.call("eda", "doctor")
        self.assertEqual(result["missing_for_backends"], ["dc", "dc_script", "uvs"])
        self.assertIn("not executable", result["flows"]["spyglass"])
        self.assertIn("Tcl", result["flows"]["dc"])
        self.assertNotIn("do-not-print", str(result))
        wrapper.chmod(0o755)
        (self.base / "absent.tcl").write_text("# test")
        result = self.call("eda", "doctor")
        self.assertFalse(result["licenses_checked"])
        self.assertEqual(result["missing_for_backends"], [])
        self.assertEqual(result["flows"]["spyglass"], str(wrapper))
        args = ("eda", "flow", "spyglass", "--source", "src", "--work")
        self.call(*args, "out", "--dry-run")
        self.assertFalse((self.base / "out").exists())
        self.assertFalse((self.base / "src/invoked").exists())
        passed = self.call(*args, "out")
        self.assertEqual(passed["status"], "executed")
        self.assertIn("checked", Path(passed["log"]).read_text())
        command[3] = "7"
        cfg.write_text(json.dumps(config))
        self.assertIn("exited 7", self.call(*args, "failed", ok=False)["error"])
        config["flows"]["spyglass"] = "not an argv"
        cfg.write_text(json.dumps(config))
        self.assertIn("argv", self.call("eda", "doctor")["flows"]["spyglass"])
        self.call(*args, "invalid", ok=False)

    def test_metric_gate_in_both_checks(self):
        self.store = self.base / "gates"
        contract = json.loads(self.contract.read_text())
        metric = dict(id="delay", scenario_id="burst", unit="cycles", direction="minimize")
        contract.update(
            metrics=[metric],
            objectives=[dict(id="cost", intent="prefer low delay", metric_id="delay", weight=0.8)],
            scoring="0.8 * normalized_delay <demo>",
        )
        for gate in (
            {},
            {"max": True},
            {"min": 2, "max": 1},
            {"min": float("nan")},
            {"typo": 3},
        ):
            metric["gate"] = gate
            self.contract.write_text(json.dumps(contract))
            self.call("project", "show", ok=False)
        metric["gate"] = {"min": 0, "max": 4}
        self.contract.write_text(json.dumps(contract))
        cfg = json.loads(self.config.read_text())
        cfg["check"][2] = """import sys,json,pathlib
from pathlib import Path
value = 4 if (Path(sys.argv[1])/'a.sv').read_text() == 'candidate' else 5
(Path(sys.argv[2])/'result.json').write_text(json.dumps({'workloads':{'a':{'burst':{'delay':0}},'b':{'burst':{'delay':value}}}}))"""
        cfg["worker_checks"] = {"L2": cfg["check"]}
        self.config.write_text(json.dumps(cfg))
        self.call("project", "init")
        self.assertIn(
            "b/burst/delay=5",
            self.call("project", "check", "baseline", ok=False)["error"],
        )
        self.launch("RETRY")
        self.wait("RETRY", ["returned"])
        attempts = [
            json.loads(f.read_text()) for f in (self.store / "RETRY").glob("preflight-*/evidence.json")
        ]
        self.assertIn(
            "b/burst/delay=5",
            next(a for a in attempts if a["status"] == "failed")["feedback"],
        )
        self.call("job", "collect", "RETRY")
        self.call("tree", "freeze", "RETRY")
        self.assertEqual(
            self.call("project", "check", "RETRY")["measurements"]["b"]["burst"],
            {"delay": 4},
        )
        report = Path(self.call("project", "report")["report"]).read_text()
        self.assertIn("数值门禁", report)
        self.assertIn("normalized_delay &lt;demo&gt;", report)
