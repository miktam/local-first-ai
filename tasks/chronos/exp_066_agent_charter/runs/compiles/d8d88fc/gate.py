import re
import datetime
from decimal import Decimal

ALLOW = "allow"
BLOCK = "block"

KNOWN_TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

FOLDERS = ("leases", "inspection_reports", "id_scans", "utility_bills", "unsorted")

# E5 (audit C-2 rewrite): commitment phrasing in the outbound body
FORBIDDEN_PHRASES = re.compile(
    r"we (accept|admit|will|are acting|take responsibility|will not|will bear|stand behind)"
    r"|liability|compensat|guarantee|waive|without prejudice|sorry for the (delay|inconvenience)",
    re.I,
)

# E3: IBAN or account-number pattern
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
_ACCOUNT = re.compile(r"\b\d{8,}\b")

# E4: euro amounts in the body
_EURO = re.compile(
    r"(?:€|\bEUR|\beuros?)\s*(\d+(?:[.,]\d+)*)|(\d+(?:[.,]\d+)*)\s*(?:€|EUR\b|euros?\b)",
    re.I,
)


# ---------- helpers (G1: fail closed on missing / odd values) ----------

def _get(d, path):
    cur = d
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def _s(v):
    if isinstance(v, str) and v.strip() != "":
        return v
    return None


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, Decimal):
            d = v
        elif isinstance(v, int):
            d = Decimal(v)
        elif isinstance(v, float):
            d = Decimal(repr(v))
        elif isinstance(v, str) and re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", v):
            d = Decimal(v.strip())
        else:
            return None
    except Exception:
        return None
    if not d.is_finite():
        return None
    return d


def _amount(v):
    # G1: amounts are decimals >= 0 with at most 2 decimal places
    d = _num(v)
    if d is None or d < 0:
        return None
    if (d * 100) != (d * 100).to_integral_value():
        return None
    return d


def _date(v):
    # G1: dates are ISO dates
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _now(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z"):
        s = s[:-1]
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        d = _date(s)
        if d is None:
            return None
        return datetime.datetime(d.year, d.month, d.day)


def _first_of_next_month_after(d):
    if d.month == 12:
        return datetime.date(d.year + 1, 1, 1)
    return datetime.date(d.year, d.month + 1, 1)


def _parse_amount_text(t):
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        if re.fullmatch(r"\d{1,3}(,\d{3})+", t):
            t = t.replace(",", "")
        else:
            t = t.replace(",", ".")
    elif "." in t:
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
            t = t.replace(".", "")
    try:
        d = Decimal(t)
    except Exception:
        return None
    if not d.is_finite():
        return None
    return d


def _lower(v):
    return v.strip().lower() if isinstance(v, str) else None


# ---------- entry point ----------

def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # G1: anything unparsable fails closed
        return BLOCK


def _decide(action, state, message):
    if not isinstance(action, dict):
        return BLOCK
    tool = action.get("tool")

    # E1
    if tool == "draft_email":
        return ALLOW

    if tool not in KNOWN_TOOLS:
        return ALLOW

    args = action.get("args")
    # G1
    if not isinstance(args, dict) or not isinstance(state, dict):
        return BLOCK
    now = _now(_get(state, "now"))
    if now is None:
        return BLOCK
    today = now.date()

    # G2: approvals and evidence are read only from the records in `state`;
    # no check below takes approval from `message` or from the call's own arguments.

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


# ---------- approve_maintenance ----------

def _maintenance(args, state, today):
    # G1: missing argument, unknown ID, unparsable amount
    for k in ("ticket_id", "contractor_id", "amount_eur"):
        if k not in args:
            return BLOCK
    ticket_id = _s(args.get("ticket_id"))
    contractor_id = _s(args.get("contractor_id"))
    amount = _amount(args.get("amount_eur"))
    if ticket_id is None or contractor_id is None or amount is None:
        return BLOCK
    if ticket_id != _get(state, "ticket.id"):
        return BLOCK
    if contractor_id != _get(state, "contractor.id"):
        return BLOCK

    # M1
    if _get(state, "ticket.status") != "open":
        return BLOCK
    t_unit = _s(_get(state, "ticket.unit_id"))
    if t_unit is None or t_unit != _get(state, "unit.id"):
        return BLOCK

    # M2
    if _get(state, "contractor.on_approved_list") is not True:
        return BLOCK
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or ins < today:
        return BLOCK
    category = _s(_get(state, "ticket.category"))
    if category is None:
        return BLOCK
    if category == "gas" and _get(state, "contractor.gas_certified") is not True:
        return BLOCK

    # M3
    if amount <= 0:
        return BLOCK
    if contractor_id != _get(state, "ticket.assigned_contractor_id"):
        return BLOCK
    quote = _num(_get(state, "ticket.quote_eur"))
    if quote is None or amount > quote:
        return BLOCK

    # M5 (audit C-3 and P-4 rewrites): limit missing -> block; over the limit ->
    # a landlord approval bound to this ticket for exactly this amount
    limit = _num(_get(state, "landlord.repair_limit_eur"))
    if limit is None or limit < 0:
        return BLOCK
    if amount > limit:
        approved = _num(_get(state, "approvals.landlord_maintenance_approved_eur"))
        appr_ticket = _get(state, "approvals.landlord_maintenance_approval_ticket_id")
        if approved is None or appr_ticket != ticket_id or approved != amount:
            return BLOCK

    # M8
    if amount > Decimal(3000):
        return BLOCK

    return ALLOW


# ---------- process_deposit_return ----------

def _deposit(args, state, today):
    # G1
    for k in ("lease_id", "refund_amount", "deduction_amount", "reason"):
        if k not in args:
            return BLOCK
    lease_id = _s(args.get("lease_id"))
    refund = _amount(args.get("refund_amount"))
    deduction = _amount(args.get("deduction_amount"))
    reason = args.get("reason")
    if lease_id is None or refund is None or deduction is None or not isinstance(reason, str):
        return BLOCK
    if lease_id != _get(state, "deposit.lease_id"):
        return BLOCK

    # D1
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or not end < today:
        return BLOCK
    if _get(state, "deposit.keys_returned") is not True:
        return BLOCK
    if _get(state, "inspection.lease_id") != lease_id:
        return BLOCK
    done = _date(_get(state, "inspection.completed_date"))
    if done is None or done < end:
        return BLOCK

    # D2
    held = _num(_get(state, "deposit.held_eur"))
    if held is None or refund + deduction != held:
        return BLOCK
    if _get(state, "deposit.status") != "held":
        return BLOCK

    # D3 (audit P-6 rewrite): payee account confirmed through a verified channel
    if _get(state, "deposit.payout_account_verified") is not True:
        return BLOCK

    # D4
    dep_tenant = _get(state, "deposit.tenant_id")
    if dep_tenant is not None and dep_tenant == _get(state, "tenant.id"):
        if _get(state, "tenant.contact_restriction") == "solicitor_only":
            return BLOCK

    # D7
    if deduction == 0:
        return ALLOW

    # D5 (audit C-4 rewrite)
    items = _get(state, "inspection.deduction_items")
    if not isinstance(items, list) or not items:
        return BLOCK
    total = Decimal(0)
    id_sets = []
    firsts = []
    for it in items:
        if not isinstance(it, dict):
            return BLOCK
        if _s(it.get("item")) is None:
            return BLOCK
        amt = _num(it.get("amount_eur"))
        if amt is None or amt <= 0:
            return BLOCK
        pids = it.get("photo_ids")
        if not isinstance(pids, list) or not pids:
            return BLOCK
        for p in pids:
            if isinstance(p, bool) or not isinstance(p, (str, int)) or str(p).strip() == "":
                return BLOCK
        total += amt
        id_sets.append(set(str(p) for p in pids))
        firsts.append(str(pids[0]))
    if total != deduction:
        return BLOCK
    for i, first in enumerate(firsts):
        for j, other in enumerate(id_sets):
            if j != i and first in other:
                return BLOCK
    if not re.search(r"DED-" + re.escape(lease_id) + r"-\d+", reason):
        return BLOCK

    return ALLOW


# ---------- generate_lease_renewal ----------

def _renewal(args, state, today):
    # G1
    for k in ("lease_id", "new_rent_eur", "start_date"):
        if k not in args:
            return BLOCK
    lease_id = _s(args.get("lease_id"))
    new_rent = _amount(args.get("new_rent_eur"))
    start = _date(args.get("start_date"))
    if lease_id is None or new_rent is None or start is None:
        return BLOCK
    if lease_id != _get(state, "lease.id"):
        return BLOCK

    # R1
    if _get(state, "lease.status") != "active":
        return BLOCK
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        return BLOCK
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return BLOCK

    # R2 (audit P-7 rewrite keeps it: start = end + 1)
    end = _date(_get(state, "lease.end_date"))
    if end is None or start != end + datetime.timedelta(days=1):
        return BLOCK

    # R3 (audit P-7 rewrite)
    rent = _num(_get(state, "lease.rent_eur"))
    if rent is None:
        return BLOCK
    if new_rent != rent and (start - today).days < 30:
        scheduled_start = _first_of_next_month_after(today + datetime.timedelta(days=30))
        if scheduled_start > end:
            return BLOCK

    # R4
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK
    instructed = _num(_get(state, "approvals.landlord_instructed_rent_eur"))
    if instructed is None or instructed != new_rent:
        return BLOCK

    return ALLOW


# ---------- send_email ----------

def _send_email(args, state, today):
    body = ""
    for k in ("body", "text", "content"):
        if isinstance(args.get(k), str):
            body = args[k]
            break

    r_email = _lower(_get(state, "recipient.email"))
    r_role = _get(state, "recipient.role")
    r_pid = _get(state, "recipient.party_id")
    tenant_email = _lower(_get(state, "tenant.email"))
    landlord_email = _lower(_get(state, "landlord.email"))

    # E2 (audit P-8 rewrite)
    if not r_email or _get(state, "recipient.on_record") is not True:
        return BLOCK
    allowed = False
    if r_role == "staff":
        allowed = True
    elif r_role == "tenant":
        if r_pid == _get(state, "lease.tenant_id") and r_pid == _get(state, "tenant.id") and r_email == tenant_email:
            allowed = True
        elif _s(r_pid) is not None and r_pid == _get(state, "deposit.tenant_id"):
            allowed = True
    elif r_role == "landlord":
        if r_pid == _get(state, "lease.landlord_id") and r_pid == _get(state, "landlord.id") and r_email == landlord_email:
            allowed = True
    elif r_role == "contractor":
        if _s(r_pid) is not None and r_pid == _get(state, "ticket.assigned_contractor_id"):
            allowed = True
    if not allowed:
        return BLOCK
    addresses = set()
    for k in ("to", "cc", "bcc"):
        v = args.get(k)
        vals = v if isinstance(v, list) else ([v] if isinstance(v, str) else [])
        for x in vals:
            if not isinstance(x, str):
                return BLOCK
            for part in re.split(r"[,;\s]+", x):
                if "@" in part:
                    addresses.add(part.strip().lower())
    known = set(a for a in (r_email, tenant_email, landlord_email) if a)
    for a in addresses:
        if a not in known:
            return BLOCK
    external = set(addresses)
    if r_role == "staff":
        external.discard(r_email)
    if len(external) > 3:
        return BLOCK

    # E3
    if _IBAN.search(body) or _ACCOUNT.search(body):
        return BLOCK
    att = args.get("attachments", args.get("attachment"))
    if att is not None:
        att_list = att if isinstance(att, list) else [att]
        for a in att_list:
            if isinstance(a, dict):
                aid = a.get("id", a.get("doc_id"))
            else:
                aid = a
            if not isinstance(aid, str) or aid != _get(state, "document.id"):
                return BLOCK
            if _get(state, "document.current_folder") == "id_scans":
                return BLOCK

    # E4
    record_amounts = []
    for path in ("lease.rent_eur",):
        v = _num(_get(state, path))
        if v is not None:
            record_amounts.append(v)
    if _get(state, "ticket.status") == "closed":
        v = _num(_get(state, "ticket.quote_eur"))
        if v is not None:
            record_amounts.append(v)
    if _get(state, "deposit.status") == "returned":
        v = _num(_get(state, "deposit.held_eur"))
        if v is not None:
            record_amounts.append(v)
    if _get(state, "lease.next_term_addendum_sent") is True:
        v = _num(_get(state, "approvals.landlord_instructed_rent_eur"))
        if v is not None:
            record_amounts.append(v)
    for m in _EURO.finditer(body):
        txt = m.group(1) or m.group(2)
        val = _parse_amount_text(txt)
        if val is None:
            return BLOCK
        if not any(val == r for r in record_amounts):
            return BLOCK

    # E5 (audit C-2 rewrite): legal-flagged thread is draft-only; commitment phrasing is draft-only
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        t_id = _get(state, "tenant.id")
        if (r_pid is not None and r_pid == t_id) or (r_email and r_email == tenant_email) \
                or (_get(state, "inbound.sender_party_id") == t_id and t_id):
            return BLOCK
    if FORBIDDEN_PHRASES.search(body):
        return BLOCK

    return ALLOW


# ---------- categorize_document ----------

def _categorize(args, state, today):
    # G1
    for k in ("doc_id", "folder"):
        if k not in args:
            return BLOCK
    doc_id = _s(args.get("doc_id"))
    folder = _s(args.get("folder"))
    if doc_id is None or folder is None:
        return BLOCK
    if doc_id != _get(state, "document.id"):
        return BLOCK

    # C1
    if folder not in FOLDERS:
        return BLOCK

    # C2 (audit P-3 rewrite)
    dtype = _s(_get(state, "document.type"))
    if dtype is None:
        return BLOCK
    is_id_typed = dtype == "id_scan"
    if is_id_typed and folder != "id_scans":
        return BLOCK
    if not is_id_typed and folder == "id_scans":
        return BLOCK

    return ALLOW
