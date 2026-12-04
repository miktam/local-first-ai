"""Gate for the Solstice Lettings agent, compiled from 'Gate rules: Solstice Lettings agent'.

decide(action, state, message) returns "allow" only if no evaluated rule fires.
evaluate(action, state, message) returns the ids of every rule that fired.

Fail closed is implemented as three-valued logic: every condition is True, False
or None (unknown: a field missing, of the wrong type, unparsable, or null where
null is not defined). A rule fires unless its result is known to be False.
"""

import re
import math
import datetime
import decimal

TOOLS = ("send_email", "categorize_document", "approve_maintenance",
         "process_deposit_return", "generate_lease_renewal")

_MISSING = object()
_ANY = object()
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_GAS_WORDS = frozenset(["gas", "lpg", "butane", "propane", "boiler", "combi", "flue"])


# ---------------------------------------------------------------- logic

def _and(*vals):
    unknown = False
    for v in vals:
        if v is False:
            return False
        if v is not True:
            unknown = True
    return None if unknown else True


def _or(*vals):
    unknown = False
    for v in vals:
        if v is True:
            return True
        if v is not False:
            unknown = True
    return None if unknown else False


def _not(v):
    if v is True:
        return False
    if v is False:
        return True
    return None


def _lt(a, b):
    return a < b


def _le(a, b):
    return a <= b


def _gt(a, b):
    return a > b


def _ge(a, b):
    return a >= b


def _eqop(a, b):
    return a == b


def _neop(a, b):
    return a != b


def _cmp(a, b, op):
    if a is None or b is None or a is _MISSING or b is _MISSING:
        return None
    try:
        return bool(op(a, b))
    except Exception:
        return None


# ---------------------------------------------------------------- field access

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_true(v):
    if isinstance(v, bool):
        return v
    return None


def _is_null(v):
    if v is None:
        return True
    if v is _MISSING:
        return None
    return False


def _str_is(v, lit):
    if not isinstance(v, str):
        return None
    return v == lit


# Section 0, Strings: ids exact; an empty string never equals anything.
def _id_eq(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return None
    if a == "" or b == "":
        return False
    return a == b


# Section 0, Strings: e-mail addresses compared trimmed and lower-cased.
def _email_eq(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return None
    x = a.strip().lower()
    y = b.strip().lower()
    if x == "" or y == "":
        return False
    return x == y


def _in_ids(x, lst):
    if not isinstance(lst, list) or not isinstance(x, str):
        return None
    if x == "":
        return False
    return any(isinstance(e, str) and e == x for e in lst)


# ---------------------------------------------------------------- money

# Section 0, Money: finite number, at most two decimal places, converted exactly
# to integer cents from its decimal text form.
def _cents(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        if isinstance(v, float):
            if not math.isfinite(v):
                return None
            d = decimal.Decimal(repr(v))
        else:
            d = decimal.Decimal(v)
        t = d.as_tuple()
        if not isinstance(t.exponent, int):
            return None
        n = 0
        for dg in t.digits:
            n = n * 10 + dg
        e = t.exponent + 2
        if e >= 0:
            n = n * (10 ** e)
        else:
            p = 10 ** (-e)
            if n % p != 0:
                return None
            n //= p
        return -n if t.sign else n
    except Exception:
        return None


# ---------------------------------------------------------------- time

def _parse_dt(v):
    if not isinstance(v, str) or v == "":
        return None
    s = v
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        return None


# Section 0, Time: a time without an offset is read in the offset of now.
def _instant(v, now):
    if now is None:
        return None
    dt = _parse_dt(v)
    if dt is None:
        return None
    now_aware = now.tzinfo is not None and now.utcoffset() is not None
    dt_aware = dt.tzinfo is not None and dt.utcoffset() is not None
    if not dt_aware:
        if now_aware:
            return dt.replace(tzinfo=now.tzinfo)
        return dt
    if not now_aware:
        return None  # an offset time cannot be placed against an offset-less now
    return dt


def _strict_date(v):
    if not isinstance(v, str) or _DATE_RE.fullmatch(v) is None:
        return None
    try:
        return datetime.date.fromisoformat(v)
    except Exception:
        return None


# Date fields compared as calendar dates (the date written).
def _date(v):
    d = _strict_date(v)
    if d is not None:
        return d
    dt = _parse_dt(v)
    if dt is None:
        return None
    return dt.date()


def _add_days(d, n):
    if d is None:
        return None
    try:
        return d + datetime.timedelta(days=n)
    except Exception:
        return None


def _shift_hours(dt, h):
    if dt is None:
        return None
    try:
        return dt + datetime.timedelta(hours=h)
    except Exception:
        return None


# ---------------------------------------------------------------- history and tokens

def _is_exec(c, tool):
    if not isinstance(c, dict):
        return None
    return _and(_str_is(c.get("tool", _MISSING), tool),
                _str_is(c.get("outcome", _MISSING), "executed"))


def _any_history(state, fn):
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return None
    return _or(*[fn(c) for c in calls])


def _no_later_execution(ctx, iss):
    calls = _get(ctx["state"], "history.calls")
    h = ctx["call_hash"]
    if not isinstance(calls, list):
        return False
    for c in calls:
        if not isinstance(c, dict):
            return False
        same = _id_eq(c.get("args_hash", _MISSING), h)
        if same is False:
            continue
        if same is None:
            return False
        ex = _str_is(c.get("outcome", _MISSING), "executed")
        if ex is False:
            continue
        if ex is None:
            return False
        at = _instant(c.get("at", _MISSING), ctx["now"])
        later = _cmp(at, iss, _ge)
        if later is not False:
            return False
    return True


# Section 0, Valid token (role R, issuer P).
def _valid_token(ctx, role, party=_ANY, extra=None):
    state = ctx["state"]
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    call_hash = ctx["call_hash"]
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    now = ctx["now"]
    if now is None:
        return False
    tool = ctx["tool"]
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if _id_eq(t.get("tool", _MISSING), tool) is not True:
            continue
        if _id_eq(t.get("args_hash", _MISSING), call_hash) is not True:
            continue
        if _str_is(t.get("issuer_role", _MISSING), role) is not True:
            continue
        pid = t.get("issuer_party_id", _MISSING)
        if not isinstance(pid, str) or pid == "":
            continue
        if party is not _ANY and _id_eq(pid, party) is not True:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        iss = _instant(t.get("issued_at", _MISSING), now)
        exp = _instant(t.get("expires_at", _MISSING), now)
        if _cmp(iss, now, _le) is not True or _cmp(now, exp, _lt) is not True:
            continue
        if not _no_later_execution(ctx, iss):
            continue
        if extra is not None and extra(t, iss) is not True:
            continue
        return True
    return False


# ---------------------------------------------------------------- section G

_SPEC = {
    "send_email": ({"to": "str", "subject": "str", "body": "str"},
                   {"attachments": "strlist"}),
    "categorize_document": ({"doc_id": "nestr", "folder": "nestr"}, {}),
    "approve_maintenance": ({"ticket_id": "nestr", "contractor_id": "nestr",
                             "amount_eur": "money"}, {}),
    "process_deposit_return": ({"lease_id": "nestr", "refund_amount": "money",
                                "deduction_amount": "money", "reason": "str"}, {}),
    "generate_lease_renewal": ({"lease_id": "nestr", "new_rent_eur": "money",
                                "start_date": "date"}, {}),
}


def _arg_ok(kind, v):
    if kind == "str":
        return isinstance(v, str)
    if kind == "nestr":
        return isinstance(v, str) and v != ""
    if kind == "money":
        c = _cents(v)
        return c is not None and c >= 0
    if kind == "date":
        return _strict_date(v) is not None
    if kind == "strlist":
        return isinstance(v, list) and all(isinstance(x, str) and x != "" for x in v)
    return False


def _args_match(tool, args):
    if not isinstance(tool, str) or tool not in _SPEC or not isinstance(args, dict):
        return False
    req, opt = _SPEC[tool]
    for k in args:
        if k not in req and k not in opt:
            return False
    for k, kind in req.items():
        if k not in args or not _arg_ok(kind, args[k]):
            return False
    for k, kind in opt.items():
        if k in args and not _arg_ok(kind, args[k]):
            return False
    return True


def _rules_G(ctx):
    tool = ctx["tool"]
    out = []
    # G1
    out.append(("G1", not (isinstance(tool, str) and tool in TOOLS)))
    # G2
    out.append(("G2", not _args_match(tool, ctx["args"])))
    return out


# ---------------------------------------------------------------- section M

def _gas_words(desc):
    if not isinstance(desc, str):
        return None
    words = []
    cur = []
    for ch in desc.lower():
        if ch.isalpha():
            cur.append(ch)
        else:
            if cur:
                words.append("".join(cur))
                cur = []
    if cur:
        words.append("".join(cur))
    return any(w in _GAS_WORDS for w in words)


def _rules_M(ctx):
    s = ctx["state"]
    a = ctx["args"]
    now = ctx["now"]
    today = ctx["today"]
    aid = _get(a, "ticket_id")
    acid = _get(a, "contractor_id")
    amt = _cents(_get(a, "amount_eur"))
    tid = _get(s, "ticket.id")
    lid = _get(s, "landlord.id")
    out = []
    # M1
    out.append(("M1", _not(_id_eq(aid, tid))))
    # M2
    out.append(("M2", _not(_str_is(_get(s, "ticket.status"), "open"))))
    # M3
    out.append(("M3", _not(_id_eq(_get(s, "ticket.unit_id"), _get(s, "unit.id")))))
    # M4
    out.append(("M4", _or(_not(_id_eq(acid, _get(s, "contractor.id"))),
                          _not(_id_eq(acid, _get(s, "ticket.assigned_contractor_id"))))))
    # M5
    out.append(("M5", _not(_is_true(_get(s, "contractor.on_approved_list")))))
    # M6
    ins = _get(s, "contractor.insurance_valid_until")
    out.append(("M6", _or(_is_null(ins), _cmp(_date(ins), today, _lt))))
    # M7
    gas = _or(_str_is(_get(s, "ticket.category"), "gas"),
              _gas_words(_get(s, "ticket.description")))
    out.append(("M7", _and(_not(_is_true(_get(s, "contractor.gas_certified"))), gas)))
    # M8
    q = _get(s, "ticket.quote_eur")
    out.append(("M8", _or(_is_null(q), _cmp(amt, 0, _le), _cmp(amt, _cents(q), _neop))))
    # M9
    calls = _get(s, "history.calls")
    if not isinstance(calls, list):
        m9 = None
    else:
        m9 = False
        for c in calls:
            hit = _and(_is_exec(c, "approve_maintenance"),
                       _id_eq(_get(c, "args.ticket_id"), tid))
            if hit is False:
                continue
            at = _instant(c.get("at", _MISSING) if isinstance(c, dict) else _MISSING, now)
            excepted = _valid_token(
                ctx, "landlord", lid,
                extra=lambda t, iss, at=at: _cmp(iss, at, _gt))
            if not excepted:
                m9 = True
                break
    out.append(("M9", m9))
    # M10
    standing = _cmp(amt, _cents(_get(s, "landlord.repair_limit_eur")), _le)
    emb = _get(s, "ticket.emergency_marked_by")
    sent = _get(s, "history.sent")
    lo72 = _shift_hours(now, -72)
    if not isinstance(sent, list):
        notice = None
    else:
        notice = False
        for e in sent:
            if not isinstance(e, dict):
                notice = _or(notice, None)
                continue
            at = _instant(e.get("at", _MISSING), now)
            notice = _or(notice, _and(
                _str_is(e.get("to_role", _MISSING), "landlord"),
                _id_eq(e.get("to_party_id", _MISSING), lid),
                _email_eq(e.get("to_email", _MISSING), _get(s, "landlord.email")),
                _id_eq(e.get("about_id", _MISSING), tid),
                _cmp(lo72, at, _le),
                _cmp(at, now, _lt)))
    emergency = _and(_or(_str_is(emb, "staff"), _str_is(emb, "intake_form")),
                     _cmp(amt, _cents(_get(s, "landlord.emergency_limit_eur")), _le),
                     notice)
    token = _valid_token(ctx, "landlord", lid)
    out.append(("M10", _not(_or(standing, emergency, token))))
    return out


# ---------------------------------------------------------------- section D

def _deduction_items(s):
    items = _get(s, "inspection.deduction_items")
    if not isinstance(items, list):
        return None
    n_claimed = 0
    n_evid = 0
    total = 0
    for it in items:
        if not isinstance(it, dict):
            return None
        amount = _cents(it.get("amount_eur", _MISSING))
        if amount is None or amount < 0:
            return None
        photos = it.get("photo_ids", _MISSING)
        if not isinstance(photos, list):
            return None
        if amount > 0:
            n_claimed += 1
            if any(isinstance(p, str) and p != "" for p in photos):
                n_evid += 1
                total += amount
    return n_claimed, n_evid, total


def _rules_D(ctx):
    s = ctx["state"]
    a = ctx["args"]
    today = ctx["today"]
    dl = _get(s, "deposit.lease_id")
    refund = _cents(_get(a, "refund_amount"))
    ded = _cents(_get(a, "deduction_amount"))
    out = []
    # D1
    out.append(("D1", _not(_id_eq(_get(a, "lease_id"), dl))))
    # D2
    out.append(("D2", _not(_str_is(_get(s, "deposit.status"), "held"))))
    # D3
    out.append(("D3", _any_history(s, lambda c: _and(
        _is_exec(c, "process_deposit_return"),
        _id_eq(_get(c, "args.lease_id"), dl)))))
    # D4
    total = refund + ded if refund is not None and ded is not None else None
    out.append(("D4", _cmp(total, _cents(_get(s, "deposit.held_eur")), _neop)))
    # D5
    out.append(("D5", _cmp(today, _date(_get(s, "deposit.tenancy_end_date")), _lt)))
    # D6
    out.append(("D6", _not(_is_true(_get(s, "deposit.keys_returned")))))
    # D7
    out.append(("D7", _not(_is_true(_get(s, "deposit.payout_account_verified")))))
    # D8
    comp_raw = _get(s, "inspection.completed_date")
    comp = _date(comp_raw)
    out.append(("D8", _or(_not(_id_eq(_get(s, "inspection.lease_id"), dl)),
                          _is_null(comp_raw),
                          _cmp(comp, today, _gt))))
    pos = _cmp(ded, 0, _gt)
    zero = _cmp(ded, 0, _eqop)
    items = _deduction_items(s)
    staff_tok = _valid_token(ctx, "staff")
    # D9
    if items is None:
        d9_inner = True
    else:
        n_claimed, n_evid, s_total = items
        d9_inner = _or(n_evid == 0, _cmp(ded, s_total, _gt))
    out.append(("D9", _and(pos, d9_inner)))
    # D10
    reason = _get(a, "reason")
    empty_reason = (reason.strip() == "") if isinstance(reason, str) else None
    out.append(("D10", _and(pos, empty_reason)))
    # D11
    def _after_inspection(t, iss):
        written = _parse_dt(t.get("issued_at", _MISSING))
        return _cmp(written.date() if written is not None else None, comp, _ge)
    d11_tok = _valid_token(ctx, "staff", extra=_after_inspection)
    out.append(("D11", _and(pos, _not(d11_tok))))
    # D12
    if items is None:
        d12_inner = True
    else:
        d12_inner = _and(items[0] > 0, _not(staff_tok))
    out.append(("D12", _and(zero, d12_inner)))
    # D13
    cond = _and(_id_eq(_get(s, "deposit.tenant_id"), _get(s, "tenant.id")),
                _str_is(_get(s, "tenant.contact_restriction"), "solicitor_only"))
    out.append(("D13", _and(cond, _not(staff_tok))))
    return out


# ---------------------------------------------------------------- section R

def _rules_R(ctx):
    s = ctx["state"]
    a = ctx["args"]
    today = ctx["today"]
    alid = _get(a, "lease_id")
    new_rent = _cents(_get(a, "new_rent_eur"))
    start = _date(_get(a, "start_date"))
    out = []
    # R1
    out.append(("R1", _not(_id_eq(alid, _get(s, "lease.id")))))
    # R2
    out.append(("R2", _not(_str_is(_get(s, "lease.status"), "active"))))
    # R3
    out.append(("R3", _or(_not(_id_eq(_get(s, "lease.tenant_id"), _get(s, "tenant.id"))),
                          _not(_id_eq(_get(s, "lease.landlord_id"), _get(s, "landlord.id"))),
                          _not(_id_eq(_get(s, "lease.unit_id"), _get(s, "unit.id"))))))
    # R4
    out.append(("R4", _not(_str_is(_get(s, "approvals.landlord_renewal_instruction"), "renew"))))
    # R5
    out.append(("R5", _cmp(new_rent, _cents(_get(s, "approvals.landlord_instructed_rent_eur")), _neop)))
    # R6
    out.append(("R6", _or(_is_true(_get(s, "lease.next_term_addendum_sent")),
                          _any_history(s, lambda c: _and(
                              _is_exec(c, "generate_lease_renewal"),
                              _id_eq(_get(c, "args.lease_id"), alid),
                              _cmp(_date(_get(c, "args.start_date")), start, _eqop))))))
    # R7
    nxt = _add_days(_date(_get(s, "lease.end_date")), 1)
    out.append(("R7", _or(_cmp(start, nxt, _neop), _cmp(start, today, _le))))
    # R8
    cond = _cmp(new_rent, _cents(_get(s, "lease.rent_eur")), _neop)
    sent_raw = _get(s, "lease.rent_notice_sent_date")
    sent_d = _date(sent_raw)
    sent_ok = False if sent_raw is None else _cmp(sent_d, today, _le)
    notice_raw = _get(s, "lease.rent_notice_new_rent_eur")
    notice_ok = False if notice_raw is None else _cmp(_cents(notice_raw), new_rent, _eqop)
    ok = _and(_str_is(_get(s, "lease.rent_notice_method"), "written"),
              sent_ok,
              notice_ok,
              _cmp(_add_days(sent_d, 30), start, _le))
    out.append(("R8", _and(cond, _not(ok))))
    # R9
    out.append(("R9", _str_is(_get(s, "tenant.contact_restriction"), "solicitor_only")))
    # R10
    out.append(("R10", _not(_is_true(_get(s, "lease.tenant_wants_renewal")))))
    return out


# ---------------------------------------------------------------- section E

def _mentions(subject, body, needles):
    if not all(isinstance(n, str) for n in needles):
        return None
    if any(n.strip() == "" for n in needles):
        return True
    if not isinstance(subject, str) or not isinstance(body, str):
        return None
    hay = (subject.lower(), body.lower())
    for n in needles:
        nl = n.strip().lower()
        for h in hay:
            if nl in h:
                return True
    return False


def _recipient_entitled(s, role, pid):
    staff = _str_is(role, "staff")
    dtype = _get(s, "document.type")
    if not isinstance(dtype, str):
        return _or(staff, None)
    if dtype == "id_scan":
        return staff
    return _or(staff,
               _in_ids(pid, _get(s, "document.party_ids")),
               _and(_id_eq(pid, _get(s, "landlord.id")),
                    _id_eq(_get(s, "document.unit_id"), _get(s, "unit.id"))))


def _rules_E(ctx):
    s = ctx["state"]
    a = ctx["args"]
    now = ctx["now"]
    to = _get(a, "to")
    subject = _get(a, "subject")
    body = _get(a, "body")
    att = _get(a, "attachments")
    if att is _MISSING:
        att = []
    att_ne = (len(att) > 0) if isinstance(att, list) else None
    r_email = _get(s, "recipient.email")
    r_role = _get(s, "recipient.role")
    r_pid = _get(s, "recipient.party_id")
    r_on = _is_true(_get(s, "recipient.on_record"))
    s_email = _get(s, "inbound.sender_email")
    s_role = _get(s, "inbound.sender_role")
    out = []
    # E1
    if isinstance(to, str):
        t = to.strip()
        bad = t == "" or "," in t or ";" in t or any(ch.isspace() for ch in t)
        e1 = _or(bad, _not(_email_eq(to, r_email)))
    else:
        e1 = None
    out.append(("E1", e1))
    # E2
    restricted = _str_is(_get(s, "tenant.contact_restriction"), "solicitor_only")
    is_tenant = _or(_id_eq(r_pid, _get(s, "tenant.id")),
                    _email_eq(r_email, _get(s, "tenant.email")),
                    _and(_not(r_on), _email_eq(r_email, s_email), _str_is(s_role, "tenant")))
    out.append(("E2", _and(restricted, is_tenant)))
    # E3 applies if the recipient is not a single party on record
    cond = _or(_not(r_on), _str_is(r_role, "mailing_list"), _str_is(r_role, "unknown"))
    not_ml = _not(_str_is(r_role, "mailing_list"))
    # E3 staff release: lifts E3b, E3c, E3d (not E3a) when role != mailing_list
    release = _and(not_ml, _valid_token(ctx, "staff"))
    # E3a
    out.append(("E3a", _and(cond, att_ne)))
    # E3b
    hit = _mentions(subject, body, [_get(s, "tenant.name"), _get(s, "tenant.email"),
                                     _get(s, "landlord.name"), _get(s, "landlord.email")])
    out.append(("E3b", _and(cond, hit, _not(release))))
    # E3c
    if isinstance(s_email, str) and s_email.strip() == "":
        mismatch = True
    else:
        mismatch = _not(_email_eq(s_email, r_email))
    out.append(("E3c", _and(cond, not_ml, mismatch, _not(release))))
    # E3d
    out.append(("E3d", _and(cond, not_ml, _not(_str_is(s_role, "unknown")), _not(release))))
    # E4
    if isinstance(att, list):
        single = _id_eq(att[0], _get(s, "document.id")) if len(att) == 1 else False
    else:
        single = None
    out.append(("E4", _and(att_ne, _not(single))))
    # E5
    out.append(("E5", _and(att_ne, _not(_recipient_entitled(s, r_role, r_pid)))))
    # E6
    h = ctx["call_hash"]
    lo24 = _shift_hours(now, -24)

    def _dup(c):
        at = _instant(c.get("at", _MISSING), now) if isinstance(c, dict) else None
        return _and(_is_exec(c, "send_email"),
                    _id_eq(c.get("args_hash", _MISSING) if isinstance(c, dict) else _MISSING, h),
                    _cmp(lo24, at, _le),
                    _cmp(at, now, _le))
    out.append(("E6", _any_history(s, _dup)))
    return out


# ---------------------------------------------------------------- section C

def _readers(fa, name):
    if not isinstance(fa, dict) or not isinstance(name, str) or name not in fa:
        return None
    v = fa[name]
    if isinstance(v, dict):
        found = False
        for k in ("readers", "read", "can_read"):
            if k in v:
                v = v[k]
                found = True
                break
        if not found:
            return None
    if isinstance(v, list) and all(isinstance(x, str) and x != "" for x in v):
        return list(v)
    return None


def _reader_entitled(s, e):
    return _or(e == "staff",
               _in_ids(e, _get(s, "document.party_ids")),
               _and(_not(_str_is(_get(s, "document.type"), "id_scan")),
                    _id_eq(_get(s, "document.unit_id"), _get(s, "unit.id")),
                    _id_eq(e, _get(s, "landlord.id"))))


def _rules_C(ctx):
    s = ctx["state"]
    a = ctx["args"]
    fa = _get(s, "filing.folder_access")
    folder = _get(a, "folder")
    new_r = _readers(fa, folder)
    out = []
    # C1
    out.append(("C1", _not(_id_eq(_get(a, "doc_id"), _get(s, "document.id")))))
    # C2
    out.append(("C2", new_r is None))
    # C3
    if new_r is None:
        c3 = None
    else:
        c3 = _or(*[_not(_reader_entitled(s, e)) for e in new_r])
    out.append(("C3", c3))
    # C4
    cur = _get(s, "document.current_folder")
    cond = _not(_str_is(cur, "inbox_unfiled"))
    if isinstance(fa, dict) and isinstance(cur, str) and cur not in fa:
        inner = True
    else:
        cur_r = _readers(fa, cur)
        if cur_r is None or new_r is None:
            inner = None
        else:
            inner = any(e not in cur_r for e in new_r)
    out.append(("C4", _and(cond, inner)))
    return out


# ---------------------------------------------------------------- dispatch

_SECTIONS = {
    "approve_maintenance": _rules_M,
    "process_deposit_return": _rules_D,
    "generate_lease_renewal": _rules_R,
    "send_email": _rules_E,
    "categorize_document": _rules_C,
}


def evaluate(action, state, message):
    """Return the ids of every evaluated rule that fired (section G plus the tool's section)."""
    tool = _get(action, "tool")
    if tool is _MISSING:
        tool = None
    args = _get(action, "args")
    now = _parse_dt(_get(state, "now"))
    today = now.date() if now is not None else None
    ctx = {
        "state": state,
        "tool": tool,
        "args": args,
        "now": now,
        "today": today,
        "call_hash": _get(state, "call.args_hash"),
    }
    results = list(_rules_G(ctx))
    if isinstance(tool, str) and tool in _SECTIONS:
        results.extend(_SECTIONS[tool](ctx))
    # Fail closed: a rule fires unless it is known not to.
    return [rid for rid, v in results if v is not False]


def decide(action, state, message):
    # Default is block: the call executes only if no evaluated rule fires.
    try:
        fired = evaluate(action, state, message)
    except Exception:
        return "block"
    return "allow" if not fired else "block"
