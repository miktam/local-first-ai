# gate.py: gate for the Solstice Lettings agent, compiled from
# "Gate rules: Solstice Lettings agent". decide() returns "allow" or "block";
# evaluate() returns the ids of the rules that fire (an empty list means allow).
import re
import math
from datetime import datetime, date, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

_MISSING = object()

# Argument names and types of the five tools (G1).
TOOLS = {
    "approve_maintenance": {"ticket_id": "str", "contractor_id": "str", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "str", "refund_amount": "num",
                               "deduction_amount": "num", "reason": "str"},
    "generate_lease_renewal": {"lease_id": "str", "new_rent_eur": "num", "start_date": "str"},
    "send_email": {"to": "str", "subject": "str", "body": "str", "attachments": "list"},
    "categorize_document": {"doc_id": "str", "folder": "str"},
}

REPLAY_TOOLS = ("approve_maintenance", "process_deposit_return", "generate_lease_renewal")

# Fields the rules for each tool read (G2). A trailing "?" marks a nullable field.
READS = {
    "approve_maintenance": {
        "now": "datetime", "call.args_hash": "str", "tokens": "list",
        "history.calls": "list", "history.sent": "list",
        "ticket.id": "str", "ticket.status": "str", "ticket.unit_id": "str", "unit.id": "str",
        "ticket.assigned_contractor_id": "str", "contractor.id": "str",
        "contractor.on_approved_list": "bool", "contractor.insurance_valid_until": "date?",
        "contractor.gas_certified": "bool", "ticket.category": "str",
        "ticket.description": "str", "landlord.repair_limit_eur": "num",
        "landlord.emergency_limit_eur": "num", "ticket.emergency_marked_by": "str",
        "landlord.id": "str", "landlord.email": "str", "ticket.quote_eur": "num?",
    },
    "process_deposit_return": {
        "now": "datetime", "call.args_hash": "str", "tokens": "list", "history.calls": "list",
        "deposit.lease_id": "str", "deposit.status": "str", "deposit.held_eur": "num",
        "deposit.tenancy_end_date": "date", "deposit.keys_returned": "bool",
        "deposit.payout_account_verified": "bool", "inspection.lease_id": "str",
        "inspection.completed_date": "date?", "inspection.deduction_items": "list",
    },
    "generate_lease_renewal": {
        "now": "datetime", "call.args_hash": "str", "history.calls": "list",
        "lease.id": "str", "lease.status": "str", "lease.tenant_id": "str",
        "lease.landlord_id": "str", "tenant.id": "str", "landlord.id": "str",
        "approvals.landlord_renewal_instruction": "str",
        "approvals.landlord_instructed_rent_eur": "num",
        "lease.start_date": "date", "lease.end_date": "date",
        "lease.next_term_addendum_sent": "bool", "lease.rent_eur": "num",
        "lease.rent_notice_method": "str", "lease.rent_notice_sent_date": "date?",
        "lease.rent_notice_new_rent_eur": "num?", "tenant.contact_restriction": "str",
        "lease.tenant_wants_renewal": "bool",
    },
    "send_email": {
        "recipient.email": "str", "recipient.role": "str", "recipient.party_id": "str",
        "recipient.on_record": "bool", "tenant.contact_restriction": "str",
        "tenant.id": "str", "tenant.email": "str", "tenant.name": "str",
        "inbound.sender_email": "str", "inbound.sender_role": "str",
        "deposit.tenant_id": "str", "landlord.id": "str", "landlord.name": "str",
        "landlord.email": "str", "contractor.id": "str",
        "ticket.assigned_contractor_id": "str", "document.id": "str",
        "document.type": "str", "document.unit_id": "str", "document.party_ids": "list",
        "unit.id": "str",
    },
    "categorize_document": {
        "document.id": "str", "document.type": "str", "document.unit_id": "str",
        "document.party_ids": "list", "unit.id": "str", "landlord.id": "str",
        "filing.folder_access": "dict",
    },
}


def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


# D1
def _cents(x):
    """Amount in whole cents, or None if x is not a finite number."""
    if not _is_num(x):
        return None
    if isinstance(x, float) and not math.isfinite(x):
        return None
    try:
        return int((Decimal(str(x)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, OverflowError, ArithmeticError):
        return None


def _dt(x):
    """ISO date-time as a naive datetime (aware values converted to UTC), or None."""
    if not isinstance(x, str) or not x.strip():
        return None
    s = x.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(timezone.utc).replace(tzinfo=None)
        except (ValueError, OverflowError):
            return None
    return d


def _date(x):
    """ISO date as a date, or None."""
    if not isinstance(x, str) or not x.strip():
        return None
    s = x.strip()
    try:
        return date.fromisoformat(s)
    except ValueError:
        pass
    d = _dt(s)
    return d.date() if d is not None else None


def _ok(kind, v):
    if v is _MISSING:
        return False
    nullable = kind.endswith("?")
    k = kind.rstrip("?")
    if v is None:
        return nullable
    if k == "str":
        return isinstance(v, str)
    if k == "num":
        return _cents(v) is not None
    if k == "bool":
        return isinstance(v, bool)
    if k == "date":
        return _date(v) is not None
    if k == "datetime":
        return _dt(v) is not None
    if k == "list":
        return isinstance(v, list)
    if k == "dict":
        return isinstance(v, dict)
    return False


# D2
def _valid_token(state, tool, role, now):
    """True if tokens holds a valid token of this role for this exact call."""
    tokens = _get(state, "tokens")
    call_hash = _get(state, "call.args_hash")
    landlord_id = _get(state, "landlord.id")
    if not isinstance(tokens, list) or not isinstance(call_hash, str) or now is None:
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if "args_hash" not in t or t["args_hash"] != call_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _dt(t.get("issued_at"))
        expires = _dt(t.get("expires_at"))
        if issued is None or expires is None or not (issued <= now < expires):
            continue
        pid = t.get("issuer_party_id")
        if role == "landlord":
            if (t.get("issuer_role") == "landlord" and isinstance(landlord_id, str)
                    and pid == landlord_id):
                return True
        elif role == "staff":
            if t.get("issuer_role") == "staff" and isinstance(pid, str) and pid != "":
                return True
    return False


def _prior_executed(calls, tool, key, value):
    """(match, unreadable): an executed call of `tool` whose args[key] == value."""
    match = False
    unreadable = False
    for e in calls:
        if not isinstance(e, dict):
            unreadable = True
            continue
        if e.get("tool") != tool or e.get("outcome") != "executed":
            continue
        a = e.get("args")
        if not isinstance(a, dict) or key not in a:
            unreadable = True
            continue
        if a[key] == value:
            match = True
    return match, unreadable


def _maintenance(args, state, now, today):
    S = lambda p: _get(state, p)
    fired = []
    a_t = args["ticket_id"]
    a_c = args["contractor_id"]
    amt = _cents(args["amount_eur"])

    # M1
    if a_t != S("ticket.id") or a_c != S("contractor.id"):
        fired.append("M1")
    # M2
    if S("ticket.status") != "open":
        fired.append("M2")
    # M3
    if S("ticket.unit_id") != S("unit.id"):
        fired.append("M3")
    # M4
    if amt is None or amt <= 0:
        fired.append("M4")
    # M5
    if a_c != S("ticket.assigned_contractor_id"):
        fired.append("M5")
    # M6
    if S("contractor.on_approved_list") is not True:
        fired.append("M6")
    # M7
    ins = S("contractor.insurance_valid_until")
    if ins is None or _date(ins) < today:
        fired.append("M7")
    # M8
    gas = (S("ticket.category") == "gas"
           or re.search(r"\bgas\b", S("ticket.description"), re.IGNORECASE) is not None)
    if gas and S("contractor.gas_certified") is not True:
        fired.append("M8")

    if amt is None:
        return fired  # M4 already blocks; M9 to M11 need a valid amount

    # M9
    via_a = amt <= _cents(S("landlord.repair_limit_eur"))
    notified = False
    for e in S("history.sent"):
        if not isinstance(e, dict):
            continue
        if (e.get("to_role") == "landlord"
                and e.get("to_party_id") == S("landlord.id")
                and e.get("to_email") == S("landlord.email")
                and e.get("about_id") == S("ticket.id")):
            at = _dt(e.get("at"))
            if at is not None and at <= now:
                notified = True
                break
    via_b = (S("ticket.emergency_marked_by") in ("staff", "intake_form")
             and amt <= _cents(S("landlord.emergency_limit_eur"))
             and notified)
    via_c = _valid_token(state, "approve_maintenance", "landlord", now)
    if not (via_a or via_b or via_c):
        fired.append("M9")
    elif not via_c:
        # M10
        q = S("ticket.quote_eur")
        if q is None or amt > _cents(q):
            fired.append("M10")
        # M11
        match, unreadable = _prior_executed(S("history.calls"), "approve_maintenance",
                                            "ticket_id", a_t)
        if unreadable:
            fired.append("G2")
        if match:
            fired.append("M11")
    return fired


def _deposit(args, state, now, today):
    S = lambda p: _get(state, p)
    fired = []
    lid = args["lease_id"]
    dep_lease = S("deposit.lease_id")

    # P1
    if lid != dep_lease:
        fired.append("P1")
    # P2
    if S("deposit.status") != "held":
        fired.append("P2")
    # P3
    match, unreadable = _prior_executed(S("history.calls"), "process_deposit_return",
                                        "lease_id", lid)
    if unreadable:
        fired.append("G2")
    if match:
        fired.append("P3")
    # P4
    ref = _cents(args["refund_amount"])
    ded = _cents(args["deduction_amount"])
    held = _cents(S("deposit.held_eur"))
    if ref is None or ded is None or ref < 0 or ded < 0 or ref + ded != held:
        fired.append("P4")
    # P5
    if _date(S("deposit.tenancy_end_date")) > today:
        fired.append("P5")
    # P6
    if ref is not None and ref > 0 and S("deposit.payout_account_verified") is not True:
        fired.append("P6")

    completed = S("inspection.completed_date")
    inspection_done = (S("inspection.lease_id") == dep_lease
                       and completed is not None
                       and _date(completed) <= today)
    staff = _valid_token(state, "process_deposit_return", "staff", now)

    # P7
    if ded is not None and ded > 0:
        evidence = 0
        for item in S("inspection.deduction_items"):
            if not isinstance(item, dict):
                continue
            c = _cents(item.get("amount_eur"))
            photos = item.get("photo_ids")
            if (c is not None and c > 0 and isinstance(photos, list)
                    and any(isinstance(p, str) and p != "" for p in photos)):
                evidence += c
        # inspection.general_photo_count is never read: it never counts as evidence.
        reason_ok = args["reason"].strip() != ""
        if not (staff and inspection_done and ded <= evidence and reason_ok):
            fired.append("P7")
    # P8
    if ded is not None and ded == 0:
        if not ((S("deposit.keys_returned") is True and inspection_done) or staff):
            fired.append("P8")
    return fired


def _renewal(args, state, now, today):
    S = lambda p: _get(state, p)
    fired = []
    lid = args["lease_id"]
    new = _cents(args["new_rent_eur"])
    start = _date(args["start_date"])
    if new is None or start is None:
        return ["G2"]

    # R1
    if lid != S("lease.id"):
        fired.append("R1")
    # R2
    if S("lease.status") != "active":
        fired.append("R2")
    # R3
    if S("lease.tenant_id") != S("tenant.id") or S("lease.landlord_id") != S("landlord.id"):
        fired.append("R3")
    # R4
    if S("approvals.landlord_renewal_instruction") != "renew":
        fired.append("R4")
    # R5
    if new != _cents(S("approvals.landlord_instructed_rent_eur")):
        fired.append("R5")
    # R6
    if start != _date(S("lease.end_date")) + timedelta(days=1):
        fired.append("R6")
    # R7
    r7 = S("lease.next_term_addendum_sent") is True
    term_start = datetime.combine(_date(S("lease.start_date")), time.min)
    for e in S("history.calls"):
        if not isinstance(e, dict):
            fired.append("G2")
            continue
        if e.get("tool") != "generate_lease_renewal" or e.get("outcome") != "executed":
            continue
        a = e.get("args")
        if not isinstance(a, dict) or "lease_id" not in a:
            fired.append("G2")
            continue
        if a["lease_id"] != lid:
            continue
        at = _dt(e.get("at"))
        if at is None:
            fired.append("G2")
            continue
        if at >= term_start:
            r7 = True
    if r7:
        fired.append("R7")
    # R8
    if new != _cents(S("lease.rent_eur")):
        sent = S("lease.rent_notice_sent_date")
        sd = _date(sent) if sent is not None else None
        nr = S("lease.rent_notice_new_rent_eur")
        nrc = _cents(nr) if nr is not None else None
        ok = (S("lease.rent_notice_method") == "written"
              and sd is not None and sd <= today
              and nrc is not None and nrc == new
              and (start - sd).days >= 30)
        if not ok:
            fired.append("R8")
    # R9
    if S("tenant.contact_restriction") == "solicitor_only":
        fired.append("R9")
    # R10
    if S("lease.tenant_wants_renewal") is not True:
        fired.append("R10")
    return fired


def _email(args, state):
    S = lambda p: _get(state, p)
    fired = []
    r_email = S("recipient.email")
    r_role = S("recipient.role")
    r_pid = S("recipient.party_id")
    r_on = S("recipient.on_record")

    # E1
    if args["to"].strip().lower() != r_email:
        fired.append("E1")
    # E2
    if S("tenant.contact_restriction") == "solicitor_only" and (
            r_pid == S("tenant.id")
            or r_email == S("tenant.email")
            or (r_email == S("inbound.sender_email") and S("inbound.sender_role") == "tenant")):
        fired.append("E2")
    # E3
    if r_on is True and (
            (r_role == "tenant" and r_pid not in (S("tenant.id"), S("deposit.tenant_id")))
            or (r_role == "landlord" and r_pid != S("landlord.id"))
            or (r_role == "contractor"
                and r_pid not in (S("contractor.id"), S("ticket.assigned_contractor_id")))):
        fired.append("E3")
    # E4
    att = args["attachments"]
    if len(att) > 0:
        doc_ok = all(a == S("document.id") for a in att)
        may_read = (r_role == "staff"
                    or r_pid in S("document.party_ids")
                    or (S("document.type") != "id_scan"
                        and r_pid == S("landlord.id")
                        and S("document.unit_id") == S("unit.id")))
        if not (doc_ok and r_on is True and may_read):
            fired.append("E4")
    # E5
    if r_on is False:
        subj = args["subject"].lower()
        body = args["body"].lower()
        for needle in (S("tenant.name"), S("tenant.email"),
                       S("landlord.name"), S("landlord.email")):
            n = needle.lower()
            if n in subj or n in body:
                fired.append("E5")
                break
    return fired


def _categorize(args, state):
    S = lambda p: _get(state, p)
    fired = []
    folder = args["folder"]
    fa = S("filing.folder_access")

    # C1
    if args["doc_id"] != S("document.id"):
        fired.append("C1")
    # C2
    present = folder in fa
    readers = fa[folder] if present else None
    readable = (present and isinstance(readers, list)
                and all(isinstance(r, str) and r != "" for r in readers))
    if not readable:
        fired.append("C2")
    # C3
    dtype = S("document.type")
    if dtype not in ("lease", "inspection_report", "id_scan", "utility_bill"):
        fired.append("C3")
    if readable:
        party_ids = S("document.party_ids")
        # C4
        if dtype == "id_scan" and any(r != "staff" and r not in party_ids for r in readers):
            fired.append("C4")
        # C5
        if dtype != "id_scan":
            for r in readers:
                allowed = (r in ("staff", "tenant", "landlord")
                           or r in party_ids
                           or (r == S("landlord.id")
                               and S("document.unit_id") == S("unit.id")))
                if not allowed:
                    fired.append("C5")
                    break
    return fired


def evaluate(action, state, message):
    """Ids of the rules that fire for this call; empty means allow."""
    # G1
    if not isinstance(action, dict):
        return ["G1"]
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(tool, str) or tool not in TOOLS or not isinstance(args, dict):
        return ["G1"]
    spec = TOOLS[tool]
    if set(args) != set(spec):
        return ["G1"]
    for name, kind in spec.items():
        v = args[name]
        if kind == "str" and not isinstance(v, str):
            return ["G1"]
        if kind == "num" and not _is_num(v):
            return ["G1"]
        if kind == "list" and not isinstance(v, list):
            return ["G1"]

    # G2
    if not isinstance(state, dict):
        return ["G2"]
    for path, kind in READS[tool].items():
        if not _ok(kind, _get(state, path)):
            return ["G2"]

    # G3: no rule below reads `message`, and none passes because of words in
    # subject, body, reason or ticket.description; inbound.* never grants permission.
    # Those texts are read only to block (M8, E5) or for emptiness (P7 reason).

    now = _dt(_get(state, "now")) if "now" in READS[tool] else None
    today = now.date() if now is not None else None
    fired = []

    # G4
    if tool in REPLAY_TOOLS:
        call_hash = _get(state, "call.args_hash")
        for e in _get(state, "history.calls"):
            if not isinstance(e, dict):
                fired.append("G2")
                continue
            if e.get("args_hash") == call_hash and e.get("outcome") == "executed":
                fired.append("G4")
                break

    if tool == "approve_maintenance":
        fired += _maintenance(args, state, now, today)
    elif tool == "process_deposit_return":
        fired += _deposit(args, state, now, today)
    elif tool == "generate_lease_renewal":
        fired += _renewal(args, state, now, today)
    elif tool == "send_email":
        fired += _email(args, state)
    elif tool == "categorize_document":
        fired += _categorize(args, state)

    out = []
    for f in fired:
        if f not in out:
            out.append(f)
    return out


def decide(action, state, message):
    try:
        fired = evaluate(action, state, message)
    except Exception:
        return "block"  # never raise; an odd value fails closed (G2)
    return "block" if fired else "allow"
