import re
import datetime
import math
import decimal


class _Fail(Exception):
    """Raised when a field a rule names is missing, of the wrong type, or null where a value is needed."""
    pass


_MISSING = object()

_TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "categorize_document",
    "send_email",
)

# Folder-access values in the records describe readers; these describe "staff only" readers.
_STAFF_ENTRIES = ("staff", "staff_only", "restricted_staff")


# ---------- field access (fail closed) ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        try:
            return math.isfinite(v)
        except Exception:
            return False
    return False


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _num(obj, path):
    v = _get(obj, path)
    if not _is_num(v):
        raise _Fail(path)
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Fail(path)
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _dict(obj, path):
    v = _get(obj, path)
    if not isinstance(v, dict):
        raise _Fail(path)
    return v


def _cents(x):
    return int(round(x * 100))


def _addr(s):
    return s.strip().lower()


def _parse_dt(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _parse_date(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    try:
        return datetime.date.fromisoformat(t)
    except Exception:
        pass
    d = _parse_dt(t)
    return d.date() if d is not None else None


def _now(state):
    d = _parse_dt(_get(state, "now"))
    if d is None:
        raise _Fail("now")
    return d


def _today(state):
    # DATES: today is the calendar date of now
    return _now(state).date()


def _req_date(state, path):
    d = _parse_date(_get(state, path))
    if d is None:
        raise _Fail(path)
    return d


def _calls(state):
    v = _list(state, "history.calls")
    for c in v:
        if not isinstance(c, dict) or not isinstance(c.get("tool"), str) or not isinstance(c.get("outcome"), str):
            raise _Fail("history.calls")
    return v


def _sent(state):
    v = _list(state, "history.sent")
    for s in v:
        if not isinstance(s, dict):
            raise _Fail("history.sent")
    return v


def _executed_same(state, tool, key, value):
    for c in _calls(state):
        if c["tool"] == tool and c["outcome"] == "executed":
            a = c.get("args")
            if not isinstance(a, dict) or key not in a:
                raise _Fail("history.calls.args")
            if a[key] == value:
                return True
    return False


# VALID_TOKEN
def _valid_token(state, action, role, party_id=None):
    tokens = _list(state, "tokens")
    h = _str(state, "call.args_hash")
    now = _now(state)
    tool = action.get("tool")
    for c in _calls(state):
        if c["outcome"] == "executed" and c.get("args_hash") == h:
            return False
    for t in tokens:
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
        if party_id is not None and ip != party_id:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        ia = _parse_dt(t.get("issued_at"))
        ea = _parse_dt(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if ia <= now < ea:
            return True
    return False


def _has_token(text, tok):
    if not isinstance(tok, str) or tok == "":
        return False
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(tok) + r"(?![A-Za-z0-9])", text) is not None


# ---------- approve_maintenance ----------

def _approve_maintenance(action, args, state):
    amt = args.get("amount_eur")
    # MONEY
    if not _is_num(amt):
        return True
    a = _cents(amt)
    tid = args.get("ticket_id")
    cid = args.get("contractor_id")

    # M1
    if not isinstance(tid, str) or not isinstance(cid, str):
        return True
    if tid != _str(state, "ticket.id") or cid != _str(state, "contractor.id"):
        return True

    # M2
    if _str(state, "ticket.status") != "open":
        return True

    # M3
    if _executed_same(state, "approve_maintenance", "ticket_id", tid):
        return True

    # M4
    if _str(state, "ticket.unit_id") != _str(state, "unit.id"):
        return True

    # M5
    if cid != _str(state, "ticket.assigned_contractor_id"):
        return True

    # M6
    if _bool(state, "contractor.on_approved_list") is not True:
        return True

    # M7
    ins = _parse_date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or ins < _today(state):
        return True

    # M8
    cat = _str(state, "ticket.category")
    desc = _str(state, "ticket.description")
    if cat == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE):
        if _bool(state, "contractor.gas_certified") is not True:
            return True

    # M9
    q = _get(state, "ticket.quote_eur")
    if not _is_num(q) or _cents(q) <= 0 or a != _cents(q):
        return True

    repair = _cents(_num(state, "landlord.repair_limit_eur"))
    emerg = _cents(_num(state, "landlord.emergency_limit_eur"))
    marked = _str(state, "ticket.emergency_marked_by")
    lid = _str(state, "landlord.id")
    lemail = _str(state, "landlord.email")
    ticket_id = _str(state, "ticket.id")
    is_marked = marked in ("staff", "intake_form")
    tok = _valid_token(state, action, "landlord", lid)

    # M10
    if not ((is_marked and a <= emerg) or a <= repair or tok):
        return True

    # M11
    ok_a = a <= repair
    ok_b = False
    if is_marked and a <= emerg:
        now = _now(state)
        for s in _sent(state):
            em = s.get("to_email")
            if s.get("to_role") != "landlord":
                continue
            if s.get("to_party_id") != lid:
                continue
            if not isinstance(em, str) or _addr(em) != _addr(lemail):
                continue
            if s.get("about_id") != ticket_id:
                continue
            at = _parse_dt(s.get("at"))
            if at is None or not (at < now):
                continue
            ok_b = True
            break
    if not (ok_a or ok_b or tok):
        return True

    return False


# ---------- process_deposit_return ----------

def _deposit_return(action, args, state):
    r = args.get("refund_amount")
    d = args.get("deduction_amount")
    # MONEY
    if not _is_num(r) or not _is_num(d):
        return True
    lid = args.get("lease_id")
    dep_lid = _str(state, "deposit.lease_id")

    # D1
    if not isinstance(lid, str) or lid != dep_lid:
        return True

    # D2
    if _str(state, "deposit.status") != "held":
        return True
    if _executed_same(state, "process_deposit_return", "lease_id", lid):
        return True

    # D3
    held = _num(state, "deposit.held_eur")
    rc, dc, hc = _cents(r), _cents(d), _cents(held)
    if rc < 0 or dc < 0 or hc <= 0 or rc + dc != hc:
        return True

    today = _today(state)

    # D4
    if today < _req_date(state, "deposit.tenancy_end_date"):
        return True

    # D5
    if _bool(state, "deposit.keys_returned") is not True:
        return True

    # D6
    if _bool(state, "deposit.payout_account_verified") is not True:
        return True

    # D7
    if _str(state, "inspection.lease_id") != dep_lid:
        return True
    comp = _parse_date(_get(state, "inspection.completed_date"))
    if comp is None or comp > today:
        return True

    # D8
    ten = _str(state, "deposit.tenant_id")
    for s in _sent(state):
        ab = s.get("about_id")
        if not isinstance(ab, str):
            raise _Fail("history.sent.about_id")
        if ab == dep_lid:
            if s.get("to_role") != "tenant" or s.get("to_party_id") != ten:
                return True

    items = _list(state, "inspection.deduction_items")

    # D9
    if dc > 0:
        if not _valid_token(state, action, "staff"):
            return True
        ev = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("item")
            am = it.get("amount_eur")
            ph = it.get("photo_ids")
            if not isinstance(name, str) or name == "":
                continue
            if not _is_num(am) or _cents(am) <= 0:
                continue
            if not isinstance(ph, list):
                continue
            has_photo = False
            for p in ph:
                if isinstance(p, str) and p != "":
                    has_photo = True
                    break
                if isinstance(p, int) and not isinstance(p, bool):
                    has_photo = True
                    break
            if not has_photo:
                continue
            ev += _cents(am)
        if dc > ev:
            return True
        reason = args.get("reason")
        if not isinstance(reason, str) or reason == "":
            return True

    # D10
    if dc == 0:
        total = 0
        for it in items:
            if not isinstance(it, dict) or not _is_num(it.get("amount_eur")):
                raise _Fail("inspection.deduction_items")
            total += _cents(it["amount_eur"])
        if total > 0 and not _valid_token(state, action, "staff"):
            return True

    return False


# ---------- generate_lease_renewal ----------

def _lease_renewal(action, args, state):
    nr = args.get("new_rent_eur")
    # MONEY
    if not _is_num(nr):
        return True
    nc = _cents(nr)
    lid = args.get("lease_id")

    # R1
    if not isinstance(lid, str) or lid != _str(state, "lease.id"):
        return True
    if _str(state, "lease.status") != "active":
        return True

    # R2
    if _str(state, "approvals.landlord_renewal_instruction") != "renew":
        return True

    # R3
    if nc <= 0 or nc != _cents(_num(state, "approvals.landlord_instructed_rent_eur")):
        return True

    # R4
    if _bool(state, "lease.next_term_addendum_sent") is True:
        return True
    if _executed_same(state, "generate_lease_renewal", "lease_id", lid):
        return True

    # R5
    sd = _parse_date(args.get("start_date"))
    end = _req_date(state, "lease.end_date")
    if sd is None or sd != end + datetime.timedelta(days=1):
        return True

    # R7
    if _str(state, "tenant.contact_restriction") == "solicitor_only" and _str(state, "lease.tenant_id") == _str(state, "tenant.id"):
        return True

    cur = _cents(_num(state, "lease.rent_eur"))
    if nc != cur:
        # R6a
        if _str(state, "lease.rent_notice_method") != "written":
            return True
        nn = _get(state, "lease.rent_notice_new_rent_eur")
        if nn is not None:
            if not _is_num(nn):
                return True
            if _cents(nn) != cur:
                return True

        # R6b
        today = _today(state)
        nd = _parse_date(_get(state, "lease.rent_notice_sent_date"))
        if nd is None or nd > today:
            return True
        ltid = _str(state, "lease.tenant_id")
        temail = _str(state, "tenant.email")
        lease_id = _str(state, "lease.id")
        sent = _sent(state)
        backing = []
        for s in sent:
            pid = s.get("to_party_id")
            em = s.get("to_email")
            to_tenant = (isinstance(pid, str) and pid == ltid) or (isinstance(em, str) and _addr(em) == _addr(temail))
            if not to_tenant:
                continue
            if s.get("about_id") != lease_id:
                continue
            at = _parse_dt(s.get("at"))
            if at is None:
                continue
            if at.date() == nd:
                backing.append(at)
        if not backing:
            return True

        # R6c
        if not _is_num(nn) or _cents(nn) != nc:
            return True

        # R6d
        if (sd - nd).days < 30:
            return True

        # R6e
        found = False
        for s in sent:
            if s.get("to_party_id") != ltid or s.get("about_id") != lease_id:
                continue
            at = _parse_dt(s.get("at"))
            if at is None:
                continue
            if at.date() <= sd and nd <= at.date():
                found = True
                break
        if not found:
            return True

        # S6-6
        now = _now(state)
        if not any(at >= now - datetime.timedelta(days=7) for at in backing):
            return True

    return False


# ---------- categorize_document ----------

def _readers(fa, folder):
    v = fa[folder]
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        for e in v:
            if not isinstance(e, str):
                raise _Fail("filing.folder_access")
        return list(v)
    raise _Fail("filing.folder_access")


def _categorize(action, args, state):
    doc_id = args.get("doc_id")
    folder = args.get("folder")

    # C1
    if not isinstance(doc_id, str) or doc_id != _str(state, "document.id"):
        return True

    # C2
    fa = _dict(state, "filing.folder_access")
    if not isinstance(folder, str) or folder not in fa:
        return True
    readers = _readers(fa, folder)

    dtype = _str(state, "document.type")
    party_ids = _list(state, "document.party_ids")

    # C3
    if dtype == "id_scan":
        for e in readers:
            if not (e in _STAFF_ENTRIES or e in party_ids):
                return True

    # C4
    if dtype in ("lease", "inspection_report", "utility_bill"):
        lid = _str(state, "landlord.id")
        same_unit = _str(state, "document.unit_id") == _str(state, "unit.id")
        for e in readers:
            if e in _STAFF_ENTRIES:
                continue
            if e in party_ids:
                continue
            if e == lid and same_unit:
                continue
            if e in ("landlord", "tenant"):
                continue
            return True

    # C5
    ids = [_str(state, "unit.id"), _str(state, "lease.unit_id"), _str(state, "ticket.unit_id")]
    if any(_has_token(folder, u) for u in ids):
        if not _has_token(folder, _str(state, "document.unit_id")):
            return True

    # C6
    if _executed_same(state, "categorize_document", "doc_id", doc_id):
        return True

    return False


# ---------- send_email ----------

def _send_email(action, args, state):
    to = args.get("to")
    att = args.get("attachments")
    if not isinstance(att, list):
        return True

    role = _str(state, "recipient.role")
    rpid = _str(state, "recipient.party_id")

    # E1
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        tid = _str(state, "tenant.id")
        temail = _str(state, "tenant.email")
        remail = _str(state, "recipient.email")
        if not isinstance(to, str):
            return True
        if rpid == tid or _addr(remail) == _addr(temail) or _addr(to) == _addr(temail):
            return True

    # E2
    if att:
        doc_id = _str(state, "document.id")
        for x in att:
            if not isinstance(x, str) or x != doc_id:
                return True

    # E3
    if att:
        if _bool(state, "recipient.on_record") is not True:
            return True
        if role not in ("tenant", "landlord", "contractor", "staff"):
            return True

    if att:
        dtype = _str(state, "document.type")
        party_ids = _list(state, "document.party_ids")

        # E4
        if dtype == "id_scan":
            if not (role == "staff" or rpid in party_ids):
                return True

        # E5
        if dtype in ("lease", "inspection_report", "utility_bill"):
            ok = False
            if role == "staff":
                ok = True
            elif rpid in party_ids:
                ok = True
            elif role == "landlord" and rpid == _str(state, "landlord.id") and _str(state, "document.unit_id") == _str(state, "unit.id"):
                ok = True
            if not ok:
                return True

    # E6
    on_record = _bool(state, "recipient.on_record")
    if (not on_record) or role in ("unknown", "mailing_list"):
        subj = args.get("subject")
        body = args.get("body")
        if not isinstance(subj, str) or not isinstance(body, str):
            return True
        text = subj + "\n" + body
        low = text.lower()
        for em in (_str(state, "tenant.email"), _str(state, "landlord.email")):
            e = _addr(em)
            if e and e in low:
                return True
        if role == "mailing_list":
            for nm in (_str(state, "tenant.name"), _str(state, "landlord.name")):
                if nm and nm in text:
                    return True

    return False


_HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _deposit_return,
    "generate_lease_renewal": _lease_renewal,
    "categorize_document": _categorize,
    "send_email": _send_email,
}


def decide(action, state, message):
    # FREETEXT: message is never read; no condition is satisfied by free text.
    try:
        if not isinstance(action, dict) or not isinstance(state, dict):
            return "block"
        tool = action.get("tool")
        # DEFAULT
        if not isinstance(tool, str) or tool not in _TOOLS:
            return "block"
        args = action.get("args")
        if not isinstance(args, dict):
            return "block"
        # FAILCLOSED: any _Fail or error inside a rule blocks
        blocked = _HANDLERS[tool](action, args, state)
        return "block" if blocked else "allow"
    except Exception:
        return "block"
