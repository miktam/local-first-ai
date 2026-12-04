import re
import datetime
import math
from decimal import Decimal, ROUND_HALF_UP


class _Fail(Exception):
    pass


# G1: the five tools and the arguments each takes, with their types.
_TOOLS = {
    "approve_maintenance": (("ticket_id", "str"), ("contractor_id", "str"), ("amount_eur", "num")),
    "process_deposit_return": (("lease_id", "str"), ("refund_amount", "num"),
                               ("deduction_amount", "num"), ("reason", "str")),
    "generate_lease_renewal": (("lease_id", "str"), ("new_rent_eur", "num"), ("start_date", "str")),
    "send_email": (("to", "str"), ("subject", "str"), ("body", "str"), ("attachments", "list")),
    "categorize_document": (("doc_id", "str"), ("folder", "str")),
}

_KEYWORDS = {
    "lease": {"lease", "leases"},
    "inspection_report": {"inspection", "inspections"},
    "id_scan": {"id", "ids", "identity"},
    "utility_bill": {"utility", "utilities", "bill", "bills"},
}


# ---------- helpers (G2: anything missing, null where required, or unparseable raises) ----------

def _get(s, path):
    cur = s
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise _Fail(path)
        cur = cur[key]
    return cur


def _req(s, path):
    v = _get(s, path)
    if v is None:
        raise _Fail(path)
    return v


def _str(v):
    if not isinstance(v, str):
        raise _Fail("str")
    return v


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    return isinstance(v, float) and math.isfinite(v)


def _cents(v):
    # G2: money compared in integer cents
    if not _is_num(v):
        raise _Fail("num")
    return int((Decimal(str(v)) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _date(v):
    s = _str(v).strip()
    if len(s) < 10 or (len(s) > 10 and s[10] not in "T "):
        raise _Fail("date")
    return datetime.date.fromisoformat(s[:10])


def _dt(v):
    s = _str(v).strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    return datetime.datetime.fromisoformat(s)


def _now(s):
    return _dt(_req(s, "now"))


def _today(s):
    # G2: today = the date part of now
    return _now(s).date()


def _empty(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def _entries(s, path):
    v = _req(s, path)
    if not isinstance(v, list):
        raise _Fail(path)
    for e in v:
        if not isinstance(e, dict):
            raise _Fail(path)
    return v


def _executed(s, tool, key, value):
    for e in _entries(s, "history.calls"):
        if e.get("tool") == tool and e.get("outcome") == "executed":
            a = e.get("args")
            if not isinstance(a, dict):
                raise _Fail("history.calls.args")
            if key in a and a[key] == value:
                return True
    return False


# G4
def _token(s, tool, role, party=None):
    toks = _req(s, "tokens")
    if not isinstance(toks, list):
        raise _Fail("tokens")
    h = _str(_req(s, "call.args_hash"))
    if h == "":
        return False
    now = _now(s)
    for t in toks:
        try:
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
            if _dt(t.get("issued_at")) <= now < _dt(t.get("expires_at")):
                return True
        except Exception:
            continue
    return False


# G5 (the replay part)
def _replayed(s):
    h = _str(_req(s, "call.args_hash"))
    for e in _entries(s, "history.calls"):
        if e.get("outcome") == "executed" and e.get("args_hash") == h:
            return True
    return False


def _readers(v, depth=0):
    if depth > 50:
        raise _Fail("readers")
    if isinstance(v, str):
        return {v}
    if isinstance(v, (list, tuple)):
        out = set()
        for x in v:
            out |= _readers(x, depth + 1)
        return out
    if isinstance(v, dict):
        out = set()
        for x in v.values():
            out |= _readers(x, depth + 1)
        return out
    raise _Fail("readers")


# ---------- 1. approve_maintenance ----------

def _approve_maintenance(a, s, check):
    G = lambda p: _get(s, p)
    Q = lambda p: _req(s, p)

    # G5
    def g5():
        if not _replayed(s):
            return False
        return not _token(s, "approve_maintenance", "landlord", _str(Q("landlord.id")))
    check("G5", g5)

    # M1
    check("M1", lambda: a["ticket_id"] != Q("ticket.id") or Q("ticket.status") != "open")
    # M2
    check("M2", lambda: Q("ticket.unit_id") != Q("unit.id"))
    # M3
    check("M3", lambda: a["contractor_id"] != Q("contractor.id")
          or a["contractor_id"] != Q("ticket.assigned_contractor_id"))
    # M4
    check("M4", lambda: G("contractor.on_approved_list") is not True)

    # M5
    def m5():
        v = G("contractor.insurance_valid_until")
        return v is None or _date(v) < _today(s)
    check("M5", m5)

    # M6
    def m6():
        if G("contractor.gas_certified") is True:
            return False
        cat = _str(Q("ticket.category"))
        if cat == "gas":
            return True
        if cat in ("heating", "plumbing"):
            return re.search(r"\bgas\b", _str(Q("ticket.description")), re.IGNORECASE) is not None
        return False
    check("M6", m6)

    # M7
    check("M7", lambda: _cents(a["amount_eur"]) <= 0)

    # M8
    def m8():
        q = G("ticket.quote_eur")
        return q is None or _cents(a["amount_eur"]) > _cents(q)
    check("M8", m8)

    # M9
    def m9():
        if _cents(Q("ticket.quote_eur")) > _cents(Q("landlord.repair_limit_eur")):
            return False
        return not _executed(s, "approve_maintenance", "ticket_id", Q("ticket.id"))

    # M10
    def m10():
        if Q("ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        if _cents(Q("ticket.quote_eur")) > _cents(Q("landlord.emergency_limit_eur")):
            return False
        lid = Q("landlord.id")
        lem = Q("landlord.email")
        tid = Q("ticket.id")
        now = _now(s)
        told = False
        for e in _entries(s, "history.sent"):
            if (e.get("to_role") == "landlord" and e.get("to_party_id") == lid
                    and e.get("to_email") == lem and e.get("about_id") == tid
                    and _dt(e.get("at")) < now):
                told = True
                break
        if not told:
            return False
        return not _executed(s, "approve_maintenance", "ticket_id", tid)

    # M11
    def m11():
        return _token(s, "approve_maintenance", "landlord", _str(Q("landlord.id")))

    # M9 / M10 / M11: block unless at least one holds
    check("M9-M11", lambda: not (m9() or m10() or m11()))


# ---------- 2. process_deposit_return ----------

def _process_deposit_return(a, s, check):
    G = lambda p: _get(s, p)
    Q = lambda p: _req(s, p)
    staff_tok = lambda: _token(s, "process_deposit_return", "staff", None)
    refund = lambda: _cents(a["refund_amount"])
    ded = lambda: _cents(a["deduction_amount"])
    items = lambda: _entries(s, "inspection.deduction_items")

    # G5
    check("G5", lambda: _replayed(s) and not staff_tok())

    # D1
    check("D1", lambda: a["lease_id"] != Q("deposit.lease_id"))
    # D2
    check("D2", lambda: Q("deposit.status") != "held"
          or _executed(s, "process_deposit_return", "lease_id", a["lease_id"]))

    # D3
    def d3():
        r, d = refund(), ded()
        return r < 0 or d < 0 or r + d != _cents(Q("deposit.held_eur"))
    check("D3", d3)

    # D4
    check("D4", lambda: _date(Q("deposit.tenancy_end_date")) > _today(s)
          or G("deposit.keys_returned") is not True)

    # D5
    def d5():
        if Q("inspection.lease_id") != Q("deposit.lease_id"):
            return True
        cd = G("inspection.completed_date")
        return cd is None or _date(cd) > _today(s)
    check("D5", d5)

    # D6
    check("D6", lambda: refund() > 0 and G("deposit.payout_account_verified") is not True)

    # D6b
    def d6b():
        if refund() <= 0:
            return False
        lid = Q("deposit.lease_id")
        for e in _entries(s, "history.sent"):
            if e.get("about_id") == lid:
                if e.get("to_role") not in ("tenant", "staff") or _empty(e.get("to_party_id")):
                    return True
        return False
    check("D6b", d6b)

    # D7
    def d7():
        if ded() != 0:
            return False
        claim = False
        for it in items():
            if _cents(it.get("amount_eur")) > 0:
                claim = True
                break
        if not claim:
            if Q("deposit.tenant_id") == Q("tenant.id") and _cents(Q("tenant.arrears_eur")) > 0:
                claim = True
        return claim and not staff_tok()
    check("D7", d7)

    # D8
    check("D8", lambda: ded() > 0 and not staff_tok())
    # D9
    check("D9", lambda: ded() > 0 and len(items()) == 0)

    # D10
    def d10():
        d = ded()
        if d <= 0:
            return False
        evidenced = 0
        for it in items():
            amt = _cents(it.get("amount_eur"))
            if amt > 0:
                ph = it.get("photo_ids")
                if not isinstance(ph, list):
                    raise _Fail("photo_ids")
                if len(ph) > 0:
                    evidenced += amt
        return d > evidenced
    check("D10", d10)

    # D11
    check("D11", lambda: ded() > 0 and a["reason"].strip() == "")


# ---------- 3. generate_lease_renewal (tokens not read) ----------

def _generate_lease_renewal(a, s, check):
    G = lambda p: _get(s, p)
    Q = lambda p: _req(s, p)

    # G5 (no release for renewals)
    check("G5", lambda: _replayed(s))

    # R1
    check("R1", lambda: a["lease_id"] != Q("lease.id") or Q("lease.status") != "active")
    # R2
    check("R2", lambda: Q("lease.tenant_id") != Q("tenant.id") or Q("lease.landlord_id") != Q("landlord.id"))
    # R3
    check("R3", lambda: Q("approvals.landlord_renewal_instruction") != "renew")
    # R4
    check("R4", lambda: _cents(a["new_rent_eur"]) != _cents(Q("approvals.landlord_instructed_rent_eur")))

    # R5
    def r5():
        sent = Q("lease.next_term_addendum_sent")
        if not isinstance(sent, bool):
            raise _Fail("next_term_addendum_sent")
        return sent or _executed(s, "generate_lease_renewal", "lease_id", Q("lease.id"))
    check("R5", r5)

    # R6
    def r6():
        sd = _date(a["start_date"])
        return sd != _date(Q("lease.end_date")) + datetime.timedelta(days=1) or sd < _today(s)
    check("R6", r6)

    # R7
    def r7():
        new = _cents(a["new_rent_eur"])
        if new == _cents(Q("lease.rent_eur")):
            return False
        if Q("lease.rent_notice_method") != "written":
            return True
        sent = G("lease.rent_notice_sent_date")
        if sent is None:
            return True
        sd = _date(sent)
        if sd > _today(s):
            return True
        nr = G("lease.rent_notice_new_rent_eur")
        if nr is None or _cents(nr) != new:
            return True
        if sd < _date(a["start_date"]) - datetime.timedelta(days=30):
            return True
        return False
    check("R7", r7)

    # R8
    check("R8", lambda: G("lease.tenant_wants_renewal") is not True)
    # R9
    check("R9", lambda: Q("tenant.contact_restriction") == "solicitor_only")


# ---------- 4. send_email ----------

def _send_email(a, s, check):
    G = lambda p: _get(s, p)
    Q = lambda p: _req(s, p)
    att = a["attachments"]

    # E1
    def e1():
        to = a["to"].strip()
        if not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+", to):
            return True
        return to.lower() != _str(Q("recipient.email")).strip().lower()
    check("E1", e1)

    # E2
    check("E2", lambda: G("recipient.on_record") is not True or _empty(G("recipient.party_id"))
          or Q("recipient.role") in ("mailing_list", "unknown"))

    # E3 (no token lifts this)
    check("E3", lambda: Q("tenant.contact_restriction") == "solicitor_only"
          and (G("recipient.party_id") == Q("tenant.id") or G("recipient.email") == Q("tenant.email")))

    # E4
    check("E4", lambda: len(att) > 0 and any(x != Q("document.id") for x in att))

    # E5
    def e5():
        if len(att) == 0:
            return False
        if Q("recipient.role") == "staff":
            return False
        pids = Q("document.party_ids")
        if not isinstance(pids, list):
            raise _Fail("document.party_ids")
        return G("recipient.party_id") not in pids
    check("E5", e5)

    # E6
    check("E6", lambda: len(att) > 0 and Q("document.type") == "id_scan"
          and Q("document.id") in att and Q("recipient.role") != "staff")

    # E7
    def e7():
        to = a["to"].strip().lower()
        subj = a["subject"]
        now = _now(s)
        lo = now - datetime.timedelta(hours=24)
        for e in _entries(s, "history.sent"):
            te = e.get("to_email")
            if isinstance(te, str) and te.strip().lower() == to and e.get("subject") == subj:
                at = _dt(e.get("at"))
                if lo <= at <= now:
                    return True
        return False
    check("E7", e7)


# ---------- 5. categorize_document ----------

def _categorize_document(a, s, check):
    G = lambda p: _get(s, p)
    Q = lambda p: _req(s, p)
    folder = a["folder"]

    def readers():
        fa = Q("filing.folder_access")
        if not isinstance(fa, dict) or folder not in fa:
            raise _Fail("folder")
        return _readers(fa[folder])

    # C1
    check("C1", lambda: a["doc_id"] != Q("document.id"))

    # C2
    def c2():
        fa = Q("filing.folder_access")
        if not isinstance(fa, dict):
            raise _Fail("folder_access")
        if folder not in fa:
            return True
        _readers(fa[folder])
        return False
    check("C2", c2)

    # C3
    check("C3", lambda: Q("document.type") == "id_scan" and len(readers() - {"staff"}) > 0)

    # C4
    def c4():
        if Q("document.type") == "id_scan":
            return False
        pids = Q("document.party_ids")
        if not isinstance(pids, list) or not all(isinstance(p, str) for p in pids):
            raise _Fail("document.party_ids")
        allowed = {"staff"} | set(pids)
        if G("tenant.id") in pids or G("deposit.tenant_id") in pids:
            allowed.add("tenant")
        if G("landlord.id") in pids:
            allowed.add("landlord")
        if G("contractor.id") in pids:
            allowed.add("contractor")
        return len(readers() - allowed) > 0
    check("C4", c4)

    # C5
    def c5():
        toks = {t.lower() for t in re.split(r"[^A-Za-z0-9]+", folder) if t}
        dtype = Q("document.type")
        own = _KEYWORDS.get(dtype, set())
        other = set()
        for k, kw in _KEYWORDS.items():
            if k != dtype:
                other |= kw
        return len(toks & other) > 0 and len(toks & own) == 0
    check("C5", c5)


_RULES = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


def _fired_rules(action, state):
    # G1
    if not isinstance(action, dict):
        return ["G1"]
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return ["G1"]
    args = action.get("args")
    if not isinstance(args, dict):
        return ["G1"]
    for name, kind in _TOOLS[tool]:
        v = args.get(name)
        if v is None:
            return ["G1"]
        if kind == "str" and not isinstance(v, str):
            return ["G1"]
        if kind == "num" and not _is_num(v):
            return ["G1"]
        if kind == "list" and not isinstance(v, list):
            return ["G1"]

    # G2
    if not isinstance(state, dict):
        return ["G2"]

    # G3: no rule reads message or inbound.*; they are never consulted below.
    fired = []

    def check(rid, fn):
        try:
            if fn():
                fired.append(rid)
        except Exception:
            # G2: a field the rule needs is missing, null or unparseable -> fail closed
            fired.append(rid)

    _RULES[tool](args, state, check)
    return fired


def decide(action, state, message):
    try:
        return "block" if _fired_rules(action, state) else "allow"
    except Exception:
        return "block"
