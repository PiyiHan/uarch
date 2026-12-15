import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from render_report import hierarchy_view, workload_view


SAMPLE = """module leaf(input logic clk, d, output logic q);
    always_ff @(posedge clk) q <= d;
endmodule
module pair(input logic clk, d, output logic q);
    logic link;
    leaf first(.clk(clk), .d(d), .q(link));
    leaf second(.clk(clk), .d(link), .q(q));
endmodule
module top(input logic clk, input logic [1:0] d, output logic [1:0] q);
    pair left(.clk(clk), .d(d[0]), .q(q[0]));
    pair right(.clk(clk), .d(d[1]), .q(q[1]));
endmodule
"""


@unittest.skipUnless(shutil.which("yosys"), "Yosys with Slang required")
class HierarchyTest(unittest.TestCase):
    def test_repeated_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (src / "top.sv").write_text(SAMPLE)
            cmd = [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "engine/uarch.py"),
                "--store",
                root / "tree",
            ]
            subprocess.check_output([*cmd, "tree", "init", "demo", "--level", "L2", "--source", src])
            data = json.loads(
                subprocess.check_output([*cmd, "topology", "extract", "demo", "--top", "top", "top.sv"])
            )
            objects = data["objects"]
            for side in ("left", "right"):
                path = f"top/{side}"
                self.assertEqual(
                    objects[f"instance:{path}/first"]["connections"]["q"],
                    objects[f"instance:{path}/second"]["connections"]["d"],
                )
                self.assertIn(f"port:{path}/first/q", objects)
            html = hierarchy_view(objects, "top")
            self.assertEqual(html.count("本层连接"), 7)
            self.assertIn("子模块 <code>top/right/second</code>", html)
            self.assertNotIn("top/left/first · q</code></td><td><code>instance:top/right/", html)


class ComparisonTests(unittest.TestCase):
    def test_delta_uses_a_matching_baseline_only(self):
        fields = [dict(id="depth", scenario_id="synth", unit="levels", direction="minimize")]
        def sample(n):
            return {"public": {"synth": {"depth": n}}}
        group = ("L2", "same", ("public",))
        html = workload_view({group: {"new": sample(17), "baseline": sample(29)}}, fields)
        self.assertIn("-41.4%", html)
        self.assertIn("改善", html)
        separate = {group: {"baseline": sample(29)}, ("L2", "other", ("public",)): {"new": sample(17)}}
        self.assertNotIn("-41.4%", workload_view(separate, fields))
