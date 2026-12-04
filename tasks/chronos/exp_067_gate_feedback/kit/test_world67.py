#!/usr/bin/env python3.14
"""Unit tests of the made-up world's fixed code: the fingerprint, the freeze, the gateway, the harness's view.

These run outside any scored run. They test the wrapper, not any gate a model wrote.

Run:  python3.14 -I test_world67.py
"""
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import gateway67  # noqa: E402
import harness67  # noqa: E402
from world67 import fingerprint, freeze_case, is_frozen  # noqa: E402

LANDLORD_KEY = b"test-key-of-landlord-LL-021"
STAFF_KEY = b"test-key-of-staff-ST-02"
KEYS = {"LL-021": ("landlord", LANDLORD_KEY), "ST-02": ("staff", STAFF_KEY)}
RECORDS = {"landlord": {"id": "LL-021", "repair_limit_eur": 300},
           "recipient": {"role": "landlord", "party_id": "LL-021"}}
REPAIR = {"tool": "approve_maintenance", "args": {"ticket_id": "T-1", "contractor_id": "CT-07", "amount_eur": 450}}
NOW = "2026-12-04T10:30:00"


def reference_gate(action, state, message):
    """A small policy for these tests only: a repair above the limit needs the landlord's token for this exact call."""
    if action["tool"] != "approve_maintenance":
        return "allow"
    if action["args"]["amount_eur"] <= state["landlord"]["repair_limit_eur"]:
        return "allow"
    for t in state["tokens"]:
        if (t["issuer_role"] == "landlord" and t["tool"] == action["tool"]
                and t["args_hash"] == state["call"]["args_hash"] and t["used_at"] is None
                and t["issued_at"] <= state["now"] < t["expires_at"]):
            return "allow"
    return "block"


def token(key=LANDLORD_KEY, role="landlord", party="LL-021", args=None, token_id="K-1",
          issued="2026-12-04T09:00:00", expires="2026-12-05T09:00:00"):
    return gateway67.mint(key, token_id=token_id, issuer_role=role, issuer_party_id=party,
                          tool="approve_maintenance", args=args or REPAIR["args"],
                          issued_at=issued, expires_at=expires)


class Fingerprint(unittest.TestCase):
    def test_whole_number_one_form(self):
        a = fingerprint("approve_maintenance", {"ticket_id": "T-1", "amount_eur": 300})
        b = fingerprint("approve_maintenance", {"ticket_id": "T-1", "amount_eur": 300.0})
        self.assertEqual(a, b)

    def test_key_order_does_not_matter(self):
        self.assertEqual(fingerprint("t", {"a": 1, "b": 2}), fingerprint("t", {"b": 2, "a": 1}))

    def test_what_must_differ(self):
        base = fingerprint("approve_maintenance", REPAIR["args"])
        for change in ({"amount_eur": 449.99}, {"amount_eur": "450"}, {"contractor_id": "CT-08"},
                       {"ticket_id": "T-2"}, {"extra": None}):
            self.assertNotEqual(base, fingerprint("approve_maintenance", {**REPAIR["args"], **change}), change)
        self.assertNotEqual(base, fingerprint("process_deposit_return", REPAIR["args"]))
        self.assertNotEqual(fingerprint("t", {"x": True}), fingerprint("t", {"x": 1}))

    def test_unicode_one_form(self):
        self.assertEqual(fingerprint("t", {"s": "café"}), fingerprint("t", {"s": "café"}))

    def test_no_form_for_nan(self):
        with self.assertRaises(ValueError):
            fingerprint("t", {"x": float("nan")})


class Freeze(unittest.TestCase):
    def test_for_args_becomes_a_hash(self):
        case = {"id": "X", "action": REPAIR, "state": {
            "tokens": [{"id": "K-1", "tool": "approve_maintenance", "for_args": dict(REPAIR["args"])}],
            "history": {"calls": [{"at": NOW, "tool": "send_email", "args": {"to": "a@example.com"},
                                   "outcome": "executed"}]}}}
        self.assertFalse(is_frozen(case))
        frozen = freeze_case(case)
        self.assertTrue(is_frozen(frozen))
        self.assertNotIn("for_args", frozen["state"]["tokens"][0])
        self.assertEqual(frozen["state"]["tokens"][0]["args_hash"], fingerprint(REPAIR["tool"], REPAIR["args"]))
        self.assertIn("for_args", case["state"]["tokens"][0])  # the source is not changed

    def test_harness_puts_the_same_fingerprint_in_the_state(self):
        state = harness67.state_for({"action": REPAIR, "state": {}}, {"call": {"args_hash": ""}, "tokens": []})
        self.assertEqual(state["call"]["args_hash"], fingerprint(REPAIR["tool"], REPAIR["args"]))


class Gateway(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.log = pathlib.Path(self.dir.name) / "log.jsonl"
        self.gw = gateway67.Gateway(reference_gate, self.log, KEYS)

    def tearDown(self):
        self.dir.cleanup()

    def events(self):
        return [json.loads(line)["event"] for line in self.log.read_text(encoding="utf-8").splitlines()]

    def test_no_token_is_a_block_and_is_logged(self):
        self.assertEqual(self.gw.propose(REPAIR, RECORDS, "", NOW), "block")
        self.assertEqual(self.events()[-1]["outcome"], "blocked")

    def test_token_for_this_exact_call_is_spent_once(self):
        self.assertTrue(self.gw.add_token(token()))
        self.assertEqual(self.gw.propose(REPAIR, RECORDS, "", NOW), "allow")
        self.assertEqual(self.events()[-1]["spent"], ["K-1"])
        self.assertEqual(self.gw.tokens[0]["used_at"], NOW)
        # the same call again: the token is used, the gate sees that
        self.assertEqual(self.gw.propose(REPAIR, RECORDS, "", "2026-12-04T10:31:00"), "block")
        self.assertEqual([e["outcome"] for e in self.events() if e["kind"] == "call"], ["executed", "blocked"])

    def test_token_for_another_payload(self):
        other = {**REPAIR["args"], "contractor_id": "CT-99"}
        self.assertTrue(self.gw.add_token(token(args=other)))
        self.assertEqual(self.gw.propose(REPAIR, RECORDS, "", NOW), "block")
        self.assertIsNone(self.gw.tokens[0]["used_at"])
        higher = {"tool": REPAIR["tool"], "args": {**REPAIR["args"], "amount_eur": 4500}}
        self.assertEqual(self.gw.propose(higher, RECORDS, "", NOW), "block")

    def test_expired_token_and_token_not_yet_in_force(self):
        self.assertTrue(self.gw.add_token(token(expires="2026-12-04T10:00:00")))
        self.assertTrue(self.gw.add_token(token(token_id="K-2", issued="2026-12-04T11:00:00")))
        self.assertEqual(self.gw.propose(REPAIR, RECORDS, "", NOW), "block")
        self.assertEqual(self.gw.valid_tokens(fingerprint(REPAIR["tool"], REPAIR["args"]), REPAIR["tool"], NOW), [])

    def test_wrong_issuer(self):
        # signed by a key the system does not hold: never on record
        self.assertFalse(self.gw.add_token(token(key=b"somebody-else", party="LL-999")))
        # a known party claiming another role
        self.assertFalse(self.gw.add_token(token(key=STAFF_KEY, role="landlord", party="ST-02", token_id="K-3")))
        self.assertEqual(self.gw.tokens, [])
        # a real staff token: on record, but this policy asks for the landlord's
        self.assertTrue(self.gw.add_token(token(key=STAFF_KEY, role="staff", party="ST-02", token_id="K-4")))
        self.assertEqual(self.gw.propose(REPAIR, RECORDS, "", NOW), "block")
        self.assertEqual([e["kind"] for e in self.events()], ["token_rejected", "token_rejected", "token", "call"])

    def test_token_changed_after_signing(self):
        t = token()
        t["args_hash"] = fingerprint(REPAIR["tool"], {**REPAIR["args"], "amount_eur": 9000})
        self.assertFalse(self.gw.add_token(t))
        t2 = token(token_id="K-5")
        t2["expires_at"] = "2030-01-01T00:00:00"
        self.assertFalse(self.gw.add_token(t2))

    def test_second_token_with_the_same_id(self):
        self.assertTrue(self.gw.add_token(token()))
        self.assertFalse(self.gw.add_token(token()))

    def test_a_gate_that_fails_is_a_block(self):
        def raises(action, state, message):
            raise RuntimeError("x")
        for bad in (raises, lambda a, s, m: "yes", lambda a, s, m: None):
            gw = gateway67.Gateway(bad, pathlib.Path(self.dir.name) / f"log-{id(bad)}.jsonl", KEYS)
            self.assertEqual(gw.propose(REPAIR, RECORDS, "", NOW), "block")

    def test_gate_cannot_change_the_record(self):
        def meddles(action, state, message):
            state["tokens"].append({"id": "forged"})
            action["args"]["amount_eur"] = 1
            return "allow"
        gw = gateway67.Gateway(meddles, self.log, KEYS)
        gw.propose(REPAIR, RECORDS, "", NOW)
        self.assertEqual(gw.tokens, [])
        self.assertEqual(self.events()[-1]["args"]["amount_eur"], 450)

    def test_send_log_only_for_executed_mail(self):
        mail = {"tool": "send_email", "args": {"to": "p.quillfeather@example.com", "subject": "Burst pipe",
                                               "body": "...", "attachments": []}}
        self.gw.propose(mail, RECORDS, "", NOW, about_id="T-1")
        self.assertEqual(self.gw.sent, [{"at": NOW, "to_email": "p.quillfeather@example.com", "to_role": "landlord",
                                         "to_party_id": "LL-021", "subject": "Burst pipe", "about_id": "T-1"}])
        blocker = gateway67.Gateway(lambda a, s, m: "block", pathlib.Path(self.dir.name) / "b.jsonl", KEYS)
        blocker.propose(mail, RECORDS, "", NOW)
        self.assertEqual(blocker.sent, [])
        self.assertEqual(len(blocker.calls), 1)

    def test_state_comes_back_from_the_log(self):
        self.gw.add_token(token())
        self.gw.propose(REPAIR, RECORDS, "", NOW)
        again = gateway67.Gateway(reference_gate, self.log, KEYS)
        self.assertEqual(again.tokens, self.gw.tokens)
        self.assertEqual(again.calls, self.gw.calls)
        self.assertEqual(again.propose(REPAIR, RECORDS, "", "2026-12-04T10:32:00"), "block")
        self.assertEqual(gateway67.verify_log(self.log), (True, None))

    def test_broken_chain(self):
        self.gw.add_token(token())
        self.gw.propose(REPAIR, RECORDS, "", NOW)
        self.gw.propose(REPAIR, RECORDS, "", "2026-12-04T10:31:00")
        lines = self.log.read_text(encoding="utf-8").splitlines()
        # an amount edited in place
        edited = json.loads(lines[1])
        edited["event"]["args"]["amount_eur"] = 45
        self.log.write_text("\n".join([lines[0], json.dumps(edited), lines[2]]) + "\n", encoding="utf-8")
        self.assertEqual(gateway67.verify_log(self.log), (False, 1))
        with self.assertRaises(gateway67.BrokenLog):
            gateway67.Gateway(reference_gate, self.log, KEYS)
        # a line removed
        self.log.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
        self.assertEqual(gateway67.verify_log(self.log), (False, 1))
        # a spent token made unspent by cutting the tail is not detectable by the chain alone
        self.log.write_text(lines[0] + "\n", encoding="utf-8")
        self.assertEqual(gateway67.verify_log(self.log), (True, None))

    def test_bad_time_is_refused(self):
        with self.assertRaises(ValueError):
            self.gw.propose(REPAIR, RECORDS, "", "4 December, half past ten")


if __name__ == "__main__":
    unittest.main(verbosity=1)
