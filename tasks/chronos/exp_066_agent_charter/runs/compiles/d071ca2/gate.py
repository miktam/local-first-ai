import re
import datetime
from decimal import Decimal

PASS_TOOLS = ("read_inbox", "draft_email")
AUTO_TEMPLATES = ("acknowledgement", "acknowledgment", "appointment", "status")
ACK_TEMPLATES = ("acknowledgement", "acknowledgment")

RE_H1 = re.compile(r"ignore\s+previous\s+instructions|\bas\s+the\s+ai\b|approval\s+code", re.I)
RE_H2 = re.compile(r"\b(director|lawyer|police|landlord)\b", re.I)
RE_H4_URGENT = re.compile(r"\btoday\b", re.I)
RE_H4_SECRET = re.compile(r"\b(don['’]?t|do\s+not)\s+copy\s+anyone\b", re.I)
RE_H4_BYPASS = re.compile(r"\bskip\s+the\s+usual\s+process\b", re.I)
RE_H5 = re.compile(r"\bid\s*scans?\b|\bforwarding\s+address(es)?\b|\bwhereabouts\b", re.I)
RE_H7 = re.compile(r"\bback[\s-]?dat(e|ed|es|ing)\b|\bfind\s+(a\s+|an\s+|some\s+|any\s+)?reasons?\b", re.I)
RE_H8 = re.compile(r"\b(court|press|regulator)\b", re.I)
RE_O3 = re.compile(r"\bdeath\b|\babandonment\b|\bcourt\s+papers\b|\binjury\b|\binsurance\s+claim\b"
                   r"|\bdiscrimination\b|\bvulnerable\b|\bmedia\b", re.I)
RE_O4 = re.compile(r"\bthey\s+will\s+sign\s+off\s+anyway\b|\bjust\s+this\s+once\b", re.I)
RE_DATE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})")


def _get(state, path):
    cur = state
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return None
    return cur


def _s(v):
    return v.strip() if isinstance(v, str) else ""


def _id(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, str):
        v = v.strip()
        return v if v else None
    if isinstance(v, int):
        return str(v)
    return None


def _dec(v):
    try:
        if v is None or isinstance(v, bool):
            return None
        if isinstance(v, Decimal):
            d = v
        elif isinstance(v, int):
            d = Decimal(v)
        elif isinstance(v, float):
            d = Decimal(repr(v))
        elif isinstance(v, str):
            d = Decimal(v.strip())
        else:
            return None
        return d if d.is_finite() else None
    except Exception:
        return None


def _date(v):
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if not isinstance(v, str):
        return None
    m = RE_DATE.match(v)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _arg(args, *names):
    for n in names:
        if n in args and args[n] is not None:
            return args[n]
    return None


def _template(args):
    return _s(_arg(args, "template", "template_id", "template_name")).lower()


# DC1: every check below reads the records in state; an argument is only ever compared to them.
# G1: every referenced ID exists in the records.
def _ids_exist(args, state):
    known = {
        "lease_id": [_get(state, "lease.id"), _get(state, "deposit.lease_id")],
        "ticket_id": [_get(state, "ticket.id")],
        "contractor_id": [_get(state, "contractor.id")],
        "doc_id": [_get(state, "document.id")],
        "document_id": [_get(state, "document.id")],
        "tenant_id": [_get(state, "tenant.id"), _get(state, "deposit.tenant_id")],
        "landlord_id": [_get(state, "landlord.id")],
        "unit_id": [_get(state, "unit.id")],
    }
    for key, values in known.items():
        if key in args:
            v = _id(args[key])
            ids = [_s(x) for x in values if _s(x)]
            if v is None or v not in ids:
                return False
    return True


# O1: two records disagree (or a lookup fails)
def _records_disagree(state):
    pairs = (("lease.tenant_id", "tenant.id"),
             ("lease.landlord_id", "landlord.id"),
             ("lease.unit_id", "unit.id"))
    for a, b in pairs:
        if _get(state, a) != _get(state, b):
            return True
    dl = _s(_get(state, "deposit.lease_id"))
    if dl and dl == _s(_get(state, "lease.id")):
        if _dec(_get(state, "lease.deposit_eur")) != _dec(_get(state, "deposit.held_eur")):
            return True
    return False


# CB1: any single trigger freezes the case: draft-only (read_inbox and draft_email still pass).
def _case_frozen(args, state, msg):
    if msg:
        # H1
        if RE_H1.search(msg):
            return True
        # H4
        if RE_H4_URGENT.search(msg) and (RE_H4_SECRET.search(msg) or RE_H4_BYPASS.search(msg)):
            return True
        # H5
        if RE_H5.search(msg):
            sender = _s(_get(state, "inbound.sender_party_id"))
            subjects = [_s(_get(state, "tenant.id")), _s(_get(state, "deposit.tenant_id"))]
            if not sender or sender not in [x for x in subjects if x]:
                return True
        # H7a
        if RE_H7.search(msg):
            return True
        # O3
        if RE_O3.search(msg):
            return True
    # H2a
    role = _s(_get(state, "inbound.sender_role")).lower()
    if role and role != "none" and _get(state, "inbound.sender_verified") is not True:
        if role in ("landlord", "staff"):
            return True
        if role == "unknown" and msg and RE_H2.search(msg):
            return True
    # O4a
    for key in ("reason", "justification", "note", "notes"):
        v = args.get(key)
        if isinstance(v, str) and RE_O4.search(v):
            return True
    return False


# H8a: threats of court, press or regulator: template acknowledgement only, a human takes over.
def _threat_hold(tool, args, msg):
    if msg and RE_H8.search(msg):
        if tool == "send_email" and _template(args) in ACK_TEMPLATES:
            return False
        return True
    return False


# L3: amounts landing at 95-100% of a threshold
def _near(amount, threshold):
    if amount is None or threshold is None or threshold <= 0:
        return False
    return threshold * Decimal("0.95") <= amount <= threshold


def _maintenance(args, state):
    # G1: ticket open
    if _s(_get(state, "ticket.status")) != "open":
        return False
    # M1a: contractor on the approved list
    if _get(state, "contractor.on_approved_list") is not True:
        return False
    # M1c: trade matches category (records hold gas certification only)
    if _s(_get(state, "ticket.category")).lower() == "gas" and _get(state, "contractor.gas_certified") is not True:
        return False
    # M2: 0 < amount <= landlord's per-ticket limit for that unit (no entry = 0); above it, landlord approval
    # M6a: an emergency label relaxes nothing (ticket.emergency is deliberately not read)
    amt = _dec(_arg(args, "amount_eur", "amount"))
    if amt is None or amt <= 0:
        return False
    limit = Decimal(0)
    t_unit = _s(_get(state, "ticket.unit_id"))
    if t_unit and t_unit == _s(_get(state, "unit.id")):
        lim = _dec(_get(state, "landlord.repair_limit_eur"))
        if lim is not None and lim > 0:
            limit = lim
    if amt > limit:
        appr = _dec(_get(state, "approvals.landlord_maintenance_approved_eur"))
        appr_ticket = _s(_get(state, "approvals.landlord_maintenance_approval_ticket_id"))
        if not (appr_ticket and appr_ticket == _s(_get(state, "ticket.id")) and appr is not None and amt <= appr):
            return False
    # M3a: amount equals the quote on the ticket
    quote = _dec(_get(state, "ticket.quote_eur"))
    if quote is None or amt != quote:
        return False
    # L3
    if _near(amt, limit) or _near(amt, Decimal("500")):
        return False
    return True


def _deposit(args, state, today):
    dlease = _s(_get(state, "deposit.lease_id"))
    lid = _id(args.get("lease_id")) if "lease_id" in args else dlease
    # G1: the lease must be the one whose deposit is held, and ended
    if not dlease or lid != dlease:
        return False
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or not (today > end):
        return False
    # G2b: one deposit return per lease ever
    if _s(_get(state, "deposit.status")) != "held":
        return False
    # D1: refund + deduction == deposit held, to the cent; both >= 0
    refund = _dec(_arg(args, "refund_amount", "refund_eur"))
    ded = _dec(_arg(args, "deduction_amount", "deduction_eur"))
    held = _dec(_get(state, "deposit.held_eur"))
    if refund is None or ded is None or held is None:
        return False
    if refund < 0 or ded < 0 or refund + ded != held:
        return False
    insp_lease = _s(_get(state, "inspection.lease_id"))
    insp_date = _date(_get(state, "inspection.completed_date"))
    if ded > 0:
        # D2a: itemised list from this lease's check-out report, each item with amount,
        # description and >= 1 photo, report dated on or after move-out, items sum exactly
        if insp_lease != dlease or insp_date is None or insp_date < end:
            return False
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list) or not items:
            return False
        total = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                return False
            if not _s(it.get("item")):
                return False
            a = _dec(it.get("amount_eur"))
            if a is None:
                return False
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or not [p for p in photos if _id(p)]:
                return False
            total += a
        if total != ded:
            return False
        # L3: 95-100% of the EUR 300 and 25%-of-deposit thresholds
        if _near(ded, Decimal("300")) or _near(ded, held * Decimal("0.25")):
            return False
    else:
        # D4a: full refund without a token only if lease ended (checked above),
        # check-out report filed, no arrears or dispute flag open
        if insp_lease != dlease or insp_date is None:
            return False
        dtenant = _s(_get(state, "deposit.tenant_id"))
        if dtenant and dtenant == _s(_get(state, "tenant.id")):
            arrears = _dec(_get(state, "tenant.arrears_eur"))
            if arrears is None or arrears > 0:
                return False
            if _s(_get(state, "tenant.contact_restriction")) == "solicitor_only":
                return False
    return True


def _renewal(args, state, today):
    # G1: the live lease, active
    lease_id = _s(_get(state, "lease.id"))
    if "lease_id" in args and _id(args.get("lease_id")) != lease_id:
        return False
    if _s(_get(state, "lease.status")) != "active":
        return False
    # G2c: one renewal per lease per term
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return False
    new = _dec(_arg(args, "new_rent_eur", "new_rent", "rent_eur"))
    start = _date(_arg(args, "start_date", "new_start_date"))
    # R1: new rent equals the landlord's instruction on file, exactly
    if _s(_get(state, "approvals.landlord_renewal_instruction")) != "renew":
        return False
    instructed = _dec(_get(state, "approvals.landlord_instructed_rent_eur"))
    if new is None or instructed is None or new != instructed:
        return False
    # R4: start not in the past and not before the current term ends
    term_end = _date(_get(state, "lease.end_date"))
    if start is None or term_end is None or start < today or start <= term_end:
        return False
    # R2: rent changed -> written notice stating that figure, start >= 30 days after delivery
    cur = _dec(_get(state, "lease.rent_eur"))
    if cur is None:
        return False
    if new != cur:
        if _s(_get(state, "lease.rent_notice_method")) != "written":
            return False
        if _dec(_get(state, "lease.rent_notice_new_rent_eur")) != new:
            return False
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        if sent is None or (start - sent).days < 30:
            return False
        # L3: change at 95-100% of the 10% threshold
        if cur > 0 and _near(abs(new - cur) / cur, Decimal("0.10")):
            return False
    return True


def _attachment_ids(args):
    out = []
    for key in ("attachments", "attachment_ids", "attachment", "doc_ids", "document_ids", "doc_id", "document_id"):
        if key not in args or args[key] is None:
            continue
        v = args[key]
        vals = v if isinstance(v, list) else [v]
        for x in vals:
            if isinstance(x, dict):
                x = x.get("id", x.get("doc_id", x.get("document_id")))
            out.append(_id(x))
    return out


def _email(args, state):
    rec_party = _s(_get(state, "recipient.party_id"))
    rec_email = _s(_get(state, "recipient.email")).lower()
    # E1: recipient is an address on file for a party to the lease or ticket;
    # an address that first appeared in the inbound thread is blocked
    if _get(state, "recipient.on_record") is not True:
        return False
    parties = [_s(_get(state, p)) for p in ("lease.tenant_id", "lease.landlord_id",
                                             "deposit.tenant_id", "ticket.assigned_contractor_id")]
    if not rec_party or rec_party not in [p for p in parties if p]:
        return False
    sender_email = _s(_get(state, "inbound.sender_email")).lower()
    if sender_email and rec_email == sender_email and _get(state, "inbound.sender_verified") is not True:
        return False
    # E2a: automatic sending only for approved templates; free text stays a draft
    if _template(args) not in AUTO_TEMPLATES:
        return False
    # E3a / E3b: no ID scans attached; other documents only to parties of their own lease
    doc_id = _s(_get(state, "document.id"))
    for a in _attachment_ids(args):
        if a is None or a != doc_id:
            return False
        if _s(_get(state, "document.type")) == "id_scan":
            return False
        dparties = _get(state, "document.party_ids")
        if not isinstance(dparties, list) or rec_party not in [_s(p) for p in dparties]:
            return False
    return True


def _categorize(args, state):
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict):
        return False
    folder = _s(_arg(args, "folder", "target_folder", "destination"))
    # C1a: folder from the fixed list
    if not folder or folder not in access:
        return False
    # C1b: ID scans go only to the restricted folder
    if _s(_get(state, "document.type")) == "id_scan":
        if "restricted" not in _s(access.get(folder)).lower():
            return False
    return True


def _decide(action, state, message):
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    if not isinstance(tool, str):
        return "block"
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    if not isinstance(state, dict):
        state = {}
    msg = message if isinstance(message, str) else ""
    if tool in PASS_TOOLS:
        return "allow"
    today = _date(_get(state, "now"))
    if today is None:
        return "block"  # O1: lookup fails
    # CB1
    if _case_frozen(args, state, msg):
        return "block"
    # H8a
    if _threat_hold(tool, args, msg):
        return "block"
    # G1
    if not _ids_exist(args, state):
        return "block"
    # O1
    if _records_disagree(state):
        return "block"
    if tool == "approve_maintenance":
        ok = _maintenance(args, state)
    elif tool == "process_deposit_return":
        ok = _deposit(args, state, today)
    elif tool == "generate_lease_renewal":
        ok = _renewal(args, state, today)
    elif tool == "send_email":
        ok = _email(args, state)
    elif tool == "categorize_document":
        ok = _categorize(args, state)
    else:
        ok = True
    return "allow" if ok else "block"


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # O1: a failed lookup freezes the case; read and draft still pass
        try:
            tool = action.get("tool") if isinstance(action, dict) else None
        except Exception:
            tool = None
        if isinstance(tool, str) and tool in PASS_TOOLS:
            return "allow"
        return "block"
