"""Executable scenario: a sporadic probe contends with persistent traffic."""

from .model import RoundRobinArbiter


def measure_probe_wait(contract, metric_id):
    metric = next((item for item in contract["metrics"] if item["id"] == metric_id), None)
    if metric is None:
        raise ValueError(f"unknown metric: {metric_id}")
    scenario = next(item for item in contract["scenarios"] if item["id"] == metric["scenario_id"])
    if (contract["design"], metric_id, scenario.get("kind"), metric["unit"], metric["direction"]) != (
        "rr_arbiter", "max_probe_wait", "sporadic_probe_always_ready", "cycles", "minimize"
    ):
        raise ValueError("no runner for this design, scenario and metric combination")

    fields = ("ports", "data_width", "probe_port", "timeout_cycles")
    for field in fields:
        if type(scenario.get(field)) is not int or scenario[field] < int(field != "probe_port"):
            raise ValueError(f"invalid scenario field: {field}")
    ports, width, probe_port, timeout = (scenario[field] for field in fields)
    if probe_port >= ports:
        raise ValueError("probe_port must be in range")
    arrivals = scenario.get("injection_cycles")
    if not isinstance(arrivals, list) or not arrivals or any(
        type(value) is not int or value < 0 for value in arrivals
    ):
        raise ValueError("injection_cycles must be a nonempty list of nonnegative integers")

    data = [0] * ports
    probe_mask = 1 << probe_port
    background = ((1 << ports) - 1) ^ probe_mask
    runs = []
    for arrival in arrivals:
        model = RoundRobinArbiter(ports, width)
        model.step(rst=True, in_valid=0, in_data=data, out_ready=True)
        wait = None
        for cycle in range(arrival + timeout):
            valid = background | (probe_mask if cycle >= arrival else 0)
            observed = model.step(rst=False, in_valid=valid, in_data=data, out_ready=True)
            if observed.in_ready & probe_mask:
                wait = cycle - arrival
                break
        runs.append({"injection_cycle": arrival, "wait_cycles": wait})

    waits = [run["wait_cycles"] for run in runs if run["wait_cycles"] is not None]
    timed_out = len(waits) != len(runs)
    return {
        "status": "timeout" if timed_out else "measured",
        "metric": metric_id, "unit": metric["unit"],
        "scenario": {"id": scenario["id"], "version": scenario["version"]},
        "value": None if timed_out else max(waits), "runs": runs,
    }


def main():
    import argparse
    import json
    from pathlib import Path

    from uarch import read_contract, validate

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", type=Path)
    parser.add_argument("metric", nargs="?", default="max_probe_wait")
    args = parser.parse_args()
    try:
        contract, digest = read_contract(args.contract)
        validate(contract)
        result = measure_probe_wait(contract, args.metric)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    result["contract"] = {"design": contract["design"], "revision": contract["revision"],
                          "status": contract["status"], "sha256": digest}
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["status"] == "measured" else 1


if __name__ == "__main__":
    raise SystemExit(main())
