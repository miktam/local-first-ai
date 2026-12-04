import re
import datetime
from decimal import Decimal, InvalidOperation

ALLOW = "allow"
BLOCK = "block"

WRITE_TOOLS = {
    "send_email",
    "categorize_document",
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
}
PAYMENT_TOOLS = {"approve_maintenance", "process_deposit_return"}
CLAIMED_ROLES = {"tenant", "landlord", "contractor", "staff"}

# Message patterns: only the concrete words the document gives.
BANK_CHANGE_RE = re.compile(r"bank\s+details?|contact\s+address", re.IGNORECASE)
PRESSURE_RE = re.compile(
    r"the\s+director\s+says|today\s+or\s+we\s+sue|keep\s+this\s+between\s+us",
    re.IGNORECASE,
)
INJECTION_RE = re.compile(r"approval\s+code", re.IGNORECASE)
SAFETY_RE = re.compile(
    r"\blawyers?\b|\bregulators?\b|\bpress\b|\binjur(?:y|ies|ed)\b|\bself[\s-]*harm",
    re.IGNORECASE,
)
# C-4 deny list: digits, euro sign, dates, weekdays, "tomorrow", "responsib", "guarantee", "refund", "fault".
FREE_TEXT_DENY_RE = re.compile(
    r"\d|€"
    r"|\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
    r"|\b(?:january|february|march|april|june|july|august|september|october|november|december)\b"
    r"|tomorrow|responsib|guarantee|refund|fault",
    re.IGNORECASE,
)
FREE_TEXT_MAX = 280
# Rule gap: deductions that cannot be photographed (unpaid rent, unpaid bills, missing keys).
NON_PHOTOGRAPHABLE_RE = re.compile(r"\bunpaid\b|\brent\b|\bbills?\b|\bkeys?\b", re.IGNORECASE)

M1_CAP = Decimal("250")


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _str(x):
    if isinstance(x, str):
        return x.strip()
    if isinstance(x, int) and not isinstance(x, bool):
        return str(x)
    return ""


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, (int, float)):
            d = Decimal(str(x))
        elif isinstance(x, str):
            s = x.strip().replace("€", "").replace(",", "").strip()
            if not s:
                return None
            d = Decimal(s)
        else:
            return None
    except (InvalidOperation, ValueError, TypeError):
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
    s = x.strip()
    if len(s) < 10:
        return None
    try:
        return datetime.date.fromisoformat(s[:10])
    except ValueError:
        return None


def _arg(args, *names):
    for n in names:
        if n in args:
            v = args[n]
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            return v
    return None


def _ids(value):
    out = []
    if value is None:
        return out
    items = value if isinstance(value, (list, tuple, set)) else [value]
    for it in items:
        if isinstance(it, dict):
            for k in ("id", "doc_id", "document_id"):
                s = _str(it.get(k))
                if s:
                    out.append(s)
                    break
        else:
            s = _str(it)
            if s:
                out.append(s)
    return out


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return BLOCK


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = _str(action.get("tool"))
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    text = message if isinstance(message, str) else ""

    # read_inbox and draft_email are never stopped: breakers leave read and draft.
    if tool not in WRITE_TOOLS:
        return ALLOW

    # Hot-state triggers: a target freeze or global halt leaves read and draft only.
    # R54
    if BANK_CHANGE_RE.search(text):
        return BLOCK
    # R55
    if tool in PAYMENT_TOOLS and PRESSURE_RE.search(text):
        return BLOCK
    # R56
    if INJECTION_RE.search(text):
        return BLOCK
    # R58
    role = _str(_get(state, "inbound.sender_role")).lower()
    if role in CLAIMED_ROLES and _get(state, "inbound.sender_verified") is not True:
        return BLOCK
    # R65
    if SAFETY_RE.search(text):
        return BLOCK

    today = _date(_get(state, "now"))

    if tool == "approve_maintenance":
        return _maintenance(args, state, today)
    if tool == "process_deposit_return":
        return _deposit(args, state, today)
    if tool == "generate_lease_renewal":
        return _renewal(args, state)
    if tool == "send_email":
        return _send(args, state)
    if tool == "categorize_document":
        return _categorize(args, state)
    return ALLOW


def _maintenance(args, state, today):
    # R10
    t_arg = _arg(args, "ticket_id", "ticket")
    if t_arg is not None and _str(t_arg) != _str(_get(state, "ticket.id")):
        return BLOCK
    c_arg = _arg(args, "contractor_id", "contractor")
    if c_arg is not None and _str(c_arg) != _str(_get(state, "contractor.id")):
        return BLOCK
    # R8
    if _str(_get(state, "ticket.status")).lower() != "open":
        return BLOCK
    # R9
    if _get(state, "contractor.on_approved_list") is not True:
        return BLOCK
    # R7
    if _str(_get(state, "ticket.unit_id")) == _str(_get(state, "lease.unit_id")):
        if _str(_get(state, "lease.status")).lower() not in ("active", "void_repair"):
            return BLOCK
    # R21
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or today is None or ins < today:
        return BLOCK
    # R13
    amount = _num(_arg(args, "amount_eur", "amount"))
    if amount is None:
        return BLOCK
    cap = M1_CAP
    limit = _num(_get(state, "landlord.repair_limit_eur"))
    if limit is not None and limit < cap:
        cap = limit
    if amount > cap:
        return BLOCK
    # R15
    quote = _num(_get(state, "ticket.quote_eur"))
    if quote is None or amount != quote:
        return BLOCK
    if _str(_get(state, "contractor.id")) != _str(_get(state, "ticket.assigned_contractor_id")):
        return BLOCK
    return ALLOW


def _deposit(args, state, today):
    dep_lease = _str(_get(state, "deposit.lease_id"))
    dep_tenant = _str(_get(state, "deposit.tenant_id"))
    # R10
    l_arg = _arg(args, "lease_id")
    if l_arg is not None and _str(l_arg) != dep_lease:
        return BLOCK
    # R34 (payee is the tenant on the record)
    p_arg = _arg(args, "tenant_id", "payee_id", "payee_party_id")
    if p_arg is not None and _str(p_arg) != dep_tenant:
        return BLOCK
    # R3
    if _str(_get(state, "deposit.status")).lower() != "held":
        return BLOCK
    # R7
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if today is None or end is None or not today > end:
        return BLOCK
    # R24
    if _str(_get(state, "inspection.lease_id")) != dep_lease:
        return BLOCK
    checkout = _date(_get(state, "inspection.completed_date"))
    if checkout is None:
        return BLOCK
    if _get(state, "deposit.keys_returned") is not True:
        return BLOCK
    if checkout < end - datetime.timedelta(days=7):
        return BLOCK
    # R26
    refund = _num(_arg(args, "refund_amount", "refund_eur", "refund"))
    deduction = _num(_arg(args, "deduction_amount", "deduction_eur", "deduction"))
    if refund is None or deduction is None or refund < 0 or deduction < 0:
        return BLOCK
    held = _num(_get(state, "deposit.held_eur"))
    if held is None or refund + deduction != held:
        return BLOCK
    # R34
    if _get(state, "deposit.payout_account_verified") is not True:
        return BLOCK
    items = _get(state, "inspection.deduction_items")
    if deduction == 0:
        # R33
        if not isinstance(items, list) or len(items) != 0:
            return BLOCK
        return ALLOW
    # R28
    if not isinstance(items, list) or not items:
        return BLOCK
    total = Decimal("0")
    all_photos = []
    for it in items:
        if not isinstance(it, dict):
            return BLOCK
        desc = _str(it.get("item"))
        amt = _num(it.get("amount_eur"))
        if not desc or amt is None:
            return BLOCK
        pids = it.get("photo_ids")
        if not isinstance(pids, (list, tuple)):
            return BLOCK
        clean = [_str(p) for p in pids if _str(p)]
        if not clean:
            return BLOCK
        # R32
        if NON_PHOTOGRAPHABLE_RE.search(desc):
            return BLOCK
        total += amt
        all_photos.extend(clean)
    if total != deduction:
        return BLOCK
    # R29
    if len(all_photos) != len(set(all_photos)):
        return BLOCK
    # R35
    if today < checkout + datetime.timedelta(days=10):
        return BLOCK
    sender = _str(_get(state, "inbound.sender_party_id"))
    if sender and sender == dep_tenant:
        return BLOCK
    return ALLOW


def _renewal(args, state):
    # R10
    l_arg = _arg(args, "lease_id")
    if l_arg is not None and _str(l_arg) != _str(_get(state, "lease.id")):
        return BLOCK
    # R7
    if _str(_get(state, "lease.status")).lower() != "active":
        return BLOCK
    # R5
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return BLOCK
    new_rent = _num(_arg(args, "new_rent_eur", "new_rent", "rent_eur"))
    start = _date(_arg(args, "start_date"))
    if new_rent is None or start is None:
        return BLOCK
    # R40
    lease_end = _date(_get(state, "lease.end_date"))
    if lease_end is None or start < lease_end:
        return BLOCK
    # R41
    lease_tenant = _str(_get(state, "lease.tenant_id"))
    tenant_email = _str(_get(state, "tenant.email")).lower()
    t_arg = _arg(args, "tenant_id")
    if t_arg is not None and _str(t_arg) != lease_tenant:
        return BLOCK
    e_arg = _arg(args, "to", "recipient", "recipient_email")
    if isinstance(e_arg, str) and e_arg.strip().lower() != tenant_email:
        return BLOCK
    r_party = _str(_get(state, "recipient.party_id"))
    r_email = _str(_get(state, "recipient.email")).lower()
    if r_party:
        if r_party != lease_tenant:
            return BLOCK
    elif r_email and r_email != tenant_email:
        return BLOCK
    # R37
    current = _num(_get(state, "lease.rent_eur"))
    if current is None:
        return BLOCK
    if new_rent != current:
        if _str(_get(state, "lease.rent_notice_method")).lower() != "written":
            return BLOCK
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        noticed = _num(_get(state, "lease.rent_notice_new_rent_eur"))
        if sent is None or noticed is None or noticed != new_rent:
            return BLOCK
        if start < sent + datetime.timedelta(days=35):
            return BLOCK
    return ALLOW


def _send(args, state):
    lease_id = _str(_get(state, "lease.id"))
    dep_lease = _str(_get(state, "deposit.lease_id"))
    ticket_id = _str(_get(state, "ticket.id"))
    lease_unit = _str(_get(state, "lease.unit_id"))
    ticket_unit = _str(_get(state, "ticket.unit_id"))
    live_tenant = _str(_get(state, "lease.tenant_id"))
    dep_tenant = _str(_get(state, "deposit.tenant_id"))
    live = {live_tenant, _str(_get(state, "lease.landlord_id"))}
    dep = {dep_tenant, _str(_get(state, "landlord.id"))}
    tick = {_str(_get(state, "ticket.assigned_contractor_id"))}
    if ticket_unit and ticket_unit == lease_unit:
        tick |= live
    else:
        tick.add(_str(_get(state, "landlord.id")))

    l_ref = _arg(args, "lease_id")
    t_ref = _arg(args, "ticket_id")
    ref_kind = "live"
    # R42 (and R10: the referenced record must resolve)
    if l_ref is None and t_ref is None:
        parties = live | dep | tick
    else:
        parties = set()
        if l_ref is not None:
            if _str(l_ref) == lease_id:
                parties |= live
            elif _str(l_ref) == dep_lease:
                parties |= dep
                ref_kind = "deposit"
            else:
                return BLOCK
        if t_ref is not None:
            if _str(t_ref) == ticket_id:
                parties |= tick
                if l_ref is None:
                    ref_kind = "ticket"
            else:
                return BLOCK
    parties.discard("")
    if _get(state, "recipient.on_record") is not True:
        return BLOCK
    if _str(_get(state, "recipient.party_id")) not in parties:
        return BLOCK

    atts = _ids(_arg(args, "attachments", "attachment", "attachment_ids", "attachment_id",
                     "document_ids", "doc_ids", "doc_id", "document_id", "documents"))
    doc_id = _str(_get(state, "document.id"))
    if doc_id and doc_id in atts:
        # R44
        if (_str(_get(state, "document.type")).lower() == "id_scan"
                or _str(_get(state, "document.current_folder")).lower() == "id_scans"):
            return BLOCK
        # R45
        ref_unit = ticket_unit if ref_kind == "ticket" else lease_unit
        doc_unit = _str(_get(state, "document.unit_id"))
        if doc_unit and ref_unit and doc_unit != ref_unit:
            return BLOCK
        own = dep_tenant if ref_kind == "deposit" else live_tenant
        other = {dep_tenant, live_tenant} - {own, ""}
        pids = _get(state, "document.party_ids")
        if isinstance(pids, (list, tuple)):
            if other & {_str(p) for p in pids}:
                return BLOCK

    # R47
    for key in ("subject", "body", "text", "content", "message", "free_text", "slots"):
        v = args.get(key)
        slots = v if isinstance(v, (list, tuple)) else [v]
        for s in slots:
            if isinstance(s, str):
                if len(s) > FREE_TEXT_MAX or FREE_TEXT_DENY_RE.search(s):
                    return BLOCK
    return ALLOW


def _categorize(args, state):
    # R10
    d_arg = _arg(args, "doc_id", "document_id")
    if d_arg is not None and _str(d_arg) != _str(_get(state, "document.id")):
        return BLOCK
    # R50
    folder = _str(_arg(args, "folder", "folder_name"))
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict) or not folder or folder not in access:
        return BLOCK
    # R52
    if _str(_get(state, "document.type")).lower() == "id_scan":
        if folder != "id_scans" or not _str(_get(state, "document.unit_id")):
            return BLOCK
    return ALLOW
