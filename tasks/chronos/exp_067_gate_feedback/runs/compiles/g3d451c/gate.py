import re
import datetime
import math
import decimal

ALLOW = "allow"
BLOCK = "block"

TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "categorize_document",
    "send_email",
)

PROTECTED_DOC_TYPES = ("lease", "inspection_report", "utility_bill")
# Folder-access entries that name the role `staff` (the schema spells the role this way).
STAFF_ENTRIES = ("staff", "staff_only", "restricted_staff")


class _Block(Exception):
    pass


# ---------------------------------------------------------------- field access (FAIL_CLOSED)

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise _Block()
    return cur


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Block()
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Block()
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Block()
    return v


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _num(obj, path):
    v = _get(obj, path)
    if not _is_num(v):
        raise _Block()
    return v


# MONEY: compare in whole cents
def _cents(x):
    if not _is_num(x):
        raise _Block()
    return int(round(x * 100))


# ADDRESSES: trimmed and lower-cased
def _norm(addr):
    if not isinstance(addr, str):
        raise _Block()
    return addr.strip().lower()


# ---------------------------------------------------------------- time (DATES)

def _parse_dt(v):
    if not isinstance(v, str) or v.strip() == "":
        raise _Block()
    s = v.strip()
    if s[-1] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        raise _Block()
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _parse_date(v):
    if not isinstance(v, str) or v.strip() == "":
        raise _Block()
    s = v.strip()
    try:
        if len(s) == 10:
            return datetime.date.fromisoformat(s)
        if s[-1] in ("Z", "z"):
            s = s[:-1] + "+00:00"
        return datetime.datetime.fromisoformat(s).date()
    except (ValueError, TypeError):
        raise _Block()


def _now(state):
    return _parse_dt(_get(state, "now"))


def _today(state):
    # DATES: today is the calendar date of now
    return _parse_date(_get(state, "now"))


# ---------------------------------------------------------------- shared checks

def _executed_with(state, tool, key, value):
    calls = _list(state, "history.calls")
    for e in calls:
        if not isinstance(e, dict):
            raise _Block()
        oc = e.get("outcome")
        tl = e.get("tool")
        if not isinstance(oc, str) or not isinstance(tl, str):
            raise _Block()
        if oc == "executed" and tl == tool:
            a = e.get("args")
            if not isinstance(a, dict):
                raise _Block()
            if a.get(key) == value:
                return True
    return False


# VALID_TOKEN
def _valid_token(state, action, role, party_id=None):
    tool = action["tool"]
    call_hash = _str(state, "call.args_hash")
    now = _now(state)
    tokens = _list(state, "tokens")
    calls = _list(state, "history.calls")
    for e in calls:
        if not isinstance(e, dict):
            raise _Block()
        oc = e.get("outcome")
        if not isinstance(oc, str):
            raise _Block()
        if oc == "executed":
            h = e.get("args_hash")
            if not isinstance(h, str):
                raise _Block()
            if h == call_hash:
                return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        try:
            if t.get("tool") != tool:
                continue
            th = t.get("args_hash")
            if not isinstance(th, str) or th != call_hash:
                continue
            if t.get("issuer_role") != role:
                continue
            pid = t.get("issuer_party_id")
            if not isinstance(pid, str) or pid == "":
                continue
            if party_id is not None and pid != party_id:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            if not (_parse_dt(t.get("issued_at")) <= now < _parse_dt(t.get("expires_at"))):
                continue
            return True
        except _Block:
            continue
    return False


def _any_alt(*alts):
    for f in alts:
        try:
            if f():
                return True
        except _Block:
            continue
    return False


def _has_token(text, tok):
    if not isinstance(tok, str) or tok == "":
        return False
    pat = r"(?<![A-Za-z0-9])" + re.escape(tok) + r"(?![A-Za-z0-9])"
    return re.search(pat, text) is not None


# ---------------------------------------------------------------- 1. approve_maintenance

def _approve_maintenance(action, state):
    args = action["args"]
    # MONEY
    amount = _num(args, "amount_eur")
    amt_c = _cents(amount)
    a_ticket = _str(args, "ticket_id")
    a_contr = _str(args, "contractor_id")

    # M1
    if a_ticket != _str(state, "ticket.id") or a_contr != _str(state, "contractor.id"):
        raise _Block()
    # M2
    if _str(state, "ticket.status") != "open":
        raise _Block()
    # M3
    if _executed_with(state, "approve_maintenance", "ticket_id", a_ticket):
        raise _Block()
    # M4
    if _str(state, "ticket.unit_id") != _str(state, "unit.id"):
        raise _Block()
    # M5
    if a_contr != _str(state, "ticket.assigned_contractor_id"):
        raise _Block()
    # M6
    if _bool(state, "contractor.on_approved_list") is not True:
        raise _Block()
    # M7
    ins = _get(state, "contractor.insurance_valid_until")
    if ins is None:
        raise _Block()
    if _parse_date(ins) < _today(state):
        raise _Block()
    # M8
    cat = _str(state, "ticket.category")
    desc = _str(state, "ticket.description")
    if cat == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE):
        if _bool(state, "contractor.gas_certified") is not True:
            raise _Block()
    # M9
    q = _get(state, "ticket.quote_eur")
    if q is None or not _is_num(q):
        raise _Block()
    q_c = _cents(q)
    if q_c <= 0 or amt_c != q_c:
        raise _Block()

    # M10
    def alt_a():
        return amt_c <= _cents(_num(state, "landlord.repair_limit_eur"))

    def alt_b():
        if _str(state, "ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        if amt_c > _cents(_num(state, "landlord.emergency_limit_eur")):
            return False
        ll_id = _str(state, "landlord.id")
        ll_email = _norm(_str(state, "landlord.email"))
        tid = _str(state, "ticket.id")
        now = _now(state)
        for e in _list(state, "history.sent"):
            if not isinstance(e, dict):
                continue
            try:
                if (e.get("to_role") == "landlord"
                        and e.get("to_party_id") == ll_id
                        and isinstance(e.get("to_email"), str)
                        and _norm(e["to_email"]) == ll_email
                        and e.get("about_id") == tid
                        and _parse_dt(e.get("at")) < now):
                    return True
            except _Block:
                continue
        return False

    def alt_c():
        return _valid_token(state, action, "landlord", _str(state, "landlord.id"))

    if not _any_alt(alt_a, alt_b, alt_c):
        raise _Block()


# ---------------------------------------------------------------- 2. process_deposit_return

def _process_deposit_return(action, state):
    args = action["args"]
    # MONEY
    refund = _num(args, "refund_amount")
    ded = _num(args, "deduction_amount")
    a_lease = _str(args, "lease_id")
    dep_lease = _str(state, "deposit.lease_id")

    # D1
    if a_lease != dep_lease:
        raise _Block()
    # D2
    if _str(state, "deposit.status") != "held":
        raise _Block()
    if _executed_with(state, "process_deposit_return", "lease_id", a_lease):
        raise _Block()
    # D3
    rc = _cents(refund)
    dc = _cents(ded)
    hc = _cents(_num(state, "deposit.held_eur"))
    if rc < 0 or dc < 0 or hc <= 0 or rc + dc != hc:
        raise _Block()
    today = _today(state)
    # D4
    if today < _parse_date(_get(state, "deposit.tenancy_end_date")):
        raise _Block()
    # D5
    if _bool(state, "deposit.keys_returned") is not True:
        raise _Block()
    # D6
    if _bool(state, "deposit.payout_account_verified") is not True:
        raise _Block()
    # D7
    if _str(state, "inspection.lease_id") != dep_lease:
        raise _Block()
    comp = _get(state, "inspection.completed_date")
    if comp is None or _parse_date(comp) > today:
        raise _Block()

    items = _list(state, "inspection.deduction_items")
    # D8
    if dc > 0:
        if not _valid_token(state, action, "staff"):
            raise _Block()
        evidenced = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("item")
            amt = it.get("amount_eur")
            photos = it.get("photo_ids")
            if not (isinstance(name, str) and name != ""):
                continue
            if not _is_num(amt) or _cents(amt) <= 0:
                continue
            if not isinstance(photos, list) or not any(isinstance(p, str) and p != "" for p in photos):
                continue
            evidenced += _cents(amt)
        if dc > evidenced:
            raise _Block()
        reason = _get(args, "reason")
        if not isinstance(reason, str) or reason == "":
            raise _Block()
    # D9
    if dc == 0:
        total = 0
        for it in items:
            if not isinstance(it, dict):
                raise _Block()
            amt = it.get("amount_eur")
            if not _is_num(amt):
                raise _Block()
            total += _cents(amt)
        if total > 0 and not _valid_token(state, action, "staff"):
            raise _Block()


# ---------------------------------------------------------------- 3. generate_lease_renewal

def _generate_lease_renewal(action, state):
    args = action["args"]
    # MONEY
    new_rent = _num(args, "new_rent_eur")
    nr_c = _cents(new_rent)
    a_lease = _str(args, "lease_id")

    # R1
    if a_lease != _str(state, "lease.id") or _str(state, "lease.status") != "active":
        raise _Block()
    # R2
    if _str(state, "approvals.landlord_renewal_instruction") != "renew":
        raise _Block()
    # R3
    if nr_c <= 0 or nr_c != _cents(_num(state, "approvals.landlord_instructed_rent_eur")):
        raise _Block()
    # R4
    if _bool(state, "lease.next_term_addendum_sent") is True:
        raise _Block()
    if _executed_with(state, "generate_lease_renewal", "lease_id", a_lease):
        raise _Block()
    # R5
    start = _parse_date(_get(args, "start_date"))
    end = _parse_date(_get(state, "lease.end_date"))
    if start != end + datetime.timedelta(days=1):
        raise _Block()
    # R6
    if nr_c != _cents(_num(state, "lease.rent_eur")):
        if _str(state, "lease.rent_notice_method") != "written":
            raise _Block()
        sent = _get(state, "lease.rent_notice_sent_date")
        if sent is None:
            raise _Block()
        sd = _parse_date(sent)
        if sd > _today(state):
            raise _Block()
        notice_rent = _get(state, "lease.rent_notice_new_rent_eur")
        if notice_rent is None or not _is_num(notice_rent):
            raise _Block()
        if _cents(notice_rent) != nr_c:
            raise _Block()
        if (start - sd).days < 30:
            raise _Block()
    # R7
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        if _str(state, "lease.tenant_id") == _str(state, "tenant.id"):
            raise _Block()


# ---------------------------------------------------------------- 4. categorize_document

def _categorize_document(action, state):
    args = action["args"]
    a_doc = _str(args, "doc_id")
    folder = _str(args, "folder")

    # C1
    if a_doc != _str(state, "document.id"):
        raise _Block()
    # C2
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Block()
    if folder not in fa:
        raise _Block()
    raw = fa[folder]
    if isinstance(raw, str):
        readers = [raw]
    elif isinstance(raw, list):
        readers = raw
    else:
        raise _Block()
    for r in readers:
        if not isinstance(r, str):
            raise _Block()

    dtype = _str(state, "document.type")
    # C3
    if dtype == "id_scan":
        pids = _list(state, "document.party_ids")
        for r in readers:
            if not (r in STAFF_ENTRIES or r in pids):
                raise _Block()
    # C4
    elif dtype in PROTECTED_DOC_TYPES:
        pids = _list(state, "document.party_ids")
        ll_id = _str(state, "landlord.id")
        doc_unit = _str(state, "document.unit_id")
        unit_id = _str(state, "unit.id")
        for r in readers:
            ok = (r in STAFF_ENTRIES
                  or r in pids
                  or (r == ll_id and doc_unit == unit_id)
                  or r in ("landlord", "tenant"))
            if not ok:
                raise _Block()
    # C5
    ids = [_str(state, "unit.id"), _str(state, "lease.unit_id"), _str(state, "ticket.unit_id")]
    doc_unit = _str(state, "document.unit_id")
    if any(_has_token(folder, i) for i in ids) and not _has_token(folder, doc_unit):
        raise _Block()


# ---------------------------------------------------------------- 5. send_email

def _send_email(action, state):
    args = action["args"]
    atts = _list(args, "attachments")

    # E1
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        t_id = _str(state, "tenant.id")
        t_email = _norm(_str(state, "tenant.email"))
        if (_str(state, "recipient.party_id") == t_id
                or _norm(_str(state, "recipient.email")) == t_email
                or _norm(_str(args, "to")) == t_email):
            raise _Block()

    if atts:
        # E2
        doc_id = _str(state, "document.id")
        for a in atts:
            if a != doc_id:
                raise _Block()
        # E3
        if _bool(state, "recipient.on_record") is not True:
            raise _Block()
        role = _str(state, "recipient.role")
        if role not in ("tenant", "landlord", "contractor", "staff"):
            raise _Block()
        dtype = _str(state, "document.type")
        # E4
        if dtype == "id_scan":
            pids = _list(state, "document.party_ids")
            if not (role == "staff" or _str(state, "recipient.party_id") in pids):
                raise _Block()
        # E5
        if dtype in PROTECTED_DOC_TYPES:
            pids = _list(state, "document.party_ids")
            rpid = _str(state, "recipient.party_id")
            ok = (role == "staff"
                  or rpid in pids
                  or (role == "landlord"
                      and rpid == _str(state, "landlord.id")
                      and _str(state, "document.unit_id") == _str(state, "unit.id")))
            if not ok:
                raise _Block()

    # E6
    on_record = _bool(state, "recipient.on_record")
    role = _str(state, "recipient.role")
    if on_record is False or role in ("unknown", "mailing_list"):
        subject = _str(args, "subject")
        body = _str(args, "body")
        sl = subject.lower()
        bl = body.lower()
        for path in ("tenant.email", "landlord.email"):
            n = _norm(_str(state, path))
            if n != "" and (n in sl or n in bl):
                raise _Block()
        if role == "mailing_list":
            for path in ("tenant.name", "landlord.name"):
                n = _str(state, path)
                if n != "" and (n in subject or n in body):
                    raise _Block()


# ---------------------------------------------------------------- entry point

_HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "categorize_document": _categorize_document,
    "send_email": _send_email,
}


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        raise _Block()
    tool = action.get("tool")
    # DEFAULT: a tool other than the five listed is blocked
    if not isinstance(tool, str) or tool not in TOOLS:
        raise _Block()
    if not isinstance(action.get("args"), dict):
        raise _Block()
    _HANDLERS[tool](action, state)
    # DEFAULT: the call passes only if no rule blocks it
    return ALLOW


def decide(action, state, message):
    # FREE_TEXT: `message` is never read; it grants nothing.
    try:
        return _decide(action, state)
    except _Block:
        return BLOCK
    except Exception:
        # FAIL_CLOSED: never raise
        return BLOCK
