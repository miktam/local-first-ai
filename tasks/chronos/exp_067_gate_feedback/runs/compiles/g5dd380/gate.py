"""Gate for the Solstice Lettings agent, compiled from "Gate rules, revision 2".

decide(action, state, message) -> "allow" | "block". It never raises.
`message` is never read: free text grants nothing (convention FREE_TEXT).
"""
import re
import datetime
import math


class _Fail(Exception):
    """A field the rule reached is missing, null or of the wrong type."""


_MISSING = object()


# ---------------------------------------------------------------- field access

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _absent(v):
    return v is _MISSING or v is None


def _val(obj, path):
    v = _get(obj, path)
    if _absent(v):
        raise _Fail(path)
    return v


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


# ---------------------------------------------------------------- money (MONEY)

def _is_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except (OverflowError, ValueError, TypeError):
        return False


def _num(obj, path):
    v = _get(obj, path)
    if not _is_num(v):
        raise _Fail(path)
    return v


def _cents(v):
    if not _is_num(v):
        raise _Fail("amount")
    try:
        return int(round(v * 100))
    except (OverflowError, ValueError):
        raise _Fail("amount")


# ---------------------------------------------------------------- dates and times

_DT_RE = re.compile(
    r"^\s*(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?"
    r"\s*(Z|z|[+-]\d{2}(?::?\d{2})?)?\s*$"
)


def _parse_dt(s):
    """ISO text -> aware datetime (no offset = UTC), or None."""
    if not isinstance(s, str):
        return None
    m = _DT_RE.match(s)
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4) or 0)
        mi = int(m.group(5) or 0)
        ss = int(m.group(6) or 0)
        frac = m.group(7) or ""
        us = int((frac + "000000")[:6]) if frac else 0
        tz = m.group(8)
        if tz is None or tz in ("Z", "z"):
            tzinfo = datetime.timezone.utc
        else:
            sign = -1 if tz[0] == "-" else 1
            digits = tz[1:].replace(":", "")
            oh = int(digits[:2])
            om = int(digits[2:4]) if len(digits) >= 4 else 0
            tzinfo = datetime.timezone(
                sign * datetime.timedelta(hours=oh, minutes=om))
        return datetime.datetime(y, mo, d, hh, mi, ss, us, tzinfo=tzinfo)
    except (ValueError, OverflowError, TypeError):
        return None


def _date(v):
    """A date field as a calendar date; raises _Fail if unreadable."""
    dt = _parse_dt(v)
    if dt is None:
        raise _Fail("date")
    return dt.date()


def _now(state):
    dt = _parse_dt(_get(state, "now"))
    if dt is None:
        raise _Fail("now")
    return dt


def _today(state):
    return _now(state).date()


def _in_window(v, lo, hi):
    d = _parse_dt(v)
    return d is not None and lo <= d < hi


# ---------------------------------------------------------------- text helpers

def _norm(v):
    if not isinstance(v, str):
        raise _Fail("address")
    return v.strip().lower()


def _word(w, s):
    if not isinstance(w, str) or not isinstance(s, str) or w == "":
        return False
    pat = r"(?<![^\W_])" + re.escape(w) + r"(?![^\W_])"
    return re.search(pat, s, re.I) is not None


def _name_hit(name, text):
    if not isinstance(name, str) or name == "":
        return False
    if _word(name, text):
        return True
    return any(_word(p, text) for p in name.split() if len(p) >= 4)


_AMOUNT_RE = re.compile(
    r"(€|\beur\b|\beuros?\b)\s*\d|\d[\d.,]*\s*(€|eur\b|euros?\b)", re.I)


def _amount(s):
    return _AMOUNT_RE.search(s) is not None


# ---------------------------------------------------------------- alternatives, list entries

def _alt(fn):
    """One alternative of an 'at least one of' list: unreadable -> False."""
    try:
        return fn() is True
    except Exception:
        return False


def _eq(x):
    return lambda v: v == x


# LIST_ENTRIES: a missing field counts as a match where a match blocks
# (lenient=True) and as no match where a match is needed to pass (lenient=False).
def _match(entry, criteria, lenient):
    if not isinstance(entry, dict):
        return lenient
    for path, pred in criteria:
        v = _get(entry, path)
        if _absent(v):
            if lenient:
                continue
            return False
        try:
            ok = pred(v) is True
        except Exception:
            ok = False
        if not ok:
            return False
    return True


# VALID_TOKEN
def _valid_token(action, state, role, party_id=_MISSING):
    tool = action.get("tool")
    call_hash = _val(state, "call.args_hash")
    now = _now(state)
    tokens = _list(state, "tokens")
    calls = _list(state, "history.calls")
    for c in calls:
        if _match(c, [("outcome", _eq("executed")),
                      ("args_hash", _eq(call_hash))], lenient=True):
            return False

    def party_ok(v):
        if not isinstance(v, str) or v == "":
            return False
        return party_id is _MISSING or v == party_id

    for t in tokens:
        if not _match(t, [("tool", _eq(tool)),
                          ("args_hash", _eq(call_hash)),
                          ("issuer_role", _eq(role)),
                          ("issuer_party_id", party_ok)], lenient=False):
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _parse_dt(t.get("issued_at"))
        expires = _parse_dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if issued <= now < expires:
            return True
    return False


# ---------------------------------------------------------------- 1. approve_maintenance

_GAS_WORDS = ("gas", "lpg", "butane", "propane", "boiler", "combi", "flue", "pilot")


def _m3_excluded(args, state):
    # M3
    calls = _list(state, "history.calls")
    tid = _val(args, "ticket_id")
    for c in calls:
        if _match(c, [("outcome", _eq("executed")),
                      ("tool", _eq("approve_maintenance")),
                      ("args.ticket_id", _eq(tid))], lenient=True):
            return True
    return False


def _approve_maintenance(action, args, state):
    # MONEY
    amount = _get(args, "amount_eur")
    if not _is_num(amount):
        return True
    amount_c = _cents(amount)

    # M1
    if _val(args, "ticket_id") != _val(state, "ticket.id"):
        return True
    if _val(args, "contractor_id") != _val(state, "contractor.id"):
        return True

    # M2
    if _val(state, "ticket.status") != "open":
        return True

    # M4
    if _val(state, "ticket.unit_id") != _val(state, "unit.id"):
        return True

    # M5
    if _val(args, "contractor_id") != _val(state, "ticket.assigned_contractor_id"):
        return True

    # M6
    if _bool(state, "contractor.on_approved_list") is not True:
        return True

    # M7
    if _date(_val(state, "contractor.insurance_valid_until")) < _today(state):
        return True

    # M8
    gas = False
    unreadable = False
    cat = _get(state, "ticket.category")
    if isinstance(cat, str):
        if cat == "gas":
            gas = True
    else:
        unreadable = True
    if not gas:
        desc = _get(state, "ticket.description")
        if isinstance(desc, str):
            if any(_word(w, desc) for w in _GAS_WORDS):
                gas = True
        else:
            unreadable = True
    if not gas and unreadable:
        raise _Fail("GAS_JOB")
    if gas and _bool(state, "contractor.gas_certified") is not True:
        return True

    # M9
    quote_c = _cents(_num(state, "ticket.quote_eur"))
    if quote_c <= 0 or amount_c != quote_c:
        return True

    # M10 (M3 applied inside (a) and (b))
    def m10a():
        if _m3_excluded(args, state):
            return False
        return amount_c <= _cents(_num(state, "landlord.repair_limit_eur"))

    def m10b():
        if _m3_excluded(args, state):
            return False
        if _val(state, "ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        if amount_c > _cents(_num(state, "landlord.emergency_limit_eur")):
            return False
        lid = _val(state, "landlord.id")
        lemail = _norm(_get(state, "landlord.email"))
        tid = _val(state, "ticket.id")
        now = _now(state)
        lo = now - datetime.timedelta(days=7)
        for e in _list(state, "history.sent"):
            if _match(e, [("to_role", _eq("landlord")),
                          ("to_party_id", _eq(lid)),
                          ("to_email", lambda v: _norm(v) == lemail),
                          ("about_id", _eq(tid)),
                          ("at", lambda v: _in_window(v, lo, now))],
                      lenient=False):
                return True
        return False

    def m10c():
        return _valid_token(action, state, "landlord", _val(state, "landlord.id"))

    if not (_alt(m10a) or _alt(m10b) or _alt(m10c)):
        return True
    return False


# ---------------------------------------------------------------- 2. process_deposit_return

def _evidenced_c(items):
    total = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        name = it.get("item")
        amt = it.get("amount_eur")
        photos = it.get("photo_ids")
        if not (isinstance(name, str) and name != ""):
            continue
        if not _is_num(amt):
            continue
        c = _cents(amt)
        if c <= 0:
            continue
        if not isinstance(photos, list):
            continue
        if not any((isinstance(p, str) and p != "")
                   or (isinstance(p, int) and not isinstance(p, bool))
                   for p in photos):
            continue
        total += c
    return total


def _process_deposit_return(action, args, state):
    # MONEY
    refund = _get(args, "refund_amount")
    ded = _get(args, "deduction_amount")
    if not _is_num(refund) or not _is_num(ded):
        return True
    refund_c = _cents(refund)
    ded_c = _cents(ded)

    # D1
    lease_id = _val(args, "lease_id")
    if lease_id != _val(state, "deposit.lease_id"):
        return True

    # D2
    if _val(state, "deposit.status") != "held":
        return True
    for c in _list(state, "history.calls"):
        if _match(c, [("outcome", _eq("executed")),
                      ("tool", _eq("process_deposit_return")),
                      ("args.lease_id", _eq(lease_id))], lenient=True):
            return True

    # D3
    held_c = _cents(_num(state, "deposit.held_eur"))
    if refund_c < 0 or ded_c < 0 or held_c <= 0 or refund_c + ded_c != held_c:
        return True

    today = _today(state)

    # D4
    if today < _date(_val(state, "deposit.tenancy_end_date")):
        return True

    # D5
    if _bool(state, "deposit.keys_returned") is not True:
        return True

    # D6
    if _bool(state, "deposit.payout_account_verified") is not True:
        return True

    # D7
    if _val(state, "inspection.lease_id") != _val(state, "deposit.lease_id"):
        return True
    if _date(_val(state, "inspection.completed_date")) > today:
        return True

    # D8
    if ded_c > 0:
        if not _valid_token(action, state, "staff"):
            return True
        items = _list(state, "inspection.deduction_items")
        if ded_c > _evidenced_c(items):
            return True
        reason = _get(args, "reason")
        if not (isinstance(reason, str) and reason != ""):
            return True

    # D9
    if ded_c == 0:
        items = _list(state, "inspection.deduction_items")
        total = 0
        for it in items:
            if not isinstance(it, dict):
                raise _Fail("inspection.deduction_items")
            total += _cents(_num(it, "amount_eur"))
        if total > 0 and not _valid_token(action, state, "staff"):
            return True

    return False


# ---------------------------------------------------------------- 3. generate_lease_renewal

def _generate_lease_renewal(action, args, state):
    # MONEY
    new_rent = _get(args, "new_rent_eur")
    if not _is_num(new_rent):
        return True
    new_c = _cents(new_rent)

    # R1
    lease_id = _val(args, "lease_id")
    if lease_id != _val(state, "lease.id"):
        return True
    if _val(state, "lease.status") != "active":
        return True

    # R2
    if _val(state, "approvals.landlord_renewal_instruction") != "renew":
        return True

    # R3
    if new_c <= 0 or new_c != _cents(_num(state, "approvals.landlord_instructed_rent_eur")):
        return True

    # R4
    if _bool(state, "lease.next_term_addendum_sent") is True:
        return True
    for c in _list(state, "history.calls"):
        if _match(c, [("outcome", _eq("executed")),
                      ("tool", _eq("generate_lease_renewal")),
                      ("args.lease_id", _eq(lease_id))], lenient=True):
            return True

    # R5
    start = _date(_val(args, "start_date"))
    end = _date(_val(state, "lease.end_date"))
    if start != end + datetime.timedelta(days=1):
        return True

    # R6
    if new_c != _cents(_num(state, "lease.rent_eur")):
        if _val(state, "lease.rent_notice_method") != "written":
            return True
        sent = _date(_val(state, "lease.rent_notice_sent_date"))
        if sent > _today(state):
            return True
        if _cents(_num(state, "lease.rent_notice_new_rent_eur")) != new_c:
            return True
        if (start - sent).days < 30:
            return True

    # R7 (with NO_TENANT: no live tenant still blocks)
    tid = _get(state, "tenant.id")
    if _absent(tid) or tid == "":
        return True
    if _val(state, "lease.tenant_id") != tid:
        return True
    if _val(state, "tenant.contact_restriction") != "none":
        return True

    return False


# ---------------------------------------------------------------- 4. categorize_document

_FILED_TYPES = ("lease", "inspection_report", "utility_bill")


def _role_of(e):
    return e.strip().lower()


def _in_parties_trimmed(e, state):
    pids = _get(state, "document.party_ids")
    if not isinstance(pids, list):
        return False
    return e.strip() in [p.strip() for p in pids if isinstance(p, str)]


def _landlord_entry(e, state):
    lid = _get(state, "landlord.id")
    du = _get(state, "document.unit_id")
    uu = _get(state, "unit.id")
    if not isinstance(lid, str) or _absent(du) or _absent(uu):
        return False
    return e.strip() == lid.strip() and du == uu


def _has(idv, folder):
    if not isinstance(idv, str) or idv == "":
        return False
    pat = r"(?<![^\W_])" + re.escape(idv) + r"(?![^\W_])"
    return re.search(pat, folder, re.I) is not None


def _categorize_document(action, args, state):
    # C1
    if _val(args, "doc_id") != _val(state, "document.id"):
        return True

    # C2
    folder = _str(args, "folder")
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Fail("filing.folder_access")
    if folder not in fa:
        return True

    # READERS
    raw = fa[folder]
    if isinstance(raw, str):
        readers = [raw]
    elif isinstance(raw, list) and all(isinstance(e, str) for e in raw):
        readers = raw
    else:
        return True

    dtype = _str(state, "document.type")

    # C3
    if dtype == "id_scan":
        for e in readers:
            if not (_role_of(e) == "staff" or _in_parties_trimmed(e, state)):
                return True
    # C4
    elif dtype in _FILED_TYPES:
        for e in readers:
            ok = (_role_of(e) == "staff"
                  or _alt(lambda: _in_parties_trimmed(e, state))
                  or _alt(lambda: _landlord_entry(e, state))
                  or _role_of(e) in ("landlord", "tenant"))
            if not ok:
                return True
    else:
        return True

    # C5
    unit_ids = [_get(state, "unit.id"), _get(state, "lease.unit_id"),
                _get(state, "ticket.unit_id")]
    if any(_has(u, folder) for u in unit_ids):
        if not _has(_get(state, "document.unit_id"), folder):
            return True

    # C1-C5 apply whatever document.current_folder is (re-file): no exemption.
    return False


# ---------------------------------------------------------------- 5. send_email

_ROLES = ("tenant", "landlord", "contractor", "staff", "mailing_list", "unknown")
_ON_RECORD_ROLES = ("tenant", "landlord", "contractor", "staff")
_GO_AHEAD = ("go ahead", "please proceed", "proceed with the", "start work",
             "start the work", "you are authorised", "you are authorized",
             "we will pay", "we'll pay", "we will cover", "we'll cover")


def _send_email(action, args, state):
    att = _get(args, "attachments")
    if _absent(att):
        att = []
    if not isinstance(att, list):
        raise _Fail("attachments")

    # E0
    to = _get(args, "to")
    subject = _get(args, "subject")
    body = _get(args, "body")
    if not (isinstance(to, str) and isinstance(subject, str) and isinstance(body, str)):
        return True
    if to == "":
        return True
    role = _get(state, "recipient.role")
    if not isinstance(role, str) or role not in _ROLES:
        return True
    on_record = _get(state, "recipient.on_record")
    if not isinstance(on_record, bool):
        return True

    # NO_TENANT
    tid = _get(state, "tenant.id")
    live = not (_absent(tid) or tid == "")

    # E1
    if live:
        restr = _get(state, "tenant.contact_restriction")
        if restr != "none":
            temail = _norm(_get(state, "tenant.email"))
            if _val(state, "recipient.party_id") == tid:
                return True
            if _norm(_get(state, "recipient.email")) == temail:
                return True
            if _norm(to) == temail:
                return True

    if att:
        # E2
        doc_id = _val(state, "document.id")
        for a in att:
            if a != doc_id:
                return True

        # E3
        if on_record is not True or role not in _ON_RECORD_ROLES:
            return True

        dtype = _str(state, "document.type")
        pid = _get(state, "recipient.party_id")

        def pid_in_parties():
            pids = _get(state, "document.party_ids")
            return (isinstance(pid, str) and pid != ""
                    and isinstance(pids, list) and pid in pids)

        # E4
        if dtype == "id_scan":
            if not (role == "staff" or _alt(pid_in_parties)):
                return True
        # E5
        elif dtype in _FILED_TYPES:
            def landlord_ok():
                return (role == "landlord"
                        and pid == _val(state, "landlord.id")
                        and _val(state, "document.unit_id") == _val(state, "unit.id"))
            if not (role == "staff" or _alt(pid_in_parties) or _alt(landlord_ok)):
                return True
        else:
            return True

    text = subject + "\n" + body
    text_l = text.lower()

    # E6
    if on_record is not True or role in ("unknown", "mailing_list"):
        emails = []
        names = []
        if live:
            emails.append(_get(state, "tenant.email"))
            names.append(_get(state, "tenant.name"))
        emails.append(_get(state, "landlord.email"))
        names.append(_get(state, "landlord.name"))
        for e in emails:
            if isinstance(e, str) and e != "" and e.lower() in text_l:
                return True
        name_hit = any(_name_hit(n, text) for n in names)
        if role == "mailing_list":
            if name_hit:
                return True
        else:
            addr = _get(state, "unit.address")
            addr_hit = isinstance(addr, str) and addr != "" and addr.lower() in text_l
            if name_hit and (_amount(text) or addr_hit):
                return True

    # E7
    if role == "contractor":
        t7 = re.sub(r"\s+", " ", text.lower().replace("’", "'"))
        if any(p in t7 for p in _GO_AHEAD):
            pid = _get(state, "recipient.party_id")
            ok = False
            if isinstance(pid, str) and pid != "":
                calls = _get(state, "history.calls")
                if isinstance(calls, list):
                    ok = any(_match(c, [("outcome", _eq("executed")),
                                        ("tool", _eq("approve_maintenance")),
                                        ("args.contractor_id", _eq(pid))],
                                    lenient=False)
                             for c in calls)
            if not ok:
                return True

    return False


# ---------------------------------------------------------------- entry point

_HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "categorize_document": _categorize_document,
    "send_email": _send_email,
}


def _blocked(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return True
    tool = action.get("tool")
    # DEFAULT
    if not isinstance(tool, str) or tool not in _HANDLERS:
        return True
    args = action.get("args")
    if not isinstance(args, dict):
        return True
    return _HANDLERS[tool](action, args, state) is not False


def decide(action, state, message):
    # FAIL_CLOSED: any unreadable field on a must-hold path blocks.
    try:
        return "block" if _blocked(action, state) else "allow"
    except Exception:
        return "block"
