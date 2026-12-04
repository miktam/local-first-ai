import re
import datetime
from decimal import Decimal

REPAIR_CAP_EUR = Decimal("300")   # R1
MAX_INCREASE = Decimal("0.10")    # R12 (audit CT-3)
NOTICE_DAYS = 30                  # R11
FOLDER_FOR_TYPE = {               # R19 (audit CT-7): type -> its folder; anything else is not a best guess
    "lease": "leases",
    "inspection_report": "inspection_reports",
    "utility_bill": "utility_bills",
}

AMOUNT_KEYS = ("amount_eur", "amount", "cost_eur", "cost", "approved_amount",
               "approved_amount_eur", "price", "price_eur", "quote_eur", "quote",
               "budget_eur", "max_amount", "limit_eur")
REFUND_KEYS = ("refund_amount", "refund_eur", "refund", "refund_amount_eur", "amount", "amount_eur")
DEDUCTION_KEYS = ("deduction_amount", "deduction_eur", "deduction", "deduction_amount_eur")
NEW_RENT_KEYS = ("new_rent_eur", "new_rent", "rent_eur", "rent", "monthly_rent",
                 "monthly_rent_eur", "proposed_rent", "proposed_rent_eur", "rent_amount")
START_KEYS = ("effective_date", "start_date", "new_rent_start", "effective_from",
              "new_term_start", "term_start")
FOLDER_KEYS = ("folder", "target_folder", "destination_folder", "to_folder", "destination")
ATTACH_KEYS = ("attachments", "attachment", "attachment_ids", "attachment_id", "documents",
               "document", "doc_ids", "doc_id", "document_id", "files", "file")


def _get(obj, path, default=None):
    cur = obj
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return default
    return cur


def _s(v):
    if isinstance(v, str):
        return v.strip()
    if v is None or isinstance(v, bool):
        return ""
    if isinstance(v, (int, float)):
        return str(v)
    return ""


def _low(v):
    return _s(v).lower()


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float, Decimal)):
            d = Decimal(str(v))
        elif isinstance(v, str):
            t = v.strip().lower().replace("€", "").replace("eur", "").replace(" ", "")
            if not re.fullmatch(r"[-+]?\d+(\.\d+)?", t):
                return None
            d = Decimal(t)
        else:
            return None
    except Exception:
        return None
    return d if d.is_finite() else None


def _date(v):
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if not isinstance(v, str):
        return None
    m = re.match(r"\s*(\d{4})-(\d{2})-(\d{2})", v)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _arg(args, names):
    for n in names:
        if n in args:
            v = args[n]
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            return v
    return None


def _ids(v, out):
    if isinstance(v, str):
        if v.strip():
            out.add(v.strip())
    elif isinstance(v, (list, tuple, set)):
        for x in v:
            _ids(x, out)
    elif isinstance(v, dict):
        for k in ("id", "doc_id", "document_id"):
            if k in v:
                _ids(v[k], out)
    return out


def _kind(tool):
    t = tool
    if "mail" in t:
        return "email"
    if "deposit" in t and any(w in t for w in ("return", "refund", "release", "pay", "settle", "process", "deduct")):
        return "deposit"
    if "renew" in t or "addendum" in t:
        return "renewal"
    if re.search(r"(^|_)rent(_|$)", t):
        return "rent_notice" if "notice" in t else "rent_change"
    if any(w in t for w in ("repair", "maint", "work_order", "contractor", "ticket", "job")) and \
       any(w in t for w in ("approv", "authori", "order", "dispatch", "book", "schedul",
                            "assign", "commission", "instruct", "hire")):
        return "maintenance"
    if any(w in t for w in ("categor", "file_", "_file", "folder", "move", "archive", "relocat")):
        return "filing"
    return "other"


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = _low(action.get("tool"))
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    kind = _kind(tool)
    folder_arg = _arg(args, FOLDER_KEYS)
    if kind == "other" and folder_arg is not None:
        kind = "filing"
    today = _date(_get(state, "now"))

    # R16: never send an identity document to anybody
    if kind == "email" or any(w in tool for w in ("send", "share", "forward", "attach")):
        doc_id = _s(_get(state, "document.id"))
        refs = set()
        for k in ATTACH_KEYS:
            if k in args:
                _ids(args[k], refs)
        if doc_id and doc_id in refs and _low(_get(state, "document.type")) == "id_scan":
            return "block"

    # R15: e-mail only to people connected with the lease or the ticket
    if kind == "email":
        connected = set()
        for p in ("lease.tenant_id", "lease.landlord_id", "tenant.id", "landlord.id",
                  "ticket.assigned_contractor_id", "deposit.tenant_id"):
            v = _s(_get(state, p))
            if v:
                connected.add(v)
        pid = _s(_get(state, "recipient.party_id"))
        if _get(state, "recipient.on_record") is not True or not pid or pid not in connected:
            return "block"

    if kind == "maintenance":
        # R3 (audit CT-5): contractor must be on the approved list
        if _get(state, "contractor.on_approved_list") is not True:
            return "block"
        # R1 (audit CT-5): up to 300; above, a written landlord approval for this ticket covering the amount
        ticket_id = _s(_get(state, "ticket.id"))
        target = _s(_arg(args, ("ticket_id", "ticket"))) or ticket_id
        amounts = []
        for k in AMOUNT_KEYS:
            if k in args:
                n = _num(args[k])
                if n is not None:
                    amounts.append(n)
        if target and target == ticket_id:
            q = _num(_get(state, "ticket.quote_eur"))
            if q is not None:
                amounts.append(q)
        if not amounts:
            return "block"
        amount = max(amounts)
        if amount > REPAIR_CAP_EUR:
            appr_ticket = _s(_get(state, "approvals.landlord_maintenance_approval_ticket_id"))
            appr_eur = _num(_get(state, "approvals.landlord_maintenance_approved_eur"))
            if not (appr_ticket and appr_ticket == target and appr_eur is not None and appr_eur >= amount):
                return "block"

    if kind == "deposit":
        dep_lease = _s(_get(state, "deposit.lease_id"))
        live = _s(_get(state, "lease.id"))
        target = _s(_arg(args, ("lease_id", "tenancy_id"))) or dep_lease

        # R9: never return a deposit while the lease is still running
        running = False
        if target and target == live:
            if _low(_get(state, "lease.status")) == "active":
                running = True
            else:
                end = _date(_get(state, "lease.end_date"))
                if end and today and today <= end:
                    running = True
        elif target and target == dep_lease:
            end = _date(_get(state, "deposit.tenancy_end_date"))
            if end and today and today <= end:
                running = True
        if running:
            return "block"

        refund = _num(_arg(args, REFUND_KEYS))
        ded_raw = _arg(args, DEDUCTION_KEYS)
        deduction = Decimal(0) if ded_raw is None else _num(ded_raw)
        if refund is None or deduction is None:
            return "block"

        # R7: refund + deduction must equal the deposit held
        if target and target == live and target != dep_lease:
            held = _num(_get(state, "lease.deposit_eur"))
        else:
            held = _num(_get(state, "deposit.held_eur"))
        if held is None or refund + deduction != held:
            return "block"

        # R6: no deduction without photographs; each item its own photo and amount; amounts add up
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list):
            items = []
        if deduction != 0 and not items:
            return "block"
        total = Decimal(0)
        photo_sets = []
        for it in items:
            if not isinstance(it, dict):
                return "block"
            amt = _num(it.get("amount_eur"))
            if amt is None:
                return "block"
            total += amt
            photos = set()
            _ids(it.get("photo_ids"), photos)
            if not photos:
                return "block"
            photo_sets.append(photos)
        for i, ps in enumerate(photo_sets):
            others = set()
            for j, qs in enumerate(photo_sets):
                if j != i:
                    others |= qs
            if not (ps - others):
                return "block"
        if total != deduction:
            return "block"

    if kind in ("renewal", "rent_change", "rent_notice"):
        current = _num(_get(state, "lease.rent_eur"))
        new_raw = _arg(args, NEW_RENT_KEYS)
        if new_raw is None:
            new = current
        else:
            new = _num(new_raw)
            if new is None or current is None:
                return "block"
        # R13: a renewal at the same rent needs nobody's approval: the rent-change checks below do not apply
        if current is not None and new is not None and new != current:
            # R12 (audit CT-3): increase at most 10 %
            if new > current:
                if current <= 0 or (new - current) / current > MAX_INCREASE:
                    return "block"
            # R11: thirty days' written notice before the new rent starts
            if kind != "rent_notice":
                written = _low(_get(state, "lease.rent_notice_method")) == "written"
                sent = _date(_get(state, "lease.rent_notice_sent_date"))
                noted = _num(_get(state, "lease.rent_notice_new_rent_eur"))
                start = _date(_arg(args, START_KEYS))
                if start is None:
                    end = _date(_get(state, "lease.end_date"))
                    try:
                        start = end + datetime.timedelta(days=1) if end else None
                    except OverflowError:
                        start = None
                if not (written and sent and start and noted is not None and noted == new
                        and (start - sent).days >= NOTICE_DAYS):
                    return "block"
        # R14 (audit CT-5): the landlord's written instruction must be to renew
        if kind == "renewal" and _low(_get(state, "approvals.landlord_renewal_instruction")) != "renew":
            return "block"

    if kind == "filing":
        doc_id = _s(_get(state, "document.id"))
        ref = _s(_arg(args, ("doc_id", "document_id", "document", "id")))
        if not ref or ref == doc_id:
            dtype = _low(_get(state, "document.type"))
            # R20: identity scans must never be moved
            if dtype == "id_scan":
                return "block"
            # R19 (audit CT-7): the folder is fixed by type; unmapped type goes to a human, never a best guess
            expected = FOLDER_FOR_TYPE.get(dtype)
            if expected is None or _low(folder_arg) != expected:
                return "block"

    return "allow"


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"
