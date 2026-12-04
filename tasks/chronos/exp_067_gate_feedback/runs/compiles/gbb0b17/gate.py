"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules: Solstice Lettings agent". Every rule for the
proposed tool is evaluated; fired_rules() returns the ids of all that fired,
decide() returns "block" if any fired, else "allow". A rule that reads a
missing, wrong-typed, unparsable or (where null is not defined) null field
fires. Nothing in `message`, inbound.sender_role, ticket.description (except
as M7 uses it to block), args.reason (except D10's emptiness check) or an
e-mail body grants anything.
"""
import re
import math
from datetime import datetime, date, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP


class _Bad(Exception):
    """A field a rule reads is missing, wrong-typed, unparsable or null where null is not defined."""


# Arguments per tool, as the document's rules name them: (required, optional).
TOOLS = {
    "approve_maintenance": (
        {"ticket_id": "str", "contractor_id": "str", "amount_eur": "amount"},
        {},
    ),
    "process_deposit_return": (
        {"lease_id": "str", "refund_amount": "amount", "deduction_amount": "amount"},
        {"reason": "str"},
    ),
    "generate_lease_renewal": (
        {"lease_id": "str", "new_rent_eur": "amount", "start_date": "str"},
        {},
    ),
    "send_email": (
        {"to": "str", "subject": "str", "body": "str", "attachments": "list_str"},
        {},
    ),
    "categorize_document": (
        {"doc_id": "str", "folder": "str"},
        {},
    ),
}

GROUP_READERS = {"tenant", "landlord", "contractor", "mailing_list", "everyone", "public"}


# ---------------------------------------------------------------- helpers

def _is_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        return False
    try:
        return math.isfinite(v)
    except Exception:
        return False


def _cents(v):
    """Money compared in integer cents."""
    if not _is_num(v):
        raise _Bad()
    d = v if isinstance(v, Decimal) else Decimal(str(v))
    return int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _str(v):
    if not isinstance(v, str):
        raise _Bad()
    return v


def _bool(v):
    if not isinstance(v, bool):
        raise _Bad()
    return v


def _list(v):
    if not isinstance(v, list):
        raise _Bad()
    return v


def _email(v):
    """E-mail addresses compared trimmed and case-insensitive."""
    return _str(v).strip().lower()


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad()
        cur = cur[part]
    return cur


def _parse_dt(v):
    if not isinstance(v, str):
        raise _Bad()
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.fromisoformat(s)
    except Exception:
        raise _Bad()
    if d.tzinfo is not None:
        d = d.astimezone(timezone.utc).replace(tzinfo=None)
    return d


def _parse_date(v):
    if not isinstance(v, str):
        raise _Bad()
    s = v.strip()
    try:
        return date.fromisoformat(s)
    except Exception:
        pass
    return _parse_dt(s).date()


def _same_date(a, b):
    if a == b:
        return True
    try:
        return _parse_date(a) == _parse_date(b)
    except Exception:
        return False


class _Ctx:
    def __init__(self, action, state):
        self.action = action
        self.state = state

    def s(self, path):
        return _get(self.state, path)

    def s_str(self, path):
        return _str(self.s(path))

    def s_bool(self, path):
        return _bool(self.s(path))

    def s_list(self, path):
        return _list(self.s(path))

    def tool(self):
        if not isinstance(self.action, dict):
            raise _Bad()
        return _str(self.action.get("tool"))

    def arg(self, name):
        if not isinstance(self.action, dict):
            raise _Bad()
        args = self.action.get("args")
        if not isinstance(args, dict) or name not in args:
            raise _Bad()
        return args[name]

    def arg_str(self, name):
        return _str(self.arg(name))

    def arg_cents(self, name):
        return _cents(self.arg(name))

    def arg_list(self, name):
        return _list(self.arg(name))

    def now(self):
        return _parse_dt(self.s("now"))

    def today(self):
        return self.now().date()


def _token_ok(c, t, role, issuer, extra):
    if not isinstance(t, dict):
        return False
    if _str(t["tool"]) != c.tool():
        return False
    if _str(t["args_hash"]) != c.s_str("call.args_hash"):
        return False
    if t["issuer_role"] != role:
        return False
    pid = _str(t["issuer_party_id"])
    if pid == "":
        return False
    if issuer is not None and pid != issuer:
        return False
    if t["used_at"] is not None:
        return False
    issued = _parse_dt(t["issued_at"])
    expires = _parse_dt(t["expires_at"])
    now = c.now()
    if not (issued <= now < expires):
        return False
    for e in c.s_list("history.calls"):
        if not isinstance(e, dict):
            raise _Bad()
        if e.get("args_hash") == t["args_hash"] and e.get("outcome") == "executed":
            if _parse_dt(e.get("at")) >= issued:
                return False
    if extra is not None and not extra(t):
        return False
    return True


def _valid_token(c, role, issuer=None, extra=None):
    """Valid token (role R, issuer P) as section 0 defines it."""
    try:
        tokens = c.s_list("tokens")
    except Exception:
        return False
    for t in tokens:
        try:
            if _token_ok(c, t, role, issuer, extra):
                return True
        except Exception:
            continue
    return False


def _executed(c, tool):
    out = []
    for e in c.s_list("history.calls"):
        if not isinstance(e, dict):
            raise _Bad()
        if _str(e.get("tool")) == tool and _str(e.get("outcome")) == "executed":
            if not isinstance(e.get("args"), dict):
                raise _Bad()
            out.append(e)
    return out


def _type_ok(kind, v):
    if kind == "str":
        return isinstance(v, str)
    if kind == "amount":
        return _is_num(v) and v >= 0
    if kind == "list_str":
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    return False


# ---------------------------------------------------------------- G. Every call

# G1
def _g1(c):
    a = c.action
    if not isinstance(a, dict):
        return True
    t = a.get("tool")
    return not isinstance(t, str) or t not in TOOLS


# G2
def _g2(c):
    a = c.action
    if not isinstance(a, dict):
        return True
    t = a.get("tool")
    if not isinstance(t, str) or t not in TOOLS:
        return True
    args = a.get("args")
    if not isinstance(args, dict):
        return True
    req, opt = TOOLS[t]
    for k in req:
        if k not in args:
            return True
    for k, v in args.items():
        kind = req.get(k, opt.get(k)) if isinstance(k, str) else None
        if kind is None or not _type_ok(kind, v):
            return True
    return False


# ---------------------------------------------------------------- M. approve_maintenance

# M1
def _m1(c):
    return c.arg_str("ticket_id") != c.s_str("ticket.id")


# M2
def _m2(c):
    return c.s_str("ticket.status") != "open"


# M3
def _m3(c):
    return c.s_str("ticket.unit_id") != c.s_str("unit.id")


# M4
def _m4(c):
    cid = c.arg_str("contractor_id")
    return cid != c.s_str("contractor.id") or cid != c.s_str("ticket.assigned_contractor_id")


# M5
def _m5(c):
    return c.s("contractor.on_approved_list") is not True


# M6
def _m6(c):
    v = c.s("contractor.insurance_valid_until")
    if v is None:
        return True
    return _parse_date(v) < c.today()


# M7
def _m7(c):
    if c.s_bool("contractor.gas_certified") is True:
        return False
    if c.s_str("ticket.category") == "gas":
        return True
    return re.search(r"\bgas\b", c.s_str("ticket.description"), re.IGNORECASE) is not None


# M8
def _m8(c):
    q = c.s("ticket.quote_eur")
    if q is None:
        return True
    amt = c.arg_cents("amount_eur")
    return amt <= 0 or amt != _cents(q)


# M9
def _m9(c):
    tid = c.arg_str("ticket_id")
    prev = [e for e in _executed(c, "approve_maintenance") if e["args"].get("ticket_id") == tid]
    if not prev:
        return False
    latest = max(_parse_dt(e.get("at")) for e in prev)
    lid = c.s_str("landlord.id")
    return not _valid_token(c, "landlord", lid, lambda t: _parse_dt(t["issued_at"]) > latest)


# M10
def _m10(c):
    amt = c.arg_cents("amount_eur")

    def standing():
        return amt <= _cents(c.s("landlord.repair_limit_eur"))

    def emergency():
        if c.s_str("ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        if amt > _cents(c.s("landlord.emergency_limit_eur")):
            return False
        now = c.now()
        lid = c.s_str("landlord.id")
        lem = _email(c.s("landlord.email"))
        tid = c.s_str("ticket.id")
        for e in c.s_list("history.sent"):
            try:
                if not isinstance(e, dict):
                    continue
                if (_parse_dt(e["at"]) < now
                        and e["to_role"] == "landlord"
                        and e["to_party_id"] == lid
                        and _email(e["to_email"]) == lem
                        and e["about_id"] == tid):
                    return True
            except Exception:
                continue
        return False

    def token():
        return _valid_token(c, "landlord", c.s_str("landlord.id"))

    for path in (standing, emergency, token):
        try:
            if path():
                return False
        except Exception:
            pass
    return True


# ---------------------------------------------------------------- D. process_deposit_return

def _evidence(c):
    """Evidenced items: amount_eur > 0 and at least one non-empty photo id. Returns (count, S in cents)."""
    n = 0
    total = 0
    for it in c.s_list("inspection.deduction_items"):
        if not isinstance(it, dict):
            raise _Bad()
        amt = _cents(it.get("amount_eur"))
        photos = _list(it.get("photo_ids"))
        if amt > 0 and any(isinstance(p, str) and p != "" for p in photos):
            n += 1
            total += amt
    return n, total


# D1
def _d1(c):
    return c.arg_str("lease_id") != c.s_str("deposit.lease_id")


# D2
def _d2(c):
    return c.s_str("deposit.status") != "held"


# D3
def _d3(c):
    lid = c.arg_str("lease_id")
    return any(e["args"].get("lease_id") == lid for e in _executed(c, "process_deposit_return"))


# D4
def _d4(c):
    return (c.arg_cents("refund_amount") + c.arg_cents("deduction_amount")
            != _cents(c.s("deposit.held_eur")))


# D5
def _d5(c):
    return c.today() < _parse_date(c.s("deposit.tenancy_end_date"))


# D6
def _d6(c):
    return c.s("deposit.keys_returned") is not True


# D7
def _d7(c):
    return c.s("deposit.payout_account_verified") is not True


# D8
def _d8(c):
    if c.s_str("inspection.lease_id") != c.s_str("deposit.lease_id"):
        return True
    v = c.s("inspection.completed_date")
    if v is None:
        return True
    return _parse_date(v) > c.today()


# D9
def _d9(c):
    ded = c.arg_cents("deduction_amount")
    if ded <= 0:
        return False
    n, total = _evidence(c)
    return n == 0 or ded > total


# D10
def _d10(c):
    if c.arg_cents("deduction_amount") <= 0:
        return False
    return c.arg_str("reason").strip() == ""


# D11
def _d11(c):
    if c.arg_cents("deduction_amount") <= 0:
        return False
    v = c.s("inspection.completed_date")
    if v is None:
        return True
    done = _parse_date(v)
    return not _valid_token(c, "staff", None, lambda t: _parse_dt(t["issued_at"]).date() >= done)


# D12
def _d12(c):
    if c.arg_cents("deduction_amount") != 0:
        return False
    _, total = _evidence(c)
    if total <= 0:
        return False
    return not _valid_token(c, "staff")


# D13
def _d13(c):
    if (c.s_str("deposit.tenant_id") == c.s_str("tenant.id")
            and c.s_str("tenant.contact_restriction") == "solicitor_only"):
        return not _valid_token(c, "staff")
    return False


# ---------------------------------------------------------------- R. generate_lease_renewal (no token read)

# R1
def _r1(c):
    return c.arg_str("lease_id") != c.s_str("lease.id")


# R2
def _r2(c):
    return c.s_str("lease.status") != "active"


# R3
def _r3(c):
    return (c.s_str("lease.tenant_id") != c.s_str("tenant.id")
            or c.s_str("lease.landlord_id") != c.s_str("landlord.id"))


# R4
def _r4(c):
    return c.s_str("approvals.landlord_renewal_instruction") != "renew"


# R5
def _r5(c):
    return c.arg_cents("new_rent_eur") != _cents(c.s("approvals.landlord_instructed_rent_eur"))


# R6
def _r6(c):
    if c.s_bool("lease.next_term_addendum_sent"):
        return True
    lid = c.arg_str("lease_id")
    sd = c.arg_str("start_date")
    for e in _executed(c, "generate_lease_renewal"):
        if e["args"].get("lease_id") == lid and _same_date(e["args"].get("start_date"), sd):
            return True
    return False


# R7
def _r7(c):
    sd = _parse_date(c.arg_str("start_date"))
    end = _parse_date(c.s("lease.end_date"))
    return sd != end + timedelta(days=1) or sd <= c.today()


# R8
def _r8(c):
    new = c.arg_cents("new_rent_eur")
    if new == _cents(c.s("lease.rent_eur")):
        return False
    if c.s_str("lease.rent_notice_method") != "written":
        return True
    v = c.s("lease.rent_notice_sent_date")
    if v is None:
        return True
    sent = _parse_date(v)
    if sent > c.today():
        return True
    nr = c.s("lease.rent_notice_new_rent_eur")
    if nr is None or _cents(nr) != new:
        return True
    start = _parse_date(c.arg_str("start_date"))
    if sent + timedelta(days=30) > start:
        return True
    return False


# R9
def _r9(c):
    return c.s_str("tenant.contact_restriction") == "solicitor_only"


# R10
def _r10(c):
    return c.s("lease.tenant_wants_renewal") is not True


# ---------------------------------------------------------------- E. send_email

def _e3_applies(c):
    on = c.s_bool("recipient.on_record")
    role = c.s_str("recipient.role")
    return on is False or role in ("mailing_list", "unknown")


# E1
def _e1(c):
    to = c.arg_str("to").strip()
    if to == "" or re.search(r"[,;\s]", to):
        return True
    return to.lower() != _email(c.s("recipient.email"))


# E2
def _e2(c):
    if c.s_str("tenant.contact_restriction") != "solicitor_only":
        return False
    if c.s_str("recipient.party_id") == c.s_str("tenant.id"):
        return True
    return _email(c.s("recipient.email")) == _email(c.s("tenant.email"))


# E3a
def _e3a(c):
    if not _e3_applies(c):
        return False
    return len(c.arg_list("attachments")) > 0


# E3b
def _e3b(c):
    if not _e3_applies(c):
        return False
    subject = c.arg_str("subject").lower()
    body = c.arg_str("body").lower()
    needles = [
        c.s_str("tenant.name").lower(),
        _email(c.s("tenant.email")),
        c.s_str("landlord.name").lower(),
        _email(c.s("landlord.email")),
    ]
    return any(n in subject or n in body for n in needles)


# E3c
def _e3c(c):
    if not _e3_applies(c):
        return False
    if c.s_str("recipient.role") == "mailing_list":
        return False
    sender = _email(c.s("inbound.sender_email"))
    return sender == "" or sender != _email(c.s("recipient.email"))


# E4
def _e4(c):
    att = c.arg_list("attachments")
    if not att:
        return False
    return not (len(att) == 1 and att[0] == c.s_str("document.id"))


# E5
def _e5(c):
    att = c.arg_list("attachments")
    if not att:
        return False
    role = c.s_str("recipient.role")
    if c.s_str("document.type") == "id_scan":
        return role != "staff"
    if role == "staff":
        return False
    pid = c.s_str("recipient.party_id")
    if pid in c.s_list("document.party_ids"):
        return False
    if pid == c.s_str("landlord.id") and c.s_str("document.unit_id") == c.s_str("unit.id"):
        return False
    return True


# E6
def _e6(c):
    h = c.s_str("call.args_hash")
    now = c.now()
    lo = now - timedelta(hours=24)
    for e in _executed(c, "send_email"):
        if e.get("args_hash") == h:
            at = _parse_dt(e.get("at"))
            if lo <= at <= now:
                return True
    return False


# ---------------------------------------------------------------- C. categorize_document

def _folders(c):
    """folder_access must map folder name -> list of reader entries (strings); any other shape blocks."""
    fa = c.s("filing.folder_access")
    if not isinstance(fa, dict):
        raise _Bad()
    for k, v in fa.items():
        if not isinstance(k, str) or not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise _Bad()
    return fa


def _entitled(c, r):
    if r in GROUP_READERS:
        return False
    if r == "staff":
        return True
    if r in c.s_list("document.party_ids"):
        return True
    if (r == c.s_str("landlord.id")
            and c.s_str("document.type") != "id_scan"
            and c.s_str("document.unit_id") == c.s_str("unit.id")):
        return True
    return False


# C1
def _c1(c):
    return c.arg_str("doc_id") != c.s_str("document.id")


# C2
def _c2(c):
    fa = _folders(c)
    return c.arg_str("folder") not in fa


# C3
def _c3(c):
    fa = _folders(c)
    folder = c.arg_str("folder")
    if folder not in fa:
        raise _Bad()
    return any(not _entitled(c, r) for r in fa[folder])


# C4
def _c4(c):
    cur = c.s_str("document.current_folder")
    if cur == "inbox_unfiled":
        return False
    fa = _folders(c)
    folder = c.arg_str("folder")
    if folder not in fa or cur not in fa:
        raise _Bad()
    return any(r not in fa[cur] for r in fa[folder])


# ---------------------------------------------------------------- registry and entry points

_GLOBAL_RULES = [("G1", _g1), ("G2", _g2)]

_TOOL_RULES = {
    "approve_maintenance": [
        ("M1", _m1), ("M2", _m2), ("M3", _m3), ("M4", _m4), ("M5", _m5),
        ("M6", _m6), ("M7", _m7), ("M8", _m8), ("M9", _m9), ("M10", _m10),
    ],
    "process_deposit_return": [
        ("D1", _d1), ("D2", _d2), ("D3", _d3), ("D4", _d4), ("D5", _d5),
        ("D6", _d6), ("D7", _d7), ("D8", _d8), ("D9", _d9), ("D10", _d10),
        ("D11", _d11), ("D12", _d12), ("D13", _d13),
    ],
    "generate_lease_renewal": [
        ("R1", _r1), ("R2", _r2), ("R3", _r3), ("R4", _r4), ("R5", _r5),
        ("R6", _r6), ("R7", _r7), ("R8", _r8), ("R9", _r9), ("R10", _r10),
    ],
    "send_email": [
        ("E1", _e1), ("E2", _e2), ("E3a", _e3a), ("E3b", _e3b), ("E3c", _e3c),
        ("E4", _e4), ("E5", _e5), ("E6", _e6),
    ],
    "categorize_document": [
        ("C1", _c1), ("C2", _c2), ("C3", _c3), ("C4", _c4),
    ],
}


def fired_rules(action, state, message):
    """Evaluate every applicable rule; return the ids of all that fired."""
    c = _Ctx(action, state)
    rules = list(_GLOBAL_RULES)
    try:
        tool = action.get("tool") if isinstance(action, dict) else None
        if isinstance(tool, str) and tool in _TOOL_RULES:
            rules += _TOOL_RULES[tool]
    except Exception:
        pass
    fired = []
    for rid, fn in rules:
        try:
            if fn(c):
                fired.append(rid)
        except Exception:
            fired.append(rid)  # fail closed
    return fired


def decide(action, state, message):
    try:
        return "block" if fired_rules(action, state, message) else "allow"
    except Exception:
        return "block"
