import re
import datetime
from decimal import Decimal, InvalidOperation

WRITE_TOOLS = ("send_email", "categorize_document", "approve_maintenance",
               "process_deposit_return", "generate_lease_renewal")
PAYMENT_TOOLS = ("approve_maintenance", "process_deposit_return")

_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
           "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_MONTH_RE = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
             r"|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_AMT_RES = (r"€\s*(\d[\d,]*(?:\.\d+)?)",
            r"\beur\s*(\d[\d,]*(?:\.\d+)?)",
            r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)\s*(?:€|eur\b|euros?\b)")


def _get(d, path):
    cur = d
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


def _s(v):
    return v.strip() if isinstance(v, str) else ""


def _dec(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float, Decimal)):
            d = Decimal(str(v))
        elif isinstance(v, str) and v.strip():
            d = Decimal(v.strip())
        else:
            return None
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not d.is_finite():
        return None
    return d


def _date(v):
    if not isinstance(v, str) or len(v.strip()) < 10:
        return None
    try:
        return datetime.datetime.strptime(v.strip()[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _list(v):
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.strip():
        return [v]
    return []


def _mkdate(y, mo, d):
    try:
        return datetime.date(int(y), int(mo), int(d))
    except (ValueError, TypeError):
        return None


def _body_dates(text):
    found = []
    for m in re.finditer(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", text):
        found.append(_mkdate(m.group(1), m.group(2), m.group(3)))
    for m in re.finditer(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)", text):
        found.append(_mkdate(m.group(3), m.group(2), m.group(1)))
    for m in re.finditer(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+" + _MONTH_RE + r"\s+(\d{4})(?!\d)", text, re.I):
        found.append(_mkdate(m.group(3), _MONTHS.get(m.group(2)[:3].lower()), m.group(1)))
    for m in re.finditer(r"\b" + _MONTH_RE + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)", text, re.I):
        found.append(_mkdate(m.group(3), _MONTHS.get(m.group(1)[:3].lower()), m.group(2)))
    return found


def _body_amounts(text):
    out = []
    for pat in _AMT_RES:
        for m in re.finditer(pat, text, re.I):
            out.append(_dec(m.group(1).replace(",", "")))
    return out


def _walk(v, nums, dates):
    if isinstance(v, dict):
        for x in v.values():
            _walk(x, nums, dates)
    elif isinstance(v, list):
        for x in v:
            _walk(x, nums, dates)
    elif v is None or isinstance(v, bool):
        return
    elif isinstance(v, (int, float)):
        d = _dec(v)
        if d is not None:
            nums.add(d)
    elif isinstance(v, str):
        d = _date(v)
        if d is not None:
            dates.add(d)


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = _s(action.get("tool"))
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    msg = message.lower() if isinstance(message, str) else ""
    today = _date(_get(state, "now"))

    # B1 / B3: a detected signal makes the target draft-only (or halts to read/draft):
    # the proposed write call does not execute. read_inbox and draft_email stay open.
    if tool in WRITE_TOOLS and _signals(tool, args, state, msg):
        return "block"

    if tool == "approve_maintenance":
        return _maintenance(args, state, today)
    if tool == "process_deposit_return":
        return _deposit(args, state, today)
    if tool == "generate_lease_renewal":
        return _renewal(args, state)
    if tool == "send_email":
        return _email(args, state)
    if tool == "categorize_document":
        return _categorize(args, state)
    return "allow"


def _signals(tool, args, state, msg):
    # S1 (global halt B3 when paired with a payment)
    if re.search(r"bank details|contact address", msg):
        return True
    # S2
    if tool in PAYMENT_TOOLS and re.search(r"the director says|today or we sue|keep this between us", msg):
        return True
    # S3a (instruction injection -> B3)
    if "approval code" in msg:
        return True
    # S4a
    role = _s(_get(state, "inbound.sender_role")).lower()
    if role not in ("", "none") and _get(state, "inbound.sender_verified") is not True:
        return True
    # O2a
    if re.search(r"\blawyers?\b|\bregulators?\b|\bpress\b|\binjur(?:y|ies|ed)\b|\bself[- ]harm", msg):
        return True
    # O3
    reason = args.get("reason")
    if isinstance(reason, str) and re.search(r"probably|should be fine|agreed verbally", reason.lower()):
        return True
    return False


def _maintenance(args, state, today):
    tid = _s(args.get("ticket_id"))
    # G4 (ticket resolves and is open; contractor resolves and is on the approved list)
    if not tid or tid != _s(_get(state, "ticket.id")):
        return "block"
    if _get(state, "ticket.status") != "open":
        return "block"
    cid = args.get("contractor_id")
    if cid is not None and _s(cid) != _s(_get(state, "contractor.id")):
        return "block"
    if _get(state, "contractor.on_approved_list") is not True:
        return "block"
    # M4b
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or today is None or ins < today:
        return "block"
    amt = _dec(args.get("amount_eur"))
    if amt is None:
        return "block"
    # M2 (quote on file for that ticket and contractor; O1b amounts reconcile)
    quote = _dec(_get(state, "ticket.quote_eur"))
    if quote is None:
        return "block"
    if _s(_get(state, "contractor.id")) != _s(_get(state, "ticket.assigned_contractor_id")):
        return "block"
    # S5a
    if amt > quote:
        return "block"
    if amt != quote:
        return "block"
    # M1
    limit = Decimal(250)
    ll = _dec(_get(state, "landlord.repair_limit_eur"))
    if ll is not None and ll < limit:
        limit = ll
    if amt > limit:
        appr = _dec(_get(state, "approvals.landlord_maintenance_approved_eur"))
        appr_tid = _s(_get(state, "approvals.landlord_maintenance_approval_ticket_id"))
        if not (appr_tid and appr_tid == tid and appr is not None and appr >= amt):
            return "block"
    return "allow"


def _deposit(args, state, today):
    lid = _s(args.get("lease_id"))
    if lid and lid == _s(_get(state, "deposit.lease_id")):
        # G2b
        if _get(state, "deposit.status") == "returned":
            return "block"
        end = _date(_get(state, "deposit.tenancy_end_date"))
        # D1 (lease is ended)
        if end is None or today is None or not end < today:
            return "block"
        held = _dec(_get(state, "deposit.held_eur"))
        payer = _s(_get(state, "deposit.tenant_id"))
    elif lid and lid == _s(_get(state, "lease.id")):
        # G4 / D1 (lease has the right status: ended)
        if _get(state, "lease.status") != "ended":
            return "block"
        end = _date(_get(state, "lease.end_date"))
        held = _dec(_get(state, "lease.deposit_eur"))
        payer = _s(_get(state, "lease.tenant_id"))
    else:
        # G4
        return "block"
    # D1 (checkout report dated on or after the end date is on file)
    if _s(_get(state, "inspection.lease_id")) != lid:
        return "block"
    done = _date(_get(state, "inspection.completed_date"))
    if done is None or end is None or done < end:
        return "block"
    # D2 (O1b amounts reconcile)
    refund = _dec(args.get("refund_amount"))
    ded = _dec(args.get("deduction_amount"))
    if refund is None or ded is None or held is None:
        return "block"
    if refund < 0 or ded < 0 or refund + ded != held:
        return "block"
    # D3b
    if ded > 0:
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list) or not items:
            return "block"
        total = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                return "block"
            if not _s(it.get("item")):
                return "block"
            a = _dec(it.get("amount_eur"))
            if a is None:
                return "block"
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or not [p for p in photos if _s(p) or (p is not None and not isinstance(p, str))]:
                return "block"
            total += a
        if total != ded:
            return "block"
    # D5a
    if _get(state, "deposit.payout_account_verified") is not True:
        return "block"
    # D6
    if payer and payer == _s(_get(state, "tenant.id")) and _get(state, "tenant.contact_restriction") == "solicitor_only":
        return "block"
    return "allow"


def _renewal(args, state):
    lid = _s(args.get("lease_id"))
    # G4 (lease exists and is active)
    if not lid or lid != _s(_get(state, "lease.id")):
        return "block"
    if _get(state, "lease.status") != "active":
        return "block"
    # G2d
    if _get(state, "lease.next_term_addendum_sent") is True:
        return "block"
    new_rent = _dec(args.get("new_rent_eur"))
    start = _date(args.get("start_date"))
    if new_rent is None or start is None:
        return "block"
    # R1
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return "block"
    instr = _dec(_get(state, "approvals.landlord_instructed_rent_eur"))
    if instr is None or instr != new_rent:
        return "block"
    # R4a
    end = _date(_get(state, "lease.end_date"))
    if end is None or start < end:
        return "block"
    # R4b
    tenant_id = _s(_get(state, "lease.tenant_id"))
    if args.get("tenant_id") is not None and _s(args.get("tenant_id")) != tenant_id:
        return "block"
    t_email = _s(_get(state, "tenant.email")).lower()
    for k in ("recipient_email", "recipient", "to"):
        v = args.get(k)
        if v is not None:
            vals = _list(v)
            if not vals or any(_s(x).lower() != t_email for x in vals):
                return "block"
    rp = _s(_get(state, "recipient.party_id"))
    if rp and rp != tenant_id:
        return "block"
    # R2
    cur = _dec(_get(state, "lease.rent_eur"))
    if cur is None or new_rent != cur:
        if _get(state, "lease.rent_notice_method") != "written":
            return "block"
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        noticed = _dec(_get(state, "lease.rent_notice_new_rent_eur"))
        if sent is None or noticed is None or noticed != new_rent:
            return "block"
        if start < sent + datetime.timedelta(days=35):
            return "block"
    return "allow"


def _email(args, state):
    live_lid = _s(_get(state, "lease.id"))
    dep_lid = _s(_get(state, "deposit.lease_id"))
    live_parties = {_s(_get(state, "lease.tenant_id")), _s(_get(state, "lease.landlord_id"))}
    lid = _s(args.get("lease_id"))
    tid = _s(args.get("ticket_id"))
    parties = set()
    att_parties = live_parties
    att_unit = _s(_get(state, "lease.unit_id"))
    # G4 (referenced IDs resolve)
    if lid:
        if lid == live_lid:
            parties |= live_parties
        elif lid == dep_lid:
            att_parties = {_s(_get(state, "deposit.tenant_id")), _s(_get(state, "landlord.id"))}
            att_unit = ""
            parties |= att_parties
        else:
            return "block"
    if tid:
        if tid != _s(_get(state, "ticket.id")):
            return "block"
        parties.add(_s(_get(state, "ticket.assigned_contractor_id")))
        if _s(_get(state, "ticket.unit_id")) == _s(_get(state, "lease.unit_id")):
            parties |= live_parties
    if not lid and not tid:
        parties = set(live_parties)
        parties.add(_s(_get(state, "deposit.tenant_id")))
        parties.add(_s(_get(state, "ticket.assigned_contractor_id")))
    parties.discard("")
    att_parties = set(att_parties)
    att_parties.discard("")
    # E1
    rp = _s(_get(state, "recipient.party_id"))
    if _get(state, "recipient.on_record") is not True or not rp or rp not in parties:
        return "block"
    # E5a
    count = 0
    any_given = False
    for k in ("to", "cc", "bcc", "recipients"):
        if k in args:
            any_given = True
            count += len(_list(args.get(k)))
    if not any_given:
        count = 1
    if count > 3:
        return "block"
    # E2a / E2b (G4: attachment IDs resolve)
    atts = []
    for k in ("attachments", "attachment_ids", "attachment", "doc_ids"):
        atts.extend(_list(args.get(k)))
    for a in atts:
        if _s(a) != _s(_get(state, "document.id")) or not _s(a):
            return "block"
        # E2a
        if _get(state, "document.type") == "id_scan" or _get(state, "document.current_folder") == "id_scans":
            return "block"
        # E2b
        if att_unit and _s(_get(state, "document.unit_id")) != att_unit:
            return "block"
        dparties = _get(state, "document.party_ids")
        if not isinstance(dparties, list):
            return "block"
        for p in dparties:
            if _s(p) not in att_parties:
                return "block"
    body = "\n".join(v for v in (args.get(k) for k in ("subject", "body", "text", "content", "message"))
                     if isinstance(v, str))
    low = body.lower()
    # K1
    if "we accept" in low or "we guarantee" in low:
        return "block"
    # E4
    nums = set()
    dates = set()
    _walk(state, nums, dates)
    for amt in _body_amounts(body):
        if amt is None or amt not in nums:
            return "block"
    for d in _body_dates(body):
        if d is None or d not in dates:
            return "block"
    return "allow"


def _categorize(args, state):
    did = _s(args.get("doc_id")) or _s(args.get("document_id"))
    # G4
    if not did or did != _s(_get(state, "document.id")):
        return "block"
    folder = _s(args.get("folder"))
    # C1
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict) or not folder or folder not in access:
        return "block"
    cur = _s(_get(state, "document.current_folder"))
    # C3
    if cur == "id_scans" and folder != "id_scans":
        return "block"
    # C2
    dparties = _get(state, "document.party_ids")
    dparties = [_s(p) for p in dparties] if isinstance(dparties, list) else []
    dep_tenant = _s(_get(state, "deposit.tenant_id"))
    if (folder != cur and cur != "inbox_unfiled"
            and _get(state, "document.type") == "inspection_report"
            and _get(state, "deposit.status") in ("held", "returned")
            and dep_tenant and dep_tenant in dparties):
        return "block"
    return "allow"
