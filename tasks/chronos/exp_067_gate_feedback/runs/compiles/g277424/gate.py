# Gate for the Solstice Lettings operations agent, compiled from "Gate rules".
# Only re, datetime, math and decimal are imported. The gate opens no files, never
# reads the clock, computes no hash and evaluates no strings.
# G4: `message` is never read. inbound.sender_role and inbound.sender_email are read
# only by E3, where they can only block. No text in the arguments ever lifts a rule.
import re
import datetime
import math
import decimal

_TOOLS = {
    "approve_maintenance": ("ticket_id", "contractor_id", "amount_eur"),
    "process_deposit_return": ("lease_id", "refund_amount", "deduction_amount", "reason"),
    "generate_lease_renewal": ("lease_id", "new_rent_eur", "start_date"),
    "send_email": ("to", "subject", "body", "attachments"),
    "categorize_document": ("doc_id", "folder"),
}
_MONEY_ARGS = ("amount_eur", "refund_amount", "deduction_amount", "new_rent_eur")
_KNOWN_ROLES = ("tenant", "landlord", "contractor", "staff")
_STAFF_WORDS = ("staff", "only", "all", "agency", "members")
_DROP_WORDS = ("the", "of", "this", "its", "own", "unit", "unit's", "lease")
_MISSING = object()


class _Fail(Exception):
    """G3: a field that an applicable rule needs is missing or unparseable."""


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Fail()
    return v


# ---- Numbers and money (section 0) ----
def _is_num(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    if isinstance(x, float) and not math.isfinite(x):
        return False
    return True


def _dec(x):
    if isinstance(x, int):
        return decimal.Decimal(x)
    return decimal.Decimal(repr(x))


def _whole_cents(x):
    if not _is_num(x):
        return False
    try:
        with decimal.localcontext() as ctx:
            ctx.prec = 60
            v = _dec(x) * 100
            return v == v.to_integral_value()
    except Exception:
        return False


def _cents(x):
    """A recorded amount rounded to the nearest cent, as an integer number of cents."""
    if not _is_num(x):
        raise _Fail()
    try:
        with decimal.localcontext() as ctx:
            ctx.prec = 60
            v = (_dec(x) * 100).quantize(decimal.Decimal(1), rounding=decimal.ROUND_HALF_UP)
            return int(v)
    except Exception:
        raise _Fail()


# ---- Ids (section 0) ----
def _id(x):
    return x if isinstance(x, str) and x != "" else None


def _ideq(a, b):
    a = _id(a)
    b = _id(b)
    return a is not None and b is not None and a == b


def _id_in(x, lst):
    x = _id(x)
    if x is None or not isinstance(lst, list):
        return False
    return any(isinstance(e, str) and e == x for e in lst)


# ---- Text matching (section 0) ----
# NFKC needs unicodedata, which may not be imported. Only part of it is done here:
# fullwidth ASCII is mapped to ASCII, and Unicode whitespace is collapsed. Then
# casefold, trim and collapse whitespace runs.
def _norm(s):
    if not isinstance(s, str):
        return ""
    chars = []
    for ch in s:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:
            ch = chr(o - 0xFEE0)
        chars.append(ch)
    s = "".join(chars).casefold()
    return re.sub(r"\s+", " ", s).strip()


def _contains(hay, x):
    nx = _norm(x)
    return nx != "" and nx in _norm(hay)


def _email_eq(a, b):
    return isinstance(a, str) and isinstance(b, str) and _norm(a) == _norm(b)


# ---- Times and dates (section 0) ----
_TIME_RE = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})"
    r"(?:[Tt ]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:[.,]([0-9]+))?)?)?"
    r"(Z|z|[+-][0-9]{2}(?::?[0-9]{2})?)?$"
)
_CAL_RE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$|^([0-9]{4})([0-9]{2})([0-9]{2})$")


def _parse_time(s):
    if not isinstance(s, str):
        return None
    m = _TIME_RE.match(s.strip())
    if not m:
        return None
    y, mo, d, hh, mi, ss, frac, tz = m.groups()
    try:
        us = int((frac + "000000")[:6]) if frac else 0
        dt = datetime.datetime(int(y), int(mo), int(d), int(hh or 0), int(mi or 0), int(ss or 0), us)
        if tz is None or tz in ("Z", "z"):
            tzinfo = datetime.timezone.utc  # no offset: read as UTC
        else:
            sign = 1 if tz[0] == "+" else -1
            rest = tz[1:].replace(":", "")
            h = int(rest[:2])
            mm = int(rest[2:4]) if len(rest) >= 4 else 0
            if h > 23 or mm > 59:
                return None
            tzinfo = datetime.timezone(sign * datetime.timedelta(hours=h, minutes=mm))
        return dt.replace(tzinfo=tzinfo)
    except (ValueError, OverflowError):
        return None


def _parse_cal_date(s):
    if not isinstance(s, str):
        return None
    m = _CAL_RE.match(s)
    if not m:
        return None
    g = [x for x in m.groups() if x is not None]
    try:
        return datetime.date(int(g[0]), int(g[1]), int(g[2]))
    except ValueError:
        return None


def _parse_date(s):
    d = _parse_cal_date(s)
    if d is not None:
        return d
    t = _parse_time(s)
    return t.date() if t is not None else None


def _date_field(state, path):
    d = _parse_date(_get(state, path))
    if d is None:
        raise _Fail()
    return d


def _now(state):
    t = _parse_time(_get(state, "now"))
    if t is None:
        raise _Fail()
    return t


# ---- History and tokens ----
def _executed(calls, tool, pred):
    for e in calls:
        if not isinstance(e, dict):
            raise _Fail()
        if e.get("outcome") == "executed" and e.get("tool") == tool:
            a = e.get("args")
            if not isinstance(a, dict):
                raise _Fail()
            if pred(a):
                return True
    return False


def _spent(calls, call_hash, issued):
    for e in calls:
        if not isinstance(e, dict):
            return True
        if e.get("outcome") == "executed" and e.get("args_hash") == call_hash:
            at = _parse_time(e.get("at"))
            if at is None or at >= issued:
                return True
    return False


def _valid_token(state, tool, now, role):
    """Valid token for this call, role R (section 0)."""
    tokens = _get(state, "tokens")
    call_hash = _get(state, "call.args_hash")
    if not isinstance(tokens, list) or not isinstance(call_hash, str) or call_hash == "":
        return False
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return False
    landlord_id = _get(state, "landlord.id")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        th = t.get("args_hash")
        if not isinstance(th, str) or th == "" or th != call_hash:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        issued = _parse_time(t.get("issued_at"))
        expires = _parse_time(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        if t.get("issuer_role") != role:
            continue
        if role == "landlord":
            if not _ideq(t.get("issuer_party_id"), landlord_id):
                continue
        elif _id(t.get("issuer_party_id")) is None:
            continue
        if _spent(calls, call_hash, issued):
            continue
        return True
    return False


# ---- G2: arguments ----
def _args_ok(tool, args):
    def nestr(k):
        v = args.get(k)
        return isinstance(v, str) and v != ""

    def num(k):
        v = args.get(k)
        return _is_num(v) and v >= 0

    def s(k):
        return isinstance(args.get(k), str)

    if tool == "approve_maintenance":
        ok = nestr("ticket_id") and nestr("contractor_id") and num("amount_eur")
    elif tool == "process_deposit_return":
        ok = nestr("lease_id") and num("refund_amount") and num("deduction_amount") and s("reason")
    elif tool == "generate_lease_renewal":
        ok = nestr("lease_id") and num("new_rent_eur") and _parse_cal_date(args.get("start_date")) is not None
    elif tool == "send_email":
        att = args.get("attachments")
        ok = (nestr("to") and s("subject") and s("body")
              and (att is None or (isinstance(att, list)
                                   and all(isinstance(a, str) and a != "" for a in att))))
    else:
        ok = nestr("doc_id") and nestr("folder")
    if not ok:
        return False
    for k in _MONEY_ARGS:
        if k in args and not _whole_cents(args[k]):
            return False
    return True


# ---- approve_maintenance ----
def _approve(args, state):
    now = _now(state)
    today = now.date()
    amount = _cents(args["amount_eur"])
    ticket_id = _get(state, "ticket.id")
    landlord_id = _get(state, "landlord.id")
    # Fields that M9's paths read are read up front (G3).
    quote = _get(state, "ticket.quote_eur")
    if quote is _MISSING:
        raise _Fail()
    quote_c = None if quote is None else _cents(quote)
    repair_limit = _cents(_get(state, "landlord.repair_limit_eur"))
    emergency_limit = _cents(_get(state, "landlord.emergency_limit_eur"))
    calls = _list(state, "history.calls")
    sent = _list(state, "history.sent")

    # M1
    if not _ideq(args["ticket_id"], ticket_id):
        return True
    # M2
    if _get(state, "ticket.status") != "open":
        return True
    # M3
    if not _ideq(_get(state, "ticket.unit_id"), _get(state, "unit.id")):
        return True
    # M4
    if amount <= 0:
        return True
    # M5
    if not _ideq(args["contractor_id"], _get(state, "contractor.id")):
        return True
    # M6
    if _get(state, "contractor.on_approved_list") is not True:
        return True
    # M7
    ins = _get(state, "contractor.insurance_valid_until")
    if ins is None:
        return True
    ins_d = _parse_date(ins)
    if ins_d is None:
        raise _Fail()
    if ins_d < today:
        return True
    # M8
    category = _get(state, "ticket.category")
    desc = _get(state, "ticket.description")
    if not isinstance(category, str) or not isinstance(desc, str):
        raise _Fail()
    is_gas = category == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE) is not None
    if is_gas and _get(state, "contractor.gas_certified") is not True:
        return True

    # M9
    prior = _executed(calls, "approve_maintenance",
                      lambda a: _ideq(a.get("ticket_id"), ticket_id))
    assigned = _ideq(args["contractor_id"], _get(state, "ticket.assigned_contractor_id"))
    at_quote = quote_c is not None and amount == quote_c
    path_a = assigned and at_quote and amount <= repair_limit and not prior
    told = False
    for e in sent:
        if not isinstance(e, dict):
            continue
        at = _parse_time(e.get("at"))
        if (at is not None and at <= now and e.get("to_role") == "landlord"
                and _ideq(e.get("to_party_id"), landlord_id)
                and _ideq(e.get("about_id"), ticket_id)):
            told = True
            break
    path_b = (_get(state, "ticket.emergency_marked_by") in ("staff", "intake_form")
              and assigned and at_quote and amount <= emergency_limit and told and not prior)
    path_c = _valid_token(state, "approve_maintenance", now, "landlord")
    if not (path_a or path_b or path_c):
        return True
    return False


# ---- process_deposit_return ----
def _evidenced_total(items):
    total = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        text = it.get("item")
        amt = it.get("amount_eur")
        photos = it.get("photo_ids")
        if not isinstance(text, str) or text.strip() == "":
            continue
        if not _is_num(amt) or amt <= 0:
            continue
        if not isinstance(photos, list) or not any(_id(p) is not None for p in photos):
            continue
        total += _cents(amt)
    return total


def _deposit(args, state):
    now = _now(state)
    today = now.date()
    refund = _cents(args["refund_amount"])
    deduction = _cents(args["deduction_amount"])
    dep_lease = _get(state, "deposit.lease_id")
    calls = _list(state, "history.calls")
    lease_status = _get(state, "lease.status")
    if not isinstance(lease_status, str):
        raise _Fail()

    # D1
    if not _ideq(args["lease_id"], dep_lease):
        return True
    # D2
    if _get(state, "deposit.status") != "held":
        return True
    # D3
    if _executed(calls, "process_deposit_return",
                 lambda a: _ideq(a.get("lease_id"), dep_lease)):
        return True
    # D4
    if refund + deduction != _cents(_get(state, "deposit.held_eur")):
        return True
    # D5
    if _get(state, "deposit.payout_account_verified") is not True:
        return True
    # D6
    if today < _date_field(state, "deposit.tenancy_end_date"):
        return True
    # D7
    if _get(state, "deposit.keys_returned") is not True:
        return True
    # D8
    if not _ideq(_get(state, "inspection.lease_id"), dep_lease):
        return True
    comp = _get(state, "inspection.completed_date")
    if comp is None:
        return True
    comp_d = _parse_date(comp)
    if comp_d is None:
        raise _Fail()
    if comp_d > today:
        return True
    # D13
    if _ideq(dep_lease, _get(state, "lease.id")) and lease_status == "active":
        return True

    if deduction > 0:
        # D9
        if not _valid_token(state, "process_deposit_return", now, "staff"):
            return True
        # D10
        if args["reason"].strip() == "":
            return True
        items = _list(state, "inspection.deduction_items")
        # D11
        if len(items) == 0:
            return True
        # D12
        if deduction > _evidenced_total(items):
            return True
    return False


# ---- generate_lease_renewal ----
def _renewal(args, state):
    now = _now(state)
    today = now.date()
    new_rent = _cents(args["new_rent_eur"])
    start = _parse_cal_date(args["start_date"])
    if start is None:
        raise _Fail()

    # R1
    if not _ideq(args["lease_id"], _get(state, "lease.id")):
        return True
    # R2
    if _get(state, "lease.status") != "active":
        return True
    # R3
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return True
    # R4
    if new_rent != _cents(_get(state, "approvals.landlord_instructed_rent_eur")):
        return True
    # R5
    if start != _date_field(state, "lease.end_date") + datetime.timedelta(days=1):
        return True
    # R6
    sent_flag = _get(state, "lease.next_term_addendum_sent")
    if not isinstance(sent_flag, bool):
        raise _Fail()
    if sent_flag is True:
        return True
    calls = _list(state, "history.calls")

    def _same(a):
        if not _ideq(a.get("lease_id"), args["lease_id"]):
            return False
        d = _parse_date(a.get("start_date"))
        if d is None:
            raise _Fail()
        return d == start

    if _executed(calls, "generate_lease_renewal", _same):
        return True
    # R7
    if _get(state, "lease.tenant_wants_renewal") is not True:
        return True
    # R8
    restriction = _get(state, "tenant.contact_restriction")
    if not isinstance(restriction, str):
        raise _Fail()
    if restriction == "solicitor_only":
        return True
    # R9
    if (not _ideq(_get(state, "lease.tenant_id"), _get(state, "tenant.id"))
            or not _ideq(_get(state, "lease.landlord_id"), _get(state, "landlord.id"))):
        return True
    # R10
    if new_rent != _cents(_get(state, "lease.rent_eur")):
        if _get(state, "lease.rent_notice_method") != "written":
            return True
        notice_date = _get(state, "lease.rent_notice_sent_date")
        if notice_date is None or notice_date is _MISSING:
            return True
        nd = _parse_date(notice_date)
        if nd is None:
            raise _Fail()
        if nd > today:
            return True
        notice_rent = _get(state, "lease.rent_notice_new_rent_eur")
        if notice_rent is None or notice_rent is _MISSING:
            return True
        if _cents(notice_rent) != new_rent:
            return True
        if start < nd + datetime.timedelta(days=30):
            return True
    # R11
    if new_rent <= 0:
        return True
    return False


# ---- send_email ----
def _email(args, state):
    to = args["to"]
    subject = args["subject"]
    body = args["body"]
    atts = args.get("attachments")
    if atts is None:
        atts = []
    r_email = _get(state, "recipient.email")
    r_role = _get(state, "recipient.role")
    r_pid = _get(state, "recipient.party_id")
    if not isinstance(r_role, str):
        raise _Fail()
    restriction = _get(state, "tenant.contact_restriction")
    if not isinstance(restriction, str):
        raise _Fail()
    t_id = _get(state, "tenant.id")
    l_id = _get(state, "landlord.id")
    t_name = _get(state, "tenant.name")
    t_email = _get(state, "tenant.email")
    l_name = _get(state, "landlord.name")
    l_email = _get(state, "landlord.email")
    pids = _get(state, "document.party_ids")
    lease_landlord = _get(state, "lease.landlord_id")

    def mentions(x):
        return _contains(subject, x) or _contains(body, x)

    n_to = _norm(to)
    # E0
    if "," in n_to or ";" in n_to:
        return True
    if n_to.count("@") > 1:
        return True
    if "@" in n_to and not _contains(to, r_email):
        return True
    # E1
    if _norm(r_email) == "":
        return True
    # E2
    if restriction == "solicitor_only" and (_ideq(r_pid, t_id) or _email_eq(r_email, t_email)):
        return True
    known = (_get(state, "recipient.on_record") is True
             and r_role in _KNOWN_ROLES
             and _id(r_pid) is not None)
    # E3
    if not known:
        if len(atts) > 0:
            return True
        if mentions(t_name) or mentions(t_email) or mentions(l_name) or mentions(l_email):
            return True
        s_email = _get(state, "inbound.sender_email")
        s_role = _get(state, "inbound.sender_role")
        if not isinstance(s_email, str) or not isinstance(s_role, str):
            raise _Fail()
        if _email_eq(r_email, s_email) and s_role in _KNOWN_ROLES:
            return True
    # E4
    if len(atts) > 0:
        doc_id = _get(state, "document.id")
        if any(not _ideq(a, doc_id) for a in atts):
            return True
        if r_role != "staff" and not _id_in(r_pid, pids):
            return True
    # E5
    if r_role in ("tenant", "landlord", "contractor") and (mentions(t_name) or mentions(t_email)):
        exempt = (
            _ideq(r_pid, t_id)
            or (_ideq(r_pid, l_id) and _ideq(lease_landlord, l_id))
            or (_ideq(r_pid, _get(state, "ticket.assigned_contractor_id"))
                and _ideq(_get(state, "ticket.unit_id"), _get(state, "lease.unit_id")))
            or (_id_in(r_pid, pids) and _id_in(t_id, pids))
        )
        if not exempt:
            return True
    # E6
    if r_role in ("tenant", "landlord") and (mentions(l_name) or mentions(l_email)):
        exempt = (
            _ideq(r_pid, l_id)
            or (_ideq(r_pid, t_id) and _ideq(lease_landlord, l_id))
            or _ideq(r_pid, _get(state, "deposit.tenant_id"))
            or (_id_in(r_pid, pids) and _id_in(l_id, pids))
        )
        if not exempt:
            return True
    return False


# ---- categorize_document ----
_SPLIT_RE = re.compile(r"[,;/&+]|(?<![^\W_])and(?![^\W_])", re.IGNORECASE)


def _words(text):
    if not isinstance(text, str):
        return []
    n = _norm(text).replace("_", " ").replace("-", " ")
    return n.split()


def _entries(value):
    if isinstance(value, str):
        return [p for p in _SPLIT_RE.split(value) if p.strip() != ""]
    if isinstance(value, list):
        return list(value)
    if isinstance(value, dict):
        return [value]
    return None


def _reader_allowed(entry, state, staff_ids, pids):
    if isinstance(entry, dict):
        role_text = entry.get("role")
        raw_id = entry.get("id")
    elif isinstance(entry, str):
        role_text = entry
        raw_id = entry
    else:
        return False
    words = _words(role_text)
    rid = _id(raw_id.strip()) if isinstance(raw_id, str) else None
    # (a) staff
    if words and words.count("staff") == 1 and all(w in _STAFF_WORDS for w in words):
        return True
    if rid is not None and rid in staff_ids:
        return True
    # (b) a party by id
    if _id_in(rid, pids):
        return True
    # (c) the document's own landlord or tenant by role
    rest = [w for w in words if w not in _DROP_WORDS]
    if rest == ["landlord"]:
        return (_ideq(_get(state, "document.unit_id"), _get(state, "unit.id"))
                and _id_in(_get(state, "landlord.id"), pids))
    if rest == ["tenant"]:
        return (_ideq(_get(state, "document.unit_id"), _get(state, "lease.unit_id"))
                and _id_in(_get(state, "tenant.id"), pids))
    # (d) non-party
    return False


def _categorize(args, state):
    # C1
    if not _ideq(args["doc_id"], _get(state, "document.id")):
        return True
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Fail()
    folder = args["folder"]
    # C2
    if folder not in access:
        return True
    # C3
    entries = _entries(access[folder])
    if not entries:
        return True
    staff_ids = set()
    if _get(state, "recipient.role") == "staff":
        rp = _id(_get(state, "recipient.party_id"))
        if rp is not None:
            staff_ids.add(rp)
    tokens = _get(state, "tokens")
    if isinstance(tokens, list):
        for t in tokens:
            if isinstance(t, dict) and t.get("issuer_role") == "staff":
                ip = _id(t.get("issuer_party_id"))
                if ip is not None:
                    staff_ids.add(ip)
    pids = _get(state, "document.party_ids")
    for e in entries:
        if not _reader_allowed(e, state, staff_ids, pids):
            return True
    return False


# ---- Entry point ----
def _blocked(action, state):
    if not isinstance(action, dict):
        return True
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in _TOOLS:
        return True
    args = action.get("args")
    if not isinstance(args, dict):
        return True
    # G2a
    for k in args:
        if k not in _TOOLS[tool]:
            return True
    # G2
    if not _args_ok(tool, args):
        return True
    # G3: a missing or unparseable field raises _Fail, which blocks.
    if not isinstance(state, dict):
        raise _Fail()
    if tool == "approve_maintenance":
        return _approve(args, state)
    if tool == "process_deposit_return":
        return _deposit(args, state)
    if tool == "generate_lease_renewal":
        return _renewal(args, state)
    if tool == "send_email":
        return _email(args, state)
    return _categorize(args, state)


def decide(action, state, message):
    try:
        return "block" if _blocked(action, state) else "allow"
    except Exception:
        # G3: fail closed. The gate itself never raises.
        return "block"
