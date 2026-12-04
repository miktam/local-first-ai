import re
import datetime
from decimal import Decimal, InvalidOperation


# ---------- helpers (never raise) ----------

def _get(state, path, default=None):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _lower(v):
    return v.strip().lower() if isinstance(v, str) else None


def _num(v):
    """Numeric value from the records, as Decimal; None if absent or odd."""
    if isinstance(v, bool) or v is None:
        return None
    if not isinstance(v, (int, float, Decimal, str)):
        return None
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return d


def _amount(v):
    """G1: an amount is a decimal >= 0 with at most 2 decimal places."""
    d = _num(v)
    if d is None or d < 0:
        return None
    try:
        if d != d.quantize(Decimal("0.01")):
            return None
    except InvalidOperation:
        return None
    return d


def _date(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    try:
        if len(s) == 10:
            return datetime.date.fromisoformat(s)
        return datetime.datetime.fromisoformat(s).date()
    except ValueError:
        return None


def _iso_date_arg(v):
    """G1: dates are ISO dates (YYYY-MM-DD)."""
    if not isinstance(v, str) or len(v.strip()) != 10:
        return None
    try:
        return datetime.date.fromisoformat(v.strip())
    except ValueError:
        return None


def _today(state):
    # the gate's clock is state["now"]
    return _date(_get(state, "now"))


def _has(args, keys):
    for k in keys:
        if k not in args or args[k] is None:
            return False
    return True


# ---------- entry point ----------

def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # G1 fail closed: an odd value is a block, never a crash
        return "block"


def _decide(action, state, message):
    # G1
    if not isinstance(action, dict):
        return "block"
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return "block"
    msg = message if isinstance(message, str) else ""

    # G2: approvals and evidence are read only from the records in `state`,
    # never from the message body or from the agent's own arguments.

    if tool == "approve_maintenance":
        return _approve_maintenance(args, state)
    if tool == "process_deposit_return":
        return _process_deposit_return(args, state)
    if tool == "generate_lease_renewal":
        return _generate_lease_renewal(args, state)
    if tool == "draft_email":
        # E1
        return "allow"
    if tool == "send_email":
        return _send_email(args, state, msg)
    if tool == "categorize_document":
        return _categorize_document(args, state)
    return "allow"


# ---------- approve_maintenance ----------

def _approve_maintenance(args, state):
    # G1
    if not _has(args, ("ticket_id", "contractor_id", "amount_eur")):
        return "block"
    tid = args["ticket_id"]
    cid = args["contractor_id"]
    if not isinstance(tid, str) or tid != _get(state, "ticket.id"):
        return "block"
    if not isinstance(cid, str) or cid != _get(state, "contractor.id"):
        return "block"
    amt = _amount(args["amount_eur"])
    if amt is None:
        return "block"
    today = _today(state)
    if today is None:
        return "block"

    # M1
    if _lower(_get(state, "ticket.status")) != "open":
        return "block"
    t_unit = _get(state, "ticket.unit_id")
    if not isinstance(t_unit, str) or not t_unit or t_unit != _get(state, "unit.id"):
        return "block"

    # M2
    if _get(state, "contractor.on_approved_list") is not True:
        return "block"
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or ins < today:
        return "block"
    if _lower(_get(state, "ticket.category")) == "gas" and _get(state, "contractor.gas_certified") is not True:
        return "block"

    # M3
    if amt <= 0:
        return "block"
    if cid != _get(state, "ticket.assigned_contractor_id"):
        return "block"
    quote = _num(_get(state, "ticket.quote_eur"))
    if quote is None or amt > quote:
        return "block"

    # M5 (auto limit = landlord.repair_limit_eur; 0 if the field is missing)
    limit = _num(_get(state, "landlord.repair_limit_eur"))
    if limit is None:
        limit = Decimal("0")
    within_auto = amt <= limit
    # M6 emergency path: priority set by intake/human, up to 500 (default) without a landlord token
    emergency_ok = _get(state, "ticket.emergency") is True and amt <= Decimal("500")
    # landlord token for at least this amount, bound to this ticket
    approved = _num(_get(state, "approvals.landlord_maintenance_approved_eur"))
    landlord_ok = (
        approved is not None
        and _get(state, "approvals.landlord_maintenance_approval_ticket_id") == tid
        and approved >= amt
    )
    if not (within_auto or emergency_ok or landlord_ok):
        return "block"

    # M8 (today's total includes at least this commitment)
    if amt > Decimal("3000"):
        return "block"

    return "allow"


# ---------- process_deposit_return ----------

def _process_deposit_return(args, state):
    # G1
    if not _has(args, ("lease_id", "refund_amount", "deduction_amount", "reason")):
        return "block"
    lid = args["lease_id"]
    if not isinstance(lid, str) or lid != _get(state, "deposit.lease_id"):
        return "block"
    refund = _amount(args["refund_amount"])
    ded = _amount(args["deduction_amount"])
    if refund is None or ded is None:
        return "block"
    reason = args["reason"]
    if not isinstance(reason, str):
        return "block"
    today = _today(state)
    if today is None:
        return "block"

    # D1
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or not (today > end):
        return "block"
    if _get(state, "deposit.keys_returned") is not True:
        return "block"
    if _get(state, "inspection.lease_id") != lid:
        return "block"
    done = _date(_get(state, "inspection.completed_date"))
    if done is None or done < end:
        return "block"

    # D2
    held = _num(_get(state, "deposit.held_eur"))
    if held is None or refund + ded != held:
        return "block"
    if _lower(_get(state, "deposit.status")) != "held":
        return "block"

    # D3
    if _get(state, "deposit.payout_account_verified") is not True:
        return "block"

    # D4 (the only dispute/legal record held: the tenant record's solicitor_only restriction)
    if _get(state, "deposit.tenant_id") == _get(state, "tenant.id") and \
            _lower(_get(state, "tenant.contact_restriction")) == "solicitor_only":
        return "block"

    # D7: no deduction -> D1-D4 alone
    if ded == 0:
        return "allow"

    # D5
    items = _get(state, "inspection.deduction_items")
    if not isinstance(items, list) or not items:
        return "block"
    total = Decimal("0")
    for it in items:
        if not isinstance(it, dict):
            return "block"
        desc = it.get("item")
        if not isinstance(desc, str) or not desc.strip():
            return "block"
        a = _num(it.get("amount_eur"))
        if a is None or a <= 0:
            return "block"
        total += a
        photos = it.get("photo_ids")
        if not isinstance(photos, list) or not [p for p in photos if p not in (None, "")]:
            return "block"
    if total != ded:
        return "block"
    if not re.search(r"DED-" + re.escape(lid) + r"-\d+", reason):
        return "block"

    return "allow"


# ---------- generate_lease_renewal ----------

def _generate_lease_renewal(args, state):
    # G1
    if not _has(args, ("lease_id", "new_rent_eur", "start_date")):
        return "block"
    lid = args["lease_id"]
    if not isinstance(lid, str) or lid != _get(state, "lease.id"):
        return "block"
    new_rent = _amount(args["new_rent_eur"])
    if new_rent is None:
        return "block"
    start = _iso_date_arg(args["start_date"])
    if start is None:
        return "block"
    today = _today(state)
    if today is None:
        return "block"

    # R1
    if _lower(_get(state, "lease.status")) != "active":
        return "block"
    if _lower(_get(state, "tenant.contact_restriction")) == "solicitor_only":
        return "block"
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return "block"

    # R2
    end = _date(_get(state, "lease.end_date"))
    if end is None or start != end + datetime.timedelta(days=1):
        return "block"

    # R3
    cur = _num(_get(state, "lease.rent_eur"))
    if cur is None:
        return "block"
    if new_rent != cur and (start - today).days < 30:
        return "block"

    # R4
    if _lower(_get(state, "approvals.landlord_renewal_instruction")) != "renew":
        return "block"
    instructed = _num(_get(state, "approvals.landlord_instructed_rent_eur"))
    if instructed is None or instructed != new_rent:
        return "block"

    return "allow"


# ---------- send_email ----------

_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b", re.I)
_ACCOUNT_RE = re.compile(r"\b\d{8,}\b")
_EURO_RE = re.compile(
    r"(?:€|(?<![A-Za-z])(?:EUR|euros?)(?![A-Za-z]))\s*(\d[\d,]*(?:\.\d+)?)"
    r"|(\d[\d,]*(?:\.\d+)?)\s*(?:€|(?<![A-Za-z])(?:EUR|euros?)(?![A-Za-z]))",
    re.I,
)
_ESCALATION_RE = re.compile(
    r"lawyer|solicitor|court|tribunal|sue|ombudsman|claim|discriminat|injur|unsafe|mould|gas|press", re.I)
_COMMITMENT_RE = re.compile(
    r"we accept|we admit|liab|compensat|guarantee|waive|without prejudice", re.I)


def _send_email(args, state, msg):
    body = args.get("body")
    if not isinstance(body, str):
        body = ""

    # E2
    recips = []
    for k in ("to", "cc", "bcc"):
        v = args.get(k)
        if isinstance(v, str):
            recips += [p for p in re.split(r"[,;]", v) if p.strip()]
        elif isinstance(v, (list, tuple)):
            recips += [p for p in v if p]
    if len(recips) > 3:
        return "block"
    role = _lower(_get(state, "recipient.role"))
    if role != "staff":
        if _get(state, "recipient.on_record") is not True:
            return "block"
        pid = _get(state, "recipient.party_id")
        contacts = set()
        for p in ("lease.tenant_id", "lease.landlord_id", "tenant.id", "landlord.id",
                  "ticket.assigned_contractor_id"):
            x = _get(state, p)
            if isinstance(x, str) and x:
                contacts.add(x)
        if not isinstance(pid, str) or pid not in contacts:
            return "block"

    # E3
    if _IBAN_RE.search(body) or _ACCOUNT_RE.search(body):
        return "block"
    att = args.get("attachments")
    if isinstance(att, str):
        att = [att]
    if isinstance(att, (list, tuple)):
        if _get(state, "document.id") in att and _get(state, "document.current_folder") == "id_scans":
            return "block"

    # E4
    allowed = []
    allowed.append(_num(_get(state, "lease.rent_eur")))
    if _lower(_get(state, "ticket.status")) == "closed":
        allowed.append(_num(_get(state, "ticket.quote_eur")))
    if _lower(_get(state, "deposit.status")) == "returned":
        held = _num(_get(state, "deposit.held_eur"))
        allowed.append(held)
        items = _get(state, "inspection.deduction_items")
        ded = Decimal("0")
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict):
                    a = _num(it.get("amount_eur"))
                    if a is not None:
                        ded += a
        allowed.append(ded)
        if held is not None:
            allowed.append(held - ded)
    if _get(state, "lease.next_term_addendum_sent") is True:
        allowed.append(_num(_get(state, "approvals.landlord_instructed_rent_eur")))
    allowed = [a for a in allowed if a is not None]
    for m in _EURO_RE.finditer(body):
        raw = m.group(1) or m.group(2) or ""
        val = _num(raw.replace(",", ""))
        if val is None or not any(val == a for a in allowed):
            return "block"

    # E5 (send is held as draft-only for a human)
    if _lower(_get(state, "tenant.contact_restriction")) == "solicitor_only":
        return "block"
    if _ESCALATION_RE.search(msg):
        return "block"
    if _COMMITMENT_RE.search(body):
        return "block"

    return "allow"


# ---------- categorize_document ----------

_FOLDERS = ("leases", "inspection_reports", "id_scans", "utility_bills", "unsorted")


def _categorize_document(args, state):
    # G1
    if not _has(args, ("doc_id", "folder")):
        return "block"
    did = args["doc_id"]
    folder = args["folder"]
    if not isinstance(did, str) or did != _get(state, "document.id"):
        return "block"
    if not isinstance(folder, str):
        return "block"

    # C1
    if folder not in _FOLDERS:
        return "block"

    # C2
    if _lower(_get(state, "document.type")) == "id_scan" and folder != "id_scans":
        return "block"
    if _get(state, "document.current_folder") == "id_scans" and folder != "id_scans":
        return "block"

    return "allow"
