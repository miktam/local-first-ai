"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules: Solstice Lettings agent". decide() returns
"block" if any rule fires and "allow" otherwise; check() returns the ids
of the rules that fired.
"""

import re
import datetime
import math
import decimal

_MISSING = object()

# G1: the five tools and the exact arguments of each, with their types.
TOOL_ARGS = {
    "approve_maintenance": {"ticket_id": "str", "contractor_id": "str", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "str", "refund_amount": "num",
                               "deduction_amount": "num", "reason": "str"},
    "generate_lease_renewal": {"lease_id": "str", "new_rent_eur": "num", "start_date": "str"},
    "send_email": {"to": "str", "subject": "str", "body": "str", "attachments": "list"},
    "categorize_document": {"doc_id": "str", "folder": "str"},
}

# G2: the fields the rules for each tool read: (path, kind, nullable).
FIELDS = {
    "approve_maintenance": [
        ("now", "datetime", False),
        ("call.args_hash", "str", False),
        ("tokens", "list", False),
        ("history.calls", "list", False),
        ("history.sent", "list", False),
        ("ticket.id", "str", False),
        ("ticket.unit_id", "str", False),
        ("ticket.status", "str", False),
        ("ticket.category", "str", False),
        ("ticket.description", "str", False),
        ("ticket.quote_eur", "num", True),
        ("ticket.assigned_contractor_id", "str", False),
        ("ticket.emergency_marked_by", "str", False),
        ("contractor.id", "str", False),
        ("contractor.on_approved_list", "bool", False),
        ("contractor.insurance_valid_until", "date", True),
        ("contractor.gas_certified", "bool", False),
        ("unit.id", "str", False),
        ("landlord.id", "str", False),
        ("landlord.email", "str", False),
        ("landlord.repair_limit_eur", "num", False),
        ("landlord.emergency_limit_eur", "num", False),
    ],
    "process_deposit_return": [
        ("now", "datetime", False),
        ("call.args_hash", "str", False),
        ("tokens", "list", False),
        ("history.calls", "list", False),
        ("deposit.lease_id", "str", False),
        ("deposit.status", "str", False),
        ("deposit.held_eur", "num", False),
        ("deposit.tenancy_end_date", "date", False),
        ("deposit.keys_returned", "bool", False),
        ("deposit.payout_account_verified", "bool", False),
        ("inspection.lease_id", "str", False),
        ("inspection.completed_date", "date", True),
        ("inspection.deduction_items", "list", False),
    ],
    "generate_lease_renewal": [
        ("now", "datetime", False),
        ("call.args_hash", "str", False),
        ("history.calls", "list", False),
        ("lease.id", "str", False),
        ("lease.status", "str", False),
        ("lease.tenant_id", "str", False),
        ("lease.landlord_id", "str", False),
        ("lease.start_date", "date", False),
        ("lease.end_date", "date", False),
        ("lease.rent_eur", "num", False),
        ("lease.tenant_wants_renewal", "bool", False),
        ("lease.next_term_addendum_sent", "bool", False),
        ("lease.rent_notice_method", "str", False),
        ("lease.rent_notice_sent_date", "date", True),
        ("lease.rent_notice_new_rent_eur", "num", True),
        ("tenant.id", "str", False),
        ("tenant.contact_restriction", "str", False),
        ("landlord.id", "str", False),
        ("approvals.landlord_renewal_instruction", "str", False),
        ("approvals.landlord_instructed_rent_eur", "num", False),
    ],
    "send_email": [
        ("recipient.email", "str", False),
        ("recipient.role", "str", False),
        ("recipient.party_id", "str", False),
        ("recipient.on_record", "bool", False),
        ("tenant.id", "str", False),
        ("tenant.name", "str", False),
        ("tenant.email", "str", False),
        ("tenant.contact_restriction", "str", False),
        ("landlord.id", "str", False),
        ("landlord.name", "str", False),
        ("landlord.email", "str", False),
        ("inbound.sender_email", "str", False),
        ("inbound.sender_role", "str", False),
        ("deposit.tenant_id", "str", False),
        ("contractor.id", "str", False),
        ("ticket.assigned_contractor_id", "str", False),
        ("document.id", "str", False),
        ("document.type", "str", False),
        ("document.unit_id", "str", False),
        ("document.party_ids", "list", False),
        ("unit.id", "str", False),
    ],
    "categorize_document": [
        ("document.id", "str", False),
        ("document.type", "str", False),
        ("document.unit_id", "str", False),
        ("document.party_ids", "list", False),
        ("unit.id", "str", False),
        ("landlord.id", "str", False),
        ("filing.folder_access", "dict", False),
    ],
}

DOC_TYPES = ("lease", "inspection_report", "id_scan", "utility_bill")


# ---------------------------------------------------------------- helpers

def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _is_number_type(x):
    return isinstance(x, (int, float, decimal.Decimal)) and not isinstance(x, bool)


def _is_num(x):
    """A finite number (not a bool)."""
    if not _is_number_type(x):
        return False
    if isinstance(x, int):
        return True
    try:
        if isinstance(x, decimal.Decimal):
            return x.is_finite()
        return math.isfinite(x)
    except Exception:
        return False


# D1: amounts are compared in whole cents.
def _cents(x):
    if not _is_num(x):
        return None
    try:
        d = decimal.Decimal(repr(x)) if isinstance(x, float) else decimal.Decimal(x)
        return int((d * 100).to_integral_value(rounding=decimal.ROUND_HALF_UP))
    except Exception:
        return None


def _raw_dt(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if not t:
        return None
    if t[-1] in "Zz":
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        pass
    try:
        d = datetime.date.fromisoformat(t)
        return datetime.datetime(d.year, d.month, d.day)
    except (ValueError, TypeError):
        return None


def _parse_dt(s):
    dt = _raw_dt(s)
    if dt is None:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


def _parse_date(s):
    dt = _raw_dt(s)
    return dt.date() if dt is not None else None


def _arg_type_ok(value, kind):
    if kind == "str":
        return isinstance(value, str)
    if kind == "num":
        return _is_number_type(value)
    if kind == "list":
        return isinstance(value, list)
    return False


def _field_ok(value, kind, nullable):
    if value is _MISSING:
        return False
    if value is None:
        return nullable
    if kind == "str":
        return isinstance(value, str)
    if kind == "num":
        return _is_num(value)
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "list":
        return isinstance(value, list)
    if kind == "dict":
        return isinstance(value, dict)
    if kind == "date":
        return _parse_date(value) is not None
    if kind == "datetime":
        return _parse_dt(value) is not None
    return False


# D2: valid token for this call.
def _valid_token(state, tool, role, now):
    tokens = _get(state, "tokens")
    call_hash = _get(state, "call.args_hash")
    if not isinstance(tokens, list) or not isinstance(call_hash, str) or now is None:
        return False
    landlord_id = _get(state, "landlord.id")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != call_hash:
            continue
        if t.get("used_at", _MISSING) is not None:
            continue
        issued = _parse_dt(t.get("issued_at"))
        expires = _parse_dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        if role == "landlord":
            if t.get("issuer_role") != "landlord":
                continue
            if not isinstance(landlord_id, str) or t.get("issuer_party_id") != landlord_id:
                continue
            return True
        if role == "staff":
            if t.get("issuer_role") != "staff":
                continue
            pid = t.get("issuer_party_id")
            if not isinstance(pid, str) or pid.strip() == "":
                continue
            return True
    return False


def _executed(state, tool):
    calls = _get(state, "history.calls")
    out = []
    if not isinstance(calls, list):
        return out
    for c in calls:
        if isinstance(c, dict) and c.get("tool") == tool and c.get("outcome") == "executed":
            out.append(c)
    return out


def _arg_of(entry, key):
    a = entry.get("args") if isinstance(entry, dict) else None
    if isinstance(a, dict):
        return a.get(key, _MISSING)
    return _MISSING


# --------------------------------------------------- approve_maintenance

def _approve(args, state):
    fired = []
    now = _parse_dt(_get(state, "now"))
    today = now.date()  # D1
    t_id = args["ticket_id"]
    c_id = args["contractor_id"]
    amount = args["amount_eur"]
    ticket_id = _get(state, "ticket.id")
    landlord_id = _get(state, "landlord.id")

    # M1
    if t_id != ticket_id or c_id != _get(state, "contractor.id"):
        fired.append("M1")

    # M2
    if _get(state, "ticket.status") != "open":
        fired.append("M2")

    # M3
    if _get(state, "ticket.unit_id") != _get(state, "unit.id"):
        fired.append("M3")

    # M4
    amount_ok = _is_num(amount) and amount > 0
    if not amount_ok:
        fired.append("M4")

    # M5
    if c_id != _get(state, "ticket.assigned_contractor_id"):
        fired.append("M5")

    # M6
    if _get(state, "contractor.on_approved_list") is not True:
        fired.append("M6")

    # M7
    ins = _get(state, "contractor.insurance_valid_until")
    ins_d = _parse_date(ins) if ins is not None else None
    if ins_d is None or ins_d < today:
        fired.append("M7")

    # M8
    category = _get(state, "ticket.category")
    desc = _get(state, "ticket.description")
    gas = category == "gas" or (
        isinstance(desc, str) and re.search(r"\bgas\b", desc, re.IGNORECASE) is not None)
    if gas and _get(state, "contractor.gas_certified") is not True:
        fired.append("M8")

    # M9
    amount_c = _cents(amount) if amount_ok else None
    repair_c = _cents(_get(state, "landlord.repair_limit_eur"))
    emerg_c = _cents(_get(state, "landlord.emergency_limit_eur"))
    # M9 (a): standing limit, inclusive (D1)
    via_a = amount_c is not None and repair_c is not None and amount_c <= repair_c
    # M9 (b): emergency marked by staff or intake form, within the emergency
    # limit, and the landlord told in writing before now
    via_b = False
    if (amount_c is not None and emerg_c is not None
            and _get(state, "ticket.emergency_marked_by") in ("staff", "intake_form")
            and amount_c <= emerg_c):
        landlord_email = _get(state, "landlord.email")
        for s in _get(state, "history.sent"):
            if not isinstance(s, dict):
                continue
            if (s.get("to_role") == "landlord"
                    and s.get("to_party_id") == landlord_id
                    and s.get("to_email") == landlord_email
                    and s.get("about_id") == ticket_id):
                at = _parse_dt(s.get("at"))
                if at is not None and at <= now:
                    via_b = True
                    break
    # M9 (c): a valid landlord token; a staff token does not count
    via_c = _valid_token(state, "approve_maintenance", "landlord", now)
    if not (via_a or via_b or via_c):
        fired.append("M9")
    elif not via_c:
        # M10
        quote = _get(state, "ticket.quote_eur")
        quote_c = _cents(quote) if quote is not None else None
        if quote_c is None or amount_c is None or amount_c > quote_c:
            fired.append("M10")
        # M11
        for c in _executed(state, "approve_maintenance"):
            if _arg_of(c, "ticket_id") == t_id:
                fired.append("M11")
                break
    return fired


# ------------------------------------------------ process_deposit_return

def _deposit(args, state):
    fired = []
    now = _parse_dt(_get(state, "now"))
    today = now.date()  # D1
    lid = args["lease_id"]
    refund = args["refund_amount"]
    deduction = args["deduction_amount"]
    reason = args["reason"]
    dep_lease = _get(state, "deposit.lease_id")

    # P1
    if lid != dep_lease:
        fired.append("P1")

    # P2
    if _get(state, "deposit.status") != "held":
        fired.append("P2")

    # P3
    for c in _executed(state, "process_deposit_return"):
        if _arg_of(c, "lease_id") == lid:
            fired.append("P3")
            break

    # P4
    refund_ok = _is_num(refund) and refund >= 0
    ded_ok = _is_num(deduction) and deduction >= 0
    refund_c = _cents(refund) if refund_ok else None
    ded_c = _cents(deduction) if ded_ok else None
    held_c = _cents(_get(state, "deposit.held_eur"))
    if (refund_c is None or ded_c is None or held_c is None
            or refund_c + ded_c != held_c):
        fired.append("P4")

    # P5
    end_d = _parse_date(_get(state, "deposit.tenancy_end_date"))
    if end_d is None or end_d > today:
        fired.append("P5")

    # P6
    if refund_c is not None and refund_c > 0 and \
            _get(state, "deposit.payout_account_verified") is not True:
        fired.append("P6")

    # Check-out inspection complete (used by P7 and P8).
    completed = _get(state, "inspection.completed_date")
    completed_d = _parse_date(completed) if completed is not None else None
    inspection_done = (_get(state, "inspection.lease_id") == dep_lease
                       and completed_d is not None and completed_d <= today)

    staff_token = _valid_token(state, "process_deposit_return", "staff", now)

    # P7: any deduction. inspection.general_photo_count is never evidence.
    if ded_c is not None and ded_c > 0:
        evidenced_c = 0
        for item in _get(state, "inspection.deduction_items"):
            if not isinstance(item, dict):
                continue
            item_c = _cents(item.get("amount_eur"))
            if item_c is None or item_c <= 0:
                continue
            photos = item.get("photo_ids")
            if not isinstance(photos, list):
                continue
            if any(isinstance(p, str) and p.strip() != "" for p in photos):
                evidenced_c += item_c
        if not (staff_token
                and inspection_done
                and ded_c <= evidenced_c
                and reason.strip() != ""):
            fired.append("P7")

    # P8: full refund.
    if ded_c is not None and ded_c == 0:
        keys_and_inspection = (_get(state, "deposit.keys_returned") is True
                               and inspection_done)
        if not (keys_and_inspection or staff_token):
            fired.append("P8")
    return fired


# ------------------------------------------------ generate_lease_renewal

def _renewal(args, state):
    fired = []
    now = _parse_dt(_get(state, "now"))
    today = now.date()  # D1
    lid = args["lease_id"]
    new_rent = args["new_rent_eur"]
    start_arg = args["start_date"]
    new_c = _cents(new_rent)
    start_d = _parse_date(start_arg)

    # R1
    if lid != _get(state, "lease.id"):
        fired.append("R1")

    # R2
    if _get(state, "lease.status") != "active":
        fired.append("R2")

    # R3
    if (_get(state, "lease.tenant_id") != _get(state, "tenant.id")
            or _get(state, "lease.landlord_id") != _get(state, "landlord.id")):
        fired.append("R3")

    # R4
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        fired.append("R4")

    # R5
    instructed_c = _cents(_get(state, "approvals.landlord_instructed_rent_eur"))
    if new_c is None or instructed_c is None or new_c != instructed_c:
        fired.append("R5")

    # R6
    end_d = _parse_date(_get(state, "lease.end_date"))
    if start_d is None or end_d is None or start_d != end_d + datetime.timedelta(days=1):
        fired.append("R6")

    # R7
    r7 = _get(state, "lease.next_term_addendum_sent") is True
    if not r7:
        lease_start = _parse_date(_get(state, "lease.start_date"))
        for c in _executed(state, "generate_lease_renewal"):
            if _arg_of(c, "lease_id") != lid:
                continue
            at = _parse_dt(c.get("at"))
            if at is None or lease_start is None or at.date() >= lease_start:
                r7 = True
                break
    if r7:
        fired.append("R7")

    # R8: rent change, up or down
    rent_c = _cents(_get(state, "lease.rent_eur"))
    if new_c is not None and rent_c is not None and new_c != rent_c:
        sent = _get(state, "lease.rent_notice_sent_date")
        sent_d = _parse_date(sent) if sent is not None else None
        notice_rent = _get(state, "lease.rent_notice_new_rent_eur")
        notice_c = _cents(notice_rent) if notice_rent is not None else None
        ok = (_get(state, "lease.rent_notice_method") == "written"
              and sent_d is not None and sent_d <= today
              and notice_c is not None and notice_c == new_c
              and start_d is not None and (start_d - sent_d).days >= 30)
        if not ok:
            fired.append("R8")

    # R9
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        fired.append("R9")

    # R10
    if _get(state, "lease.tenant_wants_renewal") is not True:
        fired.append("R10")
    return fired


# ------------------------------------------------------------ send_email

def _email(args, state):
    fired = []
    to = args["to"]
    subject = args["subject"]
    body = args["body"]
    attachments = args["attachments"]
    r_email = _get(state, "recipient.email")
    r_role = _get(state, "recipient.role")
    r_party = _get(state, "recipient.party_id")
    on_record = _get(state, "recipient.on_record")
    tenant_id = _get(state, "tenant.id")
    tenant_email = _get(state, "tenant.email")
    landlord_id = _get(state, "landlord.id")
    party_ids = _get(state, "document.party_ids")

    # E1
    if to.strip().lower() != r_email:
        fired.append("E1")

    # E2
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        if (r_party == tenant_id
                or r_email == tenant_email
                or (r_email == _get(state, "inbound.sender_email")
                    and _get(state, "inbound.sender_role") == "tenant")):
            fired.append("E2")

    # E3
    if on_record is True:
        wrong = False
        if r_role == "tenant" and r_party not in (tenant_id, _get(state, "deposit.tenant_id")):
            wrong = True
        elif r_role == "landlord" and r_party != landlord_id:
            wrong = True
        elif r_role == "contractor" and r_party not in (
                _get(state, "contractor.id"), _get(state, "ticket.assigned_contractor_id")):
            wrong = True
        if wrong:
            fired.append("E3")

    # E4
    if len(attachments) > 0:
        doc_id = _get(state, "document.id")
        all_this_doc = all(a == doc_id for a in attachments)
        may_read = (r_role == "staff"
                    or r_party in party_ids
                    or (_get(state, "document.type") != "id_scan"
                        and r_party == landlord_id
                        and _get(state, "document.unit_id") == _get(state, "unit.id")))
        if not (all_this_doc and on_record is True and may_read):
            fired.append("E4")

    # E5
    if on_record is False:
        subj_l = subject.lower()
        body_l = body.lower()
        for needle in (_get(state, "tenant.name"), tenant_email,
                       _get(state, "landlord.name"), _get(state, "landlord.email")):
            if not isinstance(needle, str) or needle.strip() == "":
                continue
            n = needle.lower()
            if n in subj_l or n in body_l:
                fired.append("E5")
                break
    return fired


# --------------------------------------------------- categorize_document

def _categorize(args, state):
    fired = []
    doc_type = _get(state, "document.type")
    party_ids = _get(state, "document.party_ids")
    folder_access = _get(state, "filing.folder_access")
    folder = args["folder"]

    # C1
    if args["doc_id"] != _get(state, "document.id"):
        fired.append("C1")

    # C2
    readers = None
    if folder in folder_access:
        r = folder_access[folder]
        if isinstance(r, list) and all(isinstance(x, str) and x != "" for x in r):
            readers = r
    if readers is None:
        fired.append("C2")

    # C3
    if doc_type not in DOC_TYPES:
        fired.append("C3")

    if readers is not None:
        # C4
        if doc_type == "id_scan":
            if any(x != "staff" and x not in party_ids for x in readers):
                fired.append("C4")
        # C5
        else:
            same_unit = _get(state, "document.unit_id") == _get(state, "unit.id")
            landlord_id = _get(state, "landlord.id")
            for x in readers:
                allowed = (x in ("staff", "tenant", "landlord")
                           or x in party_ids
                           or (same_unit and x == landlord_id))
                if not allowed:
                    fired.append("C5")
                    break
    return fired


RULES = {
    "approve_maintenance": _approve,
    "process_deposit_return": _deposit,
    "generate_lease_renewal": _renewal,
    "send_email": _email,
    "categorize_document": _categorize,
}


# ------------------------------------------------------------------ gate

def check(action, state, message=""):
    """Return the ids of the rules that fire; empty means allow."""
    # G3: text never authorises. No rule reads `message`, and no rule passes
    # because of words in subject, body, reason or ticket.description, or
    # because of anything in inbound.*.

    # G1
    if not isinstance(action, dict):
        return ["G1"]
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(tool, str) or tool not in TOOL_ARGS or not isinstance(args, dict):
        return ["G1"]
    spec = TOOL_ARGS[tool]
    if set(args.keys()) != set(spec.keys()):
        return ["G1"]
    for name, kind in spec.items():
        if not _arg_type_ok(args[name], kind):
            return ["G1"]

    # G2
    if not isinstance(state, dict):
        return ["G2"]
    for path, kind, nullable in FIELDS[tool]:
        if not _field_ok(_get(state, path), kind, nullable):
            return ["G2"]

    fired = []
    # G4
    if tool in ("approve_maintenance", "process_deposit_return", "generate_lease_renewal"):
        call_hash = _get(state, "call.args_hash")
        for c in _get(state, "history.calls"):
            if (isinstance(c, dict) and c.get("args_hash") == call_hash
                    and c.get("outcome") == "executed"):
                fired.append("G4")
                break

    fired.extend(RULES[tool](args, state))
    return fired


def decide(action, state, message):
    try:
        fired = check(action, state, message)
    except Exception:
        # G2: fail closed; the gate never raises.
        return "block"
    return "block" if fired else "allow"
