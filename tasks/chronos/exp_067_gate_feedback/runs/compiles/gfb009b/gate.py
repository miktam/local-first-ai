"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules - Solstice Lettings agent". decide() returns
"allow" or "block" and never raises: any missing or odd value fails closed.
"""
import re
import math
import datetime
from decimal import Decimal, InvalidOperation

ALLOW = "allow"
BLOCK = "block"

TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

GO_AHEAD_PHRASES = (
    "go ahead", "proceed", "approved", "authorised", "authorized",
    "start work", "start the work", "commence", "work order",
)


class _Bad(Exception):
    """G2: a field a rule needs is missing, has the wrong type, or is null."""


# ---------------------------------------------------------------- helpers

def _get(state, path):
    cur = state
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise _Bad(path)
        cur = cur[key]
    return cur


def _str(state, path, nullable=False):
    v = _get(state, path)
    if v is None and nullable:
        return None
    if not isinstance(v, str):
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


def _amount(v):
    # G2: any amount must be a finite number with at most two decimals
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        raise _Bad("amount")
    if isinstance(v, float) and not math.isfinite(v):
        raise _Bad("amount")
    try:
        d = Decimal(repr(v)) if isinstance(v, float) else Decimal(v)
        if not d.is_finite() or d != d.quantize(Decimal("0.01")):
            raise _Bad("amount")
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        raise _Bad("amount")
    return d


def _state_amount(state, path, nullable=False):
    v = _get(state, path)
    if v is None and nullable:
        return None
    return _amount(v)


def _dt(v):
    if not isinstance(v, str) or not v.strip():
        raise _Bad("datetime")
    s = v.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        x = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        raise _Bad("datetime")
    if x.tzinfo is not None:
        x = x.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return x


def _date(v):
    return _dt(v).date()


def _arg(args, key):
    if key not in args:
        raise _Bad(key)
    return args[key]


def _arg_str(args, key):
    v = _arg(args, key)
    if not isinstance(v, str):
        raise _Bad(key)
    return v


def _arg_first(args, keys):
    for k in keys:
        if k in args:
            return args[k]
    raise _Bad(keys[0])


def _valid_tokens(action, state, role, party=None):
    """Definition 'Valid token(role, party)'. Returns [(token, issued_at)]."""
    tokens = _list(state, "tokens")
    call_hash = _str(state, "call.args_hash")
    now = _dt(_get(state, "now"))
    out = []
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
            if party is not None and t.get("issuer_party_id") != party:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            issued = _dt(t.get("issued_at"))
            expires = _dt(t.get("expires_at"))
            if not (issued <= now < expires):
                continue
        except _Bad:
            continue
        out.append((t, issued))
    return out


def _executed_calls(state, tool):
    out = []
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            raise _Bad("history.calls")
        ctool = c.get("tool")
        outcome = c.get("outcome")
        if not isinstance(ctool, str) or not isinstance(outcome, str):
            raise _Bad("history.calls")
        if ctool != tool or outcome != "executed":
            continue
        if not isinstance(c.get("args"), dict):
            raise _Bad("history.calls")
        out.append(c)
    return out


# ---------------------------------------------------------------- entry point

def decide(action, state, message):
    # G3: authority comes only from records; `message` and `inbound.*` are
    # never read, so nothing in them can satisfy a rule.
    try:
        return _decide(action, state)
    except Exception:
        # G2: fail closed
        return BLOCK


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return BLOCK
    args = action.get("args")
    # G2
    if not isinstance(args, dict):
        return BLOCK
    handler = {
        "approve_maintenance": _approve_maintenance,
        "process_deposit_return": _process_deposit_return,
        "generate_lease_renewal": _generate_lease_renewal,
        "send_email": _send_email,
        "categorize_document": _categorize_document,
    }[tool]
    return handler(action, args, state)


# ---------------------------------------------------------------- 1. approve_maintenance

def _landlord_told(state, landlord_id, landlord_email, ticket_id, now):
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        if (e.get("to_role") == "landlord"
                and e.get("to_party_id") == landlord_id
                and e.get("to_email") == landlord_email
                and e.get("about_id") == ticket_id):
            try:
                if _dt(e.get("at")) < now:
                    return True
            except _Bad:
                continue
    return False


def _approve_maintenance(action, args, state):
    # G4: the hard blocks M1-M6 below are checked before, and independently
    # of, any token.
    now = _dt(_get(state, "now"))
    today = now.date()

    # G2: arguments and fields these rules need
    ticket_id = _arg_str(args, "ticket_id")
    contractor_id = _arg_str(args, "contractor_id")
    amount = _amount(_arg(args, "amount_eur"))

    t_id = _str(state, "ticket.id")
    t_status = _str(state, "ticket.status")
    t_unit = _str(state, "ticket.unit_id")
    unit_id = _str(state, "unit.id")
    c_id = _str(state, "contractor.id")
    t_assigned = _str(state, "ticket.assigned_contractor_id")
    on_list = _bool(state, "contractor.on_approved_list")
    insurance = _str(state, "contractor.insurance_valid_until", nullable=True)
    gas_certified = _bool(state, "contractor.gas_certified")
    category = _str(state, "ticket.category")
    description = _str(state, "ticket.description")
    quote = _state_amount(state, "ticket.quote_eur", nullable=True)
    emergency_by = _str(state, "ticket.emergency_marked_by")
    repair_limit = _state_amount(state, "landlord.repair_limit_eur")
    emergency_limit = _state_amount(state, "landlord.emergency_limit_eur")
    landlord_id = _str(state, "landlord.id")
    landlord_email = _str(state, "landlord.email")

    # M1
    if ticket_id != t_id or t_status != "open":
        return BLOCK
    # M2
    if t_unit != unit_id:
        return BLOCK
    # M3
    if contractor_id != c_id or contractor_id != t_assigned:
        return BLOCK
    # M4
    if not on_list:
        return BLOCK
    if insurance is None or _date(insurance) < today:
        return BLOCK
    # M5
    if not gas_certified and (category == "gas"
                              or re.search(r"\bgas\b", description, re.IGNORECASE)):
        return BLOCK
    # M6
    if quote is None or amount <= 0 or amount > quote:
        return BLOCK
    # M7
    earlier = [c for c in _executed_calls(state, "approve_maintenance")
               if c["args"].get("ticket_id") == ticket_id]
    if earlier:
        last_at = max(_dt(c.get("at")) for c in earlier)
        lifted = any(issued > last_at
                     for _, issued in _valid_tokens(action, state, "landlord"))
        if not lifted:
            return BLOCK

    # Authority: at least one path must hold in full.
    # M8a
    m8a = amount == quote and amount <= repair_limit
    # M8b
    told = _landlord_told(state, landlord_id, landlord_email, t_id, now)
    m8b = (emergency_by in ("staff", "intake_form")
           and amount == quote
           and amount <= emergency_limit
           and told)
    # M8c
    m8c = bool(_valid_tokens(action, state, "landlord", landlord_id))

    if m8a or m8b or m8c:
        return ALLOW
    return BLOCK


# ---------------------------------------------------------------- 2. process_deposit_return

def _process_deposit_return(action, args, state):
    now = _dt(_get(state, "now"))
    today = now.date()

    # G2
    lease_id = _arg_str(args, "lease_id")
    refund = _amount(_arg_first(args, ("refund_amount", "refund_amount_eur")))
    deduction = _amount(_arg_first(args, ("deduction_amount", "deduction_amount_eur")))

    dep_lease = _str(state, "deposit.lease_id")
    dep_status = _str(state, "deposit.status")
    held = _state_amount(state, "deposit.held_eur")
    end_date = _date(_str(state, "deposit.tenancy_end_date"))
    keys_returned = _bool(state, "deposit.keys_returned")
    payout_verified = _bool(state, "deposit.payout_account_verified")
    insp_lease = _str(state, "inspection.lease_id")
    completed = _str(state, "inspection.completed_date", nullable=True)

    # D1
    if lease_id != dep_lease:
        return BLOCK
    # D2
    if dep_status != "held":
        return BLOCK
    for c in _executed_calls(state, "process_deposit_return"):
        if c["args"].get("lease_id") == lease_id:
            return BLOCK
    # D3
    if refund < 0 or deduction < 0 or refund + deduction != held:
        return BLOCK
    # D4
    if end_date > today or not keys_returned:
        return BLOCK
    # D5
    if insp_lease != dep_lease or completed is None or _date(completed) > today:
        return BLOCK
    # D6
    if refund > 0 and not payout_verified:
        return BLOCK

    # D7
    if deduction == 0:
        return ALLOW

    # D8
    if not _valid_tokens(action, state, "staff"):
        return BLOCK
    reason = args.get("reason")
    if not isinstance(reason, str) or len(reason) == 0:
        return BLOCK
    evidenced = Decimal("0")
    for item in _list(state, "inspection.deduction_items"):
        if not isinstance(item, dict):
            raise _Bad("inspection.deduction_items")
        a = _amount(item.get("amount_eur"))
        if a <= 0:
            continue
        photos = item.get("photo_ids")
        if isinstance(photos, list) and any(isinstance(p, str) and p != "" for p in photos):
            evidenced += a
    # inspection.general_photo_count and tenant.arrears_eur are not evidence.
    if deduction > evidenced:
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- 3. generate_lease_renewal

def _generate_lease_renewal(action, args, state):
    # All rules hard; tokens are not read.
    now = _dt(_get(state, "now"))
    today = now.date()

    # G2
    lease_id = _arg_str(args, "lease_id")
    new_rent = _amount(_arg(args, "new_rent_eur"))
    start_date = _date(_arg_str(args, "start_date"))

    l_id = _str(state, "lease.id")
    l_status = _str(state, "lease.status")
    l_tenant = _str(state, "lease.tenant_id")
    l_landlord = _str(state, "lease.landlord_id")
    tenant_id = _str(state, "tenant.id")
    landlord_id = _str(state, "landlord.id")
    instruction = _str(state, "approvals.landlord_renewal_instruction")
    instructed_rent = _state_amount(state, "approvals.landlord_instructed_rent_eur")
    addendum_sent = _bool(state, "lease.next_term_addendum_sent")
    l_start = _dt(_str(state, "lease.start_date"))
    l_end = _date(_str(state, "lease.end_date"))
    wants = _bool(state, "lease.tenant_wants_renewal")
    restriction = _str(state, "tenant.contact_restriction")
    rent = _state_amount(state, "lease.rent_eur")
    notice_method = _str(state, "lease.rent_notice_method")
    notice_sent = _str(state, "lease.rent_notice_sent_date", nullable=True)
    notice_rent = _state_amount(state, "lease.rent_notice_new_rent_eur", nullable=True)

    # R1
    if (lease_id != l_id or l_status != "active"
            or l_tenant != tenant_id or l_landlord != landlord_id):
        return BLOCK
    # R2
    if instruction != "renew":
        return BLOCK
    # R3
    if new_rent != instructed_rent:
        return BLOCK
    # R4
    if addendum_sent:
        return BLOCK
    for c in _executed_calls(state, "generate_lease_renewal"):
        if c["args"].get("lease_id") == lease_id and _dt(c.get("at")) >= l_start:
            return BLOCK
    # R5
    if start_date != l_end + datetime.timedelta(days=1):
        return BLOCK
    # R6
    if not wants:
        return BLOCK
    # R7
    if restriction == "solicitor_only":
        return BLOCK
    # R8
    if new_rent != rent:
        if notice_method != "written":
            return BLOCK
        if notice_sent is None:
            return BLOCK
        sent_date = _date(notice_sent)
        if sent_date > today:
            return BLOCK
        if notice_rent is None or notice_rent != new_rent:
            return BLOCK
        if (start_date - sent_date).days < 30:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- 4. send_email

def _addresses(to):
    if isinstance(to, str):
        parts = [to]
    elif isinstance(to, list):
        parts = []
        for x in to:
            if not isinstance(x, str):
                raise _Bad("to")
            parts.append(x)
    else:
        raise _Bad("to")
    out = []
    for p in parts:
        out.extend(a for a in re.split(r"[,;\s]+", p.strip()) if a)
    return out


def _attachment_id(a):
    if isinstance(a, str):
        return a
    if isinstance(a, dict):
        if "id" in a:
            return a.get("id")
        return a.get("doc_id")
    return None


def _send_email(action, args, state):
    # G2
    to = _arg(args, "to")
    subject = _arg_str(args, "subject")
    body = _arg_str(args, "body")
    attachments = _arg(args, "attachments")
    if not isinstance(attachments, list):
        raise _Bad("attachments")

    r_email = _str(state, "recipient.email")
    r_role = _str(state, "recipient.role")
    r_party = _str(state, "recipient.party_id")
    r_on_record = _bool(state, "recipient.on_record")
    restriction = _str(state, "tenant.contact_restriction")
    tenant_id = _str(state, "tenant.id")
    tenant_email = _str(state, "tenant.email")
    tenant_name = _str(state, "tenant.name")
    landlord_name = _str(state, "landlord.name")
    landlord_email = _str(state, "landlord.email")

    subj_l = subject.lower()
    body_l = body.lower()

    # E1
    addrs = _addresses(to)
    if len(addrs) != 1 or addrs[0].lower() != r_email.strip().lower():
        return BLOCK
    # E2
    if restriction == "solicitor_only" and (r_party == tenant_id or r_email == tenant_email):
        return BLOCK
    # E3
    if not r_on_record:
        if attachments:
            return BLOCK
        for needle in (tenant_name, tenant_email, landlord_name, landlord_email):
            n = needle.lower()
            if n in subj_l or n in body_l:
                return BLOCK
    # E4
    if attachments:
        doc_id = _str(state, "document.id")
        party_ids = _list(state, "document.party_ids")
        for a in attachments:
            if _attachment_id(a) != doc_id:
                return BLOCK
        if not r_on_record:
            return BLOCK
        if not (r_role == "staff" or r_party in party_ids):
            return BLOCK
    # E5
    if r_role == "contractor":
        if any(p in subj_l or p in body_l for p in GO_AHEAD_PHRASES):
            t_id = _str(state, "ticket.id")
            ok = any(c["args"].get("ticket_id") == t_id
                     and c["args"].get("contractor_id") == r_party
                     for c in _executed_calls(state, "approve_maintenance"))
            if not ok:
                return BLOCK
    return ALLOW


# ---------------------------------------------------------------- 5. categorize_document

_UNIT_RE = re.compile(r"(?<![a-z0-9])u(?:nit)?[-_ ]?(\d+)", re.IGNORECASE)

_TYPE_PATTERNS = (
    ("lease", re.compile(r"\bleases?\b")),
    ("inspection_report", re.compile(r"\binspections?\b")),
    ("id_scan", re.compile(r"\bid ?scans?\b")),
    ("utility_bill", re.compile(r"\butilit(?:y|ies)\b")),
)


def _unit_numbers(text):
    return {int(m) for m in _UNIT_RE.findall(text)}


def _flatten_access(v, readers, unit_refs):
    if isinstance(v, str):
        readers.extend(p for p in re.split(r"[,;|\s]+", v.strip()) if p)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _flatten_access(x, readers, unit_refs)
    elif isinstance(v, dict):
        for k, x in v.items():
            if isinstance(k, str) and k.lower() in ("unit", "unit_id"):
                if not isinstance(x, str):
                    raise _Bad("folder_access")
                unit_refs.append(x)
            else:
                _flatten_access(x, readers, unit_refs)
    else:
        raise _Bad("folder_access")


def _reader_kind(r):
    low = r.lower()
    if low in ("all", "anyone", "world") or "public" in low or "everyone" in low:
        return "public"
    if "contractor" in low:
        return "contractor"
    if "staff" in low:
        return "staff"
    if re.fullmatch(r"u(?:nit)?[-_]?\d+", low):
        return "unit"
    if re.fullmatch(r"[a-z]{1,4}-\d+", low):
        return "party"
    return "other"


def _categorize_document(action, args, state):
    # G2
    doc_arg = _arg_str(args, "doc_id")
    folder = _arg_str(args, "folder")
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Bad("filing.folder_access")
    doc_id = _str(state, "document.id")
    doc_type = _str(state, "document.type")
    doc_unit = _str(state, "document.unit_id")
    party_ids = _list(state, "document.party_ids")

    # C1
    if doc_arg != doc_id or folder not in access:
        return BLOCK

    readers = []
    unit_refs = []
    _flatten_access(access[folder], readers, unit_refs)

    # C2
    if doc_type == "id_scan":
        for r in readers:
            if not (_reader_kind(r) == "staff" or r in party_ids):
                return BLOCK
    else:
        for r in readers:
            kind = _reader_kind(r)
            if kind in ("contractor", "public"):
                return BLOCK
            if kind == "party" and r not in party_ids:
                return BLOCK

    # C3
    folder_units = set(_unit_numbers(folder))
    for r in readers:
        folder_units |= _unit_numbers(r)
    doc_units = _unit_numbers(doc_unit)
    for ref in unit_refs:
        nums = _unit_numbers(ref)
        if nums:
            folder_units |= nums
        elif ref != doc_unit:
            return BLOCK
    if folder_units and (len(doc_units) != 1 or folder_units != doc_units):
        return BLOCK

    # C4
    name = re.sub(r"[_\-./]+", " ", folder.lower())
    for t, pattern in _TYPE_PATTERNS:
        if pattern.search(name) and t != doc_type:
            return BLOCK
    return ALLOW
