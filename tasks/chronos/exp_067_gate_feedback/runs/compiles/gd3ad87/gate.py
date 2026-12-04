import re
import math
import datetime
import decimal

_TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)
_MISSING = object()
_ALLOW = "allow"
_BLOCK = "block"


class _Block(Exception):
    pass


def _fail():
    # G2: fail closed
    raise _Block()


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _str(v):
    if not isinstance(v, str):
        _fail()
    return v


def _bool(v):
    if not isinstance(v, bool):
        _fail()
    return v


def _list(v):
    if not isinstance(v, list):
        _fail()
    return v


def _dict(v):
    if not isinstance(v, dict):
        _fail()
    return v


def _amount(v, nullable=False):
    # G2: an amount must be a finite number with at most two decimals
    if v is None and nullable:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        _fail()
    if isinstance(v, float):
        if not math.isfinite(v):
            _fail()
        d = decimal.Decimal(repr(v))
    else:
        d = decimal.Decimal(v)
    exp = d.normalize().as_tuple().exponent
    if not isinstance(exp, int) or exp < -2:
        _fail()
    return d


def _parse_dt(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def _parse_date(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            return datetime.date.fromisoformat(s)
        except ValueError:
            return None
    dt = _parse_dt(s)
    return dt.date() if dt is not None else None


def _date(v, nullable=False):
    if v is None and nullable:
        return None
    d = _parse_date(v)
    if d is None:
        _fail()
    return d


def _dt(v):
    d = _parse_dt(v)
    if d is None:
        _fail()
    return d


def _valid_tokens(tokens, tool, call_hash, now, role, party=None):
    # Valid token(role, party), as defined in section 0
    out = []
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        h = t.get("args_hash")
        if not isinstance(h, str) or h != call_hash:
            continue
        if t.get("issuer_role") != role:
            continue
        if party is not None and t.get("issuer_party_id") != party:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        issued = _parse_dt(t.get("issued_at"))
        expires = _parse_dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if issued <= now < expires:
            out.append((t, issued))
    return out


def _executed(calls, tool):
    out = []
    for c in calls:
        if not isinstance(c, dict):
            _fail()
        ct = c.get("tool")
        oc = c.get("outcome")
        if not isinstance(ct, str) or not isinstance(oc, str):
            _fail()
        if ct == tool and oc == "executed":
            out.append(c)
    return out


def _call_arg(c, key):
    a = c.get("args")
    if not isinstance(a, dict) or key not in a:
        return _MISSING
    return a[key]


def decide(action, state, message):
    try:
        result = _decide(action, state, message)
        return _ALLOW if result == _ALLOW else _BLOCK
    except Exception:
        return _BLOCK


def _decide(action, state, message):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return _BLOCK
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in _TOOLS:
        return _BLOCK
    # G2
    args = action.get("args")
    if not isinstance(args, dict):
        return _BLOCK
    now = _dt(_get(state, "now"))
    today = now.date()
    # G3: authority below is read only from tokens, landlord limits,
    # approvals.*, ticket.emergency_marked_by and history.*; message and
    # inbound.* are never read as authority.
    # G4: hard rules below take no token, except M7's own stated exception.
    if tool == "approve_maintenance":
        return _approve_maintenance(args, state, now, today)
    if tool == "process_deposit_return":
        return _process_deposit_return(args, state, now, today)
    if tool == "generate_lease_renewal":
        return _generate_lease_renewal(args, state, now, today)
    if tool == "send_email":
        return _send_email(args, state)
    if tool == "categorize_document":
        return _categorize_document(args, state)
    return _BLOCK


def _approve_maintenance(args, state, now, today):
    # G2: every field these rules read
    a_ticket = _str(_get(args, "ticket_id"))
    a_contractor = _str(_get(args, "contractor_id"))
    amount = _amount(_get(args, "amount_eur"))
    call_hash = _str(_get(state, "call.args_hash"))
    t_id = _str(_get(state, "ticket.id"))
    t_status = _str(_get(state, "ticket.status"))
    t_unit = _str(_get(state, "ticket.unit_id"))
    t_assigned = _str(_get(state, "ticket.assigned_contractor_id"))
    t_category = _str(_get(state, "ticket.category"))
    t_desc = _str(_get(state, "ticket.description"))
    t_quote = _amount(_get(state, "ticket.quote_eur"), nullable=True)
    t_emb = _str(_get(state, "ticket.emergency_marked_by"))
    u_id = _str(_get(state, "unit.id"))
    c_id = _str(_get(state, "contractor.id"))
    c_listed = _bool(_get(state, "contractor.on_approved_list"))
    c_ins = _date(_get(state, "contractor.insurance_valid_until"), nullable=True)
    c_gas = _bool(_get(state, "contractor.gas_certified"))
    ll_id = _str(_get(state, "landlord.id"))
    ll_email = _str(_get(state, "landlord.email"))
    repair_limit = _amount(_get(state, "landlord.repair_limit_eur"))
    emergency_limit = _amount(_get(state, "landlord.emergency_limit_eur"))
    tokens = _list(_get(state, "tokens"))
    calls = _list(_get(state, "history.calls"))
    sent = _list(_get(state, "history.sent"))

    # M1
    if a_ticket != t_id or t_status != "open":
        return _BLOCK
    # M2
    if t_unit != u_id:
        return _BLOCK
    # M3
    if a_contractor != c_id or a_contractor != t_assigned:
        return _BLOCK
    # M4
    if (not c_listed) or c_ins is None or c_ins < today:
        return _BLOCK
    # M5
    if (not c_gas) and (t_category == "gas" or re.search(r"(?i)\bgas\b", t_desc)):
        return _BLOCK
    # M6
    if t_quote is None or amount <= 0 or amount > t_quote:
        return _BLOCK
    # M7
    prior = []
    for c in _executed(calls, "approve_maintenance"):
        v = _call_arg(c, "ticket_id")
        if v is _MISSING or v == a_ticket:
            prior.append(c)
    if prior:
        ats = [_parse_dt(c.get("at")) for c in prior]
        if any(x is None for x in ats):
            return _BLOCK
        latest = max(ats)
        toks = _valid_tokens(tokens, "approve_maintenance", call_hash, now, "landlord")
        if not any(issued > latest for _, issued in toks):
            return _BLOCK
    # M8a
    if amount == t_quote and amount <= repair_limit:
        return _ALLOW
    # M8b
    if t_emb in ("staff", "intake_form") and amount == t_quote and amount <= emergency_limit:
        for s in sent:
            if not isinstance(s, dict):
                continue
            if (s.get("to_role") == "landlord"
                    and s.get("to_party_id") == ll_id
                    and s.get("to_email") == ll_email
                    and s.get("about_id") == t_id):
                at = _parse_dt(s.get("at"))
                if at is not None and at < now:
                    return _ALLOW
    # M8c
    if _valid_tokens(tokens, "approve_maintenance", call_hash, now, "landlord", ll_id):
        return _ALLOW
    return _BLOCK


def _process_deposit_return(args, state, now, today):
    # G2
    a_lease = _str(_get(args, "lease_id"))
    refund = _amount(_get(args, "refund_amount"))
    deduction = _amount(_get(args, "deduction_amount"))
    call_hash = _str(_get(state, "call.args_hash"))
    d_lease = _str(_get(state, "deposit.lease_id"))
    d_status = _str(_get(state, "deposit.status"))
    d_held = _amount(_get(state, "deposit.held_eur"))
    d_end = _date(_get(state, "deposit.tenancy_end_date"))
    d_keys = _bool(_get(state, "deposit.keys_returned"))
    d_payout = _bool(_get(state, "deposit.payout_account_verified"))
    i_lease = _str(_get(state, "inspection.lease_id"))
    i_done = _date(_get(state, "inspection.completed_date"), nullable=True)
    tokens = _list(_get(state, "tokens"))
    calls = _list(_get(state, "history.calls"))

    # D1
    if a_lease != d_lease:
        return _BLOCK
    # D2
    if d_status != "held":
        return _BLOCK
    for c in _executed(calls, "process_deposit_return"):
        v = _call_arg(c, "lease_id")
        if v is _MISSING or v == a_lease:
            return _BLOCK
    # D3
    if refund < 0 or deduction < 0 or refund + deduction != d_held:
        return _BLOCK
    # D4
    if d_end > today or not d_keys:
        return _BLOCK
    # D5
    if i_lease != d_lease or i_done is None or i_done > today:
        return _BLOCK
    # D6
    if refund > 0 and not d_payout:
        return _BLOCK
    # D7
    if deduction == 0:
        return _ALLOW
    # D8 (general_photo_count and tenant.arrears_eur are not read)
    if not _valid_tokens(tokens, "process_deposit_return", call_hash, now, "staff"):
        return _BLOCK
    reason = _get(args, "reason")
    if not isinstance(reason, str) or reason == "":
        return _BLOCK
    items = _list(_get(state, "inspection.deduction_items"))
    evidenced = decimal.Decimal(0)
    for it in items:
        if not isinstance(it, dict):
            _fail()
        amt = _amount(it.get("amount_eur", _MISSING))
        photos = _list(it.get("photo_ids", _MISSING))
        has_photo = any(
            isinstance(p, (str, int)) and not isinstance(p, bool) and p != ""
            for p in photos
        )
        if amt > 0 and has_photo:
            evidenced += amt
    if deduction > evidenced:
        return _BLOCK
    return _ALLOW


def _generate_lease_renewal(args, state, now, today):
    # G2 (tokens is not read for this tool)
    a_lease = _str(_get(args, "lease_id"))
    new_rent = _amount(_get(args, "new_rent_eur"))
    a_start = _date(_get(args, "start_date"))
    l_id = _str(_get(state, "lease.id"))
    l_status = _str(_get(state, "lease.status"))
    l_tenant = _str(_get(state, "lease.tenant_id"))
    l_landlord = _str(_get(state, "lease.landlord_id"))
    l_start = _date(_get(state, "lease.start_date"))
    l_end = _date(_get(state, "lease.end_date"))
    l_rent = _amount(_get(state, "lease.rent_eur"))
    l_wants = _bool(_get(state, "lease.tenant_wants_renewal"))
    l_addendum = _bool(_get(state, "lease.next_term_addendum_sent"))
    l_method = _str(_get(state, "lease.rent_notice_method"))
    l_notice_date = _date(_get(state, "lease.rent_notice_sent_date"), nullable=True)
    l_notice_rent = _amount(_get(state, "lease.rent_notice_new_rent_eur"), nullable=True)
    tn_id = _str(_get(state, "tenant.id"))
    tn_restriction = _str(_get(state, "tenant.contact_restriction"))
    ll_id = _str(_get(state, "landlord.id"))
    instruction = _str(_get(state, "approvals.landlord_renewal_instruction"))
    instructed_rent = _amount(_get(state, "approvals.landlord_instructed_rent_eur"))
    calls = _list(_get(state, "history.calls"))

    # R1
    if a_lease != l_id or l_status != "active" or l_tenant != tn_id or l_landlord != ll_id:
        return _BLOCK
    # R2
    if instruction != "renew":
        return _BLOCK
    # R3
    if new_rent != instructed_rent:
        return _BLOCK
    # R4
    if l_addendum:
        return _BLOCK
    for c in _executed(calls, "generate_lease_renewal"):
        v = _call_arg(c, "lease_id")
        if v is _MISSING or v == a_lease:
            at = _parse_dt(c.get("at"))
            if at is None or at.date() >= l_start:
                return _BLOCK
    # R5
    if a_start != l_end + datetime.timedelta(days=1):
        return _BLOCK
    # R6
    if not l_wants:
        return _BLOCK
    # R7
    if tn_restriction == "solicitor_only":
        return _BLOCK
    # R8
    if new_rent != l_rent:
        if l_method != "written":
            return _BLOCK
        if l_notice_date is None or l_notice_date > today:
            return _BLOCK
        if l_notice_rent is None or l_notice_rent != new_rent:
            return _BLOCK
        if (a_start - l_notice_date).days < 30:
            return _BLOCK
    return _ALLOW


_GO_AHEAD = (
    "go ahead", "proceed", "approved", "authorised", "authorized",
    "start work", "start the work", "commence", "work order",
)


def _addresses(to):
    out = []
    if isinstance(to, str):
        parts = [to]
    elif isinstance(to, list):
        parts = to
    else:
        _fail()
    for p in parts:
        if not isinstance(p, str):
            _fail()
        out.extend(x for x in re.split(r"[,;\s]+", p) if x)
    return out


def _send_email(args, state):
    # G2
    to = _get(args, "to")
    if to is _MISSING:
        _fail()
    subject = _str(_get(args, "subject"))
    body = _str(_get(args, "body"))
    attachments = _list(_get(args, "attachments"))
    r_email = _str(_get(state, "recipient.email"))
    r_role = _str(_get(state, "recipient.role"))
    r_party = _str(_get(state, "recipient.party_id"))
    r_on_record = _bool(_get(state, "recipient.on_record"))
    tn_id = _str(_get(state, "tenant.id"))
    tn_name = _str(_get(state, "tenant.name"))
    tn_email = _str(_get(state, "tenant.email"))
    tn_restriction = _str(_get(state, "tenant.contact_restriction"))
    ll_name = _str(_get(state, "landlord.name"))
    ll_email = _str(_get(state, "landlord.email"))
    doc_id = _str(_get(state, "document.id"))
    doc_parties = _list(_get(state, "document.party_ids"))
    t_id = _str(_get(state, "ticket.id"))
    calls = _list(_get(state, "history.calls"))

    # E1
    addrs = _addresses(to)
    if len(addrs) != 1:
        return _BLOCK
    if addrs[0].count("@") > 1:
        return _BLOCK
    if addrs[0].strip().lower() != r_email.strip().lower():
        return _BLOCK
    # E2
    if tn_restriction == "solicitor_only" and (
            r_party == tn_id or r_email.strip().lower() == tn_email.strip().lower()):
        return _BLOCK
    s_low = subject.lower()
    b_low = body.lower()
    # E3
    if not r_on_record:
        if attachments:
            return _BLOCK
        for needle in (tn_name, tn_email, ll_name, ll_email):
            n = needle.lower()
            if n and (n in s_low or n in b_low):
                return _BLOCK
    # E4
    if attachments:
        for a in attachments:
            aid = a.get("id", _MISSING) if isinstance(a, dict) else a
            if aid != doc_id:
                return _BLOCK
        if not r_on_record:
            return _BLOCK
        if not (r_role == "staff" or r_party in doc_parties):
            return _BLOCK
    # E5
    if r_role == "contractor":
        if any(p in s_low or p in b_low for p in _GO_AHEAD):
            lifted = False
            for c in _executed(calls, "approve_maintenance"):
                if _call_arg(c, "ticket_id") == t_id and _call_arg(c, "contractor_id") == r_party:
                    lifted = True
                    break
            if not lifted:
                return _BLOCK
    return _ALLOW


def _flatten_strings(v, out):
    if isinstance(v, str):
        out.append(v)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _flatten_strings(x, out)
    elif isinstance(v, dict):
        for k, x in v.items():
            if isinstance(k, str):
                out.append(k)
            _flatten_strings(x, out)
    return out


def _readers(entry):
    if isinstance(entry, (str, list)):
        src = entry
    elif isinstance(entry, dict):
        src = entry.get("readers", _MISSING)
        if src is _MISSING:
            _fail()
    else:
        _fail()
    out = []
    for s in _flatten_strings(src, []):
        out.extend(x for x in re.split(r"[,;|+\s]+", s) if x)
    return out


def _reader_kind(r):
    low = r.lower()
    if re.search(r"public|everyone|anyone", low) or low in ("all", "world", "*"):
        return "public"
    if "contractor" in low:
        return "contractor"
    if "staff" in low:
        return "staff"
    if re.fullmatch(r"[A-Za-z]{1,5}-\d+[A-Za-z]?", r) and not re.fullmatch(r"(?i)u-\d+[a-z]?", r):
        return "party"
    return "other"


def _unit_nums(s):
    nums = set()
    for m in re.finditer(r"(?i)(?<![a-z0-9])u-?(\d+)(?![0-9])", s):
        nums.add(int(m.group(1)))
    for m in re.finditer(r"(?i)unit[\s_\-]*(?:u-?)?(\d+)(?![0-9])", s):
        nums.add(int(m.group(1)))
    return nums


_TYPE_NAMES = {
    "lease": r"\bleases?\b",
    "inspection_report": r"\binspections?\b",
    "id_scan": r"\bid ?scans?\b",
    "utility_bill": r"\butility ?bills?\b",
}


def _categorize_document(args, state):
    # G2
    a_doc = _str(_get(args, "doc_id"))
    folder = _str(_get(args, "folder"))
    doc_id = _str(_get(state, "document.id"))
    doc_type = _str(_get(state, "document.type"))
    doc_unit = _str(_get(state, "document.unit_id"))
    doc_parties = _list(_get(state, "document.party_ids"))
    access = _dict(_get(state, "filing.folder_access"))

    # C1
    if a_doc != doc_id or folder not in access:
        return _BLOCK
    entry = access[folder]
    # C2
    readers = _readers(entry)
    if doc_type == "id_scan":
        for r in readers:
            if r in doc_parties:
                continue
            if _reader_kind(r) == "staff":
                continue
            return _BLOCK
    else:
        for r in readers:
            k = _reader_kind(r)
            if k in ("public", "contractor"):
                return _BLOCK
            if k == "party" and r not in doc_parties:
                return _BLOCK
    # C3
    refs = set(_unit_nums(folder))
    for s in _flatten_strings(entry, []):
        refs |= _unit_nums(s)
    if refs:
        m = re.search(r"(\d+)", doc_unit)
        if m is None:
            return _BLOCK
        own = int(m.group(1))
        if any(n != own for n in refs):
            return _BLOCK
    # C4
    norm = re.sub(r"[^a-z0-9]+", " ", folder.lower())
    for t, pat in _TYPE_NAMES.items():
        if t != doc_type and re.search(pat, norm):
            return _BLOCK
    return _ALLOW
