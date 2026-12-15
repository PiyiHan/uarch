#!/usr/bin/env python3
"""Standalone functional verification and PPA synthesis harness for axis_ram_switch."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
DEFAULT_RTL = HERE / "rtl"
TB_DIR = HERE / "tb"
TOP = "axis_ram_switch"
SYNTH_PARAMS = {
    "FIFO_DEPTH": 64,
    "CMD_FIFO_DEPTH": 8,
    "S_COUNT": 4,
    "M_COUNT": 4,
    "S_DATA_WIDTH": 16,
    "M_DATA_WIDTH": 16,
    "ID_ENABLE": 1,
    "S_ID_WIDTH": 4,
    "DROP_BAD_FRAME": 1,
    "UPDATE_TID": 1,
    "RAM_PIPELINE": 2,
}


def run_cmd(argv: list[str], cwd: Path, log_path: Path) -> str:
    proc = subprocess.run(argv, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log_path.write_text(proc.stdout, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"{argv[0]} failed (exit {proc.returncode}); tail:\n{proc.stdout[-1500:]}")
    return proc.stdout


_STRIP_RE = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\])*\"", re.DOTALL)
_UNIT_RE = re.compile(r"\b(module|package|interface|primitive)\s+(?:automatic\s+|static\s+)?([A-Za-z_]\w*)\b")
_IMPORT_RE = re.compile(r"\bimport\s+([A-Za-z_]\w*)\s*::")


def collect_rtl(rtl_dir: Path) -> list[Path]:
    candidates = sorted({*rtl_dir.rglob("*.v"), *rtl_dir.rglob("*.sv")})
    pkg_files: dict[Path, tuple[set[str], set[str]]] = {}
    mod_files: list[Path] = []
    top_files: list[Path] = []

    for path in candidates:
        stripped = _STRIP_RE.sub(" ", path.read_text(encoding="utf-8", errors="ignore"))
        units = _UNIT_RE.findall(stripped)
        if not units:
            continue
        kinds = {kind for kind, _ in units}
        names = {name for _, name in units}
        if "package" in kinds:
            pkg_names = {name for kind, name in units if kind == "package"}
            imports = set(_IMPORT_RE.findall(stripped)) - pkg_names
            pkg_files[path] = (pkg_names, imports)
        elif TOP in names:
            top_files.append(path)
        else:
            mod_files.append(path)

    ordered_pkgs: list[Path] = []
    provided_pkgs: set[str] = set()
    remaining = dict(pkg_files)
    all_declared = set().union(*(p for p, _ in pkg_files.values())) if pkg_files else set()
    while remaining:
        ready = sorted(
            p for p, (_, imps) in remaining.items()
            if not ((imps & all_declared) - provided_pkgs)
        )
        if not ready:
            ready = [min(remaining)]
        for p in ready:
            ordered_pkgs.append(p)
            provided_pkgs |= remaining.pop(p)[0]

    files = [*ordered_pkgs, *mod_files, *top_files]
    if not files:
        raise ValueError(f"no Verilog/SystemVerilog compilation units found in {rtl_dir}")
    return files


def run_simulation(rtl_dir: Path, rtl_files: list[Path], work: Path) -> dict:
    sim_dir = work / "sim"
    shutil.rmtree(sim_dir, ignore_errors=True)
    sim_dir.mkdir(parents=True, exist_ok=True)
    inc_flags = [f"-I{d}" for d in sorted({rtl_dir, *(f.parent for f in rtl_files)})]
    build_cmd = [
        "verilator",
        "--binary",
        "--timing",
        "--assert",
        "-Wno-fatal",
        "-j",
        "2",
        "--Mdir",
        "obj",
        "--top-module",
        "tb_axis_ram_switch",
        *inc_flags,
        *map(str, rtl_files),
        str(TB_DIR / "tb_axis_ram_switch.sv"),
    ]
    run_cmd(build_cmd, sim_dir, sim_dir / "build.log")
    out = run_cmd(["./obj/Vtb_axis_ram_switch"], sim_dir, sim_dir / "sim.log")
    match = re.search(r"PASS cycles=(\d+) frames=(\d+) bad_dropped=(\d+)", out)
    if not match:
        raise RuntimeError(f"simulation did not report PASS:\n{out[-1200:]}")
    return {
        "passed": True,
        "total_cycles": int(match.group(1)),
        "frames_delivered": int(match.group(2)),
        "bad_frames_dropped": int(match.group(3)),
    }


def run_synthesis(rtl_dir: Path, rtl_files: list[Path], work: Path) -> dict:
    synth_dir = work / "synth"
    shutil.rmtree(synth_dir, ignore_errors=True)
    synth_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(rtl_dir, synth_dir, dirs_exist_ok=True)
    local_names = [f.relative_to(rtl_dir).as_posix() for f in rtl_files]
    (synth_dir / "sources.f").write_text("\n".join(local_names) + "\n", encoding="utf-8")
    g_flags = " ".join(f"-G {k}={v}" for k, v in SYNTH_PARAMS.items())
    script = (
        f"read_slang --top {TOP} {g_flags} -f sources.f; "
        f"synth -flatten -top {TOP}; "
        f"check -assert; ltp -noff; write_json netlist.json"
    )
    out = run_cmd(["yosys", "-Q", "-T", "-m", "slang", "-p", script], synth_dir, synth_dir / "synth.log")
    cells = json.loads((synth_dir / "netlist.json").read_text(encoding="utf-8"))["modules"][TOP]["cells"]
    depth_m = re.search(r"Longest topological path .*\(length=(\d+)\)", out)
    if not depth_m:
        raise RuntimeError("missing topological path depth in Yosys log")
    return {
        "top_module": TOP,
        "parameters": SYNTH_PARAMS,
        "generic_cells": len(cells),
        "flops": sum("DFF" in c["type"] for c in cells.values()),
        "path_depth": int(depth_m.group(1)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rtl-dir", type=Path, default=DEFAULT_RTL)
    parser.add_argument("--output", type=Path, default=Path(tempfile.gettempdir()) / "rtl_bench_axis_ram_switch")
    parser.add_argument("--sim-only", action="store_true")
    args = parser.parse_args()

    rtl_dir = args.rtl_dir.resolve(strict=True)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result_file = output / "result.json"
    result_file.unlink(missing_ok=True)

    rtl_files = collect_rtl(rtl_dir)
    functional = run_simulation(rtl_dir, rtl_files, output)
    synthesis = {} if args.sim_only else run_synthesis(rtl_dir, rtl_files, output)

    report = {
        "benchmark": "axis_ram_switch",
        "top_module": TOP,
        "status": "passed",
        "functional": functional,
        "synthesis": synthesis,
    }
    result_file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
