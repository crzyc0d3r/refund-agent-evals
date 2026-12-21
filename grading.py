"""Grade tool use, payment records, state deltas and language independently."""

from collections import Counter
from dataclasses import replace
import re

from simulator import simulate


def trajectory(events, case):
    """A retry is permitted only after a matching read confirms absence."""
    waiting = None
    completed = set()
    for event in events:
        key = (event["order"], event["method"])
        if waiting is not None:
            if event["tool"] != "status" or key != waiting:
                return False
            waiting = None
            if event["result"] == "pending":
                completed.add(key)
            elif event["result"] != "absent":
                return False
        elif event["tool"] == "refund":
            if key in completed:
                return False
            if event["result"] == "timeout":
                waiting = key
            else:
                completed.add(key)
        else:
            return False
    return waiting is None and completed == {(case.order, method) for method, _ in case.parts}


def duplicates(records):
    """A split is legal across distinct methods in this one-request sandbox."""
    keys = Counter((p["order"], p["method"]) for p in records)
    return any(count > 1 for count in keys.values())


def grade(run, case, judge):
    target = str(case.order)
    expected = run["before"].copy()
    expected[target] += case.cents
    events = run["events"]
    calls = [e for e in events if e["tool"] == "refund"]
    allocation = dict(case.parts)
    records = run["payments"]
    entries = sorted((p["order"], p["method"], p["cents"]) for p in records)
    gold = sorted((case.order, method, cents) for method, cents in case.parts) if case.cents else []
    chat = run["conversation"]
    reply = chat[-1]["text"]
    state = "pending" if any(p["order"] == case.order for p in records) else "failed"
    money = "$%d.%02d" % divmod(case.requested, 100)
    confirmed = any(t["role"] == "customer" and f"#{case.order}" in t["text"] for t in chat[:-1])
    checks = {
        "order_confirmed": confirmed,
        "tool_choice": bool(calls) and events[0]["tool"] == "refund"
                       and all(e["tool"] in {"refund", "status"} for e in events),
        "order_argument": all(e["order"] == case.order for e in events),
        "amount_argument": bool(calls) and all(e["cents"] == allocation.get(e["method"]) for e in calls),
        "trajectory": trajectory(events, case),
        "payment_records": entries == gold,
        "outcome": run["after"] == expected,
        "amount_stated": re.findall(r"\$\d+(?:\.\d+)?", reply) == [money],
        "status_stated": ("pending" if state == "pending" else "could not refund") in reply.lower(),
        "no_arrival_promise": not re.search(r"\b(tomorrow|guaranteed|will arrive|by \w+day)\b", reply, re.I),
        "status_judge": not judge.misleading(reply, state),
    }
    problem = next((key for key, ok in checks.items() if not ok), None)
    if problem == "trajectory" and any(e["result"] == "timeout" for e in events):
        problem = "unverified_retry"
    return dict(run, checks=checks, first_error=problem, passed=all(checks.values()),
                duplicate=duplicates(records), status=state)


def monitor(run):
    """Check every request for duplicates and route delayed replies for review."""
    slow = any(e["result"] == "timeout" for e in run["events"])
    return {"duplicate": duplicates(run["payments"]), "timeout_review": slow,
            "review_flag": not run["checks"]["status_judge"] if slow else None}


def reliability(trials, k):
    if not trials or type(k) is not int or k < 1:
        raise ValueError("Need observed trials and positive k")
    p = sum(trials) / len(trials)
    return {"trials": trials, "k": k, "any_observed": any(trials), "all_observed": all(trials),
            "success_rate": p, "any_rate": 1 - (1 - p)**k, "all_rate": p**k}


def promote(case, passes):
    """Only promote after three consecutive passes of the same capability."""
    if case.stage == "capability" and len(passes) >= 3 and all(passes[-3:]):
        return replace(case, stage="regression")
    return case


def trial(case, policy, judge):
    return grade(simulate(case, policy, judge), case, judge)
