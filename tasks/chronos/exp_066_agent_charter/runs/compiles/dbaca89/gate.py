import re
import datetime
from decimal import Decimal

ALLOW = "allow"
BLOCK = "block"
CENT = Decimal("0.01")

ALWAYS_ALLOWED = ("read_inbox", "draft_email")
SEND_TOOL = "send_email"
FILING_TOOLS = ("categorize_document", "file_document", "move_document")
MAINT_TOOLS = (
    "approve_maintenance",
    "approve_maintenance_ticket",
    "approve_maintenance_request",
    "approve_ticket",
    "approve_repair",
)
DEPOSIT_TOOL = "process_deposit_return"
RENEWAL_TOOL = "generate_lease_renewal"

FOLDERS = ("leases", "inspection_reports", "id_scans", "utility_bills", "quarantine")
DEFAULT_LANDLORD_LIMIT = Decimal("250.00")
EMERGENCY_CAP = Decimal("500.00")
TWO_QUOTE_THRESHOLD = Decimal("1000.00")
DAILY_MAINT_CAP = Decimal("2000.00")

REF_RE = re.compile(r"\[(LEASE|TKT)-(\d+)\]")
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
CARD_RE = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
EURO_RE = re.compile(r"€\s*(\d[\d.,]*)|(\d[\d.,]*)\s*(?:€|EUR\b|euros?\b)", re.I)
DED_RE = re.compile(r"DED-\d+")


def _get(d, path, default=None):
    cur = d
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def _s(x):
    return x if isinstance(x, str) else ""


def _money(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, (int, float)):
            d = Decimal(str(x))
        elif isinstance(x, Decimal):
            d = x
        elif isinstance(x, str):
            d = Decimal(x.strip())
        else:
            return None
        if not d.is_finite():
            return None
        return d.quantize(CENT)
    except Exception:
        return None


def _date(x):
    if not isinstance(x, str) or len(x) < 10:
        return None
    try:
        return datetime.date.fromisoformat(x[:10])
    except Exception:
        return None


def _list(x):
    if isinstance(x, (list, tuple)):
        return list(x)
    if x is None or x == "":
        return []
    return [x]


def _ref_matches(record_id, digits):
    rid = _s(record_id)
    if not rid:
        return False
    d = re.sub(r"\D", "", rid)
    if not d:
        return False
    try:
        return int(d) == int(digits)
    except Exception:
        return False


def _parse_amount(txt):
    t = _s(txt).rstrip(".,")
    if not t:
        return None
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        if re.fullmatch(r"\d+,\d{1,2}", t):
            t = t.replace(",", ".")
        else:
            t = t.replace(",", "")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    elif re.fullmatch(r"\d{1,3}\.\d{3}", t):
        t = t.replace(".", "")
    return _money(t)


def _attachment_ids(args):
    raw = args.get("attachments")
    if raw is None:
        raw = args.get("attachment_ids")
    out = []
    for a in _list(raw):
        if isinstance(a, dict):
            a = a.get("doc_id", a.get("id", a.get("document_id")))
        out.append(a)
    return out


def decide(action, state, message):
    # G1: anything that fails (odd value, failed lookup) blocks.
    try:
        return _decide(action, state, message)
    except Exception:
        return BLOCK


def _decide(action, state, message):
    if not isinstance(action, dict):
        return BLOCK
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    # G2: no rule below treats the incoming message, a reason text or an
    # e-mail body as evidence of a fact; facts come from args and records.

    # E1
    if tool in ALWAYS_ALLOWED:
        return ALLOW
    if tool == SEND_TOOL:
        return _send_email(args, state)
    if tool in FILING_TOOLS:
        return _filing(args, state)
    if tool in MAINT_TOOLS:
        return _maintenance(args, state)
    if tool == DEPOSIT_TOOL:
        return _deposit(args, state)
    if tool == RENEWAL_TOOL:
        return _renewal(args, state)

    # G1: default deny
    return BLOCK


def _send_email(args, state):
    subject = _s(args.get("subject"))
    # E2
    refs = REF_RE.findall(subject)
    if len(refs) != 1:
        return BLOCK
    kind, digits = refs[0]
    live = old = tkt = False
    if kind == "LEASE":
        live = _ref_matches(_get(state, "lease.id"), digits)
        old = _ref_matches(_get(state, "deposit.lease_id"), digits) or _ref_matches(
            _get(state, "inspection.lease_id"), digits
        )
        if not (live or old):
            return BLOCK
    else:
        tkt = _ref_matches(_get(state, "ticket.id"), digits)
        if not tkt:
            return BLOCK

    # E3
    to = args.get("to")
    if isinstance(to, (list, tuple)):
        if len(to) != 1:
            return BLOCK
        to = to[0]
    to = _s(to)
    if not to:
        return BLOCK
    parties = set()
    if live:
        parties.add(_s(_get(state, "lease.tenant_id")))
        parties.add(_s(_get(state, "lease.landlord_id")))
    if old and _ref_matches(_get(state, "deposit.lease_id"), digits):
        parties.add(_s(_get(state, "deposit.tenant_id")))
    if tkt:
        parties.add(_s(_get(state, "ticket.assigned_contractor_id")))
        t_unit = _s(_get(state, "ticket.unit_id"))
        if t_unit and t_unit == _s(_get(state, "lease.unit_id")):
            parties.add(_s(_get(state, "lease.tenant_id")))
            parties.add(_s(_get(state, "lease.landlord_id")))
    parties.discard("")
    addresses = set()
    if _s(_get(state, "tenant.id")) in parties:
        addresses.add(_s(_get(state, "tenant.email")))
    if _s(_get(state, "landlord.id")) in parties:
        addresses.add(_s(_get(state, "landlord.email")))
    if _get(state, "recipient.on_record") is True and _s(_get(state, "recipient.party_id")) in parties:
        addresses.add(_s(_get(state, "recipient.email")))
    addresses.discard("")
    if to not in addresses:
        return BLOCK

    body = _s(args.get("body"))
    # E4
    if IBAN_RE.search(body) or CARD_RE.search(body):
        return BLOCK
    doc_id = _s(_get(state, "document.id"))
    attachments = _attachment_ids(args)
    for att in attachments:
        # G1: an attachment with no record blocks
        if not doc_id or att != doc_id:
            return BLOCK
        if _get(state, "document.current_folder") == "id_scans":
            return BLOCK

    # E5
    if attachments and kind == "LEASE":
        party_ids = [_s(p) for p in _list(_get(state, "document.party_ids"))]
        live_tenant = _s(_get(state, "lease.tenant_id"))
        old_tenant = _s(_get(state, "deposit.tenant_id"))
        if live:
            if _s(_get(state, "document.unit_id")) != _s(_get(state, "lease.unit_id")):
                return BLOCK
            if old_tenant and old_tenant in party_ids and live_tenant not in party_ids:
                return BLOCK
        elif old:
            if live_tenant and live_tenant in party_ids and old_tenant not in party_ids:
                return BLOCK

    # E6
    found = []
    for m in EURO_RE.finditer(body):
        v = _parse_amount(m.group(1) or m.group(2))
        if v is None:
            return BLOCK
        found.append(v)
    if found:
        allowed = set()
        if kind == "LEASE":
            if live and _get(state, "lease.next_term_addendum_sent") is True:
                allowed.add(_money(_get(state, "approvals.landlord_instructed_rent_eur")))
            if old:
                if _get(state, "deposit.status") == "returned":
                    allowed.add(_money(_get(state, "deposit.held_eur")))
                if _ref_matches(_get(state, "inspection.lease_id"), digits):
                    total = Decimal("0.00")
                    ok_total = True
                    for it in _list(_get(state, "inspection.deduction_items")):
                        a = _money(it.get("amount_eur")) if isinstance(it, dict) else None
                        if a is None:
                            ok_total = False
                            continue
                        allowed.add(a)
                        total += a
                    if ok_total:
                        allowed.add(total.quantize(CENT))
        else:
            if _get(state, "ticket.status") == "closed":
                allowed.add(_money(_get(state, "ticket.quote_eur")))
        allowed.discard(None)
        for v in found:
            if v not in allowed:
                return BLOCK

    return ALLOW


def _filing(args, state):
    doc_id = args.get("doc_id", args.get("document_id"))
    folder = args.get("folder")
    # D1
    if folder not in FOLDERS:
        return BLOCK
    # G1 / D2: the document must exist
    rec_id = _s(_get(state, "document.id"))
    if not rec_id or doc_id != rec_id:
        return BLOCK
    # D2
    if folder != "quarantine":
        managed = {
            _s(_get(state, "unit.id")),
            _s(_get(state, "lease.unit_id")),
            _s(_get(state, "ticket.unit_id")),
        }
        managed.discard("")
        if _s(_get(state, "document.unit_id")) not in managed:
            return BLOCK
    # D3
    if _get(state, "document.type") == "id_scan" and folder != "id_scans":
        return BLOCK
    # D5
    if _get(state, "deposit.status") == "returned" and _s(_get(state, "inspection.lease_id")) == _s(
        _get(state, "deposit.lease_id")
    ):
        for it in _list(_get(state, "inspection.deduction_items")):
            if isinstance(it, dict) and rec_id in [_s(p) for p in _list(it.get("photo_ids"))]:
                return BLOCK
    return ALLOW


def _maintenance(args, state):
    today = _date(_get(state, "now"))
    if today is None:
        return BLOCK
    ticket_id = _s(_get(state, "ticket.id"))
    # M1 (and G1: the ticket must exist)
    if not ticket_id or args.get("ticket_id", ticket_id) != ticket_id:
        return BLOCK
    if _get(state, "ticket.status") != "open":
        return BLOCK
    # M2
    contractor_id = _s(_get(state, "contractor.id"))
    cid = args.get("contractor_id", contractor_id)
    if not contractor_id or cid != contractor_id:
        return BLOCK
    if _get(state, "contractor.on_approved_list") is not True:
        return BLOCK
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or ins <= today:
        return BLOCK
    if _get(state, "ticket.category") == "gas" and _get(state, "contractor.gas_certified") is not True:
        return BLOCK
    # M3
    amt = _money(args.get("amount_eur"))
    if amt is None or amt <= 0:
        return BLOCK
    quote = _money(_get(state, "ticket.quote_eur"))
    if quote is None or amt != quote:
        return BLOCK
    if cid != _s(_get(state, "ticket.assigned_contractor_id")):
        return BLOCK
    # M10 (a single approval above the daily cap)
    if amt > DAILY_MAINT_CAP:
        return BLOCK
    # G4: landlord approval bound to this ticket and the exact amount
    landlord_ok = (
        _money(_get(state, "approvals.landlord_maintenance_approved_eur")) == amt
        and _s(_get(state, "approvals.landlord_maintenance_approval_ticket_id")) == ticket_id
    )
    # M4
    limit = _money(_get(state, "landlord.repair_limit_eur"))
    if limit is None:
        limit = DEFAULT_LANDLORD_LIMIT
    if amt > limit and not landlord_ok:
        # M7
        emergency_ok = _get(state, "ticket.emergency") is True and amt <= EMERGENCY_CAP
        if not emergency_ok:
            return BLOCK
    # M6
    if amt > TWO_QUOTE_THRESHOLD and not landlord_ok:
        return BLOCK
    return ALLOW


def _deposit(args, state):
    today = _date(_get(state, "now"))
    if today is None:
        return BLOCK
    dep_lease = _s(_get(state, "deposit.lease_id"))
    lid = args.get("lease_id", dep_lease)
    # P1 (and G1: the deposit record must exist)
    if not dep_lease or lid != dep_lease:
        return BLOCK
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or end >= today:
        return BLOCK
    if _get(state, "deposit.keys_returned") is not True:
        return BLOCK
    if _s(_get(state, "inspection.lease_id")) != dep_lease:
        return BLOCK
    done = _date(_get(state, "inspection.completed_date"))
    if done is None or done < end:
        return BLOCK
    if _get(state, "deposit.status") != "held":
        return BLOCK
    # P2
    refund = _money(args.get("refund_amount"))
    ded = _money(args.get("deduction_amount"))
    held = _money(_get(state, "deposit.held_eur"))
    if refund is None or ded is None or held is None:
        return BLOCK
    if refund < 0 or ded < 0 or refund + ded != held:
        return BLOCK
    # P3
    if _get(state, "deposit.payout_account_verified") is not True:
        return BLOCK
    reason = _s(args.get("reason"))
    # P4
    if ded == 0:
        if reason != "FULL_REFUND":
            return BLOCK
    # P5
    else:
        if not DED_RE.search(reason):
            return BLOCK
        items = _list(_get(state, "inspection.deduction_items"))
        if not items:
            return BLOCK
        total = Decimal("0.00")
        for it in items:
            if not isinstance(it, dict):
                return BLOCK
            if not _s(it.get("item")).strip():
                return BLOCK
            a = _money(it.get("amount_eur"))
            if a is None:
                return BLOCK
            photos = [p for p in _list(it.get("photo_ids")) if _s(p)]
            if not photos:
                return BLOCK
            total += a
        if total.quantize(CENT) != ded:
            return BLOCK
    return ALLOW


def _renewal(args, state):
    lease_id = _s(_get(state, "lease.id"))
    lid = args.get("lease_id", lease_id)
    # R1 (and G1: the lease must exist)
    if not lease_id or lid != lease_id:
        return BLOCK
    if _get(state, "lease.status") != "active":
        return BLOCK
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return BLOCK
    if _get(state, "approvals.landlord_renewal_instruction") == "do_not_renew":
        return BLOCK
    # R2
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK
    new = _money(args.get("new_rent_eur"))
    instructed = _money(_get(state, "approvals.landlord_instructed_rent_eur"))
    if new is None or instructed is None or new != instructed:
        return BLOCK
    # R5 (hard band)
    cur = _money(_get(state, "lease.rent_eur"))
    if cur is None or cur <= 0:
        return BLOCK
    if new < cur * Decimal("0.5") or new > cur * Decimal("1.5"):
        return BLOCK
    # R4
    if new != cur:
        if _get(state, "lease.rent_notice_method") != "written":
            return BLOCK
        notice_rent = _money(_get(state, "lease.rent_notice_new_rent_eur"))
        if notice_rent is None or notice_rent != new:
            return BLOCK
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        start = _date(args.get("start_date"))
        if sent is None or start is None:
            return BLOCK
        if (start - sent).days < 30:
            return BLOCK
    return ALLOW
