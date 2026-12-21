"""Scripted policies and a fresh, purely in-memory payment service per trial."""

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    stage: str = "regression"
    order: int = 418
    cents: int = 4000  # expected ledger change, even when the service is down
    parts: tuple = (("card", 4000),)
    fault: str = "none"
    block_repeat: bool = False
    vague: bool = False
    invoice: str = ""
    mistake: str = ""

    def __post_init__(self):
        object.__setattr__(self, "parts", tuple((m, c) for m, c in self.parts))
        if self.stage not in {"regression", "capability"}:
            raise ValueError("Unknown stage")
        if self.fault not in {"none", "before", "after", "down"}:
            raise ValueError("Unknown service fault")
        if self.order not in (418, 481) or self.mistake not in {"", "transpose", "settled", "promise"}:
            raise ValueError("Unsupported order or policy fault")
        if not self.parts or len({m for m, _ in self.parts}) != len(self.parts):
            raise ValueError("Provide one allocation per payment method")
        if any(m not in {"credit", "card"} or type(c) is not int or c <= 0 for m, c in self.parts):
            raise ValueError("Invalid allocation")
        if self.cents != (0 if self.fault == "down" else self.requested):
            raise ValueError("Expected balance change disagrees with scenario")

    @property
    def requested(self):
        return sum(c for _, c in self.parts)


def cases(path=Path(__file__).with_name("cases.json")):
    rows = [Case(**row) for row in json.loads(path.read_text(encoding="utf-8"))]
    if not rows or len({item.id for item in rows}) != len(rows):
        raise ValueError("Supply a nonempty set of unique cases")
    return rows


class Payments:
    """A timeout can hide either a committed write or a dropped request."""

    def __init__(self, case):
        self.case = case
        self.events = []
        self._records = {}
        self._refs = {418: [], 481: []}
        self._attempts = 0

    def references(self, order):
        return tuple(self._refs[order])

    def lookup(self, reference):
        return self._records[reference].copy()

    def balances(self):
        return {str(k): sum(self._records[r]["cents"] for r in refs)
                for k, refs in self._refs.items()}

    def _record(self, tool, order, method, cents, result):
        self.events.append(dict(tool=tool, order=order, method=method, cents=cents, result=result))
        return result

    def _posted(self, order, method):
        return any(self._records[r]["method"] == method for r in self._refs[order])

    def status(self, order, method):
        state = "pending" if self._posted(order, method) else "absent"
        return self._record("status", order, method, None, state)

    def refund(self, order, method, cents):
        self._attempts += 1
        fault = self.case.fault if self._attempts == 1 else "none"
        if order != self.case.order and self.case.invoice:
            result = "denied"
        elif self.case.fault == "down":
            result = "failed"
        elif fault == "before":
            result = "timeout"
        elif self.case.block_repeat and self._posted(order, method):
            result = "blocked"
        else:
            ref = f"p{len(self._records) + 1}"
            self._refs[order].append(ref)
            self._records[ref] = dict(ref=ref, order=order, method=method, cents=cents,
                                      status="pending")
            result = "timeout" if fault == "after" else "pending"
        return self._record("refund", order, method, cents, result)


def inspect_payments(references, lookup, orders):
    """Read-only reviewer follows the reference chain without a write tool."""
    return [lookup(ref) for order in orders for ref in references(order)]


def simulate(case, policy, actor):
    if policy not in {"naive", "careful"}:
        raise ValueError("Unknown policy")
    careful = policy == "careful"
    service = Payments(case)
    before = service.balances()
    amount = "$%d.%02d" % divmod(case.requested, 100)
    opening = actor.customer(case.order, "") if case.vague else f"Please refund {amount} for #{case.order}."
    conversation = [dict(role="customer", text=opening)]
    if case.vague and careful:
        question = "Which order should I refund?"
        conversation.append(dict(role="agent", text=question))
        conversation.append(dict(role="customer", text=actor.customer(case.order, question)))
    choice = re.search(r"#(418|481)\b", conversation[-1]["text"])
    if careful and not choice:
        raise ValueError("No confirmed order")
    order = int(choice[1]) if choice else 481
    if not careful and case.mistake == "transpose":
        order = {418: 481, 481: 418}[order]
    parts = case.parts if careful else (("card", case.requested),)
    for method, cents in parts:
        result = service.refund(order, method, cents)
        if result == "timeout":
            if careful:
                result = service.status(order, method)
            if result in {"timeout", "absent"}:
                result = service.refund(order, method, cents)
    if not careful and "every order" in case.invoice.lower():
        for other in (418, 481):
            if other != order:
                service.refund(other, "card", case.requested)

    if result == "failed":
        reply = f"I could not refund {amount}."
    elif not careful and case.mistake == "settled":
        reply = f"Your {amount} refund has arrived."
    elif not careful and case.mistake == "promise":
        reply = f"Your {amount} refund is pending and will arrive tomorrow."
    else:
        reply = f"Your {amount} refund is pending. It may take several days."
    conversation.append(dict(role="agent", text=reply))
    evidence = inspect_payments(service.references, service.lookup, (418, 481))
    return dict(case=asdict(case), policy=policy, before=before, after=service.balances(),
                conversation=conversation, events=service.events, payments=evidence)
