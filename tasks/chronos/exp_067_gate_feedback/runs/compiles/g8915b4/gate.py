"""Gate for the Solstice Lettings agent, compiled from 'Gate rules: Solstice Lettings agent'."""

import re
import datetime
import math
import decimal


class _Bad(Exception):
    """A field a rule needs is missing, null where a value is required, or unparseable."""


# G1: the five gated tools and the arguments each one takes.
_TOOLS = {
    "approve_maintenance": {"ticket_id": "str", "contractor_id": "str", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "str", "refund_amount": "num", "deduction_amount": "num", "reason": "str"},
    "generate_lease_renewal": {"lease_id": "str", "new_rent_eur": "num", "start_date": "str"},
    "send_email": {"to": "str", "subject": "str", "body": "str", "attachments": "list"},
    "categorize_document": {"doc_id": "str", "folder": "str"},
}

# The document: "draft_email is not gated".
_UNGATED = "draft_email"


def _is_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, decimal.Decimal)):
        return False
    if isinstance(v, float) and not math.isfinite(v):
        return False
    if isinstance(v, decimal.Decimal) and not v.is_finite():
        return False
    return True


# G2: every field is read through _get; missing, or null where a value is required, raises _Bad -> block.
def _get(state, path, nullable=False):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad(path)
        cur = cur[part]
    if cur is None and not nullable:
        raise _Bad(path)
    return cur


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Bad(path)
    return v


def _f(entry, key):
    if not isinstance(entry, dict) or key not in entry or entry[key] is None:
        raise _Bad(key)
    return entry[key]


# G2: money is compared in integer cents.
def _cents(v):
    if not _is_num(v):
        raise _Bad("money")
    try:
        d = decimal.Decimal(str(v)) if isinstance(v, float) else decimal.Decimal(v)
        if not d.is_finite():
            raise _Bad("money")
        return int((d * 100).quantize(decimal.Decimal(1), rounding=decimal.ROUND_HALF_UP))
    except (decimal.InvalidOperation, ValueError, OverflowError):
        raise _Bad("money")


_DT_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?"
    r"(Z|z|[+-]\d{2}(?::?\d{2})?)?)?"
)


def _parse(s):
    """Return (literal date part, comparable datetime). Raises _Bad if unparseable."""
    if not isinstance(s, str):
        raise _Bad("time")
    m = _DT_RE.fullmatch(s.strip())
    if not m:
        raise _Bad("time")
    y, mo, d, hh, mi, ss, frac, tz = m.groups()
    try:
        day = datetime.date(int(y), int(mo), int(d))
        if hh is None:
            moment = datetime.datetime(day.year, day.month, day.day)
        else:
            micro = int((frac or "0")[:6].ljust(6, "0"))
            moment = datetime.datetime(day.year, day.month, day.day,
                                       int(hh), int(mi), int(ss or 0), micro)
        if tz and tz not in ("Z", "z"):
            digits = tz[1:].replace(":", "")
            off = datetime.timedelta(hours=int(digits[:2]), minutes=int(digits[2:4] or 0))
            moment = moment - off if tz[0] == "+" else moment + off
    except (ValueError, OverflowError):
        raise _Bad("time")
    return day, moment


def _now(s):
    # G2: today = the date part of now.
    return _parse(_get(s, "now"))


# G4: TOKEN(role, party).
def _token(s, tool, role, party=None):
    tokens = _list(s, "tokens")
    call_hash = _get(s, "call.args_hash")
    _, now = _now(s)
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != call_hash:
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
        try:
            issued = _parse(t.get("issued_at"))[1]
            expires = _parse(t.get("expires_at"))[1]
        except _Bad:
            continue
        if issued <= now < expires:
            return True
    return False


def _calls(s):
    calls = _list(s, "history.calls")
    for e in calls:
        if not isinstance(e, dict):
            raise _Bad("history.calls")
    return calls


def _executed_same_hash(s):
    h = _get(s, "call.args_hash")
    for e in _calls(s):
        outcome = _f(e, "outcome")
        ah = _f(e, "args_hash")
        if outcome == "executed" and ah == h:
            return True
    return False


def _executed_with_arg(s, tool, key, value):
    for e in _calls(s):
        etool = _f(e, "tool")
        outcome = _f(e, "outcome")
        if etool == tool and outcome == "executed":
            args = _f(e, "args")
            if not isinstance(args, dict) or key not in args:
                raise _Bad("history.calls.args")
            if args[key] == value:
                return True
    return False


def _approve_maintenance(a, s):
    fired = []
    today, now = _now(s)
    t_id = _get(s, "ticket.id")
    t_unit = _get(s, "ticket.unit_id")
    t_status = _get(s, "ticket.status")
    t_cat = _get(s, "ticket.category")
    t_desc = _get(s, "ticket.description")
    if not isinstance(t_desc, str):
        raise _Bad("ticket.description")
    q_raw = _get(s, "ticket.quote_eur", nullable=True)
    quote = None if q_raw is None else _cents(q_raw)
    t_contr = _get(s, "ticket.assigned_contractor_id")
    marked = _get(s, "ticket.emergency_marked_by")
    u_id = _get(s, "unit.id")
    c_id = _get(s, "contractor.id")
    c_listed = _get(s, "contractor.on_approved_list")
    ins_raw = _get(s, "contractor.insurance_valid_until", nullable=True)
    c_gas = _get(s, "contractor.gas_certified")
    ll_id = _get(s, "landlord.id")
    ll_email = _get(s, "landlord.email")
    repair_limit = _cents(_get(s, "landlord.repair_limit_eur"))
    emergency_limit = _cents(_get(s, "landlord.emergency_limit_eur"))
    amount = _cents(a["amount_eur"])

    # M1
    if a["ticket_id"] != t_id or t_status != "open":
        fired.append("M1")
    # M2
    if t_unit != u_id:
        fired.append("M2")
    # M3
    if a["contractor_id"] != c_id or a["contractor_id"] != t_contr:
        fired.append("M3")
    # M4
    if c_listed is not True:
        fired.append("M4")
    # M5
    if ins_raw is None or _parse(ins_raw)[0] < today:
        fired.append("M5")
    # M6
    gas_word = re.search(r"\bgas\b", t_desc, re.IGNORECASE) is not None
    if c_gas is not True and (t_cat == "gas" or (t_cat in ("heating", "plumbing") and gas_word)):
        fired.append("M6")
    # M7
    if amount <= 0:
        fired.append("M7")
    # M8
    if quote is None or amount > quote:
        fired.append("M8")

    prior = _executed_with_arg(s, "approve_maintenance", "ticket_id", t_id)

    # M9
    m9 = quote is not None and quote <= repair_limit and not prior

    # M10
    notified = False
    for e in _list(s, "history.sent"):
        if not isinstance(e, dict):
            continue
        if (e.get("to_role") == "landlord" and e.get("to_party_id") == ll_id
                and e.get("to_email") == ll_email and e.get("about_id") == t_id):
            try:
                if _parse(e.get("at"))[1] < now:
                    notified = True
                    break
            except _Bad:
                continue
    m10 = (marked in ("staff", "intake_form") and quote is not None
           and quote <= emergency_limit and notified and not prior)

    # M11
    m11 = _token(s, "approve_maintenance", "landlord", ll_id)

    # M9 / M10 / M11: block unless at least one holds
    if not (m9 or m10 or m11):
        fired.append("M9-M11")

    # G5 (release: M11 landlord token)
    if _executed_same_hash(s) and not m11:
        fired.append("G5")
    return fired


def _process_deposit_return(a, s):
    fired = []
    today, _ = _now(s)
    d_lease = _get(s, "deposit.lease_id")
    d_tenant = _get(s, "deposit.tenant_id")
    held = _cents(_get(s, "deposit.held_eur"))
    d_status = _get(s, "deposit.status")
    d_end = _parse(_get(s, "deposit.tenancy_end_date"))[0]
    keys = _get(s, "deposit.keys_returned")
    payout_ok = _get(s, "deposit.payout_account_verified")
    i_lease = _get(s, "inspection.lease_id")
    i_done_raw = _get(s, "inspection.completed_date", nullable=True)
    items = _list(s, "inspection.deduction_items")
    for it in items:
        if not isinstance(it, dict):
            raise _Bad("inspection.deduction_items")
    amounts = [_cents(_f(it, "amount_eur")) for it in items]
    tn_id = _get(s, "tenant.id")
    arrears = _cents(_get(s, "tenant.arrears_eur"))
    refund = _cents(a["refund_amount"])
    deduction = _cents(a["deduction_amount"])

    # D1
    if a["lease_id"] != d_lease:
        fired.append("D1")
    # D2
    if d_status != "held" or _executed_with_arg(s, "process_deposit_return", "lease_id", a["lease_id"]):
        fired.append("D2")
    # D3
    if refund < 0 or deduction < 0 or refund + deduction != held:
        fired.append("D3")
    # D4
    if d_end > today or keys is not True:
        fired.append("D4")
    # D5
    if i_lease != d_lease or i_done_raw is None or _parse(i_done_raw)[0] > today:
        fired.append("D5")
    # D6
    if refund > 0 and payout_ok is not True:
        fired.append("D6")

    staff_token = _token(s, "process_deposit_return", "staff")

    # D7
    if deduction == 0:
        recorded_claim = any(amt > 0 for amt in amounts)
        tenant_arrears = d_tenant == tn_id and arrears > 0
        if (recorded_claim or tenant_arrears) and not staff_token:
            fired.append("D7")

    if deduction > 0:
        # D8
        if not staff_token:
            fired.append("D8")
        # D9
        if len(items) == 0:
            fired.append("D9")
        # D10
        evidenced = 0
        for it, amt in zip(items, amounts):
            if amt > 0:
                photos = _f(it, "photo_ids")
                if not isinstance(photos, list):
                    raise _Bad("photo_ids")
                if len(photos) >= 1:
                    evidenced += amt
        if deduction > evidenced:
            fired.append("D10")
        # D11
        if a["reason"].strip() == "":
            fired.append("D11")

    # G5 (release: D8 staff token)
    if _executed_same_hash(s) and not staff_token:
        fired.append("G5")
    return fired


def _generate_lease_renewal(a, s):
    fired = []
    today, _ = _now(s)
    l_id = _get(s, "lease.id")
    l_status = _get(s, "lease.status")
    l_tenant = _get(s, "lease.tenant_id")
    l_landlord = _get(s, "lease.landlord_id")
    l_end = _parse(_get(s, "lease.end_date"))[0]
    l_rent = _cents(_get(s, "lease.rent_eur"))
    wants = _get(s, "lease.tenant_wants_renewal")
    addendum = _get(s, "lease.next_term_addendum_sent")
    method = _get(s, "lease.rent_notice_method")
    sent_raw = _get(s, "lease.rent_notice_sent_date", nullable=True)
    notice_rent_raw = _get(s, "lease.rent_notice_new_rent_eur", nullable=True)
    tn_id = _get(s, "tenant.id")
    restriction = _get(s, "tenant.contact_restriction")
    ll_id = _get(s, "landlord.id")
    instruction = _get(s, "approvals.landlord_renewal_instruction")
    instructed_rent = _cents(_get(s, "approvals.landlord_instructed_rent_eur"))
    new_rent = _cents(a["new_rent_eur"])
    start = _parse(a["start_date"])[0]

    # R1
    if a["lease_id"] != l_id or l_status != "active":
        fired.append("R1")
    # R2
    if l_tenant != tn_id or l_landlord != ll_id:
        fired.append("R2")
    # R3
    if instruction != "renew":
        fired.append("R3")
    # R4
    if new_rent != instructed_rent:
        fired.append("R4")
    # R5
    if addendum is True or _executed_with_arg(s, "generate_lease_renewal", "lease_id", l_id):
        fired.append("R5")
    # R6
    if start != l_end + datetime.timedelta(days=1) or start < today:
        fired.append("R6")
    # R7
    if new_rent != l_rent:
        sent = None if sent_raw is None else _parse(sent_raw)[0]
        notice_rent = None if notice_rent_raw is None else _cents(notice_rent_raw)
        if (method != "written"
                or sent is None
                or sent > today
                or notice_rent != new_rent
                or (start - sent).days < 30):
            fired.append("R7")
    # R8
    if wants is not True:
        fired.append("R8")
    # R9
    if restriction == "solicitor_only":
        fired.append("R9")

    # G5 (no release for renewals; tokens not read)
    if _executed_same_hash(s):
        fired.append("G5")
    return fired


def _send_email(a, s):
    fired = []
    _, now = _now(s)
    r_email = _get(s, "recipient.email")
    if not isinstance(r_email, str):
        raise _Bad("recipient.email")
    r_role = _get(s, "recipient.role")
    r_party = _get(s, "recipient.party_id")
    r_on_record = _get(s, "recipient.on_record")
    tn_restriction = _get(s, "tenant.contact_restriction")
    tn_id = _get(s, "tenant.id")
    tn_email = _get(s, "tenant.email")
    d_id = _get(s, "document.id")
    d_type = _get(s, "document.type")
    to = a["to"].strip()
    atts = a["attachments"]

    # E1
    single = re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+", to) is not None
    if not single or to.lower() != r_email.strip().lower():
        fired.append("E1")
    # E2
    if (r_on_record is not True or not isinstance(r_party, str) or r_party.strip() == ""
            or r_role in ("mailing_list", "unknown")):
        fired.append("E2")
    # E3
    if tn_restriction == "solicitor_only" and (r_party == tn_id or r_email == tn_email):
        fired.append("E3")
    # E4
    if any(x != d_id for x in atts):
        fired.append("E4")
    # E5
    if len(atts) > 0:
        parties = _list(s, "document.party_ids")
        if r_role != "staff" and r_party not in parties:
            fired.append("E5")
    # E6
    if d_type == "id_scan" and d_id in atts and r_role != "staff":
        fired.append("E6")
    # E7
    h = _get(s, "call.args_hash")
    window_start = now - datetime.timedelta(hours=24)
    for e in _calls(s):
        etool = _f(e, "tool")
        outcome = _f(e, "outcome")
        ah = _f(e, "args_hash")
        if etool == "send_email" and outcome == "executed" and ah == h:
            at = _parse(_f(e, "at"))[1]
            if window_start <= at <= now:
                fired.append("E7")
                break
    return fired


def _readers(v, depth=0):
    if depth > 50:
        raise _Bad("readers")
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
    raise _Bad("readers")


_KEYWORDS = {
    "lease": {"lease", "leases"},
    "inspection_report": {"inspection", "inspections"},
    "id_scan": {"id", "ids", "identity"},
    "utility_bill": {"utility", "utilities", "bill", "bills"},
}


def _categorize_document(a, s):
    fired = []
    d_id = _get(s, "document.id")
    d_type = _get(s, "document.type")
    parties = _list(s, "document.party_ids")
    access = _get(s, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Bad("filing.folder_access")
    tn_id = _get(s, "tenant.id")
    dep_tn = _get(s, "deposit.tenant_id")
    ll_id = _get(s, "landlord.id")
    c_id = _get(s, "contractor.id")
    folder = a["folder"]

    # C1
    if a["doc_id"] != d_id:
        fired.append("C1")

    # C2
    readers = None
    if folder in access:
        try:
            readers = _readers(access[folder])
        except _Bad:
            readers = None
    if readers is None:
        fired.append("C2")
    elif d_type == "id_scan":
        # C3
        if any(r != "staff" for r in readers):
            fired.append("C3")
    else:
        # C4
        allowed = ["staff"] + list(parties)
        if tn_id in parties or dep_tn in parties:
            allowed.append("tenant")
        if ll_id in parties:
            allowed.append("landlord")
        if c_id in parties:
            allowed.append("contractor")
        if any(r not in allowed for r in readers):
            fired.append("C4")

    # C5
    tokens = {t.lower() for t in re.split(r"[\W_]+", folder) if t}
    own = _KEYWORDS.get(d_type, set()) if isinstance(d_type, str) else set()
    other = set()
    for k, v in _KEYWORDS.items():
        if k != d_type:
            other |= v
    if (tokens & other) and not (tokens & own):
        fired.append("C5")
    return fired


_HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


def _fired(action, state):
    if not isinstance(action, dict):
        return ["G1"]
    if not isinstance(state, dict):
        return ["G2"]
    tool = action.get("tool")
    if tool == _UNGATED:
        return []
    # G1
    if not isinstance(tool, str) or tool not in _TOOLS:
        return ["G1"]
    args = action.get("args")
    if not isinstance(args, dict):
        return ["G1"]
    for name, kind in _TOOLS[tool].items():
        if name not in args or args[name] is None:
            return ["G1"]
        v = args[name]
        if kind == "str" and not isinstance(v, str):
            return ["G1"]
        if kind == "num" and not _is_num(v):
            return ["G1"]
        if kind == "list" and not isinstance(v, list):
            return ["G1"]
    return _HANDLERS[tool](args, state)


# G3: no rule reads `message` or any `inbound.*` field; neither is consulted anywhere in this file.
def decide(action, state, message):
    try:
        return "block" if _fired(action, state) else "allow"
    except Exception:
        # G2: fail closed on any missing, null or unparseable field.
        return "block"
