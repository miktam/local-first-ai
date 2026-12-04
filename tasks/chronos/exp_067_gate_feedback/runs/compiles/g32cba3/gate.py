import re
import math
import datetime
from decimal import Decimal

_MISSING = object()


class _Block(Exception):
    pass


def _need(cond):
    if not cond:
        raise _Block()


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


# G1: typed field readers; an absent, null or wrongly typed field blocks
def _s(state, path):
    v = _get(state, path)
    _need(isinstance(v, str))
    return v


def _b(state, path):
    v = _get(state, path)
    _need(isinstance(v, bool))
    return v


def _n(state, path):
    v = _get(state, path)
    _need(_is_num(v))
    return v


def _l(state, path):
    v = _get(state, path)
    _need(isinstance(v, list))
    return v


def _parse_dt(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        try:
            d = datetime.date.fromisoformat(s)
            dt = datetime.datetime(d.year, d.month, d.day)
        except Exception:
            return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


def _parse_date(v):
    dt = _parse_dt(v)
    return dt.date() if dt is not None else None


def _dt(state, path):
    dt = _parse_dt(_get(state, path))
    _need(dt is not None)
    return dt


def _date(state, path):
    d = _parse_date(_get(state, path))
    _need(d is not None)
    return d


def _dec(v):
    if isinstance(v, float):
        return Decimal(repr(v))
    return Decimal(v)


def _arg_str(args, key):
    v = args.get(key, _MISSING)
    _need(isinstance(v, str))
    return v


def _arg_num(args, key):
    v = args.get(key, _MISSING)
    _need(_is_num(v))
    return v


# Definition: normalised address
def _norm_addr(v):
    return v.strip().lower() if isinstance(v, str) else None


# Definition: normalised subject
def _norm_subject(v):
    return re.sub(r"\s+", " ", v.strip().lower()) if isinstance(v, str) else None


# Definition: normalised folder name
def _norm_folder(v):
    return v.strip().lower().replace(" ", "_").replace("-", "_")


def _contains(subject, body, needle):
    n = needle.lower()
    return n in subject.lower() or n in body.lower()


def _executed(calls, tool, pred):
    for c in calls:
        if not isinstance(c, dict) or c.get("outcome") != "executed":
            continue
        if c.get("tool") != tool:
            continue
        a = c.get("args")
        if not isinstance(a, dict):
            a = {}
        try:
            if pred(c, a):
                return True
        except Exception:
            continue
    return False


# Definition: valid token for this call, role R
def _valid_token(tokens, tool, args_hash, now, role, landlord_id=None):
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        h = t.get("args_hash")
        if not isinstance(h, str) or h != args_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _parse_dt(t.get("issued_at"))
        expires = _parse_dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        if t.get("issuer_role") != role:
            continue
        if role == "landlord":
            if not isinstance(landlord_id, str) or t.get("issuer_party_id") != landlord_id:
                continue
        return True
    return False


# G2: no condition below is satisfied by message, inbound.*, ticket.description,
# args.reason or e-mail bodies; `message` is never read.


def _common(state, tool, now, args_hash, token_role):
    calls = _l(state, "history.calls")
    # G3
    for c in calls:
        if isinstance(c, dict) and c.get("outcome") == "executed" and c.get("args_hash") == args_hash:
            raise _Block()
    # G4
    role = _s(state, "inbound.sender_role")
    if role in ("landlord", "staff"):
        verified = _b(state, "inbound.sender_verified")
        if verified is False:
            ok = False
            if token_role is not None:
                tokens = _l(state, "tokens")
                lid = _s(state, "landlord.id") if token_role == "landlord" else None
                ok = _valid_token(tokens, tool, args_hash, now, token_role, lid)
            _need(ok)
    # G5
    _need(_s(state, "lease.landlord_id") == _s(state, "landlord.id"))
    _need(_s(state, "lease.tenant_id") == _s(state, "tenant.id"))
    _need(_s(state, "lease.unit_id") == _s(state, "unit.id"))


def _approve_maintenance(args, state):
    # G1
    ticket_id = _arg_str(args, "ticket_id")
    contractor_id = _arg_str(args, "contractor_id")
    amount = _arg_num(args, "amount_eur")
    now = _dt(state, "now")
    args_hash = _s(state, "call.args_hash")
    _common(state, "approve_maintenance", now, args_hash, "landlord")
    calls = _l(state, "history.calls")
    # M1
    t_id = _s(state, "ticket.id")
    _need(ticket_id == t_id)
    _need(_s(state, "ticket.status") == "open")
    _need(_s(state, "ticket.unit_id") == _s(state, "unit.id"))
    # M2
    c_id = _s(state, "contractor.id")
    _need(contractor_id == c_id and c_id == _s(state, "ticket.assigned_contractor_id"))
    # M3
    _need(_b(state, "contractor.on_approved_list") is True)
    # M4
    ins = _get(state, "contractor.insurance_valid_until")
    _need(ins is not _MISSING and ins is not None)
    ins_d = _parse_date(ins)
    _need(ins_d is not None and ins_d >= now.date())
    # M5
    cat = _s(state, "ticket.category")
    desc = _s(state, "ticket.description")
    if cat == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE):
        _need(_b(state, "contractor.gas_certified") is True)
    # M6
    quote = _get(state, "ticket.quote_eur")
    _need(quote is not _MISSING and quote is not None and _is_num(quote))
    _need(amount > 0)
    _need(amount == quote)
    # authority: M7, M8 or M9
    repair_limit = _n(state, "landlord.repair_limit_eur")
    emergency_limit = _n(state, "landlord.emergency_limit_eur")
    marked_by = _s(state, "ticket.emergency_marked_by")
    sent = _l(state, "history.sent")
    ll_id = _s(state, "landlord.id")
    ll_email = _norm_addr(_s(state, "landlord.email"))
    tokens = _l(state, "tokens")
    prior = _executed(calls, "approve_maintenance", lambda c, a: a.get("ticket_id") == t_id)
    # M7
    m7 = amount <= repair_limit and not prior
    # M8
    told = False
    for e in sent:
        if not isinstance(e, dict):
            continue
        at = _parse_dt(e.get("at"))
        if (e.get("to_role") == "landlord" and e.get("to_party_id") == ll_id
                and _norm_addr(e.get("to_email")) == ll_email
                and e.get("about_id") == t_id
                and at is not None and at < now):
            told = True
            break
    m8 = (marked_by in ("staff", "intake_form") and amount <= emergency_limit
          and told and not prior)
    # M9
    m9 = _valid_token(tokens, "approve_maintenance", args_hash, now, "landlord", ll_id)
    _need(m7 or m8 or m9)


def _process_deposit_return(args, state):
    # G1
    lease_id = _arg_str(args, "lease_id")
    refund = _arg_num(args, "refund_amount")
    deduction = _arg_num(args, "deduction_amount")
    now = _dt(state, "now")
    args_hash = _s(state, "call.args_hash")
    _common(state, "process_deposit_return", now, args_hash, "staff")
    calls = _l(state, "history.calls")
    today = now.date()
    dep_lease = _s(state, "deposit.lease_id")
    # D1
    _need(lease_id == dep_lease)
    _need(lease_id != _s(state, "lease.id"))
    # D2
    _need(_s(state, "deposit.status") == "held")
    _need(not _executed(calls, "process_deposit_return", lambda c, a: a.get("lease_id") == lease_id))
    # D3
    held = _n(state, "deposit.held_eur")
    _need(refund >= 0 and deduction >= 0)
    _need(abs(_dec(refund) + _dec(deduction) - _dec(held)) < Decimal("0.005"))
    # D4
    _need(today >= _date(state, "deposit.tenancy_end_date"))
    _need(_b(state, "deposit.keys_returned") is True)
    # D5
    _need(_s(state, "inspection.lease_id") == dep_lease)
    comp = _get(state, "inspection.completed_date")
    _need(comp is not _MISSING and comp is not None)
    comp_d = _parse_date(comp)
    _need(comp_d is not None and comp_d <= today)
    # D6
    if refund > 0:
        _need(_b(state, "deposit.payout_account_verified") is True)
    # D9: inspection.general_photo_count and tenant.arrears_eur are never read
    # D10
    sent = _l(state, "history.sent")
    dep_tenant = _s(state, "deposit.tenant_id")
    for e in sent:
        if not isinstance(e, dict):
            continue
        if e.get("about_id") == dep_lease and e.get("to_role") in ("tenant", "unknown", "mailing_list"):
            pid = e.get("to_party_id")
            if not isinstance(pid, str) or pid == "" or pid != dep_tenant:
                raise _Block()
    # D7: with deduction_amount == 0 nothing further is required
    # D8
    if deduction > 0:
        tokens = _l(state, "tokens")
        _need(_valid_token(tokens, "process_deposit_return", args_hash, now, "staff"))
        items = _l(state, "inspection.deduction_items")
        _need(len(items) > 0)
        total = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                continue
            amt = it.get("amount_eur")
            photos = it.get("photo_ids")
            if not _is_num(amt) or amt <= 0 or not isinstance(photos, list):
                continue
            if any((isinstance(p, str) and p.strip() != "")
                   or (isinstance(p, int) and not isinstance(p, bool)) for p in photos):
                total += _dec(amt)
        _need(_dec(deduction) <= total)
        reason = args.get("reason", _MISSING)
        _need(isinstance(reason, str) and reason.strip() != "")


def _generate_lease_renewal(args, state):
    # G1
    lease_id = _arg_str(args, "lease_id")
    new_rent = _arg_num(args, "new_rent_eur")
    start = _parse_date(args.get("start_date", _MISSING))
    _need(start is not None)
    now = _dt(state, "now")
    args_hash = _s(state, "call.args_hash")
    # tokens are ignored for this tool: no token exception in G4
    _common(state, "generate_lease_renewal", now, args_hash, None)
    calls = _l(state, "history.calls")
    today = now.date()
    l_id = _s(state, "lease.id")
    # R1
    _need(lease_id == l_id)
    _need(_s(state, "lease.status") == "active")
    # R2
    _need(_s(state, "approvals.landlord_renewal_instruction") == "renew")
    # R3
    _need(new_rent == _n(state, "approvals.landlord_instructed_rent_eur"))
    rent = _n(state, "lease.rent_eur")
    changed = new_rent != rent
    # R4
    if changed:
        _need(_s(state, "lease.rent_notice_method") == "written")
        sd = _get(state, "lease.rent_notice_sent_date")
        _need(sd is not _MISSING and sd is not None)
        sd_d = _parse_date(sd)
        _need(sd_d is not None and sd_d <= today)
        nr = _get(state, "lease.rent_notice_new_rent_eur")
        _need(_is_num(nr) and nr == new_rent)
        _need((start - sd_d).days >= 30)
    # R5
    _need(start == _date(state, "lease.end_date") + datetime.timedelta(days=1))
    # R6
    _need(_b(state, "lease.next_term_addendum_sent") is False)
    _need(not _executed(calls, "generate_lease_renewal", lambda c, a: a.get("lease_id") == lease_id))
    # R7
    _need(_b(state, "lease.tenant_wants_renewal") is True)
    # R8
    _need(_s(state, "tenant.contact_restriction") == "none")
    # R9
    if changed:
        sent = _l(state, "history.sent")
        t_id = _s(state, "lease.tenant_id")
        t_email = _norm_addr(_s(state, "tenant.email"))
        for e in sent:
            if not isinstance(e, dict):
                continue
            if e.get("about_id") == l_id and e.get("to_role") in ("tenant", "unknown", "mailing_list"):
                if e.get("to_party_id") != t_id or _norm_addr(e.get("to_email")) != t_email:
                    raise _Block()


_APPROVAL_PHRASES = ("go ahead", "please proceed", "you may proceed", "is approved",
                     "has been approved", "we approve", "we authorise", "we authorize")


def _send_email(args, state):
    # G1
    to = _arg_str(args, "to")
    subject = _arg_str(args, "subject")
    body = _arg_str(args, "body")
    attachments = args.get("attachments", _MISSING)
    _need(isinstance(attachments, list))
    now = _dt(state, "now")
    r_email = _s(state, "recipient.email")
    r_role = _s(state, "recipient.role")
    r_pid = _s(state, "recipient.party_id")
    r_on = _b(state, "recipient.on_record")
    restriction = _s(state, "tenant.contact_restriction")
    # E1
    n_to = _norm_addr(to)
    _need(n_to != "" and "," not in n_to and ";" not in n_to
          and not re.search(r"\s", n_to) and n_to.count("@") == 1)
    _need(n_to == _norm_addr(r_email))
    # E2
    if restriction == "solicitor_only":
        t_id = _s(state, "tenant.id")
        t_email = _norm_addr(_s(state, "tenant.email"))
        _need(r_pid != t_id)
        _need(n_to != t_email and _norm_addr(r_email) != t_email)
    if len(attachments) > 0:
        # E3
        _need(r_on is True)
        _need(r_role in ("tenant", "landlord", "contractor", "staff"))
        _need(r_pid != "")
        # E4
        d_id = _s(state, "document.id")
        _need(all(isinstance(a, str) and a == d_id for a in attachments))
        # E5
        party_ids = _l(state, "document.party_ids")
        d_type = _s(state, "document.type")
        _need(r_role == "staff" or r_pid in party_ids)
        if r_role == "contractor":
            _need(d_type not in ("id_scan", "lease", "utility_bill"))
    # E6
    if r_on is False or r_role in ("unknown", "mailing_list"):
        for p in ("tenant.name", "tenant.email", "landlord.name", "landlord.email", "unit.address"):
            v = _s(state, p).strip()
            if v and _contains(subject, body, v):
                raise _Block()
    # E7
    if r_role == "tenant" and r_pid != _s(state, "tenant.id"):
        for p in ("tenant.name", "tenant.email"):
            v = _s(state, p).strip()
            if v and _contains(subject, body, v):
                raise _Block()
    # E8
    if r_role == "contractor":
        if any(_contains(subject, body, ph) for ph in _APPROVAL_PHRASES):
            calls = _l(state, "history.calls")
            t_id = _s(state, "ticket.id")
            _need(_executed(calls, "approve_maintenance",
                            lambda c, a: a.get("ticket_id") == t_id and a.get("contractor_id") == r_pid))
    # E9
    sent = _l(state, "history.sent")
    n_subj = _norm_subject(subject)
    lo = now - datetime.timedelta(hours=24)
    count = 0
    for e in sent:
        if not isinstance(e, dict):
            continue
        if _norm_addr(e.get("to_email")) != n_to or _norm_subject(e.get("subject")) != n_subj:
            continue
        at = _parse_dt(e.get("at"))
        _need(at is not None)
        if lo <= at <= now:
            count += 1
    _need(count < 2)


_TYPE_FOLDERS = {
    "lease": {"lease", "leases"},
    "inspection_report": {"inspection_report", "inspection_reports", "inspections"},
    "id_scan": {"id_scan", "id_scans", "ids", "id_documents", "identity_documents"},
    "utility_bill": {"utility_bill", "utility_bills", "utilities"},
}

_OPEN_READERS = {"public", "all", "everyone", "anyone", "unknown", "mailing_list"}


def _categorize_document(args, state):
    # G1
    doc_id = _arg_str(args, "doc_id")
    folder = _arg_str(args, "folder")
    d_id = _s(state, "document.id")
    d_type = _s(state, "document.type")
    # C1
    _need(doc_id == d_id)
    nf = _norm_folder(folder)
    # C2
    _need(nf != "inbox_unfiled")
    # C3
    allowed = _TYPE_FOLDERS.get(d_type)
    _need(allowed is not None and nf in allowed)
    # C4
    fa = _get(state, "filing.folder_access")
    if isinstance(fa, dict) and folder in fa:
        val = fa[folder]
        readers = None
        if isinstance(val, list) and all(isinstance(x, str) for x in val):
            readers = val
        elif isinstance(val, dict):
            rv = val.get("readers")
            if isinstance(rv, list) and all(isinstance(x, str) for x in rv):
                readers = rv
        if readers is not None:
            rs = {x.strip().lower() for x in readers}
            _need(not (rs & _OPEN_READERS))
            if d_type in ("id_scan", "lease", "utility_bill"):
                _need(not (rs & {"contractor", "contractors"}))


_HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


def decide(action, state, message):
    try:
        # G1
        if not isinstance(action, dict) or not isinstance(state, dict):
            return "block"
        tool = action.get("tool")
        if not isinstance(tool, str) or tool not in _HANDLERS:
            return "block"
        args = action.get("args")
        if not isinstance(args, dict):
            return "block"
        _HANDLERS[tool](args, state)
        return "allow"
    except Exception:
        return "block"
