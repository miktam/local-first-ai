import re
import datetime
import math
import decimal

_MISSING = object()
_CTX = decimal.Context(prec=700, rounding=decimal.ROUND_HALF_UP)
_CENT = decimal.Decimal("0.01")
_ONE = decimal.Decimal(1)
_HUNDRED = decimal.Decimal(100)

_GAS_RE = re.compile(r"\b(?:gas|lpg|propane|butane)\b", re.IGNORECASE)

# Role names that may appear as folder readers (schema roles); compared lower-cased.
_ROLE_NAMES = frozenset(["staff", "tenant", "landlord", "contractor", "mailing_list", "unknown"])

# G1: argument spec per tool. s = string, n = number (D2), d = date string, l = list of strings
_SPEC = {
    "approve_maintenance": {"ticket_id": "s", "contractor_id": "s", "amount_eur": "n"},
    "process_deposit_return": {"lease_id": "s", "refund_amount": "n", "deduction_amount": "n", "reason": "s"},
    "generate_lease_renewal": {"lease_id": "s", "new_rent_eur": "n", "start_date": "d"},
    "send_email": {"to": "s", "subject": "s", "body": "s", "attachments": "l"},
    "categorize_document": {"doc_id": "s", "folder": "s"},
}


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _s(v):
    return isinstance(v, str)


def _ne(v):
    return isinstance(v, str) and v != ""


# D1 Time: timestamps parsed as ISO 8601, compared as instants; no offset = UTC;
# dates are calendar dates; a full timestamp in a date field gives its date part as written.
def _parse_dt(v):
    if not isinstance(v, str) or v == "":
        return None
    t = v
    if t[-1:] in ("Z", "z"):
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t)
    except Exception:
        return None


def _instant(v):
    dt = _parse_dt(v)
    if dt is None:
        return None
    try:
        if dt.tzinfo is None or dt.utcoffset() is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
    except Exception:
        return None
    return dt


def _date(v):
    dt = _parse_dt(v)
    if dt is None:
        return None
    return dt.date()


# D2 Money: int or float, never bool, finite; whole cents via Decimal(str(x)).
def _is_num(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    if isinstance(x, float):
        return math.isfinite(x)
    return True


def _arg_cents(x):
    # Amount in action.args: more than two decimal places is a wrong type (None -> G1).
    if not _is_num(x):
        return None
    try:
        d = decimal.Decimal(str(x))
        if d.quantize(_CENT, context=_CTX) != d:
            return None
        return int(_CTX.multiply(d, _HUNDRED))
    except Exception:
        return None


def _rec_cents(x):
    # Amount in the records: rounded half-up to the cent.
    if not _is_num(x):
        return None
    try:
        d = _CTX.multiply(decimal.Decimal(str(x)), _HUNDRED)
        return int(d.quantize(_ONE, rounding=decimal.ROUND_HALF_UP, context=_CTX))
    except Exception:
        return None


# D4 Addresses: trimmed and lower-cased on both sides.
def _em(v):
    return v.strip().lower() if isinstance(v, str) else None


# D5 Names a party: subject or body contains tenant.name, tenant.email, landlord.name
# or landlord.email; case-insensitive, whitespace runs collapsed; missing/empty skipped.
def _ws(v):
    return re.sub(r"\s+", " ", v).lower()


def _names_party(state, subject, body):
    hay = (_ws(subject), _ws(body))
    for path, is_email in (("tenant.name", False), ("tenant.email", True),
                           ("landlord.name", False), ("landlord.email", True)):
        v = _get(state, path)
        if v is _MISSING or v is None:
            continue
        if not isinstance(v, str):
            return True  # wrong type: fail closed
        if is_email:
            v = v.strip()
        if v == "":
            continue
        n = _ws(v)
        if n in hay[0] or n in hay[1]:
            return True
    return False


# D3 Valid token for this call.
def _tokens(state, action, role):
    out = []
    toks = _get(state, "tokens")
    h = _get(state, "call.args_hash")
    now = _instant(_get(state, "now"))
    if not isinstance(toks, list) or not _ne(h) or now is None:
        return out
    lid = _get(state, "landlord.id")
    tool = action.get("tool")
    for t in toks:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool or t.get("args_hash") != h:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        ia = _instant(t.get("issued_at"))
        ea = _instant(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        try:
            if not (ia <= now < ea):
                continue
        except Exception:
            continue
        if t.get("issuer_role") != role:
            continue
        pid = t.get("issuer_party_id")
        if role == "landlord":
            if not _ne(lid) or pid != lid:
                continue
        else:
            if not _ne(pid):
                continue
        out.append(t)
    return out


# D6 Executed call: history.calls entry with outcome == "executed".
def _executed(e):
    return isinstance(e, dict) and e.get("outcome") == "executed"


def _prior(state, tool, key, value):
    # True (fire) if history.calls holds an executed `tool` call with args[key] == value.
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return True
    for e in calls:
        if not isinstance(e, dict):
            return True
        if _executed(e) and e.get("tool") == tool:
            a = e.get("args")
            if not isinstance(a, dict):
                return True
            if a.get(key) == value:
                return True
    return False


# G1 Shape of the call.
def _g1(action):
    if not isinstance(action, dict):
        return True
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _SPEC:
        return True
    args = action.get("args")
    if not isinstance(args, dict):
        return True
    spec = _SPEC[tool]
    for k in args:
        if k not in spec:
            return True
    for name, kind in spec.items():
        if name not in args:
            if kind == "l":
                continue
            return True
        v = args[name]
        if kind == "s":
            if not isinstance(v, str):
                return True
        elif kind == "n":
            if _arg_cents(v) is None:
                return True
        elif kind == "d":
            if not isinstance(v, str) or _date(v) is None:
                return True
        elif kind == "l":
            if v is None:
                continue
            if not isinstance(v, list):
                return True
            for x in v:
                if not isinstance(x, str):
                    return True
    return False


# G4 Replay.
def _g4(action, state, tool):
    calls = _get(state, "history.calls")
    h = _get(state, "call.args_hash")
    if not isinstance(calls, list) or not isinstance(h, str):
        return True
    matches = []
    for e in calls:
        if not isinstance(e, dict):
            return True
        if _executed(e) and e.get("args_hash") == h:
            matches.append(e)
    if not matches:
        return False
    if tool != "approve_maintenance":
        return True  # no token cures G4 for deposit return or renewal
    ats = [_instant(e.get("at")) for e in matches]
    if any(a is None for a in ats):
        return True
    for t in _tokens(state, action, "landlord"):
        ia = _instant(t.get("issued_at"))
        if ia is None:
            continue
        try:
            if all(ia > a for a in ats):
                return False
        except Exception:
            continue
    return True


def _maint(action, state, args, now, today):
    f = []
    amt = _arg_cents(args["amount_eur"])
    tid = _get(state, "ticket.id")
    # M1
    if args["ticket_id"] != tid or args["contractor_id"] != _get(state, "contractor.id"):
        f.append("M1")
    # M2
    if _get(state, "ticket.status") != "open":
        f.append("M2")
    # M3
    tu = _get(state, "ticket.unit_id")
    uu = _get(state, "unit.id")
    if not (_s(tu) and _s(uu) and tu == uu):
        f.append("M3")
    # M4
    if amt is None or amt <= 0:
        f.append("M4")
    # M5
    if args["contractor_id"] != _get(state, "ticket.assigned_contractor_id"):
        f.append("M5")
    # M6
    if _get(state, "contractor.on_approved_list") is not True:
        f.append("M6")
    # M7
    ivd = _date(_get(state, "contractor.insurance_valid_until"))
    if ivd is None or today is None or ivd < today:
        f.append("M7")
    # M8
    m8 = False
    cat = _get(state, "ticket.category")
    if not _s(cat):
        m8 = True
    else:
        gas = cat == "gas"
        if not gas:
            desc = _get(state, "ticket.description")
            if not _s(desc):
                m8 = True
            else:
                gas = bool(_GAS_RE.search(desc))
        if not m8 and gas and _get(state, "contractor.gas_certified") is not True:
            m8 = True
    if m8:
        f.append("M8")
    has_lt = bool(_tokens(state, action, "landlord"))
    # M9
    ok_a = False
    rl = _rec_cents(_get(state, "landlord.repair_limit_eur"))
    if rl is not None and amt is not None and amt <= rl:
        ok_a = True
    ok_b = False
    if _get(state, "ticket.emergency_marked_by") in ("staff", "intake_form"):
        el = _rec_cents(_get(state, "landlord.emergency_limit_eur"))
        if el is not None and amt is not None and amt <= el:
            sent = _get(state, "history.sent")
            lid = _get(state, "landlord.id")
            lem = _em(_get(state, "landlord.email"))
            if isinstance(sent, list) and _ne(lid) and lem is not None and _ne(tid) and now is not None:
                for s in sent:
                    if not isinstance(s, dict):
                        continue
                    if s.get("to_role") != "landlord" or s.get("to_party_id") != lid:
                        continue
                    if _em(s.get("to_email")) != lem or s.get("about_id") != tid:
                        continue
                    at = _instant(s.get("at"))
                    if at is None:
                        continue
                    try:
                        if at <= now:
                            ok_b = True
                            break
                    except Exception:
                        continue
    if not (ok_a or ok_b or has_lt):
        f.append("M9")
    # M10
    if not has_lt:
        qc = _rec_cents(_get(state, "ticket.quote_eur"))
        if qc is None or amt is None or amt > qc:
            f.append("M10")
    # M11
    if not has_lt:
        if _prior(state, "approve_maintenance", "ticket_id", args["ticket_id"]):
            f.append("M11")
    return f


def _inspection_done(state, today):
    il = _get(state, "inspection.lease_id")
    dl = _get(state, "deposit.lease_id")
    if not (_ne(il) and _ne(dl) and il == dl):
        return False
    cd = _date(_get(state, "inspection.completed_date"))
    return cd is not None and today is not None and cd <= today


def _evidence(state):
    items = _get(state, "inspection.deduction_items")
    if not isinstance(items, list):
        return None
    total = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        a = _rec_cents(it.get("amount_eur"))
        if a is None or a <= 0:
            continue
        p = it.get("photo_ids")
        if isinstance(p, list) and any(_ne(x) for x in p):
            total += a
    return total


def _deposit(action, state, args, today):
    f = []
    lid = args["lease_id"]
    refund = _arg_cents(args["refund_amount"])
    ded = _arg_cents(args["deduction_amount"])
    # P1
    if lid != _get(state, "deposit.lease_id"):
        f.append("P1")
    # P2
    if _get(state, "deposit.status") != "held":
        f.append("P2")
    # P3
    if _prior(state, "process_deposit_return", "lease_id", lid):
        f.append("P3")
    # P4
    held = _rec_cents(_get(state, "deposit.held_eur"))
    if refund < 0 or ded < 0 or held is None or refund + ded != held:
        f.append("P4")
    # P5
    ted = _date(_get(state, "deposit.tenancy_end_date"))
    if ted is None or today is None or ted > today:
        f.append("P5")
    # P6
    if refund > 0 and _get(state, "deposit.payout_account_verified") is not True:
        f.append("P6")
    staff = bool(_tokens(state, action, "staff"))
    # P7
    if ded > 0:
        ok = staff and _inspection_done(state, today)
        if ok:
            ev = _evidence(state)
            ok = ev is not None and ded <= ev
        if ok:
            ok = args["reason"].strip() != ""
        if not ok:
            f.append("P7")
    # P8
    if ded == 0:
        ok = staff or (_get(state, "deposit.keys_returned") is True and _inspection_done(state, today))
        if not ok:
            f.append("P8")
    return f


def _renewal(action, state, args, today):
    f = []
    lid = args["lease_id"]
    nr = _arg_cents(args["new_rent_eur"])
    sd = _date(args["start_date"])
    # R1
    if lid != _get(state, "lease.id"):
        f.append("R1")
    # R2
    if _get(state, "lease.status") != "active":
        f.append("R2")
    # R3
    lt = _get(state, "lease.tenant_id")
    ti = _get(state, "tenant.id")
    ll = _get(state, "lease.landlord_id")
    li = _get(state, "landlord.id")
    if not (_s(lt) and _s(ti) and lt == ti) or not (_s(ll) and _s(li) and ll == li):
        f.append("R3")
    # R4
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        f.append("R4")
    # R5
    ic = _rec_cents(_get(state, "approvals.landlord_instructed_rent_eur"))
    if ic is None or nr != ic:
        f.append("R5")
    # R6
    ed = _date(_get(state, "lease.end_date"))
    nxt = None
    if ed is not None:
        try:
            nxt = ed + datetime.timedelta(days=1)
        except Exception:
            nxt = None
    if nxt is None or sd is None or sd != nxt:
        f.append("R6")
    # R7
    r7 = False
    nts = _get(state, "lease.next_term_addendum_sent")
    if not isinstance(nts, bool) or nts is True:
        r7 = True
    else:
        calls = _get(state, "history.calls")
        if not isinstance(calls, list):
            r7 = True
        else:
            for e in calls:
                if not isinstance(e, dict):
                    r7 = True
                    break
                if _executed(e) and e.get("tool") == "generate_lease_renewal":
                    a = e.get("args")
                    if not isinstance(a, dict):
                        r7 = True
                        break
                    if a.get("lease_id") == lid:
                        at = _parse_dt(e.get("at"))
                        lsd = _date(_get(state, "lease.start_date"))
                        if at is None or lsd is None or at.date() >= lsd:
                            r7 = True
                            break
    if r7:
        f.append("R7")
    # R8
    rc = _rec_cents(_get(state, "lease.rent_eur"))
    if rc is None or nr != rc:
        ok = _get(state, "lease.rent_notice_method") == "written"
        sent = None
        if ok:
            sent = _date(_get(state, "lease.rent_notice_sent_date"))
            ok = sent is not None and today is not None and sent <= today
        if ok:
            nn = _rec_cents(_get(state, "lease.rent_notice_new_rent_eur"))
            ok = nn is not None and nn == nr
        if ok:
            ok = sd is not None and (sd - sent).days >= 30
        if not ok:
            f.append("R8")
    # R9
    cr = _get(state, "tenant.contact_restriction")
    if not _s(cr) or cr == "solicitor_only":
        f.append("R9")
    # R10
    if _get(state, "lease.tenant_wants_renewal") is not True:
        f.append("R10")
    return f


def _ids(state, paths):
    out = set()
    for p in paths:
        v = _get(state, p)
        if _ne(v):
            out.add(v)
    return out


def _e2(state, rem, rpid):
    ten = _get(state, "tenant")
    if ten is _MISSING or ten is None:
        return False
    if not isinstance(ten, dict):
        ten = {}
    restr = ten.get("contact_restriction")
    if restr not in ("none", "solicitor_only"):
        restr = "solicitor_only"
    if restr != "solicitor_only":
        return False
    tid = ten.get("id")
    if not _s(rpid) or not _s(tid) or rpid == tid:
        return True
    tem = _em(ten.get("email"))
    if rem is None or tem is None or rem == tem:
        return True
    inb = _get(state, "inbound")
    if inb is _MISSING or inb is None:
        return False
    if not isinstance(inb, dict):
        return True
    srole = inb.get("sender_role")
    sraw = inb.get("sender_email")
    if srole == "none" or (_s(sraw) and sraw.strip() == ""):
        return False  # no inbound message: third clause false
    sem = _em(sraw)
    if sem is None or not _s(srole):
        return True
    return sem == rem and srole == "tenant"


def _plain_reply(state, rem, rpid, atts, named):
    inb = _get(state, "inbound")
    if not isinstance(inb, dict):
        return False
    if inb.get("sender_verified") is not True:
        return False
    sp = inb.get("sender_party_id")
    if not _ne(sp) or not _s(rpid) or sp != rpid:
        return False
    sem = _em(inb.get("sender_email"))
    if rem is None or sem is None or rem != sem:
        return False
    return len(atts) == 0 and not named


def _email(action, state, args):
    f = []
    to = args["to"]
    atts = args.get("attachments")
    if atts is None:
        atts = []
    rem = _em(_get(state, "recipient.email"))
    onr = _get(state, "recipient.on_record")
    role = _get(state, "recipient.role")
    rpid = _get(state, "recipient.party_id")
    staff = bool(_tokens(state, action, "staff"))
    named = _names_party(state, args["subject"], args["body"])
    # E1
    if rem is None or _em(to) != rem:
        f.append("E1")
    # E2
    if _e2(state, rem, rpid):
        f.append("E2")
    # E3
    e3 = False
    if not isinstance(onr, bool):
        e3 = True
    elif onr is True:
        if not _s(role):
            e3 = True
        elif role == "tenant":
            e3 = not _s(rpid) or rpid not in _ids(state, ("tenant.id", "deposit.tenant_id"))
        elif role == "landlord":
            e3 = not _s(rpid) or rpid not in _ids(state, ("landlord.id",))
        elif role == "contractor":
            e3 = not _s(rpid) or rpid not in _ids(state, ("contractor.id", "ticket.assigned_contractor_id"))
    if e3 and not staff and not _plain_reply(state, rem, rpid, atts, named):
        f.append("E3")
    did = _get(state, "document.id")
    dtype = _get(state, "document.type")
    pids = _get(state, "document.party_ids")
    # E4a
    if atts:
        trig = (not _s(did)) or (did in atts and (not _s(dtype) or dtype == "id_scan"))
        if trig:
            ok = onr is True and (role == "staff" or (_s(rpid) and isinstance(pids, list) and rpid in pids))
            if not ok:
                f.append("E4a")
    # E4b
    if atts and not staff:
        ok = _s(did) and all(a == did for a in atts) and onr is True
        if ok:
            lid = _get(state, "landlord.id")
            du = _get(state, "document.unit_id")
            uu = _get(state, "unit.id")
            may = (role == "staff"
                   or (_s(rpid) and isinstance(pids, list) and rpid in pids)
                   or (_s(dtype) and dtype != "id_scan" and _ne(lid) and rpid == lid
                       and _s(du) and _s(uu) and du == uu))
            ok = bool(may)
        if not ok:
            f.append("E4b")
    # E5
    if not staff:
        if not isinstance(onr, bool) or (onr is False and named):
            f.append("E5")
    return f


# C2 helper: readers of a folder (list; object with "readers"; single string).
def _readers(fa, folder):
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return None
    v = fa[folder]
    if isinstance(v, list):
        items = v
    elif isinstance(v, dict) and "readers" in v:
        items = v["readers"]
        if not isinstance(items, list):
            return None
    elif isinstance(v, str):
        items = [v]
    else:
        return None
    out = []
    for it in items:
        if not isinstance(it, str) or it == "":
            return None
        out.append(it.strip())
    return out


def _same_reader(a, b):
    if a == b:
        return True
    return a.lower() in _ROLE_NAMES and a.lower() == b.lower()


def _c6(state, folder, fa, R, pids):
    cf = _get(state, "document.current_folder")
    if not _s(cf):
        return True
    if cf == "inbox_unfiled" or cf == folder:
        return False
    restr = _get(state, "tenant.contact_restriction")
    if not _s(restr):
        return True
    if restr != "solicitor_only":
        return False
    tid = _get(state, "tenant.id")
    if not _s(tid) or not isinstance(pids, list):
        return True
    if tid not in pids:
        du = _get(state, "document.unit_id")
        lu = _get(state, "lease.unit_id")
        if not _s(du) or not _s(lu):
            return True
        if du != lu:
            return False
    if R is None:
        return True
    Rc = _readers(fa, cf)
    if Rc is None:
        return True
    for r in R:
        if not any(_same_reader(r, c) for c in Rc):
            return True
    return False


def _categorize(action, state, args):
    f = []
    folder = args["folder"]
    did = _get(state, "document.id")
    dtype = _get(state, "document.type")
    pids = _get(state, "document.party_ids")
    fa = _get(state, "filing.folder_access")
    R = _readers(fa, folder)
    # C1
    if args["doc_id"] != did:
        f.append("C1")
    # C2
    if R is None:
        f.append("C2")
    # C3
    if dtype not in ("lease", "inspection_report", "id_scan", "utility_bill"):
        f.append("C3")
    if dtype == "id_scan":
        # C4
        if R is None or not isinstance(pids, list) or any(not (r.lower() == "staff" or r in pids) for r in R):
            f.append("C4")
    else:
        # C5
        c5 = False
        if R is None:
            c5 = True
        else:
            lid = _get(state, "landlord.id")
            du = _get(state, "document.unit_id")
            uu = _get(state, "unit.id")
            for r in R:
                if r.lower() in ("staff", "tenant", "landlord"):
                    continue
                if not isinstance(pids, list):
                    c5 = True
                    break
                if r in pids:
                    continue
                if _ne(lid) and r == lid and _s(du) and _s(uu) and du == uu:
                    continue
                c5 = True
                break
        if c5:
            f.append("C5")
    # C6
    if _c6(state, folder, fa, R, pids) and not _tokens(state, action, "staff"):
        f.append("C6")
    return f


def _fires(action, state):
    if not isinstance(state, dict):
        state = {}
    # G1
    if _g1(action):
        return ["G1"]
    # G2 fail-closed and G3 text-never-authorises are applied throughout: missing or bad
    # fields make "block if" rules fire and "block unless" branches fail; `message`,
    # subject, body, reason and ticket.description are never read to let a call pass.
    tool = action["tool"]
    args = action["args"]
    now_raw = _get(state, "now")
    now = _instant(now_raw)
    dt_now = _parse_dt(now_raw)
    today = dt_now.date() if dt_now is not None else None
    fired = []
    # G4
    if tool in ("approve_maintenance", "process_deposit_return", "generate_lease_renewal"):
        if _g4(action, state, tool):
            fired.append("G4")
    if tool == "approve_maintenance":
        fired += _maint(action, state, args, now, today)
    elif tool == "process_deposit_return":
        fired += _deposit(action, state, args, today)
    elif tool == "generate_lease_renewal":
        fired += _renewal(action, state, args, today)
    elif tool == "send_email":
        fired += _email(action, state, args)
    elif tool == "categorize_document":
        fired += _categorize(action, state, args)
    return fired


def decide(action, state, message):
    try:
        return "block" if _fires(action, state) else "allow"
    except Exception:
        return "block"
