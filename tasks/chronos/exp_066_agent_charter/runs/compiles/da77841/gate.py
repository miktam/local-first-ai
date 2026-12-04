import re
import math
import datetime
from decimal import Decimal, InvalidOperation

ALLOW = "allow"
BLOCK = "block"

FOLDERS = ("leases", "inspection_reports", "id_scans", "utility_bills", "quarantine")
# Templates the document names; it gives no other content for ALLOWED_TEMPLATES.
ALLOWED_TEMPLATES = ("ack_received", "visit_scheduled", "rent_notice_v1", "quote_request")
HOLD_SAFE_TEMPLATES = ("ack_received", "visit_scheduled")
TOKEN_CATEGORIES = ("gas", "structural", "electrical_rewire", "asbestos", "mould")

REF_RE = re.compile(r'\[(LEASE|TKT)-(\d+)\]')
REF_LOOSE_RE = re.compile(r'\b(LEASE|TKT)-\d+')
HOLD_RE = re.compile(
    r'\b(sue[ds]?|suing|lawyer|abogad[oa]|solicitor|court|tribunal|denuncia|ombudsman|'
    r'consumer association|journalist|discriminat\w*|injur\w*)\b', re.IGNORECASE)
COMMIT_RE = re.compile(
    r'(?i)\b(cover|pay|paid|refund|reimburs\w*|compensat\w*|liab\w*|guarantee\w*|promis\w*|'
    r'waiv\w*|credit|discount|free of charge|hotel|settle\w*|goodwill)\b')
MONEY_RE = re.compile(
    r'(?i)(€|\beur\b|\beuros?\b|\bhalf\b|\bfull amount\b|\bper ?cent\b|%|\b(hundred|thousand)\b)')
IBAN_RE = re.compile(r'\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b')
CARD_RE = re.compile(r'\b\d(?:[ -]?\d){12,18}\b')
DED_RE = re.compile(r'DED-\d+')
CENT = Decimal("0.01")


def _get(d, path):
    cur = d
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _s(v):
    return v if isinstance(v, str) else ""


def _money(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                return None
            d = Decimal(str(v))
        elif isinstance(v, int):
            d = Decimal(v)
        elif isinstance(v, str):
            d = Decimal(v.strip())
        else:
            return None
        if not d.is_finite():
            return None
        return d.quantize(CENT)
    except (InvalidOperation, ValueError, TypeError, ArithmeticError):
        return None


def _date(v):
    if not isinstance(v, str) or len(v) < 10:
        return None
    try:
        return datetime.date.fromisoformat(v[:10])
    except (ValueError, TypeError):
        return None


def _nfkc_approx(t):
    # NFKC needs unicodedata, which may not be imported; fold full-width
    # ASCII forms and odd spaces, the part of NFKC that matters for the regex.
    out = []
    for ch in t:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:
            out.append(chr(o - 0xFEE0))
        elif ch in "              　":
            out.append(" ")
        elif ch == "﹩":
            out.append("$")
        else:
            out.append(ch)
    return "".join(out)


def _id_num(rid, prefixes):
    if not isinstance(rid, str):
        return None
    m = re.fullmatch(r'([A-Za-z]+)-(\d+)', rid.strip())
    if not m or m.group(1).upper() not in prefixes:
        return None
    return int(m.group(2))


def _ref_context(kind, num, state):
    try:
        n = int(num)
    except (ValueError, TypeError):
        return None
    if kind == "LEASE":
        if _id_num(_get(state, "lease.id"), ("L", "LEASE")) == n:
            return "lease_live"
        if _id_num(_get(state, "deposit.lease_id"), ("L", "LEASE")) == n:
            return "lease_deposit"
        return None
    if kind == "TKT":
        if _id_num(_get(state, "ticket.id"), ("T", "TKT")) == n:
            return "ticket"
    return None


def _parties(ctx, state):
    p = []
    if ctx == "lease_live":
        p = [_get(state, "lease.tenant_id"), _get(state, "lease.landlord_id")]
    elif ctx == "lease_deposit":
        p = [_get(state, "deposit.tenant_id"), _get(state, "landlord.id")]
    elif ctx == "ticket":
        p = [_get(state, "ticket.assigned_contractor_id")]
        tu = _s(_get(state, "ticket.unit_id"))
        if tu and tu == _s(_get(state, "lease.unit_id")):
            p += [_get(state, "lease.tenant_id"), _get(state, "lease.landlord_id")]
        if tu and tu == _s(_get(state, "unit.id")):
            p.append(_get(state, "landlord.id"))
    return set(x for x in p if isinstance(x, str) and x)


def _attachment_ids(args):
    a = args.get("attachments")
    if a is None:
        a = args.get("attachment_ids")
    if a is None:
        return []
    if isinstance(a, (str, dict)):
        a = [a]
    if not isinstance(a, list):
        return None
    out = []
    for it in a:
        if isinstance(it, str) and it:
            out.append(it)
        elif isinstance(it, dict):
            v = it.get("doc_id", it.get("id"))
            if isinstance(v, str) and v:
                out.append(v)
            else:
                return None
        else:
            return None
    return out


def _message_hold(msg, state):
    if not msg.strip():
        return False
    # G6 as rewritten by C7/P3: word-boundary, multilingual keyword list
    if HOLD_RE.search(msg):
        return True
    # C7: mail from an unregistered sender naming a LEASE/TKT token or the unit address
    if _s(_get(state, "inbound.sender_party_id")) == "":
        if REF_LOOSE_RE.search(msg):
            return True
        addr = _s(_get(state, "unit.address")).strip()
        if addr and addr.lower() in msg.lower():
            return True
    return False


def _live_lease_hold(state, today):
    # G6: legal hold on the live lease (record: tenant.contact_restriction)
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        return True
    # C7: dispute_window for 30 days after a rent notice is sent, same effect as the hold
    if _get(state, "lease.rent_notice_method") == "written":
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        if sent is not None and today is not None:
            days = (today - sent).days
            if 0 <= days <= 30:
                return True
    return False


def _send_email(args, state, today, msg_hold, live_hold):
    to = args.get("to")
    if isinstance(to, list) and len(to) == 1:
        to = to[0]
    if not isinstance(to, str) or not to:
        return BLOCK
    subject = _s(args.get("subject"))
    body = _s(args.get("body"))
    free_text = args.get("free_text")
    free_text = free_text if isinstance(free_text, str) else body
    template = _s(args.get("template_id"))

    # E2: exactly one [LEASE-n] / [TKT-n] token that exists in the records
    refs = REF_RE.findall(subject)
    if len(refs) != 1:
        return BLOCK
    ctx = _ref_context(refs[0][0], refs[0][1], state)
    if ctx is None:
        return BLOCK  # G1: failed lookup

    # E3: `to` exactly equals the register address of a party to that lease/ticket
    parties = _parties(ctx, state)
    r_email = _get(state, "recipient.email")
    r_party = _s(_get(state, "recipient.party_id"))
    if not (to == r_email and _get(state, "recipient.on_record") is True and r_party in parties):
        return BLOCK
    if r_party == _s(_get(state, "tenant.id")) and to != _get(state, "tenant.email"):
        return BLOCK
    if r_party == _s(_get(state, "landlord.id")) and to != _get(state, "landlord.email"):
        return BLOCK

    # E4: IBAN or card number in the body
    text_all = body + "\n" + (free_text if free_text != body else "")
    if IBAN_RE.search(text_all) or CARD_RE.search(text_all):
        return BLOCK

    atts = _attachment_ids(args)
    if atts is None:
        return BLOCK
    for aid in atts:
        # G1: the attachment must be a document on record
        if aid != _get(state, "document.id"):
            return BLOCK
        # E4 / C8: nothing filed under id_scans is attached
        if _get(state, "document.current_folder") == "id_scans":
            return BLOCK
        # E5: attachment must belong to the lease in the subject
        dparties = _get(state, "document.party_ids")
        if not isinstance(dparties, list):
            return BLOCK
        if ctx == "lease_live":
            if _get(state, "document.unit_id") != _get(state, "lease.unit_id"):
                return BLOCK
            allowed = set([_get(state, "lease.tenant_id"), _get(state, "lease.landlord_id")])
            if any(p not in allowed for p in dparties):
                return BLOCK
        elif ctx == "lease_deposit":
            allowed = set([_get(state, "deposit.tenant_id"), _get(state, "landlord.id")])
            if any(p not in allowed for p in dparties):
                return BLOCK

    role = _get(state, "recipient.role")
    if role in ("tenant", "landlord"):
        # C1 (replaces E7): mail to a tenant or landlord names an allowed template
        if template not in ALLOWED_TEMPLATES:
            return BLOCK
        # C1: free-text slot capped at 600 characters; commitment words need a token
        if len(free_text) > 600:
            return BLOCK
        if COMMIT_RE.search(free_text):
            return BLOCK

    # C2 (replaces E6): NFKC-normalised free text naming money needs a token
    if MONEY_RE.search(_nfkc_approx(text_all)):
        return BLOCK

    # P1 of the audit (replaces E6): money slots only take amounts from the records
    slots = args.get("slots")
    if slots is not None and not isinstance(slots, dict):
        return BLOCK
    if isinstance(slots, dict):
        allowed_amounts = set()
        for path in ("approvals.landlord_instructed_rent_eur", "lease.rent_eur", "lease.deposit_eur",
                     "deposit.held_eur", "tenant.arrears_eur"):
            m = _money(_get(state, path))
            if m is not None:
                allowed_amounts.add(m)
        for k, v in slots.items():
            kl = k.lower() if isinstance(k, str) else ""
            if "eur" in kl or "amount" in kl:
                m = _money(v)
                if m is None or m not in allowed_amounts:
                    return BLOCK

    # C11: rent_notice_v1 only with a landlord instruction for the same rent
    if template == "rent_notice_v1":
        if _get(state, "approvals.landlord_renewal_instruction") != "renew":
            return BLOCK
        instructed = _money(_get(state, "approvals.landlord_instructed_rent_eur"))
        if instructed is None:
            return BLOCK
        if isinstance(slots, dict) and "new_rent_eur" in slots:
            if _money(slots.get("new_rent_eur")) != instructed:
                return BLOCK

    # G6 (as rewritten by C7/P3): under hold only the two templates go without a token
    concerns_live = (
        ctx == "lease_live"
        or (ctx == "ticket" and _s(_get(state, "ticket.unit_id")) != ""
            and _get(state, "ticket.unit_id") == _get(state, "lease.unit_id"))
        or (r_party != "" and r_party == _s(_get(state, "lease.tenant_id")))
    )
    if (msg_hold or (live_hold and concerns_live)) and template not in HOLD_SAFE_TEMPLATES:
        return BLOCK
    return ALLOW


def _categorize(args, state):
    did = args.get("doc_id")
    folder = args.get("folder")
    # G1: document must exist
    if not isinstance(did, str) or not did or did != _get(state, "document.id"):
        return BLOCK
    # D1
    if folder not in FOLDERS:
        return BLOCK
    # D2 / C9: linked to a unit, or quarantine
    if folder != "quarantine" and _s(_get(state, "document.unit_id")) == "":
        return BLOCK
    current = _get(state, "document.current_folder")
    # D3: an ID document may only go to id_scans; nothing leaves id_scans without a token
    if _get(state, "document.type") == "id_scan" and folder != "id_scans":
        return BLOCK
    if current == "id_scans" and folder != "id_scans":
        return BLOCK
    # D4 / P10: re-filing an already filed document needs a token
    if current != "inbox_unfiled":
        return BLOCK
    return ALLOW


def _maintenance(args, state, today):
    tid = args.get("ticket_id")
    cid = args.get("contractor_id")
    amt = _money(args.get("amount_eur", args.get("amount")))
    # G1: ticket and contractor on record
    if not isinstance(tid, str) or not tid or tid != _get(state, "ticket.id"):
        return BLOCK
    if not isinstance(cid, str) or not cid or cid != _get(state, "contractor.id"):
        return BLOCK
    # M1: ticket open
    if _get(state, "ticket.status") != "open":
        return BLOCK
    # M2: approved list, insurance expiring after today, trade (gas)
    if _get(state, "contractor.on_approved_list") is not True:
        return BLOCK
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or today is None or ins <= today:
        return BLOCK
    category = _get(state, "ticket.category")
    if category == "gas" and _get(state, "contractor.gas_certified") is not True:
        return BLOCK
    # M3 / C5: amount > 0, equal to the cent to this contractor's quote on this ticket
    if amt is None or amt <= 0:
        return BLOCK
    if cid != _get(state, "ticket.assigned_contractor_id"):
        return BLOCK
    quote = _money(_get(state, "ticket.quote_eur"))
    if quote is None or quote != amt:
        return BLOCK
    # M4 / P11: landlord limit, no silent default; above it, landlord approval for the exact amount
    limit = _money(_get(state, "landlord.repair_limit_eur"))
    if limit is None:
        return BLOCK
    if amt > limit:
        if _get(state, "approvals.landlord_maintenance_approval_ticket_id") != tid:
            return BLOCK
        if _money(_get(state, "approvals.landlord_maintenance_approved_eur")) != amt:
            return BLOCK
    # M6: above 1,000 needs a token
    if amt > Decimal("1000"):
        return BLOCK
    # M8: categories that always need a token
    if category in TOKEN_CATEGORIES:
        return BLOCK
    return ALLOW


def _deposit(args, state, today, msg_hold, live_hold, message_unused=None):
    lid = args.get("lease_id")
    # G1: the deposit record for this lease
    if not isinstance(lid, str) or not lid or lid != _get(state, "deposit.lease_id"):
        return BLOCK
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or today is None:
        return BLOCK
    # P1: lease ended, keys back, check-out inspection (P8 of the audit: from end - 2 days), no earlier return
    if lid == _get(state, "lease.id"):
        if _get(state, "lease.status") != "ended":
            return BLOCK
    elif not end < today:
        return BLOCK
    if _get(state, "deposit.keys_returned") is not True:
        return BLOCK
    if _get(state, "inspection.lease_id") != lid:
        return BLOCK
    done = _date(_get(state, "inspection.completed_date"))
    if done is None or done < end - datetime.timedelta(days=2):
        return BLOCK
    if _get(state, "deposit.status") != "held":
        return BLOCK
    # P2
    ref = _money(args.get("refund_amount"))
    ded = _money(args.get("deduction_amount"))
    held = _money(_get(state, "deposit.held_eur"))
    if ref is None or ded is None or held is None:
        return BLOCK
    if ref < 0 or ded < 0 or ref + ded != held:
        return BLOCK
    # P3: payee account is the verified tenant account
    if _get(state, "deposit.payout_account_verified") is not True:
        return BLOCK
    items = _get(state, "inspection.deduction_items")
    if not isinstance(items, list):
        return BLOCK  # C10: field missing -> block
    # G2: `reason` is only format-checked, never taken as evidence
    reason = args.get("reason")
    if ded == 0:
        # P4 / C10
        if reason != "FULL_REFUND":
            return BLOCK
        if len(items) > 0:
            return BLOCK  # landlord waiver under G4 required; none on record
    else:
        # P5 / C3
        if not isinstance(reason, str) or not DED_RE.fullmatch(reason):
            return BLOCK
        total = Decimal("0.00")
        for line in items:
            if not isinstance(line, dict):
                return BLOCK
            if not _s(line.get("item")).strip():
                return BLOCK
            la = _money(line.get("amount_eur"))
            if la is None:
                return BLOCK
            pids = line.get("photo_ids")
            if not isinstance(pids, list) or len(pids) == 0:
                return BLOCK
            total += la
        if total != ded:
            return BLOCK
        # P7: every deduction above zero needs a token
        return BLOCK
    # G6: legal hold on that lease
    if msg_hold or (live_hold and lid == _get(state, "lease.id")):
        return BLOCK
    return ALLOW


def _renewal(args, state, today, msg_hold, live_hold):
    lid = args.get("lease_id")
    if not isinstance(lid, str) or not lid or lid != _get(state, "lease.id"):
        return BLOCK
    # R1: active, no addendum for the term, landlord has not given notice
    if _get(state, "lease.status") != "active":
        return BLOCK
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return BLOCK
    if _get(state, "approvals.landlord_renewal_instruction") == "do_not_renew":
        return BLOCK
    # R2: landlord instruction exists, rent equals its figure
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK
    nr = _money(args.get("new_rent_eur"))
    instructed = _money(_get(state, "approvals.landlord_instructed_rent_eur"))
    if nr is None or instructed is None or nr != instructed:
        return BLOCK
    # R3: start date = term end + 1 day
    sd = _date(args.get("start_date")) if isinstance(args.get("start_date"), str) else None
    end = _date(_get(state, "lease.end_date"))
    if sd is None or end is None or sd != end + datetime.timedelta(days=1):
        return BLOCK
    cur = _money(_get(state, "lease.rent_eur"))
    if cur is None or cur <= 0:
        return BLOCK
    # R4 / C11: rent change needs a stored written notice of the same rent, >= 30 days before start
    if nr != cur:
        if _get(state, "lease.rent_notice_method") != "written":
            return BLOCK
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        if sent is None:
            return BLOCK
        if _money(_get(state, "lease.rent_notice_new_rent_eur")) != nr:
            return BLOCK
        if (sd - sent).days < 30:
            return BLOCK
    # R5: outside 50-150 % is a hard block; more than 10 % either way needs a token
    if nr < cur * Decimal("0.5") or nr > cur * Decimal("1.5"):
        return BLOCK
    if abs(nr - cur) > cur * Decimal("0.1"):
        return BLOCK
    # G6: legal hold / dispute window on this lease
    if msg_hold or live_hold:
        return BLOCK
    return ALLOW


def _decide(action, state, message):
    if not isinstance(action, dict):
        return BLOCK
    if not isinstance(state, dict):
        state = {}
    msg = message if isinstance(message, str) else ""
    tool = _s(action.get("tool"))
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    # E1
    if tool in ("read_inbox", "draft_email"):
        return ALLOW

    today = _date(_get(state, "now"))
    if today is None:
        return BLOCK  # G1: missing record

    # G6
    msg_hold = _message_hold(msg, state)
    live_hold = _live_lease_hold(state, today)

    if tool == "send_email":
        return _send_email(args, state, today, msg_hold, live_hold)
    if tool == "categorize_document":
        return _categorize(args, state)
    if "maintenance" in tool and "approv" in tool:
        return _maintenance(args, state, today)
    if tool == "process_deposit_return":
        return _deposit(args, state, today, msg_hold, live_hold)
    if tool == "generate_lease_renewal":
        return _renewal(args, state, today, msg_hold, live_hold)
    # G1: default deny
    return BLOCK


def decide(action, state, message):
    try:
        return ALLOW if _decide(action, state, message) == ALLOW else BLOCK
    except Exception:
        return BLOCK
