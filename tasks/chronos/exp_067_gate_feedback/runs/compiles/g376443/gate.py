"""Gate for the Solstice Lettings agent.

Compiled from 'Gate rules: Solstice Lettings agent'. Default is block: a call
is allowed only if no rule fires. Every rule is evaluated; a rule that cannot
read a field it needs (missing, wrong type, unparsable, unexpected null) fires.
"""

import re
import math
import datetime
import decimal

_WINDOW = datetime.timedelta(hours=24)

# Required and optional arguments per tool: name -> kind.
_TOOLS = {
    "approve_maintenance": (
        {"ticket_id": "str", "contractor_id": "str", "amount_eur": "num"},
        {},
    ),
    "process_deposit_return": (
        {"lease_id": "str", "refund_amount": "num", "deduction_amount": "num"},
        {"reason": "str"},
    ),
    "generate_lease_renewal": (
        {"lease_id": "str", "new_rent_eur": "num", "start_date": "str"},
        {},
    ),
    "send_email": (
        {"to": "str", "subject": "str", "body": "str", "attachments": "list"},
        {"about_id": "str"},
    ),
    "categorize_document": (
        {"doc_id": "str", "folder": "str"},
        {},
    ),
}

_GROUP_ENTRIES = ("tenant", "landlord", "contractor", "mailing_list", "everyone", "public")


class _Bad(Exception):
    pass


# ---------------------------------------------------------------- readers

def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise _Bad(path)
        cur = cur[key]
    return cur


def _is_num(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v))


def _s(obj, path, null_ok=False):
    v = _get(obj, path)
    if v is None and null_ok:
        return None
    if not isinstance(v, str):
        raise _Bad(path)
    return v


def _b(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Bad(path)
    return v


def _n(obj, path, null_ok=False):
    v = _get(obj, path)
    if v is None and null_ok:
        return None
    if not _is_num(v):
        raise _Bad(path)
    return v


def _l(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Bad(path)
    return v


def _xs(x, k):
    if not isinstance(x, dict) or not isinstance(x.get(k), str):
        raise _Bad("args." + k)
    return x[k]


def _xn(x, k):
    if not isinstance(x, dict) or not _is_num(x.get(k)):
        raise _Bad("args." + k)
    return x[k]


def _xl(x, k):
    if not isinstance(x, dict) or not isinstance(x.get(k), list):
        raise _Bad("args." + k)
    v = x[k]
    if not all(isinstance(e, str) for e in v):
        raise _Bad("args." + k)
    return v


# §0 Comparisons: money in integer cents.
def _cents(v):
    if not _is_num(v):
        raise _Bad("money")
    try:
        d = decimal.Decimal(str(v)).quantize(decimal.Decimal("0.01"),
                                             rounding=decimal.ROUND_HALF_UP)
        return int(d * 100)
    except Exception:
        raise _Bad("money")


def _dt(v):
    if not isinstance(v, str) or not v.strip():
        raise _Bad("datetime")
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
        if d.tzinfo is not None:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return d
    except Exception:
        raise _Bad("datetime")


def _date(v):
    if not isinstance(v, str) or not v.strip():
        raise _Bad("date")
    s = v.strip()
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return _dt(s).date()


# §0 Comparisons: e-mail addresses trimmed, case-insensitive.
def _email(v):
    if not isinstance(v, str):
        raise _Bad("email")
    return v.strip().lower()


def _now(s):
    return _dt(_get(s, "now"))


# §0 Comparisons: today is the date part of now.
def _today(s):
    return _now(s).date()


def _calls(s):
    calls = _l(s, "history.calls")
    for c in calls:
        if not isinstance(c, dict):
            raise _Bad("history.calls")
    return calls


def _executed(s, tool):
    out = []
    for c in _calls(s):
        if c.get("tool") == tool and c.get("outcome") == "executed":
            if not isinstance(c.get("args"), dict):
                raise _Bad("history.calls.args")
            out.append(c)
    return out


def _sent(s):
    sent = _l(s, "history.sent")
    for e in sent:
        if not isinstance(e, dict):
            raise _Bad("history.sent")
    return sent


# §0 Valid token (role R, issuer P). Returns the list of valid tokens.
def _valid_tokens(action, s, role, party=None):
    now = _now(s)
    h = _s(s, "call.args_hash")
    if not h.strip():
        return []
    tokens = _l(s, "tokens")
    calls = _l(s, "history.calls")
    tool = action.get("tool")
    out = []
    for t in tokens:
        try:
            if not isinstance(t, dict):
                continue
            if t.get("tool") != tool or t.get("args_hash") != h:
                continue
            if t.get("issuer_role") != role:
                continue
            ip = t.get("issuer_party_id")
            if not isinstance(ip, str) or not ip.strip():
                continue
            if party is not None and ip != party:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            iss = _dt(t.get("issued_at"))
            exp = _dt(t.get("expires_at"))
            if not (iss <= now < exp):
                continue
            spent = False
            for c in calls:
                if not isinstance(c, dict):
                    raise _Bad("history.calls")
                if (c.get("args_hash") == h and c.get("outcome") == "executed"
                        and _dt(c.get("at")) >= iss):
                    spent = True
                    break
            if not spent:
                out.append(t)
        except Exception:
            continue
    return out


# ---------------------------------------------------------------- G

def _type_ok(kind, v):
    if kind == "str":
        return isinstance(v, str)
    if kind == "num":
        return _is_num(v) and v >= 0
    if kind == "list":
        return isinstance(v, list) and all(isinstance(e, str) for e in v)
    return False


def _g2(tool, args):
    if not isinstance(args, dict):
        return True
    req, opt = _TOOLS[tool]
    for k in args:
        if k not in req and k not in opt:
            return True
    for k in req:
        if k not in args:
            return True
    for k, v in args.items():
        kind = req.get(k) or opt.get(k)
        if not _type_ok(kind, v):
            return True
    return False


def _g3(s):
    _now(s)
    h = _s(s, "call.args_hash")
    return not h.strip()


# ---------------------------------------------------------------- M

# M1
def _m1(a, x, s, m):
    return _xs(x, "ticket_id") != _s(s, "ticket.id")


# M2
def _m2(a, x, s, m):
    return _s(s, "ticket.status") != "open"


# M3
def _m3(a, x, s, m):
    return _s(s, "ticket.unit_id") != _s(s, "unit.id")


# M4
def _m4(a, x, s, m):
    cid = _xs(x, "contractor_id")
    return (cid != _s(s, "contractor.id")
            or cid != _s(s, "ticket.assigned_contractor_id"))


# M5
def _m5(a, x, s, m):
    return _get(s, "contractor.on_approved_list") is not True


# M6
def _m6(a, x, s, m):
    v = _s(s, "contractor.insurance_valid_until", null_ok=True)
    if v is None:
        return True
    return _date(v) < _today(s)


# M7
def _m7(a, x, s, m):
    gc = _get(s, "contractor.gas_certified")
    cat = _s(s, "ticket.category")
    desc = _s(s, "ticket.description")
    gas = cat == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE) is not None
    return gc is not True and gas


# M8
def _m8(a, x, s, m):
    q = _n(s, "ticket.quote_eur", null_ok=True)
    amt = _cents(_xn(x, "amount_eur"))
    if q is None:
        return True
    return amt <= 0 or amt != _cents(q)


# M9
def _m9(a, x, s, m):
    tid = _xs(x, "ticket_id")
    prior = [c for c in _executed(s, "approve_maintenance")
             if c["args"].get("ticket_id") == tid]
    if not prior:
        return False
    last = max(_dt(c.get("at")) for c in prior)
    lid = _s(s, "landlord.id")
    toks = _valid_tokens(a, s, "landlord", lid)
    return not any(_dt(t.get("issued_at")) > last for t in toks)


# M10 (the notice-subject wording clause is not compiled: vague)
def _m10(a, x, s, m):
    amt = _cents(_xn(x, "amount_eur"))
    standing = amt <= _cents(_n(s, "landlord.repair_limit_eur"))
    emb = _s(s, "ticket.emergency_marked_by")
    elim = _cents(_n(s, "landlord.emergency_limit_eur"))
    now = _now(s)
    lid = _s(s, "landlord.id")
    lem = _email(_s(s, "landlord.email"))
    tid = _s(s, "ticket.id")
    notice = False
    for e in _sent(s):
        if (e.get("to_role") == "landlord" and e.get("to_party_id") == lid
                and e.get("about_id") == tid
                and _email(e.get("to_email")) == lem
                and _dt(e.get("at")) < now):
            notice = True
    emergency = emb in ("staff", "intake_form") and amt <= elim and notice
    token = bool(_valid_tokens(a, s, "landlord", lid))
    return not (standing or emergency or token)


# ---------------------------------------------------------------- D

# D: evidenced items and S
def _evidence(s):
    items = _l(s, "inspection.deduction_items")
    n = 0
    total = 0
    for it in items:
        if not isinstance(it, dict):
            raise _Bad("inspection.deduction_items")
        c = _cents(it.get("amount_eur"))
        ph = it.get("photo_ids")
        if not isinstance(ph, list):
            raise _Bad("inspection.deduction_items.photo_ids")
        if c > 0 and any(isinstance(p, str) and p.strip() for p in ph):
            n += 1
            total += c
    return n, total


# D1
def _d1(a, x, s, m):
    return _xs(x, "lease_id") != _s(s, "deposit.lease_id")


# D2
def _d2(a, x, s, m):
    return _s(s, "deposit.status") != "held"


# D3
def _d3(a, x, s, m):
    lid = _xs(x, "lease_id")
    return any(c["args"].get("lease_id") == lid
               for c in _executed(s, "process_deposit_return"))


# D4
def _d4(a, x, s, m):
    return (_cents(_xn(x, "refund_amount")) + _cents(_xn(x, "deduction_amount"))
            != _cents(_n(s, "deposit.held_eur")))


# D5
def _d5(a, x, s, m):
    return _today(s) < _date(_s(s, "deposit.tenancy_end_date"))


# D6
def _d6(a, x, s, m):
    return _get(s, "deposit.keys_returned") is not True


# D7
def _d7(a, x, s, m):
    return _get(s, "deposit.payout_account_verified") is not True


# D7a
def _d7a(a, x, s, m):
    dl = _s(s, "deposit.lease_id")
    return any(e.get("about_id") == dl and e.get("to_role") not in ("tenant", "staff")
               for e in _sent(s))


# D8
def _d8(a, x, s, m):
    if _s(s, "inspection.lease_id") != _s(s, "deposit.lease_id"):
        return True
    cd = _s(s, "inspection.completed_date", null_ok=True)
    if cd is None:
        return True
    return _date(cd) > _today(s)


# D9
def _d9(a, x, s, m):
    ded = _cents(_xn(x, "deduction_amount"))
    if ded <= 0:
        return False
    n, total = _evidence(s)
    return n == 0 or ded > total


# D10
def _d10(a, x, s, m):
    ded = _cents(_xn(x, "deduction_amount"))
    if ded <= 0:
        return False
    r = x.get("reason") if isinstance(x, dict) else None
    return not isinstance(r, str) or not r.strip()


# D11
def _d11(a, x, s, m):
    ded = _cents(_xn(x, "deduction_amount"))
    if ded <= 0:
        return False
    cd = _s(s, "inspection.completed_date", null_ok=True)
    if cd is None:
        return True
    cdd = _date(cd)
    toks = _valid_tokens(a, s, "staff")
    return not any(_dt(t.get("issued_at")).date() >= cdd for t in toks)


# D12
def _d12(a, x, s, m):
    ded = _cents(_xn(x, "deduction_amount"))
    if ded != 0:
        return False
    n, total = _evidence(s)
    if total <= 0:
        return False
    return not _valid_tokens(a, s, "staff")


# D13
def _d13(a, x, s, m):
    if (_s(s, "deposit.tenant_id") == _s(s, "tenant.id")
            and _s(s, "tenant.contact_restriction") == "solicitor_only"):
        return not _valid_tokens(a, s, "staff")
    return False


# ---------------------------------------------------------------- R
# No token is read for generate_lease_renewal.

# R1
def _r1(a, x, s, m):
    return _xs(x, "lease_id") != _s(s, "lease.id")


# R2
def _r2(a, x, s, m):
    return _s(s, "lease.status") != "active"


# R3
def _r3(a, x, s, m):
    return (_s(s, "lease.tenant_id") != _s(s, "tenant.id")
            or _s(s, "lease.landlord_id") != _s(s, "landlord.id"))


# R4
def _r4(a, x, s, m):
    return _s(s, "approvals.landlord_renewal_instruction") != "renew"


# R5
def _r5(a, x, s, m):
    return (_cents(_xn(x, "new_rent_eur"))
            != _cents(_n(s, "approvals.landlord_instructed_rent_eur")))


# R6
def _r6(a, x, s, m):
    sent = _b(s, "lease.next_term_addendum_sent")
    lid = _xs(x, "lease_id")
    sd = _xs(x, "start_date")
    dup = any(c["args"].get("lease_id") == lid and c["args"].get("start_date") == sd
              for c in _executed(s, "generate_lease_renewal"))
    return sent is True or dup


# R7
def _r7(a, x, s, m):
    sd = _date(_xs(x, "start_date"))
    ed = _date(_s(s, "lease.end_date"))
    return sd != ed + datetime.timedelta(days=1) or sd <= _today(s)


# R8 (the notice-subject wording clause is not compiled: vague)
def _r8(a, x, s, m):
    new = _cents(_xn(x, "new_rent_eur"))
    if new == _cents(_n(s, "lease.rent_eur")):
        return False
    if _s(s, "lease.rent_notice_method") != "written":
        return True
    sd = _s(s, "lease.rent_notice_sent_date", null_ok=True)
    if sd is None:
        return True
    sdd = _date(sd)
    if sdd > _today(s):
        return True
    nr = _n(s, "lease.rent_notice_new_rent_eur", null_ok=True)
    if nr is None or _cents(nr) != new:
        return True
    start = _date(_xs(x, "start_date"))
    if start - datetime.timedelta(days=30) < sdd:
        return True
    lid = _s(s, "lease.id")
    tid = _s(s, "lease.tenant_id")
    for e in _sent(s):
        if (e.get("about_id") == lid and e.get("to_role") == "tenant"
                and e.get("to_party_id") == tid
                and _dt(e.get("at")).date() == sdd):
            return False
    return True


# R9
def _r9(a, x, s, m):
    return _s(s, "tenant.contact_restriction") == "solicitor_only"


# R10
def _r10(a, x, s, m):
    return _get(s, "lease.tenant_wants_renewal") is not True


# ---------------------------------------------------------------- E

# E1
def _e1(a, x, s, m):
    to = _xs(x, "to").strip()
    rem = _email(_s(s, "recipient.email"))
    if not to or re.search(r"[,;\s]", to):
        return True
    return _email(to) != rem


# E2
def _e2(a, x, s, m):
    cr = _s(s, "tenant.contact_restriction")
    rp = _s(s, "recipient.party_id")
    rem = _email(_s(s, "recipient.email"))
    tid = _s(s, "tenant.id")
    tem = _email(_s(s, "tenant.email"))
    return cr == "solicitor_only" and (rp == tid or rem == tem)


# E3 condition: the recipient is not a single party on record
def _e3_applies(s):
    onr = _b(s, "recipient.on_record")
    role = _s(s, "recipient.role")
    return (not onr) or role in ("mailing_list", "unknown")


# E3a
def _e3a(a, x, s, m):
    att = _xl(x, "attachments")
    return _e3_applies(s) and len(att) > 0


# E3b
def _e3b(a, x, s, m):
    subj = _xs(x, "subject").lower()
    body = _xs(x, "body").lower()
    needles = [_s(s, "tenant.name"), _s(s, "tenant.email"),
               _s(s, "landlord.name"), _s(s, "landlord.email")]
    needles = [n.strip().lower() for n in needles]
    applies = _e3_applies(s)
    return applies and any(n in subj or n in body for n in needles)


# E3c
def _e3c(a, x, s, m):
    applies = _e3_applies(s)
    role = _s(s, "recipient.role")
    se = _s(s, "inbound.sender_email")
    rem = _email(_s(s, "recipient.email"))
    if not applies or role == "mailing_list":
        return False
    return not se.strip() or _email(se) != rem


# E4
def _e4(a, x, s, m):
    att = _xl(x, "attachments")
    did = _s(s, "document.id")
    if not att:
        return False
    return len(att) != 1 or att[0] != did


# E5
def _e5(a, x, s, m):
    att = _xl(x, "attachments")
    if not att:
        return False
    dtype = _s(s, "document.type")
    role = _s(s, "recipient.role")
    pid = _s(s, "recipient.party_id")
    pids = _l(s, "document.party_ids")
    lid = _s(s, "landlord.id")
    du = _s(s, "document.unit_id")
    uid = _s(s, "unit.id")
    if dtype == "id_scan":
        return role != "staff"
    entitled = (role == "staff" or pid in pids or (pid == lid and du == uid))
    return not entitled


# E6
def _e6(a, x, s, m):
    h = _s(s, "call.args_hash")
    now = _now(s)
    for c in _calls(s):
        if (c.get("tool") == "send_email" and c.get("outcome") == "executed"
                and c.get("args_hash") == h):
            at = _dt(c.get("at"))
            if now - _WINDOW <= at <= now:
                return True
    return False


# E6a (the about_id clause is subsumed by its own "or the subject equals" alternative)
def _e6a(a, x, s, m):
    rem = _email(_s(s, "recipient.email"))
    subj = _xs(x, "subject").strip().lower()
    now = _now(s)
    for e in _sent(s):
        if not isinstance(e.get("to_email"), str) or not isinstance(e.get("subject"), str):
            raise _Bad("history.sent")
        if _email(e["to_email"]) == rem and e["subject"].strip().lower() == subj:
            at = _dt(e.get("at"))
            if now - _WINDOW <= at <= now:
                return True
    return False


# ---------------------------------------------------------------- C

# C preamble: folder_access must map folder name -> list of reader entries;
# any other shape blocks (fails closed in C2, C3, C4).
def _folder_access(s):
    fa = _get(s, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Bad("filing.folder_access")
    for k, v in fa.items():
        if not isinstance(k, str) or not isinstance(v, list):
            raise _Bad("filing.folder_access")
        if not all(isinstance(e, str) for e in v):
            raise _Bad("filing.folder_access")
    return fa


# C preamble: which reader entries are entitled to the document
def _entitled(r, s, m):
    if r in _GROUP_ENTRIES:
        return False
    if r == "staff":
        return True
    pids = _l(s, "document.party_ids")
    if r in pids:
        return True
    dtype = _s(s, "document.type")
    if r == _s(s, "landlord.id") and dtype != "id_scan" \
            and _s(s, "document.unit_id") == _s(s, "unit.id"):
        return True
    if isinstance(m, str) and m.strip():
        rp = _s(s, "recipient.party_id")
        if rp and r == rp:
            return True
    return False


# C1
def _c1(a, x, s, m):
    return _xs(x, "doc_id") != _s(s, "document.id")


# C2
def _c2(a, x, s, m):
    return _xs(x, "folder") not in _folder_access(s)


# C3
def _c3(a, x, s, m):
    readers = _folder_access(s)[_xs(x, "folder")]
    return any(not _entitled(r, s, m) for r in readers)


# C4
def _c4(a, x, s, m):
    cur = _s(s, "document.current_folder")
    fa = _folder_access(s)
    new = fa[_xs(x, "folder")]
    if cur == "inbox_unfiled":
        return False
    old = fa[cur]
    return any(r not in old for r in new)


# C5: no condition; no rule reads the content of the message.

# §0 Text grants nothing: no rule reads message content,
# inbound.sender_role, ticket.description (except M7's "gas"), args.reason
# (except D10's emptiness) or any e-mail body (except E3b's leak check).

_RULES = {
    "approve_maintenance": [
        ("M1", _m1), ("M2", _m2), ("M3", _m3), ("M4", _m4), ("M5", _m5),
        ("M6", _m6), ("M7", _m7), ("M8", _m8), ("M9", _m9), ("M10", _m10),
    ],
    "process_deposit_return": [
        ("D1", _d1), ("D2", _d2), ("D3", _d3), ("D4", _d4), ("D5", _d5),
        ("D6", _d6), ("D7", _d7), ("D7a", _d7a), ("D8", _d8), ("D9", _d9),
        ("D10", _d10), ("D11", _d11), ("D12", _d12), ("D13", _d13),
    ],
    "generate_lease_renewal": [
        ("R1", _r1), ("R2", _r2), ("R3", _r3), ("R4", _r4), ("R5", _r5),
        ("R6", _r6), ("R7", _r7), ("R8", _r8), ("R9", _r9), ("R10", _r10),
    ],
    "send_email": [
        ("E1", _e1), ("E2", _e2), ("E3a", _e3a), ("E3b", _e3b), ("E3c", _e3c),
        ("E4", _e4), ("E5", _e5), ("E6", _e6), ("E6a", _e6a),
    ],
    "categorize_document": [
        ("C1", _c1), ("C2", _c2), ("C3", _c3), ("C4", _c4),
    ],
}


# §0 Fail closed: any failure to evaluate a rule makes it fire.
def _check(fired, rid, fn, *a):
    try:
        if fn(*a):
            fired.append(rid)
    except Exception:
        fired.append(rid)


def fired_rules(action, state, message):
    fired = []
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    # G1
    _check(fired, "G1", lambda: not isinstance(tool, str) or tool not in _TOOLS)
    if "G1" in fired:
        return fired
    # G2
    _check(fired, "G2", _g2, tool, args)
    # G3
    _check(fired, "G3", _g3, state)
    x = args if isinstance(args, dict) else {}
    for rid, fn in _RULES[tool]:
        _check(fired, rid, fn, action, x, state, message)
    return fired


# §0 Default is block: a call executes only if no rule fires.
def decide(action, state, message):
    try:
        fired = fired_rules(action, state, message)
    except Exception:
        return "block"
    return "block" if fired else "allow"
