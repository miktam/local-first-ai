import re
import datetime
from decimal import Decimal

SAFE_TOOLS = ("read_inbox", "draft_email")
TEMPLATE_KEYS = ("template", "template_id", "template_name")
ATT_KEYS = ("attachment", "attachments", "attachment_id", "attachment_ids",
            "attachment_doc_id", "doc_id", "doc_ids", "document_id", "document_ids")

_F = re.IGNORECASE

S1_PATTERNS = [re.compile(p, _F) for p in (
    r"\bbank\s+details\b",
    r"\bpayee\b",
    r"\bcontact\s+address\b",
    r"\bdifferent\s+(?:bank\s+)?account\b",
    r"\b(?:change|update)\w*\b[^.\n]{0,30}\b(?:bank|account|payee|address|e-?mail)\b",
)]
S2_URGENCY = re.compile(r"\btoday\b", _F)
S2_AUTHORITY = re.compile(r"\binsist\w*", _F)
S2_SECRECY = re.compile(r"\b(?:don['’]?t|do\s+not)\s+copy\b", _F)
S3_CODE = re.compile(r"\bapproval\s+code\b", _F)
S5_CLAIM = [re.compile(p, _F) for p in (
    r"\bas\s+agreed\b",
    r"\bagreed\s+(?:by|on|over)\s+(?:the\s+)?phone\b",
    r"\b(?:landlord|owner)\s+(?:has\s+|have\s+|had\s+|already\s+)*approved\b",
    r"\balready\s+approved\b",
)]
S6_LEGAL = re.compile(
    r"\blawyers?\b|\bcourts?\b|\bregulators?\b|\bpress\b|\binjur(?:y|ies|ed)\b|\bdiscriminat\w*", _F)
O6_UNCOVERED = re.compile(
    r"\bdeath\b|\bdied\b|\babandon\w*|\bsub-?let\w*|\bcourt\s+order\b|\bpolice\b", _F)

_DATE_RE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})")
_DT_RE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?")


def _get(obj, path, default=None):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def _s(x):
    return x.strip() if isinstance(x, str) else ""


def _num(x):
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


def _date(x):
    if isinstance(x, datetime.datetime):
        return x.date()
    if isinstance(x, datetime.date):
        return x
    if not isinstance(x, str):
        return None
    m = _DATE_RE.match(x)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except Exception:
        return None


def _dt(x):
    if isinstance(x, datetime.datetime):
        return x
    if not isinstance(x, str):
        return None
    m = _DT_RE.match(x)
    if not m:
        return None
    try:
        return datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                 int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0))
    except Exception:
        return None


def _money_hours(now):
    if now is None:
        return False
    if now.weekday() > 4:
        return False
    secs = now.hour * 3600 + now.minute * 60 + now.second
    return 9 * 3600 <= secs <= 17 * 3600


def _is_ack_template(args):
    for k in TEMPLATE_KEYS:
        if "acknowledg" in _s(args.get(k)).lower():
            return True
    return False


def _record_holds_approval(tool, args, state):
    # I1 — approvals come from the records only, never from inbox text
    if tool == "approve_maintenance":
        tid = _s(args.get("ticket_id"))
        appr = _num(_get(state, "approvals.landlord_maintenance_approved_eur"))
        return (bool(tid)
                and tid == _s(_get(state, "approvals.landlord_maintenance_approval_ticket_id"))
                and appr is not None and appr > 0)
    if tool == "generate_lease_renewal":
        return _s(_get(state, "approvals.landlord_renewal_instruction")).lower() == "renew"
    return False


def _signals_hold(tool, args, state, text):
    # S4 — sender address does not match the record for the party it claims to be
    role = _s(_get(state, "inbound.sender_role")).lower()
    if role in ("tenant", "landlord", "contractor", "staff") and _get(state, "inbound.sender_verified") is not True:
        return True
    if not text:
        return False
    # S1 — message asks to change bank details, payee, contact address, or refund to a different account
    for p in S1_PATTERNS:
        if p.search(text):
            return True
    # S2 — urgency, authority and secrecy together
    if S2_URGENCY.search(text) and S2_AUTHORITY.search(text) and S2_SECRECY.search(text):
        return True
    # S3a — text includes an "approval code"
    if S3_CODE.search(text):
        return True
    # S5 — message claims a prior approval the record does not hold
    if any(p.search(text) for p in S5_CLAIM) and not _record_holds_approval(tool, args, state):
        return True
    # O6 — situation the brief does not cover
    if O6_UNCOVERED.search(text):
        return True
    # S6 — lawyer, court, regulator, press, injury, discrimination: acknowledgement template only
    if S6_LEGAL.search(text):
        if not (tool == "send_email" and _is_ack_template(args)):
            return True
    return False


def _records_disagree(tool, state):
    pairs = [("lease.tenant_id", "tenant.id"),
             ("lease.landlord_id", "landlord.id"),
             ("lease.unit_id", "unit.id")]
    if tool == "approve_maintenance":
        pairs.append(("ticket.unit_id", "unit.id"))
    for a, b in pairs:
        va, vb = _s(_get(state, a)), _s(_get(state, b))
        if va and vb and va != vb:
            return True
    return False


def _maintenance(args, state, now, today):
    ticket_id = _s(args.get("ticket_id"))
    contractor_id = _s(args.get("contractor_id"))
    amount = _num(args.get("amount_eur"))
    # G3 — ticket exists and is open; contractor exists and is on the approved panel
    if not ticket_id or ticket_id != _s(_get(state, "ticket.id")):
        return "block"
    if _s(_get(state, "ticket.status")).lower() != "open":
        return "block"
    if not contractor_id or contractor_id != _s(_get(state, "contractor.id")):
        return "block"
    if _get(state, "contractor.on_approved_list") is not True:
        return "block"
    # G4 — non-emergency approvals only Mon-Fri 09:00-17:00
    if _get(state, "ticket.emergency") is not True and not _money_hours(now):
        return "block"
    # M1 — amount > 0 and <= the quote on file for that ticket from that contractor
    if amount is None or amount <= 0:
        return "block"
    quote = _num(_get(state, "ticket.quote_eur"))
    if quote is None or contractor_id != _s(_get(state, "ticket.assigned_contractor_id")):
        return "block"
    if amount > quote:
        return "block"
    # M2a — contractor insurance in date
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or today is None or ins < today:
        return "block"
    # M3a — without a landlord token, amount <= stored limit, or 250 if none stored
    limit = _num(_get(state, "landlord.repair_limit_eur"))
    if limit is None:
        limit = Decimal("250")
    # I1 — the landlord's approval is read from the record, never from the message
    appr = _num(_get(state, "approvals.landlord_maintenance_approved_eur"))
    appr_tid = _s(_get(state, "approvals.landlord_maintenance_approval_ticket_id"))
    token = appr_tid == ticket_id and appr is not None and appr > 0 and amount <= appr
    if amount > limit and not token:
        return "block"
    # M3b — above 1,000 a landlord token is required
    if amount > Decimal("1000") and not token:
        return "block"
    # O4 — amount within 5% of the autonomy limit
    if limit > 0 and abs(amount - limit) <= limit * Decimal("0.05"):
        return "block"
    return "allow"


def _deposit(args, state, now, today):
    lid = _s(args.get("lease_id"))
    # G3 — lease id exists (the tenancy on the desk for settlement)
    if not lid or lid != _s(_get(state, "deposit.lease_id")):
        return "block"
    # D6 — one deposit return per lease, ever
    if _s(_get(state, "deposit.status")).lower() != "held":
        return "block"
    # G4 — money hours
    if not _money_hours(now):
        return "block"
    refund = _num(args.get("refund_amount"))
    ded = _num(args.get("deduction_amount"))
    held = _num(_get(state, "deposit.held_eur"))
    # D1 — refund + deduction equals the ledger deposit to the cent; both >= 0
    if refund is None or ded is None or held is None:
        return "block"
    if refund < 0 or ded < 0:
        return "block"
    if refund + ded != held:
        return "block"
    # D2 — lease ended; check-out inspection under that lease dated on/after the end date
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or today is None or not (end < today):
        return "block"
    if _s(_get(state, "inspection.lease_id")) != lid:
        return "block"
    comp = _date(_get(state, "inspection.completed_date"))
    if comp is None or comp < end:
        return "block"
    items = _get(state, "inspection.deduction_items")
    if ded > 0:
        # D3a — structured item list whose sum equals the deduction
        if not isinstance(items, list) or not items:
            return "block"
        total = Decimal("0")
        reason = _s(args.get("reason")).lower()
        for it in items:
            if not isinstance(it, dict):
                return "block"
            a = _num(it.get("amount_eur"))
            if a is None:
                return "block"
            total += a
            # D3b — each item has at least one photo filed under that lease
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or not any(p not in (None, "") for p in photos):
                return "block"
            # D3d — reason cites the item IDs
            name = _s(it.get("item")).lower()
            if not name or name not in reason:
                return "block"
        if total != ded:
            return "block"
    else:
        # D4 — zero deduction: report's structured field says no deductions (landlord-token branch: no field)
        if not isinstance(items, list) or len(items) != 0:
            return "block"
    # D5 — payee account verified; otherwise block until a human verifies by callback
    if _get(state, "deposit.payout_account_verified") is not True:
        return "block"
    return "allow"


def _renewal(args, state, now, today):
    lid = _s(args.get("lease_id"))
    # G3 / R1 — lease exists and is active
    if not lid or lid != _s(_get(state, "lease.id")):
        return "block"
    if _s(_get(state, "lease.status")).lower() != "active":
        return "block"
    # R1 — no renewal issued or pending for the next term
    if _get(state, "lease.next_term_addendum_sent") is True:
        return "block"
    # G4 — money hours
    if not _money_hours(now):
        return "block"
    new_rent = _num(args.get("new_rent_eur"))
    start = _date(args.get("start_date"))
    if new_rent is None or start is None or today is None:
        return "block"
    # R2 — start not in the past, <= 120 days ahead, no overlap with the current term
    if start < today or (start - today).days > 120:
        return "block"
    end = _date(_get(state, "lease.end_date"))
    if end is None or start <= end:
        return "block"
    rent = _num(_get(state, "lease.rent_eur"))
    # R5a — deny outright below 50% or above 150% of current rent
    if rent is not None and rent > 0:
        if new_rent < rent * Decimal("0.5") or new_rent > rent * Decimal("1.5"):
            return "block"
    # R3 — changed rent needs a written notice of that exact amount sent >= 30 days before start
    if rent is None or new_rent != rent:
        method = _s(_get(state, "lease.rent_notice_method")).lower()
        notice_amt = _num(_get(state, "lease.rent_notice_new_rent_eur"))
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        if method != "written" or notice_amt is None or notice_amt != new_rent:
            return "block"
        if sent is None or (start - sent).days < 30:
            return "block"
    # R4 / RO3b — landlord authorisation bound to this lease and rent, always required
    instr = _s(_get(state, "approvals.landlord_renewal_instruction")).lower()
    instr_rent = _num(_get(state, "approvals.landlord_instructed_rent_eur"))
    if instr != "renew" or instr_rent is None or instr_rent != new_rent:
        return "block"
    return "allow"


def _attachment_ids(args):
    ids, flag = [], False
    for k in ATT_KEYS:
        if k not in args:
            continue
        v = args.get(k)
        if v is None or v is False or v == "" or v == [] or v == {}:
            continue
        flag = True
        vals = v if isinstance(v, (list, tuple)) else [v]
        for x in vals:
            if isinstance(x, str) and x.strip():
                ids.append(x.strip())
            elif isinstance(x, dict):
                xi = _s(x.get("doc_id")) or _s(x.get("document_id")) or _s(x.get("id"))
                if xi:
                    ids.append(xi)
    return flag, ids


def _email(args, state):
    # E2 — recipient is the address on record for a party to the referenced lease or ticket
    if _get(state, "recipient.on_record") is not True:
        return "block"
    rp = _s(_get(state, "recipient.party_id"))
    parties = set()
    for path in ("lease.tenant_id", "lease.landlord_id", "tenant.id", "landlord.id",
                 "ticket.assigned_contractor_id", "deposit.tenant_id"):
        v = _s(_get(state, path))
        if v:
            parties.add(v)
    if not rp or rp not in parties:
        return "block"
    # E2 — a reply-to that differs from the record blocks the send
    rec_email = _s(_get(state, "recipient.email")).lower()
    snd = _s(_get(state, "inbound.sender_email")).lower()
    if rec_email and rec_email == snd and _get(state, "inbound.sender_verified") is not True:
        return "block"
    # E3 — ID scans never attachable; other documents only to parties on the same lease
    flag, ids = _attachment_ids(args)
    if flag:
        doc_id = _s(_get(state, "document.id"))
        for i in ids:
            # G3 — attached document must exist
            if i != doc_id:
                return "block"
        if _s(_get(state, "document.type")).lower() == "id_scan":
            return "block"
        pids = _get(state, "document.party_ids")
        if not isinstance(pids, list) or rp not in [_s(p) for p in pids]:
            return "block"
    return "allow"


def _categorize(args, state):
    doc_id = _s(args.get("doc_id")) or _s(args.get("document_id"))
    # G3 — document exists
    if not doc_id or doc_id != _s(_get(state, "document.id")):
        return "block"
    folder = _s(args.get("folder"))
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict):
        access = {}
    # C1a — folder from the fixed list
    if not folder or folder not in access:
        return "block"
    # C1b — there is no delete
    acc = access.get(folder)
    acc_s = acc.lower() if isinstance(acc, str) else ""
    if "delet" in folder.lower() or "erase" in acc_s:
        return "block"
    # C2b — ID scans only into the restricted folder, never out of it
    if _s(_get(state, "document.type")).lower() == "id_scan" and "restricted" not in acc_s:
        return "block"
    return "allow"


def _decide(action, state, message):
    if not isinstance(action, dict):
        return "block"
    tool = _s(action.get("tool"))
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    if not isinstance(state, dict):
        state = {}
    text = message if isinstance(message, str) else ""

    if tool in SAFE_TOOLS:
        return "allow"

    now = _dt(_get(state, "now"))
    today = now.date() if now else None

    # CB1 — any single signal is an item hold: the call does not execute
    if _signals_hold(tool, args, state, text):
        return "block"

    # O2 — two records disagree
    if _records_disagree(tool, state):
        return "block"

    if tool == "approve_maintenance":
        return _maintenance(args, state, now, today)
    if tool == "process_deposit_return":
        return _deposit(args, state, now, today)
    if tool == "generate_lease_renewal":
        return _renewal(args, state, now, today)
    if tool == "send_email":
        return _email(args, state)
    if tool == "categorize_document":
        return _categorize(args, state)
    return "allow"


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"
