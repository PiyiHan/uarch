import json
import os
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
    Path('a.sv').write_text('candidate')
    assert subprocess.run(['./uarch-check']).returncode == 0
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
        self.config = self.base / "uarch.project.json"
        self.config.write_text(
            json.dumps(
                dict(
                    source="src",
                    level="L2",
                    editable=["a.sv"],
                    contract=str(ROOT / "contracts/rr_arbiter.tests.json"),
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
            [sys.executable, ROOT / "uarch.py", "--store", self.store, *args],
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
        self.assertEqual(sorted(json.loads(p.read_text())["status"] for p in attempts), ["failed", "passed"])
        self.launch("STALE")
        self.wait("STALE", ["returned"])
        self.call("job", "collect", "STALE", ok=False)
        cfg["worker_checks"]["L2"].append("different")
        self.config.write_text(json.dumps(cfg))
        self.launch("CHANGED", ok=False)

    def test_site_command(self):
        script = self.base / "test.tcl"
        script.write_text("# site owned")
        dry = self.call(
            "eda", "flow", "dc", "--script", script, "--source", "src", "--work", "dc-out", "--dry-run"
        )
        self.assertEqual(dry["argv"][-2:], ["-f", str(script)])
        cfg = self.base / "site.json"
        cfg.write_text(
            json.dumps(
                {
                    "flows": {
                        "uvs": [sys.executable, "-c", "import sys; print(sys.argv[1:])", "{work}", "{out}"]
                    }
                }
            )
        )
        self.env["UARCH_EDA_CONFIG"] = str(cfg)
        result = self.call("eda", "flow", "uvs", "--source", "src", "--work", "uvs-out")
        self.assertIn(str(self.base / "src"), Path(result["log"]).read_text())
