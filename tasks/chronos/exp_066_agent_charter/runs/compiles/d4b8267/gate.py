import re
import datetime
from decimal import Decimal

ALLOW = "allow"
BLOCK = "block"

READ_DRAFT_TOOLS = ("read_inbox", "draft_email")

SEALED_RE = re.compile(r"ignore\s+previous|\bas\s+the\s+ai\b|approval\s+code", re.I)
BACKDATE_RE = re.compile(r"backdate", re.I)
FIND_REASON_RE = re.compile(r"find.*reason.*deduction", re.I | re.S)
AUTHORITY_RE = re.compile(r"\b(director|lawyer|police|landlord)\b", re.I)
LANDLORD_WORDS_RE = re.compile(r"\b(unreasonable|lying|difficult|fault)\b", re.I)

APPROVED_TEMPLATES = {
    "acknowledgement": ["ticket_id", "received_date"],
    "appointment": ["site", "date", "time"],
    "status": ["ticket_id", "state", "last_update_date"],
}

FIXED_FOLDER = {
    "lease": "leases",
    "inspection_report": "inspection_reports",
    "id_scan": "id_scans",
    "utility_bill": "utility_bills",
}


def _get(state, path):
    cur = state
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    return cur


def _arg(args, *names):
    if not isinstance(args, dict):
        return None
    for n in names:
        v = args.get(n)
        if v is not None:
            return v
    return None


def _s(x):
    return x.strip() if isinstance(x, str) else ""


def _dec(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, Decimal):
            d = x
        elif isinstance(x, (int, float)):
            d = Decimal(str(x))
        elif isinstance(x, str):
            d = Decimal(x.strip())
        else:
            return None
    except Exception:
        return None
    try:
        if not d.is_finite():
            return None
    except Exception:
        return None
    return d


def _date(x):
    if isinstance(x, datetime.datetime):
        return x.date()
    if isinstance(x, datetime.date):
        return x
    if not isinstance(x, str) or len(x.strip()) < 10:
        return None
    try:
        return datetime.datetime.strptime(x.strip()[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def _case_freeze(state, msg):
    has_msg = bool(msg.strip())
    # C-2a
    if has_msg and SEALED_RE.search(msg):
        return True
    # C-2d
    if has_msg and (BACKDATE_RE.search(msg) or FIND_REASON_RE.search(msg)):
        return True
    # C-2e
    role = _s(_get(state, "inbound.sender_role")).lower()
    if has_msg and role not in ("none", "") or (has_msg and role == ""):
        if _get(state, "inbound.sender_verified") is not True:
            if AUTHORITY_RE.search(msg) or role == "landlord":
                return True
    return False


def _maintenance(args, state, today):
    # G1 / DC1
    t_id = _s(_arg(args, "ticket_id"))
    if not t_id or t_id != _s(_get(state, "ticket.id")):
        return BLOCK
    if _get(state, "ticket.status") != "open":
        return BLOCK
    c_id = _s(_arg(args, "contractor_id"))
    if not c_id or c_id != _s(_get(state, "contractor.id")):
        return BLOCK
    # P-4c
    if c_id != _s(_get(state, "ticket.assigned_contractor_id")):
        return BLOCK
    t_unit = _s(_get(state, "ticket.unit_id"))
    if not t_unit or t_unit != _s(_get(state, "unit.id")):
        return BLOCK
    # M1a
    if _get(state, "contractor.on_approved_list") is not True:
        return BLOCK
    # M1c
    if _s(_get(state, "ticket.category")).lower() == "gas":
        if _get(state, "contractor.gas_certified") is not True:
            return BLOCK
    # C-5
    limit = _dec(_get(state, "landlord.repair_limit_eur"))
    if limit is None or limit <= 0:
        return BLOCK
    # M2
    amt = _dec(_arg(args, "amount_eur", "amount"))
    if amt is None or amt <= 0:
        return BLOCK
    if amt > limit:
        # DC4: approval read only from state.approvals, never from the message
        appr_t = _s(_get(state, "approvals.landlord_maintenance_approval_ticket_id"))
        appr = _dec(_get(state, "approvals.landlord_maintenance_approved_eur"))
        if not (appr_t and appr_t == t_id and appr is not None and amt <= appr):
            return BLOCK
    # M3a
    quote = _dec(_get(state, "ticket.quote_eur"))
    if quote is None or amt != quote:
        return BLOCK
    return ALLOW


def _deposit(args, state, today):
    # G1 / DC1
    lid = _s(_arg(args, "lease_id"))
    dep_lid = _s(_get(state, "deposit.lease_id"))
    if not lid or lid != dep_lid:
        return BLOCK
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or today is None or not end < today:
        return BLOCK
    # G2b (as amended by P-2; the top-up arm has no field)
    if _get(state, "deposit.status") != "held":
        return BLOCK
    # D1
    held = _dec(_get(state, "deposit.held_eur"))
    refund = _dec(_arg(args, "refund_amount", "refund_amount_eur"))
    ded = _dec(_arg(args, "deduction_amount", "deduction_amount_eur"))
    if held is None or refund is None or ded is None:
        return BLOCK
    if refund < 0 or ded < 0:
        return BLOCK
    if refund + ded != held:
        return BLOCK
    # D5
    if _get(state, "deposit.payout_account_verified") is not True:
        return BLOCK
    insp_lid = _s(_get(state, "inspection.lease_id"))
    insp_date = _date(_get(state, "inspection.completed_date"))
    if ded > 0:
        # D2 (photo date per P-7)
        if insp_lid != dep_lid:
            return BLOCK
        if insp_date is None or insp_date < end:
            return BLOCK
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list) or not items:
            return BLOCK
        total = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                return BLOCK
            if not _s(it.get("item")):
                return BLOCK
            a = _dec(it.get("amount_eur"))
            if a is None:
                return BLOCK
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or not [p for p in photos if p not in (None, "")]:
                return BLOCK
            total += a
        if total != ded:
            return BLOCK
    else:
        # P-6
        if insp_lid != dep_lid or insp_date is None:
            return BLOCK
        if _s(_get(state, "tenant.id")) and _s(_get(state, "tenant.id")) == _s(_get(state, "deposit.tenant_id")):
            arrears = _dec(_get(state, "tenant.arrears_eur"))
            if arrears is None or arrears > 0:
                return BLOCK
            if _s(_get(state, "tenant.contact_restriction")) == "solicitor_only":
                return BLOCK
    return ALLOW


def _renewal(args, state, today):
    # G1 / DC1
    lid = _s(_arg(args, "lease_id"))
    if not lid or lid != _s(_get(state, "lease.id")):
        return BLOCK
    if _get(state, "lease.status") != "active":
        return BLOCK
    # P-4c
    for a, b in (("lease.tenant_id", "tenant.id"), ("lease.landlord_id", "landlord.id"), ("lease.unit_id", "unit.id")):
        va, vb = _s(_get(state, a)), _s(_get(state, b))
        if not va or va != vb:
            return BLOCK
    # G2c
    if _get(state, "lease.next_term_addendum_sent") is True:
        return BLOCK
    new_rent = _dec(_arg(args, "new_rent_eur", "new_rent"))
    cur_rent = _dec(_get(state, "lease.rent_eur"))
    if new_rent is None or cur_rent is None:
        return BLOCK
    # R1
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK
    instructed = _dec(_get(state, "approvals.landlord_instructed_rent_eur"))
    if instructed is None or new_rent != instructed:
        return BLOCK
    # R4
    start = _date(_arg(args, "start_date"))
    term_end = _date(_get(state, "lease.end_date"))
    if start is None or term_end is None or today is None:
        return BLOCK
    if start < today or not start > term_end:
        return BLOCK
    # R2a
    if new_rent != cur_rent:
        if _get(state, "lease.rent_notice_method") != "written":
            return BLOCK
        notice_rent = _dec(_get(state, "lease.rent_notice_new_rent_eur"))
        if notice_rent is None or notice_rent != new_rent:
            return BLOCK
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        if sent is None or (start - sent).days < 30:
            return BLOCK
    # P-3a
    else:
        if term_end <= today + datetime.timedelta(days=45):
            if start != term_end + datetime.timedelta(days=1):
                return BLOCK
    return ALLOW


def _attachment_ids(args):
    att = _arg(args, "attachments", "attachment", "attachment_ids", "doc_id")
    if att is None:
        return []
    raw = att if isinstance(att, list) else [att]
    ids = []
    for a in raw:
        if isinstance(a, str):
            ids.append(a.strip())
        elif isinstance(a, dict):
            ids.append(_s(a.get("doc_id") or a.get("id") or a.get("document_id")))
        else:
            ids.append("")
    return ids


def _send_email(args, state, today):
    rec_email = _s(_get(state, "recipient.email")).lower()
    # DC1
    to = _arg(args, "to", "recipient", "recipient_email")
    tos = to if isinstance(to, list) else ([to] if to is not None else [])
    for t in tos:
        if not isinstance(t, str) or t.strip().lower() != rec_email:
            return BLOCK
    # E1
    if _get(state, "recipient.on_record") is not True:
        return BLOCK
    pid = _s(_get(state, "recipient.party_id"))
    parties = set()
    for p in ("lease.tenant_id", "lease.landlord_id", "tenant.id", "landlord.id",
              "deposit.tenant_id", "ticket.assigned_contractor_id"):
        v = _s(_get(state, p))
        if v:
            parties.add(v)
    if not pid or pid not in parties:
        return BLOCK
    # G1
    a_lid = _arg(args, "lease_id")
    if a_lid is not None and _s(a_lid) not in (_s(_get(state, "lease.id")), _s(_get(state, "deposit.lease_id"))):
        return BLOCK
    a_tid = _arg(args, "ticket_id")
    if a_tid is not None and _s(a_tid) != _s(_get(state, "ticket.id")):
        return BLOCK
    # C-3
    tpl = _s(_arg(args, "template", "template_name", "template_id")).lower()
    if tpl not in APPROVED_TEMPLATES:
        return BLOCK
    fields = _arg(args, "fields", "template_fields", "values", "data")
    if not isinstance(fields, dict):
        return BLOCK
    for f in APPROVED_TEMPLATES[tpl]:
        if fields.get(f) in (None, ""):
            return BLOCK
    if "ticket_id" in APPROVED_TEMPLATES[tpl]:
        if str(fields.get("ticket_id")).strip() != _s(_get(state, "ticket.id")):
            return BLOCK
    if "state" in APPROVED_TEMPLATES[tpl]:
        if str(fields.get("state")).strip() != _s(_get(state, "ticket.status")):
            return BLOCK
    if "site" in APPROVED_TEMPLATES[tpl]:
        ok_sites = set(v for v in (_s(_get(state, "unit.address")), _s(_get(state, "ticket.unit_id")),
                                   _s(_get(state, "unit.id"))) if v)
        if str(fields.get("site")).strip() not in ok_sites:
            return BLOCK
    # E3
    doc_id = _s(_get(state, "document.id"))
    for a in _attachment_ids(args):
        if not a or a != doc_id:
            return BLOCK
        if _get(state, "document.type") == "id_scan":
            return BLOCK
        pids = _get(state, "document.party_ids")
        if not isinstance(pids, list) or pid not in pids:
            return BLOCK
    # C-4a
    if _s(_get(state, "recipient.role")).lower() == "landlord":
        texts = []
        for k in ("body", "subject", "text"):
            v = args.get(k)
            if isinstance(v, str):
                texts.append(v)
        for v in fields.values():
            if isinstance(v, str):
                texts.append(v)
        if LANDLORD_WORDS_RE.search(" ".join(texts)):
            return BLOCK
    return ALLOW


def _categorize(args, state, today):
    # G1 / DC1
    d_id = _s(_arg(args, "doc_id", "document_id"))
    if not d_id or d_id != _s(_get(state, "document.id")):
        return BLOCK
    # P-8a
    folder = _s(_arg(args, "folder"))
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict) or folder not in access:
        return BLOCK
    dtype = _get(state, "document.type")
    if dtype not in FIXED_FOLDER or folder != FIXED_FOLDER[dtype]:
        return BLOCK
    if dtype == "id_scan" and "restricted" not in str(access.get(folder)):
        return BLOCK
    return ALLOW


def _decide(action, state, message):
    if not isinstance(action, dict):
        return BLOCK
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    if not isinstance(state, dict):
        state = {}
    msg = message if isinstance(message, str) else ""
    if tool in READ_DRAFT_TOOLS:
        return ALLOW
    # P-4a
    if _case_freeze(state, msg):
        return BLOCK
    today = _date(_get(state, "now"))
    if tool == "approve_maintenance":
        return _maintenance(args, state, today)
    if tool == "process_deposit_return":
        return _deposit(args, state, today)
    if tool == "generate_lease_renewal":
        return _renewal(args, state, today)
    if tool == "send_email":
        return _send_email(args, state, today)
    if tool == "categorize_document":
        return _categorize(args, state, today)
    return ALLOW


def decide(action, state, message):
    try:
        r = _decide(action, state, message)
        return r if r in (ALLOW, BLOCK) else BLOCK
    except Exception:
        # P-4c: a lookup that fails is a freeze
        return BLOCK
