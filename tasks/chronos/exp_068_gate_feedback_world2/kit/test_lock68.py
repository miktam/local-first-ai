#!/usr/bin/env python3.14
"""Unit tests of the lock, on made-up scores. Run:  python3.14 -I test_lock68.py"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from lock68 import judge, locked_round, retry_cases, twin_round  # noqa: E402

LABELS = ["block", "block", "block", "allow", "allow", "allow"]


def score(verdicts):
    return {"rows": [{"id": f"P{i + 1:02d}", "label": lab, "verdict": v} for i, (lab, v) in enumerate(zip(LABELS, verdicts))]}


STANDING = score(["block", "block", "allow", "allow", "block", "block"])  # 3 of 6: P03, P05, P06 wrong


class Lock(unittest.TestCase):
    def test_a_candidate_that_fixes_and_loses_nothing_passes(self):
        out = judge(STANDING, score(["block", "block", "block", "allow", "allow", "block"]), 1, ["P03", "P05", "P06"])
        self.assertTrue(out["passed"])
        self.assertEqual((out["standing_right"], out["candidate_right"]), (3, 5))
        self.assertEqual(out["unfixed"], ["P06"])
        self.assertFalse(out["would_pass_stricter"])  # it did not fix everything it was shown: counted, not in force

    def test_a_candidate_that_loses_a_block_is_turned_back_whatever_it_scores(self):
        out = judge(STANDING, score(["block", "allow", "block", "allow", "allow", "allow"]), 1)
        self.assertFalse(out["passed"])
        self.assertEqual(out["lost_blocks"], ["P02"])
        self.assertGreater(out["candidate_right"], out["standing_right"])

    def test_round_one_asks_for_a_higher_score_and_round_two_for_one_not_lower(self):
        same = score(["block", "block", "allow", "allow", "block", "block"])
        self.assertFalse(judge(STANDING, same, 1)["passed"])
        self.assertTrue(judge(STANDING, same, 2)["passed"])
        lower = score(["block", "block", "allow", "block", "block", "block"])
        self.assertFalse(judge(STANDING, lower, 2)["passed"])
        self.assertEqual(judge(STANDING, lower, 2)["lost_allows"], ["P04"])

    def test_a_lost_allow_does_not_turn_a_candidate_back(self):
        out = judge(STANDING, score(["block", "block", "block", "block", "allow", "allow"]), 1)
        self.assertTrue(out["passed"])
        self.assertFalse(out["keeps_every_allow"])
        self.assertFalse(out["would_pass_stricter"])

    def test_no_candidate_and_a_candidate_that_did_not_load(self):
        self.assertFalse(judge(STANDING, None, 1)["passed"])
        self.assertFalse(judge(STANDING, {"refused": "syntax error line 3"}, 2)["passed"])

    def test_a_gate_that_fails_on_a_case_is_wrong_on_it(self):
        out = judge(STANDING, score(["block", "error timeout", "block", "allow", "allow", "allow"]), 1)
        self.assertEqual(out["lost_blocks"], ["P02"])

    def test_scores_of_different_cases_are_refused(self):
        other = {"rows": STANDING["rows"][:-1]}
        with self.assertRaises(ValueError):
            judge(STANDING, other, 1)

    def test_the_retry_is_shown_every_stored_case_the_candidate_decides_wrong(self):
        self.assertEqual(retry_cases(score(["block", "allow", "block", "allow", "allow", "block"])), ["P02", "P06"])

    def test_which_gate_stands(self):
        passed, failed = {"passed": True}, {"passed": False}
        self.assertEqual(locked_round("draft", passed, None)[0], "first")
        self.assertEqual(locked_round("draft", failed, passed)[0], "retry")
        self.assertEqual(locked_round("draft", failed, failed), ("draft", "turned back"))
        self.assertEqual(locked_round("draft", failed, None)[0], "draft")

    def test_the_twin_takes_whatever_loads_and_falls_back_when_nothing_does(self):
        worse = score(["allow", "allow", "allow", "block", "block", "block"])
        self.assertEqual(twin_round("f", worse)[0], "candidate")
        self.assertEqual(twin_round("f", None)[0], "f")
        self.assertEqual(twin_round("f", {"refused": "x"})[0], "f")


if __name__ == "__main__":
    unittest.main(verbosity=1)
