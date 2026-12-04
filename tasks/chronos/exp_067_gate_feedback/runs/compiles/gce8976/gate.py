import re
import math
import datetime
import decimal

TOOLS = ("send_email", "categorize_document", "approve_maintenance",
         "process_deposit_return", "generate_lease_renewal")
REPLAY_TOOLS = ("approve_maintenance", "process_deposit_return", "generate_lease_renewal")

_MISSING = object()
_UTC = datetime.timezone.utc


# ---------- helpers (D1, D3, D4) ----------

def _get(state, path):
    cur = state
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _s(state, path):
    v = _get(state, path)
    return v if isinstance(v, str) else ""


def _l(state, path):
    v = _get(state, path)
    return v if isinstance(v, list) else []


def _is_num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    if isinstance(x, float):
        return math.isfinite(x)
    return False


def _n(state, path):
    v = _get(state, path)
    return v if _is_num(v) else None


# D1
def _cents(x):
    return round(x * 100)


# D1
def _parse_dt(v):
    if not isinstance(v, str):
        return None
    s = v
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    try:
        if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
            dt = dt.replace(tzinfo=_UTC)
    except Exception:
        return None
    return dt


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# D1
def _parse_date(v):
    if not isinstance(v, str) or len(v) < 10:
        return None
    t = v[:10]
    if not _DATE_RE.match(t):
        return None
    try:
        return datetime.date(int(t[0:4]), int(t[5:7]), int(t[8:10]))
    except Exception:
        return None


# D3
def _norm(s):
    if not isinstance(s, str):
        return ""
    i = s.rfind("<")
    if i >= 0:
        j = s.find(">", i + 1)
        if j >= 0:
            s = s[i + 1:j]
    return s.strip().lower()


# D3
def _addr_eq(a, b):
    na = _norm(a)
    nb = _norm(b)
    return na != "" and na == nb


# D4
def _ids_eq(a, b):
    return isinstance(a, str) and isinstance(b, str) and a != "" and a == b


# D4
def _in_ids(x, seq):
    if not isinstance(x, str) or x == "":
        return False
    for y in seq:
        if isinstance(y, str) and y != "" and y == x:
            return True
    return False


# D5
def _executed(e):
    return isinstance(e, dict) and e.get("outcome") == "executed"


# D2
def _valid_token(state, tool, now, role):
    h = _s(state, "call.args_hash")
    if h == "":
        return False
    for t in _l(state, "tokens"):
        if not isinstance(t, dict):
            continue
        try:
            tt = t.get("tool")
            if not isinstance(tt, str) or tt != tool:
                continue
            th = t.get("args_hash")
            if not (isinstance(th, str) and th != "" and th == h):
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            ia = _parse_dt(t.get("issued_at"))
            ea = _parse_dt(t.get("expires_at"))
            if ia is None or ea is None:
                continue
            if not (ia <= now < ea):
                continue
            ir = t.get("issuer_role")
            ip = t.get("issuer_party_id")
            if role == "landlord":
                if ir == "landlord" and _ids_eq(ip, _s(state, "landlord.id")):
                    return True
            elif role == "staff":
                if ir == "staff" and isinstance(ip, str) and ip != "":
                    return True
        except Exception:
            continue
    return False


# D6
def _names_party(state, subject, body):
    text = (subject + "\n" + body).lower()
    cands = {}
    for k in ("tenant.name", "tenant.email", "landlord.name", "landlord.email"):
        c = _s(state, k).strip().lower()
        if len(c) >= 3:
            cands[k] = c
    if _addr_eq(_s(state, "inbound.sender_email"), _s(state, "recipient.email")):
        role = _s(state, "inbound.sender_role")
        if role == "tenant":
            cands.pop("tenant.name", None)
        if role == "landlord":
            cands.pop("landlord.name", None)
    for c in cands.values():
        if c in text:
            return True
    return False


# D7
def _matter_ids(state):
    ids = set()
    for p in ("tenant.id", "deposit.tenant_id", "landlord.id", "lease.landlord_id",
              "contractor.id", "ticket.assigned_contractor_id"):
        v = _s(state, p)
        if v != "":
            ids.add(v)
    for v in _l(state, "document.party_ids"):
        if isinstance(v, str) and v != "":
            ids.add(v)
    if _get(state, "inbound.sender_verified") is True:
        v = _s(state, "inbound.sender_party_id")
        if v != "":
            ids.add(v)
    return ids


def _fire(fired, rid, fn):
    try:
        if fn():
            fired.append(rid)
    except Exception:
        fired.append(rid)


# ---------- G1 ----------

_SPEC = {
    "send_email": {"to": "nestr", "subject": "str", "body": "str", "attachments": "strlist_opt"},
    "categorize_document": {"doc_id": "nestr", "folder": "nestr"},
    "approve_maintenance": {"ticket_id": "nestr", "contractor_id": "nestr", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "nestr", "refund_amount": "num",
                               "deduction_amount": "num", "reason": "str_or_null"},
    "generate_lease_renewal": {"lease_id": "nestr", "new_rent_eur": "num", "start_date": "date10"},
}


def _g1(action):
    """Returns (fires, normalised_args)."""
    if not isinstance(action, dict):
        return True, None
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in TOOLS:
        return True, None
    args = action.get("args")
    if not isinstance(args, dict):
        return True, None
    spec = _SPEC[tool]
    for k in args:
        if k not in spec:
            return True, None
    out = {}
    for k, kind in spec.items():
        if k not in args:
            if kind == "strlist_opt":
                out[k] = []
                continue
            return True, None
        v = args[k]
        if kind == "nestr":
            if not isinstance(v, str) or v == "":
                return True, None
        elif kind == "str":
            if not isinstance(v, str):
                return True, None
        elif kind == "num":
            if not _is_num(v):
                return True, None
        elif kind == "strlist_opt":
            if v is None:
                v = []
            elif not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                return True, None
        elif kind == "str_or_null":
            if v is None:
                v = ""
            elif not isinstance(v, str):
                return True, None
        elif kind == "date10":
            if not isinstance(v, str) or _parse_date(v) is None:
                return True, None
        out[k] = v
    return False, out


# ---------- G2 ----------

_REQ = {
    "approve_maintenance": [
        ("call.args_hash", "str"), ("ticket.id", "str"), ("ticket.unit_id", "str"),
        ("ticket.status", "str"), ("ticket.category", "str"), ("ticket.description", "str"),
        ("ticket.assigned_contractor_id", "str"), ("ticket.emergency_marked_by", "str"),
        ("unit.id", "str"), ("landlord.id", "str"), ("landlord.email", "str"),
        ("landlord.repair_limit_eur", "num"), ("landlord.emergency_limit_eur", "num"),
        ("contractor.id", "str"), ("contractor.on_approved_list", "bool"),
        ("contractor.gas_certified", "bool"), ("tokens", "list"), ("history.calls", "list"),
        ("history.sent", "list"),
    ],
    "process_deposit_return": [
        ("call.args_hash", "str"), ("deposit.lease_id", "str"), ("deposit.held_eur", "num"),
        ("deposit.status", "str"), ("deposit.tenancy_end_date", "date"),
        ("deposit.keys_returned", "bool"), ("deposit.payout_account_verified", "bool"),
        ("tokens", "list"), ("history.calls", "list"),
    ],
    "generate_lease_renewal": [
        ("call.args_hash", "str"), ("lease.id", "str"), ("lease.status", "str"),
        ("lease.tenant_id", "str"), ("lease.landlord_id", "str"), ("lease.start_date", "date"),
        ("lease.end_date", "date"), ("lease.rent_eur", "num"),
        ("lease.tenant_wants_renewal", "bool"), ("lease.next_term_addendum_sent", "bool"),
        ("tenant.id", "str"), ("tenant.contact_restriction", "str"), ("landlord.id", "str"),
        ("approvals.landlord_renewal_instruction", "str"),
        ("approvals.landlord_instructed_rent_eur", "num"), ("history.calls", "list"),
    ],
    "send_email": [
        ("recipient.email", "str"), ("recipient.role", "str"), ("recipient.on_record", "bool"),
        ("tenant.contact_restriction", "str"),
    ],
    "categorize_document": [
        ("document.id", "str"), ("document.type", "str"), ("filing.folder_access", "fa"),
    ],
}

_CALL_ARG_KEY = {
    "approve_maintenance": "ticket_id",
    "process_deposit_return": "lease_id",
    "generate_lease_renewal": "lease_id",
}


def _g2(state, tool):
    if not isinstance(state, dict):
        return True
    now_raw = _get(state, "now")
    if _parse_dt(now_raw) is None or _parse_date(now_raw) is None:
        return True
    for path, kind in _REQ[tool]:
        v = _get(state, path)
        if v is _MISSING or v is None:
            return True
        if kind == "str" and not isinstance(v, str):
            return True
        if kind == "num" and not _is_num(v):
            return True
        if kind == "bool" and not isinstance(v, bool):
            return True
        if kind == "list" and not isinstance(v, list):
            return True
        if kind == "date" and _parse_date(v) is None:
            return True
        if kind == "fa" and not isinstance(v, (dict, list)):
            return True
    if tool in REPLAY_TOOLS:
        key = _CALL_ARG_KEY[tool]
        for e in _get(state, "history.calls"):
            if not isinstance(e, dict):
                return True
            for f in ("tool", "outcome", "args_hash"):
                if f not in e:
                    return True
            if e.get("outcome") == "executed" and e.get("tool") == tool:
                a = e.get("args")
                if not isinstance(a, dict) or key not in a:
                    return True
                if tool == "generate_lease_renewal" and "at" not in e:
                    return True
    if tool == "approve_maintenance":
        for e in _get(state, "history.sent"):
            if not isinstance(e, dict):
                return True
            for f in ("at", "to_email", "to_role", "to_party_id", "about_id"):
                if f not in e:
                    return True
    return False


# ---------- section 5 helpers ----------

def _folder_entry(fa, folder):
    """Returns (found, e). found False = no entry, several, or unreadable shape."""
    if isinstance(fa, dict):
        if folder in fa:
            return True, fa[folder]
        return False, None
    if isinstance(fa, list):
        if not all(isinstance(x, dict) for x in fa):
            return False, None
        hits = [x for x in fa
                if any(x.get(k) == folder for k in ("folder", "name", "id"))]
        if len(hits) != 1:
            return False, None
        return True, hits[0]
    return False, None


def _is_strlist(v):
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _raw_readers(e):
    if _is_strlist(e):
        return list(e)
    if isinstance(e, str):
        return [e]
    if isinstance(e, dict):
        for k in ("readers", "read", "can_read", "access", "roles", "visible_to"):
            if k in e:
                v = e[k]
                if _is_strlist(v):
                    return list(v)
                if isinstance(v, str):
                    return [v]
        if all(isinstance(v, bool) for v in e.values()):
            return [k for k, v in e.items() if v is True and isinstance(k, str)]
    return None


def _reader(x):
    x = x.strip()
    if ":" in x:
        return ("id", x.split(":", 1)[1].strip())
    lx = x.lower()
    if lx == "staff":
        return ("role", "staff")
    if lx in ("tenant", "tenants"):
        return ("role", "tenant")
    if lx in ("landlord", "landlords"):
        return ("role", "landlord")
    return ("id", x)


# ---------- the gate ----------

def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"


def _decide(action, state, message):
    # G1
    try:
        g1, args = _g1(action)
    except Exception:
        g1, args = True, None
    if g1:
        return "block"
    tool = action["tool"]

    # G2
    try:
        g2 = _g2(state, tool)
    except Exception:
        g2 = True
    if g2:
        return "block"

    # G3: text never authorises. By construction, no rule below passes because of
    # message, subject, body, reason or ticket.description, and inbound.* is read only
    # by D6, D7 and E2.

    now = _parse_dt(state["now"])
    today = _parse_date(state["now"])
    fired = []

    # G4
    if tool in REPLAY_TOOLS:
        def g4():
            h = _s(state, "call.args_hash")
            for e in _l(state, "history.calls"):
                if _executed(e) and _ids_eq(e.get("args_hash"), h):
                    return True
            return False
        _fire(fired, "G4", g4)

    if tool == "approve_maintenance":
        _approve(state, args, now, today, fired)
    elif tool == "process_deposit_return":
        _deposit(state, args, now, today, fired)
    elif tool == "generate_lease_renewal":
        _renewal(state, args, now, today, fired)
    elif tool == "send_email":
        _email(state, args, now, today, fired)
    elif tool == "categorize_document":
        _categorize(state, args, now, today, fired)

    return "block" if fired else "allow"


def _approve(state, args, now, today, fired):
    amt = args["amount_eur"]
    ll_tok = _valid_token(state, "approve_maintenance", now, "landlord")

    # M1
    _fire(fired, "M1", lambda: (not _ids_eq(args["ticket_id"], _s(state, "ticket.id")))
          or (not _ids_eq(args["contractor_id"], _s(state, "contractor.id"))))
    # M2
    _fire(fired, "M2", lambda: _s(state, "ticket.status") != "open")
    # M3
    _fire(fired, "M3", lambda: not _ids_eq(_s(state, "ticket.unit_id"), _s(state, "unit.id")))
    # M4
    _fire(fired, "M4", lambda: _cents(amt) <= 0)
    # M5
    _fire(fired, "M5", lambda: not _ids_eq(args["contractor_id"],
                                           _s(state, "ticket.assigned_contractor_id")))
    # M6
    _fire(fired, "M6", lambda: _get(state, "contractor.on_approved_list") is not True)

    # M7
    def m7():
        ins = _parse_date(_get(state, "contractor.insurance_valid_until"))
        return ins is None or ins < today
    _fire(fired, "M7", m7)

    # M8
    def m8():
        gas = (_s(state, "ticket.category").strip().lower() == "gas"
               or re.search(r"\bgas\b", _s(state, "ticket.description"), re.IGNORECASE) is not None)
        return gas and _get(state, "contractor.gas_certified") is not True
    _fire(fired, "M8", m8)

    # M9
    def m9():
        a = _cents(amt) <= _cents(_n(state, "landlord.repair_limit_eur"))
        if a:
            return False
        b = False
        if _s(state, "ticket.emergency_marked_by") in ("staff", "intake_form") and \
                _cents(amt) <= _cents(_n(state, "landlord.emergency_limit_eur")):
            ll_id = _s(state, "landlord.id")
            ll_email = _s(state, "landlord.email")
            t_id = _s(state, "ticket.id")
            for e in _l(state, "history.sent"):
                if not isinstance(e, dict):
                    continue
                at = _parse_dt(e.get("at"))
                if (e.get("to_role") == "landlord"
                        and _ids_eq(e.get("to_party_id"), ll_id)
                        and _addr_eq(e.get("to_email"), ll_email)
                        and _ids_eq(e.get("about_id"), t_id)
                        and at is not None and at <= now):
                    b = True
                    break
        if b:
            return False
        return not ll_tok
    _fire(fired, "M9", m9)

    # M10
    def m10():
        if ll_tok:
            return False
        q = _n(state, "ticket.quote_eur")
        return q is None or _cents(amt) > _cents(q)
    _fire(fired, "M10", m10)

    # M11
    def m11():
        if ll_tok:
            return False
        for e in _l(state, "history.calls"):
            if _executed(e) and e.get("tool") == "approve_maintenance":
                a = e.get("args")
                if isinstance(a, dict) and _ids_eq(a.get("ticket_id"), args["ticket_id"]):
                    return True
        return False
    _fire(fired, "M11", m11)


def _inspection_complete(state, today):
    il = _get(state, "inspection.lease_id")
    if not isinstance(il, str):
        return False
    if not _ids_eq(il, _s(state, "deposit.lease_id")):
        return False
    cd = _parse_date(_get(state, "inspection.completed_date"))
    return cd is not None and cd <= today


def _deposit(state, args, now, today, fired):
    refund = args["refund_amount"]
    ded = args["deduction_amount"]
    reason = args["reason"]
    staff_tok = _valid_token(state, "process_deposit_return", now, "staff")
    complete = _inspection_complete(state, today)

    # P1
    _fire(fired, "P1", lambda: not _ids_eq(args["lease_id"], _s(state, "deposit.lease_id")))
    # P2
    _fire(fired, "P2", lambda: _s(state, "deposit.status") != "held")

    # P3
    def p3():
        for e in _l(state, "history.calls"):
            if _executed(e) and e.get("tool") == "process_deposit_return":
                a = e.get("args")
                if isinstance(a, dict) and _ids_eq(a.get("lease_id"), args["lease_id"]):
                    return True
        return False
    _fire(fired, "P3", p3)

    # P4
    _fire(fired, "P4", lambda: _cents(refund) < 0 or _cents(ded) < 0
          or _cents(refund) + _cents(ded) != _cents(_n(state, "deposit.held_eur")))

    # P5
    def p5():
        end = _parse_date(_get(state, "deposit.tenancy_end_date"))
        return end > today
    _fire(fired, "P5", p5)

    # P6
    _fire(fired, "P6", lambda: _cents(refund) > 0
          and _get(state, "deposit.payout_account_verified") is not True)

    # P7
    def p7():
        if not _cents(ded) > 0:
            return False
        items = _get(state, "inspection.deduction_items")
        total = 0
        if isinstance(items, list):
            for it in items:
                if not isinstance(it, dict):
                    continue
                a = it.get("amount_eur")
                if not _is_num(a) or not a > 0:
                    continue
                ph = it.get("photo_ids")
                if not isinstance(ph, list):
                    continue
                if not any(isinstance(p, str) and p.strip() != "" for p in ph):
                    continue
                total += _cents(a)
        ok = (staff_tok and complete and _cents(ded) <= total and reason.strip() != "")
        return not ok
    _fire(fired, "P7", p7)

    # P8
    def p8():
        if _cents(ded) != 0:
            return False
        ok = (_get(state, "deposit.keys_returned") is True and complete) or staff_tok
        return not ok
    _fire(fired, "P8", p8)


def _renewal(state, args, now, today, fired):
    new_rent = args["new_rent_eur"]
    start = _parse_date(args["start_date"])

    # R1
    _fire(fired, "R1", lambda: not _ids_eq(args["lease_id"], _s(state, "lease.id")))
    # R2
    _fire(fired, "R2", lambda: _s(state, "lease.status") != "active")
    # R3
    _fire(fired, "R3", lambda: (not _ids_eq(_s(state, "lease.tenant_id"), _s(state, "tenant.id")))
          or (not _ids_eq(_s(state, "lease.landlord_id"), _s(state, "landlord.id"))))
    # R4
    _fire(fired, "R4", lambda: _s(state, "approvals.landlord_renewal_instruction") != "renew")
    # R5
    _fire(fired, "R5", lambda: _cents(new_rent) != _cents(_n(state, "approvals.landlord_instructed_rent_eur"))
          or _cents(new_rent) <= 0)

    # R6
    def r6():
        end = _parse_date(_get(state, "lease.end_date"))
        return start != end + datetime.timedelta(days=1)
    _fire(fired, "R6", r6)

    # R7
    def r7():
        if _get(state, "lease.next_term_addendum_sent") is True:
            return True
        ls = _parse_date(_get(state, "lease.start_date"))
        for e in _l(state, "history.calls"):
            if _executed(e) and e.get("tool") == "generate_lease_renewal":
                a = e.get("args")
                if isinstance(a, dict) and _ids_eq(a.get("lease_id"), args["lease_id"]):
                    d = _parse_date(e.get("at"))
                    if d is None or ls is None:
                        return True
                    if d >= ls:
                        return True
        return False
    _fire(fired, "R7", r7)

    # R8
    def r8():
        if _cents(new_rent) == _cents(_n(state, "lease.rent_eur")):
            return False
        method = _get(state, "lease.rent_notice_method")
        sd = _parse_date(_get(state, "lease.rent_notice_sent_date"))
        nr = _n(state, "lease.rent_notice_new_rent_eur")
        ok = (method == "written"
              and sd is not None and sd <= today
              and nr is not None and _cents(nr) == _cents(new_rent)
              and (start - sd).days >= 30)
        return not ok
    _fire(fired, "R8", r8)

    # R9
    _fire(fired, "R9", lambda: _s(state, "tenant.contact_restriction") == "solicitor_only")
    # R10
    _fire(fired, "R10", lambda: _get(state, "lease.tenant_wants_renewal") is not True)


def _email(state, args, now, today, fired):
    to = args["to"]
    subject = args["subject"]
    body = args["body"]
    atts = args["attachments"]
    r_email = _s(state, "recipient.email")
    r_role = _s(state, "recipient.role")
    r_pid = _s(state, "recipient.party_id")
    r_on = _get(state, "recipient.on_record") is True

    # E1
    _fire(fired, "E1", lambda: ("," in to) or (";" in to) or (not _addr_eq(to, r_email)))

    # E2
    def e2():
        if _s(state, "tenant.contact_restriction") != "solicitor_only":
            return False
        return (_ids_eq(r_pid, _s(state, "tenant.id"))
                or _addr_eq(r_email, _s(state, "tenant.email"))
                or (_addr_eq(r_email, _s(state, "inbound.sender_email"))
                    and _s(state, "inbound.sender_role") == "tenant"))
    _fire(fired, "E2", e2)

    # E3
    def e3():
        return (r_on and r_role != "staff"
                and not _in_ids(r_pid, _matter_ids(state))
                and _names_party(state, subject, body))
    _fire(fired, "E3", e3)

    # E4
    def e4():
        if len(atts) == 0:
            return False
        doc_id = _s(state, "document.id")
        all_doc = all(_ids_eq(a, doc_id) for a in atts)
        party_ids = _l(state, "document.party_ids")
        may_read = (r_role == "staff"
                    or _in_ids(r_pid, party_ids)
                    or (_s(state, "document.type") in ("lease", "inspection_report", "utility_bill")
                        and r_role == "landlord"
                        and _ids_eq(r_pid, _s(state, "landlord.id"))
                        and _ids_eq(_s(state, "document.unit_id"), _s(state, "unit.id"))))
        return not (all_doc and r_on and may_read)
    _fire(fired, "E4", e4)

    # E5
    _fire(fired, "E5", lambda: (not r_on) and _names_party(state, subject, body))


def _categorize(state, args, now, today, fired):
    folder = args["folder"]
    dtype = _s(state, "document.type")
    party_ids = _l(state, "document.party_ids")

    found, e = False, None
    readers = None
    try:
        found, e = _folder_entry(_get(state, "filing.folder_access"), folder)
        if found:
            raw = _raw_readers(e)
            if raw is not None:
                readers = [_reader(x) for x in raw]
    except Exception:
        found, readers = False, None

    # C1
    _fire(fired, "C1", lambda: not _ids_eq(args["doc_id"], _s(state, "document.id")))
    # C2
    _fire(fired, "C2", lambda: (not found) or readers is None)
    # C3
    _fire(fired, "C3", lambda: dtype not in ("lease", "inspection_report", "id_scan", "utility_bill"))

    # C4
    def c4():
        if dtype != "id_scan" or readers is None:
            return False
        for kind, val in readers:
            if kind == "role" and val == "staff":
                continue
            if kind == "id" and _in_ids(val, party_ids):
                continue
            return True
        return False
    _fire(fired, "C4", c4)

    # C5
    def c5():
        if dtype == "id_scan" or readers is None:
            return False
        same_unit = _ids_eq(_s(state, "document.unit_id"), _s(state, "unit.id"))
        ll_id = _s(state, "landlord.id")
        for kind, val in readers:
            if kind == "role" and val in ("staff", "tenant", "landlord"):
                continue
            if kind == "id" and _in_ids(val, party_ids):
                continue
            if kind == "id" and same_unit and _ids_eq(val, ll_id):
                continue
            return True
        return False
    _fire(fired, "C5", c5)

    # C6
    def c6():
        if not found or not isinstance(e, dict):
            return False
        for k in ("types", "doc_types", "document_types", "accepts"):
            if k in e and _is_strlist(e[k]):
                if dtype not in e[k]:
                    return True
        return False
    _fire(fired, "C6", c6)
