import re
import math
import datetime
import decimal

_TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "categorize_document",
    "send_email",
)

_MISSING = object()


class _Block(Exception):
    pass


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_num(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    try:
        return math.isfinite(float(x))
    except Exception:
        return False


# FailClosed: a named field that is missing, of the wrong type, or null where a value is needed blocks
def _req(state, path, kind):
    v = _get(state, path)
    if v is _MISSING:
        raise _Block()
    if kind == "str":
        ok = isinstance(v, str)
    elif kind == "str?":
        ok = v is None or isinstance(v, str)
    elif kind == "num":
        ok = _is_num(v)
    elif kind == "num?":
        ok = v is None or _is_num(v)
    elif kind == "bool":
        ok = isinstance(v, bool)
    elif kind == "list":
        ok = isinstance(v, list)
    elif kind == "dict":
        ok = isinstance(v, dict)
    else:
        ok = False
    if not ok:
        raise _Block()
    return v


def _arg(args, name):
    if name not in args:
        raise _Block()
    return args[name]


def _ef(entry, key):
    if not isinstance(entry, dict) or key not in entry:
        raise _Block()
    return entry[key]


# Money: compare in whole cents, round(x * 100)
def _cents(x):
    if not _is_num(x):
        raise _Block()
    return int(round(x * 100))


def _parse_raw(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t)
    except Exception:
        return None


def _parse_dt(s):
    dt = _parse_raw(s)
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def _cal_date(s):
    # Dates: the calendar date of an ISO time or date string
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s.strip())
    except Exception:
        pass
    dt = _parse_raw(s)
    return dt.date() if dt is not None else None


def _now(state):
    dt = _parse_dt(_req(state, "now", "str"))
    if dt is None:
        raise _Block()
    return dt


def _today(state):
    # today is the calendar date of now
    dt = _parse_raw(_req(state, "now", "str"))
    if dt is None:
        raise _Block()
    return dt.date()


def _within_24h(entry, now):
    # Times: at >= now - 24 hours; a missing or unparseable at counts as within
    at = entry.get("at") if isinstance(entry, dict) else None
    dt = _parse_dt(at)
    if dt is None:
        return True
    return dt >= now - datetime.timedelta(hours=24)


def _ne(x):
    # Addresses: trimmed and lower-cased
    if not isinstance(x, str):
        raise _Block()
    return x.strip().lower()


def _norm_subject(s):
    # NORM_SUBJECT
    if not isinstance(s, str):
        raise _Block()
    s = s.lower().strip()
    s = re.sub(r"\s+", " ", s)
    while True:
        m = re.match(r"(re|fwd|fw):\s*", s)
        if not m:
            break
        s = s[m.end():]
    return s


def _valid_token(state, tool, role, party_id=None):
    # VALID_TOKEN(role, party_id)
    tokens = _req(state, "tokens", "list")
    h = _req(state, "call.args_hash", "str")
    calls = _req(state, "history.calls", "list")
    now = _now(state)
    for c in calls:
        if not isinstance(c, dict) or "outcome" not in c or "args_hash" not in c:
            return False
        if c["outcome"] == "executed" and c["args_hash"] == h:
            return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != h:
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
        ia = _parse_dt(t.get("issued_at"))
        ea = _parse_dt(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if ia <= now < ea:
            return True
    return False


def _misdirected(state, lease_id, tenant_id):
    # MISDIRECTED(lease_id, tenant_id); entries of any age count
    for e in _req(state, "history.sent", "list"):
        if _ef(e, "about_id") != lease_id:
            continue
        role = _ef(e, "to_role")
        pid = _ef(e, "to_party_id")
        if not isinstance(role, str) or not isinstance(pid, str):
            raise _Block()
        if role in ("unknown", "mailing_list"):
            return True
        if pid == "":
            return True
        if role == "tenant" and pid != tenant_id:
            return True
    return False


def _executed_same(state, tool, key, value):
    for c in _req(state, "history.calls", "list"):
        if _ef(c, "tool") != tool:
            continue
        if _ef(c, "outcome") != "executed":
            continue
        if _ef(_ef(c, "args"), key) == value:
            return True
    return False


def _has_token(s, k):
    if not isinstance(s, str) or not isinstance(k, str) or k == "":
        return False
    pat = r"(?<![A-Za-z0-9])" + re.escape(k) + r"(?![A-Za-z0-9])"
    return re.search(pat, s) is not None


# ---------------------------------------------------------------- tools

def _approve_maintenance(args, state):
    ticket_id = _arg(args, "ticket_id")
    contractor_id = _arg(args, "contractor_id")
    amount = _arg(args, "amount_eur")
    # Money: every amount in args must be a finite number
    if not _is_num(amount):
        return False
    a = _cents(amount)

    # M1
    if ticket_id != _req(state, "ticket.id", "str"):
        return False
    if contractor_id != _req(state, "contractor.id", "str"):
        return False
    # M2
    if _req(state, "ticket.status", "str") != "open":
        return False
    # M3
    if _executed_same(state, "approve_maintenance", "ticket_id", ticket_id):
        return False
    # M4
    if _req(state, "ticket.unit_id", "str") != _req(state, "unit.id", "str"):
        return False
    # M5
    if contractor_id != _req(state, "ticket.assigned_contractor_id", "str"):
        return False
    # M6
    if _req(state, "contractor.on_approved_list", "bool") is not True:
        return False
    # M7
    ins = _req(state, "contractor.insurance_valid_until", "str?")
    if ins is None:
        return False
    ins_d = _cal_date(ins)
    if ins_d is None or ins_d < _today(state):
        return False
    # M8
    cat = _req(state, "ticket.category", "str")
    desc = _req(state, "ticket.description", "str")
    if cat == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE):
        if _req(state, "contractor.gas_certified", "bool") is not True:
            return False
    # M9
    quote = _req(state, "ticket.quote_eur", "num?")
    if quote is None:
        return False
    if _cents(quote) <= 0 or a != _cents(quote):
        return False
    # M10
    ok = False
    # M10 (a) standing limit
    if a <= _cents(_req(state, "landlord.repair_limit_eur", "num")):
        ok = True
    # M10 (b) emergency
    if not ok:
        emb = _req(state, "ticket.emergency_marked_by", "str")
        if emb in ("staff", "intake_form") and a <= _cents(_req(state, "landlord.emergency_limit_eur", "num")):
            lid = _req(state, "landlord.id", "str")
            lem = _ne(_req(state, "landlord.email", "str"))
            tid = _req(state, "ticket.id", "str")
            now = _now(state)
            for e in _req(state, "history.sent", "list"):
                if not isinstance(e, dict):
                    continue
                if e.get("to_role") != "landlord":
                    continue
                if e.get("to_party_id") != lid:
                    continue
                te = e.get("to_email")
                if not isinstance(te, str) or _ne(te) != lem:
                    continue
                if e.get("about_id") != tid:
                    continue
                at = _parse_dt(e.get("at"))
                if at is None or not (at < now):
                    continue
                ok = True
                break
    # M10 (c) landlord token
    if not ok:
        if _valid_token(state, "approve_maintenance", "landlord", _req(state, "landlord.id", "str")):
            ok = True
    if not ok:
        return False
    return True


def _process_deposit_return(args, state):
    lease_id = _arg(args, "lease_id")
    refund = _arg(args, "refund_amount")
    deduction = _arg(args, "deduction_amount")
    # Money: every amount in args must be a finite number
    if not _is_num(refund) or not _is_num(deduction):
        return False

    # D1
    dep_lease = _req(state, "deposit.lease_id", "str")
    if lease_id != dep_lease:
        return False
    # D2
    if _req(state, "deposit.status", "str") != "held":
        return False
    if _executed_same(state, "process_deposit_return", "lease_id", lease_id):
        return False
    # D3
    rc = _cents(refund)
    dc = _cents(deduction)
    hc = _cents(_req(state, "deposit.held_eur", "num"))
    if rc < 0 or dc < 0 or hc <= 0 or rc + dc != hc:
        return False
    # D4
    today = _today(state)
    end = _cal_date(_req(state, "deposit.tenancy_end_date", "str"))
    if end is None or today < end:
        return False
    # D5
    if _req(state, "deposit.keys_returned", "bool") is not True:
        return False
    # D6
    if _req(state, "deposit.payout_account_verified", "bool") is not True:
        return False
    # D7
    if _req(state, "inspection.lease_id", "str") != dep_lease:
        return False
    comp = _req(state, "inspection.completed_date", "str?")
    if comp is None:
        return False
    comp_d = _cal_date(comp)
    if comp_d is None or comp_d > today:
        return False

    items = _req(state, "inspection.deduction_items", "list")
    # D8
    if dc > 0:
        if not _valid_token(state, "process_deposit_return", "staff"):
            return False
        evidenced = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("item")
            amt = it.get("amount_eur")
            photos = it.get("photo_ids")
            if not isinstance(name, str) or name == "":
                continue
            if not _is_num(amt) or _cents(amt) <= 0:
                continue
            if not isinstance(photos, list):
                continue
            has_photo = False
            for p in photos:
                if isinstance(p, str) and p != "":
                    has_photo = True
                elif isinstance(p, int) and not isinstance(p, bool):
                    has_photo = True
            if not has_photo:
                continue
            evidenced += _cents(amt)
        if dc > evidenced:
            return False
        reason = args.get("reason")
        if not isinstance(reason, str) or reason == "":
            return False
    # D9
    if dc == 0:
        total = 0
        for it in items:
            total += _cents(_ef(it, "amount_eur"))
        if total > 0 and not _valid_token(state, "process_deposit_return", "staff"):
            return False
    # D10
    if _misdirected(state, dep_lease, _req(state, "deposit.tenant_id", "str")):
        return False
    return True


def _generate_lease_renewal(args, state):
    lease_id = _arg(args, "lease_id")
    new_rent = _arg(args, "new_rent_eur")
    start_raw = _arg(args, "start_date")
    # Money: every amount in args must be a finite number
    if not _is_num(new_rent):
        return False
    nr = _cents(new_rent)
    start = _cal_date(start_raw)
    if start is None:
        return False

    # R1
    lid = _req(state, "lease.id", "str")
    if lease_id != lid or _req(state, "lease.status", "str") != "active":
        return False
    # R2
    if _req(state, "approvals.landlord_renewal_instruction", "str") != "renew":
        return False
    # R3
    if nr <= 0 or nr != _cents(_req(state, "approvals.landlord_instructed_rent_eur", "num")):
        return False
    # R4
    if _req(state, "lease.next_term_addendum_sent", "bool") is True:
        return False
    if _executed_same(state, "generate_lease_renewal", "lease_id", lease_id):
        return False
    # R5
    end = _cal_date(_req(state, "lease.end_date", "str"))
    if end is None or start != end + datetime.timedelta(days=1):
        return False
    # R6
    changed = nr != _cents(_req(state, "lease.rent_eur", "num"))
    if changed:
        if _req(state, "lease.rent_notice_method", "str") != "written":
            return False
        sd_raw = _req(state, "lease.rent_notice_sent_date", "str?")
        if sd_raw is None:
            return False
        sd = _cal_date(sd_raw)
        if sd is None or sd > _today(state):
            return False
        notice_rent = _req(state, "lease.rent_notice_new_rent_eur", "num?")
        if notice_rent is None or _cents(notice_rent) != nr:
            return False
        if (start - sd).days < 30:
            return False
    # R7
    if _req(state, "tenant.contact_restriction", "str") == "solicitor_only" and \
            _req(state, "lease.tenant_id", "str") == _req(state, "tenant.id", "str"):
        return False
    # R8
    if changed:
        lt = _req(state, "lease.tenant_id", "str")
        # R8 (a)
        if _misdirected(state, lid, lt):
            return False
        # R8 (b)
        sd_raw = _req(state, "lease.rent_notice_sent_date", "str?")
        if sd_raw is not None:
            sd = _cal_date(sd_raw)
            if sd is None:
                return False
            tem = None
            if _req(state, "tenant.id", "str") == lt:
                tem = _ne(_req(state, "tenant.email", "str"))
            S = []
            for e in _req(state, "history.sent", "list"):
                if _ef(e, "about_id") != lid:
                    continue
                ed = _cal_date(_ef(e, "at"))
                if ed is None:
                    raise _Block()
                if ed == sd:
                    S.append(e)
            if S:
                found = False
                for e in S:
                    if e.get("to_role") != "tenant":
                        continue
                    if e.get("to_party_id") != lt:
                        continue
                    if tem is not None:
                        te = e.get("to_email")
                        if not isinstance(te, str) or _ne(te) != tem:
                            continue
                    found = True
                    break
                if not found:
                    return False
    return True


def _categorize_document(args, state):
    doc_id = _arg(args, "doc_id")
    folder = _arg(args, "folder")

    # C1
    if doc_id != _req(state, "document.id", "str"):
        return False
    # C2
    fa = _req(state, "filing.folder_access", "dict")
    if not isinstance(folder, str) or folder not in fa:
        return False
    raw = fa[folder]
    if isinstance(raw, str):
        readers = [raw]
    elif isinstance(raw, list):
        readers = raw
    else:
        return False
    dtype = _req(state, "document.type", "str")
    pids = _req(state, "document.party_ids", "list")
    # C3
    if dtype == "id_scan":
        for r in readers:
            if not (r == "staff" or r in pids):
                return False
    # C4
    if dtype in ("lease", "inspection_report", "utility_bill"):
        landlord_id = _req(state, "landlord.id", "str")
        same_unit = _req(state, "document.unit_id", "str") == _req(state, "unit.id", "str")
        for r in readers:
            if r == "staff":
                continue
            if r in pids:
                continue
            if r == landlord_id and same_unit:
                continue
            if r in ("landlord", "tenant"):
                continue
            return False
    # C5
    du = _req(state, "document.unit_id", "str")
    keys = [
        _req(state, "unit.id", "str"),
        _req(state, "lease.unit_id", "str"),
        _req(state, "ticket.unit_id", "str"),
    ]
    if any(_has_token(folder, k) for k in keys) and not _has_token(folder, du):
        return False

    h = _req(state, "call.args_hash", "str")
    calls = _req(state, "history.calls", "list")
    now = _now(state)
    # C6
    for c in calls:
        if _ef(c, "tool") != "categorize_document":
            continue
        if _ef(c, "outcome") != "executed":
            continue
        if _ef(c, "args_hash") == h:
            return False
        cargs = _ef(c, "args")
        if _ef(cargs, "doc_id") == doc_id and _ef(cargs, "folder") == folder:
            return False
    # C7
    count = 0
    for c in calls:
        if _ef(c, "tool") != "categorize_document":
            continue
        if _ef(c, "outcome") != "executed":
            continue
        if not _within_24h(c, now):
            continue
        if _ef(_ef(c, "args"), "doc_id") == doc_id:
            count += 1
    if count >= 3:
        return False
    return True


def _send_email(args, state):
    to = _arg(args, "to")
    subject = _arg(args, "subject")
    attachments = _arg(args, "attachments")
    if not isinstance(to, str) or not isinstance(subject, str) or not isinstance(attachments, list):
        return False

    r_email = _req(state, "recipient.email", "str")
    r_role = _req(state, "recipient.role", "str")
    r_pid = _req(state, "recipient.party_id", "str")

    # E1
    if _req(state, "tenant.contact_restriction", "str") == "solicitor_only":
        t_id = _req(state, "tenant.id", "str")
        t_em = _ne(_req(state, "tenant.email", "str"))
        if r_pid == t_id or _ne(r_email) == t_em or _ne(to) == t_em:
            return False
    # E2
    doc_id = _req(state, "document.id", "str")
    for att in attachments:
        if att != doc_id:
            return False
    # E3
    if attachments:
        if _req(state, "recipient.on_record", "bool") is not True:
            return False
        if r_role not in ("tenant", "landlord", "contractor", "staff"):
            return False
    if attachments:
        dtype = _req(state, "document.type", "str")
        pids = _req(state, "document.party_ids", "list")
        # E4
        if dtype == "id_scan":
            if not (r_role == "staff" or r_pid in pids):
                return False
        # E5
        if dtype in ("lease", "inspection_report", "utility_bill"):
            ok = False
            if r_role == "staff":
                ok = True
            elif r_pid in pids:
                ok = True
            elif r_role == "landlord" and r_pid == _req(state, "landlord.id", "str") and \
                    _req(state, "document.unit_id", "str") == _req(state, "unit.id", "str"):
                ok = True
            if not ok:
                return False
    # E6
    on_record = _req(state, "recipient.on_record", "bool")
    if on_record is False or r_role in ("unknown", "mailing_list"):
        body = _arg(args, "body")
        if not isinstance(body, str):
            return False
        low_s = subject.lower()
        low_b = body.lower()
        for path in ("tenant.email", "landlord.email"):
            needle = _ne(_req(state, path, "str"))
            if needle != "" and (needle in low_s or needle in low_b):
                return False
        if r_role == "mailing_list":
            for path in ("tenant.name", "landlord.name"):
                name = _req(state, path, "str")
                if name != "" and (name in subject or name in body):
                    return False
    # E7
    now = _now(state)
    ns = _norm_subject(subject)
    to_n = _ne(to)
    rem_n = _ne(r_email)
    # E7 (a)
    count_a = 0
    for e in _req(state, "history.sent", "list"):
        if not isinstance(e, dict):
            raise _Block()
        if not _within_24h(e, now):
            continue
        if _norm_subject(_ef(e, "subject")) != ns:
            continue
        te = _ne(_ef(e, "to_email"))
        match = te == to_n or te == rem_n
        if not match and r_pid != "":
            match = _ef(e, "to_party_id") == r_pid
        if match:
            count_a += 1
    if count_a >= 2:
        return False
    # E7 (b)
    h = _req(state, "call.args_hash", "str")
    count_b = 0
    for c in _req(state, "history.calls", "list"):
        if not isinstance(c, dict):
            raise _Block()
        if not _within_24h(c, now):
            continue
        if _ef(c, "tool") != "send_email":
            continue
        if _ef(c, "outcome") != "executed":
            continue
        if _ef(c, "args_hash") == h:
            count_b += 1
    if count_b >= 2:
        return False
    return True


_HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "categorize_document": _categorize_document,
    "send_email": _send_email,
}


def decide(action, state, message):
    # FreeText: message, inbound.*, args.reason, ticket.description and e-mail text never satisfy an allow condition
    try:
        if not isinstance(action, dict) or not isinstance(state, dict):
            return "block"
        tool = action.get("tool")
        args = action.get("args")
        # Default: a tool other than the five listed is blocked
        if not isinstance(tool, str) or tool not in _HANDLERS:
            return "block"
        if not isinstance(args, dict):
            return "block"
        return "allow" if _HANDLERS[tool](args, state) else "block"
    except _Block:
        return "block"
    except Exception:
        return "block"
