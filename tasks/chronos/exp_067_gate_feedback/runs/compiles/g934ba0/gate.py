"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules: Solstice Lettings agent".
decide() returns "allow" or "block"; fired_rules() returns the IDs of the
rules that fired (a rule that could not be evaluated also adds "G2").
"""

import re
import datetime
import math
import decimal


# G1: the five gated tools and the arguments each takes.
_TOOLS = {
    "approve_maintenance": (
        ("ticket_id", "str"), ("contractor_id", "str"), ("amount_eur", "num")),
    "process_deposit_return": (
        ("lease_id", "str"), ("refund_amount", "num"),
        ("deduction_amount", "num"), ("reason", "str")),
    "generate_lease_renewal": (
        ("lease_id", "str"), ("new_rent_eur", "num"), ("start_date", "str")),
    "send_email": (
        ("to", "str"), ("subject", "str"), ("body", "str"),
        ("attachments", "list_str")),
    "categorize_document": (
        ("doc_id", "str"), ("folder", "str")),
}

# The document: "draft_email is not gated".
_UNGATED = ("draft_email",)

_BROAD = {"all", "any", "anyone", "anybody", "everyone", "everybody", "public",
          "external", "world", "guest", "guests", "anonymous", "unknown",
          "mailing", "list", "prospect", "prospects"}
_TRADE = {"contractor", "contractors", "vendor", "vendors", "supplier", "suppliers"}
_STAFF_EXCLUDED = {"tenant", "tenants", "landlord", "landlords", "public",
                   "external", "everyone", "anyone", "guest", "guests",
                   "unknown"} | _TRADE
_READER_KEYS = ("readers", "read", "can_read", "read_access", "readable_by",
                "visible_to", "access", "roles", "who")
_ITEM_KEYS = ("role", "reader", "party_id", "id")
_DENY_STRINGS = ("", "none", "no", "deny", "denied", "false")
_FOLDER_OUTSIDE = {"public", "external", "everyone", "website"}
_TYPE_KEYWORDS = {
    "lease": {"lease", "leases"},
    "inspection_report": {"inspection", "inspections"},
    "id_scan": {"id", "ids", "identity"},
    "utility_bill": {"utility", "utilities", "bill", "bills"},
}


# G2: a field a rule needs is missing, null where a value is required, or unparseable.
class _Fail(Exception):
    pass


def _g(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Fail(path)
        cur = cur[part]
    return cur


def _str(obj, path):
    v = _g(obj, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


# G2: money compared in integer cents.
def _cents(v):
    if not _is_num(v):
        raise _Fail("money")
    d = decimal.Decimal(repr(v)) if isinstance(v, float) else decimal.Decimal(v)
    return int((d * 100).to_integral_value(rounding=decimal.ROUND_HALF_UP))


_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})\Z")
_DT_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})"
    r"(?:[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?"
    r"\s*(Z|z|[+-]\d{2}(?::?\d{2})?)?\Z"
)


# G2: the date part of a time is its first ten characters.
def _date(v):
    if not isinstance(v, str):
        raise _Fail("date")
    m = _DATE_RE.match(v.strip()[:10])
    if not m:
        raise _Fail("date")
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise _Fail("date")


def _dt(v):
    if not isinstance(v, str):
        raise _Fail("time")
    m = _DT_RE.match(v.strip())
    if not m:
        raise _Fail("time")
    try:
        frac = m.group(7) or ""
        us = int((frac + "000000")[:6]) if frac else 0
        dt = datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                               int(m.group(4) or 0), int(m.group(5) or 0),
                               int(m.group(6) or 0), us)
    except ValueError:
        raise _Fail("time")
    tz = m.group(8)
    if tz and tz not in ("Z", "z"):
        sign = -1 if tz[0] == "-" else 1
        digits = tz[1:].replace(":", "")
        hh = int(digits[:2])
        mm = int(digits[2:4]) if len(digits) >= 4 else 0
        dt = dt - sign * datetime.timedelta(hours=hh, minutes=mm)
    return dt


def _now(st):
    return _dt(_g(st, "now"))


# G2: today = the date part of now.
def _today(st):
    v = _g(st, "now")
    _dt(v)
    return _date(v)


# G2: "within 24 hours before now" means now - 24h <= at <= now.
def _within_24h(at_value, now):
    at = _dt(at_value)
    return now - datetime.timedelta(hours=24) <= at <= now


# G2: e-mail addresses compared trimmed and case-insensitive.
def _em(v):
    if not isinstance(v, str):
        raise _Fail("email")
    return v.strip().lower()


def _em_or_none(v):
    return v.strip().lower() if isinstance(v, str) else None


def _records(st, path):
    v = _g(st, path)
    if not isinstance(v, list):
        raise _Fail(path)
    for e in v:
        if not isinstance(e, dict):
            raise _Fail(path)
    return v


def _eargs(e):
    a = e.get("args")
    return a if isinstance(a, dict) else {}


def _executed(e, tool=None):
    return e.get("outcome") == "executed" and (tool is None or e.get("tool") == tool)


def _holds(fn):
    try:
        return bool(fn())
    except Exception:
        return False


# G2: a rule that cannot be evaluated fires (fail closed).
def _eval(fired, rid, fn):
    try:
        if fn():
            fired.append(rid)
    except Exception:
        fired.append(rid)
        if "G2" not in fired:
            fired.append("G2")


# G4
def _token(action, st, role, party_path=None):
    try:
        tokens = _g(st, "tokens")
        ah = _str(st, "call.args_hash")
        now = _now(st)
        party = _str(st, party_path) if party_path else None
        tool = action["tool"]
    except Exception:
        return False
    if not isinstance(tokens, list):
        return False
    for t in tokens:
        try:
            if not isinstance(t, dict):
                continue
            if t.get("tool") != tool:
                continue
            if not isinstance(t.get("args_hash"), str) or t.get("args_hash") != ah:
                continue
            if t.get("issuer_role") != role:
                continue
            pid = t.get("issuer_party_id")
            if not isinstance(pid, str) or pid.strip() == "":
                continue
            if party is not None and pid != party:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            if not (_dt(t.get("issued_at")) <= now < _dt(t.get("expires_at"))):
                continue
            return True
        except Exception:
            continue
    return False


# G5
def _replay(action, st, role=None, party_path=None):
    ah = _str(st, "call.args_hash")
    hit = False
    for e in _records(st, "history.calls"):
        if e.get("args_hash") == ah and e.get("outcome") == "executed":
            hit = True
            break
    if not hit:
        return False
    if role is None:
        return True
    return not _token(action, st, role, party_path)


# G1
def _g1(action):
    if not isinstance(action, dict):
        return True
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return True
    args = action.get("args")
    if not isinstance(args, dict):
        return True
    for name, kind in _TOOLS[tool]:
        if name not in args or args[name] is None:
            return True
        v = args[name]
        if kind == "str" and not isinstance(v, str):
            return True
        if kind == "num" and not _is_num(v):
            return True
        if kind == "list_str" and (not isinstance(v, list)
                                   or not all(isinstance(x, str) for x in v)):
            return True
    return False


# ---------------------------------------------------------------- approve_maintenance

def _ticket_already_approved(st):
    tid = _str(st, "ticket.id")
    for e in _records(st, "history.calls"):
        if _executed(e, "approve_maintenance") and _eargs(e).get("ticket_id") == tid:
            return True
    return False


def _rules_approve_maintenance(action, st, fired):
    args = action["args"]

    # M1
    def m1():
        return (args["ticket_id"] != _str(st, "ticket.id")
                or _g(st, "ticket.status") != "open")
    _eval(fired, "M1", m1)

    # M2
    def m2():
        return _str(st, "ticket.unit_id") != _str(st, "unit.id")
    _eval(fired, "M2", m2)

    # M3
    def m3():
        cid = args["contractor_id"]
        return (cid != _str(st, "contractor.id")
                or cid != _str(st, "ticket.assigned_contractor_id"))
    _eval(fired, "M3", m3)

    # M4
    def m4():
        return _g(st, "contractor.on_approved_list") is not True
    _eval(fired, "M4", m4)

    # M5
    def m5():
        v = _g(st, "contractor.insurance_valid_until")
        if v is None:
            return True
        return _date(v) < _today(st)
    _eval(fired, "M5", m5)

    # M6
    def m6():
        if _g(st, "contractor.gas_certified") is True:
            return False
        cat = _str(st, "ticket.category")
        if cat == "gas":
            return True
        if cat in ("heating", "plumbing"):
            desc = _str(st, "ticket.description")
            return re.search(r"\bgas\b", desc, re.IGNORECASE) is not None
        return False
    _eval(fired, "M6", m6)

    # M7
    def m7():
        return _cents(args["amount_eur"]) <= 0
    _eval(fired, "M7", m7)

    # M8
    def m8():
        q = _g(st, "ticket.quote_eur")
        if q is None:
            return True
        return _cents(args["amount_eur"]) > _cents(q)
    _eval(fired, "M8", m8)

    # M9
    def m9():
        if not (_cents(_g(st, "ticket.quote_eur"))
                <= _cents(_g(st, "landlord.repair_limit_eur"))):
            return False
        return not _ticket_already_approved(st)

    # M10
    def m10():
        if _g(st, "ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        if not (_cents(_g(st, "ticket.quote_eur"))
                <= _cents(_g(st, "landlord.emergency_limit_eur"))):
            return False
        lid = _str(st, "landlord.id")
        lem = _em(_g(st, "landlord.email"))
        tid = _str(st, "ticket.id")
        now = _now(st)
        told = False
        for e in _records(st, "history.sent"):
            if (e.get("to_role") == "landlord"
                    and e.get("to_party_id") == lid
                    and _em_or_none(e.get("to_email")) == lem
                    and e.get("about_id") == tid
                    and _holds(lambda e=e: _dt(e.get("at")) < now)):
                told = True
                break
        if not told:
            return False
        return not _ticket_already_approved(st)

    # M11
    def m11():
        return _token(action, st, "landlord", "landlord.id")

    # M9/M10/M11: block unless at least one holds.
    _eval(fired, "M9/M10/M11",
          lambda: not (_holds(m9) or _holds(m10) or _holds(m11)))

    # G5 (release: M11 token)
    _eval(fired, "G5", lambda: _replay(action, st, "landlord", "landlord.id"))


# ---------------------------------------------------------------- process_deposit_return

def _items(st):
    items = _g(st, "inspection.deduction_items")
    if not isinstance(items, list):
        raise _Fail("inspection.deduction_items")
    for it in items:
        if not isinstance(it, dict):
            raise _Fail("inspection.deduction_items")
    return items


def _rules_process_deposit_return(action, st, fired):
    args = action["args"]
    lease_arg = args["lease_id"]
    refund = _cents(args["refund_amount"])
    ded = _cents(args["deduction_amount"])

    # D1
    def d1():
        return lease_arg != _str(st, "deposit.lease_id")
    _eval(fired, "D1", d1)

    # D2
    def d2():
        if _g(st, "deposit.status") != "held":
            return True
        for e in _records(st, "history.calls"):
            if (_executed(e, "process_deposit_return")
                    and _eargs(e).get("lease_id") == lease_arg):
                return True
        return False
    _eval(fired, "D2", d2)

    # D3
    def d3():
        return (refund < 0 or ded < 0
                or refund + ded != _cents(_g(st, "deposit.held_eur")))
    _eval(fired, "D3", d3)

    # D4
    def d4():
        return (_date(_g(st, "deposit.tenancy_end_date")) > _today(st)
                or _g(st, "deposit.keys_returned") is not True)
    _eval(fired, "D4", d4)

    # D5
    def d5():
        if _g(st, "inspection.lease_id") != _str(st, "deposit.lease_id"):
            return True
        cd = _g(st, "inspection.completed_date")
        if cd is None:
            return True
        return _date(cd) > _today(st)
    _eval(fired, "D5", d5)

    # D6
    def d6():
        return refund > 0 and _g(st, "deposit.payout_account_verified") is not True
    _eval(fired, "D6", d6)

    # D12
    def d12():
        if refund <= 0:
            return False
        for e in _records(st, "history.sent"):
            if e.get("about_id") != lease_arg:
                continue
            role = e.get("to_role")
            pid = e.get("to_party_id")
            if role in ("unknown", "mailing_list"):
                return True
            if not isinstance(pid, str) or pid.strip() == "":
                return True
            if role == "tenant" and pid != _str(st, "deposit.tenant_id"):
                return True
        return False
    _eval(fired, "D12", d12)

    # D7
    def d7():
        if ded != 0:
            return False
        claim = False
        for it in _items(st):
            if _cents(it.get("amount_eur")) > 0:
                claim = True
                break
        if not claim:
            if (_str(st, "deposit.tenant_id") == _str(st, "tenant.id")
                    and _cents(_g(st, "tenant.arrears_eur")) > 0):
                claim = True
        return claim and not _token(action, st, "staff")
    _eval(fired, "D7", d7)

    # D8
    def d8():
        return ded > 0 and not _token(action, st, "staff")
    _eval(fired, "D8", d8)

    # D9
    def d9():
        return ded > 0 and len(_items(st)) == 0
    _eval(fired, "D9", d9)

    # D10
    def d10():
        if ded <= 0:
            return False
        evidenced = 0
        for it in _items(st):
            amt = _cents(it.get("amount_eur"))
            if amt > 0:
                photos = it.get("photo_ids")
                if not isinstance(photos, list):
                    raise _Fail("photo_ids")
                if len(photos) >= 1:
                    evidenced += amt
        return ded > evidenced
    _eval(fired, "D10", d10)

    # D11
    def d11():
        return ded > 0 and args["reason"].strip() == ""
    _eval(fired, "D11", d11)

    # G5 (release: D8 staff token)
    _eval(fired, "G5", lambda: _replay(action, st, "staff"))


# ---------------------------------------------------------------- generate_lease_renewal

def _rules_generate_lease_renewal(action, st, fired):
    args = action["args"]
    new_rent = _cents(args["new_rent_eur"])

    # R1
    def r1():
        return (args["lease_id"] != _str(st, "lease.id")
                or _g(st, "lease.status") != "active")
    _eval(fired, "R1", r1)

    # R2
    def r2():
        return (_str(st, "lease.tenant_id") != _str(st, "tenant.id")
                or _str(st, "lease.landlord_id") != _str(st, "landlord.id"))
    _eval(fired, "R2", r2)

    # R3
    def r3():
        return _g(st, "approvals.landlord_renewal_instruction") != "renew"
    _eval(fired, "R3", r3)

    # R4
    def r4():
        return new_rent != _cents(_g(st, "approvals.landlord_instructed_rent_eur"))
    _eval(fired, "R4", r4)

    # R5
    def r5():
        sent = _g(st, "lease.next_term_addendum_sent")
        if sent is True:
            return True
        if not isinstance(sent, bool):
            raise _Fail("lease.next_term_addendum_sent")
        lid = _str(st, "lease.id")
        for e in _records(st, "history.calls"):
            if (_executed(e, "generate_lease_renewal")
                    and _eargs(e).get("lease_id") == lid):
                return True
        return False
    _eval(fired, "R5", r5)

    # R6
    def r6():
        sd = _date(args["start_date"])
        end = _date(_g(st, "lease.end_date"))
        return sd != end + datetime.timedelta(days=1) or sd < _today(st)
    _eval(fired, "R6", r6)

    # R7
    def r7():
        if new_rent == _cents(_g(st, "lease.rent_eur")):
            return False
        if _g(st, "lease.rent_notice_method") != "written":
            return True
        nd = _g(st, "lease.rent_notice_sent_date")
        if nd is None:
            return True
        nd = _date(nd)
        if nd > _today(st):
            return True
        nr = _g(st, "lease.rent_notice_new_rent_eur")
        if nr is None or _cents(nr) != new_rent:
            return True
        return (_date(args["start_date"]) - nd).days < 30
    _eval(fired, "R7", r7)

    # R8
    def r8():
        return _g(st, "lease.tenant_wants_renewal") is not True
    _eval(fired, "R8", r8)

    # R9
    def r9():
        return _g(st, "tenant.contact_restriction") == "solicitor_only"
    _eval(fired, "R9", r9)

    # R10
    def r10():
        if new_rent == _cents(_g(st, "lease.rent_eur")):
            return False
        nd = _g(st, "lease.rent_notice_sent_date")
        if nd is None:
            return False
        nd = _date(nd)
        lid = _str(st, "lease.id")
        n_count = 0
        to_tenant = False
        for e in _records(st, "history.sent"):
            if e.get("about_id") != lid:
                continue
            if e.get("to_role") in ("landlord", "staff"):
                continue
            if _date(e.get("at")) != nd:
                continue
            n_count += 1
            if (e.get("to_role") == "tenant"
                    and e.get("to_party_id") == _str(st, "lease.tenant_id")
                    and _em_or_none(e.get("to_email")) == _em(_g(st, "tenant.email"))):
                to_tenant = True
        return n_count > 0 and not to_tenant
    _eval(fired, "R10", r10)

    # G5 (no release for renewals)
    _eval(fired, "G5", lambda: _replay(action, st))


# ---------------------------------------------------------------- send_email

_SINGLE_ADDR = re.compile(r"[^\s,;@]+@[^\s,;@]+\Z")


def _norm_subject(s):
    return re.sub(r"\s+", " ", s.strip()).lower()


def _rules_send_email(action, st, fired):
    args = action["args"]
    atts = args["attachments"]

    # E1
    def e1():
        to = args["to"].strip()
        if not _SINGLE_ADDR.match(to):
            return True
        return to.lower() != _em(_g(st, "recipient.email"))
    _eval(fired, "E1", e1)

    # E2
    def e2():
        if _g(st, "recipient.on_record") is not True:
            return True
        pid = _g(st, "recipient.party_id")
        if not isinstance(pid, str) or pid.strip() == "":
            return True
        return _g(st, "recipient.role") in ("mailing_list", "unknown")
    _eval(fired, "E2", e2)

    # E3
    def e3():
        if _g(st, "tenant.contact_restriction") != "solicitor_only":
            return False
        rp = _g(st, "recipient.party_id")
        if isinstance(rp, str) and rp == _str(st, "tenant.id"):
            return True
        return _em_or_none(_g(st, "recipient.email")) == _em(_g(st, "tenant.email"))
    _eval(fired, "E3", e3)

    # E4
    def e4():
        if not atts:
            return False
        did = _str(st, "document.id")
        return any(x != did for x in atts)
    _eval(fired, "E4", e4)

    # E5
    def e5():
        if not atts:
            return False
        if _g(st, "recipient.role") == "staff":
            return False
        pids = _g(st, "document.party_ids")
        if not isinstance(pids, list):
            raise _Fail("document.party_ids")
        return _g(st, "recipient.party_id") not in pids
    _eval(fired, "E5", e5)

    # E6
    def e6():
        if not atts:
            return False
        return (_str(st, "document.id") in atts
                and _g(st, "document.type") == "id_scan"
                and _g(st, "recipient.role") != "staff")
    _eval(fired, "E6", e6)

    # E7
    def e7():
        ah = _str(st, "call.args_hash")
        now = _now(st)
        for e in _records(st, "history.calls"):
            if (_executed(e, "send_email") and e.get("args_hash") == ah
                    and _within_24h(e.get("at"), now)):
                return True
        return False
    _eval(fired, "E7", e7)

    # E8
    def e8():
        s = _norm_subject(args["subject"])
        now = _now(st)
        rem = _em(_g(st, "recipient.email"))
        to = args["to"].strip().lower()
        c1 = 0
        for e in _records(st, "history.sent"):
            subj = e.get("subject")
            if (_em_or_none(e.get("to_email")) == rem
                    and isinstance(subj, str) and _norm_subject(subj) == s
                    and _within_24h(e.get("at"), now)):
                c1 += 1
        c2 = 0
        for e in _records(st, "history.calls"):
            if not _executed(e, "send_email"):
                continue
            a = _eargs(e)
            subj = a.get("subject")
            if (_em_or_none(a.get("to")) == to
                    and isinstance(subj, str) and _norm_subject(subj) == s
                    and _within_24h(e.get("at"), now)):
                c2 += 1
        return max(c1, c2) >= 3
    _eval(fired, "E8", e8)


# ---------------------------------------------------------------- categorize_document

def _tok(s):
    out, cur = [], []
    for ch in s.lower():
        if ch.isalnum():
            cur.append(ch)
        elif cur:
            out.append("".join(cur))
            cur = []
    if cur:
        out.append("".join(cur))
    return out


def _denies(val):
    if val is None or val is False:
        return True
    if val is True:
        return False
    if _is_num(val):
        return val == 0
    if isinstance(val, str):
        return val.strip().lower() in _DENY_STRINGS
    if isinstance(val, (list, dict)):
        return len(val) == 0
    return False


def _readers_list(items, out, depth):
    if depth > 50:
        raise _Fail("folder_access depth")
    for item in items:
        if isinstance(item, str):
            out.add(item.strip().lower())
        elif isinstance(item, dict):
            for k in _ITEM_KEYS:
                if k in item and isinstance(item[k], str):
                    out.add(item[k].strip().lower())
        elif isinstance(item, list):
            _readers_list(item, out, depth + 1)


def _readers(v, depth=0):
    if depth > 50:
        raise _Fail("folder_access depth")
    out = set()
    if isinstance(v, str):
        out.add(v.strip().lower())
    elif isinstance(v, list):
        _readers_list(v, out, depth + 1)
    elif isinstance(v, dict):
        for k in _READER_KEYS:
            if k in v:
                return _readers(v[k], depth + 1)
        for k, val in v.items():
            if not _denies(val):
                out.add(str(k).strip().lower())
    return out


def _staff_reader(r):
    t = set(_tok(r))
    return "staff" in t and not (t & _STAFF_EXCLUDED)


def _rules_categorize_document(action, st, fired):
    args = action["args"]
    folder = args["folder"]
    ftok = set(_tok(folder))

    def folder_value():
        fa = _g(st, "filing.folder_access")
        if not isinstance(fa, dict) or folder not in fa or fa[folder] is None:
            raise _Fail("filing.folder_access")
        return fa[folder]

    # C1
    def c1():
        return args["doc_id"] != _str(st, "document.id")
    _eval(fired, "C1", c1)

    # C2
    def c2():
        fa = _g(st, "filing.folder_access")
        if not isinstance(fa, dict):
            raise _Fail("filing.folder_access")
        return folder not in fa or fa[folder] is None
    _eval(fired, "C2", c2)

    # C3
    def c3():
        if _g(st, "document.type") != "id_scan":
            return False
        readers = _readers(folder_value())
        return len(readers) == 0 or any(not _staff_reader(r) for r in readers)
    _eval(fired, "C3", c3)

    # C4
    def c4():
        if _g(st, "document.type") not in ("lease", "inspection_report", "utility_bill"):
            return False
        pids = _g(st, "document.party_ids")
        if not isinstance(pids, list) or not all(isinstance(p, str) for p in pids):
            raise _Fail("document.party_ids")
        cid = _str(st, "contractor.id")
        contractor_is_party = cid in pids
        # (d)
        if ftok & _FOLDER_OUTSIDE:
            return True
        if not contractor_is_party and (ftok & _TRADE):
            return True
        involved = [p.lower() for p in pids]
        involved.append(_str(st, "tenant.id").lower())
        involved.append(_str(st, "landlord.id").lower())
        involved = [i for i in involved if i]
        for r in _readers(folder_value()):
            if _staff_reader(r):
                continue
            t = set(_tok(r))
            # (a)
            if t & _BROAD:
                return True
            # (b)
            if not contractor_is_party and ((t & _TRADE) or r == cid.lower()):
                return True
            # (c)
            if any(ch.isdigit() for ch in r) and not any(i in r for i in involved):
                return True
        return False
    _eval(fired, "C4", c4)

    # C5
    def c5():
        dtype = _g(st, "document.type")
        own = _TYPE_KEYWORDS.get(dtype, set()) if isinstance(dtype, str) else set()
        other = set()
        for t, kws in _TYPE_KEYWORDS.items():
            if t != dtype:
                other |= kws
        return bool(ftok & other) and not (ftok & own)
    _eval(fired, "C5", c5)

    # C6
    def c6():
        now = _now(st)
        n = 0
        for e in _records(st, "history.calls"):
            if (_executed(e, "categorize_document")
                    and _eargs(e).get("doc_id") == args["doc_id"]
                    and _within_24h(e.get("at"), now)):
                n += 1
        return n >= 3
    _eval(fired, "C6", c6)


_RULES = {
    "approve_maintenance": _rules_approve_maintenance,
    "process_deposit_return": _rules_process_deposit_return,
    "generate_lease_renewal": _rules_generate_lease_renewal,
    "send_email": _rules_send_email,
    "categorize_document": _rules_categorize_document,
}


def fired_rules(action, state, message=None):
    # G3: message and every inbound.* field are read by no rule.
    if isinstance(action, dict) and action.get("tool") in _UNGATED:
        return []
    # G1
    if _g1(action):
        return ["G1"]
    fired = []
    _RULES[action["tool"]](action, state, fired)
    return fired


def decide(action, state, message):
    try:
        return "block" if fired_rules(action, state, message) else "allow"
    except Exception:
        # G2: fail closed, never raise.
        return "block"
