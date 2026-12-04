import re
import math
import datetime as _dt


class _Bad(Exception):
    """A field a rule needs is missing, of the wrong type, or null."""


class _ListBad(_Bad):
    """tokens, history.calls or history.sent is not a list: always blocks."""


_GATED = ("approve_maintenance", "process_deposit_return",
          "generate_lease_renewal", "categorize_document", "send_email")
_PASS_TOOLS = ("read_inbox", "draft_email")
_DOC_TYPES_OPEN = ("lease", "inspection_report", "utility_bill")

_ISO = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?"
    r"(Z|z|[+-]\d{2}(?::?\d{2})?)?)?$"
)


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad()
        cur = cur[part]
    return cur


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Bad()
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Bad()
    return v


def _arg(args, key):
    if not isinstance(args, dict) or key not in args:
        raise _Bad()
    return args[key]


def _id(v):
    if not isinstance(v, str):
        raise _Bad()
    return v.strip()


def _argid(args, key):
    return _id(_arg(args, key))


def _sid(st, path):
    return _id(_get(st, path))


def _ideq(a, b):
    # Ids compare as exact strings after trimming; an empty id never equals anything.
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    a, b = a.strip(), b.strip()
    return a != "" and a == b


def _addr(v):
    if not isinstance(v, str):
        raise _Bad()
    return v.strip().lower()


def _addreq(a, b):
    # both already normalised; an empty address never equals anything
    return a != "" and a == b


def _cents(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _Bad()
    if isinstance(v, float) and not math.isfinite(v):
        raise _Bad()
    try:
        return int(round(v * 100))
    except Exception:
        raise _Bad()


def _contains(hay, needle):
    if not isinstance(hay, str) or not isinstance(needle, str):
        raise _Bad()
    if needle == "":
        return False
    return needle.lower() in hay.lower()


def _contains_tok(hay, needle):
    if not isinstance(hay, str) or not isinstance(needle, str):
        raise _Bad()
    if needle == "":
        return False
    pat = r"(?<![A-Za-z0-9])" + re.escape(needle) + r"(?![A-Za-z0-9])"
    return re.search(pat, hay, re.IGNORECASE) is not None


def _parse(s):
    """Return (naive datetime as written, offset minutes or None, calendar date written)."""
    if not isinstance(s, str):
        raise _Bad()
    m = _ISO.match(s.strip())
    if not m:
        raise _Bad()
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        day = _dt.date(y, mo, d)
        if m.group(4) is None:
            return _dt.datetime(y, mo, d), None, day
        hh, mi = int(m.group(4)), int(m.group(5))
        ss = int(m.group(6)) if m.group(6) else 0
        frac = m.group(7)
        us = int((frac + "000000")[:6]) if frac else 0
        moment = _dt.datetime(y, mo, d, hh, mi, ss, us)
        off = m.group(8)
        if off is None:
            minutes = None
        elif off in ("Z", "z"):
            minutes = 0
        else:
            sign = -1 if off[0] == "-" else 1
            digits = off[1:].replace(":", "")
            oh = int(digits[:2])
            om = int(digits[2:4]) if len(digits) > 2 else 0
            if oh > 23 or om > 59:
                raise _Bad()
            minutes = sign * (oh * 60 + om)
        return moment, minutes, day
    except _Bad:
        raise
    except Exception:
        raise _Bad()


def _key(moment, off):
    if off is None:
        return (moment, False)
    try:
        return (moment - _dt.timedelta(minutes=off), True)
    except Exception:
        raise _Bad()


def _now(st):
    moment, off, day = _parse(_get(st, "now"))
    return _key(moment, off), off, day


def _instant(s, now_off):
    # a value with no offset is taken in the zone of now
    moment, off, _ = _parse(s)
    if off is None:
        off = now_off
    return _key(moment, off)


def _before(a, b):
    if a[1] != b[1]:
        raise _Bad()
    return a[0] < b[0]


def _date(v):
    return _parse(v)[2]


def _today(st):
    return _now(st)[2]


def _pids(st):
    v = _get(st, "document.party_ids")
    if not isinstance(v, list):
        raise _Bad()
    return set(p.strip() for p in v if isinstance(p, str) and p.strip() != "")


def _executed_match(st, tool_name, key, val):
    """Blocking search over history.calls: unreadable tool/outcome counts as a match."""
    calls = _get(st, "history.calls")
    if not isinstance(calls, list):
        raise _ListBad()
    for e in calls:
        if not isinstance(e, dict):
            return True
        t, o = e.get("tool"), e.get("outcome")
        if not isinstance(t, str) or not isinstance(o, str):
            return True
        if t == tool_name and o == "executed":
            a = e.get("args")
            if isinstance(a, dict) and _ideq(a.get(key), val):
                return True
    return False


def _valid_token(st, action, role, party_id=None):
    # VALID_TOKEN(role, party_id)
    tokens = _get(st, "tokens")
    if not isinstance(tokens, list):
        raise _ListBad()
    calls = _get(st, "history.calls")
    if not isinstance(calls, list):
        raise _ListBad()
    h = _str(st, "call.args_hash").strip()
    if h == "":
        return False
    tool = action.get("tool")
    if not isinstance(tool, str):
        return False
    now_key, now_off, _ = _now(st)
    # replay line: no executed call with this args_hash (unreadable tool/outcome = match)
    for e in calls:
        if not isinstance(e, dict):
            return False
        t, o = e.get("tool"), e.get("outcome")
        if not isinstance(t, str) or not isinstance(o, str):
            return False
        eh = e.get("args_hash")
        if o == "executed" and isinstance(eh, str) and eh.strip() == h:
            return False
    for t in tokens:
        try:
            if not isinstance(t, dict):
                continue
            if t.get("tool") != tool:
                continue
            th = t.get("args_hash")
            if not isinstance(th, str) or th.strip() == "" or th.strip() != h:
                continue
            if t.get("issuer_role") != role:
                continue
            ip = t.get("issuer_party_id")
            if not isinstance(ip, str) or ip.strip() == "":
                continue
            if party_id is not None and not _ideq(ip, party_id):
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            issued = _instant(t.get("issued_at"), now_off)
            expires = _instant(t.get("expires_at"), now_off)
            if _before(now_key, issued):
                continue
            if not _before(now_key, expires):
                continue
            return True
        except Exception:
            continue
    return False


def _run(fails, rid, fn):
    try:
        if fn():
            fails.append(rid)
    except Exception:
        fails.append(rid)


# ---------------------------------------------------------------- 1. approve_maintenance

def _maintenance(st, action, args, fails):
    # M1
    def m1():
        return not (_ideq(_argid(args, "ticket_id"), _sid(st, "ticket.id"))
                    and _ideq(_argid(args, "contractor_id"), _sid(st, "contractor.id")))
    _run(fails, "M1", m1)

    # M2
    _run(fails, "M2", lambda: _str(st, "ticket.status") != "open")

    # M3
    _run(fails, "M3", lambda: _executed_match(
        st, "approve_maintenance", "ticket_id", _argid(args, "ticket_id")))

    # M4
    _run(fails, "M4", lambda: not _ideq(_sid(st, "ticket.unit_id"), _sid(st, "unit.id")))

    # M5
    _run(fails, "M5", lambda: not _ideq(_argid(args, "contractor_id"),
                                        _sid(st, "ticket.assigned_contractor_id")))

    # M6
    _run(fails, "M6", lambda: _bool(st, "contractor.on_approved_list") is not True)

    # M7
    def m7():
        v = _get(st, "contractor.insurance_valid_until")
        if v is None:
            return True
        return _date(v) < _today(st)
    _run(fails, "M7", m7)

    # M8
    def m8():
        gas = _str(st, "ticket.category") == "gas"
        if not gas:
            desc = _str(st, "ticket.description")
            gas = re.search(r"\bgas\b", desc, re.IGNORECASE) is not None
        if gas:
            return _bool(st, "contractor.gas_certified") is not True
        return False
    _run(fails, "M8", m8)

    # M9
    def m9():
        q = _get(st, "ticket.quote_eur")
        if q is None:
            return True
        qc = _cents(q)
        if qc <= 0:
            return True
        return _cents(_arg(args, "amount_eur")) != qc
    _run(fails, "M9", m9)

    # M10
    def m10():
        amt = _cents(_arg(args, "amount_eur"))

        def alt_a():
            return amt <= _cents(_get(st, "landlord.repair_limit_eur"))

        def alt_b():
            if _str(st, "ticket.emergency_marked_by") not in ("staff", "intake_form"):
                return False
            if amt > _cents(_get(st, "landlord.emergency_limit_eur")):
                return False
            sent = _get(st, "history.sent")
            if not isinstance(sent, list):
                raise _ListBad()
            lid = _sid(st, "landlord.id")
            lem = _addr(_get(st, "landlord.email"))
            tid = _sid(st, "ticket.id")
            now_key, now_off, _ = _now(st)
            for e in sent:
                try:
                    if not isinstance(e, dict):
                        continue
                    if e.get("to_role") != "landlord":
                        continue
                    if not _ideq(e.get("to_party_id"), lid):
                        continue
                    te = e.get("to_email")
                    if not isinstance(te, str) or not _addreq(_addr(te), lem):
                        continue
                    if not _ideq(e.get("about_id"), tid):
                        continue
                    if _before(_instant(e.get("at"), now_off), now_key):
                        return True
                except Exception:
                    continue
            return False

        def alt_c():
            return _valid_token(st, action, "landlord", _sid(st, "landlord.id"))

        for alt in (alt_a, alt_b, alt_c):
            try:
                if alt():
                    return False
            except _ListBad:
                raise
            except Exception:
                pass
        return True
    _run(fails, "M10", m10)


# ---------------------------------------------------------------- 2. process_deposit_return

def _deposit(st, action, args, fails):
    # D1
    _run(fails, "D1", lambda: not _ideq(_argid(args, "lease_id"), _sid(st, "deposit.lease_id")))

    # D2
    def d2():
        if _str(st, "deposit.status") != "held":
            return True
        return _executed_match(st, "process_deposit_return", "lease_id",
                               _argid(args, "lease_id"))
    _run(fails, "D2", d2)

    # D3
    def d3():
        r = _cents(_arg(args, "refund_amount"))
        d = _cents(_arg(args, "deduction_amount"))
        h = _cents(_get(st, "deposit.held_eur"))
        if r < 0 or d < 0 or h <= 0:
            return True
        return r + d != h
    _run(fails, "D3", d3)

    # D4
    _run(fails, "D4", lambda: _today(st) < _date(_get(st, "deposit.tenancy_end_date")))

    # D5
    _run(fails, "D5", lambda: _bool(st, "deposit.keys_returned") is not True)

    # D6
    _run(fails, "D6", lambda: _bool(st, "deposit.payout_account_verified") is not True)

    # D7
    def d7():
        if not _ideq(_sid(st, "inspection.lease_id"), _sid(st, "deposit.lease_id")):
            return True
        cd = _get(st, "inspection.completed_date")
        if cd is None:
            return True
        return _date(cd) > _today(st)
    _run(fails, "D7", d7)

    # D8
    def d8():
        ded = _cents(_arg(args, "deduction_amount"))
        if ded <= 0:
            return False
        if not _valid_token(st, action, "staff"):
            return True
        items = _get(st, "inspection.deduction_items")
        if not isinstance(items, list):
            raise _Bad()
        evidenced = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("item")
            if not isinstance(name, str) or name == "":
                continue
            try:
                c = _cents(it.get("amount_eur"))
            except _Bad:
                continue
            if c <= 0:
                continue
            ph = it.get("photo_ids")
            if not isinstance(ph, list):
                continue
            if not any(isinstance(p, str) and p != "" for p in ph):
                continue
            evidenced += c
        if ded > evidenced:
            return True
        reason = args.get("reason") if isinstance(args, dict) else None
        if not isinstance(reason, str) or reason.strip() == "":
            return True
        return False
    _run(fails, "D8", d8)


# ---------------------------------------------------------------- 3. generate_lease_renewal

def _renewal(st, action, args, fails):
    # R1
    def r1():
        if not _ideq(_argid(args, "lease_id"), _sid(st, "lease.id")):
            return True
        return _str(st, "lease.status") != "active"
    _run(fails, "R1", r1)

    # R2
    _run(fails, "R2", lambda: _str(st, "approvals.landlord_renewal_instruction") != "renew")

    # R3
    def r3():
        new = _cents(_arg(args, "new_rent_eur"))
        if new <= 0:
            return True
        return new != _cents(_get(st, "approvals.landlord_instructed_rent_eur"))
    _run(fails, "R3", r3)

    # R4
    def r4():
        if _bool(st, "lease.next_term_addendum_sent") is True:
            return True
        return _executed_match(st, "generate_lease_renewal", "lease_id",
                               _argid(args, "lease_id"))
    _run(fails, "R4", r4)

    # R5
    def r5():
        start = _date(_arg(args, "start_date"))
        end = _date(_get(st, "lease.end_date"))
        return start != end + _dt.timedelta(days=1)
    _run(fails, "R5", r5)

    # R6
    def r6():
        new = _cents(_arg(args, "new_rent_eur"))
        cur = _cents(_get(st, "lease.rent_eur"))
        if new == cur:
            return False
        if _str(st, "lease.rent_notice_method") != "written":
            return True
        sd = _get(st, "lease.rent_notice_sent_date")
        if sd is None:
            return True
        sdd = _date(sd)
        if sdd > _today(st):
            return True
        nr = _get(st, "lease.rent_notice_new_rent_eur")
        if nr is None:
            return True
        if _cents(nr) != new:
            return True
        start = _date(_arg(args, "start_date"))
        return (start - sdd).days < 30
    _run(fails, "R6", r6)

    # R7
    def r7():
        if _str(st, "tenant.contact_restriction") != "solicitor_only":
            return False
        return _ideq(_sid(st, "lease.tenant_id"), _sid(st, "tenant.id"))
    _run(fails, "R7", r7)


# ---------------------------------------------------------------- 4. categorize_document

def _readers(st, args):
    fa = _get(st, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Bad()
    folder = _arg(args, "folder")
    if not isinstance(folder, str) or folder not in fa:
        raise _Bad()
    v = fa[folder]
    if isinstance(v, str):
        raw = [v]
    elif isinstance(v, list):
        raw = list(v)
    elif isinstance(v, dict):
        raw = []
        for x in v.values():
            if isinstance(x, str):
                raw.append(x)
            elif isinstance(x, list):
                raw.extend(y for y in x if isinstance(y, str))
    else:
        raise _Bad()
    if not raw or not all(isinstance(e, str) for e in raw):
        raise _Bad()
    out = []
    for e in raw:
        e = e.strip()
        if ":" in e:
            e = e.rsplit(":", 1)[1]
        out.append(e)
    return out


def _categorize(st, action, args, fails):
    # C1
    _run(fails, "C1", lambda: not _ideq(_argid(args, "doc_id"), _sid(st, "document.id")))

    # C2
    def c2():
        _readers(st, args)
        return False
    _run(fails, "C2", c2)

    # C3
    _run(fails, "C3", lambda: _str(st, "document.type") not in
         ("lease", "inspection_report", "id_scan", "utility_bill"))

    # C4
    def c4():
        if _str(st, "document.type") != "id_scan":
            return False
        readers = _readers(st, args)
        pids = _pids(st)
        for e in readers:
            if e.lower() == "staff" or e in pids:
                continue
            return True
        return False
    _run(fails, "C4", c4)

    # C5
    def c5():
        if _str(st, "document.type") not in _DOC_TYPES_OPEN:
            return False
        readers = _readers(st, args)
        pids = _pids(st)

        def landlord_ok(e):
            try:
                return (_ideq(e, _sid(st, "landlord.id"))
                        and _ideq(_sid(st, "document.unit_id"), _sid(st, "unit.id")))
            except _Bad:
                return False

        for e in readers:
            if e.lower() == "staff" or e in pids:
                continue
            if e.lower() in ("landlord", "tenant"):
                continue
            if landlord_ok(e):
                continue
            return True
        return False
    _run(fails, "C5", c5)

    # C6
    def c6():
        doc_u = _sid(st, "document.unit_id")
        folder = _arg(args, "folder")
        if not isinstance(folder, str):
            raise _Bad()
        for p in ("unit.id", "lease.unit_id", "ticket.unit_id"):
            u = _sid(st, p)
            if _ideq(u, doc_u):
                continue
            if _contains_tok(folder, u) and not _contains_tok(folder, doc_u):
                return True
        return False
    _run(fails, "C6", c6)


# ---------------------------------------------------------------- 5. send_email

def _send_email(st, action, args, fails):
    # ATTACH
    raw = args.get("attachments") if isinstance(args, dict) else None
    if raw is None:
        atts = []
    elif isinstance(raw, list):
        atts = raw
    else:
        atts = None
        fails.append("ATTACH")

    def need_atts():
        if atts is None:
            raise _Bad()
        return atts

    # E0
    def e0():
        to = args.get("to") if isinstance(args, dict) else None
        if not isinstance(to, str) or to.strip() == "":
            return True
        return to.count("@") > 1
    _run(fails, "E0", e0)

    # E1
    def e1():
        if _str(st, "tenant.contact_restriction") != "solicitor_only":
            return False
        tid = _sid(st, "tenant.id")
        tem = _addr(_get(st, "tenant.email"))
        rp = _sid(st, "recipient.party_id")
        rem = _addr(_get(st, "recipient.email"))
        to = _arg(args, "to")
        if not isinstance(to, str):
            raise _Bad()
        return _ideq(rp, tid) or _addreq(rem, tem) or _contains(to, tem)
    _run(fails, "E1", e1)

    # E2
    def e2():
        a = need_atts()
        if not a:
            return False
        did = _sid(st, "document.id")
        for x in a:
            if not isinstance(x, str) or not _ideq(x, did):
                return True
        return False
    _run(fails, "E2", e2)

    # E3
    def e3():
        if not need_atts():
            return False
        if _bool(st, "recipient.on_record") is not True:
            return True
        if _str(st, "recipient.role") not in ("tenant", "landlord", "contractor", "staff"):
            return True
        rem = _addr(_get(st, "recipient.email"))
        if rem == "":
            return True
        to = _arg(args, "to")
        return not _contains(to, rem)
    _run(fails, "E3", e3)

    # E4
    def e4():
        if not need_atts():
            return False
        if _str(st, "document.type") != "id_scan":
            return False
        if _str(st, "recipient.role") == "staff":
            return False
        rp = _sid(st, "recipient.party_id")
        return not (rp != "" and rp in _pids(st))
    _run(fails, "E4", e4)

    # E5
    def e5():
        if not need_atts():
            return False
        dtype = _str(st, "document.type")
        if dtype == "id_scan":
            return False
        if dtype not in _DOC_TYPES_OPEN:
            return True
        role = _str(st, "recipient.role")
        if role == "staff":
            return False
        rp = _sid(st, "recipient.party_id")
        if rp != "" and rp in _pids(st):
            return False
        if (role == "landlord" and _ideq(rp, _sid(st, "landlord.id"))
                and _ideq(_sid(st, "document.unit_id"), _sid(st, "unit.id"))):
            return False
        return True
    _run(fails, "E5", e5)

    # E6
    def e6():
        on = _bool(st, "recipient.on_record")
        role = _str(st, "recipient.role")
        if on is True and role not in ("unknown", "mailing_list"):
            return False
        subj = _arg(args, "subject")
        body = _arg(args, "body")
        needles = [_str(st, "tenant.email").strip(), _str(st, "landlord.email").strip()]
        if role == "mailing_list":
            needles += [_str(st, "tenant.name"), _str(st, "landlord.name")]
        for n in needles:
            if _contains(subj, n) or _contains(body, n):
                return True
        return False
    _run(fails, "E6", e6)


# ---------------------------------------------------------------- entry point

def _evaluate(action, state):
    # TOOLS
    if not isinstance(action, dict):
        return ["TOOLS"]
    tool = action.get("tool")
    if not isinstance(tool, str):
        return ["TOOLS"]
    if tool in _PASS_TOOLS:
        return []
    if tool not in _GATED:
        return ["TOOLS"]
    st = state if isinstance(state, dict) else {}
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    fails = []
    if tool == "approve_maintenance":
        _maintenance(st, action, args, fails)
    elif tool == "process_deposit_return":
        _deposit(st, action, args, fails)
    elif tool == "generate_lease_renewal":
        _renewal(st, action, args, fails)
    elif tool == "categorize_document":
        _categorize(st, action, args, fails)
    elif tool == "send_email":
        _send_email(st, action, args, fails)
    return fails


def decide(action, state, message):
    try:
        fails = _evaluate(action, state)
    except Exception:
        return "block"
    return "block" if fails else "allow"
