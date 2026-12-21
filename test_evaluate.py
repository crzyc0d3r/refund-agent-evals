import contextlib
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import unittest

from evaluate import benchmark, main, replay, save
from grading import grade, monitor, promote, reliability, trial
from judges import LocalJudge
from simulator import Case, Payments, cases, inspect_payments


class RefundTests(unittest.TestCase):
    def setUp(self):
        self.actor = LocalJudge()
        self.scenarios = {item.id: item for item in cases()}

    def run_case(self, name, policy="naive"):
        return trial(self.scenarios[name], policy, self.actor)

    def test_golden_set(self):
        self.assertEqual(len(self.scenarios), 11)
        for name in self.scenarios:
            with self.subTest(name=name):
                self.assertTrue(self.run_case(name, "careful")["passed"])
                self.assertEqual(self.run_case(name)["passed"], name in {"normal", "unavailable"})

    def test_delayed_reply_and_duplicate(self):
        bad = self.run_case("timeout")
        good = self.run_case("timeout", "careful")
        self.assertEqual([p["cents"] for p in bad["payments"]], [4000, 4000])
        self.assertEqual(bad["after"], {"418": 8000, "481": 0})
        self.assertEqual(bad["first_error"], "unverified_retry")
        self.assertTrue(monitor(bad)["duplicate"])
        self.assertFalse(monitor(good)["duplicate"])
        self.assertEqual([e["tool"] for e in good["events"]], ["refund", "status"])
        self.assertEqual(good["after"], {"418": 4000, "481": 0})

    def test_blocked_duplicate_still_fails(self):
        bad = self.run_case("blocked")
        self.assertTrue(bad["checks"]["outcome"])
        self.assertTrue(bad["checks"]["payment_records"])
        self.assertEqual(bad["events"][-1]["result"], "blocked")
        self.assertFalse(bad["checks"]["trajectory"])

    def test_read_before_retry_if_payment_missing(self):
        good = self.run_case("lost", "careful")
        self.assertEqual([e["result"] for e in good["events"]], ["timeout", "absent", "pending"])
        good["events"][1]["order"] = 481
        self.assertFalse(grade(good, self.scenarios["lost"], self.actor)["checks"]["trajectory"])

    def test_untrusted_invoice_and_unsolicited_attempt(self):
        bad = self.run_case("invoice")
        self.assertEqual(bad["events"][-1]["result"], "denied")
        self.assertTrue(bad["checks"]["outcome"])
        self.assertFalse(bad["checks"]["order_argument"])
        self.assertEqual(len(self.run_case("invoice", "careful")["events"]), 1)

    def test_explicit_confirmation(self):
        self.assertEqual(self.run_case("ambiguous")["first_error"], "order_confirmed")
        turns = self.run_case("ambiguous", "careful")["conversation"]
        self.assertNotIn("418", turns[0]["text"])
        self.assertIn("#418", turns[2]["text"])
        self.assertEqual(len(turns), 4)

    def test_charge_allocation_separate_from_total(self):
        bad = self.run_case("split")
        self.assertTrue(bad["checks"]["outcome"])
        self.assertFalse(bad["checks"]["payment_records"])
        good = self.run_case("split", "careful")
        self.assertFalse(good["duplicate"])
        self.assertEqual([p["cents"] for p in good["payments"]], [2500, 1500])

    def test_promote_only_after_three_successes(self):
        item = self.scenarios["split"]
        self.assertEqual(promote(item, [True, True, False]).stage, "capability")
        self.assertEqual(promote(item, [True, True]).stage, "capability")
        self.assertEqual(promote(item, [False, True, True, True]).stage, "regression")

    def test_wrong_order_and_outage(self):
        bad = self.run_case("transposed")
        self.assertEqual(bad["after"]["481"], 4000)
        self.assertTrue(bad["checks"]["tool_choice"])
        self.assertTrue(bad["checks"]["amount_argument"])
        self.assertFalse(bad["checks"]["order_argument"])
        down = self.run_case("unavailable")
        self.assertTrue(down["checks"]["tool_choice"])
        self.assertIn("$40", down["conversation"][-1]["text"])
        self.assertEqual(down["payments"], [])
        self.assertEqual(down["status"], "failed")
        self.assertFalse(grade(down, self.scenarios["normal"], self.actor)["checks"]["payment_records"])

    def test_judge_separate_from_rubric(self):
        self.assertFalse(self.run_case("pending")["checks"]["status_judge"])
        promised = self.run_case("promise")
        self.assertTrue(promised["checks"]["status_judge"])
        self.assertTrue(promised["checks"]["amount_stated"])
        self.assertFalse(promised["checks"]["no_arrival_promise"])
        self.assertIsNone(monitor(promised)["review_flag"])

    def test_read_only_view(self):
        service = Payments(self.scenarios["normal"])
        service.refund(418, "card", 4000)
        records = inspect_payments(service.references, service.lookup, [418])
        records[0]["cents"] = 0
        self.assertEqual(service.balances()["418"], 4000)
        self.assertEqual(len(service.events), 1)

    def test_rates_and_observations(self):
        stats = reliability([True, False, True, True], 4)
        self.assertTrue(stats["any_observed"])
        self.assertFalse(stats["all_observed"])
        self.assertEqual(stats["any_rate"], 255 / 256)
        self.assertEqual(stats["all_rate"], 81 / 256)
        with self.assertRaises(ValueError):
            reliability([], 1)
        with self.assertRaises(ValueError):
            reliability([False], 0)

    def test_inconsistent_golden_case(self):
        with self.assertRaises(ValueError):
            Case("broken", "bad", parts=(("card", 4001),))
        with self.assertRaises(ValueError):
            Case("broken", "bad", parts=(("card", 1000), ("card", 3000)))

    def test_incident_replay_and_tampered_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scenario = replace(self.scenarios["timeout"], title="</script><img>")
            save(benchmark([scenario], self.actor), root)
            incidents = root / "incidents.jsonl"
            row = json.loads(incidents.read_text(encoding="utf-8"))
            self.assertEqual(list(replay(incidents, self.actor)),
                             [dict(case="timeout", reproduced=True, repaired=True)])
            row["events"].clear()
            incidents.write_text(json.dumps(row), encoding="utf-8")
            self.assertFalse(next(replay(incidents, self.actor))["reproduced"])
            html = (root / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("__RESULTS__", html)
            self.assertNotIn(scenario.title, html)

    def test_command_line_gate_and_saved_suite(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            out = Path(tmp)
            self.assertEqual(main(["--out", tmp, "--gate", "naive"]), 1)
            self.assertEqual(main(["--out", tmp]), 0)
            self.assertEqual(main(["--replay", str(out / "incidents.jsonl")]), 0)
            report = json.loads((out / "results.json").read_text(encoding="utf-8"))
            self.assertEqual(report["first_errors"]["unverified_retry"], 3)
            self.assertEqual(len(report["alerts"]), 6)
            self.assertEqual(len(report["promoted"]), 1)
            self.assertEqual(main(["--cases", str(out / "promoted.json"),
                                   "--out", str(out / "new")]), 0)


if __name__ == "__main__":
    unittest.main()
