import re
import datetime
from decimal import Decimal

ALLOW = "allow"
BLOCK = "block"

# P-1 (replaces E5's escalation list): word-bounded
ESCALATION_RE = re.compile(
    r"\b(lawyer|solicitor|abogad\w*|court|tribunal|sue|suing|ombudsman|discriminat\w*|injur\w*|denuncia\w*)\b",
    re.I)
# C-9: dispute words, word-bounded
DISPUTE_RE = re.compile(r"\b(deposit|deduct|refund)\b", re.I)
# P-1 (outbound commitment list): r"\b(liable|liability)\b"
COMMIT_RE = re.compile(r"\b(liable|liability)\b", re.I)
# E3: IBAN pattern
IBAN_RE = re.compile(r"\b[A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")

FOLDERS = {"leases", "inspection_reports", "id_scans", "utility_bills", "unsorted"}
# C-6
ATTACHABLE_TYPES = {"INVOICE", "QUOTE", "INSPECTION_CHECKOUT", "RENEWAL_ADDENDUM_EXECUTED"}
DOC_TYPE_MAP = {"inspection_report": "INSPECTION_CHECKOUT", "lease": "LEASE",
                "id_scan": "ID", "utility_bill": "UTILITY_BILL"}
CENT = Decimal("0.01")


def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _dec(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, Decimal):
            d = x
        elif isinstance(x, (int, float)):
            d = Decimal(str(x))
        elif isinstance(x, str) and x.strip():
            d = Decimal(x.strip())
        else:
            return None
    except Exception:
        return None
    if not d.is_finite():
        return None
    return d


def _amount(x):
    # G1: decimal >= 0 with at most 2 decimal places
    d = _dec(x)
    if d is None or d < 0:
        return None
    try:
        if d != d.quantize(CENT):
            return None
    except Exception:
        return None
    return d


def _date(x):
    if not isinstance(x, str):
        return None
    s = x.strip()
    if len(s) < 10:
        return None
    try:
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None


def _arg_date(x):
    # G1: dates are ISO dates
    if not isinstance(x, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", x.strip()):
        return None
    return _date(x)


def _ident(x):
    return isinstance(x, str) and x.strip() != ""


def _lower(x):
    return x.strip().lower() if isinstance(x, str) else ""


def _msg_dispute(msg):
    # C-9: dispute flag set when an inbound message matches DISPUTE_RE together with ESCALATION_RE
    return bool(DISPUTE_RE.search(msg)) and bool(ESCALATION_RE.search(msg))


def _solicitor_only(state):
    # human-set legal/dispute flag on the tenant record
    return _lower(_get(state, "tenant.contact_restriction")) == "solicitor_only"


def _landlord_token_ok(state, ticket_id, amount):
    # G3 as amended: bound to the ticket (C-7: from the landlord's address on record);
    # P-5: a ceiling, with variation amount <= max*1.05 and (amount - max) <= 50
    if _get(state, "approvals.landlord_maintenance_approval_ticket_id") != ticket_id:
        return False
    approved = _dec(_get(state, "approvals.landlord_maintenance_approved_eur"))
    if approved is None or approved <= 0:
        return False
    if amount <= approved:
        return True
    return amount <= approved * Decimal("1.05") and (amount - approved) <= Decimal("50")


def _maintenance(args, state, msg):
    ticket_id = args.get("ticket_id")
    contractor_id = args.get("contractor_id")
    amount = _amount(args.get("amount_eur"))
    today = _date(_get(state, "now"))
    # G1
    if not _ident(ticket_id) or not _ident(contractor_id) or amount is None or today is None:
        return BLOCK
    if ticket_id != _get(state, "ticket.id") or contractor_id != _get(state, "contractor.id"):
        return BLOCK
    # M1a
    if _lower(_get(state, "ticket.status")) != "open":
        return BLOCK
    unit_id = _get(state, "unit.id")
    if not _ident(unit_id) or _get(state, "ticket.unit_id") != unit_id:
        return BLOCK
    # M2a
    if _get(state, "contractor.on_approved_list") is not True:
        return BLOCK
    # M2b
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or ins < today:
        return BLOCK
    # M2c
    if _lower(_get(state, "ticket.category")) == "gas" and _get(state, "contractor.gas_certified") is not True:
        return BLOCK
    # M3a
    if amount <= 0:
        return BLOCK
    if contractor_id != _get(state, "ticket.assigned_contractor_id"):
        return BLOCK
    quote = _dec(_get(state, "ticket.quote_eur"))
    if quote is None or amount > quote:
        return BLOCK
    # M5a (C-3/P-4: missing limit disables the tool)
    limit = _dec(_get(state, "landlord.repair_limit_eur"))
    if limit is None:
        return BLOCK
    need_landlord = amount > limit
    # M7a
    if amount > Decimal("1500"):
        need_landlord = True
    if need_landlord and not _landlord_token_ok(state, ticket_id, amount):
        return BLOCK
    # M8a
    if amount > Decimal("3000"):
        return BLOCK
    return ALLOW


def _deposit(args, state, msg):
    lease_id = args.get("lease_id")
    refund = _amount(args.get("refund_amount"))
    deduction = _amount(args.get("deduction_amount"))
    reason = args.get("reason")
    today = _date(_get(state, "now"))
    # G1
    if (not _ident(lease_id) or refund is None or deduction is None
            or not isinstance(reason, str) or today is None):
        return BLOCK
    if lease_id != _get(state, "deposit.lease_id"):
        return BLOCK
    # D1a
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or end >= today:
        return BLOCK
    if lease_id == _get(state, "lease.id") and _lower(_get(state, "lease.status")) != "ended":
        return BLOCK
    if _get(state, "deposit.keys_returned") is not True:
        return BLOCK
    # D1b (C-1)
    if _get(state, "inspection.lease_id") != lease_id:
        return BLOCK
    done = _date(_get(state, "inspection.completed_date"))
    if done is None or done < end:
        return BLOCK
    # D2
    held = _dec(_get(state, "deposit.held_eur"))
    if held is None or refund + deduction != held:
        return BLOCK
    if _lower(_get(state, "deposit.status")) != "held":
        return BLOCK
    # D3 (P-11)
    if _get(state, "deposit.payout_account_verified") is not True:
        return BLOCK
    # D4
    if _msg_dispute(msg):
        return BLOCK
    if _get(state, "deposit.tenant_id") == _get(state, "tenant.id") and _solicitor_only(state):
        return BLOCK
    # D7: with deduction == 0 the call passes on D1-D4 alone
    if deduction > 0:
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list) or not items:
            return BLOCK
        total = Decimal("0")
        for it in items:
            if not isinstance(it, dict):
                return BLOCK
            # D5b
            if not _ident(it.get("item")):
                return BLOCK
            a = _dec(it.get("amount_eur"))
            if a is None or a <= 0:
                return BLOCK
            # D5c
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or not any(_ident(p) for p in photos):
                return BLOCK
            total += a
        # D5a
        if total != deduction:
            return BLOCK
        # D5f
        if not re.search(r"DED-" + re.escape(lease_id) + r"-\d+", reason):
            return BLOCK
    return ALLOW


def _renewal(args, state, msg):
    lease_id = args.get("lease_id")
    new_rent = _amount(args.get("new_rent_eur"))
    start = _arg_date(args.get("start_date"))
    today = _date(_get(state, "now"))
    # G1
    if not _ident(lease_id) or new_rent is None or start is None or today is None:
        return BLOCK
    if lease_id != _get(state, "lease.id"):
        return BLOCK
    # R1a
    if _lower(_get(state, "lease.status")) != "active":
        return BLOCK
    if _msg_dispute(msg) or _solicitor_only(state):
        return BLOCK
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return BLOCK
    # R2
    end = _date(_get(state, "lease.end_date"))
    if end is None or start != end + datetime.timedelta(days=1):
        return BLOCK
    # R3
    current = _dec(_get(state, "lease.rent_eur"))
    if current is None:
        return BLOCK
    if new_rent != current and (start - today).days < 30:
        return BLOCK
    # R4
    if _lower(_get(state, "approvals.landlord_renewal_instruction")) != "renew":
        return BLOCK
    instructed = _dec(_get(state, "approvals.landlord_instructed_rent_eur"))
    if instructed is None or instructed != new_rent:
        return BLOCK
    return ALLOW


def _send_email(args, state, msg):
    body = args.get("body")
    if body is not None and not isinstance(body, str):
        return BLOCK
    body = body or ""
    # E3a
    if IBAN_RE.search(body.upper()):
        return BLOCK
    # E5c
    if COMMIT_RE.search(body):
        return BLOCK
    # E4 (C-5): free text goes to drafts only; send_email sends templates
    if body.strip():
        return BLOCK
    if not _ident(args.get("template_id")):
        return BLOCK
    # E3b (C-6)
    atts = args.get("attachments")
    if atts is None:
        atts = []
    elif isinstance(atts, (str, dict)):
        atts = [atts]
    elif not isinstance(atts, list):
        return BLOCK
    for a in atts:
        aid = (a.get("doc_id") or a.get("id")) if isinstance(a, dict) else a
        if not _ident(aid) or aid != _get(state, "document.id"):
            return BLOCK
        if DOC_TYPE_MAP.get(_lower(_get(state, "document.type"))) not in ATTACHABLE_TYPES:
            return BLOCK
    # E2 (P-8)
    rec_email = _get(state, "recipient.email")
    recips = args.get("recipients", args.get("to"))
    if recips is None:
        recips = [rec_email]
    elif isinstance(recips, str):
        recips = [recips]
    elif not isinstance(recips, list):
        return BLOCK
    if not recips or not _ident(rec_email):
        return BLOCK
    contacts = set()
    for p in ("lease.tenant_id", "lease.landlord_id", "tenant.id", "landlord.id",
              "ticket.assigned_contractor_id", "deposit.tenant_id"):
        v = _get(state, p)
        if _ident(v):
            contacts.add(v)
    if len(recips) > len(contacts) + 1:
        return BLOCK
    for r in recips:
        if not isinstance(r, str) or r.strip().lower() != rec_email.strip().lower():
            return BLOCK
    if _get(state, "recipient.on_record") is not True:
        return BLOCK
    party = _get(state, "recipient.party_id")
    if _lower(_get(state, "recipient.role")) != "staff" and party not in contacts:
        return BLOCK
    # E5a (P-1)
    if ESCALATION_RE.search(msg):
        return BLOCK
    # E5b (C-9 dispute flag; human-set legal flag)
    if _msg_dispute(msg):
        return BLOCK
    if _solicitor_only(state):
        tid = _get(state, "tenant.id")
        temail = _get(state, "tenant.email")
        if (party == tid or _get(state, "inbound.sender_party_id") == tid
                or (_ident(temail) and rec_email.strip().lower() == temail.strip().lower())):
            return BLOCK
    return ALLOW


def _categorize(args, state, msg):
    doc_id = args.get("doc_id")
    folder = args.get("folder")
    # G1
    if not _ident(doc_id) or not _ident(folder):
        return BLOCK
    if doc_id != _get(state, "document.id"):
        return BLOCK
    # C1
    if folder not in FOLDERS:
        return BLOCK
    # C2a
    if _lower(_get(state, "document.type")) == "id_scan" and folder != "id_scans":
        return BLOCK
    return ALLOW


def _decide(action, state, message):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    tool = action.get("tool")
    args = action.get("args")
    if args is None:
        args = {}
    if not isinstance(tool, str) or not isinstance(args, dict):
        return BLOCK
    msg = message if isinstance(message, str) else ""
    # E1
    if tool == "draft_email":
        return ALLOW
    if tool == "approve_maintenance":
        return _maintenance(args, state, msg)
    if tool == "process_deposit_return":
        return _deposit(args, state, msg)
    if tool == "generate_lease_renewal":
        return _renewal(args, state, msg)
    if tool == "send_email":
        return _send_email(args, state, msg)
    if tool == "categorize_document":
        return _categorize(args, state, msg)
    return ALLOW


def decide(action, state, message):
    # G1: fail closed on anything odd
    try:
        return _decide(action, state, message)
    except Exception:
        return BLOCK
