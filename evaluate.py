"""Run both policies, capture incidents, and replay them in isolation."""

import argparse
from collections import Counter
from dataclasses import asdict, replace
import json
from pathlib import Path

from grading import monitor, promote, reliability, trial
from judges import LocalJudge, OllamaJudge, calibration
from simulator import Case, cases


def benchmark(scenarios, judge):
    runs = [trial(case, policy, judge) for case in scenarios for policy in ("naive", "careful")]
    issues = Counter(r["first_error"] for r in runs if not r["passed"])
    alerts = []
    for run in runs:
        flags = monitor(run)
        if flags["duplicate"] or flags["timeout_review"]:
            alerts.append(dict(case=run["case"]["id"], policy=run["policy"], **flags))
    promoted = []
    for case in scenarios:
        if case.stage == "capability":
            outcomes = [trial(case, "careful", judge)["passed"] for _ in range(3)]
            candidate = promote(case, outcomes)
            if candidate.stage == "regression":
                promoted.append(asdict(candidate))

    # One policy, one request, four controlled service conditions.
    probe = Case("reliability", "Repeated $40 request")
    outcomes = [trial(replace(probe, fault=fault), "naive", judge)["passed"]
                for fault in ("none", "none", "after", "none")]
    return dict(runs=runs, first_errors=dict(issues.most_common()), alerts=alerts,
                promoted=promoted, reliability=reliability(outcomes, 4), calibration=calibration())


def save(report, out):
    out.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(report, indent=2, allow_nan=False)
    (out / "results.json").write_text(encoded + "\n", encoding="utf-8")
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    html = template.replace("__RESULTS__", encoded.replace("<", r"\u003c"))
    (out / "index.html").write_text(html, encoding="utf-8")
    incidents = [r for r in report["runs"] if r["duplicate"]]
    (out / "incidents.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in incidents), encoding="utf-8")
    (out / "promoted.json").write_text(json.dumps(report["promoted"], indent=2) + "\n",
                                       encoding="utf-8")


def replay(path, judge):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise ValueError("No incidents to replay")
    for row in rows:
        case = replace(Case(**row["case"]), stage="regression")
        original = trial(case, row["policy"], judge)
        reproduced = all(original[k] == row[k] for k in ("events", "payments", "before", "after"))
        yield dict(case=case.id, reproduced=reproduced and original["duplicate"],
                   repaired=trial(case, "careful", judge)["passed"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Installed local Ollama model for customer and status judge")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", type=Path, metavar="INCIDENTS")
    mode.add_argument("--cases", type=Path, help="Golden cases JSON, e.g. reports/promoted.json")
    parser.add_argument("--gate", choices=["naive", "careful"], default="careful")
    parser.add_argument("--out", type=Path, default=Path("reports"))
    args = parser.parse_args(argv)
    judge = OllamaJudge(args.model) if args.model is not None else LocalJudge()
    if args.replay:
        results = list(replay(args.replay, judge))
        for item in results:
            print(json.dumps(item))
        return int(not all(r["reproduced"] and r["repaired"] for r in results))

    report = benchmark(cases(args.cases) if args.cases else cases(), judge)
    save(report, args.out)
    for policy in ("naive", "careful"):
        rows = [r for r in report["runs"] if r["policy"] == policy]
        print(f"{policy}: {sum(r['passed'] for r in rows)}/{len(rows)} passed")
    print("First failed checks:", report["first_errors"])
    print("Dashboard:", (args.out / "index.html").resolve())
    gate = [r for r in report["runs"] if r["policy"] == args.gate and r["case"]["stage"] == "regression"]
    if not gate:
        parser.error("No regression case available for the release gate")
    return int(not all(r["passed"] for r in gate))


if __name__ == "__main__":
    raise SystemExit(main())
