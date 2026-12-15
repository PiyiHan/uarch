#!/usr/bin/env python3
"""Run verification (and optional synthesis) across all 6 industrial RTL benchmarks."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
SUITE = (
    "axi_crossbar",
    "axis_ram_switch",
    "pulp_id_queue",
    "pulp_omega_net",
    "bsg_wormhole_router",
    "opentitan_hmac",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, default=Path(tempfile.gettempdir()) / "rtl_bench_suite")
    parser.add_argument("--sim-only", action="store_true")
    parser.add_argument("benchmarks", nargs="*", default=list(SUITE))
    args = parser.parse_args()

    out_root = args.output_root.resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    summary = {}
    for name in args.benchmarks:
        script = HERE / name / "verify.py"
        if not script.is_file():
            raise ValueError(f"unknown benchmark: {name}")
        out_dir = out_root / name
        cmd = [sys.executable, str(script), "--output", str(out_dir)]
        if args.sim_only:
            cmd.append("--sim-only")
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
        summary[name] = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
