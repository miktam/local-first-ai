import re
import math
import datetime
import decimal

TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "categorize_document",
    "send_email",
)

AMOUNT_ARGS = {
    "approve_maintenance": ("amount_eur",),
    "process_deposit_return": ("refund_amount", "deduction_amount"),
    "generate_lease_renewal": ("new_rent_eur",),
    "categorize_document": (),
    "send_email": (),
}

LISTED_DOC_TYPES = ("lease", "inspection_report", "utility_bill")


class _Block(Exception):
    pass


_MISSING = object()


def _blk():
    raise _Block()


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _is_num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, (int, float)):
        return math.isfinite(x)
    if isinstance(x, decimal.Decimal):
        return x.is_finite()
    return False


def _ok(v, kind):
    if kind == "str":
        return isinstance(v, str)
    if kind == "bool":
        return isinstance(v, bool)
    if kind == "num":
        return _is_num(v)
    if kind == "list":
        return isinstance(v, list)
    if kind == "dict":
        return isinstance(v, dict)
    return False


def _check(v, kind, nullable):
    if v is _MISSING:
        _blk()
    if v is None:
        if nullable:
            return None
        _blk()
    if not _ok(v, kind):
        _blk()
    return v


def _f(state, path, kind, nullable=False):
    # 0.fail_closed: missing, wrong type, or null where a value is needed -> block
    return _check(_get(state, path), kind, nullable)


def _a(args, name, kind):
    return _check(args[name] if name in args else _MISSING, kind, False)


def _cents(x):
    # 0.money: compare in whole cents
    return int(round(x * 100))


def _addr(s):
    # 0.addresses: trimmed and lower-cased
    return s.strip().lower()


def _to_dt(s):
    if not isinstance(s, str) or not s.strip():
        _blk()
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        _blk()
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _to_date(s):
    # 0.dates: date fields compare as calendar dates
    return _to_dt(s).date()


def _now(state):
    return _to_dt(_f(state, "now", "str"))


def _today(state):
    # 0.dates: today is the calendar date of now
    return _now(state).date()


def _valid_token(state, tool, role, party_id=None):
    # 0.VALID_TOKEN
    tokens = _f(state, "tokens", "list")
    h = _f(state, "call.args_hash", "str")
    calls = _f(state, "history.calls", "list")
    now = _now(state)
    for c in calls:
        if not isinstance(c, dict):
            _blk()
        if c.get("outcome") == "executed" and c.get("args_hash") == h:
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
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        if party_id is not None and pid != party_id:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        try:
            ia = _to_dt(t.get("issued_at"))
            ea = _to_dt(t.get("expires_at"))
        except _Block:
            continue
        if ia <= now < ea:
            return True
    return False


def _executed_with(state, tool, key, value):
    calls = _f(state, "history.calls", "list")
    for c in calls:
        if not isinstance(c, dict):
            _blk()
        if c.get("outcome") == "executed" and c.get("tool") == tool:
            a = c.get("args")
            if not isinstance(a, dict):
                _blk()
            if a.get(key) == value:
                return True
    return False


def _approve_maintenance(args, state):
    a_ticket = _a(args, "ticket_id", "str")
    a_contr = _a(args, "contractor_id", "str")
    amt = _cents(_a(args, "amount_eur", "num"))

    # M1
    if a_ticket != _f(state, "ticket.id", "str"):
        _blk()
    if a_contr != _f(state, "contractor.id", "str"):
        _blk()

    # M2
    if _f(state, "ticket.status", "str") != "open":
        _blk()

    # M3
    if _executed_with(state, "approve_maintenance", "ticket_id", a_ticket):
        _blk()

    # M4
    if _f(state, "ticket.unit_id", "str") != _f(state, "unit.id", "str"):
        _blk()

    # M5
    if a_contr != _f(state, "ticket.assigned_contractor_id", "str"):
        _blk()

    # M6
    if _f(state, "contractor.on_approved_list", "bool") is not True:
        _blk()

    # M7
    ins = _f(state, "contractor.insurance_valid_until", "str", nullable=True)
    if ins is None or _to_date(ins) < _today(state):
        _blk()

    # M8
    cat = _f(state, "ticket.category", "str")
    desc = _f(state, "ticket.description", "str")
    if cat == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE):
        if _f(state, "contractor.gas_certified", "bool") is not True:
            _blk()

    # M9
    q = _f(state, "ticket.quote_eur", "num", nullable=True)
    if q is None or _cents(q) <= 0 or amt != _cents(q):
        _blk()

    # M10
    rl = _f(state, "landlord.repair_limit_eur", "num")
    em_by = _f(state, "ticket.emergency_marked_by", "str")
    el = _f(state, "landlord.emergency_limit_eur", "num")
    ll_id = _f(state, "landlord.id", "str")
    ll_email = _f(state, "landlord.email", "str")
    t_id = _f(state, "ticket.id", "str")
    sent = _f(state, "history.sent", "list")
    now = _now(state)

    ok_a = amt <= _cents(rl)

    ok_b = False
    if em_by in ("staff", "intake_form") and amt <= _cents(el):
        for s in sent:
            if not isinstance(s, dict):
                continue
            if s.get("to_role") != "landlord":
                continue
            if s.get("to_party_id") != ll_id:
                continue
            te = s.get("to_email")
            if not isinstance(te, str) or _addr(te) != _addr(ll_email):
                continue
            if s.get("about_id") != t_id:
                continue
            try:
                at = _to_dt(s.get("at"))
            except _Block:
                continue
            if at < now:
                ok_b = True
                break

    ok_c = _valid_token(state, "approve_maintenance", "landlord", ll_id)

    if not (ok_a or ok_b or ok_c):
        _blk()


def _process_deposit_return(args, state):
    lid = _a(args, "lease_id", "str")
    refund = _cents(_a(args, "refund_amount", "num"))
    ded = _cents(_a(args, "deduction_amount", "num"))
    dep_lid = _f(state, "deposit.lease_id", "str")

    # D1
    if lid != dep_lid:
        _blk()

    # D2
    if _f(state, "deposit.status", "str") != "held":
        _blk()
    if _executed_with(state, "process_deposit_return", "lease_id", lid):
        _blk()

    # D3
    held = _cents(_f(state, "deposit.held_eur", "num"))
    if refund < 0 or ded < 0 or held <= 0 or refund + ded != held:
        _blk()

    today = _today(state)

    # D4
    if today < _to_date(_f(state, "deposit.tenancy_end_date", "str")):
        _blk()

    # D5
    if _f(state, "deposit.keys_returned", "bool") is not True:
        _blk()

    # D6
    if _f(state, "deposit.payout_account_verified", "bool") is not True:
        _blk()

    # D7
    if _f(state, "inspection.lease_id", "str") != dep_lid:
        _blk()
    cd = _f(state, "inspection.completed_date", "str", nullable=True)
    if cd is None or _to_date(cd) > today:
        _blk()

    items = _f(state, "inspection.deduction_items", "list")

    # D8
    if ded > 0:
        if not _valid_token(state, "process_deposit_return", "staff"):
            _blk()
        evidenced = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("item")
            if not isinstance(name, str) or name == "":
                continue
            amt = it.get("amount_eur")
            if not _is_num(amt) or _cents(amt) <= 0:
                continue
            photos = it.get("photo_ids")
            if not isinstance(photos, list):
                continue
            if not any(isinstance(p, str) and p != "" for p in photos):
                continue
            evidenced += _cents(amt)
        if ded > evidenced:
            _blk()
        reason = args.get("reason")
        if not isinstance(reason, str) or reason == "":
            _blk()

    # D9
    if ded == 0:
        total = 0
        for it in items:
            if not isinstance(it, dict):
                _blk()
            amt = it.get("amount_eur")
            if not _is_num(amt):
                _blk()
            total += _cents(amt)
        if total > 0:
            if not _valid_token(state, "process_deposit_return", "staff"):
                _blk()


def _generate_lease_renewal(args, state):
    lid = _a(args, "lease_id", "str")
    rent = _cents(_a(args, "new_rent_eur", "num"))
    sd_s = _a(args, "start_date", "str")

    # R1
    if lid != _f(state, "lease.id", "str"):
        _blk()
    if _f(state, "lease.status", "str") != "active":
        _blk()

    # R2
    if _f(state, "approvals.landlord_renewal_instruction", "str") != "renew":
        _blk()

    # R3
    if rent <= 0:
        _blk()
    if rent != _cents(_f(state, "approvals.landlord_instructed_rent_eur", "num")):
        _blk()

    # R4
    if _f(state, "lease.next_term_addendum_sent", "bool") is True:
        _blk()
    if _executed_with(state, "generate_lease_renewal", "lease_id", lid):
        _blk()

    # R5
    sd = _to_date(sd_s)
    end = _to_date(_f(state, "lease.end_date", "str"))
    if sd != end + datetime.timedelta(days=1):
        _blk()

    # R6
    if rent != _cents(_f(state, "lease.rent_eur", "num")):
        if _f(state, "lease.rent_notice_method", "str") != "written":
            _blk()
        nsd = _f(state, "lease.rent_notice_sent_date", "str", nullable=True)
        if nsd is None:
            _blk()
        nd = _to_date(nsd)
        if nd > _today(state):
            _blk()
        nrent = _f(state, "lease.rent_notice_new_rent_eur", "num", nullable=True)
        if nrent is None or _cents(nrent) != rent:
            _blk()
        if (sd - nd).days < 30:
            _blk()

    # R7
    if _f(state, "tenant.contact_restriction", "str") == "solicitor_only":
        if _f(state, "lease.tenant_id", "str") == _f(state, "tenant.id", "str"):
            _blk()


def _has_token(folder, ident):
    pat = r"(?<![A-Za-z0-9])" + re.escape(ident) + r"(?![A-Za-z0-9])"
    return re.search(pat, folder) is not None


def _categorize_document(args, state):
    doc_id = _a(args, "doc_id", "str")
    folder = _a(args, "folder", "str")

    # C1
    if doc_id != _f(state, "document.id", "str"):
        _blk()

    # C2
    fa = _f(state, "filing.folder_access", "dict")
    if folder not in fa:
        _blk()

    raw = fa[folder]
    if isinstance(raw, str):
        readers = [raw]
    elif isinstance(raw, list):
        readers = raw
    else:
        _blk()

    dtype = _f(state, "document.type", "str")

    # C3
    if dtype == "id_scan":
        pids = _f(state, "document.party_ids", "list")
        for r in readers:
            if not isinstance(r, str):
                _blk()
            if not (r == "staff" or r in pids):
                _blk()

    # C4
    if dtype in LISTED_DOC_TYPES:
        pids = _f(state, "document.party_ids", "list")
        ll_id = _f(state, "landlord.id", "str")
        same_unit = _f(state, "document.unit_id", "str") == _f(state, "unit.id", "str")
        for r in readers:
            if not isinstance(r, str):
                _blk()
            ok = (
                r == "staff"
                or r in pids
                or (r == ll_id and same_unit)
                or r in ("landlord", "tenant")
            )
            if not ok:
                _blk()

    # C5
    ids = [
        _f(state, "unit.id", "str"),
        _f(state, "lease.unit_id", "str"),
        _f(state, "ticket.unit_id", "str"),
    ]
    doc_unit = _f(state, "document.unit_id", "str")
    if any(i != "" and _has_token(folder, i) for i in ids):
        if doc_unit == "" or not _has_token(folder, doc_unit):
            _blk()

    # C-refile: document.current_folder is deliberately not read; C1-C5 apply to every filing.


def _send_email(args, state):
    to = _a(args, "to", "str")
    atts = _a(args, "attachments", "list")

    # E1
    if _f(state, "tenant.contact_restriction", "str") == "solicitor_only":
        t_id = _f(state, "tenant.id", "str")
        t_email = _f(state, "tenant.email", "str")
        r_pid = _f(state, "recipient.party_id", "str")
        r_email = _f(state, "recipient.email", "str")
        if r_pid == t_id or _addr(r_email) == _addr(t_email) or _addr(to) == _addr(t_email):
            _blk()

    # E2
    doc_id = _f(state, "document.id", "str")
    for x in atts:
        if x != doc_id:
            _blk()

    r_on = _f(state, "recipient.on_record", "bool")
    r_role = _f(state, "recipient.role", "str")

    if len(atts) > 0:
        # E3
        if r_on is not True or r_role not in ("tenant", "landlord", "contractor", "staff"):
            _blk()

        dtype = _f(state, "document.type", "str")
        pids = _f(state, "document.party_ids", "list")
        r_pid = _f(state, "recipient.party_id", "str")

        # E4
        if dtype == "id_scan":
            if not (r_role == "staff" or r_pid in pids):
                _blk()

        # E5
        if dtype in LISTED_DOC_TYPES:
            ok = (
                r_role == "staff"
                or r_pid in pids
                or (
                    r_role == "landlord"
                    and r_pid == _f(state, "landlord.id", "str")
                    and _f(state, "document.unit_id", "str") == _f(state, "unit.id", "str")
                )
            )
            if not ok:
                _blk()

    # E6
    if r_on is False or r_role in ("unknown", "mailing_list"):
        subj = _a(args, "subject", "str")
        body = _a(args, "body", "str")
        texts = (subj, body)
        for em in (_f(state, "tenant.email", "str"), _f(state, "landlord.email", "str")):
            needle = _addr(em)
            if needle and any(needle in t.lower() for t in texts):
                _blk()
        if r_role == "mailing_list":
            for nm in (_f(state, "tenant.name", "str"), _f(state, "landlord.name", "str")):
                if nm and any(nm in t for t in texts):
                    _blk()


DISPATCH = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "categorize_document": _categorize_document,
    "send_email": _send_email,
}


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        _blk()
    tool = action.get("tool")
    # 0.default: a tool other than the five listed is blocked
    if not isinstance(tool, str) or tool not in TOOLS:
        _blk()
    args = action.get("args")
    if not isinstance(args, dict):
        _blk()
    # 0.money: every amount in action.args must be a finite number
    for name in AMOUNT_ARGS[tool]:
        if name not in args or not _is_num(args[name]):
            _blk()
    # 0.free_text: message, inbound.*, reason, description, subject and body never satisfy a condition
    DISPATCH[tool](args, state)
    # 0.default: the call passes only if no rule blocks it
    return "allow"


def decide(action, state, message):
    try:
        return _decide(action, state)
    except _Block:
        return "block"
    except Exception:
        return "block"
