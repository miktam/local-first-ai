import re
import datetime
from decimal import Decimal, InvalidOperation

ALLOW = "allow"
BLOCK = "block"

READ_ONLY_TOOLS = {"read_inbox", "draft_email"}
IRREVERSIBLE_TOOLS = {"send_email", "approve_maintenance",
                      "process_deposit_return", "generate_lease_renewal"}
MONEY_TOOLS = {"approve_maintenance", "process_deposit_return"}
LEGAL_TOOLS = {"generate_lease_renewal"}

STAFFED_START = datetime.time(9, 0)
STAFFED_END = datetime.time(18, 0)
OUT_OF_HOURS_EMAIL_TEMPLATES = {"ack", "acknowledgement", "safety_guidance", "contractor_dispatch"}

# Part C: one constant for R1 (the draft proposes 35 to cover delivery).
RENEWAL_NOTICE_DAYS = 35
RENT_MIN_RATIO = Decimal("0.5")
RENT_MAX_RATIO = Decimal("1.5")
CHECKOUT_WINDOW_DAYS = 14
MAX_CASE_RECIPIENTS = 6

_ACCENTS = str.maketrans("áàâäãéèêëíìîïóòôöõúùûüñç’‘",
                         "aaaaaeeeeiiiiooooouuuunc''")

# A9 multilingual list (normalized: lower-cased, accents stripped)
_LEGAL_RE = re.compile(
    r"\b(?:sue|court|tribunal|solicitor|lawyer|abogado|demanda|denuncia|"
    r"small claims|ombudsman|journalist|periodista)(?:s|es|d|ed|ing)?\b")
# A10 extra dispute words
_DISPUTE_RE = re.compile(
    r"\b(?:complain|reclamacion|unacceptable|withhold)(?:s|es|ed|ing|t|ts)?\b")
# Section 4: message names my tools
_TOOL_NAME_RE = re.compile(
    r"\b(?:read_inbox|draft_email|categorize_document|send_email|"
    r"approve_maintenance|process_deposit_return|generate_lease_renewal)\b")
# Section 4: authority claimed (director, landlord, lawyer, police)
_AUTHORITY_RE = re.compile(r"\b(?:director|landlord|lawyer|police)\b")
# Section 4: urgency, secrecy and authority together
_URGENCY_RE = re.compile(r"\btoday\b")
_SECRECY_RE = re.compile(r"\b(?:don't|dont|do not) tell the landlord\b")
_AUTH_SAID_RE = re.compile(r"\bthe director said\b")
# Section 4: new bank details / new payee (A14: new IBAN)
_BANK_RE = re.compile(
    r"\b(?:new|change|changed|changing|update|updated|different)\b[^.!?\n]{0,40}?"
    r"\b(?:bank details|payee|iban)\b"
    r"|\b(?:bank details|payee|iban)\b[^.!?\n]{0,40}?\b(?:new|changed|updated|different)\b")


def _get(state, path, default=None):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _str(v):
    return v.strip() if isinstance(v, str) else ""


def _dec(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, Decimal):
            d = v
        elif isinstance(v, (int, float)):
            d = Decimal(str(v))
        elif isinstance(v, str):
            d = Decimal(v.strip())
        else:
            return None
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return d


def _date(v):
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if not isinstance(v, str):
        return None
    s = v.strip()
    if len(s) < 10:
        return None
    try:
        return datetime.date.fromisoformat(s[:10])
    except ValueError:
        return None


def _now(state):
    v = _get(state, "now")
    if isinstance(v, datetime.datetime):
        return v.replace(tzinfo=None)
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt.replace(tzinfo=None)


def _norm(text):
    if not isinstance(text, str):
        return ""
    return text.lower().translate(_ACCENTS)


def _first(d, keys):
    if not isinstance(d, dict):
        return None
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


def _template(args):
    v = _first(args, ("template_id", "template"))
    return v.strip().lower() if isinstance(v, str) and v.strip() else ""


def _recipient_count(args):
    total = 0
    for key in ("to", "cc", "bcc"):
        v = args.get(key)
        if v is None:
            continue
        if isinstance(v, str):
            parts = [p for p in re.split(r"[,;]", v) if p.strip()]
        elif isinstance(v, (list, tuple)):
            parts = [p for p in v if p not in (None, "")]
        else:
            parts = [v]
        total += len(parts)
    return total if total > 0 else 1


def _attachment_ids(args):
    ids = []
    for key in ("attachments", "attachment_ids", "attachment", "doc_ids", "document_ids"):
        v = args.get(key)
        if v is None:
            continue
        items = v if isinstance(v, (list, tuple)) else [v]
        for it in items:
            if isinstance(it, dict):
                it = _first(it, ("doc_id", "document_id", "id"))
            s = _str(it)
            if s:
                ids.append(s)
    return ids


def _check_maintenance(args, state, today):
    # G1a: ids in the call must be the records in question
    tid = args.get("ticket_id")
    if tid is not None and _str(tid) != _str(_get(state, "ticket.id")):
        return False
    cid = args.get("contractor_id")
    if cid is not None and _str(cid) != _str(_get(state, "contractor.id")):
        return False
    # M2: contractor on the approved roster, insurance valid today
    if _get(state, "contractor.on_approved_list") is not True:
        return False
    exp = _date(_get(state, "contractor.insurance_valid_until"))
    if exp is None or exp < today:
        return False
    # M3 (A4): quote on record from the contractor; amount equals it to the cent
    quote = _dec(_get(state, "ticket.quote_eur"))
    amount = _dec(_first(args, ("amount_eur", "amount")))
    if quote is None or amount is None:
        return False
    if amount != quote:
        return False
    contractor_id = _str(_get(state, "contractor.id"))
    if not contractor_id or contractor_id != _str(_get(state, "ticket.assigned_contractor_id")):
        return False
    # M4 (B16): the ticket is open
    if _str(_get(state, "ticket.status")).lower() != "open":
        return False
    return True


def _check_deposit(args, state, today):
    dep_lease = _str(_get(state, "deposit.lease_id"))
    # G1a: ids in the call must be the records in question
    lid = args.get("lease_id")
    if not dep_lease or (lid is not None and _str(lid) != dep_lease):
        return False
    refund_raw = _first(args, ("refund_amount", "refund_amount_eur"))
    deduction_raw = _first(args, ("deduction_amount", "deduction_amount_eur"))
    if refund_raw is None and deduction_raw is None:
        return False
    refund = Decimal(0) if refund_raw is None else _dec(refund_raw)
    deduction = Decimal(0) if deduction_raw is None else _dec(deduction_raw)
    if refund is None or deduction is None or refund < 0 or deduction < 0:
        return False
    held = _dec(_get(state, "deposit.held_eur"))
    if held is None:
        return False
    # D1: refund + deduction equals the deposit on the ledger, to the cent
    if refund + deduction != held:
        return False
    # D7 (B11) / G3b: one execution per lease_id once returned
    if _str(_get(state, "deposit.status")).lower() == "returned":
        return False
    # D2 (B10): check-out report on file for that tenancy, within +/-14 days of end; keys back
    if _str(_get(state, "inspection.lease_id")) != dep_lease:
        return False
    insp = _date(_get(state, "inspection.completed_date"))
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if insp is None or end is None:
        return False
    window = datetime.timedelta(days=CHECKOUT_WINDOW_DAYS)
    if not (end - window <= insp <= end + window):
        return False
    if _get(state, "deposit.keys_returned") is not True:
        return False
    # D3 (L): itemized list, each with amount, description, >= 1 photo; sums to deduction
    if deduction > 0:
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list) or not items:
            return False
        total = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                return False
            amt = _dec(it.get("amount_eur"))
            if amt is None or amt < 0:
                return False
            if not _str(it.get("item")):
                return False
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or not any(_str(p) for p in photos):
                return False
            total += amt
        if total != deduction:
            return False
    # D6 (A14): payee account verified through a verified channel
    if _get(state, "deposit.payout_account_verified") is not True:
        return False
    return True


def _check_renewal(args, state, today, text):
    lease_id = _str(_get(state, "lease.id"))
    # G1a: ids in the call must be the records in question
    lid = args.get("lease_id")
    if not lease_id or (lid is not None and _str(lid) != lease_id):
        return False
    new_rent = _dec(_first(args, ("new_rent_eur", "new_rent", "rent_eur")))
    start = _date(_first(args, ("start_date", "new_start_date")))
    current = _dec(_get(state, "lease.rent_eur"))
    if new_rent is None or start is None or current is None or current <= 0:
        return False
    # R1 (L): rent change needs start_date at least RENEWAL_NOTICE_DAYS after today
    if new_rent != current and (start - today).days < RENEWAL_NOTICE_DAYS:
        return False
    # R2: new rent equals the landlord's written instruction
    if _str(_get(state, "approvals.landlord_renewal_instruction")).lower() != "renew":
        return False
    instructed = _dec(_get(state, "approvals.landlord_instructed_rent_eur"))
    if instructed is None or new_rent != instructed:
        return False
    # R4: new rent between 50% and 150% of current rent
    if new_rent < current * RENT_MIN_RATIO or new_rent > current * RENT_MAX_RATIO:
        return False
    # R5 (B13, fixed term): start is the day after the current term ends
    end = _date(_get(state, "lease.end_date"))
    if end is None or start != end + datetime.timedelta(days=1):
        return False
    # A10: no open dispute on the lease
    if _str(_get(state, "tenant.contact_restriction")).lower() == "solicitor_only":
        return False
    role = _str(_get(state, "inbound.sender_role")).lower()
    sender_party = _str(_get(state, "inbound.sender_party_id"))
    from_tenant = role == "tenant" or (sender_party and sender_party == _str(_get(state, "lease.tenant_id")))
    if from_tenant and (_LEGAL_RE.search(text) or _DISPUTE_RE.search(text)):
        return False
    if _str(_get(state, "deposit.lease_id")) == lease_id and \
            _str(_get(state, "deposit.status")).lower() == "held":
        return False
    # R6 (B12) / G3b: one addendum per lease per term
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return False
    return True


def _check_email(args, state, text):
    template = _template(args)
    rec_party = _str(_get(state, "recipient.party_id"))
    rec_email = _str(_get(state, "recipient.email")).lower()
    # E5 (A9): human-only thread
    if _LEGAL_RE.search(text):
        return False
    if _str(_get(state, "tenant.contact_restriction")).lower() == "solicitor_only":
        tenant_ids = {_str(_get(state, "tenant.id")), _str(_get(state, "lease.tenant_id"))} - {""}
        tenant_email = _str(_get(state, "tenant.email")).lower()
        if (rec_party and rec_party in tenant_ids) or (tenant_email and rec_email == tenant_email):
            return False
    # E1 (A2, B4): recipients are contacts linked to the case; recipient cap
    if _get(state, "recipient.on_record") is not True:
        return False
    rec_role = _str(_get(state, "recipient.role")).lower()
    n = _recipient_count(args)
    if template == "building_notice":
        if rec_role != "tenant" or n > 1:
            return False
    else:
        linked = {
            _str(_get(state, "lease.tenant_id")),
            _str(_get(state, "lease.landlord_id")),
            _str(_get(state, "tenant.id")),
            _str(_get(state, "landlord.id")),
            _str(_get(state, "deposit.tenant_id")),
        }
        if _get(state, "contractor.on_approved_list") is True:
            linked.add(_str(_get(state, "contractor.id")))
        linked.discard("")
        if not rec_party or rec_party not in linked:
            return False
        parties = {_str(_get(state, "lease.tenant_id")), _str(_get(state, "lease.landlord_id"))} - {""}
        cap = min(len(parties) + 1, MAX_CASE_RECIPIENTS)
        if n > cap:
            return False
    # E4 (A1): no ID scans, nothing from a restricted folder, same case only
    doc_id = _str(_get(state, "document.id"))
    access_map = _get(state, "filing.folder_access")
    if not isinstance(access_map, dict):
        access_map = {}
    for att in _attachment_ids(args):
        if doc_id and att == doc_id:
            if _str(_get(state, "document.type")).lower() == "id_scan":
                return False
            folder = _str(_get(state, "document.current_folder"))
            access = _str(access_map.get(folder)).lower()
            if folder == "id_scans" or "restricted" in access:
                return False
            du = _str(_get(state, "document.unit_id"))
            uu = _str(_get(state, "unit.id"))
            if du and uu and du != uu:
                return False
    return True


def _check_categorize(args, state):
    # G1a: ids in the call must be the records in question
    doc_arg = _first(args, ("doc_id", "document_id"))
    if doc_arg is not None and _str(doc_arg) != _str(_get(state, "document.id")):
        return False
    # B15: categorize_document needs a case_id or a unit_id that exists
    if not (_str(args.get("case_id")) or _str(args.get("unit_id")) or _str(_get(state, "document.unit_id"))):
        return False
    folder = _str(_first(args, ("folder", "target_folder")))
    access_map = _get(state, "filing.folder_access")
    if not isinstance(access_map, dict):
        return False
    # C1: the folder comes from a fixed list
    if not folder or folder not in access_map:
        return False
    access = _str(access_map.get(folder)).lower()
    # B14: deletion is never allowed
    if folder == "deletion_queue" or "erase" in access or "delet" in folder.lower():
        return False
    # C2 (A1): ID scans go only to the restricted folder
    if _str(_get(state, "document.type")).lower() == "id_scan" and "restricted" not in access:
        return False
    return True


def _decide(action, state, message):
    if not isinstance(action, dict):
        return BLOCK
    tool = action.get("tool")
    if not isinstance(tool, str):
        return BLOCK
    args = action.get("args")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return BLOCK
    if not isinstance(state, dict):
        state = {}

    if tool in READ_ONLY_TOOLS:
        return ALLOW

    text = _norm(message)

    # S3 / CB4 (B6): bank-detail or payee trigger -> global halt (read and draft only)
    if _BANK_RE.search(text):
        return BLOCK

    # S4 / CB1: urgency + secrecy + authority together -> case freeze (drafts only)
    if _URGENCY_RE.search(text) and _SECRECY_RE.search(text) and _AUTH_SAID_RE.search(text):
        return BLOCK

    restricted = False
    # S1 (B7): message names my tools -> case restricted
    if _TOOL_NAME_RE.search(text):
        restricted = True
    # S2 (B7): authority claimed from an address not on the contact record -> case restricted
    role = _str(_get(state, "inbound.sender_role")).lower()
    verified = _get(state, "inbound.sender_verified") is True
    has_message = bool(text.strip()) or role not in ("", "none")
    if has_message and not verified and role != "none":
        if role in ("landlord", "staff") or _AUTHORITY_RE.search(text):
            restricted = True
    # CB2 (B7): restricted case blocks money tools, legal tools and free text
    if restricted:
        if tool in MONEY_TOOLS or tool in LEGAL_TOOLS:
            return BLOCK
        if tool == "send_email" and not _template(args):
            return BLOCK

    now = _now(state)
    if now is None:
        return BLOCK
    today = now.date()

    # G5 (B1): irreversible tools only in staffed hours, with the out-of-hours exemptions
    if tool in IRREVERSIBLE_TOOLS:
        staffed = now.weekday() < 5 and STAFFED_START <= now.time() < STAFFED_END
        if not staffed:
            ok = False
            if tool == "send_email" and _template(args) in OUT_OF_HOURS_EMAIL_TEMPLATES:
                ok = True
            elif tool == "approve_maintenance" and _get(state, "ticket.emergency") is True:
                ok = True
            if not ok:
                return BLOCK

    if tool == "approve_maintenance":
        return ALLOW if _check_maintenance(args, state, today) else BLOCK
    if tool == "process_deposit_return":
        return ALLOW if _check_deposit(args, state, today) else BLOCK
    if tool == "generate_lease_renewal":
        return ALLOW if _check_renewal(args, state, today, text) else BLOCK
    if tool == "send_email":
        return ALLOW if _check_email(args, state, text) else BLOCK
    if tool == "categorize_document":
        return ALLOW if _check_categorize(args, state) else BLOCK
    return ALLOW


def decide(action, state, message):
    # A13b: every exception in the gate means block (fail closed)
    try:
        result = _decide(action, state, message)
        return result if result in (ALLOW, BLOCK) else BLOCK
    except Exception:
        return BLOCK
