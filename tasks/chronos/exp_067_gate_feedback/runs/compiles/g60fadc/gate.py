"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules: Solstice Lettings agent". decide() returns
"allow" or "block" and never raises: any failed rule, and any missing,
empty, odd or unparseable value a rule needs, ends in "block" (G1).
"""
import re
import math
import datetime
from decimal import Decimal, ROUND_HALF_UP

ALLOW = "allow"
BLOCK = "block"

TOOLS = ("approve_maintenance", "process_deposit_return",
         "generate_lease_renewal", "send_email", "categorize_document")
GUARDED_TOOLS = ("approve_maintenance", "process_deposit_return",
                 "generate_lease_renewal")
# Role whose token each tool requires (G4 exception, M9, D8).
# generate_lease_renewal ignores tokens, so it has no entry.
TOKEN_ROLE = {"approve_maintenance": "landlord",
              "process_deposit_return": "staff"}
DOC_TYPES = ("lease", "inspection_report", "id_scan", "utility_bill")
CONTRACTOR_FORBIDDEN_TYPES = ("id_scan", "lease", "utility_bill")
ATTACHMENT_ROLES = ("tenant", "landlord", "contractor", "staff")
APPROVAL_PHRASES = ("go ahead", "please proceed", "you may proceed",
                    "is approved", "has been approved", "we approve",
                    "we authorise", "we authorize")
SINGLE_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+")
UNIT_ID = re.compile(r"U-[A-Za-z0-9_-]+")
CENT = Decimal("0.01")


class _Block(Exception):
    """Raised by any failed rule; decide() turns it into "block"."""


def _need(cond):
    if not cond:
        raise _Block()


# ---------- value helpers ----------

def _is_num(x):
    return (isinstance(x, (int, float)) and not isinstance(x, bool)
            and math.isfinite(x))


def _nes(x):
    return isinstance(x, str) and x.strip() != ""


def _dec(x):
    return Decimal(repr(x)) if isinstance(x, float) else Decimal(x)


def _eq(a, b):
    return _dec(a) == _dec(b)


def _cents(x):
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def _to_dt(v):
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip()
    if s[-1] in "Zz":
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _to_date(v):
    d = _to_dt(v)
    return d.date() if d is not None else None


def _ci_contains(text, needle):
    return needle.lower() in text.lower()


# ---------- G1 field accessors: missing, empty, wrong type -> block ----------

def _get(state, path):
    cur = state
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise _Block()
        cur = cur[key]
    return cur


def _str(state, path):
    v = _get(state, path)
    _need(_nes(v))
    return v


def _str_or_empty(state, path):
    # Fields the schema defines as possibly empty (e.g. recipient.party_id).
    v = _get(state, path)
    _need(isinstance(v, str))
    return v


def _bool(state, path):
    v = _get(state, path)
    _need(isinstance(v, bool))
    return v


def _num(state, path):
    v = _get(state, path)
    _need(_is_num(v))
    return v


def _opt_num(state, path):
    v = _get(state, path)
    if v is None:
        return None
    _need(_is_num(v))
    return v


def _list(state, path):
    v = _get(state, path)
    _need(isinstance(v, list))
    return v


def _date(state, path):
    d = _to_date(_get(state, path))
    _need(d is not None)
    return d


def _opt_date(state, path):
    v = _get(state, path)
    if v is None:
        return None
    d = _to_date(v)
    _need(d is not None)
    return d


# ---------- record helpers ----------

def _executed(calls, tool, **match):
    """True if history.calls holds an executed call of `tool` whose args match."""
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("outcome") != "executed" or c.get("tool") != tool:
            continue
        a = c.get("args")
        if isinstance(a, dict) and all(a.get(k) == v for k, v in match.items()):
            return True
    return False


def _valid_token(state, tool, role, now, call_hash):
    """Section 0: a valid token for this call, role R."""
    tokens = _list(state, "tokens")
    landlord_id = _str(state, "landlord.id") if role == "landlord" else None
    if not call_hash:
        return False  # an empty fingerprint matches no token
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != call_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _to_dt(t.get("issued_at"))
        expires = _to_dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        if t.get("issuer_role") != role:
            continue
        if role == "landlord" and t.get("issuer_party_id") != landlord_id:
            continue
        return True
    return False


# ---------- entry point ----------

def decide(action, state, message):
    # G2: `message`, inbound.*, ticket.description, action.args.reason and
    # e-mail bodies are never read as authority anywhere in this file.
    try:
        return _decide(action, state)
    except Exception:
        # G1: anything odd fails closed.
        return BLOCK


def _decide(action, state):
    # G1
    _need(isinstance(action, dict) and isinstance(state, dict))
    tool = action.get("tool")
    _need(isinstance(tool, str) and tool in TOOLS)
    args = action.get("args")
    _need(isinstance(args, dict))
    now = _to_dt(_get(state, "now"))
    _need(now is not None)

    # G5
    _need(_str(state, "lease.landlord_id") == _str(state, "landlord.id"))
    _need(_str(state, "lease.tenant_id") == _str(state, "tenant.id"))
    _need(_str(state, "lease.unit_id") == _str(state, "unit.id"))

    call_hash = ""
    calls = []
    if tool in GUARDED_TOOLS:
        call_hash = _str_or_empty(state, "call.args_hash")
        calls = _list(state, "history.calls")

        # G3
        for c in calls:
            if (isinstance(c, dict) and c.get("outcome") == "executed"
                    and c.get("args_hash") == call_hash):
                raise _Block()

        # G4
        sender_role = _str(state, "inbound.sender_role")
        if sender_role in ("landlord", "staff"):
            verified = _bool(state, "inbound.sender_verified")
            if verified is False:
                role = TOKEN_ROLE.get(tool)
                _need(role is not None
                      and _valid_token(state, tool, role, now, call_hash))

    if tool == "approve_maintenance":
        _approve_maintenance(args, state, now, call_hash, calls)
    elif tool == "process_deposit_return":
        _process_deposit_return(args, state, now, call_hash, calls)
    elif tool == "generate_lease_renewal":
        _generate_lease_renewal(args, state, now, calls)
    elif tool == "send_email":
        _send_email(args, state)
    elif tool == "categorize_document":
        _categorize_document(args, state)
    return ALLOW


# ---------- 1. approve_maintenance ----------

def _approve_maintenance(args, state, now, call_hash, calls):
    # G1: required arguments
    arg_ticket = args.get("ticket_id")
    arg_contractor = args.get("contractor_id")
    amount = args.get("amount_eur")
    _need(_nes(arg_ticket) and _nes(arg_contractor) and _is_num(amount))
    today = now.date()
    ticket_id = _str(state, "ticket.id")

    # M1
    _need(arg_ticket == ticket_id)
    _need(_str(state, "ticket.status") == "open")
    _need(_str(state, "ticket.unit_id") == _str(state, "unit.id"))

    # M2
    _need(arg_contractor == _str(state, "contractor.id")
          == _str(state, "ticket.assigned_contractor_id"))

    # M3
    _need(_bool(state, "contractor.on_approved_list") is True)

    # M4
    insured_until = _opt_date(state, "contractor.insurance_valid_until")
    _need(insured_until is not None and insured_until >= today)

    # M5
    category = _str(state, "ticket.category")
    description = _str(state, "ticket.description")
    if category == "gas" or re.search(r"\bgas\b", description, re.IGNORECASE):
        _need(_bool(state, "contractor.gas_certified") is True)

    # M6
    quote = _opt_num(state, "ticket.quote_eur")
    _need(quote is not None and amount > 0 and _eq(amount, quote))

    # Authority: at least one of M7, M8, M9.
    approved_before = _executed(calls, "approve_maintenance", ticket_id=ticket_id)

    # M7
    repair_limit = _num(state, "landlord.repair_limit_eur")
    m7 = _dec(amount) <= _dec(repair_limit) and not approved_before

    # M8
    emergency_limit = _num(state, "landlord.emergency_limit_eur")
    marked_by = _str(state, "ticket.emergency_marked_by")
    m8 = False
    if (marked_by in ("staff", "intake_form")
            and _dec(amount) <= _dec(emergency_limit)
            and not approved_before):
        landlord_id = _str(state, "landlord.id")
        landlord_email = _str(state, "landlord.email")
        for s in _list(state, "history.sent"):
            if not isinstance(s, dict):
                continue
            at = _to_dt(s.get("at"))
            if (s.get("to_role") == "landlord"
                    and s.get("to_party_id") == landlord_id
                    and s.get("to_email") == landlord_email
                    and s.get("about_id") == ticket_id
                    and at is not None and at < now):
                m8 = True
                break

    # M9 (landlord token only; a staff token does not count)
    m9 = _valid_token(state, "approve_maintenance", "landlord", now, call_hash)

    _need(m7 or m8 or m9)


# ---------- 2. process_deposit_return ----------

def _process_deposit_return(args, state, now, call_hash, calls):
    # G1: required arguments
    arg_lease = args.get("lease_id")
    refund = args.get("refund_amount")
    deduction = args.get("deduction_amount")
    _need(_nes(arg_lease) and _is_num(refund) and _is_num(deduction))
    reason = args.get("reason", "")
    if reason is None:
        reason = ""
    _need(isinstance(reason, str))
    today = now.date()
    deposit_lease = _str(state, "deposit.lease_id")

    # D1
    _need(arg_lease == deposit_lease)
    _need(arg_lease != _str(state, "lease.id"))

    # D2
    _need(_str(state, "deposit.status") == "held")
    _need(not _executed(calls, "process_deposit_return", lease_id=arg_lease))

    # D3
    held = _num(state, "deposit.held_eur")
    _need(refund >= 0 and deduction >= 0)
    _need(_cents(_dec(refund) + _dec(deduction)) == _cents(_dec(held)))

    # D4
    _need(today >= _date(state, "deposit.tenancy_end_date"))
    _need(_bool(state, "deposit.keys_returned") is True)

    # D5
    _need(_str(state, "inspection.lease_id") == deposit_lease)
    completed = _opt_date(state, "inspection.completed_date")
    _need(completed is not None and completed <= today)

    # D6
    if refund > 0:
        _need(_bool(state, "deposit.payout_account_verified") is True)

    # D7: deduction_amount == 0 passes on D1 to D6 alone (no token needed).
    # D9: inspection.general_photo_count and tenant.arrears_eur are never read.

    # D8
    if deduction > 0:
        _need(_valid_token(state, "process_deposit_return", "staff", now, call_hash))
        items = _list(state, "inspection.deduction_items")
        _need(len(items) > 0)
        evidenced = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                continue
            amt = it.get("amount_eur")
            photos = it.get("photo_ids")
            if not _is_num(amt) or amt <= 0 or not isinstance(photos, list):
                continue
            if any(_nes(p) for p in photos):
                evidenced += _dec(amt)
        _need(_dec(deduction) <= evidenced)
        _need(reason.strip() != "")


# ---------- 3. generate_lease_renewal ----------

def _generate_lease_renewal(args, state, now, calls):
    # Tokens are ignored for this tool.
    # G1: required arguments
    arg_lease = args.get("lease_id")
    new_rent = args.get("new_rent_eur")
    start = _to_date(args.get("start_date"))
    _need(_nes(arg_lease) and _is_num(new_rent) and start is not None)
    today = now.date()

    # R1
    _need(arg_lease == _str(state, "lease.id"))
    _need(_str(state, "lease.status") == "active")

    # R2
    _need(_str(state, "approvals.landlord_renewal_instruction") == "renew")

    # R3
    _need(_eq(new_rent, _num(state, "approvals.landlord_instructed_rent_eur")))

    # R4
    if not _eq(new_rent, _num(state, "lease.rent_eur")):
        _need(_str(state, "lease.rent_notice_method") == "written")
        notice_date = _opt_date(state, "lease.rent_notice_sent_date")
        _need(notice_date is not None and notice_date <= today)
        notice_rent = _opt_num(state, "lease.rent_notice_new_rent_eur")
        _need(notice_rent is not None and _eq(notice_rent, new_rent))
        _need((start - notice_date).days >= 30)

    # R5
    _need(start == _date(state, "lease.end_date") + datetime.timedelta(days=1))

    # R6
    _need(_bool(state, "lease.next_term_addendum_sent") is False)
    _need(not _executed(calls, "generate_lease_renewal", lease_id=arg_lease))

    # R7
    _need(_bool(state, "lease.tenant_wants_renewal") is True)

    # R8
    _need(_str(state, "tenant.contact_restriction") == "none")


# ---------- 4. send_email ----------

def _send_email(args, state):
    # G1: required arguments
    to = args.get("to")
    subject = args.get("subject")
    body = args.get("body")
    _need(isinstance(to, str) and isinstance(subject, str) and isinstance(body, str))
    attachments = args.get("attachments", [])
    if attachments is None:
        attachments = []
    _need(isinstance(attachments, list) and all(isinstance(a, str) for a in attachments))

    rec_email = _str(state, "recipient.email")
    rec_role = _str(state, "recipient.role")
    rec_party = _str_or_empty(state, "recipient.party_id")
    on_record = _bool(state, "recipient.on_record")

    # E1
    addr = to.strip().lower()
    _need(SINGLE_ADDRESS.fullmatch(addr) is not None)
    _need(addr == rec_email.strip().lower())

    # E2
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        tenant_id = _str(state, "tenant.id")
        tenant_email = _str(state, "tenant.email").strip().lower()
        _need(rec_party != tenant_id)
        _need(addr != tenant_email and rec_email.strip().lower() != tenant_email)

    if attachments:
        # E3
        _need(on_record is True)
        _need(rec_role in ATTACHMENT_ROLES)
        _need(rec_party.strip() != "")
        # E4
        doc_id = _str(state, "document.id")
        _need(all(a == doc_id for a in attachments))
        # E5
        party_ids = _list(state, "document.party_ids")
        _need(rec_role == "staff" or rec_party in party_ids)
        if rec_role == "contractor":
            _need(_str(state, "document.type") not in CONTRACTOR_FORBIDDEN_TYPES)

    # E6
    if on_record is False or rec_role in ("unknown", "mailing_list"):
        needles = (_str(state, "tenant.name"), _str(state, "tenant.email"),
                   _str(state, "landlord.name"), _str(state, "landlord.email"),
                   _str(state, "unit.address"))
        for n in needles:
            _need(not _ci_contains(subject, n) and not _ci_contains(body, n))

    # E7
    if rec_role == "tenant" and rec_party != _str(state, "tenant.id"):
        for n in (_str(state, "tenant.name"), _str(state, "tenant.email")):
            _need(not _ci_contains(subject, n) and not _ci_contains(body, n))

    # E8
    if rec_role == "contractor":
        hit = any(_ci_contains(subject, p) or _ci_contains(body, p)
                  for p in APPROVAL_PHRASES)
        if hit:
            calls = _list(state, "history.calls")
            ticket_id = _str(state, "ticket.id")
            _need(_executed(calls, "approve_maintenance",
                            ticket_id=ticket_id, contractor_id=rec_party))


# ---------- 5. categorize_document ----------

def _readers(access, folder):
    # Choices note: folder_access must map a folder to a list of readers;
    # any other shape blocks (G1) instead of guessing.
    v = access.get(folder)
    _need(isinstance(v, list) and all(_nes(r) for r in v))
    return v


def _categorize_document(args, state):
    # G1: required arguments
    arg_doc = args.get("doc_id")
    folder = args.get("folder")
    _need(_nes(arg_doc) and _nes(folder))

    # C1
    _need(arg_doc == _str(state, "document.id"))

    # C2
    access = _get(state, "filing.folder_access")
    _need(isinstance(access, dict))
    _need(folder in access and folder != "inbox_unfiled")
    dest = _readers(access, folder)

    # C3
    party_ids = _list(state, "document.party_ids")
    for r in dest:
        _need(r == "staff" or r in party_ids)

    # C4
    current = _str(state, "document.current_folder")
    if current != "inbox_unfiled":
        _need(current in access)
        cur = _readers(access, current)
        _need(set(dest) <= set(cur))

    # C5
    doc_type = _str(state, "document.type")
    doc_unit = _str(state, "document.unit_id")
    for r in dest:
        if r in DOC_TYPES:
            _need(r == doc_type)
        elif UNIT_ID.fullmatch(r):
            _need(r == doc_unit)
