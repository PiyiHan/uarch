from pathlib import Path
import json
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uarch_eda as eda


class ToolBoundary(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "vendor sample.sv"
        self.file.write_text("`protected128\nFAKE-INPUT\n`endprotected128\n")

    def test_vcs_only(self):
        plan = eda.sim_plan("tb", [self.file], self.root, backend="vcs")
        self.assertEqual(plan["formats"], ["vcs128"])
        self.assertNotIn("FAKE-INPUT", str(plan))
        self.assertEqual(plan["build"][-1], str(self.file))
        for backend in ("iverilog", "verilator"):
            with self.assertRaises(ValueError):
                eda.sim_plan("tb", [self.file], self.root, backend=backend)
        self.file.write_text("`protected128\n")
        with self.assertRaises(ValueError):
            eda.envelope(self.file)
        self.file.write_text("`pragma protect begin_protected\n`pragma protect end_protected\n")
        self.assertEqual(eda.envelope(self.file), ["pragma"])

    def test_uvs_site_adapter(self):
        cfg = self.root / "config.json"
        cfg.write_text(json.dumps({"tools": {"uvs": "site-uvs"}, "simulation": "uvs"}))
        with patch.dict("os.environ", {"UARCH_EDA_CONFIG": str(cfg)}):
            with self.assertRaises(ValueError):
                eda.sim_plan("tb", [self.file], self.root)
            self.file.write_text("module tb; endmodule")
            plan = eda.sim_plan("tb", [self.file], self.root)
            self.assertEqual(json.loads(plan["build"][-1])["files"], [str(self.file)])

    @unittest.skipUnless(shutil.which("yosys") and shutil.which("verilator"), "RTL tools required")
    def test_proxy_does_not_dispatch_dc(self):
        cfg = self.root / "site.json"
        cfg.write_text(json.dumps({"synthesis": "dc", "tools": {"dc": "not-a-real-dc"}}))
        (self.root / "dut.sv").write_text(
            "module dut(input logic clk,d,output logic q); always_ff @(posedge clk) q<=d; endmodule"
        )
        recipe = dict(top="dut", sources=["dut.sv"])
        with patch.dict("os.environ", {"UARCH_EDA_CONFIG": str(cfg)}):
            result = eda.fast_rtl(self.root, self.root, recipe)
            self.assertEqual((result["backend"], result["flops"]), ("yosys", 1))
            (self.root / "again").mkdir()
            with self.assertRaisesRegex(ValueError, "flops=1"):
                eda.fast_rtl(self.root, self.root / "again", dict(recipe, maxima={"flops": 0}))

    def test_local_dc_driver(self):
        fake = self.root / "fake-dc"
        fake.write_text("""#!/bin/sh
set -eu
test "$1" = -f && test -f "$2" && test "$UARCH_TOP" = demo
echo '{"fixture":true}' > "$UARCH_METRICS"
""")
        fake.chmod(0o755)
        cfg = self.root / "cfg.json"
        cfg.write_text(
            json.dumps({"synthesis": "dc", "tools": {"dc": str(fake)}, "dc_script": str(self.file)})
        )
        with patch.dict("os.environ", {"UARCH_EDA_CONFIG": str(cfg)}):
            self.assertTrue(eda.synthesize(self.root, "demo", {}, "a")["measurements"]["fixture"])
            with self.assertRaises(ValueError):
                eda.synthesize(self.root, "demo", {}, "a")
