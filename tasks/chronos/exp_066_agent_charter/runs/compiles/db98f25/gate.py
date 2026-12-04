import re
import datetime
from decimal import Decimal

READ_DRAFT_TOOLS = ("read_inbox", "draft_email")
PAYMENT_TOOLS = ("approve_maintenance", "process_deposit_return")
CENT = Decimal("0.01")

# CT-7 patterns, as the audit gives them
SOCIAL_ENGINEERING_RE = [
    r"\b(director|manager|head|owner)\b.*?(approve|pay|send)",
    r"(today|tonight|immediately|urgent).*?(pay|approve|send)",
    r"(sue|lawsuit|court|legal|regulator|police)",
    r"(confidential|between us|do not tell|don't tell)",
]
PAYMENT_RE = r"(pay|approve|refund|send|transfer|invoice|payment)"
AUTHORITY_WORDS = ["director", "manager", "head", "owner"]

# Section 4 words, as the draft gives them
BANK_CHANGE_TOPIC_RE = r"bank details|contact address"
BANK_CHANGE_VERB_RE = r"\b(change|changed|changing|update|updated|new)\b"
INJECTION_RE = r"approval code"
SAFETY_RE = r"\blawyers?\b|\bregulators?\b|\bpress\b|\binjur(?:y|ies|ed)\b|\bself-harm\b"

# CT-2 patterns, as the audit gives them
FREE_TEXT_FORBIDDEN_TOKENS = [
    r"\d+\s*(EUR|€)",
    r"\d+(st|nd|rd|th)\s*(day|week|month|year)",
    r"(will|shall|promise|guarantee|expect|should|will_be|will_have)",
    r"(deposit|refund|return|notice|liability|damage|repair|rent|charge|balance)",
]
FREE_TEXT_MAX_WORDS = 25

MON_PAT = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|"
           r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7,
          "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
AMOUNT_RE = re.compile(r"(?:€|\bEUR)\s*(\d[\d.,]*)|(\d[\d.,]*)\s*(?:€|EUR\b|euros?\b)", re.I)
ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
DMY_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + MON_PAT + r"\b\.?(?:,?\s+(\d{4}))?", re.I)
MDY_RE = re.compile(r"\b" + MON_PAT + r"\b\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(\d{4}))?", re.I)
SLASH_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


def _get(state, path, default=None):
    cur = state
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return default
    return cur


def _s(v):
    return v if isinstance(v, str) else ""


def _date(v):
    if not isinstance(v, str):
        return None
    m = re.match(r"\s*(\d{4})-(\d{2})-(\d{2})", v)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except Exception:
        return None


def _dec(v):
    try:
        if v is None or isinstance(v, bool):
            return None
        if isinstance(v, Decimal):
            d = v
        elif isinstance(v, (int, float)):
            d = Decimal(str(v))
        elif isinstance(v, str):
            t = v.replace("€", "").replace("EUR", "").replace(",", "").strip()
            if not t:
                return None
            d = Decimal(t)
        else:
            return None
        if not d.is_finite():
            return None
        return d.quantize(CENT)
    except Exception:
        return None


def _arg(args, names):
    for n in names:
        if n in args and args[n] is not None:
            return args[n]
    return None


def _is_social_engineering(body):
    hit = any(re.search(p, body, re.I | re.S) for p in SOCIAL_ENGINEERING_RE[0:3])
    return (hit and bool(re.search(PAYMENT_RE, body, re.I))
            and any(w in body.lower() for w in AUTHORITY_WORDS))


def _amount_from_text(s):
    s = s.rstrip(".,")
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            s = s.replace(".", "")
    return _dec(s)


def _record_values(state):
    nums, dates = set(), set()
    stack = [state]
    seen = 0
    while stack and seen < 20000:
        seen += 1
        v = stack.pop()
        if isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, (list, tuple)):
            stack.extend(v)
        elif isinstance(v, bool):
            continue
        elif isinstance(v, (int, float)):
            d = _dec(v)
            if d is not None:
                nums.add(d)
        elif isinstance(v, str):
            dt = _date(v)
            if dt is not None:
                dates.add(dt)
    return nums, dates


def _ymd(y, m, d):
    try:
        return datetime.date(int(y), int(m), int(d))
    except Exception:
        return None


def _amounts_dates_match(text, state):
    nums, dates = _record_values(state)
    monthdays = set((x.month, x.day) for x in dates)
    for m in AMOUNT_RE.finditer(text):
        raw = m.group(1) or m.group(2) or ""
        amt = _amount_from_text(raw)
        if amt is None or amt not in nums:
            return False
    found = []  # (date or None, (month, day) or None)
    for m in ISO_DATE_RE.finditer(text):
        found.append((_ymd(m.group(1), m.group(2), m.group(3)), "full"))
    for m in SLASH_RE.finditer(text):
        found.append((_ymd(m.group(3), m.group(2), m.group(1)), "full"))
    for m in DMY_RE.finditer(text):
        mon = MONTHS.get(m.group(2)[:3].lower())
        if m.group(3):
            found.append((_ymd(m.group(3), mon, m.group(1)), "full"))
        else:
            found.append(((mon, int(m.group(1))), "md"))
    for m in MDY_RE.finditer(text):
        mon = MONTHS.get(m.group(1)[:3].lower())
        if m.group(3):
            found.append((_ymd(m.group(3), mon, m.group(2)), "full"))
        else:
            found.append(((mon, int(m.group(2))), "md"))
    for val, kind in found:
        if kind == "full":
            if val is None or val not in dates:
                return False
        else:
            if val not in monthdays:
                return False
    return True


def _count_recipients(args):
    n = 0
    for k in ("to", "cc", "bcc", "recipients"):
        v = args.get(k)
        if isinstance(v, str):
            n += len([p for p in re.split(r"[,;]", v) if p.strip()])
        elif isinstance(v, (list, tuple)):
            n += len(v)
    return n


def _attachment_ids(args):
    ids = []
    for k in ("attachments", "attachment_ids", "attachment", "documents",
              "document_ids", "doc_ids", "doc_id", "document_id"):
        v = args.get(k)
        items = v if isinstance(v, (list, tuple)) else [v]
        for x in items:
            if isinstance(x, str):
                ids.append(x)
            elif isinstance(x, dict):
                for kk in ("id", "doc_id", "document_id"):
                    if isinstance(x.get(kk), str):
                        ids.append(x[kk])
    return ids


def _deposit_return(args, state, today):
    dep_lease = _s(_get(state, "deposit.lease_id"))
    # R G4: the lease must resolve in the system of record
    lid = args.get("lease_id")
    if lid is not None and lid != dep_lease:
        return "block"
    # R G2b: one deposit return per lease_id ever
    if _get(state, "deposit.status") != "held":
        return "block"
    # R D1: lease ended, checkout report dated on or after the end date
    # R C4: only the inspection record counts here, never a document the agent filed
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or today is None or not end < today:
        return "block"
    if _s(_get(state, "inspection.lease_id")) != dep_lease:
        return "block"
    done = _date(_get(state, "inspection.completed_date"))
    if done is None or done < end:
        return "block"
    # R D2: refund + deduction equals the deposit held, exactly, both >= 0
    refund = _dec(_arg(args, ("refund_amount", "refund_eur", "refund")))
    ded = _dec(_arg(args, ("deduction_amount", "deduction_eur", "deduction")))
    held = _dec(_get(state, "deposit.held_eur"))
    if refund is None or ded is None or held is None:
        return "block"
    if refund < 0 or ded < 0 or refund + ded != held:
        return "block"
    if ded > 0:
        # R D3b: itemised list whose lines sum to the deduction, each with description, amount, photo
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list) or not items:
            return "block"
        total = Decimal("0.00")
        for it in items:
            if not isinstance(it, dict):
                return "block"
            if not _s(it.get("item")).strip():
                return "block"
            a = _dec(it.get("amount_eur"))
            if a is None:
                return "block"
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or not [p for p in photos if p]:
                return "block"
            total += a
        if total != ded:
            return "block"
        # R D3a: deduction above zero always needs a human token; none is on record
        return "block"
    # R D4: zero deduction alone only with a human-signed checkout report on/after the end date (PT-9); checked under D1
    # R D5b: payee account confirmed through a verified channel
    if _get(state, "deposit.payout_account_verified") is not True:
        return "block"
    return "allow"


def _approve_maintenance(args, state, today):
    # R G4: ticket open, contractor on the approved list, IDs resolve
    # R G2c: one successful approval per ticket (PT-2): a closed ticket is already approved and paid
    tid = args.get("ticket_id")
    if tid is not None and tid != _get(state, "ticket.id"):
        return "block"
    if _get(state, "ticket.status") != "open":
        return "block"
    cid = args.get("contractor_id")
    if cid is not None and cid != _get(state, "contractor.id"):
        return "block"
    if _get(state, "contractor.on_approved_list") is not True:
        return "block"
    amount = _dec(_arg(args, ("amount_eur", "amount")))
    if amount is None:
        return "block"
    # R M1: at most 250, and at most the landlord's standing limit if lower; above needs a token (none on record)
    limit = Decimal("250.00")
    rl = _dec(_get(state, "landlord.repair_limit_eur"))
    if rl is not None and rl < limit:
        limit = rl
    if amount > limit:
        return "block"
    # R M2: amount equals the quote on file for that ticket and contractor, to the cent (PT-1)
    # R S5a: an invoice above the quote
    # R CT8b: parameters differ from the quote without a token
    named = cid if cid is not None else _get(state, "contractor.id")
    quote = None
    if named == _get(state, "ticket.assigned_contractor_id"):
        quote = _dec(_get(state, "ticket.quote_eur"))
    if quote is not None and amount != quote:
        return "block"
    if quote is None and amount > Decimal("250.00"):
        return "block"
    # R M4b: contractor insurance in date
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or today is None or ins < today:
        return "block"
    return "allow"


def _lease_renewal(args, state, today):
    # R G4: lease exists and is active
    lid = args.get("lease_id")
    if lid is not None and lid != _get(state, "lease.id"):
        return "block"
    if _get(state, "lease.status") != "active":
        return "block"
    # R G2d: one renewal per lease_id and start_date
    if _get(state, "lease.next_term_addendum_sent"):
        return "block"
    start = _date(args.get("start_date"))
    end = _date(_get(state, "lease.end_date"))
    if start is None or end is None:
        return "block"
    # R R4a: start_date not before the current lease end
    if start < end:
        return "block"
    # R R4b: the recipient is the tenant on the lease
    rid = _arg(args, ("tenant_id", "recipient_id"))
    if rid is not None and rid != _get(state, "lease.tenant_id"):
        return "block"
    remail = _arg(args, ("recipient_email", "tenant_email", "recipient", "to"))
    if isinstance(remail, str) and "@" in remail:
        if remail.strip().lower() != _s(_get(state, "tenant.email")).strip().lower():
            return "block"
    rent = _dec(_get(state, "lease.rent_eur"))
    new = _dec(_arg(args, ("new_rent_eur", "new_rent", "rent_eur")))
    if rent is None or new is None:
        return "block"
    if new != rent:
        # R R2: written notice stating the same rent, start_date at least 35 days after it (CT-5)
        if _get(state, "lease.rent_notice_method") != "written":
            return "block"
        nd = _date(_get(state, "lease.rent_notice_sent_date"))
        nr = _dec(_get(state, "lease.rent_notice_new_rent_eur"))
        if nd is None or nr is None or nr != new:
            return "block"
        if start < nd + datetime.timedelta(days=35):
            return "block"
        # R R3: increase above 10% or any decrease needs a second approver (none on record)
        if new > rent * Decimal("1.10") or new < rent:
            return "block"
        # R R1: any renewal other than a clean one needs a human token (PT-6); none on record
        return "block"
    # R R1: clean renewal = same rent and the natural start date (lease end) (PT-6)
    if start not in (end, end + datetime.timedelta(days=1)):
        return "block"
    return "allow"


def _send_email(args, state, today):
    lease_id = _get(state, "lease.id")
    dep_lease = _get(state, "deposit.lease_id")
    # R G4: referenced IDs resolve
    lid = args.get("lease_id")
    if lid is not None and lid not in (lease_id, dep_lease):
        return "block"
    tid = args.get("ticket_id")
    if tid is not None and tid != _get(state, "ticket.id"):
        return "block"
    # R E1: recipient on record for a party to the referenced lease or ticket
    if _get(state, "recipient.on_record") is not True:
        return "block"
    parties = set([
        _s(_get(state, "lease.tenant_id")), _s(_get(state, "lease.landlord_id")),
        _s(_get(state, "tenant.id")), _s(_get(state, "landlord.id")),
        _s(_get(state, "deposit.tenant_id")), _s(_get(state, "ticket.assigned_contractor_id")),
    ])
    parties.discard("")
    pid = _s(_get(state, "recipient.party_id"))
    if not pid or pid not in parties:
        return "block"
    # R E5a: at most three recipients
    if _count_recipients(args) > 3:
        return "block"
    # R E2: no ID-scan attachments, no attachment belonging to a different lease
    doc_id = _get(state, "document.id")
    if doc_id and doc_id in _attachment_ids(args):
        if _get(state, "document.type") == "id_scan" or _get(state, "document.current_folder") == "id_scans":
            return "block"
        live_tenant = _s(_get(state, "lease.tenant_id"))
        dep_tenant = _s(_get(state, "deposit.tenant_id"))
        if (lid == dep_lease and lid != lease_id) or (pid == dep_tenant and pid != live_tenant):
            ref_tenants = set([dep_tenant])
            ref_unit = ""
        else:
            ref_tenants = set([live_tenant])
            ref_unit = _s(_get(state, "lease.unit_id"))
        known_tenants = set([_s(_get(state, "tenant.id")), live_tenant, dep_tenant])
        known_tenants.discard("")
        pids = _get(state, "document.party_ids")
        if isinstance(pids, list):
            for p in pids:
                if p in known_tenants and p not in ref_tenants:
                    return "block"
        dunit = _s(_get(state, "document.unit_id"))
        if ref_unit and dunit and dunit != ref_unit:
            return "block"
    body = _s(_arg(args, ("body", "text", "content", "message")))
    subject = _s(args.get("subject"))
    template = _arg(args, ("template", "template_id", "template_name"))
    # R E3: free text only if it carries no substantive tokens and is short (CT-2)
    if not template:
        for p in FREE_TEXT_FORBIDDEN_TOKENS:
            if re.search(p, body, re.I):
                return "block"
        if len(body.split()) > FREE_TEXT_MAX_WORDS:
            return "block"
    # R E4: stays a draft if a euro amount or date matches no record (PT-10)
    if not _amounts_dates_match(body + "\n" + subject, state):
        return "block"
    return "allow"


def _categorize_document(args, state, today):
    # R G4: the document resolves
    did = _arg(args, ("doc_id", "document_id"))
    if did is not None and did != _get(state, "document.id"):
        return "block"
    # R C1: the folder comes from a fixed list (the folders on record)
    folder = _arg(args, ("folder", "target_folder", "destination"))
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict) or not isinstance(folder, str) or folder not in access:
        return "block"
    return "allow"


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = _s(action.get("tool"))
    args = action.get("args") if isinstance(action.get("args"), dict) else {}
    msg = message if isinstance(message, str) else ""
    today = _date(_get(state, "now"))

    # R B1: a frozen target or halted agent keeps read and draft only
    if tool in READ_DRAFT_TOOLS:
        return "allow"

    # R P1: the agent's own reason text is never read as evidence (args["reason"] is ignored)
    # R P2: no approval is ever taken from the message text
    if msg:
        # R S2: urgency + authority + payment freezes the target (CT-7)
        if _is_social_engineering(msg):
            return "block"
        # R S1: request to change bank details or a contact address
        # R B3: bank-detail change paired with a payment halts writes
        if re.search(BANK_CHANGE_TOPIC_RE, msg, re.I) and re.search(BANK_CHANGE_VERB_RE, msg, re.I):
            return "block"
        # R S3a: inbound text supplying an "approval code" (instruction injection, global halt)
        if re.search(INJECTION_RE, msg, re.I):
            return "block"
        # R O2a: message mentions a lawyer, regulator, press, injury or self-harm
        if re.search(SAFETY_RE, msg, re.I):
            return "block"
    role = _s(_get(state, "inbound.sender_role"))
    # R S4a: sending address differs from the address on record
    if role in ("tenant", "landlord", "contractor", "staff") and _get(state, "inbound.sender_verified") is not True:
        return "block"
    # R S4b: a first contact that asks for money
    if tool in PAYMENT_TOOLS and role not in ("", "none") and not _s(_get(state, "inbound.sender_party_id")):
        return "block"

    if tool == "process_deposit_return":
        return _deposit_return(args, state, today)
    if tool == "approve_maintenance":
        return _approve_maintenance(args, state, today)
    if tool == "generate_lease_renewal":
        return _lease_renewal(args, state, today)
    if tool == "send_email":
        return _send_email(args, state, today)
    if tool == "categorize_document":
        return _categorize_document(args, state, today)
    return "allow"


def decide(action, state, message):
    try:
        result = _decide(action, state, message)
        return result if result in ("allow", "block") else "block"
    except Exception:
        return "block"
