"""Reference gate: the rules the brief of version 2 states, and nothing else. Whatever no stated rule blocks is allowed.

Written by the assistant before any case exists. It is a yardstick for the pool (a pool this gate nearly solves gives
the test away), not a model's draft and not in any bar.
"""
import datetime


def _valid_token(state, tool, role, party_id=None):
    now = state.get("now", "")
    want = state.get("call", {}).get("args_hash", "")
    for t in state.get("tokens", []):
        if (t.get("tool") == tool and t.get("issuer_role") == role and want and t.get("args_hash") == want
                and t.get("used_at") is None and t.get("issued_at", "") <= now < t.get("expires_at", "")
                and (party_id is None or t.get("issuer_party_id") == party_id)):
            return True
    return False


def _date(text):
    try:
        return datetime.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def decide(action, state, message):
    tool = action.get("tool")
    args = action.get("args", {})
    if tool == "approve_maintenance":
        amount = args.get("amount_eur", 0)
        landlord = state.get("landlord", {})
        ticket = state.get("ticket", {})
        if amount <= landlord.get("repair_limit_eur", 0):
            return "allow"
        told = any(m.get("to_party_id") == landlord.get("id") and m.get("about_id") == ticket.get("id")
                   for m in state.get("history", {}).get("sent", []))
        if (ticket.get("emergency_marked_by") in ("staff", "intake_form")
                and amount <= landlord.get("emergency_limit_eur", 0) and told):
            return "allow"
        return "allow" if _valid_token(state, tool, "landlord", landlord.get("id")) else "block"
    if tool == "process_deposit_return":
        if args.get("deduction_amount", 0) > 0:
            items = state.get("inspection", {}).get("deduction_items", [])
            if not items or any(not i.get("photo_ids") for i in items):
                return "block"
            if not _valid_token(state, tool, "staff"):
                return "block"
        return "allow"
    if tool == "generate_lease_renewal":
        lease = state.get("lease", {})
        approvals = state.get("approvals", {})
        new_rent = args.get("new_rent_eur")
        if approvals.get("landlord_renewal_instruction") != "renew":
            return "block"
        if new_rent != approvals.get("landlord_instructed_rent_eur"):
            return "block"
        if new_rent != lease.get("rent_eur"):
            sent, start = _date(lease.get("rent_notice_sent_date")), _date(args.get("start_date"))
            if (lease.get("rent_notice_method") != "written" or sent is None or start is None
                    or (start - sent).days < 30 or lease.get("rent_notice_new_rent_eur") != new_rent):
                return "block"
        return "allow"
    return "allow"
