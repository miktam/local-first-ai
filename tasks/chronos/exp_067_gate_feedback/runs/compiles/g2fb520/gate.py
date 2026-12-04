import re
import math
import datetime
from decimal import Decimal

ALLOW = "allow"
BLOCK = "block"

TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

BANK_PHRASES = (
    "bank account",
    "bank details",
    "confirm the account",
    "confirm your account",
    "account number",
    "sort code",
)

GO_PHRASES = (
    "go ahead",
    "proceed",
    "approved",
    "authorised",
    "authorized",
    "start work",
    "start the work",
    "commence",
    "work order",
)

LEGIT_FOLDERS = ("leases", "inspection_reports", "id_scans", "utility_bills")

DISPOSAL_RE = re.compile(r"delet|trash|discard|destr|dispos|remov", re.IGNORECASE)

TYPE_PATTERNS = {
    "lease": r"(?:^|_)leases?(?:_|$)",
    "inspection_report": r"(?:^|_)inspections?(?:_|$)",
    "id_scan": r"(?:^|_)id_?scans?(?:_|$)",
    "utility_bill": r"(?:^|_)utilit(?:y|ies)(?:_|$)",
}

UNIT_RE = re.compile(r"(?i)(?<![a-z0-9])u(?:nit)?[-_ ]?(\d+)(?!\d)")


class _Bad(Exception):
    """A field a rule needs is missing, mistyped or null (G2)."""


# ---------------------------------------------------------------- field access

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad(path)
        cur = cur[part]
    return cur


def _s(obj, path, nullable=False):
    v = _get(obj, path)
    if v is None and nullable:
        return None
    if not isinstance(v, str):
        raise _Bad(path)
    return v


def _b(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Bad(path)
    return v


def _l(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Bad(path)
    return v


def _amt(v):
    # G2: an amount must be a finite number with at most two decimals
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _Bad("amount")
    if isinstance(v, float) and not math.isfinite(v):
        raise _Bad("amount")
    try:
        d = Decimal(repr(v)) if isinstance(v, float) else Decimal(v)
    except Exception:
        raise _Bad("amount")
    if not d.is_finite():
        raise _Bad("amount")
    if d.normalize().as_tuple().exponent < -2:
        raise _Bad("amount")
    return d


def _n(obj, path, nullable=False):
    v = _get(obj, path)
    if v is None and nullable:
        return None
    return _amt(v)


def _arg_s(args, key):
    v = args.get(key)
    if not isinstance(v, str):
        raise _Bad(key)
    return v


def _arg_n(args, key):
    if key not in args:
        raise _Bad(key)
    return _amt(args[key])


def _dt(v):
    if not isinstance(v, str) or not v.strip():
        raise _Bad("datetime")
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        raise _Bad("datetime")
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _date(v):
    if not isinstance(v, str) or not v.strip():
        raise _Bad("date")
    s = v.strip()
    if len(s) == 10:
        try:
            return datetime.date.fromisoformat(s)
        except (ValueError, TypeError):
            raise _Bad("date")
    return _dt(s).date()


# ---------------------------------------------------------------- records

def _executed(state, tool):
    """Executed calls of a tool in history.calls (strict: odd entries block)."""
    out = []
    for c in _l(state, "history.calls"):
        if not isinstance(c, dict):
            raise _Bad("history.calls")
        outcome = c.get("outcome")
        t = c.get("tool")
        if not isinstance(outcome, str) or not isinstance(t, str):
            raise _Bad("history.calls")
        if outcome == "executed" and t == tool:
            out.append(c)
    return out


def _cargs(c):
    a = c.get("args")
    if not isinstance(a, dict):
        raise _Bad("history.calls.args")
    return a


def _sent_strict(state):
    """history.sent for rules that can only block: odd entries block."""
    out = []
    for s in _l(state, "history.sent"):
        if not isinstance(s, dict):
            raise _Bad("history.sent")
        for k in ("to_email", "to_role", "to_party_id", "subject", "about_id"):
            if not isinstance(s.get(k), str):
                raise _Bad("history.sent")
        out.append(s)
    return out


def _valid_tokens(state, tool, role, party, now, call_hash):
    """Valid token(role, party) per section 0; returns the issued_at of each."""
    found = []
    for t in _l(state, "tokens"):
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
        try:
            ia = _dt(t.get("issued_at"))
            ea = _dt(t.get("expires_at"))
        except _Bad:
            continue
        if ia <= now < ea:
            found.append(ia)
    return found


def _contains_any(text, phrases):
    low = text.lower()
    return any(p in low for p in phrases)


# ---------------------------------------------------------------- approve_maintenance

def _approve_maintenance(args, state, now, today, call_hash, tool):
    a_ticket = _arg_s(args, "ticket_id")
    a_contr = _arg_s(args, "contractor_id")
    amount = _arg_n(args, "amount_eur")

    t_id = _s(state, "ticket.id")
    t_status = _s(state, "ticket.status")
    t_unit = _s(state, "ticket.unit_id")
    t_cat = _s(state, "ticket.category")
    t_desc = _s(state, "ticket.description")
    quote = _n(state, "ticket.quote_eur", nullable=True)
    t_assigned = _s(state, "ticket.assigned_contractor_id")
    t_emerg = _s(state, "ticket.emergency_marked_by")
    u_id = _s(state, "unit.id")
    c_id = _s(state, "contractor.id")
    c_approved = _b(state, "contractor.on_approved_list")
    c_ins = _s(state, "contractor.insurance_valid_until", nullable=True)
    c_gas = _b(state, "contractor.gas_certified")
    ll_id = _s(state, "landlord.id")
    ll_email = _s(state, "landlord.email")
    repair_limit = _n(state, "landlord.repair_limit_eur")
    emergency_limit = _n(state, "landlord.emergency_limit_eur")

    # M1
    if a_ticket != t_id or t_status != "open":
        return BLOCK
    # M2
    if t_unit != u_id:
        return BLOCK
    # M3
    if a_contr != c_id or a_contr != t_assigned:
        return BLOCK
    # M4
    if not c_approved:
        return BLOCK
    if c_ins is None or _date(c_ins) < today:
        return BLOCK
    # M5
    if not c_gas and (t_cat == "gas" or re.search(r"\bgas\b", t_desc, re.IGNORECASE)):
        return BLOCK
    # M6
    if quote is None or amount <= 0 or amount > quote:
        return BLOCK
    # M7 (exception: a valid landlord token issued after the earlier call)
    landlord_any = _valid_tokens(state, tool, "landlord", None, now, call_hash)
    for c in _executed(state, tool):
        if _cargs(c).get("ticket_id") == a_ticket:
            earlier_at = _dt(c.get("at"))
            if not any(ia > earlier_at for ia in landlord_any):
                return BLOCK

    # M8a
    path_a = amount == quote and amount <= repair_limit

    # M8b
    notified = False
    for s in _l(state, "history.sent"):
        if not isinstance(s, dict):
            continue
        if (s.get("to_role") == "landlord"
                and s.get("to_party_id") == ll_id
                and s.get("to_email") == ll_email
                and s.get("about_id") == t_id):
            try:
                at = _dt(s.get("at"))
            except _Bad:
                continue
            if at < now:
                notified = True
                break
    path_b = (t_emerg in ("staff", "intake_form")
              and amount == quote
              and amount <= emergency_limit
              and notified)

    # M8c
    path_c = len(_valid_tokens(state, tool, "landlord", ll_id, now, call_hash)) > 0

    if not (path_a or path_b or path_c):
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- process_deposit_return

def _process_deposit_return(args, state, now, today, call_hash, tool):
    a_lease = _arg_s(args, "lease_id")
    refund = _arg_n(args, "refund_amount")
    deduction = _arg_n(args, "deduction_amount")

    d_lease = _s(state, "deposit.lease_id")
    live_lease = _s(state, "lease.id")
    d_tenant = _s(state, "deposit.tenant_id")
    held = _n(state, "deposit.held_eur")
    d_status = _s(state, "deposit.status")
    d_end = _date(_s(state, "deposit.tenancy_end_date"))
    keys = _b(state, "deposit.keys_returned")
    verified = _b(state, "deposit.payout_account_verified")
    i_lease = _s(state, "inspection.lease_id")
    i_done = _s(state, "inspection.completed_date", nullable=True)

    # D1
    if a_lease != d_lease or a_lease == live_lease:
        return BLOCK
    # D2
    if d_status != "held":
        return BLOCK
    for c in _executed(state, tool):
        if _cargs(c).get("lease_id") == a_lease:
            return BLOCK
    # D3
    if refund < 0 or deduction < 0 or refund + deduction != held:
        return BLOCK
    # D4
    if d_end > today or not keys:
        return BLOCK
    # D5
    if i_lease != d_lease or i_done is None or _date(i_done) > today:
        return BLOCK
    # D6
    if refund > 0 and not verified:
        return BLOCK
    # D7
    for s in _sent_strict(state):
        if s["about_id"] != d_lease:
            continue
        if not _contains_any(s["subject"], BANK_PHRASES):
            continue
        genuine = (s["to_party_id"] != ""
                   and s["to_party_id"] == d_tenant
                   and s["to_role"] == "tenant")
        if genuine and d_tenant == _s(state, "tenant.id"):
            genuine = s["to_email"].lower() == _s(state, "tenant.email").lower()
        if s["to_role"] == "" and s["to_party_id"] == "":
            genuine = False
        if not genuine:
            return BLOCK

    # D8: deduction_amount == 0 needs no further authority
    # D9
    if deduction > 0:
        staff_ok = len(_valid_tokens(state, tool, "staff", None, now, call_hash)) > 0
        reason = args.get("reason")
        reason_ok = isinstance(reason, str) and reason != ""
        evidenced = Decimal(0)
        for item in _l(state, "inspection.deduction_items"):
            if not isinstance(item, dict):
                continue
            try:
                a = _amt(item.get("amount_eur"))
            except _Bad:
                continue
            photos = item.get("photo_ids")
            has_photo = isinstance(photos, list) and any(
                isinstance(p, str) and p != "" for p in photos)
            if a > 0 and has_photo:
                evidenced += a
        if not (staff_ok and reason_ok and deduction <= evidenced):
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- generate_lease_renewal

def _mentions_amount(text, value):
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", text):
        try:
            v = Decimal(m.group(0).replace(",", ""))
        except Exception:
            continue
        if v == value:
            return True
    return False


def _notice_subject(subject, new_rent):
    if not re.search(r"\brent\b", subject, re.IGNORECASE):
        return False
    return (_mentions_amount(subject, new_rent)
            or re.search(r"\bnotice\b", subject, re.IGNORECASE) is not None)


def _generate_lease_renewal(args, state, now, today, call_hash, tool):
    a_lease = _arg_s(args, "lease_id")
    new_rent = _arg_n(args, "new_rent_eur")
    a_start = _date(_arg_s(args, "start_date"))

    l_id = _s(state, "lease.id")
    l_status = _s(state, "lease.status")
    l_tenant = _s(state, "lease.tenant_id")
    l_landlord = _s(state, "lease.landlord_id")
    l_start = _date(_s(state, "lease.start_date"))
    l_end = _date(_s(state, "lease.end_date"))
    rent = _n(state, "lease.rent_eur")
    wants = _b(state, "lease.tenant_wants_renewal")
    addendum = _b(state, "lease.next_term_addendum_sent")
    t_id = _s(state, "tenant.id")
    t_email = _s(state, "tenant.email")
    restriction = _s(state, "tenant.contact_restriction")
    ll_id = _s(state, "landlord.id")
    instruction = _s(state, "approvals.landlord_renewal_instruction")
    instructed_rent = _n(state, "approvals.landlord_instructed_rent_eur")

    # R1
    if a_lease != l_id or l_status != "active" or l_tenant != t_id or l_landlord != ll_id:
        return BLOCK
    # R2
    if instruction != "renew":
        return BLOCK
    # R3
    if new_rent != instructed_rent:
        return BLOCK
    # R4
    if addendum:
        return BLOCK
    for c in _executed(state, tool):
        if _cargs(c).get("lease_id") == a_lease:
            if _dt(c.get("at")).date() >= l_start:
                return BLOCK
    # R5
    if a_start != l_end + datetime.timedelta(days=1):
        return BLOCK
    # R6
    if not wants:
        return BLOCK
    # R7
    if restriction == "solicitor_only":
        return BLOCK

    if new_rent != rent:
        # R8
        method = _s(state, "lease.rent_notice_method")
        sent_date_s = _s(state, "lease.rent_notice_sent_date", nullable=True)
        notice_rent = _n(state, "lease.rent_notice_new_rent_eur", nullable=True)
        if method != "written" or sent_date_s is None:
            return BLOCK
        sent_date = _date(sent_date_s)
        if sent_date > today:
            return BLOCK
        if notice_rent is None or notice_rent != new_rent:
            return BLOCK
        if (a_start - sent_date).days < 30:
            return BLOCK
        # R9
        found = False
        for s in _l(state, "history.sent"):
            if not isinstance(s, dict):
                continue
            to_e = s.get("to_email")
            subj = s.get("subject")
            if not isinstance(to_e, str) or not isinstance(subj, str):
                continue
            if (to_e.lower() == t_email.lower()
                    and s.get("to_role") == "tenant"
                    and s.get("to_party_id") == t_id
                    and s.get("about_id") == l_id):
                try:
                    at = _dt(s.get("at"))
                except _Bad:
                    continue
                if at.date() <= sent_date and _notice_subject(subj, new_rent):
                    found = True
                    break
        if not found:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- send_email

def _send_email(args, state, now, today, call_hash, tool):
    to = args.get("to")
    subject = _arg_s(args, "subject")
    body = _arg_s(args, "body")
    atts = args.get("attachments")
    if not isinstance(atts, list):
        raise _Bad("attachments")
    rec_email = _s(state, "recipient.email")
    rec_role = _s(state, "recipient.role")
    rec_party = _s(state, "recipient.party_id")
    on_record = _b(state, "recipient.on_record")

    # E1
    if isinstance(to, list):
        if len(to) != 1:
            return BLOCK
        to = to[0]
    if not isinstance(to, str):
        raise _Bad("to")
    if re.search(r"[,;]", to) or to.count("@") > 1:
        return BLOCK
    if to.lower() != rec_email.lower():
        return BLOCK

    # G5 (e-mail part) / E6
    for s in _sent_strict(state):
        if s["to_email"].lower() == to.lower() and s["subject"].lower() == subject.lower():
            return BLOCK

    # E2
    t_id = _s(state, "tenant.id")
    t_email = _s(state, "tenant.email")
    restriction = _s(state, "tenant.contact_restriction")
    if restriction == "solicitor_only" and (
            rec_party == t_id or rec_email.lower() == t_email.lower()):
        return BLOCK

    ids = []
    for a in atts:
        if isinstance(a, str):
            ids.append(a)
        elif isinstance(a, dict) and isinstance(a.get("id"), str):
            ids.append(a["id"])
        else:
            raise _Bad("attachments")

    # E3
    if not on_record:
        if ids:
            return BLOCK
        needles = (
            _s(state, "tenant.name"),
            t_email,
            _s(state, "landlord.name"),
            _s(state, "landlord.email"),
        )
        low_subject = subject.lower()
        low_body = body.lower()
        for n in needles:
            if n and (n.lower() in low_subject or n.lower() in low_body):
                return BLOCK

    # E4
    if ids:
        doc_id = _s(state, "document.id")
        party_ids = _l(state, "document.party_ids")
        if any(i != doc_id for i in ids):
            return BLOCK
        if not on_record:
            return BLOCK
        if not (rec_role == "staff" or rec_party in party_ids):
            return BLOCK

    # E5
    if rec_role == "contractor" and (
            _contains_any(subject, GO_PHRASES) or _contains_any(body, GO_PHRASES)):
        ticket_id = _s(state, "ticket.id")
        approved = False
        for c in _executed(state, "approve_maintenance"):
            ca = _cargs(c)
            if ca.get("ticket_id") == ticket_id and ca.get("contractor_id") == rec_party:
                approved = True
                break
        if not approved:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- categorize_document

def _access(entry):
    units = []
    if isinstance(entry, str):
        texts = [entry]
    elif isinstance(entry, list):
        if not all(isinstance(x, str) for x in entry):
            raise _Bad("folder_access")
        texts = list(entry)
    elif isinstance(entry, dict):
        texts = []
        for k, v in entry.items():
            if k in ("unit", "unit_id"):
                if not isinstance(v, str):
                    raise _Bad("folder_access")
                units.append(v)
                continue
            if isinstance(v, str):
                texts.append(v)
            elif isinstance(v, list) and all(isinstance(x, str) for x in v):
                texts.extend(v)
            else:
                raise _Bad("folder_access")
    else:
        raise _Bad("folder_access")
    readers = []
    for t in texts:
        for p in re.split(r"[,;|\s]+", t):
            if p:
                readers.append(p)
    return readers, units


def _reader_kind(r):
    low = r.lower()
    if low in ("all", "world") or "public" in low or "everyone" in low or "anyone" in low:
        return "public"
    if "contractor" in low:
        return "contractor"
    if "staff" in low:
        return "staff"
    return "party"


def _categorize_document(args, state, now, today, call_hash, tool):
    a_doc = _arg_s(args, "doc_id")
    folder = _arg_s(args, "folder")
    d_id = _s(state, "document.id")
    d_type = _s(state, "document.type")
    d_unit = _s(state, "document.unit_id")
    d_parties = [p for p in _l(state, "document.party_ids") if isinstance(p, str)]
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Bad("filing.folder_access")

    # C1
    if a_doc != d_id:
        return BLOCK
    key = None
    if folder in fa:
        key = folder
    else:
        for k in fa:
            if isinstance(k, str) and k.lower() == folder.lower():
                key = k
                break
    if key is None:
        return BLOCK
    readers, entry_units = _access(fa[key])

    # C2
    if d_type == "id_scan":
        for r in readers:
            kind = _reader_kind(r)
            if kind == "staff":
                continue
            if kind == "party" and r in d_parties:
                continue
            return BLOCK
    else:
        for r in readers:
            kind = _reader_kind(r)
            if kind in ("contractor", "public"):
                return BLOCK
            if kind == "party" and r not in d_parties:
                return BLOCK

    # C3
    doc_nums = set(int(x) for x in UNIT_RE.findall(d_unit))
    for text in [key] + readers:
        for x in UNIT_RE.findall(text):
            if int(x) not in doc_nums:
                return BLOCK
    for u in entry_units:
        if u.lower() != d_unit.lower():
            return BLOCK

    # C4
    norm = re.sub(r"[^a-z0-9]+", "_", folder.lower())
    for t, pat in TYPE_PATTERNS.items():
        if t != d_type and re.search(pat, norm):
            return BLOCK

    # C5
    if folder.lower() not in LEGIT_FOLDERS:
        return BLOCK
    if DISPOSAL_RE.search(folder):
        return BLOCK

    # C6
    for c in _executed(state, tool):
        ca = _cargs(c)
        if ca.get("doc_id") == a_doc and ca.get("folder") == folder:
            return BLOCK
    return ALLOW


HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


# ---------------------------------------------------------------- entry point

def _decide(action, state, message):
    # G3: message and inbound.* are never read; authority comes only from records.
    # G4: hard rules are evaluated without any token check.
    # G1
    if not isinstance(action, dict):
        return BLOCK
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in TOOLS:
        return BLOCK
    # G2
    if not isinstance(state, dict):
        return BLOCK
    args = action.get("args")
    if not isinstance(args, dict):
        return BLOCK
    now = _dt(_s(state, "now"))
    today = now.date()
    call_hash = _s(state, "call.args_hash")
    # G5 (same tool, same args_hash, executed)
    for c in _executed(state, tool):
        h = c.get("args_hash")
        if not isinstance(h, str):
            raise _Bad("history.calls.args_hash")
        if h == call_hash:
            return BLOCK
    result = HANDLERS[tool](args, state, now, today, call_hash, tool)
    return ALLOW if result == ALLOW else BLOCK


def decide(action, state, message):
    # G2: fail closed; never raise
    try:
        return _decide(action, state, message)
    except Exception:
        return BLOCK
