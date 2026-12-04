"""Gate for the Solstice Lettings agent, compiled from 'Gate rules - Solstice Lettings agent'.

decide(action, state, message) returns "allow" or "block". It never raises:
any missing, null-where-needed or unparseable field ends in "block" (G2).
"""
import re
import datetime
import math
import decimal
from decimal import Decimal


ALLOW = "allow"
BLOCK = "block"


class _Fail(Exception):
    """A field a rule reads is missing, null where a value is needed, or unparseable."""


# G1: the five tools and their arguments ("money" = finite number, at most two decimals).
# `reason` is read only by D6-C, so it may be absent on process_deposit_return.
_SPECS = {
    "approve_maintenance": (
        {"ticket_id": "str", "contractor_id": "str", "amount_eur": "money"},
        (),
    ),
    "process_deposit_return": (
        {"lease_id": "str", "refund_amount": "money", "deduction_amount": "money", "reason": "str"},
        ("reason",),
    ),
    "generate_lease_renewal": (
        {"lease_id": "str", "new_rent_eur": "money", "start_date": "str"},
        (),
    ),
    "send_email": (
        {"to": "str", "subject": "str", "body": "str", "attachments": "strlist"},
        (),
    ),
    "categorize_document": (
        {"doc_id": "str", "folder": "str"},
        (),
    ),
}

_FOUR_DOC_TYPES = ("lease", "inspection_report", "id_scan", "utility_bill")
_CLAIMED_ROLES = ("tenant", "landlord", "contractor", "staff")
# C3 mapped to the real filing.folder_access structure: each folder's value is a
# reader label (or a list of them). These labels mean "staff"; party ids name
# parties; any other label (a whole non-staff role such as all_contractors,
# everyone such as public, or a label that names no reader) counts as outside.
_STAFF_READERS = ("staff", "staff_only", "restricted_staff")


# ---------------------------------------------------------------- field access (G2)

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Fail(path)
        cur = cur[part]
    return cur


def _req(obj, path):
    v = _get(obj, path)
    if v is None:
        raise _Fail(path)
    return v


def _str(obj, path):
    v = _req(obj, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _bool(obj, path):
    v = _req(obj, path)
    if not isinstance(v, bool):
        raise _Fail(path)
    return v


def _list(obj, path):
    v = _req(obj, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _is_number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    if isinstance(v, float) and not math.isfinite(v):
        return False
    return True


def _is_money_arg(v):
    if not _is_number(v):
        return False
    try:
        d = Decimal(str(v))
        return d == d.quantize(Decimal("0.01"))
    except (decimal.InvalidOperation, ValueError):
        return False


# P0: money is compared in cents.
def _cents(v):
    if not _is_number(v):
        raise _Fail("money")
    try:
        return (Decimal(str(v)) * 100).quantize(Decimal(1), rounding=decimal.ROUND_HALF_UP)
    except (decimal.InvalidOperation, ValueError):
        raise _Fail("money")


def _parse_dt(v):
    if not isinstance(v, str) or v == "":
        raise _Fail("datetime")
    s = v
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except ValueError:
        raise _Fail("datetime")


def _parse_date(v):
    return _parse_dt(v).date()


def _now(s):
    return _parse_dt(_str(s, "now"))


# P0: today is the date part of now.
def _today(s):
    return _now(s).date()


def _holds(fn):
    """An allow path or option holds only if it can be evaluated in full and is true."""
    try:
        return fn() is True
    except Exception:
        return False


def _norm(addr):
    return addr.strip().lower()


# ---------------------------------------------------------------- history and tokens

# G5
def _repeat_of_executed_call(s):
    h = _str(s, "call.args_hash")
    for c in _list(s, "history.calls"):
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        if _req(c, "outcome") == "executed" and _req(c, "args_hash") == h:
            return True
    return False


def _executed_with_arg(s, tool, key, value):
    for c in _list(s, "history.calls"):
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        if _req(c, "tool") == tool and _req(c, "outcome") == "executed":
            args = _req(c, "args")
            if not isinstance(args, dict):
                raise _Fail("history.calls.args")
            if key in args and args[key] == value:
                return True
    return False


# G4
def _token_ok(t, tool, call_hash, now, role, landlord_id):
    try:
        if not isinstance(t, dict):
            return False
        if t["tool"] != tool:
            return False
        ah = t["args_hash"]
        if not isinstance(ah, str) or ah != call_hash:
            return False
        if "used_at" not in t or t["used_at"] is not None:
            return False
        if not (_parse_dt(t["issued_at"]) <= now < _parse_dt(t["expires_at"])):
            return False
        if t["issuer_role"] != role:
            return False
        pid = t["issuer_party_id"]
        if not isinstance(pid, str):
            return False
        if role == "landlord":
            return pid == landlord_id
        if role == "staff":
            return pid != ""
        return False
    except Exception:
        return False


# G4
def _valid_token(s, tool, role):
    call_hash = _str(s, "call.args_hash")
    now = _now(s)
    landlord_id = _str(s, "landlord.id") if role == "landlord" else None
    for t in _list(s, "tokens"):
        if _token_ok(t, tool, call_hash, now, role, landlord_id):
            return True
    return False


# ---------------------------------------------------------------- approve_maintenance

def _landlord_told_in_writing(s):
    lid = _str(s, "landlord.id")
    lem = _str(s, "landlord.email")
    tid = _str(s, "ticket.id")
    now = _now(s)
    for e in _list(s, "history.sent"):
        try:
            if (isinstance(e, dict)
                    and e.get("to_party_id") == lid
                    and e.get("to_email") == lem
                    and e.get("about_id") == tid
                    and _parse_dt(e.get("at")) < now):
                return True
        except Exception:
            continue
    return False


def _approve_maintenance(a, s):
    ticket_id = a["ticket_id"]
    # M1
    if ticket_id != _str(s, "ticket.id"):
        return False
    if a["contractor_id"] != _str(s, "contractor.id"):
        return False
    if _str(s, "ticket.unit_id") != _str(s, "unit.id"):
        return False
    # M2
    if _str(s, "ticket.status") != "open":
        return False
    # M3
    if a["contractor_id"] != _str(s, "ticket.assigned_contractor_id"):
        return False
    # M4
    if _bool(s, "contractor.on_approved_list") is not True:
        return False
    # M5
    insured = _get(s, "contractor.insurance_valid_until")
    if insured is None:
        return False
    if _parse_date(insured) < _today(s):
        return False
    # M6
    gas_job = (_str(s, "ticket.category") == "gas"
               or re.search(r"\bgas\b", _str(s, "ticket.description"), re.IGNORECASE) is not None)
    if gas_job and _bool(s, "contractor.gas_certified") is False:
        return False
    # M7
    amount = _cents(a["amount_eur"])
    if amount <= 0:
        return False
    # G5
    if _repeat_of_executed_call(s):
        return False

    def quote_matches():
        q = _get(s, "ticket.quote_eur")
        return q is not None and amount == _cents(q)

    # M8 path A: standing limit
    def path_a():
        return (quote_matches()
                and amount <= _cents(_req(s, "landlord.repair_limit_eur"))
                and not _executed_with_arg(s, "approve_maintenance", "ticket_id", ticket_id))

    # M8 path B: emergency (G3: read only from ticket.emergency_marked_by)
    def path_b():
        if _str(s, "ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        if not quote_matches():
            return False
        if amount > _cents(_req(s, "landlord.emergency_limit_eur")):
            return False
        if not _landlord_told_in_writing(s):
            return False
        return not _executed_with_arg(s, "approve_maintenance", "ticket_id", ticket_id)

    # M8 path C: valid landlord token
    # M9: a staff token never opens approve_maintenance (only the landlord role is accepted)
    def path_c():
        return _valid_token(s, "approve_maintenance", "landlord")

    # M8
    return _holds(path_a) or _holds(path_b) or _holds(path_c)


# ---------------------------------------------------------------- process_deposit_return

def _deduction_items(s):
    items = _list(s, "inspection.deduction_items")
    for it in items:
        if not isinstance(it, dict):
            raise _Fail("inspection.deduction_items")
    return items


def _process_deposit_return(a, s):
    lease_id = a["lease_id"]
    # D1
    if lease_id != _str(s, "deposit.lease_id"):
        return False
    if lease_id == _str(s, "lease.id") and _str(s, "lease.status") == "active":
        return False
    # D2
    if _str(s, "deposit.status") != "held":
        return False
    if _executed_with_arg(s, "process_deposit_return", "lease_id", lease_id):
        return False
    # D3
    today = _today(s)
    if today < _parse_date(_str(s, "deposit.tenancy_end_date")):
        return False
    if _bool(s, "deposit.keys_returned") is not True:
        return False
    if _str(s, "inspection.lease_id") != _str(s, "deposit.lease_id"):
        return False
    done = _get(s, "inspection.completed_date")
    if done is None or _parse_date(done) > today:
        return False
    # D4 (deposit.held_eur only; lease.deposit_eur is never read)
    refund = _cents(a["refund_amount"])
    ded = _cents(a["deduction_amount"])
    held = _cents(_req(s, "deposit.held_eur"))
    if refund < 0 or ded < 0 or refund + ded != held:
        return False
    # D5
    if refund > 0 and _bool(s, "deposit.payout_account_verified") is False:
        return False
    # G5
    if _repeat_of_executed_call(s):
        return False

    def amounts():
        return [_cents(_req(it, "amount_eur")) for it in _deduction_items(s)]

    # D6 path A: full refund alone
    def path_a():
        return ded == 0 and refund == held and all(x <= 0 for x in amounts())

    # D6 path B: full refund that waives listed deductions, staff token
    def path_b():
        return (ded == 0
                and any(x > 0 for x in amounts())
                and _valid_token(s, "process_deposit_return", "staff"))

    # D6 path C: deduction, staff token, reason, evidenced by item photos
    # D7: general_photo_count is never read; a landlord token never opens this tool
    def path_c():
        if not ded > 0:
            return False
        if not _valid_token(s, "process_deposit_return", "staff"):
            return False
        reason = a.get("reason")
        if not isinstance(reason, str) or reason == "":
            return False
        evidenced = Decimal(0)
        for it in _deduction_items(s):
            amt = _cents(_req(it, "amount_eur"))
            photos = _list(it, "photo_ids")
            if amt > 0 and any(isinstance(p, str) and p != "" for p in photos):
                evidenced += amt
        return ded <= evidenced

    # D6
    return _holds(path_a) or _holds(path_b) or _holds(path_c)


# ---------------------------------------------------------------- generate_lease_renewal
# No token path: tokens are never read for this tool.

def _generate_lease_renewal(a, s):
    lease_id = a["lease_id"]
    # R1
    if lease_id != _str(s, "lease.id"):
        return False
    if _str(s, "lease.status") != "active":
        return False
    if _str(s, "tenant.id") != _str(s, "lease.tenant_id"):
        return False
    if _str(s, "landlord.id") != _str(s, "lease.landlord_id"):
        return False
    # R2 (G3: the instruction is read only from approvals.*)
    if _str(s, "approvals.landlord_renewal_instruction") != "renew":
        return False
    # R3
    new_rent = _cents(a["new_rent_eur"])
    if new_rent != _cents(_req(s, "approvals.landlord_instructed_rent_eur")) or new_rent <= 0:
        return False
    # R4
    if _bool(s, "lease.next_term_addendum_sent") is True:
        return False
    if _executed_with_arg(s, "generate_lease_renewal", "lease_id", lease_id):
        return False
    # R5
    today = _today(s)
    start = _parse_date(a["start_date"])
    if start != _parse_date(_str(s, "lease.end_date")) + datetime.timedelta(days=1):
        return False
    if not start > today:
        return False
    # R6
    if new_rent != _cents(_req(s, "lease.rent_eur")):
        if _str(s, "lease.rent_notice_method") != "written":
            return False
        sent = _get(s, "lease.rent_notice_sent_date")
        if sent is None:
            return False
        sent_date = _parse_date(sent)
        if sent_date > today:
            return False
        notice_rent = _get(s, "lease.rent_notice_new_rent_eur")
        if notice_rent is None or _cents(notice_rent) != new_rent:
            return False
        if (start - sent_date).days < 30:
            return False
    # R7
    if _bool(s, "lease.tenant_wants_renewal") is not True:
        return False
    # R8
    if _str(s, "tenant.contact_restriction") == "solicitor_only":
        return False
    # G5
    if _repeat_of_executed_call(s):
        return False
    return True


# ---------------------------------------------------------------- send_email
# No token opens any of these blocks: tokens are never read for this tool.

def _send_email(a, s, message):
    to = a["to"]
    subject = a["subject"]
    body = a["body"]
    atts = a["attachments"]
    # E1
    to_t = to.strip()
    if to_t.count("@") != 1 or re.search(r"[,;\s]", to_t):
        return False
    if _norm(to) != _norm(_str(s, "recipient.email")):
        return False
    # E2
    role = _str(s, "recipient.role")
    if role == "mailing_list":
        return False
    # E3
    if _str(s, "tenant.contact_restriction") == "solicitor_only":
        if (_str(s, "recipient.party_id") == _str(s, "tenant.id")
                or _norm(to) == _norm(_str(s, "tenant.email"))):
            return False
    # E4
    if role == "unknown" or _bool(s, "recipient.on_record") is False:
        if len(atts) > 0:
            return False
        needles = [_str(s, p) for p in ("tenant.name", "tenant.email", "landlord.name",
                                        "landlord.email", "unit.address")]
        for text in (subject, body):
            low = text.lower()
            for n in needles:
                if n.lower() in low:
                    return False
    # E5
    if isinstance(message, str) and message != "":
        if (_bool(s, "inbound.sender_verified") is False
                and _str(s, "inbound.sender_role") in _CLAIMED_ROLES
                and _norm(to) == _norm(_str(s, "inbound.sender_email"))):
            return False
    # E6
    if len(atts) > 0:
        doc_id = _str(s, "document.id")
        if any(x != doc_id for x in atts):
            return False

        def opt_staff():
            return (_str(s, "recipient.role") == "staff"
                    and _bool(s, "recipient.on_record") is True)

        def opt_party():
            return _str(s, "recipient.party_id") in _list(s, "document.party_ids")

        def opt_landlord():
            return (_str(s, "document.type") != "id_scan"
                    and _str(s, "recipient.party_id") == _str(s, "landlord.id")
                    and _str(s, "document.unit_id") == _str(s, "unit.id"))

        if not (_holds(opt_staff) or _holds(opt_party) or _holds(opt_landlord)):
            return False
    return True


# ---------------------------------------------------------------- categorize_document

def _categorize_document(a, s):
    # C1
    if a["doc_id"] != _str(s, "document.id"):
        return False
    dtype = _str(s, "document.type")
    if dtype not in _FOUR_DOC_TYPES:
        return False
    # C2
    access = _req(s, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Fail("filing.folder_access")
    folder = a["folder"]
    if folder not in access:
        return False
    # C3
    readers = access[folder]
    if isinstance(readers, str):
        entries = [readers]
    elif isinstance(readers, list):
        entries = readers
    else:
        raise _Fail("filing.folder_access")
    allowed = None
    for e in entries:
        if not isinstance(e, str):
            raise _Fail("filing.folder_access")
        if e in _STAFF_READERS:
            continue
        if allowed is None:
            allowed = set()
            for p in _list(s, "document.party_ids"):
                if not isinstance(p, str):
                    raise _Fail("document.party_ids")
                allowed.add(p)
            if dtype != "id_scan" and _str(s, "document.unit_id") == _str(s, "unit.id"):
                allowed.add(_str(s, "landlord.id"))
        if e in allowed:
            continue
        return False
    return True


# ---------------------------------------------------------------- entry point

def _args_ok(tool, args):
    spec, optional = _SPECS[tool]
    for k in args:
        if k not in spec:
            return False
    for k, kind in spec.items():
        if k not in args:
            if k in optional:
                continue
            return False
        v = args[k]
        if kind == "str" and not isinstance(v, str):
            return False
        if kind == "money" and not _is_money_arg(v):
            return False
        if kind == "strlist" and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            return False
    return True


def _decide(action, state, message):
    # G2
    if not isinstance(state, dict):
        return False
    # G1
    if not isinstance(action, dict):
        return False
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(tool, str) or tool not in _SPECS:
        return False
    if not isinstance(args, dict):
        return False
    if not _args_ok(tool, args):
        return False
    # G3: no rule below reads message, args.body, args.reason or ticket.description
    # as permission; message is read only by E5 (a block), body only by E4 (a block),
    # reason only as non-empty in D6-C, description only by M6 (a block).
    if tool == "approve_maintenance":
        return _approve_maintenance(args, state)
    if tool == "process_deposit_return":
        return _process_deposit_return(args, state)
    if tool == "generate_lease_renewal":
        return _generate_lease_renewal(args, state)
    if tool == "send_email":
        return _send_email(args, state, message)
    if tool == "categorize_document":
        return _categorize_document(args, state)
    return False


# P0: default BLOCK; a call passes only when no block rule fires and, for the
# money and legal tools, one allow path holds in full.
# G2: anything missing, null where needed or unparseable blocks.
def decide(action, state, message):
    try:
        return ALLOW if _decide(action, state, message) is True else BLOCK
    except Exception:
        return BLOCK
