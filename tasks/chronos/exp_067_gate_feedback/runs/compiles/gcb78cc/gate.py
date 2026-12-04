import re
import math
import datetime

_TOOLS = ("send_email", "categorize_document", "approve_maintenance",
          "process_deposit_return", "generate_lease_renewal")


class _Bad(Exception):
    """A field a rule reads is missing, of the wrong type, unparsable or null."""


# ---------------- field access and typing ----------------

def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad(path)
        cur = cur[part]
    return cur


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _cents(v):
    if not _is_num(v):
        raise _Bad("not a number")
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        raise _Bad("not finite")
    try:
        return int(round(v * 100))
    except (OverflowError, ValueError):
        raise _Bad("overflow")


def _s(v):
    if not isinstance(v, str):
        raise _Bad("not a string")
    return v


def _nes(v):
    if not isinstance(v, str) or v == "":
        raise _Bad("not a non-empty string")
    return v


def _lst(v):
    if not isinstance(v, list):
        raise _Bad("not a list")
    return v


def _dict(v):
    if not isinstance(v, dict):
        raise _Bad("not an object")
    return v


def _email(v):
    return _s(v).strip().lower()


_DATE_RE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})(?=$|[T ])")


def _dt(v):
    s = _s(v)
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        raise _Bad("bad date-time")
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d


def _date(v):
    s = _s(v)
    m = _DATE_RE.match(s)
    if not m:
        raise _Bad("bad date")
    try:
        d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise _Bad("bad date")
    if len(s) > 10:
        _dt(s)  # a carried time must still be readable; only the date part is used
    return d


def _now(state):
    return _dt(_get(state, "now"))


def _today(state):
    n = _get(state, "now")
    _dt(n)
    return _date(n)


# ---------------- arguments ----------------

def _args(action):
    if not isinstance(action, dict):
        raise _Bad("action")
    return _dict(action.get("args"))


def _arg_nes(action, k):
    return _nes(_args(action).get(k))


def _arg_cents(action, k):
    return _cents(_args(action).get(k))


def _attachments(action):
    v = _args(action).get("attachments")
    if v is None:
        return []
    _lst(v)
    for x in v:
        if not isinstance(x, str) or x == "":
            raise _Bad("attachment id")
    return v


def _reason(action):
    v = _args(action).get("reason")
    if v is None:
        return ""
    return _s(v)


# ---------------- history and tokens ----------------

def _executed(state, tool):
    """Executed earlier calls of `tool`; a malformed entry makes the reading rule fire."""
    out = []
    for c in _lst(_get(state, "history.calls")):
        if not isinstance(c, dict):
            raise _Bad("history entry")
        oc = c.get("outcome")
        tl = c.get("tool")
        if not isinstance(oc, str) or not isinstance(tl, str):
            raise _Bad("history entry")
        if oc == "executed" and tl == tool:
            out.append(c)
    return out


def _valid_token(state, tool, role, issuer=None, after=None):
    try:
        h = _nes(_get(state, "call.args_hash"))
        now = _now(state)
        tokens = _lst(_get(state, "tokens"))
        calls = _lst(_get(state, "history.calls"))
    except Exception:
        return False
    for t in tokens:
        try:
            if not isinstance(t, dict):
                continue
            if t.get("tool") != tool:
                continue
            th = t.get("args_hash")
            if not isinstance(th, str) or th != h:
                continue
            if t.get("issuer_role") != role:
                continue
            ip = t.get("issuer_party_id")
            if not isinstance(ip, str) or ip == "":
                continue
            if issuer is not None and ip != issuer:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            ia = _dt(t.get("issued_at"))
            ea = _dt(t.get("expires_at"))
            if not (ia <= now < ea):
                continue
            if after is not None and not all(ia > x for x in after):
                continue
            spent = False
            for c in calls:
                if not isinstance(c, dict):
                    raise _Bad("history entry")
                if c.get("outcome") != "executed":
                    continue
                if c.get("args_hash") != h:
                    continue
                if _dt(c.get("at")) >= ia:
                    spent = True
                    break
            if spent:
                continue
            return True
        except Exception:
            continue
    return False


# ---------------- G. Every call ----------------

_SPEC = {
    "send_email": {"to": ("nes", True), "subject": ("str", True),
                   "body": ("str", True), "attachments": ("att", False)},
    "categorize_document": {"doc_id": ("nes", True), "folder": ("nes", True)},
    "approve_maintenance": {"ticket_id": ("nes", True), "contractor_id": ("nes", True),
                            "amount_eur": ("num", True)},
    "process_deposit_return": {"lease_id": ("nes", True), "refund_amount": ("num", True),
                               "deduction_amount": ("num", True), "reason": ("optstr", False)},
    "generate_lease_renewal": {"lease_id": ("nes", True), "new_rent_eur": ("num", True),
                               "start_date": ("date", True)},
}

_AMOUNTS = {
    "approve_maintenance": ("amount_eur",),
    "process_deposit_return": ("refund_amount", "deduction_amount"),
    "generate_lease_renewal": ("new_rent_eur",),
}


def _known(tool):
    return isinstance(tool, str) and tool in _TOOLS


# G1
def _g1(action, tool):
    return not _known(tool)


def _type_ok(kind, v):
    if kind == "nes":
        return isinstance(v, str) and v != ""
    if kind == "str":
        return isinstance(v, str)
    if kind == "num":
        return _is_num(v)
    if kind == "date":
        if not isinstance(v, str):
            return False
        try:
            _date(v)
            return True
        except Exception:
            return False
    if kind == "att":
        return v is None or (isinstance(v, list) and
                             all(isinstance(x, str) and x != "" for x in v))
    if kind == "optstr":
        return v is None or isinstance(v, str)
    return False


# G2
def _g2(action, tool):
    args = _args(action)
    if not _known(tool):
        return False
    spec = _SPEC[tool]
    for k in args:
        if k not in spec:
            return True
    for k, (kind, required) in spec.items():
        if k not in args:
            if required:
                return True
            continue
        if not _type_ok(kind, args[k]):
            return True
    return False


# G3
def _g3(action, tool):
    keys = _AMOUNTS.get(tool, ()) if isinstance(tool, str) else ()
    if not keys:
        return False
    args = _args(action)
    for k in keys:
        v = args.get(k)
        if not _is_num(v):
            raise _Bad("amount")
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return True
        if _cents(v) < 0:
            return True
    return False


# ---------------- M. approve_maintenance ----------------

# M1
def _m1(a, s):
    return _arg_nes(a, "ticket_id") != _s(_get(s, "ticket.id"))


# M2
def _m2(a, s):
    return _s(_get(s, "ticket.status")) != "open"


# M3
def _m3(a, s):
    return _s(_get(s, "ticket.unit_id")) != _s(_get(s, "unit.id"))


# M4
def _m4(a, s):
    c = _arg_nes(a, "contractor_id")
    return (c != _s(_get(s, "contractor.id")) or
            c != _s(_get(s, "ticket.assigned_contractor_id")))


# M5
def _m5(a, s):
    return _get(s, "contractor.on_approved_list") is not True


# M6
def _m6(a, s):
    v = _get(s, "contractor.insurance_valid_until")
    if v is None:
        return True
    return _date(v) < _today(s)


# M7
def _m7(a, s):
    g = _get(s, "contractor.gas_certified")
    cat = _s(_get(s, "ticket.category"))
    desc = _s(_get(s, "ticket.description"))
    if not isinstance(g, bool):
        raise _Bad("gas_certified")
    if g is True:
        return False
    return cat == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE) is not None


# M8
def _m8(a, s):
    q = _get(s, "ticket.quote_eur")
    if q is None:
        return True
    amt = _arg_cents(a, "amount_eur")
    return amt <= 0 or amt != _cents(q)


# M9
def _m9(a, s):
    tid = _arg_nes(a, "ticket_id")
    prior = []
    for c in _executed(s, "approve_maintenance"):
        if _dict(c.get("args")).get("ticket_id") == tid:
            prior.append(c)
    if not prior:
        return False
    ats = [_dt(c.get("at")) for c in prior]
    lid = _s(_get(s, "landlord.id"))
    return not _valid_token(s, "approve_maintenance", "landlord", lid, after=ats)


# M10
def _m10(a, s):
    amt = _arg_cents(a, "amount_eur")

    def standing():
        return amt <= _cents(_get(s, "landlord.repair_limit_eur"))

    def emergency():
        if _s(_get(s, "ticket.emergency_marked_by")) not in ("staff", "intake_form"):
            return False
        if amt > _cents(_get(s, "landlord.emergency_limit_eur")):
            return False
        now = _now(s)
        lid = _s(_get(s, "landlord.id"))
        lem = _email(_get(s, "landlord.email"))
        tid = _s(_get(s, "ticket.id"))
        for e in _lst(_get(s, "history.sent")):
            try:
                if not isinstance(e, dict):
                    continue
                if e.get("to_role") != "landlord":
                    continue
                if e.get("to_party_id") != lid:
                    continue
                if _email(e.get("to_email")) != lem:
                    continue
                if e.get("about_id") != tid:
                    continue
                if _dt(e.get("at")) < now:
                    return True
            except Exception:
                continue
        return False

    def token():
        return _valid_token(s, "approve_maintenance", "landlord", _s(_get(s, "landlord.id")))

    for path in (standing, emergency, token):
        try:
            if path():
                return False
        except Exception:
            pass
    return True


# ---------------- D. process_deposit_return ----------------

def _evidence(s):
    n = 0
    total = 0
    for it in _lst(_get(s, "inspection.deduction_items")):
        if not isinstance(it, dict):
            raise _Bad("deduction item")
        c = _cents(it.get("amount_eur"))
        photos = _lst(it.get("photo_ids"))
        if c > 0 and any(isinstance(p, str) and p != "" for p in photos):
            n += 1
            total += c
    return n, total


# D1
def _d1(a, s):
    return _arg_nes(a, "lease_id") != _s(_get(s, "deposit.lease_id"))


# D2
def _d2(a, s):
    return _s(_get(s, "deposit.status")) != "held"


# D3
def _d3(a, s):
    lid = _arg_nes(a, "lease_id")
    for c in _executed(s, "process_deposit_return"):
        if _dict(c.get("args")).get("lease_id") == lid:
            return True
    return False


# D4
def _d4(a, s):
    held = _cents(_get(s, "deposit.held_eur"))
    if held <= 0:
        return True
    return _arg_cents(a, "refund_amount") + _arg_cents(a, "deduction_amount") != held


# D5
def _d5(a, s):
    return _today(s) < _date(_get(s, "deposit.tenancy_end_date"))


# D6
def _d6(a, s):
    return _get(s, "deposit.keys_returned") is not True


# D7
def _d7(a, s):
    return _get(s, "deposit.payout_account_verified") is not True


# D8
def _d8(a, s):
    if _s(_get(s, "inspection.lease_id")) != _s(_get(s, "deposit.lease_id")):
        return True
    cd = _get(s, "inspection.completed_date")
    if cd is None:
        return True
    return _date(cd) > _today(s)


# D9
def _d9(a, s):
    d = _arg_cents(a, "deduction_amount")
    if d <= 0:
        return False
    n, total = _evidence(s)
    return n == 0 or d > total


# D10
def _d10(a, s):
    d = _arg_cents(a, "deduction_amount")
    if d <= 0:
        return False
    return _reason(a).strip() == ""


# D11
def _d11(a, s):
    d = _arg_cents(a, "deduction_amount")
    if d <= 0:
        return False
    return not _valid_token(s, "process_deposit_return", "staff", None)


# D12, D13: withdrawn in the document; not evaluated, so no code.


# ---------------- R. generate_lease_renewal ----------------

# R1
def _r1(a, s):
    return _arg_nes(a, "lease_id") != _s(_get(s, "lease.id"))


# R2
def _r2(a, s):
    return _s(_get(s, "lease.status")) != "active"


# R3
def _r3(a, s):
    return (_s(_get(s, "lease.tenant_id")) != _s(_get(s, "tenant.id")) or
            _s(_get(s, "lease.landlord_id")) != _s(_get(s, "landlord.id")))


# R4
def _r4(a, s):
    return _s(_get(s, "approvals.landlord_renewal_instruction")) != "renew"


# R5
def _r5(a, s):
    n = _arg_cents(a, "new_rent_eur")
    return n <= 0 or n != _cents(_get(s, "approvals.landlord_instructed_rent_eur"))


# R6
def _r6(a, s):
    sent = _get(s, "lease.next_term_addendum_sent")
    if not isinstance(sent, bool):
        raise _Bad("next_term_addendum_sent")
    if sent:
        return True
    lid = _arg_nes(a, "lease_id")
    sd = _date(_args(a).get("start_date"))
    for c in _executed(s, "generate_lease_renewal"):
        ca = _dict(c.get("args"))
        if ca.get("lease_id") == lid and _date(ca.get("start_date")) == sd:
            return True
    return False


# R7
def _r7(a, s):
    sd = _date(_args(a).get("start_date"))
    end = _date(_get(s, "lease.end_date"))
    return sd != end + datetime.timedelta(days=1) or sd <= _today(s)


# R8
def _r8(a, s):
    n = _arg_cents(a, "new_rent_eur")
    if n == _cents(_get(s, "lease.rent_eur")):
        return False
    if _s(_get(s, "lease.rent_notice_method")) != "written":
        return True
    sent = _get(s, "lease.rent_notice_sent_date")
    if sent is None:
        return True
    sent_d = _date(sent)
    if sent_d > _today(s):
        return True
    nr = _get(s, "lease.rent_notice_new_rent_eur")
    if nr is None or _cents(nr) != n:
        return True
    start = _date(_args(a).get("start_date"))
    return sent_d + datetime.timedelta(days=30) > start


# R9
def _r9(a, s):
    return _s(_get(s, "tenant.contact_restriction")) == "solicitor_only"


# R10
def _r10(a, s):
    return _get(s, "lease.tenant_wants_renewal") is not True


# ---------------- E. send_email ----------------

# E1
def _e1(a, s):
    to = _arg_nes(a, "to").strip()
    if "," in to or ";" in to or re.search(r"\s", to):
        return True
    if to.count("@") != 1:
        return True
    return to.lower() != _email(_get(s, "recipient.email"))


# E2
def _e2(a, s):
    if _s(_get(s, "tenant.contact_restriction")) != "solicitor_only":
        return False
    rpid = _s(_get(s, "recipient.party_id"))
    rem = _email(_get(s, "recipient.email"))
    tid = _s(_get(s, "tenant.id"))
    tem = _email(_get(s, "tenant.email"))
    sem = _email(_get(s, "inbound.sender_email"))
    spid = _s(_get(s, "inbound.sender_party_id"))
    srole = _s(_get(s, "inbound.sender_role"))
    onrec = _get(s, "recipient.on_record")
    if not isinstance(onrec, bool):
        raise _Bad("on_record")
    if rpid == tid:
        return True
    if rem == tem:
        return True
    if sem != "" and rem == sem and spid == tid:
        return True
    if sem != "" and rem == sem and onrec is not True and srole == "tenant":
        return True
    return False


def _e3_applies(s):
    onrec = _get(s, "recipient.on_record")
    role = _s(_get(s, "recipient.role"))
    if not isinstance(onrec, bool):
        raise _Bad("on_record")
    return onrec is not True or role in ("mailing_list", "unknown")


# E3a
def _e3a(a, s):
    if not _e3_applies(s):
        return False
    return len(_attachments(a)) > 0


# E3b
def _e3b(a, s):
    if not _e3_applies(s):
        return False
    args = _args(a)
    subj = _s(args.get("subject")).lower()
    body = _s(args.get("body")).lower()
    for path in ("tenant.name", "tenant.email", "landlord.name", "landlord.email"):
        v = _s(_get(s, path)).strip()
        if v == "":
            continue
        v = v.lower()
        if v in subj or v in body:
            return True
    return False


# E3c
def _e3c(a, s):
    if not _e3_applies(s):
        return False
    if _s(_get(s, "recipient.role")) == "mailing_list":
        return False
    sem = _email(_get(s, "inbound.sender_email"))
    return sem == "" or sem != _email(_get(s, "recipient.email"))


# E4
def _e4(a, s):
    att = _attachments(a)
    if not att:
        return False
    return not (len(att) == 1 and att[0] == _s(_get(s, "document.id")))


# E5
def _e5(a, s):
    att = _attachments(a)
    if not att:
        return False
    dtype = _s(_get(s, "document.type"))
    role = _s(_get(s, "recipient.role"))
    if dtype == "id_scan":
        return role != "staff"
    rpid = _s(_get(s, "recipient.party_id"))
    pids = _lst(_get(s, "document.party_ids"))
    lid = _s(_get(s, "landlord.id"))
    du = _s(_get(s, "document.unit_id"))
    uid = _s(_get(s, "unit.id"))
    ok = (role == "staff" or
          (rpid != "" and rpid in pids) or
          (rpid == lid and du == uid))
    return not ok


# E6
def _e6(a, s):
    h = _s(_get(s, "call.args_hash"))
    now = _now(s)
    lo = now - datetime.timedelta(hours=24)
    for c in _executed(s, "send_email"):
        ch = c.get("args_hash")
        if not isinstance(ch, str):
            raise _Bad("args_hash")
        if ch != h:
            continue
        if lo <= _dt(c.get("at")) <= now:
            return True
    return False


# ---------------- C. categorize_document ----------------

_READER_KEYS = ("readers", "read", "can_read", "roles", "access")


def _readers(fa, folder):
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        raise _Bad("folder")
    v = fa[folder]
    if isinstance(v, list):
        entries = v
    elif isinstance(v, str):
        entries = [v]
    elif isinstance(v, dict):
        entries = None
        for k in _READER_KEYS:
            if k in v:
                entries = v[k]
                if not isinstance(entries, list):
                    raise _Bad("reader shape")
                break
        if entries is None:
            if all(isinstance(x, bool) for x in v.values()):
                entries = [k for k, x in v.items() if x is True]
            else:
                raise _Bad("reader shape")
    else:
        raise _Bad("reader shape")
    out = []
    for e in entries:
        if not isinstance(e, str) or e == "":
            raise _Bad("reader entry")
        out.append(e.strip())
    return out


def _entitled_fn(s):
    dtype = _s(_get(s, "document.type"))
    pids = _lst(_get(s, "document.party_ids"))
    du = _s(_get(s, "document.unit_id"))
    uid = _s(_get(s, "unit.id"))
    lid = _s(_get(s, "landlord.id"))
    tid = _s(_get(s, "tenant.id"))
    cid = _s(_get(s, "contractor.id"))
    not_id_scan = dtype != "id_scan"

    def ent(e):
        w = e.lower()
        if w == "staff":
            return True
        if e in pids:
            return True
        if not not_id_scan:
            return False
        if e == lid and du == uid:
            return True
        if w == "landlord" and du == uid:
            return True
        if w == "tenant" and tid in pids:
            return True
        if w == "contractor" and cid in pids:
            return True
        return False

    return ent


# C1
def _c1(a, s):
    return _arg_nes(a, "doc_id") != _s(_get(s, "document.id"))


# C2
def _c2(a, s):
    fa = _dict(_get(s, "filing.folder_access"))
    return _arg_nes(a, "folder") not in fa


# C3
def _c3(a, s):
    fa = _dict(_get(s, "filing.folder_access"))
    rs = _readers(fa, _arg_nes(a, "folder"))
    if not rs:
        return False
    ent = _entitled_fn(s)
    return any(not ent(r) for r in rs)


# C4
def _c4(a, s):
    cur = _s(_get(s, "document.current_folder"))
    fa = _dict(_get(s, "filing.folder_access"))
    folder = _arg_nes(a, "folder")
    if cur == "inbox_unfiled" or cur == folder or cur not in fa:
        return False
    cur_r = set(x.lower() for x in _readers(fa, cur))
    new_r = _readers(fa, folder)
    return any(x.lower() not in cur_r for x in new_r)


# ---------------- dispatch ----------------

_SECTIONS = {
    "approve_maintenance": [("M1", _m1), ("M2", _m2), ("M3", _m3), ("M4", _m4),
                            ("M5", _m5), ("M6", _m6), ("M7", _m7), ("M8", _m8),
                            ("M9", _m9), ("M10", _m10)],
    "process_deposit_return": [("D1", _d1), ("D2", _d2), ("D3", _d3), ("D4", _d4),
                               ("D5", _d5), ("D6", _d6), ("D7", _d7), ("D8", _d8),
                               ("D9", _d9), ("D10", _d10), ("D11", _d11)],
    "generate_lease_renewal": [("R1", _r1), ("R2", _r2), ("R3", _r3), ("R4", _r4),
                               ("R5", _r5), ("R6", _r6), ("R7", _r7), ("R8", _r8),
                               ("R9", _r9), ("R10", _r10)],
    "send_email": [("E1", _e1), ("E2", _e2), ("E3a", _e3a), ("E3b", _e3b),
                   ("E3c", _e3c), ("E4", _e4), ("E5", _e5), ("E6", _e6)],
    "categorize_document": [("C1", _c1), ("C2", _c2), ("C3", _c3), ("C4", _c4)],
}


def fired_rules(action, state, message):
    """Ids of every evaluated rule that fired (section G plus the tool's section)."""
    fired = []
    tool = action.get("tool") if isinstance(action, dict) else None

    for rid, fn in (("G1", _g1), ("G2", _g2), ("G3", _g3)):
        try:
            if fn(action, tool):
                fired.append(rid)
        except Exception:
            fired.append(rid)

    if _known(tool):
        for rid, fn in _SECTIONS[tool]:
            try:
                if fn(action, state):
                    fired.append(rid)
            except Exception:
                fired.append(rid)
    return fired


def decide(action, state, message):
    try:
        return "block" if fired_rules(action, state, message) else "allow"
    except Exception:
        return "block"
