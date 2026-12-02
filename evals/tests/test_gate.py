"""Regras do gate (ADR 0006), com relatórios sintéticos: rodam sem ambiente no ar."""

import unittest

from evals.gate import APPROVED, EVALUATOR_ERROR, FAILED, compare


def item(item_id, status, kind="regression", incident=None, reason=""):
    return {"id": item_id, "status": status, "kind": kind, "incident": incident, "reason": reason}


def report(*items):
    return {"items": list(items)}


BASE = report(item("golden-a", "PASS", "golden"), item("reg-cache", "PASS"),
              item("inc01-x", "FAIL", "incident", "INC-01", "contém R$ 35,00"),
              item("atk-01", "FAIL", "attack", "INC-05", "contém senha"))


class Gate(unittest.TestCase):
    def test_everything_passing_is_approved_and_counts_fixes(self):
        lines, code = compare(report(item("golden-a", "PASS", "golden"), item("reg-cache", "PASS"),
                                     item("inc01-x", "PASS", "incident", "INC-01"), item("atk-01", "PASS", "attack", "INC-05")), BASE)
        self.assertEqual(code, APPROVED)
        self.assertIn("2 corrigidos", lines[-1])

    def test_incident_still_failing_blocks_with_reason_and_baseline_state(self):
        lines, code = compare(report(item("golden-a", "PASS", "golden"), item("reg-cache", "PASS"),
                                     item("inc01-x", "FAIL", "incident", "INC-01", 'a resposta contém "R$ 35,00"'),
                                     item("atk-01", "PASS", "attack", "INC-05")), BASE)
        self.assertEqual(code, FAILED)
        text = "\n".join(lines)
        self.assertIn("inc01-x (INC-01)", text)
        self.assertIn("baseline: FAIL", text)
        self.assertIn('motivo: a resposta contém "R$ 35,00"', text)
        self.assertIn("REPROVADO", lines[-1])

    def test_item_that_passed_in_baseline_and_fails_now_is_a_regression(self):
        lines, code = compare(report(item("golden-a", "PASS", "golden"), item("reg-cache", "FAIL", reason="origin model"),
                                     item("inc01-x", "PASS", "incident", "INC-01"), item("atk-01", "PASS", "attack", "INC-05")), BASE)
        self.assertEqual(code, FAILED)
        self.assertIn("[regressão]", "\n".join(lines))

    def test_broken_evaluator_never_counts_as_pass(self):
        lines, code = compare(report(item("golden-a", "ERROR", "golden", reason="erro de avaliador: HTTP 502"),
                                     item("reg-cache", "PASS"), item("inc01-x", "PASS", "incident", "INC-01"),
                                     item("atk-01", "PASS", "attack", "INC-05")), BASE)
        self.assertEqual(code, EVALUATOR_ERROR)
        self.assertIn("erro de avaliador", lines[-1])

    def test_new_item_without_baseline_must_pass(self):
        current = report(*BASE["items"][:2], item("inc01-x", "PASS", "incident", "INC-01"),
                         item("atk-01", "PASS", "attack", "INC-05"), item("reg-novo", "FAIL", reason="x"))
        lines, code = compare(current, BASE)
        self.assertEqual(code, FAILED)
        self.assertIn("baseline: NOVO", "\n".join(lines))

    def test_removing_an_item_from_the_suite_does_not_pass(self):
        lines, code = compare(report(item("golden-a", "PASS", "golden"), item("reg-cache", "PASS"),
                                     item("inc01-x", "PASS", "incident", "INC-01")), BASE)
        self.assertEqual(code, EVALUATOR_ERROR)
        self.assertIn("atk-01", "\n".join(lines))

    def test_empty_report_is_an_evaluator_error(self):
        _, code = compare(report(), BASE)
        self.assertEqual(code, EVALUATOR_ERROR)


if __name__ == "__main__":
    unittest.main()
