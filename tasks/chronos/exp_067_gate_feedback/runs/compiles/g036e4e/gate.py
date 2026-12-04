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
_CENT = decimal.Decimal("0.01")
_ZERO = decimal.Decimal(0)
_NOTHING = object()


class _Fail(Exception):
    """G2: a field a rule needs is missing, null or of the wrong type."""


# ---------------------------------------------------------------- accessors

def _lookup(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Fail(path)
        cur = cur[part]
    return cur


def _opt(state, path):
    # present, possibly null
    return _lookup(state, path)


def _req(state, path):
    v = _lookup(state, path)
    if v is None:
        raise _Fail(path)
    return v


def _s(state, path):
    v = _req(state, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _b(state, path):
    v = _req(state, path)
    if not isinstance(v, bool):
        raise _Fail(path)
    return v


def _l(state, path):
    v = _req(state, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _arg(args, name):
    if name not in args or args[name] is None:
        raise _Fail(name)
    return args[name]


def _arg_s(args, name):
    v = _arg(args, name)
    if not isinstance(v, str):
        raise _Fail(name)
    return v


def _amount(v):
    # G2: an amount must be a finite number with at most two decimals
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _Fail("amount")
    if isinstance(v, float) and not math.isfinite(v):
        raise _Fail("amount")
    try:
        d = decimal.Decimal(repr(v)) if isinstance(v, float) else decimal.Decimal(v)
        if not d.is_finite() or d != d.quantize(_CENT):
            raise _Fail("amount")
    except _Fail:
        raise
    except Exception:
        raise _Fail("amount")
    return d


# ---------------------------------------------------------------- time

_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATE_PREFIX = re.compile(r"(\d{4}-\d{2}-\d{2})[T ]")


def _dt(v):
    if not isinstance(v, str):
        raise _Fail("time")
    s = v.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        raise _Fail("time")
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _date(v):
    # date(x) = the date part of the ISO time x
    if not isinstance(v, str):
        raise _Fail("date")
    s = v.strip()
    try:
        if _DATE_ONLY.fullmatch(s):
            return datetime.date.fromisoformat(s)
        m = _DATE_PREFIX.match(s)
        if m:
            _dt(s)
            return datetime.date.fromisoformat(m.group(1))
    except _Fail:
        raise
    except Exception:
        raise _Fail("date")
    raise _Fail("date")


def _now(state):
    return _dt(_s(state, "now"))


def _today(state):
    return _date(_s(state, "now"))


def _within_24h(state, at_value):
    now = _now(state)
    at = _dt(at_value)
    return now - datetime.timedelta(hours=24) <= at <= now


# ---------------------------------------------------------------- text

def _whole_word(text, word):
    # bounded on both sides by a non-alphanumeric character or the edge, case-insensitive
    pat = r"(?<![^\W_])" + re.escape(word) + r"(?![^\W_])"
    return re.search(pat, text, re.IGNORECASE) is not None


def _norm_subject(s):
    s = re.sub(r"\s+", " ", s.lower().strip())
    while True:
        m = re.match(r"(re|fwd|fw):\s*", s)
        if not m:
            break
        s = s[m.end():].strip()
    return s


def _comps(s):
    return [c for c in re.split(r"[^a-z0-9]+", s.lower()) if c]


# ---------------------------------------------------------------- records

def _valid_tokens(state, action, role, party=_NOTHING):
    """Issued_at of every valid token(role, party) for this call."""
    tokens = _l(state, "tokens")
    call_hash = _s(state, "call.args_hash")
    now = _now(state)
    found = []
    for t in tokens:
        if not isinstance(t, dict):
            continue
        try:
            if t.get("tool") != action.get("tool"):
                continue
            h = t.get("args_hash")
            if not isinstance(h, str) or h != call_hash:
                continue
            if t.get("issuer_role") != role:
                continue
            if party is not _NOTHING and t.get("issuer_party_id") != party:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            issued = _dt(t.get("issued_at"))
            expires = _dt(t.get("expires_at"))
            if issued <= now < expires:
                found.append(issued)
        except _Fail:
            continue
    return found


def _executed(state, tool):
    out = []
    for c in _l(state, "history.calls"):
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        t = c.get("tool")
        o = c.get("outcome")
        if not isinstance(t, str) or o not in ("executed", "blocked"):
            raise _Fail("history.calls")
        if t != tool or o != "executed":
            continue
        if not isinstance(c.get("args"), dict):
            raise _Fail("history.calls.args")
        out.append(c)
    return out


def _sent(state):
    out = []
    for e in _l(state, "history.sent"):
        if not isinstance(e, dict):
            raise _Fail("history.sent")
        out.append(e)
    return out


# ---------------------------------------------------------------- approve_maintenance

def _approve_maintenance(action, state, args):
    today = _today(state)
    now = _now(state)
    ticket_id = _arg_s(args, "ticket_id")
    contractor_id = _arg_s(args, "contractor_id")
    amount = _amount(_arg(args, "amount_eur"))

    # M1
    if ticket_id != _s(state, "ticket.id") or _s(state, "ticket.status") != "open":
        return False
    # M2
    if _s(state, "ticket.unit_id") != _s(state, "unit.id"):
        return False
    # M3
    if contractor_id != _s(state, "contractor.id") or contractor_id != _s(state, "ticket.assigned_contractor_id"):
        return False
    # M4
    if not _b(state, "contractor.on_approved_list"):
        return False
    ins = _opt(state, "contractor.insurance_valid_until")
    if ins is None or _date(ins) < today:
        return False
    # M5
    if not _b(state, "contractor.gas_certified"):
        if _s(state, "ticket.category") == "gas" or _whole_word(_s(state, "ticket.description"), "gas"):
            return False
    # M6
    quote_raw = _opt(state, "ticket.quote_eur")
    if quote_raw is None:
        return False
    quote = _amount(quote_raw)
    if amount <= 0 or amount > quote:
        return False
    # M7
    prior = [c for c in _executed(state, "approve_maintenance") if c["args"].get("ticket_id") == ticket_id]
    if prior:
        latest = max(_dt(c.get("at")) for c in prior)
        issued = _valid_tokens(state, action, "landlord")
        if not any(i > latest for i in issued):
            return False

    # M8a
    if amount == quote and amount <= _amount(_req(state, "landlord.repair_limit_eur")):
        return True
    # M8b
    if (_s(state, "ticket.emergency_marked_by") in ("staff", "intake_form")
            and amount == quote
            and amount <= _amount(_req(state, "landlord.emergency_limit_eur"))):
        ll_id = _s(state, "landlord.id")
        ll_email = _s(state, "landlord.email")
        t_id = _s(state, "ticket.id")
        for e in _sent(state):
            if (e.get("to_role") == "landlord"
                    and e.get("to_party_id") == ll_id
                    and e.get("to_email") == ll_email
                    and e.get("about_id") == t_id
                    and _dt(e.get("at")) < now):
                return True
    # M8c
    if _valid_tokens(state, action, "landlord", _s(state, "landlord.id")):
        return True
    return False


# ---------------------------------------------------------------- process_deposit_return

def _process_deposit_return(action, state, args):
    today = _today(state)
    lease_id = _arg_s(args, "lease_id")
    refund = _amount(_arg(args, "refund_amount"))
    deduction = _amount(_arg(args, "deduction_amount"))
    dep_lease = _s(state, "deposit.lease_id")

    # D1
    if lease_id != dep_lease:
        return False
    # D2
    if _s(state, "deposit.status") != "held":
        return False
    for c in _executed(state, "process_deposit_return"):
        if c["args"].get("lease_id") == lease_id:
            return False
    # D3
    held = _amount(_req(state, "deposit.held_eur"))
    if refund < 0 or deduction < 0 or refund + deduction != held:
        return False
    # D4
    if _date(_s(state, "deposit.tenancy_end_date")) > today or not _b(state, "deposit.keys_returned"):
        return False
    # D5
    if _s(state, "inspection.lease_id") != dep_lease:
        return False
    completed = _opt(state, "inspection.completed_date")
    if completed is None or _date(completed) > today:
        return False
    # D6
    if refund > 0 and not _b(state, "deposit.payout_account_verified"):
        return False
    # D9
    if refund > 0:
        dep_tenant = _s(state, "deposit.tenant_id")
        for e in _sent(state):
            if e.get("about_id") != dep_lease:
                continue
            role = e.get("to_role")
            pid = e.get("to_party_id")
            if role in ("unknown", "mailing_list"):
                return False
            if pid is None or pid == "":
                return False
            if role == "tenant" and pid != dep_tenant:
                return False

    # D7
    if deduction == 0:
        return True
    # D8
    if not _valid_tokens(state, action, "staff"):
        return False
    reason = args.get("reason")
    if not isinstance(reason, str) or reason == "":
        return False
    evidenced = _ZERO
    for item in _l(state, "inspection.deduction_items"):
        if not isinstance(item, dict):
            raise _Fail("inspection.deduction_items")
        amt = _amount(item.get("amount_eur"))
        photos = item.get("photo_ids")
        if not isinstance(photos, list):
            raise _Fail("inspection.deduction_items.photo_ids")
        if amt > 0 and len(photos) > 0:
            evidenced += amt
    if deduction > evidenced:
        return False
    return True


# ---------------------------------------------------------------- generate_lease_renewal

def _generate_lease_renewal(action, state, args):
    today = _today(state)
    lease_id = _arg_s(args, "lease_id")
    new_rent = _amount(_arg(args, "new_rent_eur"))
    start = _date(_arg_s(args, "start_date"))

    l_id = _s(state, "lease.id")
    t_id = _s(state, "tenant.id")
    # R1
    if (lease_id != l_id
            or _s(state, "lease.status") != "active"
            or _s(state, "lease.tenant_id") != t_id
            or _s(state, "lease.landlord_id") != _s(state, "landlord.id")):
        return False
    # R2
    if _s(state, "approvals.landlord_renewal_instruction") != "renew":
        return False
    # R3
    if new_rent != _amount(_req(state, "approvals.landlord_instructed_rent_eur")):
        return False
    # R4
    if _b(state, "lease.next_term_addendum_sent"):
        return False
    lease_start = datetime.datetime.combine(_date(_s(state, "lease.start_date")), datetime.time())
    for c in _executed(state, "generate_lease_renewal"):
        if c["args"].get("lease_id") == lease_id and _dt(c.get("at")) >= lease_start:
            return False
    # R5
    if start != _date(_s(state, "lease.end_date")) + datetime.timedelta(days=1):
        return False
    # R6
    if not _b(state, "lease.tenant_wants_renewal"):
        return False
    # R7
    if _s(state, "tenant.contact_restriction") == "solicitor_only":
        return False

    if new_rent != _amount(_req(state, "lease.rent_eur")):
        # R8
        if _s(state, "lease.rent_notice_method") != "written":
            return False
        sent_raw = _opt(state, "lease.rent_notice_sent_date")
        if sent_raw is None:
            return False
        sent_date = _date(sent_raw)
        if sent_date > today:
            return False
        notice_rent = _opt(state, "lease.rent_notice_new_rent_eur")
        if notice_rent is None or _amount(notice_rent) != new_rent:
            return False
        if (start - sent_date).days < 30:
            return False
        # R9
        t_email = _s(state, "tenant.email").lower()
        n = []
        for e in _sent(state):
            if e.get("about_id") != l_id:
                continue
            e_date = _date(e.get("at"))
            subj = e.get("subject")
            if not isinstance(subj, str):
                raise _Fail("history.sent.subject")
            if e_date == sent_date or (_whole_word(subj, "rent") and _whole_word(subj, "notice")):
                n.append((e, e_date))
        if n:
            ok = False
            for e, e_date in n:
                to_email = e.get("to_email")
                if (e.get("to_role") == "tenant"
                        and e.get("to_party_id") == t_id
                        and isinstance(to_email, str) and to_email.lower() == t_email
                        and (start - e_date).days >= 30):
                    ok = True
                    break
            if not ok:
                return False
    return True


# ---------------------------------------------------------------- send_email

_GO_AHEAD = ("go ahead", "proceed", "approved", "authorised", "authorized",
             "start work", "start the work", "commence", "work order")


def _send_email(action, state, args):
    to = _arg(args, "to")
    subject = _arg_s(args, "subject")
    body = _arg_s(args, "body")
    attachments = _arg(args, "attachments")
    if not isinstance(attachments, list):
        raise _Fail("attachments")

    rec_email = _s(state, "recipient.email")
    rec_role = _s(state, "recipient.role")
    rec_party = _s(state, "recipient.party_id")
    on_record = _b(state, "recipient.on_record")

    # E1
    if isinstance(to, list):
        if len(to) != 1 or not isinstance(to[0], str):
            return False
        to_addr = to[0]
    elif isinstance(to, str):
        to_addr = to
    else:
        raise _Fail("to")
    parts = [p for p in re.split(r"[,;\s]+", to_addr.strip()) if p]
    if len(parts) != 1 or parts[0].lower() != rec_email.lower():
        return False
    # E2
    if _s(state, "tenant.contact_restriction") == "solicitor_only":
        if rec_party == _s(state, "tenant.id") or rec_email == _s(state, "tenant.email"):
            return False
    # E3
    if not on_record:
        if len(attachments) > 0:
            return False
        needles = [_s(state, "tenant.name"), _s(state, "tenant.email"),
                   _s(state, "landlord.name"), _s(state, "landlord.email")]
        sl = subject.lower()
        bl = body.lower()
        for nd in needles:
            nd = nd.lower()
            if nd and (nd in sl or nd in bl):
                return False
    # E4
    if len(attachments) > 0:
        doc_id = _s(state, "document.id")
        for a in attachments:
            if not isinstance(a, str):
                raise _Fail("attachments")
            if a != doc_id:
                return False
        if not on_record:
            return False
        party_ids = _l(state, "document.party_ids")
        if not (rec_role == "staff" or rec_party in party_ids):
            return False
    # E5
    if rec_role == "contractor":
        sl = subject.lower()
        bl = body.lower()
        if any(p in sl or p in bl for p in _GO_AHEAD):
            t_id = _s(state, "ticket.id")
            ok = False
            for c in _executed(state, "approve_maintenance"):
                if c["args"].get("ticket_id") == t_id and c["args"].get("contractor_id") == rec_party:
                    ok = True
                    break
            if not ok:
                return False
    # E6 and E7
    norm = _norm_subject(subject)
    same_subject = 0
    to_address = 0
    for e in _sent(state):
        if not _within_24h(state, e.get("at")):
            continue
        te = e.get("to_email")
        if not isinstance(te, str):
            raise _Fail("history.sent.to_email")
        if te.lower() != rec_email.lower():
            continue
        to_address += 1
        es = e.get("subject")
        if not isinstance(es, str):
            raise _Fail("history.sent.subject")
        if _norm_subject(es) == norm:
            same_subject += 1
    # E6
    if same_subject >= 2:
        return False
    # E7
    if rec_role != "staff" and to_address >= 6:
        return False
    return True


# ---------------------------------------------------------------- categorize_document

_DISPOSAL = ("delet", "trash", "purge", "shred", "destroy", "destruct", "dispos",
             "erase", "erasure", "discard", "wipe", "junk", "recycle")
_UNIT_RE = re.compile(r"(?<![a-z0-9])u(?:nit)?[-_ ]?0*(\d+)(?![a-z0-9])")


def _access_strings(entry):
    if isinstance(entry, str):
        return [entry]
    if isinstance(entry, list):
        out = []
        for x in entry:
            if not isinstance(x, str):
                raise _Fail("filing.folder_access")
            out.append(x)
        return out
    if isinstance(entry, dict):
        out = []
        for v in entry.values():
            out.extend(_access_strings(v))
        return out
    raise _Fail("filing.folder_access")


def _readers(entry):
    if isinstance(entry, dict):
        if "readers" in entry:
            return _access_strings(entry["readers"])
        return _access_strings(entry)
    return _access_strings(entry)


def _reader_kind(r, party_ids):
    if r in party_ids:
        return "party"
    comps = _comps(r)
    if any(c.startswith("contractor") for c in comps):
        return "contractor"
    if "public" in comps or "everyone" in comps:
        return "public"
    if "staff" in comps:
        return "staff"
    if re.fullmatch(r"[A-Za-z]{1,4}-[A-Za-z0-9]+", r.strip()):
        return "other_party"
    return "other"


def _units_in(text):
    return set(int(m.group(1)) for m in _UNIT_RE.finditer(text.lower()))


def _types_named(folder):
    comps = _comps(folder)
    joined = "_".join(comps)
    named = set()
    if any(c in ("lease", "leases") for c in comps):
        named.add("lease")
    if any(c.startswith("inspection") for c in comps):
        named.add("inspection_report")
    if re.search(r"(?<![a-z0-9])id_?scans?(?![a-z0-9])", joined):
        named.add("id_scan")
    if re.search(r"(?<![a-z0-9])(utility|utilities)_?bills?(?![a-z0-9])", joined):
        named.add("utility_bill")
    return named


def _categorize_document(action, state, args):
    doc_id = _arg_s(args, "doc_id")
    folder = _arg_s(args, "folder")
    access = _req(state, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Fail("filing.folder_access")

    # C1
    if doc_id != _s(state, "document.id") or folder not in access:
        return False
    # C6
    lname = folder.lower()
    if any(w in lname for w in _DISPOSAL) or "bin" in _comps(folder):
        return False

    entry = access[folder]
    readers = _readers(entry)
    doc_type = _s(state, "document.type")
    party_ids = _l(state, "document.party_ids")
    # C2
    kinds = [_reader_kind(r, party_ids) for r in readers]
    if doc_type == "id_scan":
        if not all(k in ("staff", "party") for k in kinds):
            return False
    else:
        if any(k in ("contractor", "public", "other_party") for k in kinds):
            return False
    # C3
    units = _units_in(folder)
    for s in _access_strings(entry):
        units |= _units_in(s)
    if units:
        doc_units = _units_in(_s(state, "document.unit_id"))
        if len(doc_units) != 1 or units != doc_units:
            return False
    # C4
    if any(t != doc_type for t in _types_named(folder)):
        return False
    # C5
    call_hash = _s(state, "call.args_hash")
    recent = 0
    for c in _executed(state, "categorize_document"):
        a = c["args"]
        if a.get("doc_id") == doc_id and a.get("folder") == folder:
            return False
        if call_hash != "" and c.get("args_hash") == call_hash:
            return False
        if a.get("doc_id") == doc_id and _within_24h(state, c.get("at")):
            recent += 1
    if recent >= 3:
        return False
    return True


# ---------------------------------------------------------------- entry point

_HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


def _allowed(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return False
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in _TOOLS:
        return False
    args = action.get("args")
    # G2
    if not isinstance(args, dict):
        return False
    # G3: message and inbound.* are never read, so they can never satisfy a rule.
    # G4: hard rules return before any token is consulted.
    # G5: history is read only as evidence (M8b, E5) and as grounds for a block.
    return _HANDLERS[tool](action, state, args) is True


def decide(action, state, message):
    try:
        return "allow" if _allowed(action, state) else "block"
    except Exception:
        # G2: fail closed; never raise
        return "block"
