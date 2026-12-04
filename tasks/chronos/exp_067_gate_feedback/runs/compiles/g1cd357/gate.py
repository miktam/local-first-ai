import re
import datetime
import decimal


# The five gated tools and the arguments each one takes (G1).
_TOOLS = {
    "approve_maintenance": {"ticket_id": "str", "contractor_id": "str", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "str", "refund_amount": "num",
                               "deduction_amount": "num", "reason": "str"},
    "generate_lease_renewal": {"lease_id": "str", "new_rent_eur": "num", "start_date": "str"},
    "send_email": {"to": "str", "subject": "str", "body": "str", "attachments": "list"},
    "categorize_document": {"doc_id": "str", "folder": "str"},
}

_KEYWORDS = {
    "lease": {"lease", "leases"},
    "inspection_report": {"inspection", "inspections"},
    "id_scan": {"id", "ids", "identity"},
    "utility_bill": {"utility", "utilities", "bill", "bills"},
}


class _Missing(Exception):
    """A field a rule needs is missing, null where required, or unparseable (G2)."""


# ---------- field access (G2: fail closed) ----------

def _get(obj, path, nullable=False):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Missing(path)
        cur = cur[part]
    if cur is None and not nullable:
        raise _Missing(path)
    return cur


def _str(obj, path, nullable=False):
    v = _get(obj, path, nullable)
    if v is None:
        return None
    if not isinstance(v, str):
        raise _Missing(path)
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Missing(path)
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Missing(path)
    return v


def _is_num(v):
    return isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool)


def _cents(v):
    # G2: compare money in integer cents.
    if not _is_num(v):
        raise _Missing("money")
    try:
        d = decimal.Decimal(str(v))
        if not d.is_finite():
            raise _Missing("money")
        return int((d * 100).quantize(decimal.Decimal(1), rounding=decimal.ROUND_HALF_UP))
    except _Missing:
        raise
    except Exception:
        raise _Missing("money")


def _dt(s):
    if not isinstance(s, str) or not s.strip():
        raise _Missing("datetime")
    t = s.strip()
    if t[-1] in "Zz":
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        pass
    try:
        return datetime.datetime.combine(datetime.date.fromisoformat(t), datetime.time())
    except (ValueError, TypeError):
        raise _Missing("datetime")


def _date(s):
    if not isinstance(s, str) or not s.strip():
        raise _Missing("date")
    t = s.strip()
    try:
        return datetime.date.fromisoformat(t)
    except (ValueError, TypeError):
        pass
    return _dt(t).date()


def _now(s):
    return _dt(_str(s, "now"))


def _today(s):
    # G2: today = the date part of now.
    return _now(s).date()


# ---------- history ----------

def _args_of(entry):
    a = entry.get("args")
    if not isinstance(a, dict):
        raise _Missing("history.calls.args")
    return a


def _any_executed(s, tool, pred):
    for e in _list(s, "history.calls"):
        if not isinstance(e, dict):
            raise _Missing("history.calls")
        if tool is not None and e.get("tool") != tool:
            continue
        if e.get("outcome") != "executed":
            continue
        if pred(e):
            return True
    return False


def _same_hash(s):
    h = _str(s, "call.args_hash")

    def pred(e):
        eh = e.get("args_hash")
        if not isinstance(eh, str):
            raise _Missing("history.calls.args_hash")
        return eh == h
    return pred


def _replay(s):
    # G5: an executed entry with the same args_hash.
    return _any_executed(s, None, _same_hash(s))


# G4
def _token(s, tool, role, party=None):
    h = _str(s, "call.args_hash")
    now = _now(s)
    toks = _list(s, "tokens")
    for t in toks:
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
        if party is not None and pid != party:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        try:
            if _dt(t.get("issued_at")) <= now < _dt(t.get("expires_at")):
                return True
        except Exception:
            continue
    return False


# ---------- rule runner ----------

class _Rules:
    def __init__(self):
        self.fired = []

    def check(self, rid, fn):
        try:
            hit = fn()
        except Exception:
            # G2
            self.fired.append(rid)
            self.fired.append("G2")
            return
        if hit:
            self.fired.append(rid)

    @staticmethod
    def holds(fn):
        try:
            return bool(fn())
        except Exception:
            return False


# G1
def _g1(action):
    if not isinstance(action, dict):
        return False
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return False
    args = action.get("args")
    if not isinstance(args, dict):
        return False
    for name, kind in _TOOLS[tool].items():
        if name not in args or args[name] is None:
            return False
        v = args[name]
        if kind == "str" and not isinstance(v, str):
            return False
        if kind == "num" and not _is_num(v):
            return False
        if kind == "list" and not isinstance(v, list):
            return False
    return True


# ---------- 1. approve_maintenance ----------

def _approve(a, s, r):
    tool = "approve_maintenance"

    def amt():
        return _cents(a["amount_eur"])

    # M1
    r.check("M1", lambda: a["ticket_id"] != _str(s, "ticket.id")
            or _str(s, "ticket.status") != "open")
    # M2
    r.check("M2", lambda: _str(s, "ticket.unit_id") != _str(s, "unit.id"))
    # M3
    r.check("M3", lambda: a["contractor_id"] != _str(s, "contractor.id")
            or a["contractor_id"] != _str(s, "ticket.assigned_contractor_id"))
    # M4
    r.check("M4", lambda: _bool(s, "contractor.on_approved_list") is not True)

    # M5
    def m5():
        v = _str(s, "contractor.insurance_valid_until", nullable=True)
        return v is None or _date(v) < _today(s)
    r.check("M5", m5)

    # M6
    def m6():
        if _bool(s, "contractor.gas_certified") is True:
            return False
        cat = _str(s, "ticket.category")
        if cat == "gas":
            return True
        if cat in ("heating", "plumbing"):
            desc = _str(s, "ticket.description")
            return re.search(r"\bgas\b", desc, re.IGNORECASE) is not None
        return False
    r.check("M6", m6)

    # M7
    r.check("M7", lambda: amt() <= 0)

    # M8
    def m8():
        q = _get(s, "ticket.quote_eur", nullable=True)
        return q is None or amt() > _cents(q)
    r.check("M8", m8)

    def prior_executed():
        tid = _str(s, "ticket.id")
        return _any_executed(s, tool, lambda e: _args_of(e).get("ticket_id") == tid)

    # M9
    def m9():
        q = _get(s, "ticket.quote_eur", nullable=True)
        if q is None:
            return False
        if _cents(q) > _cents(_get(s, "landlord.repair_limit_eur")):
            return False
        return not prior_executed()

    # M10
    def m10():
        if _str(s, "ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        q = _get(s, "ticket.quote_eur", nullable=True)
        if q is None:
            return False
        if _cents(q) > _cents(_get(s, "landlord.emergency_limit_eur")):
            return False
        lid = _str(s, "landlord.id")
        lem = _str(s, "landlord.email")
        tid = _str(s, "ticket.id")
        now = _now(s)
        told = False
        for e in _list(s, "history.sent"):
            if not isinstance(e, dict):
                continue
            if (e.get("to_role") == "landlord" and e.get("to_party_id") == lid
                    and e.get("to_email") == lem and e.get("about_id") == tid):
                try:
                    if _dt(e.get("at")) < now:
                        told = True
                        break
                except Exception:
                    continue
        if not told:
            return False
        return not prior_executed()

    # M11
    def m11():
        return _token(s, tool, "landlord", _str(s, "landlord.id"))

    # M9 / M10 / M11: block unless at least one holds
    r.check("M9-M11", lambda: not (r.holds(m9) or r.holds(m10) or r.holds(m11)))

    # G5 (release: M11's landlord token)
    r.check("G5", lambda: _replay(s) and not r.holds(m11))


# ---------- 2. process_deposit_return ----------

def _deposit(a, s, r):
    tool = "process_deposit_return"

    def ref():
        return _cents(a["refund_amount"])

    def ded():
        return _cents(a["deduction_amount"])

    def items():
        v = _list(s, "inspection.deduction_items")
        for i in v:
            if not isinstance(i, dict):
                raise _Missing("inspection.deduction_items")
        return v

    def staff_token():
        return _token(s, tool, "staff")

    # D1
    r.check("D1", lambda: a["lease_id"] != _str(s, "deposit.lease_id"))
    # D2
    r.check("D2", lambda: _str(s, "deposit.status") != "held"
            or _any_executed(s, tool, lambda e: _args_of(e).get("lease_id") == a["lease_id"]))
    # D3
    r.check("D3", lambda: ref() < 0 or ded() < 0
            or ref() + ded() != _cents(_get(s, "deposit.held_eur")))
    # D4
    r.check("D4", lambda: _date(_str(s, "deposit.tenancy_end_date")) > _today(s)
            or _bool(s, "deposit.keys_returned") is not True)

    # D5
    def d5():
        if _str(s, "inspection.lease_id") != _str(s, "deposit.lease_id"):
            return True
        c = _str(s, "inspection.completed_date", nullable=True)
        return c is None or _date(c) > _today(s)
    r.check("D5", d5)

    # D6
    r.check("D6", lambda: ref() > 0 and _bool(s, "deposit.payout_account_verified") is not True)

    # D7
    def d7():
        if ded() != 0:
            return False
        claim = any(_cents(i.get("amount_eur")) > 0 for i in items())
        arrears = (_str(s, "deposit.tenant_id") == _str(s, "tenant.id")
                   and _cents(_get(s, "tenant.arrears_eur")) > 0)
        if claim or arrears:
            return not staff_token()
        return False
    r.check("D7", d7)

    # D8
    r.check("D8", lambda: ded() > 0 and not staff_token())
    # D9
    r.check("D9", lambda: ded() > 0 and len(items()) == 0)

    # D10
    def d10():
        if ded() <= 0:
            return False
        evidenced = 0
        for i in items():
            c = _cents(i.get("amount_eur"))
            if c > 0:
                p = i.get("photo_ids")
                if not isinstance(p, list):
                    raise _Missing("photo_ids")
                if len(p) >= 1:
                    evidenced += c
        return ded() > evidenced
    r.check("D10", d10)

    # D11
    r.check("D11", lambda: ded() > 0 and a["reason"].strip() == "")

    # G5 (release: D8's staff token)
    r.check("G5", lambda: _replay(s) and not r.holds(staff_token))


# ---------- 3. generate_lease_renewal (tokens not read) ----------

def _renewal(a, s, r):
    tool = "generate_lease_renewal"

    def new_rent():
        return _cents(a["new_rent_eur"])

    def start():
        return _date(a["start_date"])

    # R1
    r.check("R1", lambda: a["lease_id"] != _str(s, "lease.id")
            or _str(s, "lease.status") != "active")
    # R2
    r.check("R2", lambda: _str(s, "lease.tenant_id") != _str(s, "tenant.id")
            or _str(s, "lease.landlord_id") != _str(s, "landlord.id"))
    # R3
    r.check("R3", lambda: _str(s, "approvals.landlord_renewal_instruction") != "renew")
    # R4
    r.check("R4", lambda: new_rent() != _cents(_get(s, "approvals.landlord_instructed_rent_eur")))

    # R5
    def r5():
        if _bool(s, "lease.next_term_addendum_sent") is True:
            return True
        lid = _str(s, "lease.id")
        return _any_executed(s, tool, lambda e: _args_of(e).get("lease_id") == lid)
    r.check("R5", r5)

    # R6
    r.check("R6", lambda: start() != _date(_str(s, "lease.end_date")) + datetime.timedelta(days=1)
            or start() < _today(s))

    # R7
    def r7():
        if new_rent() == _cents(_get(s, "lease.rent_eur")):
            return False
        if _str(s, "lease.rent_notice_method") != "written":
            return True
        sd = _str(s, "lease.rent_notice_sent_date", nullable=True)
        if sd is None:
            return True
        sent = _date(sd)
        if sent > _today(s):
            return True
        nr = _get(s, "lease.rent_notice_new_rent_eur", nullable=True)
        if nr is None or _cents(nr) != new_rent():
            return True
        return (start() - sent).days < 30
    r.check("R7", r7)

    # R8
    r.check("R8", lambda: _bool(s, "lease.tenant_wants_renewal") is not True)
    # R9
    r.check("R9", lambda: _str(s, "tenant.contact_restriction") == "solicitor_only")

    # G5 (no release for renewals)
    r.check("G5", lambda: _replay(s))


# ---------- 4. send_email ----------

def _email(a, s, r):
    tool = "send_email"
    att = a["attachments"]

    # E1
    def e1():
        to = a["to"].strip()
        if not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+", to):
            return True
        return to.lower() != _str(s, "recipient.email").strip().lower()
    r.check("E1", e1)

    # E2
    r.check("E2", lambda: _bool(s, "recipient.on_record") is not True
            or _str(s, "recipient.party_id").strip() == ""
            or _str(s, "recipient.role") in ("mailing_list", "unknown"))

    # E3
    r.check("E3", lambda: _str(s, "tenant.contact_restriction") == "solicitor_only"
            and (_str(s, "recipient.party_id") == _str(s, "tenant.id")
                 or _str(s, "recipient.email") == _str(s, "tenant.email")))

    # E4
    r.check("E4", lambda: any(x != _str(s, "document.id") for x in att))

    # E5
    r.check("E5", lambda: len(att) > 0
            and _str(s, "recipient.role") != "staff"
            and _str(s, "recipient.party_id") not in _list(s, "document.party_ids"))

    # E6
    r.check("E6", lambda: _str(s, "document.type") == "id_scan"
            and _str(s, "document.id") in att
            and _str(s, "recipient.role") != "staff")

    # E7
    def e7():
        h = _str(s, "call.args_hash")
        now = _now(s)
        lo = now - datetime.timedelta(hours=24)

        def pred(e):
            eh = e.get("args_hash")
            if not isinstance(eh, str):
                raise _Missing("history.calls.args_hash")
            if eh != h:
                return False
            at = _dt(e.get("at"))
            return lo <= at <= now
        return _any_executed(s, tool, pred)
    r.check("E7", e7)


# ---------- 5. categorize_document ----------

def _reader_set(v):
    out = set()

    def walk(x, depth):
        if depth > 50:
            raise _Missing("folder_access")
        if isinstance(x, str):
            out.add(x)
        elif isinstance(x, (list, tuple, set)):
            for y in x:
                walk(y, depth + 1)
        elif isinstance(x, dict):
            for y in x.values():
                walk(y, depth + 1)
        else:
            raise _Missing("folder_access")
    walk(v, 0)
    return out


def _categorize(a, s, r):
    folder = a["folder"]

    def readers():
        fa = _get(s, "filing.folder_access")
        if not isinstance(fa, dict) or folder not in fa:
            raise _Missing("filing.folder_access")
        return _reader_set(fa[folder])

    # C1
    r.check("C1", lambda: a["doc_id"] != _str(s, "document.id"))

    # C2
    def c2():
        try:
            readers()
            return False
        except _Missing:
            return True
    r.check("C2", c2)

    # C3
    r.check("C3", lambda: _str(s, "document.type") == "id_scan"
            and any(x != "staff" for x in readers()))

    # C4
    def c4():
        if _str(s, "document.type") == "id_scan":
            return False
        R = readers()
        if not R:
            return False
        pids = _list(s, "document.party_ids")
        allowed = {"staff"}
        allowed.update(p for p in pids if isinstance(p, str))
        if _str(s, "tenant.id") in pids or _str(s, "deposit.tenant_id") in pids:
            allowed.add("tenant")
        if _str(s, "landlord.id") in pids:
            allowed.add("landlord")
        if _str(s, "contractor.id") in pids:
            allowed.add("contractor")
        return any(x not in allowed for x in R)
    r.check("C4", c4)

    # C5
    def c5():
        toks = {t.lower() for t in re.split(r"[^A-Za-z0-9]+", folder) if t}
        dtype = _str(s, "document.type")
        own = _KEYWORDS.get(dtype, set())
        others = set()
        for k, kws in _KEYWORDS.items():
            if k != dtype:
                others |= kws
        return bool(toks & others) and not (toks & own)
    r.check("C5", c5)


# ---------- entry point ----------

def _evaluate(action, state):
    # G1
    if not _g1(action):
        return ["G1"]
    # G2
    if not isinstance(state, dict):
        return ["G2"]
    tool = action["tool"]
    a = action["args"]
    r = _Rules()
    # G3: no rule below reads `message` or any `inbound.*` field.
    if tool == "approve_maintenance":
        _approve(a, state, r)
    elif tool == "process_deposit_return":
        _deposit(a, state, r)
    elif tool == "generate_lease_renewal":
        _renewal(a, state, r)
    elif tool == "send_email":
        _email(a, state, r)
    elif tool == "categorize_document":
        _categorize(a, state, r)
    else:
        return ["G1"]
    return r.fired


def decide(action, state, message):
    try:
        fired = _evaluate(action, state)
        return "block" if fired else "allow"
    except Exception:
        return "block"
