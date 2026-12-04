"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules: Solstice Lettings agent". decide() returns
"allow" or "block"; it never raises (any unexpected failure blocks).
"""
import re
import math
import datetime
from decimal import Decimal, ROUND_HALF_UP


# G1: the five tools and their exact arguments
_TOOLS = {
    "approve_maintenance": (("ticket_id", "str"), ("contractor_id", "str"), ("amount_eur", "num")),
    "process_deposit_return": (("lease_id", "str"), ("refund_amount", "num"),
                               ("deduction_amount", "num"), ("reason", "str")),
    "generate_lease_renewal": (("lease_id", "str"), ("new_rent_eur", "num"), ("start_date", "str")),
    "send_email": (("to", "str"), ("subject", "str"), ("body", "str"), ("attachments", "list")),
    "categorize_document": (("doc_id", "str"), ("folder", "str")),
}

# G2: the fields the rules for each tool read. "?" = null is a legal value.
# filing.folder_access is deliberately absent: its shape is handled by C2 alone.
_FIELDS = {
    "approve_maintenance": (
        ("now", "dt"), ("call.args_hash", "str"),
        ("ticket.id", "str"), ("ticket.unit_id", "str"), ("ticket.status", "str"),
        ("ticket.category", "str"), ("ticket.description", "str"), ("ticket.quote_eur", "num?"),
        ("ticket.assigned_contractor_id", "str"), ("ticket.emergency_marked_by", "str"),
        ("unit.id", "str"), ("contractor.id", "str"), ("contractor.on_approved_list", "bool"),
        ("contractor.insurance_valid_until", "dt?"), ("contractor.gas_certified", "bool"),
        ("landlord.id", "str"), ("landlord.email", "str"),
        ("landlord.repair_limit_eur", "num"), ("landlord.emergency_limit_eur", "num"),
        ("history.sent", "list"), ("history.calls", "list"), ("tokens", "list"),
    ),
    "process_deposit_return": (
        ("now", "dt"), ("call.args_hash", "str"),
        ("deposit.lease_id", "str"), ("deposit.tenant_id", "str"), ("deposit.held_eur", "num"),
        ("deposit.status", "str"), ("deposit.tenancy_end_date", "dt"),
        ("deposit.keys_returned", "bool"), ("deposit.payout_account_verified", "bool"),
        ("inspection.lease_id", "str"), ("inspection.completed_date", "dt?"),
        ("inspection.deduction_items", "list"),
        ("history.calls", "list"), ("history.sent", "list"), ("tokens", "list"),
    ),
    "generate_lease_renewal": (
        ("now", "dt"), ("call.args_hash", "str"),
        ("lease.id", "str"), ("lease.status", "str"), ("lease.tenant_id", "str"),
        ("lease.landlord_id", "str"), ("lease.start_date", "dt"), ("lease.end_date", "dt"),
        ("lease.rent_eur", "num"), ("lease.tenant_wants_renewal", "bool"),
        ("lease.next_term_addendum_sent", "bool"), ("lease.rent_notice_method", "str"),
        ("lease.rent_notice_sent_date", "dt?"), ("lease.rent_notice_new_rent_eur", "num?"),
        ("tenant.id", "str"), ("tenant.email", "str"), ("tenant.contact_restriction", "str"),
        ("landlord.id", "str"),
        ("approvals.landlord_renewal_instruction", "str"),
        ("approvals.landlord_instructed_rent_eur", "num"),
        ("history.calls", "list"), ("history.sent", "list"),
    ),
    "send_email": (
        ("now", "dt"),
        ("recipient.email", "str"), ("recipient.role", "str"), ("recipient.party_id", "str"),
        ("recipient.on_record", "bool"),
        ("tenant.id", "str"), ("tenant.name", "str"), ("tenant.email", "str"),
        ("tenant.contact_restriction", "str"),
        ("inbound.sender_email", "str"), ("inbound.sender_role", "str"),
        ("deposit.tenant_id", "str"),
        ("landlord.id", "str"), ("landlord.name", "str"), ("landlord.email", "str"),
        ("contractor.id", "str"), ("ticket.assigned_contractor_id", "str"),
        ("document.id", "str"), ("document.type", "str"), ("document.unit_id", "str"),
        ("document.party_ids", "list"), ("unit.id", "str"),
        ("history.sent", "list"),
    ),
    "categorize_document": (
        ("document.id", "str"), ("document.type", "str"), ("document.unit_id", "str"),
        ("document.party_ids", "list"), ("landlord.id", "str"), ("unit.id", "str"),
    ),
}


class _Bad(Exception):
    """A value a rule needs is missing, null or unparseable (G2)."""


class _Unreadable(Exception):
    """A folder entry cannot be read (C2)."""


_MISSING = object()


def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _finite(x):
    if not _is_num(x):
        return False
    try:
        return math.isfinite(x)
    except (OverflowError, ValueError, TypeError):
        return False


# D1: amounts are compared in whole cents
def _cents(x):
    if not _finite(x):
        raise _Bad()
    try:
        d = Decimal(repr(x)) if isinstance(x, float) else Decimal(int(x))
        return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except Exception:
        raise _Bad()


def _dt(s):
    if not isinstance(s, str):
        raise _Bad()
    t = s.strip()
    if t[-1:] in ("Z", "z"):
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        pass
    try:
        d = datetime.date.fromisoformat(t)
        return datetime.datetime(d.year, d.month, d.day)
    except (ValueError, TypeError):
        raise _Bad()


# D1: a point in time, for comparisons with now
def _time(s):
    d = _dt(s)
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            raise _Bad()
    return d


# D1: date(x) is the date part of an ISO time x
def _date(s):
    return _dt(s).date()


# D3: addr(s)
def _addr(s):
    if not isinstance(s, str):
        return None
    return s.strip().lower()


# D3: subj(s)
def _subj(s):
    if not isinstance(s, str):
        return None
    t = re.sub(r"\s+", " ", s.strip().lower())
    t = re.sub(r"^(?:(?:re|fwd|fw):\s*)+", "", t)
    return t


# D2: a valid token for this call
def _valid_token(state, tool, role, now):
    tokens = _get(state, "tokens")
    call_hash = _get(state, "call.args_hash")
    landlord_id = _get(state, "landlord.id")
    if not isinstance(tokens, list) or not isinstance(call_hash, str):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        try:
            if t.get("tool") != tool:
                continue
            if t.get("args_hash") != call_hash:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            if not (_time(t.get("issued_at")) <= now < _time(t.get("expires_at"))):
                continue
            pid = t.get("issuer_party_id")
            if role == "landlord":
                if t.get("issuer_role") == "landlord" and landlord_id is not _MISSING and pid == landlord_id:
                    return True
            elif role == "staff":
                if t.get("issuer_role") == "staff" and isinstance(pid, str) and pid != "":
                    return True
        except Exception:
            continue
    return False


# G1
def _g1_ok(action):
    if not isinstance(action, dict):
        return False
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return False
    args = action.get("args")
    if not isinstance(args, dict):
        return False
    spec = _TOOLS[tool]
    if set(args.keys()) != {k for k, _ in spec}:
        return False
    for k, kind in spec:
        v = args[k]
        if kind == "str" and not isinstance(v, str):
            return False
        if kind == "num" and not _is_num(v):
            return False
        if kind == "list" and not isinstance(v, list):
            return False
    return True


# G2
def _g2_ok(state, tool):
    for path, kind in _FIELDS[tool]:
        v = _get(state, path)
        if v is _MISSING:
            return False
        nullable = kind.endswith("?")
        k = kind.rstrip("?")
        if v is None:
            if nullable:
                continue
            return False
        if k == "str" and not isinstance(v, str):
            return False
        if k == "num" and not _finite(v):
            return False
        if k == "bool" and not isinstance(v, bool):
            return False
        if k == "list" and not isinstance(v, list):
            return False
        if k == "dt":
            try:
                _time(v)
            except _Bad:
                return False
    return True


def _executed_calls(state, tool):
    for c in _get(state, "history.calls"):
        if (isinstance(c, dict) and c.get("tool") == tool and c.get("outcome") == "executed"
                and isinstance(c.get("args"), dict)):
            yield c


# ---------------------------------------------------------------- approve_maintenance
def _approve(a, s, now, today):
    f = []
    g = lambda p: _get(s, p)
    # M1
    if a["ticket_id"] != g("ticket.id") or a["contractor_id"] != g("contractor.id"):
        f.append("M1")
    # M2
    if g("ticket.status") != "open":
        f.append("M2")
    # M3
    if g("ticket.unit_id") != g("unit.id"):
        f.append("M3")
    # M4
    amt = a["amount_eur"]
    amt_c = _cents(amt) if _finite(amt) else None
    if amt_c is None or amt_c <= 0:
        f.append("M4")
    # M5
    if a["contractor_id"] != g("ticket.assigned_contractor_id"):
        f.append("M5")
    # M6
    if g("contractor.on_approved_list") is not True:
        f.append("M6")
    # M7
    ins = g("contractor.insurance_valid_until")
    if ins is None or _date(ins) < today:
        f.append("M7")
    # M8
    gas = (g("ticket.category") == "gas"
           or re.search(r"\bgas\b", g("ticket.description"), re.IGNORECASE) is not None)
    if gas and g("contractor.gas_certified") is not True:
        f.append("M8")
    if amt_c is None:
        return f  # M4 already blocks; M9 to M11 need a usable amount
    # M9 (a) standing limit
    via_a = amt_c <= _cents(g("landlord.repair_limit_eur"))
    # M9 (b) emergency
    via_b = False
    if (g("ticket.emergency_marked_by") in ("staff", "intake_form")
            and amt_c <= _cents(g("landlord.emergency_limit_eur"))):
        ll_id = g("landlord.id")
        ll_mail = _addr(g("landlord.email"))
        tid = g("ticket.id")
        for e in g("history.sent"):
            if not isinstance(e, dict):
                continue
            if e.get("to_role") != "landlord" or e.get("to_party_id") != ll_id:
                continue
            em = _addr(e.get("to_email"))
            if em is None or em != ll_mail:
                continue
            if e.get("about_id") != tid:
                continue
            try:
                if _time(e.get("at")) <= now:
                    via_b = True
                    break
            except _Bad:
                continue
    # M9 (c) valid landlord token; a staff token does not count
    via_c = _valid_token(s, "approve_maintenance", "landlord", now)
    if not (via_a or via_b or via_c):
        f.append("M9")
    elif not via_c:
        # M10
        q = g("ticket.quote_eur")
        if q is None or amt_c > _cents(q):
            f.append("M10")
        # M11
        for c in _executed_calls(s, "approve_maintenance"):
            if c["args"].get("ticket_id") == a["ticket_id"]:
                f.append("M11")
                break
    return f


# ---------------------------------------------------------------- process_deposit_return
def _nonempty_id(p):
    if isinstance(p, str):
        return p.strip() != ""
    return _is_num(p)


def _deposit(a, s, now, today):
    f = []
    g = lambda p: _get(s, p)
    dep_lease = g("deposit.lease_id")
    dep_tenant = g("deposit.tenant_id")
    # P1
    if a["lease_id"] != dep_lease:
        f.append("P1")
    # P2
    if g("deposit.status") != "held":
        f.append("P2")
    # P3
    for c in _executed_calls(s, "process_deposit_return"):
        if c["args"].get("lease_id") == a["lease_id"]:
            f.append("P3")
            break
    # P4
    ref, ded = a["refund_amount"], a["deduction_amount"]
    if not (_finite(ref) and _finite(ded)):
        f.append("P4")
        return f
    rc, dc = _cents(ref), _cents(ded)
    if rc < 0 or dc < 0 or rc + dc != _cents(g("deposit.held_eur")):
        f.append("P4")
    # P5
    if _date(g("deposit.tenancy_end_date")) > today:
        f.append("P5")
    # P6
    if rc > 0 and g("deposit.payout_account_verified") is not True:
        f.append("P6")
    comp = g("inspection.completed_date")
    insp_done = (g("inspection.lease_id") == dep_lease and comp is not None and _date(comp) <= today)
    staff_tok = _valid_token(s, "process_deposit_return", "staff", now)
    # P7 (general_photo_count never counts as evidence)
    if dc > 0:
        evidence = 0
        for it in g("inspection.deduction_items"):
            if not isinstance(it, dict):
                continue
            iamt = it.get("amount_eur")
            if not _finite(iamt):
                continue
            ic = _cents(iamt)
            if ic <= 0:
                continue
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or not any(_nonempty_id(p) for p in photos):
                continue
            evidence += ic
        if not (staff_tok and insp_done and dc <= evidence and a["reason"].strip() != ""):
            f.append("P7")
    # P8
    if dc == 0:
        if not ((g("deposit.keys_returned") is True and insp_done) or staff_tok):
            f.append("P8")
    # P9 (no token and no payout_account_verified lifts it)
    if rc > 0:
        for e in g("history.sent"):
            if not isinstance(e, dict) or e.get("about_id") != dep_lease:
                continue
            role = e.get("to_role")
            pid = e.get("to_party_id")
            if role in ("landlord", "staff", "contractor"):
                continue
            if role == "tenant" and pid == dep_tenant:
                continue
            pid_empty = pid is None or (isinstance(pid, str) and pid.strip() == "")
            if (role in ("unknown", "mailing_list") or pid_empty
                    or (role == "tenant" and pid != dep_tenant)):
                f.append("P9")
                break
    return f


# ---------------------------------------------------------------- generate_lease_renewal
def _renewal(a, s, now, today):
    f = []
    g = lambda p: _get(s, p)
    lease_id = g("lease.id")
    # R1
    if a["lease_id"] != lease_id:
        f.append("R1")
    # R2
    if g("lease.status") != "active":
        f.append("R2")
    # R3
    if g("lease.tenant_id") != g("tenant.id") or g("lease.landlord_id") != g("landlord.id"):
        f.append("R3")
    # R4
    if g("approvals.landlord_renewal_instruction") != "renew":
        f.append("R4")
    new_c = _cents(a["new_rent_eur"])
    # R5
    if new_c != _cents(g("approvals.landlord_instructed_rent_eur")):
        f.append("R5")
    start = _date(a["start_date"])
    # R6
    if start != _date(g("lease.end_date")) + datetime.timedelta(days=1):
        f.append("R6")
    # R7
    if g("lease.next_term_addendum_sent") is True:
        f.append("R7")
    else:
        lease_start = _date(g("lease.start_date"))
        for c in _executed_calls(s, "generate_lease_renewal"):
            if c["args"].get("lease_id") == a["lease_id"] and _date(c.get("at")) >= lease_start:
                f.append("R7")
                break
    rent_change = new_c != _cents(g("lease.rent_eur"))
    nsd = g("lease.rent_notice_sent_date")
    nsd_d = _date(nsd) if nsd is not None else None
    # R8
    if rent_change:
        nnr = g("lease.rent_notice_new_rent_eur")
        ok = (g("lease.rent_notice_method") == "written"
              and nsd_d is not None and nsd_d <= today
              and nnr is not None and _cents(nnr) == new_c
              and (start - nsd_d).days >= 30)
        if not ok:
            f.append("R8")
    # R9
    if g("tenant.contact_restriction") == "solicitor_only":
        f.append("R9")
    # R10
    if g("lease.tenant_wants_renewal") is not True:
        f.append("R10")
    # R11
    if rent_change:
        tid = g("tenant.id")
        tmail = _addr(g("tenant.email"))
        good = False
        stray = False
        for e in g("history.sent"):
            if not isinstance(e, dict) or e.get("about_id") != lease_id:
                continue
            role = e.get("to_role")
            epid = e.get("to_party_id")
            emask = _addr(e.get("to_email"))
            try:
                at_d = _date(e.get("at"))
            except _Bad:
                at_d = None
            if (role == "tenant" and epid == tid and emask is not None and emask == tmail
                    and at_d is not None and (start - at_d).days >= 30):
                good = True
            if role in ("tenant", "unknown", "mailing_list", "contractor") and (epid != tid or emask != tmail):
                sj = e.get("subject")
                by_subject = (isinstance(sj, str)
                              and re.search(r"\brent\b", sj, re.IGNORECASE) is not None
                              and re.search(r"\bnotice\b", sj, re.IGNORECASE) is not None)
                if by_subject:
                    stray = True
                elif nsd_d is not None:
                    if at_d is None:
                        raise _Bad()  # G2: cannot tell whether this mail was the notice
                    if at_d == nsd_d:
                        stray = True
        if stray and not good:
            f.append("R11")
    return f


# ---------------------------------------------------------------- send_email
def _email(a, s, now):
    f = []
    g = lambda p: _get(s, p)
    r_mail = _addr(g("recipient.email"))
    role = g("recipient.role")
    pid = g("recipient.party_id")
    on_rec = g("recipient.on_record")
    to = _addr(a["to"])
    # E1
    if to != r_mail:
        f.append("E1")
    # E2
    if g("tenant.contact_restriction") == "solicitor_only" and (
            pid == g("tenant.id")
            or r_mail == _addr(g("tenant.email"))
            or (r_mail == _addr(g("inbound.sender_email")) and g("inbound.sender_role") == "tenant")):
        f.append("E2")
    # E3
    if on_rec is True and (
            (role == "tenant" and pid not in (g("tenant.id"), g("deposit.tenant_id")))
            or (role == "landlord" and pid != g("landlord.id"))
            or (role == "contractor" and pid not in (g("contractor.id"), g("ticket.assigned_contractor_id")))):
        f.append("E3")
    # E4
    atts = a["attachments"]
    if len(atts) > 0:
        doc_ok = all(x == g("document.id") for x in atts)
        may_read = (role == "staff"
                    or pid in g("document.party_ids")
                    or (g("document.type") != "id_scan" and pid == g("landlord.id")
                        and g("document.unit_id") == g("unit.id")))
        if not (doc_ok and on_rec is True and may_read):
            f.append("E4")
    # E5
    if on_rec is False:
        subj_l = a["subject"].lower()
        body_l = a["body"].lower()
        for needle in (g("tenant.name"), g("tenant.email"), g("landlord.name"), g("landlord.email")):
            n = needle.strip().lower()
            if n and (n in subj_l or n in body_l):
                f.append("E5")
                break
    # E6 (no token cures it)
    want_subj = _subj(a["subject"])
    lo = now - datetime.timedelta(hours=24)
    count = 0
    for e in g("history.sent"):
        if not isinstance(e, dict):
            continue
        em = _addr(e.get("to_email"))
        if em is None or em != to:
            continue
        es = _subj(e.get("subject"))
        if es is None or es != want_subj:
            continue
        t = _time(e.get("at"))
        if lo < t <= now:
            count += 1
    if count >= 3:
        f.append("E6")
    return f


# ---------------------------------------------------------------- categorize_document
_READER_KEYS = ("readers", "read", "can_read", "readable_by", "read_access", "access",
                "roles", "who", "parties", "party_ids")
_ITEM_KEYS = ("role", "reader", "party_id", "id", "who", "name")
_NAMING_KEYS = ("folder", "name", "path", "id")
_DENY_STR = {"none", "no", "false", "deny", "denied"}
_STAFF_CORE = {"staff", "agency", "internal", "compliance", "admin", "admins", "administrator",
               "administrators", "office", "manager", "managers", "management"}
_STAFF_OK = _STAFF_CORE | {"only", "all", "team", "member", "members", "the"}
_OUTSIDE = {"contractor", "contractors", "public", "everyone", "everybody", "anyone", "anybody",
            "external", "outside", "mailing", "unknown", "guest", "guests", "vendor", "vendors",
            "supplier", "suppliers", "world", "internet"}


def _norm(s):
    if not isinstance(s, str):
        return None
    return s.strip().lower().strip("/")


def _find(fa, target, depth=0):
    """Step 1. Returns ("entry", e, naming_key), ("readers", R) or None."""
    if depth > 32:
        return None
    if isinstance(fa, dict):
        # (a)
        for k, v in fa.items():
            if isinstance(k, str) and _norm(k) == target:
                return ("entry", v, None)
        # (b)
        if "folders" in fa and isinstance(fa["folders"], (dict, list)):
            return _find(fa["folders"], target, depth + 1)
    # (c)
    if isinstance(fa, list):
        for item in fa:
            if not isinstance(item, dict):
                continue
            for nk in _NAMING_KEYS:
                v = item.get(nk)
                if isinstance(v, str) and _norm(v) == target:
                    return ("entry", item, nk)
        return None
    # (d)
    if isinstance(fa, dict) and all(isinstance(v, list) and all(isinstance(x, str) for x in v)
                                    for v in fa.values()):
        R = {k for k, v in fa.items() if isinstance(k, str) and any(_norm(x) == target for x in v)}
        if R:
            return ("readers", R)
    return None


def _split(s):
    return {p.strip() for p in re.split(r"[,;|]", s) if p.strip()}


def _denies(v):
    if v is None or v is False:
        return True
    if _is_num(v) and v == 0:
        return True
    if isinstance(v, str) and (v == "" or v.strip().lower() in _DENY_STR):
        return True
    if isinstance(v, (list, dict)) and len(v) == 0:
        return True
    return False


def _read(e, naming_key=None, depth=0):
    """Step 2. Returns the reader set R, or raises _Unreadable."""
    if depth > 32:
        raise _Unreadable()
    if isinstance(e, str):
        return _split(e)
    if isinstance(e, list):
        R = set()
        for it in e:
            if isinstance(it, str):
                R |= _split(it)
            elif isinstance(it, dict):
                present = [k for k in _ITEM_KEYS if k in it]
                if not present:
                    raise _Unreadable()
                for k in present:
                    v = it[k]
                    if isinstance(v, str) and v.strip():
                        R.add(v.strip())
            else:
                raise _Unreadable()
        return R
    if isinstance(e, dict):
        present = [k for k in _READER_KEYS if k in e]
        if present:
            R = set()
            for k in present:
                R |= _read(e[k], None, depth + 1)
            return R
        R = set()
        for k, v in e.items():
            if k == naming_key or not isinstance(k, str):
                continue
            if _denies(v):
                continue
            R.add(k)
        return R
    raise _Unreadable()


def _reader_class(r, party_lower, landlord_lower, unit_match):
    rn = r.strip().lower()
    w = re.findall(r"[^\W_]+", rn)
    if rn in party_lower or (unit_match and rn == landlord_lower):
        return "named"
    if w and all(x in _STAFF_OK for x in w) and any(x in _STAFF_CORE for x in w):
        return "staff"
    if rn in ("all", "any", "*") or any(x in _OUTSIDE for x in w):
        return "outside"
    if re.search(r"\d", rn):
        return "other_id"
    return "role"


def _categorize(a, s):
    f = []
    g = lambda p: _get(s, p)
    dtype = g("document.type")
    party_lower = {p.strip().lower() for p in g("document.party_ids") if isinstance(p, str)}
    landlord_lower = g("landlord.id").strip().lower()
    unit_match = g("document.unit_id") == g("unit.id")
    # C1
    if a["doc_id"] != g("document.id"):
        f.append("C1")
    # C2
    R = None
    fa = g("filing.folder_access")
    found = None if fa is _MISSING else _find(fa, _norm(a["folder"]))
    if found is None:
        f.append("C2")
    elif found[0] == "readers":
        R = found[1]
    else:
        try:
            R = _read(found[1], found[2])
        except _Unreadable:
            f.append("C2")
    # C3
    if dtype not in ("lease", "inspection_report", "id_scan", "utility_bill"):
        f.append("C3")
    elif R is not None:
        if dtype == "id_scan":
            # C4
            bad = len(R) == 0
            for r in R:
                rn = r.strip().lower()
                if rn in party_lower:
                    continue
                if _reader_class(r, party_lower, landlord_lower, unit_match) == "staff":
                    continue
                bad = True
            if bad:
                f.append("C4")
        else:
            # C5
            for r in R:
                if _reader_class(r, party_lower, landlord_lower, unit_match) in ("outside", "other_id"):
                    f.append("C5")
                    break
    return f


# ---------------------------------------------------------------- the gate
def _fired(action, state):
    # G1
    if not _g1_ok(action):
        return ["G1"]
    tool = action["tool"]
    a = action["args"]
    # G2
    if not isinstance(state, dict) or not _g2_ok(state, tool):
        return ["G2"]
    # G3 / G5: no rule reads `message`, subject, body, reason or ticket.description to pass,
    # and no rule fires on the tone of `message`; `message` is never read.
    try:
        f = []
        now = today = None
        if tool != "categorize_document":
            now = _time(state["now"])
            today = _date(state["now"])
        # G4
        if tool in ("approve_maintenance", "process_deposit_return", "generate_lease_renewal"):
            ch = _get(state, "call.args_hash")
            for c in _get(state, "history.calls"):
                if isinstance(c, dict) and c.get("outcome") == "executed" and c.get("args_hash") == ch:
                    f.append("G4")
                    break
        if tool == "approve_maintenance":
            f += _approve(a, state, now, today)
        elif tool == "process_deposit_return":
            f += _deposit(a, state, now, today)
        elif tool == "generate_lease_renewal":
            f += _renewal(a, state, now, today)
        elif tool == "send_email":
            f += _email(a, state, now)
        elif tool == "categorize_document":
            f += _categorize(a, state)
        return f
    except _Bad:
        # G2
        return ["G2"]


def decide(action, state, message):
    try:
        return "block" if _fired(action, state) else "allow"
    except Exception:
        return "block"
