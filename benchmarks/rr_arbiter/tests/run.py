"""Run the arbiter's cycle regression and comparable generic synthesis."""

import argparse
import json
from pathlib import Path
import random
import uarch_eda as eda

from .model import RoundRobinArbiter


RTL = Path(__file__).resolve().parents[1] / "rtl"
CONFIGURATIONS = ((1, 1), (3, 8), (8, 32))


def trace(ports, width, output, seed):
    rng = random.Random(seed)
    model = RoundRobinArbiter(ports, width)
    mask = (1 << ports) - 1
    pending = 0
    payloads = [0] * ports
    waits = [0] * ports
    rows = []

    def step(valid, ready, rst=False):
        nonlocal pending
        assert rst or valid & pending == pending
        for index in range(ports):
            bit = 1 << index
            if valid & bit and not pending & bit:
                payloads[index] = rng.getrandbits(width)
        correct = model.step(rst=rst, in_valid=valid, in_data=payloads, out_ready=ready)
        accepted = valid & correct.in_ready
        assert accepted.bit_count() == int(correct.out_valid and ready)
        if not rst and ready and valid:
            assert accepted, "unexpected idle cycle"
        for index in range(ports):
            bit = 1 << index
            if rst or not valid & bit or accepted & bit:
                waits[index] = 0
            elif accepted:
                waits[index] += 1
                assert waits[index] < ports, "persistent request exceeded handshake fairness bound"
        packed = sum(value << (i * width) for i, value in enumerate(payloads))
        values = (rst, valid, packed, ready, correct.in_ready, correct.out_valid,
                  correct.out_data, correct.out_idx)
        rows.append(" ".join(format(value, "x") for value in values))
        pending = 0 if rst else valid & ~correct.in_ready

    step(0, False, rst=True)
    step(1 << (ports-1), False)
    step((1 << (ports-1)) | 1, True)
    step(pending, True)
    step(0, True)
    step(mask, False)
    step(mask, True, rst=True)
    for _ in range(ports * 3):
        step(mask, True)
    step(0, False, rst=True)
    for _ in range(512):
        step(pending | rng.getrandbits(ports), bool(rng.getrandbits(1)))
    for _ in range(ports):
        step(pending, True)
    assert pending == 0
    output.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return len(rows)


def regression(output, seed, rtl_dir):
    cases = []
    for ports, width in CONFIGURATIONS:
        work = output / f"n{ports}-dw{width}"
        work.mkdir(exist_ok=True)
        cycles = trace(ports, width, work / "trace.hex", seed)
        launch = eda.compile_sim('tb', [Path(__file__).with_name('tb.sv'),rtl_dir/'rr_arbiter.sv'], work,
                                 params={'N':ports, 'DATA_W':width})
        variants = [("scan", 0), ("split_priority", 1)]
        if ports == 3:
            variants.append(("no_stall_lock", 2))
        for name, index in variants:
            output_text = eda.run([*launch, '+trace=trace.hex', f'+variant={index}'],work,work/f'{name}.log')
            expected = "MISMATCH cycle=2 " if index == 2 else f"PASS cycles={cycles}"
            if expected not in output_text:
                raise RuntimeError(f"unexpected {name} behavior at N={ports}: {output_text[:350]}")
        cases.append({"ports": ports, "data_width": width, "cycles": cycles})
    return cases


def synthesis(output):
    results = {}
    for name, value in (("scan", 0), ("split_priority", 1)):
        results[name] = eda.synthesize(output, 'rr_arbiter', {'N':8, 'DATA_W':32, 'PARALLEL':value}, name)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".uarch/rr_arbiter"))
    parser.add_argument("--rtl-dir", type=Path, default=RTL, help="directory containing candidate rr_arbiter.sv; tests use the project reference testbench")
    parser.add_argument("--simulation-only", action="store_true", help="skip synthesis during local iteration")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result_path = output / "result.json"
    result_path.unlink(missing_ok=True)
    rtl_dir = args.rtl_dir.resolve()
    (output / "rr_arbiter.sv").write_bytes((rtl_dir / "rr_arbiter.sv").read_bytes())
    report = {"seed": args.seed, "regression": regression(output, args.seed, output),
              "fault_candidate": {"name": "no_stall_lock", "first_mismatch_cycle": 2},
              "synthesis": {} if args.simulation_only else synthesis(output)}
    result_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
