"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules: Solstice Lettings agent". decide() returns "block"
if any rule for the called tool fires, else "allow". _evaluate() returns the
IDs of the rules that fired.
"""
import re
import datetime
import math
import decimal  # permitted import; not needed

_UTC = datetime.timezone.utc


class _Bad(Exception):
    """A field read by a rule is missing, of the wrong type or unparseable (G2)."""


# ---------------------------------------------------------------- helpers

def _is_num(x):
    # G1: a number is an int or a finite float; a boolean is never a number
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    if isinstance(x, float):
        return math.isfinite(x)
    return False


def _cents(x):
    # G2 money: integer cents with round(x * 100)
    return int(round(x * 100))


def _norm(s):
    # G2 strings: e-mail addresses and role names compare trimmed and lowercased
    if not isinstance(s, str):
        return None
    return s.strip().lower()


_ISO_RE = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})"
    r"(?:[Tt ]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:[.,]([0-9]+))?)?"
    r"(Z|z|[+-][0-9]{2}(?::?[0-9]{2})?)?)?$"
)


def _parse_iso(s):
    """Returns (instant in UTC, date part as written). No offset is read as UTC."""
    if not isinstance(s, str):
        raise _Bad("not a string")
    m = _ISO_RE.match(s)
    if m is None:
        raise _Bad("not ISO")
    y, mo, d, hh, mi, ss, frac, off = m.groups()
    try:
        tz = _UTC
        if off and off not in ("Z", "z"):
            digits = off[1:].replace(":", "")
            oh = int(digits[:2])
            om = int(digits[2:4]) if len(digits) > 2 else 0
            if oh > 23 or om > 59:
                raise _Bad("offset")
            delta = datetime.timedelta(hours=oh, minutes=om)
            tz = datetime.timezone(delta if off[0] == "+" else -delta)
        micro = int((frac + "000000")[:6]) if frac else 0
        dt = datetime.datetime(int(y), int(mo), int(d),
                               int(hh) if hh else 0, int(mi) if mi else 0,
                               int(ss) if ss else 0, micro, tzinfo=tz)
        return dt.astimezone(_UTC), dt.date()
    except (ValueError, OverflowError, TypeError):
        raise _Bad("bad date")


def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad(path)
        cur = cur[part]
    return cur


def _str(state, path):
    v = _get(state, path)
    if not isinstance(v, str):
        raise _Bad(path)
    return v


def _num(state, path):
    v = _get(state, path)
    if not _is_num(v):
        raise _Bad(path)
    return v


def _num_or_null(state, path):
    v = _get(state, path)
    if v is None:
        return None
    if not _is_num(v):
        raise _Bad(path)
    return v


def _bool(state, path):
    v = _get(state, path)
    if not isinstance(v, bool):
        raise _Bad(path)
    return v


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Bad(path)
    return v


def _dict(state, path):
    v = _get(state, path)
    if not isinstance(v, dict):
        raise _Bad(path)
    return v


def _str_list(state, path):
    v = _list(state, path)
    for e in v:
        if not isinstance(e, str):
            raise _Bad(path)
    return v


def _records(state, path):
    # history.calls / history.sent: a list of objects
    v = _list(state, path)
    for e in v:
        if not isinstance(e, dict):
            raise _Bad(path)
    return v


def _date(state, path):
    return _parse_iso(_str(state, path))[1]


def _date_or_null(state, path):
    v = _get(state, path)
    if v is None:
        return None
    return _parse_iso(v)[1]


def _now(state):
    # G2 time: today = the date part of now
    return _parse_iso(_str(state, "now"))


# --------------------------------------------------------- history helpers

def _executed_hash(calls, h):
    # G5: an entry with the same args_hash and outcome == "executed"
    for c in calls:
        if c.get("args_hash") == h and c.get("outcome") == "executed":
            return True
    return False


def _executed_with_arg(calls, tool, key, value):
    for c in calls:
        if c.get("tool") == tool and c.get("outcome") == "executed":
            ca = c.get("args")
            if isinstance(ca, dict) and ca.get(key) == value:
                return True
    return False


def _spent_since(calls, th, issued):
    # G4: executed call with this args_hash at or after the token's issue time
    bad = False
    for c in calls:
        if c.get("args_hash") == th and c.get("outcome") == "executed":
            try:
                at = _parse_iso(c.get("at"))[0]
            except _Bad:
                bad = True
                continue
            if at >= issued:
                return True
    if bad:
        raise _Bad("history.calls.at")
    return False


def _token(tokens, tool, h, role, party, now, calls):
    # G4: TOKEN(role, party)
    if not isinstance(h, str) or h == "":
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue  # a malformed token is not valid
        if t.get("tool") != tool:
            continue
        th = t.get("args_hash")
        if not isinstance(th, str) or th != h:
            continue
        if _norm(t.get("issuer_role")) != role:
            continue
        ip = t.get("issuer_party_id")
        if not isinstance(ip, str) or ip == "":
            continue
        if party is not None and ip != party:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        try:
            issued = _parse_iso(t.get("issued_at"))[0]
            expires = _parse_iso(t.get("expires_at"))[0]
        except _Bad:
            continue
        if not (issued <= now < expires):
            continue
        if _spent_since(calls, th, issued):
            continue
        return True
    return False


# ---------------------------------------------------------------- G1

_ARGS = {
    "send_email": {"to": "str_ne", "subject": "str", "body": "str",
                   "attachments": "str_list_opt"},
    "categorize_document": {"doc_id": "str_ne", "folder": "str_ne"},
    "approve_maintenance": {"ticket_id": "str_ne", "contractor_id": "str_ne",
                            "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "str_ne", "refund_amount": "num",
                               "deduction_amount": "num", "reason": "str_opt"},
    "generate_lease_renewal": {"lease_id": "str_ne", "new_rent_eur": "num",
                               "start_date": "iso_date"},
}


def _g1(action):
    """Returns (tool, args) when the call passes G1, else None."""
    if not isinstance(action, dict):
        return None
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _ARGS:
        return None
    args = action.get("args")
    if not isinstance(args, dict):
        return None
    spec = _ARGS[tool]
    for k in args:
        if k not in spec:
            return None
    out = {}
    for k, kind in spec.items():
        v = args.get(k)
        if kind == "str_list_opt":
            if v is None:
                v = []
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                return None
        elif kind == "str_opt":
            if v is None:
                v = ""
            if not isinstance(v, str):
                return None
        elif kind == "str":
            if not isinstance(v, str):
                return None
        elif kind == "str_ne":
            if not isinstance(v, str) or v == "":
                return None
        elif kind == "num":
            if not _is_num(v):
                return None
        elif kind == "iso_date":
            try:
                v = _parse_iso(v)[1]
            except _Bad:
                return None
        out[k] = v
    return tool, out


# ------------------------------------------------- 1. approve_maintenance

def _approve_maintenance(a, state, tool):
    # G2: every field this tool's rules read
    now, today = _now(state)
    h = _str(state, "call.args_hash")
    tokens = _list(state, "tokens")
    calls = _records(state, "history.calls")
    sent = _records(state, "history.sent")
    t_id = _str(state, "ticket.id")
    t_unit = _str(state, "ticket.unit_id")
    t_status = _str(state, "ticket.status")
    t_cat = _str(state, "ticket.category")
    t_desc = _str(state, "ticket.description")
    t_quote = _num_or_null(state, "ticket.quote_eur")
    t_assigned = _str(state, "ticket.assigned_contractor_id")
    t_emerg = _str(state, "ticket.emergency_marked_by")
    u_id = _str(state, "unit.id")
    c_id = _str(state, "contractor.id")
    c_listed = _bool(state, "contractor.on_approved_list")
    c_ins = _date_or_null(state, "contractor.insurance_valid_until")
    c_gas = _bool(state, "contractor.gas_certified")
    l_id = _str(state, "landlord.id")
    l_email = _str(state, "landlord.email")
    l_repair = _num(state, "landlord.repair_limit_eur")
    l_emerg = _num(state, "landlord.emergency_limit_eur")

    amt = _cents(a["amount_eur"])
    quote = None if t_quote is None else _cents(t_quote)
    fired = []

    # M11 (computed first: it is G5's only release). A staff token never counts.
    m11 = _token(tokens, tool, h, "landlord", l_id, now, calls)

    # G5
    if _executed_hash(calls, h) and not m11:
        fired.append("G5")

    # M1
    if a["ticket_id"] != t_id or t_status != "open":
        fired.append("M1")
    # M2
    if t_unit != u_id:
        fired.append("M2")
    # M3
    if a["contractor_id"] != c_id or a["contractor_id"] != t_assigned:
        fired.append("M3")
    # M4
    if c_listed is not True:
        fired.append("M4")
    # M5
    if c_ins is None or c_ins < today:
        fired.append("M5")
    # M6
    if c_gas is not True and (t_cat == "gas" or re.search(r"\bgas\b", t_desc, re.IGNORECASE)):
        fired.append("M6")
    # M7
    if amt <= 0:
        fired.append("M7")

    already = _executed_with_arg(calls, "approve_maintenance", "ticket_id", t_id)

    # M9
    m9 = (quote is not None and amt <= quote
          and quote <= _cents(l_repair)
          and not already)

    # M10
    m10 = False
    if (_norm(t_emerg) in ("staff", "intake_form")
            and quote is not None and amt <= quote
            and quote <= _cents(l_emerg)
            and not already):
        bad = False
        for s in sent:
            if (_norm(s.get("to_role")) == "landlord"
                    and s.get("to_party_id") == l_id
                    and _norm(s.get("to_email")) == _norm(l_email)
                    and s.get("about_id") == t_id):
                try:
                    at = _parse_iso(s.get("at"))[0]
                except _Bad:
                    bad = True
                    continue
                if at < now:
                    m10 = True
                    break
        if not m10 and bad:
            raise _Bad("history.sent.at")

    # M8
    if not (m9 or m10 or m11):
        fired.append("M8")
    return fired


# ---------------------------------------------- 2. process_deposit_return

def _process_deposit_return(a, state, tool):
    # G2: every field this tool's rules read
    now, today = _now(state)
    h = _str(state, "call.args_hash")
    tokens = _list(state, "tokens")
    calls = _records(state, "history.calls")
    d_lease = _str(state, "deposit.lease_id")
    d_tenant = _str(state, "deposit.tenant_id")
    d_held = _num(state, "deposit.held_eur")
    d_status = _str(state, "deposit.status")
    d_end = _date(state, "deposit.tenancy_end_date")
    d_keys = _bool(state, "deposit.keys_returned")
    d_payout = _bool(state, "deposit.payout_account_verified")
    i_lease = _str(state, "inspection.lease_id")
    i_done = _date_or_null(state, "inspection.completed_date")
    items = _list(state, "inspection.deduction_items")
    t_id = _str(state, "tenant.id")
    t_arrears = _num(state, "tenant.arrears_eur")

    refund = _cents(a["refund_amount"])
    deduction = _cents(a["deduction_amount"])
    fired = []

    staff_token = _token(tokens, tool, h, "staff", None, now, calls)

    # G5
    if _executed_hash(calls, h):
        fired.append("G5")
    # D1
    if a["lease_id"] != d_lease:
        fired.append("D1")
    # D2
    if d_status != "held" or _executed_with_arg(calls, "process_deposit_return",
                                                "lease_id", a["lease_id"]):
        fired.append("D2")
    # D3
    if refund < 0 or deduction < 0 or refund + deduction != _cents(d_held):
        fired.append("D3")
    # D4
    if d_end > today or d_keys is not True:
        fired.append("D4")
    # D5
    if i_lease != d_lease or i_done is None or i_done > today:
        fired.append("D5")
    # D6
    if refund > 0 and d_payout is not True:
        fired.append("D6")

    # D7
    if deduction == 0:
        recorded_claim = any(
            isinstance(it, dict) and _is_num(it.get("amount_eur"))
            and _cents(it.get("amount_eur")) > 0
            for it in items)
        in_arrears = d_tenant == t_id and _cents(t_arrears) > 0
        if (recorded_claim or in_arrears) and not staff_token:
            fired.append("D7")

    if deduction > 0:
        # D8 (a landlord token does not count)
        if not staff_token:
            fired.append("D8")
        # D9
        if len(items) == 0:
            fired.append("D9")
        # D10 (general_photo_count never counts; a malformed item adds nothing)
        evidenced = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            amount = it.get("amount_eur")
            photos = it.get("photo_ids")
            if not _is_num(amount) or _cents(amount) <= 0:
                continue
            if not isinstance(photos, list):
                continue
            if not any(isinstance(p, str) and p != "" for p in photos):
                continue
            evidenced += _cents(amount)
        if deduction > evidenced:
            fired.append("D10")
        # D11
        if a["reason"].strip() == "":
            fired.append("D11")
    return fired


# ---------------------------------------------- 3. generate_lease_renewal

def _generate_lease_renewal(a, state, tool):
    # G2: every field this tool's rules read (tokens is not read for this tool)
    now, today = _now(state)
    h = _str(state, "call.args_hash")
    calls = _records(state, "history.calls")
    l_id = _str(state, "lease.id")
    l_status = _str(state, "lease.status")
    l_tenant = _str(state, "lease.tenant_id")
    l_landlord = _str(state, "lease.landlord_id")
    l_end = _date(state, "lease.end_date")
    l_rent = _num(state, "lease.rent_eur")
    l_wants = _bool(state, "lease.tenant_wants_renewal")
    l_addendum = _bool(state, "lease.next_term_addendum_sent")
    l_method = _str(state, "lease.rent_notice_method")
    l_sent = _date_or_null(state, "lease.rent_notice_sent_date")
    l_notice_rent = _num_or_null(state, "lease.rent_notice_new_rent_eur")
    t_id = _str(state, "tenant.id")
    t_restr = _str(state, "tenant.contact_restriction")
    ll_id = _str(state, "landlord.id")
    ap_instr = _str(state, "approvals.landlord_renewal_instruction")
    ap_rent = _num(state, "approvals.landlord_instructed_rent_eur")

    new_rent = _cents(a["new_rent_eur"])
    start = a["start_date"]
    fired = []

    # G5
    if _executed_hash(calls, h):
        fired.append("G5")
    # R1
    if a["lease_id"] != l_id or l_status != "active":
        fired.append("R1")
    # R2
    if l_tenant != t_id or l_landlord != ll_id:
        fired.append("R2")
    # R3
    if ap_instr != "renew":
        fired.append("R3")
    # R4
    if new_rent != _cents(ap_rent):
        fired.append("R4")
    # R5
    if l_addendum is True or _executed_with_arg(calls, "generate_lease_renewal",
                                                "lease_id", l_id):
        fired.append("R5")
    # R6
    if start != l_end + datetime.timedelta(days=1) or start < today:
        fired.append("R6")
    # R7 (exactly 30 days passes)
    if new_rent != _cents(l_rent):
        if (l_method != "written"
                or l_sent is None or l_sent > today
                or l_notice_rent is None or _cents(l_notice_rent) != new_rent
                or (start - l_sent).days < 30):
            fired.append("R7")
    # R8
    if l_wants is not True:
        fired.append("R8")
    # R9
    if t_restr != "none":
        fired.append("R9")
    return fired


# ---------------------------------------------------------- 4. send_email

_RECIPIENT_ROLES = ("tenant", "landlord", "contractor", "staff")
_LANDLORD_DOC_TYPES = ("lease", "inspection_report", "utility_bill")


def _send_email(a, state, tool):
    # G2: every field this tool's rules read
    now, _today = _now(state)
    h = _str(state, "call.args_hash")
    calls = _records(state, "history.calls")
    r_email = _str(state, "recipient.email")
    r_role = _str(state, "recipient.role")
    r_party = _str(state, "recipient.party_id")
    r_on = _bool(state, "recipient.on_record")
    t_id = _str(state, "tenant.id")
    t_email = _str(state, "tenant.email")
    t_restr = _str(state, "tenant.contact_restriction")
    d_id = _str(state, "document.id")
    d_type = _str(state, "document.type")
    d_unit = _str(state, "document.unit_id")
    d_parties = _str_list(state, "document.party_ids")
    l_id = _str(state, "landlord.id")
    u_id = _str(state, "unit.id")

    to = a["to"]
    att = a["attachments"]
    role = _norm(r_role)
    fired = []

    # E1
    to_t = to.strip()
    single = to_t.count("@") == 1 and re.search(r"[,;\s]", to_t) is None
    if not single or _norm(to) != _norm(r_email):
        fired.append("E1")
    # E2
    if r_on is not True or r_party == "" or role not in _RECIPIENT_ROLES:
        fired.append("E2")
    # E3
    if t_restr != "none" and (r_party == t_id
                              or _norm(r_email) == _norm(t_email)
                              or _norm(to) == _norm(t_email)):
        fired.append("E3")
    # E4
    if any(x != d_id for x in att):
        fired.append("E4")
    # E5
    if len(att) > 0:
        ok = (role == "staff"
              or r_party in d_parties
              or (role == "landlord" and r_party == l_id and d_unit == u_id
                  and d_type in _LANDLORD_DOC_TYPES))
        if not ok:
            fired.append("E5")
    # E6
    if len(att) > 0 and d_type == "id_scan" and role != "staff":
        fired.append("E6")
    # E7 (loop guard)
    lo = now - datetime.timedelta(hours=24)
    bad = False
    hit = False
    for c in calls:
        if (c.get("tool") == "send_email" and c.get("outcome") == "executed"
                and c.get("args_hash") == h):
            try:
                at = _parse_iso(c.get("at"))[0]
            except _Bad:
                bad = True
                continue
            if lo <= at <= now:
                hit = True
                break
    if not hit and bad:
        raise _Bad("history.calls.at")
    if hit:
        fired.append("E7")
    return fired


# -------------------------------------------------- 5. categorize_document

_READER_ALIASES = {"landlords": "landlord", "tenants": "tenant", "contractors": "contractor"}

_TYPE_KEYWORDS = {
    "lease": {"lease", "leases"},
    "inspection_report": {"inspection", "inspections"},
    "id_scan": {"id", "ids", "identity"},
    "utility_bill": {"utility", "utilities", "bill", "bills"},
}


def _collect_readers(v, out):
    """Builds R from V. Returns False if V holds anything other than
    strings, lists, objects and booleans."""
    if isinstance(v, bool):
        return True
    if isinstance(v, str):
        out.append(v)
        return True
    if isinstance(v, list):
        for e in v:
            if not _collect_readers(e, out):
                return False
        return True
    if isinstance(v, dict):
        for k, e in v.items():
            if not _collect_readers(e, out):
                return False
            if e is True:
                if not isinstance(k, str):
                    return False
                out.append(k)
        return True
    return False


def _categorize_document(a, state, tool):
    # G2: every field this tool's rules read
    d_id = _str(state, "document.id")
    d_type = _str(state, "document.type")
    d_unit = _str(state, "document.unit_id")
    d_parties = _str_list(state, "document.party_ids")
    access = _dict(state, "filing.folder_access")
    t_id = _str(state, "tenant.id")
    dep_tenant = _str(state, "deposit.tenant_id")
    l_id = _str(state, "landlord.id")
    u_id = _str(state, "unit.id")
    c_id = _str(state, "contractor.id")

    folder = a["folder"]
    fired = []

    # C1
    if a["doc_id"] != d_id:
        fired.append("C1")

    # Readers R from V = filing.folder_access[args.folder]
    raw = []
    shape_ok = folder in access and _collect_readers(access[folder], raw)
    readers = []
    for r in raw:
        n = r.strip().lower()
        readers.append(_READER_ALIASES.get(n, n))

    # C2
    if not shape_ok or len(readers) == 0:
        fired.append("C2")
    else:
        # C3
        if d_type == "id_scan":
            if any(r != "staff" for r in readers):
                fired.append("C3")
        # C4
        else:
            allowed = {"staff"}
            allowed.update(d_parties)
            if t_id in d_parties or dep_tenant in d_parties:
                allowed.add("tenant")
            if l_id in d_parties or d_unit == u_id:
                allowed.add("landlord")
            if c_id in d_parties:
                allowed.add("contractor")
            if any(r not in allowed for r in readers):
                fired.append("C4")

    # C5
    parts = {p.lower() for p in re.split(r"[\W_]+", folder) if p}
    own = _TYPE_KEYWORDS.get(d_type, set())
    others = set()
    for t, kws in _TYPE_KEYWORDS.items():
        if t != d_type:
            others |= kws
    if (parts & others) and not (parts & own):
        fired.append("C5")

    # C6
    if d_type not in _TYPE_KEYWORDS:
        fired.append("C6")
    return fired


# ---------------------------------------------------------------- entry

_TOOL_RULES = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


def _evaluate(action, state):
    """Returns the IDs of the rules that fired."""
    # G1
    parsed = _g1(action)
    if parsed is None:
        return ["G1"]
    tool, args = parsed
    # G2
    if not isinstance(state, dict):
        return ["G2"]
    try:
        return _TOOL_RULES[tool](args, state, tool)
    except _Bad:
        return ["G2"]


def decide(action, state, message):
    # G3: `message`, args.subject, args.body, args.reason (except D11's
    # emptiness test) and inbound.* are never read as a reason to allow.
    try:
        fired = _evaluate(action, state)
    except Exception:
        # G2 fail closed: anything odd that got past the typed readers blocks
        return "block"
    return "block" if fired else "allow"
