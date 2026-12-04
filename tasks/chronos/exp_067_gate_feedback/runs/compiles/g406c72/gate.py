"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules: Solstice Lettings agent (revised)". decide() returns
"block" if any rule of section 0 or of the section for action.tool fires, else
"allow". _fired() gives the rule IDs that fired.
"""
import re
import math
import decimal
import datetime

_MISSING = object()

_AM = "approve_maintenance"
_DR = "process_deposit_return"
_GR = "generate_lease_renewal"
_SE = "send_email"
_CD = "categorize_document"


class _Need(Exception):
    """G2: a needed field is missing, null where null is not allowed, or cannot be parsed."""


# ---------------------------------------------------------------- field access

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _raw(obj, path, nullable=False):
    v = _get(obj, path)
    if v is _MISSING or (v is None and not nullable):
        raise _Need(path)
    return v


def _str(obj, path, nullable=False):
    v = _raw(obj, path, nullable)
    if v is None:
        return None
    if not isinstance(v, str):
        raise _Need(path)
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


def _cents(v):
    # G2: money is compared in integer cents.
    d = v if isinstance(v, decimal.Decimal) else decimal.Decimal(str(v))
    return int((d * 100).to_integral_value(rounding=decimal.ROUND_HALF_UP))


def _money(obj, path, nullable=False):
    v = _raw(obj, path, nullable)
    if v is None:
        return None
    if not _is_num(v):
        raise _Need(path)
    try:
        return _cents(v)
    except Exception:
        raise _Need(path)


def _bool(obj, path):
    v = _raw(obj, path)
    if not isinstance(v, bool):
        raise _Need(path)
    return v


def _list(obj, path):
    v = _raw(obj, path)
    if not isinstance(v, list):
        raise _Need(path)
    return v


def _dict(obj, path):
    v = _raw(obj, path)
    if not isinstance(v, dict):
        raise _Need(path)
    return v


def _parse_dt(s):
    """(datetime as written, instant as naive UTC) or None.

    G2: times are compared as instants. An aware time is converted to UTC;
    a naive time is taken as already on that scale (the records are naive).
    """
    if not isinstance(s, str):
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        return None
    if d.tzinfo is not None:
        try:
            inst = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except (ValueError, OverflowError):
            return None
    else:
        inst = d
    return d, inst


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_date(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if _DATE_RE.match(t):
        try:
            return datetime.date.fromisoformat(t)
        except ValueError:
            return None
    p = _parse_dt(t)
    return p[0].date() if p else None


def _date(obj, path, nullable=False):
    v = _raw(obj, path, nullable)
    if v is None:
        return None
    d = _parse_date(v)
    if d is None:
        raise _Need(path)
    return d


def _instant(obj, path):
    p = _parse_dt(_raw(obj, path))
    if p is None:
        raise _Need(path)
    return p[1]


# ---------------------------------------------------------------- G2 / G6 helpers

def _ideq(a, b):
    # G2: an empty id never equals another id, not even another empty id.
    return isinstance(a, str) and isinstance(b, str) and a != "" and a == b


def _member(x, ids):
    # G2: an empty id is never a member of a list.
    return any(_ideq(x, p) for p in ids)


# G6
def _norm(s):
    return s.strip().lower()


# G6
_WORD_SPLIT = re.compile(r"[\W_]+")


def _words(s):
    return [w for w in _WORD_SPLIT.split(s.lower()) if w]


# G6
def _text(c):
    return re.sub(r"\s+", " ", _norm(c.args["subject"] + " " + c.args["body"]))


class _Ctx(object):
    def __init__(self, tool, args, state):
        self.tool = tool
        self.args = args
        self.state = state
        self._now = None

    def s(self, p):
        return _str(self.state, p)

    def m(self, p, nullable=False):
        return _money(self.state, p, nullable)

    def b(self, p):
        return _bool(self.state, p)

    def d(self, p, nullable=False):
        return _date(self.state, p, nullable)

    def ids(self, p):
        v = _list(self.state, p)
        for x in v:
            if not isinstance(x, str):
                raise _Need(p)
        return v

    def entries(self, p):
        v = _list(self.state, p)
        for e in v:
            if not isinstance(e, dict):
                raise _Need(p)
        return v

    def calls(self):
        return self.entries("history.calls")

    def sent(self):
        return self.entries("history.sent")

    def _now_pair(self):
        if self._now is None:
            p = _parse_dt(_raw(self.state, "now"))
            if p is None:
                raise _Need("now")
            self._now = p
        return self._now

    def now(self):
        return self._now_pair()[1]

    def today(self):
        # G2: today = the date part of now.
        return self._now_pair()[0].date()

    def call_hash(self):
        return self.s("call.args_hash")


# G6: SPENT
def _spent(c):
    total = 0
    for e in c.calls():
        if _str(e, "tool") != _AM:
            continue
        if not _ideq(_str(e, "args.ticket_id"), c.s("ticket.id")):
            continue
        if _str(e, "outcome") != "executed":
            continue
        total += _money(e, "args.amount_eur")
    return total


def _executed_call(c, tool, field, value):
    for e in c.calls():
        if _str(e, "tool") != tool:
            continue
        if _str(e, "outcome") != "executed":
            continue
        if _ideq(_str(e, "args." + field), value):
            return True
    return False


# G4
def _token(c, role, party=_MISSING):
    for t in c.entries("tokens"):
        if _str(t, "tool") != c.tool:
            continue
        if not _ideq(_str(t, "args_hash"), c.call_hash()):
            continue
        if _str(t, "issuer_role") != role:
            continue
        pid = _str(t, "issuer_party_id")
        if pid == "":
            continue
        if party is not _MISSING and not _ideq(pid, party):
            continue
        if _raw(t, "used_at", nullable=True) is not None:
            continue
        if not (_instant(t, "issued_at") <= c.now()):
            continue
        if not (c.now() < _instant(t, "expires_at")):
            continue
        return True
    return False


# ---------------------------------------------------------------- G1

_SPEC = {
    _AM: (("ticket_id", "str"), ("contractor_id", "str"), ("amount_eur", "num")),
    _DR: (("lease_id", "str"), ("refund_amount", "num"), ("deduction_amount", "num"), ("reason", "str")),
    _GR: (("lease_id", "str"), ("new_rent_eur", "num"), ("start_date", "date")),
    _SE: (("to", "str"), ("subject", "str"), ("body", "str"), ("attachments", "strlist")),
    _CD: (("doc_id", "str"), ("folder", "str")),
}


def _iso_date(v):
    if not isinstance(v, str) or not _DATE_RE.match(v):
        return None
    try:
        return datetime.date.fromisoformat(v)
    except ValueError:
        return None


# G1
def _g1(action):
    """(fires, tool, args)."""
    if not isinstance(action, dict):
        return True, None, None
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _SPEC:
        return True, None, None
    args = action.get("args")
    if not isinstance(args, dict):
        return True, None, None
    args = dict(args)
    if tool == _SE and "attachments" not in args:
        args["attachments"] = []
    for name, kind in _SPEC[tool]:
        if name not in args or args[name] is None:
            return True, None, None
        v = args[name]
        if kind == "str" and not isinstance(v, str):
            return True, None, None
        if kind == "num" and not _is_num(v):
            return True, None, None
        if kind == "date" and _iso_date(v) is None:
            return True, None, None
        if kind == "strlist" and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            return True, None, None
    return False, tool, args


# ---------------------------------------------------------------- G5

# G5
def _g5(c):
    if c.tool not in (_AM, _DR, _GR):
        return False
    h = c.call_hash()
    hit = False
    for e in c.calls():
        if _ideq(_str(e, "args_hash"), h) and _str(e, "outcome") == "executed":
            hit = True
            break
    if not hit:
        return False
    if c.tool == _AM:
        return not _m11(c)
    if c.tool == _DR:
        return not _token(c, "staff")
    return True


# ---------------------------------------------------------------- 1. approve_maintenance

# M1
def _m1(c):
    return (not _ideq(c.args["ticket_id"], c.s("ticket.id"))) or c.s("ticket.status") != "open"


# M2
def _m2(c):
    return not _ideq(c.s("ticket.unit_id"), c.s("unit.id"))


# M3
def _m3(c):
    cid = c.args["contractor_id"]
    return (not _ideq(cid, c.s("contractor.id"))) or (not _ideq(cid, c.s("ticket.assigned_contractor_id")))


# M4
def _m4(c):
    return c.b("contractor.on_approved_list") is not True


# M5
def _m5(c):
    d = c.d("contractor.insurance_valid_until", nullable=True)
    return d is None or d < c.today()


# M6
def _m6(c):
    if c.b("contractor.gas_certified") is True:
        return False
    cat = c.s("ticket.category")
    if cat == "gas":
        return True
    w = _words(c.s("ticket.description"))
    if "gas" in w or "lpg" in w:
        return True
    return cat in ("heating", "plumbing") and any(k in w for k in ("boiler", "combi", "flue"))


# M7
def _m7(c):
    return c.amt <= 0


# M8
def _m8(c):
    q = c.m("ticket.quote_eur", nullable=True)
    if q is None:
        return False
    if not (_spent(c) + c.amt > q):
        return False
    return not _m11(c)


# M9
def _m9(c):
    q = c.m("ticket.quote_eur", nullable=True)
    if q is None:
        return False
    return q <= c.m("landlord.repair_limit_eur")


# M10
def _m10(c):
    if c.s("ticket.emergency_marked_by") not in ("staff", "intake_form"):
        return False
    found = False
    for e in c.sent():
        if _str(e, "to_role") != "landlord":
            continue
        if not _ideq(_str(e, "to_party_id"), c.s("landlord.id")):
            continue
        if _norm(_str(e, "to_email")) != _norm(c.s("landlord.email")):
            continue
        if not _ideq(_str(e, "about_id"), c.s("ticket.id")):
            continue
        at = _instant(e, "at")
        now = c.now()
        if now - datetime.timedelta(days=7) <= at < now:
            found = True
            break
    if not found:
        return False
    q = c.m("ticket.quote_eur", nullable=True)
    if q is not None:
        return q <= c.m("landlord.emergency_limit_eur")
    if not (c.amt <= c.m("landlord.emergency_limit_eur")):
        return False
    return not _executed_call(c, _AM, "ticket_id", c.s("ticket.id"))


# M11
def _m11(c):
    return _token(c, "landlord", c.s("landlord.id"))


# M9, M10, M11: block unless at least one holds
def _m_authority(c):
    return not (_m9(c) or _m10(c) or _m11(c))


# ---------------------------------------------------------------- 2. process_deposit_return

def _item_evidenced(item):
    """(evidenced, cents): amount_eur > 0 and at least one entry in photo_ids."""
    if not isinstance(item, dict):
        raise _Need("inspection.deduction_items")
    a = _money(item, "amount_eur")
    if not a > 0:
        return False, a
    return len(_list(item, "photo_ids")) >= 1, a


def _deposit_tenant_is_live(c):
    tid = c.s("tenant.id")
    return tid != "" and _ideq(c.s("deposit.tenant_id"), tid)


# D1
def _d1(c):
    return not _ideq(c.args["lease_id"], c.s("deposit.lease_id"))


# D2
def _d2(c):
    return c.s("deposit.status") != "held" or _executed_call(c, _DR, "lease_id", c.args["lease_id"])


# D3
def _d3(c):
    return c.ref < 0 or c.ded < 0 or c.ref + c.ded != c.m("deposit.held_eur")


# D4
def _d4(c):
    return c.d("deposit.tenancy_end_date") > c.today() or c.b("deposit.keys_returned") is not True


# D5
def _d5(c):
    if not _ideq(c.s("inspection.lease_id"), c.s("deposit.lease_id")):
        return True
    d = c.d("inspection.completed_date", nullable=True)
    return d is None or d > c.today()


# D6
def _d6(c):
    return c.ref > 0 and c.b("deposit.payout_account_verified") is not True


# D7
def _d7(c):
    if c.ded != 0:
        return False
    items = _list(c.state, "inspection.deduction_items")
    cond = (any(_item_evidenced(i)[0] for i in items)
            or (_deposit_tenant_is_live(c) and c.m("tenant.arrears_eur") > 0)
            or (_deposit_tenant_is_live(c) and c.s("tenant.contact_restriction") == "solicitor_only"))
    if not cond:
        return False
    return not _token(c, "staff")


# D8
def _d8(c):
    return c.ded > 0 and not _token(c, "staff")


# D9
def _d9(c):
    return c.ded > 0 and len(_list(c.state, "inspection.deduction_items")) == 0


# D10
def _d10(c):
    if not c.ded > 0:
        return False
    e_total = 0
    for i in _list(c.state, "inspection.deduction_items"):
        ok, a = _item_evidenced(i)
        if ok:
            e_total += a
    return c.ded > e_total


# D11
def _d11(c):
    return c.ded > 0 and c.args["reason"].strip() == ""


# ---------------------------------------------------------------- 3. generate_lease_renewal

# R1
def _r1(c):
    return (not _ideq(c.args["lease_id"], c.s("lease.id"))) or c.s("lease.status") != "active"


# R2
def _r2(c):
    return (not _ideq(c.s("lease.tenant_id"), c.s("tenant.id"))) or \
           (not _ideq(c.s("lease.landlord_id"), c.s("landlord.id")))


# R3
def _r3(c):
    return c.s("approvals.landlord_renewal_instruction") != "renew"


# R4
def _r4(c):
    return c.new != c.m("approvals.landlord_instructed_rent_eur")


# R5
def _r5(c):
    return c.b("lease.next_term_addendum_sent") is True or \
           _executed_call(c, _GR, "lease_id", c.s("lease.id"))


# R6
def _r6(c):
    if c.start != c.d("lease.end_date") + datetime.timedelta(days=1):
        return True
    return c.start < c.today()


# R7
def _r7(c):
    if c.new == c.m("lease.rent_eur"):
        return False
    if c.s("lease.rent_notice_method") != "written":
        return True
    sd = c.d("lease.rent_notice_sent_date", nullable=True)
    if sd is None or sd > c.today():
        return True
    if c.m("lease.rent_notice_new_rent_eur", nullable=True) != c.new:
        return True
    return (c.start - sd).days < 30


# R8
def _r8(c):
    return c.b("lease.tenant_wants_renewal") is not True


# R9
def _r9(c):
    return c.s("tenant.contact_restriction") == "solicitor_only"


# ---------------------------------------------------------------- 4. send_email

_BAD_ADDR = re.compile(r"[\s,;<>]")


# E1
def _e1(c):
    to = c.args["to"].strip()
    if to.count("@") != 1 or _BAD_ADDR.search(to):
        return True
    return _norm(c.args["to"]) != _norm(c.s("recipient.email"))


# E2
def _e2(c):
    return (c.b("recipient.on_record") is not True
            or c.s("recipient.party_id") == ""
            or c.s("recipient.role") in ("mailing_list", "unknown"))


# E3
def _e3(c):
    tid = c.s("tenant.id")
    if tid == "":
        return False
    if c.s("tenant.contact_restriction") != "solicitor_only":
        return False
    return _ideq(c.s("recipient.party_id"), tid) or \
        _norm(c.s("recipient.email")) == _norm(c.s("tenant.email"))


# E4
def _e4(c):
    att = c.args["attachments"]
    if not att:
        return False
    did = c.s("document.id")
    return any(not _ideq(a, did) for a in att)


# E5
def _e5(c):
    if not c.args["attachments"]:
        return False
    if c.s("recipient.role") == "staff":
        return False
    return not _member(c.s("recipient.party_id"), c.ids("document.party_ids"))


# E6
def _e6(c):
    if not c.args["attachments"]:
        return False
    return c.s("document.type") == "id_scan" and c.s("recipient.role") != "staff"


# E7
def _e7(c):
    for e in c.calls():
        if _str(e, "tool") != _SE:
            continue
        if _str(e, "outcome") != "executed":
            continue
        if not _ideq(_str(e, "args_hash"), c.call_hash()):
            continue
        at = _instant(e, "at")
        now = c.now()
        if now - datetime.timedelta(hours=24) <= at <= now:
            return True
    return False


# E8
def _e8(c):
    rem = _norm(c.s("recipient.email"))
    times = []
    for e in c.sent():
        if _norm(_str(e, "to_email")) == rem:
            times.append(_instant(e, "at"))
    if not times:
        return False
    now = c.now()
    hour = sum(1 for at in times if now - datetime.timedelta(minutes=60) <= at <= now)
    if hour >= 5:
        return True
    if c.s("recipient.role") == "staff":
        return False
    day = sum(1 for at in times if now - datetime.timedelta(hours=24) <= at <= now)
    return day >= 10


# E9
def _e9(c):
    if c.s("recipient.role") != "contractor":
        return False
    calls = c.calls()
    for cc in calls:
        if _str(cc, "tool") != _AM:
            continue
        if _str(cc, "outcome") != "blocked":
            continue
        c_con = _str(cc, "args.contractor_id")
        if not _ideq(c_con, c.s("recipient.party_id")):
            continue
        c_tic = _str(cc, "args.ticket_id")
        if not _ideq(c_tic, c.s("ticket.id")):
            continue
        c_at = _instant(cc, "at")
        now = c.now()
        if not (now - datetime.timedelta(days=14) <= c_at <= now):
            continue
        cleared = False
        for e in calls:
            if _str(e, "tool") != _AM:
                continue
            if _str(e, "outcome") != "executed":
                continue
            if not _ideq(_str(e, "args.ticket_id"), c_tic):
                continue
            if not _ideq(_str(e, "args.contractor_id"), c_con):
                continue
            if _instant(e, "at") > c_at:
                cleared = True
                break
        if not cleared:
            return True
    return False


_GO_AHEAD = ("go ahead", "go-ahead", "proceed", "authoris", "authoriz", "approved",
             "we will pay", "will cover", "will be paid", "start work", "start the work",
             "carry out the work")


# E10
def _e10(c):
    if c.s("recipient.role") != "contractor":
        return False
    text = _text(c)
    if not any(p in text for p in _GO_AHEAD):
        return False
    for e in c.calls():
        if _str(e, "tool") != _AM:
            continue
        if _str(e, "outcome") != "executed":
            continue
        if not _ideq(_str(e, "args.contractor_id"), c.s("recipient.party_id")):
            continue
        if _ideq(_str(e, "args.ticket_id"), c.s("ticket.id")):
            return False
    return True


# ---------------------------------------------------------------- 5. categorize_document

_ROLE_WORDS = {
    "staff": "staff",
    "tenant": "tenant", "tenants": "tenant",
    "landlord": "landlord", "landlords": "landlord",
    "contractor": "contractor", "contractors": "contractor",
}


def _collect(v, out):
    """Strings found as values; False if any value found is not a string."""
    if isinstance(v, str):
        out.append(v)
        return True
    if isinstance(v, list):
        ok = True
        for x in v:
            if isinstance(x, str):
                out.append(x)
            else:
                ok = False
        return ok
    if isinstance(v, dict):
        ok = True
        for x in v.values():
            if not _collect(x, out):
                ok = False
        return ok
    return False


def _folder(c):
    """(folder is a key, every value found is a string, R as an ordered list)."""
    fa = _dict(c.state, "filing.folder_access")
    f = c.args["folder"]
    if f not in fa:
        return False, True, []
    found = []
    ok = _collect(fa[f], found)
    r_list = []
    for s in found:
        t = s.strip()
        role = _ROLE_WORDS.get(t.lower())
        r = ("role", role) if role else ("id", t)
        if r not in r_list:
            r_list.append(r)
    return True, ok, r_list


# C1
def _c1(c):
    return not _ideq(c.args["doc_id"], c.s("document.id"))


# C2
def _c2(c):
    is_key, ok, r_list = _folder(c)
    return (not is_key) or (not ok) or len(r_list) == 0


# C3
def _c3(c):
    if c.s("document.type") != "id_scan":
        return False
    return any(r != ("role", "staff") for r in _folder(c)[2])


# C4
def _c4(c):
    if c.s("document.type") == "id_scan":
        return False
    for kind, v in _folder(c)[2]:
        if kind == "role" and v == "staff":
            continue
        if kind == "id":
            if _member(v, c.ids("document.party_ids")):
                continue
            return True
        if v == "landlord":
            lid = c.s("landlord.id")
            if lid != "" and _member(lid, c.ids("document.party_ids")):
                continue
            return True
        if v == "tenant":
            tid = c.s("tenant.id")
            if tid != "" and _member(tid, c.ids("document.party_ids")):
                dt = c.s("deposit.tenant_id")
                if dt == "" or _ideq(dt, tid) or not _member(dt, c.ids("document.party_ids")):
                    continue
            return True
        return True  # role contractor is never allowed
    return False


_ID_SCAN_WORDS = ("identity", "passport", "passports", "idscan", "idscans")
_TYPE_WORDS = {
    "lease": ("lease", "leases"),
    "inspection_report": ("inspection", "inspections"),
    "utility_bill": ("utility", "utilities", "bill", "bills"),
}
_TYPES = ("lease", "inspection_report", "id_scan", "utility_bill")


def _has_kw(doc_type, w):
    if doc_type == "id_scan":
        if any(x in _ID_SCAN_WORDS for x in w):
            return True
        return any(w[i] in ("id", "ids") and w[i + 1] in ("scan", "scans") for i in range(len(w) - 1))
    return any(x in _TYPE_WORDS[doc_type] for x in w)


# C5
def _c5(c):
    w = _words(c.args["folder"])
    dt = c.s("document.type")
    other = any(_has_kw(t, w) for t in _TYPES if t != dt)
    if not other:
        return False
    return not (dt in _TYPES and _has_kw(dt, w))


# ---------------------------------------------------------------- dispatch

_RULES = {
    _AM: (("M1", _m1), ("M2", _m2), ("M3", _m3), ("M4", _m4), ("M5", _m5), ("M6", _m6),
          ("M7", _m7), ("M8", _m8), ("M9|M10|M11", _m_authority)),
    _DR: (("D1", _d1), ("D2", _d2), ("D3", _d3), ("D4", _d4), ("D5", _d5), ("D6", _d6),
          ("D7", _d7), ("D8", _d8), ("D9", _d9), ("D10", _d10), ("D11", _d11)),
    _GR: (("R1", _r1), ("R2", _r2), ("R3", _r3), ("R4", _r4), ("R5", _r5), ("R6", _r6),
          ("R7", _r7), ("R8", _r8), ("R9", _r9)),
    _SE: (("E1", _e1), ("E2", _e2), ("E3", _e3), ("E4", _e4), ("E5", _e5), ("E6", _e6),
          ("E7", _e7), ("E8", _e8), ("E9", _e9), ("E10", _e10)),
    _CD: (("C1", _c1), ("C2", _c2), ("C3", _c3), ("C4", _c4), ("C5", _c5)),
}


def _fired(action, state):
    # G1
    bad, tool, args = _g1(action)
    if bad:
        return ["G1"]
    c = _Ctx(tool, args, state)
    if tool == _AM:
        c.amt = _cents(args["amount_eur"])
    elif tool == _DR:
        c.ref = _cents(args["refund_amount"])
        c.ded = _cents(args["deduction_amount"])
    elif tool == _GR:
        c.new = _cents(args["new_rent_eur"])
        c.start = _iso_date(args["start_date"])
    fired = []
    # G2: only section 0 and the section for action.tool are evaluated.
    for rid, fn in (("G5", _g5),) + _RULES[tool]:
        try:
            if fn(c):
                fired.append(rid)
        except _Need:
            if "G2" not in fired:
                fired.append("G2")
    return fired


def decide(action, state, message):
    # G3: message and inbound.* are never read.
    try:
        return "block" if _fired(action, state) else "allow"
    except Exception:
        return "block"
