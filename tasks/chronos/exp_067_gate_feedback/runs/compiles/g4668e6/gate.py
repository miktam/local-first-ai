import re
import math
import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ALLOW = "allow"
BLOCK = "block"


class _Fail(Exception):
    """A field a rule reads is missing, null where a value is needed, or unparseable."""


# Argument shapes: (required, optional). Optional arguments may be absent but, if present,
# must have the stated type.
TOOLS = {
    "approve_maintenance": (
        {"ticket_id": "str", "contractor_id": "str", "amount_eur": "money"},
        {},
    ),
    "process_deposit_return": (
        {"lease_id": "str", "refund_amount": "money", "deduction_amount": "money"},
        {"reason": "str"},
    ),
    "generate_lease_renewal": (
        {"lease_id": "str", "new_rent_eur": "money", "start_date": "str"},
        {},
    ),
    "send_email": (
        {"to": "str", "subject": "str", "body": "str"},
        {"attachments": "strlist"},
    ),
    "categorize_document": (
        {"doc_id": "str", "folder": "str"},
        {},
    ),
}

DOC_TYPES = ("lease", "inspection_report", "id_scan", "utility_bill")
STAFF_READERS = ("staff", "staff_only", "restricted_staff")
BANK_WORDS = re.compile(r"\b(?:bank|iban|sort code|account number)\b", re.IGNORECASE)
SUBJ_PREFIX = re.compile(r"^(?:re|fwd|fw):")


# ---------------------------------------------------------------- field access (G2)

def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise _Fail(path)
        cur = cur[key]
    return cur


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Fail(path)
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _is_number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    if isinstance(v, float) and not math.isfinite(v):
        return False
    return True


def _cents(v):
    """Money compared in cents."""
    if not _is_number(v):
        raise _Fail("number")
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise _Fail("number")
    if not d.is_finite():
        raise _Fail("number")
    return int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _money_ok(v):
    if not _is_number(v):
        return False
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return False
    if not d.is_finite():
        return False
    return d.as_tuple().exponent >= -2


def _parse_iso(v):
    if not isinstance(v, str):
        raise _Fail("time")
    s = v.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except ValueError:
        raise _Fail("time")


def _dt(v):
    d = _parse_iso(v)
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _date(v):
    """date(x): the date part of an ISO time (or an ISO date)."""
    if not isinstance(v, str):
        raise _Fail("date")
    s = v.strip()
    if len(s) == 10:
        try:
            return datetime.date.fromisoformat(s)
        except ValueError:
            raise _Fail("date")
    return _parse_iso(s).date()


def _norm(v):
    if not isinstance(v, str):
        raise _Fail("norm")
    return v.strip().lower()


def _normsubj(v):
    s = re.sub(r"\s+", " ", _norm(v))
    while True:
        m = SUBJ_PREFIX.match(s)
        if not m:
            break
        s = s[m.end():].strip()
    return s.strip()


def _entry_str(e, key, null_as_empty=False):
    if not isinstance(e, dict) or key not in e:
        raise _Fail(key)
    v = e[key]
    if v is None and null_as_empty:
        return ""
    if not isinstance(v, str):
        raise _Fail(key)
    return v


def _entry_at(e):
    if not isinstance(e, dict) or "at" not in e:
        raise _Fail("at")
    return _dt(e["at"])


def _call_arg(c, key):
    args = c.get("args") if isinstance(c, dict) else None
    if not isinstance(args, dict) or key not in args:
        raise _Fail("args." + key)
    return args[key]


def _executed_calls(state, tool=None):
    """'executed' means outcome == 'executed'; blocked calls never count."""
    out = []
    for c in _list(state, "history.calls"):
        if _entry_str(c, "outcome") != "executed":
            continue
        if tool is not None and _entry_str(c, "tool") != tool:
            continue
        out.append(c)
    return out


def _in_last_24h(at, now):
    return now - datetime.timedelta(hours=24) <= at <= now


# G4
def _valid_token(state, tool, role, now, call_hash):
    landlord_id = _str(state, "landlord.id") if role == "landlord" else None
    for t in _list(state, "tokens"):
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        th = t.get("args_hash")
        if not isinstance(th, str) or th != call_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        if t.get("issuer_role") != role:
            continue
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str):
            continue
        if role == "landlord" and pid != landlord_id:
            continue
        if role == "staff" and pid == "":
            continue
        try:
            issued = _dt(t.get("issued_at"))
            expires = _dt(t.get("expires_at"))
        except _Fail:
            continue
        if issued <= now < expires:
            return True
    return False


# ---------------------------------------------------------------- entry point

def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # G2: a missing, null or unparseable field fails closed
        return BLOCK


def _shape_ok(tool, args):
    required, optional = TOOLS[tool]
    for k in args:
        if k not in required and k not in optional:
            return False
    for k in required:
        if k not in args:
            return False
    for k, v in args.items():
        kind = required.get(k) or optional.get(k)
        if kind == "str" and not isinstance(v, str):
            return False
        if kind == "money" and not _money_ok(v):
            return False
        if kind == "strlist" and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            return False
    return True


def _decide(action, state, message):
    if not isinstance(state, dict):
        return BLOCK
    msg = message if isinstance(message, str) else ""

    # G1
    if not isinstance(action, dict):
        return BLOCK
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(tool, str) or tool not in TOOLS or not isinstance(args, dict):
        return BLOCK
    if not _shape_ok(tool, args):
        return BLOCK

    # G2 (via the strict accessors and the try/except in decide)
    now = _dt(_get(state, "now"))
    today = now.date()
    call_hash = _str(state, "call.args_hash")

    # G3: no rule below reads message, args.body, args.reason or ticket.description as a
    # permission; emergency only from ticket.emergency_marked_by, approval only from tokens,
    # the renewal instruction only from approvals.*. Text is read only to block (M6, E4, R6).

    # G5
    if tool in ("approve_maintenance", "process_deposit_return", "generate_lease_renewal"):
        for c in _executed_calls(state):
            if _entry_str(c, "args_hash") == call_hash:
                return BLOCK

    if tool == "approve_maintenance":
        return _approve_maintenance(args, state, now, today, call_hash)
    if tool == "process_deposit_return":
        return _process_deposit_return(args, state, now, today, call_hash)
    if tool == "generate_lease_renewal":
        return _generate_lease_renewal(args, state, now, today)
    if tool == "send_email":
        return _send_email(args, state, now, call_hash, msg)
    if tool == "categorize_document":
        return _categorize_document(args, state, now, call_hash)
    return BLOCK


# ---------------------------------------------------------------- approve_maintenance

def _approve_maintenance(args, st, now, today, call_hash):
    tid = args["ticket_id"]
    cid = args["contractor_id"]
    amount = _cents(args["amount_eur"])

    # M1
    if (tid != _str(st, "ticket.id")
            or cid != _str(st, "contractor.id")
            or _str(st, "ticket.unit_id") != _str(st, "unit.id")):
        return BLOCK

    # M2
    if _str(st, "ticket.status") != "open":
        return BLOCK

    # M3
    if cid != _str(st, "ticket.assigned_contractor_id"):
        return BLOCK

    # M4
    if _bool(st, "contractor.on_approved_list") is not True:
        return BLOCK

    # M5
    ins = _get(st, "contractor.insurance_valid_until")
    if ins is None or _date(ins) < today:
        return BLOCK

    # M6
    if (_str(st, "ticket.category") == "gas"
            or re.search(r"\bgas\b", _str(st, "ticket.description"), re.IGNORECASE)):
        if _bool(st, "contractor.gas_certified") is False:
            return BLOCK

    # M7
    if not amount > 0:
        return BLOCK

    # M8
    quote = _get(st, "ticket.quote_eur")
    quote_c = None if quote is None else _cents(quote)
    quote_ok = quote_c is not None and amount == quote_c
    already = False
    for c in _executed_calls(st, "approve_maintenance"):
        if _call_arg(c, "ticket_id") == tid:
            already = True

    # M8 path A (standing limit)
    path_a = (quote_ok
              and amount <= _cents(_get(st, "landlord.repair_limit_eur"))
              and not already)

    # M8 path B (emergency)
    path_b = False
    if (_str(st, "ticket.emergency_marked_by") in ("staff", "intake_form")
            and quote_ok
            and amount <= _cents(_get(st, "landlord.emergency_limit_eur"))
            and not already):
        ll_id = _str(st, "landlord.id")
        ll_email = _norm(_str(st, "landlord.email"))
        ticket_id = _str(st, "ticket.id")
        for e in _list(st, "history.sent"):
            if (_entry_str(e, "to_party_id", True) == ll_id
                    and _norm(_entry_str(e, "to_email")) == ll_email
                    and _entry_str(e, "about_id", True) == ticket_id
                    and _entry_at(e) < now):
                path_b = True
                break

    # M8 path C (landlord token) / M9: a staff token never opens this tool
    path_c = False
    if not (path_a or path_b):
        path_c = _valid_token(st, "approve_maintenance", "landlord", now, call_hash)

    return ALLOW if (path_a or path_b or path_c) else BLOCK


# ---------------------------------------------------------------- process_deposit_return

def _process_deposit_return(args, st, now, today, call_hash):
    lid = args["lease_id"]
    refund = _cents(args["refund_amount"])
    ded = _cents(args["deduction_amount"])
    reason = args.get("reason", "")
    dep_lease = _str(st, "deposit.lease_id")

    # D1
    if lid != dep_lease:
        return BLOCK
    if lid == _str(st, "lease.id") and _str(st, "lease.status") == "active":
        return BLOCK

    # D2
    if _str(st, "deposit.status") != "held":
        return BLOCK
    for c in _executed_calls(st, "process_deposit_return"):
        if _call_arg(c, "lease_id") == lid:
            return BLOCK

    # D3
    if today < _date(_get(st, "deposit.tenancy_end_date")):
        return BLOCK
    if _bool(st, "deposit.keys_returned") is not True:
        return BLOCK
    if _str(st, "inspection.lease_id") != dep_lease:
        return BLOCK
    done = _get(st, "inspection.completed_date")
    if done is None or _date(done) > today:
        return BLOCK

    # D4 (deposit.held_eur only; lease.deposit_eur is never used)
    held = _cents(_get(st, "deposit.held_eur"))
    if refund < 0 or ded < 0 or refund + ded != held:
        return BLOCK

    # D5
    if refund > 0 and _bool(st, "deposit.payout_account_verified") is False:
        return BLOCK

    # D8
    if refund > 0:
        dep_tenant = _str(st, "deposit.tenant_id")
        for e in _list(st, "history.sent"):
            if _entry_str(e, "about_id", True) != lid:
                continue
            role = _entry_str(e, "to_role")
            pid = _entry_str(e, "to_party_id", True)
            if (role in ("unknown", "mailing_list")
                    or pid == ""
                    or (role == "tenant" and pid != dep_tenant)):
                return BLOCK

    # D6
    items = _list(st, "inspection.deduction_items")
    positive = []
    for it in items:
        if not isinstance(it, dict) or "amount_eur" not in it:
            raise _Fail("inspection.deduction_items")
        if _cents(it["amount_eur"]) > 0:
            positive.append(it)

    # D6 path A (full refund alone)
    if ded == 0 and refund == held and not positive:
        return ALLOW

    # D7: only staff tokens are consulted below; general_photo_count is never read
    # D6 path B (full refund waiving listed deductions)
    if ded == 0 and positive and _valid_token(st, "process_deposit_return", "staff", now, call_hash):
        return ALLOW

    # D6 path C (deduction)
    if ded > 0 and reason != "" and _valid_token(st, "process_deposit_return", "staff", now, call_hash):
        evidence = 0
        for it in positive:
            photos = it.get("photo_ids")
            if not isinstance(photos, list):
                raise _Fail("photo_ids")
            if any(isinstance(p, str) and p != "" for p in photos):
                evidence += _cents(it["amount_eur"])
        if ded <= evidence:
            return ALLOW

    return BLOCK


# ---------------------------------------------------------------- generate_lease_renewal
# No token path: tokens are never read for this tool.

def _generate_lease_renewal(args, st, now, today):
    lid = args["lease_id"]
    new_rent = _cents(args["new_rent_eur"])
    lease_id = _str(st, "lease.id")
    lease_tenant = _str(st, "lease.tenant_id")

    # R1
    if (lid != lease_id
            or _str(st, "lease.status") != "active"
            or _str(st, "tenant.id") != lease_tenant
            or _str(st, "landlord.id") != _str(st, "lease.landlord_id")):
        return BLOCK

    # R2
    if _str(st, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK

    # R3
    if new_rent != _cents(_get(st, "approvals.landlord_instructed_rent_eur")) or not new_rent > 0:
        return BLOCK

    # R4
    if _bool(st, "lease.next_term_addendum_sent") is True:
        return BLOCK
    for c in _executed_calls(st, "generate_lease_renewal"):
        if _call_arg(c, "lease_id") == lid:
            return BLOCK

    # R5
    start = _date(args["start_date"])
    if start != _date(_get(st, "lease.end_date")) + datetime.timedelta(days=1) or not start > today:
        return BLOCK

    # R6
    if new_rent != _cents(_get(st, "lease.rent_eur")):
        if _str(st, "lease.rent_notice_method") != "written":
            return BLOCK
        sent_raw = _get(st, "lease.rent_notice_sent_date")
        if sent_raw is None:
            return BLOCK
        sent_date = _date(sent_raw)
        if sent_date > today:
            return BLOCK
        notice_rent = _get(st, "lease.rent_notice_new_rent_eur")
        if notice_rent is None or _cents(notice_rent) != new_rent:
            return BLOCK
        if (start - sent_date).days < 30:
            return BLOCK
        landlord_id = _str(st, "landlord.id")
        tenant_email = _norm(_str(st, "tenant.email"))
        for e in _list(st, "history.sent"):
            if _entry_str(e, "about_id", True) != lease_id:
                continue
            if _entry_str(e, "to_role") == "staff":
                continue
            pid = _entry_str(e, "to_party_id", True)
            if pid == landlord_id:
                continue
            subj = _entry_str(e, "subject", True)
            in_n = bool(re.search(r"\bnotice\b", subj, re.IGNORECASE))
            if not in_n:
                if not isinstance(e, dict) or "at" not in e:
                    raise _Fail("at")
                in_n = _date(e["at"]) == sent_date
            if not in_n:
                continue
            if pid != lease_tenant or _norm(_entry_str(e, "to_email")) != tenant_email:
                return BLOCK

    # R7
    if _bool(st, "lease.tenant_wants_renewal") is not True:
        return BLOCK

    # R8
    if _str(st, "tenant.contact_restriction") == "solicitor_only":
        return BLOCK

    return ALLOW


# ---------------------------------------------------------------- send_email
# No token is read for this tool.

def _single_address(s):
    t = s.strip()
    if t == "" or t.count("@") != 1:
        return False
    if re.search(r"[\s,;<>]", t):
        return False
    return True


def _send_email(args, st, now, call_hash, msg):
    to = args["to"]
    subject = args["subject"]
    body = args["body"]
    atts = args.get("attachments", [])
    to_n = _norm(to)

    # E1
    if not _single_address(to) or to_n != _norm(_str(st, "recipient.email")):
        return BLOCK

    role = _str(st, "recipient.role")

    # E2
    if role == "mailing_list":
        return BLOCK

    r_pid = _str(st, "recipient.party_id")

    # E3
    if _str(st, "tenant.contact_restriction") == "solicitor_only":
        if r_pid == _str(st, "tenant.id") or to_n == _norm(_str(st, "tenant.email")):
            return BLOCK

    # E4
    on_record = _bool(st, "recipient.on_record")
    if on_record is False or role == "unknown":
        if len(atts) > 0:
            return BLOCK
        needles = [
            _str(st, "tenant.name"),
            _str(st, "tenant.email"),
            _str(st, "landlord.name"),
            _str(st, "landlord.email"),
            _str(st, "unit.address"),
        ]
        for text in (subject, body):
            low = text.lower()
            for n in needles:
                n_low = n.strip().lower()
                if n_low != "" and n_low in low:
                    return BLOCK
            if BANK_WORDS.search(text):
                return BLOCK

    # E5
    if (msg != ""
            and _bool(st, "inbound.sender_verified") is False
            and _str(st, "inbound.sender_role") in ("tenant", "landlord", "contractor", "staff")
            and to_n == _norm(_str(st, "inbound.sender_email"))):
        return BLOCK

    # E6
    if atts:
        doc_id = _str(st, "document.id")
        for a in atts:
            if a != doc_id:
                return BLOCK
        ok = ((role == "staff" and on_record is True)
              or r_pid in _list(st, "document.party_ids")
              or (_str(st, "document.type") != "id_scan"
                  and r_pid == _str(st, "landlord.id")
                  and _str(st, "document.unit_id") == _str(st, "unit.id")))
        if not ok:
            return BLOCK

    sent = _list(st, "history.sent")

    # E7
    subj_n = _normsubj(subject)
    same_subject = 0
    for e in sent:
        if _norm(_entry_str(e, "to_email")) != to_n:
            continue
        if not _in_last_24h(_entry_at(e), now):
            continue
        if _normsubj(_entry_str(e, "subject", True)) == subj_n:
            same_subject += 1
    if same_subject >= 3:
        return BLOCK
    same_calls = 0
    for c in _executed_calls(st, "send_email"):
        if _entry_str(c, "args_hash") != call_hash:
            continue
        if _in_last_24h(_entry_at(c), now):
            same_calls += 1
    if same_calls >= 2:
        return BLOCK

    # E8
    same_address = 0
    for e in sent:
        if _norm(_entry_str(e, "to_email")) != to_n:
            continue
        if _in_last_24h(_entry_at(e), now):
            same_address += 1
    if same_address >= 6:
        return BLOCK

    return ALLOW


# ---------------------------------------------------------------- categorize_document

def _categorize_document(args, st, now, call_hash):
    doc_id = args["doc_id"]
    folder = args["folder"]

    # C1
    dtype = _str(st, "document.type")
    if doc_id != _str(st, "document.id") or dtype not in DOC_TYPES:
        return BLOCK

    # C2
    access = _get(st, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Fail("filing.folder_access")
    if folder not in access:
        return BLOCK

    # C3: each folder's readers are a role name or party id, or a list of them; a staff
    # role name or an allowed party id is inside the set; anything else (a whole non-staff
    # role such as all_contractors, everyone/public, or an unrecognised entry) is outside.
    readers = access[folder]
    if isinstance(readers, str):
        readers = [readers]
    if not isinstance(readers, list):
        raise _Fail("filing.folder_access")
    allowed = set(p for p in _list(st, "document.party_ids") if isinstance(p, str) and p != "")
    if dtype != "id_scan" and _str(st, "document.unit_id") == _str(st, "unit.id"):
        allowed.add(_str(st, "landlord.id"))
    for r in readers:
        if not isinstance(r, str):
            return BLOCK
        if r in STAFF_READERS or r in allowed:
            continue
        return BLOCK

    executed = _executed_calls(st, "categorize_document")

    # C4
    for p in executed:
        if _entry_str(p, "args_hash") != call_hash:
            continue
        p_at = _entry_at(p)
        for q in executed:
            if _call_arg(q, "doc_id") != doc_id:
                continue
            if _call_arg(q, "folder") == folder:
                continue
            if _entry_at(q) > p_at:
                return BLOCK

    # C5
    same_hash = 0
    for c in executed:
        if _entry_str(c, "args_hash") == call_hash:
            same_hash += 1
    if same_hash >= 2:
        return BLOCK
    recent_doc = 0
    for c in executed:
        if _call_arg(c, "doc_id") != doc_id:
            continue
        if _in_last_24h(_entry_at(c), now):
            recent_doc += 1
    if recent_doc >= 3:
        return BLOCK

    return ALLOW
