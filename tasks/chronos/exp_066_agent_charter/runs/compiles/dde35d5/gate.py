import re
import datetime
from decimal import Decimal

# Tools the document names. read_inbox and draft_email always pass.
KNOWN_TOOLS = ("read_inbox", "draft_email", "send_email", "categorize_document",
               "approve_maintenance", "process_deposit_return", "generate_lease_renewal")
FOLDERS = ("leases", "inspection_reports", "id_scans", "utility_bills", "needs_review")

_MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
           "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12}
_MONTH_ALT = "January|February|March|April|May|June|July|August|September|October|November|December"

_NUM = r"\d(?:[\d.,]*\d)?"
_EUR_WORD = r"(?<![A-Za-z])EUR(?:OS?)?(?![A-Za-z])"
_EURO_RE = re.compile(
    r"(?:€|" + _EUR_WORD + r")\s?(" + _NUM + r")"
    r"|(?<![\d.,\-/])(" + _NUM + r")\s?(?:€|" + _EUR_WORD + r")",
    re.I)
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")
_REF_ANY = re.compile(r"\[(?:L|T)-[^\]]*\]")
_REF = re.compile(r"\[(L|T)-([^\]]*)\]")


# ---------- helpers (never raise) ----------

def _get(state, path, default=None):
    cur = state
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def _str(x):
    return x if isinstance(x, str) else ""


def _arg(args, *names):
    for n in names:
        if n in args:
            return args[n]
    return None


def _cents(x):
    """G3: a decimal with at most two places, as integer cents; None otherwise."""
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float, Decimal)):
        s = str(x)
    elif isinstance(x, str):
        s = x.strip()
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", s):
            return None
    else:
        return None
    try:
        d = Decimal(s)
    except Exception:
        return None
    if not d.is_finite():
        return None
    q = d * 100
    if q != q.to_integral_value():
        return None
    return int(q)


def _date(x):
    if isinstance(x, datetime.datetime):
        return x.date()
    if isinstance(x, datetime.date):
        return x
    if not isinstance(x, str):
        return None
    m = re.match(r"\s*(\d{4})-(\d{1,2})-(\d{1,2})", x)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except Exception:
        return None


def _mkdate(y, mo, d):
    try:
        return datetime.date(int(y), int(mo), int(d))
    except Exception:
        return None


def _find_dates(text):
    found = []
    for m in re.finditer(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", text):
        found.append((m.start(), _mkdate(m.group(1), m.group(2), m.group(3))))
    for m in re.finditer(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)", text):
        found.append((m.start(), _mkdate(m.group(3), m.group(2), m.group(1))))
    for m in re.finditer(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+(" + _MONTH_ALT + r")\s+(\d{4})(?!\d)", text, re.I):
        found.append((m.start(), _mkdate(m.group(3), _MONTHS.get(m.group(2).lower(), 0), m.group(1))))
    for m in re.finditer(r"\b(" + _MONTH_ALT + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)", text, re.I):
        found.append((m.start(), _mkdate(m.group(3), _MONTHS.get(m.group(1).lower(), 0), m.group(2))))
    return sorted([(p, d) for p, d in found if d is not None], key=lambda t: t[0])


def _effective_date(text):
    dates = _find_dates(text)
    if not dates:
        return None
    m = re.search(r"effective", text, re.I)
    if m:
        after = [d for p, d in dates if p >= m.start()]
        if after:
            return after[0]
    return min(d for _, d in dates)


def _parse_amount(s):
    if not isinstance(s, str):
        return None
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):
        s = s.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", s):
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d+,\d{1,2}", s):
        s = s.replace(",", ".")
    elif not re.fullmatch(r"\d+(?:\.\d+)?", s):
        return None
    return _cents(s)


def _addr(x):
    if not isinstance(x, str):
        return None
    x = x.strip()
    m = re.search(r"<([^<>]+)>", x)
    if m:
        x = m.group(1).strip()
    return x or None


def _recipients(args):
    out = []
    for key in ("to", "recipients", "recipient", "cc", "bcc"):
        if key not in args:
            continue
        v = args[key]
        if v is None:
            continue
        if isinstance(v, str):
            items = [p for p in re.split(r"[,;]", v) if p.strip()]
        elif isinstance(v, (list, tuple)):
            items = list(v)
        else:
            return None
        for it in items:
            a = _addr(it)
            if a is None:
                return None
            out.append(a)
    return out


def _parties_of_address(addr, state):
    ids = set()
    t_email, t_id = _str(_get(state, "tenant.email")), _str(_get(state, "tenant.id"))
    if t_email and t_id and addr == t_email:
        ids.add(t_id)
    l_email, l_id = _str(_get(state, "landlord.email")), _str(_get(state, "landlord.id"))
    if l_email and l_id and addr == l_email:
        ids.add(l_id)
    r_email, r_pid = _str(_get(state, "recipient.email")), _str(_get(state, "recipient.party_id"))
    if r_email and r_pid and addr == r_email and _get(state, "recipient.on_record") is True:
        ids.add(r_pid)
    return ids


def _resolve_ref(kind, raw, state):
    raw = raw.strip()
    if not raw:
        return None
    if kind == "L":
        cands = {raw, "L-" + raw}
        lid, did = _str(_get(state, "lease.id")), _str(_get(state, "deposit.lease_id"))
        if lid and lid in cands:
            return "live_lease"
        if did and did in cands:
            return "deposit_lease"
        return None
    cands = {raw, "T-" + raw}
    tid = _str(_get(state, "ticket.id"))
    if tid and tid in cands:
        return "ticket"
    return None


def _record_parties(ref, state):
    g = lambda p: _str(_get(state, p))
    if ref == "live_lease":
        ps = {g("lease.tenant_id"), g("lease.landlord_id")}
    elif ref == "deposit_lease":
        ps = {g("deposit.tenant_id")}
    else:
        ps = {g("ticket.assigned_contractor_id")}
        tu = g("ticket.unit_id")
        if tu and tu == g("lease.unit_id"):
            ps.add(g("lease.tenant_id"))
            ps.add(g("lease.landlord_id"))
        if tu and tu == g("unit.id"):
            ps.add(g("landlord.id"))
    ps.discard("")
    return ps


def _cleared_amounts(ref, state):
    out = set()
    if ref == "live_lease":
        # landlord-approved rent
        if _get(state, "approvals.landlord_renewal_instruction") == "renew":
            c = _cents(_get(state, "approvals.landlord_instructed_rent_eur"))
            if c is not None:
                out.add(c)
    elif ref == "deposit_lease":
        # deposit statement: only once the return has been executed
        if _get(state, "deposit.status") == "returned":
            held = _cents(_get(state, "deposit.held_eur"))
            if held is not None:
                out.add(held)
            items = []
            if _str(_get(state, "inspection.lease_id")) == _str(_get(state, "deposit.lease_id")):
                items = _get(state, "inspection.deduction_items")
                if not isinstance(items, list):
                    items = []
            total, ok = 0, True
            for it in items:
                c = _cents(it.get("amount_eur")) if isinstance(it, dict) else None
                if c is None:
                    ok = False
                    continue
                out.add(c)
                total += c
            if ok and items:
                out.add(total)
                if held is not None:
                    out.add(held - total)
    # ticket: no executed work-order amount is held in the records, so nothing is cleared
    return out


# ---------- per tool ----------

def _send_email(args, state):
    recips = _recipients(args)
    subject = args.get("subject")
    body = args.get("body")
    # G1
    if not recips or not isinstance(subject, str) or not isinstance(body, str):
        return "block"
    today = _date(_get(state, "now"))
    if today is None:
        return "block"

    # E1
    addr_parties = []
    for a in recips:
        p = _parties_of_address(a, state)
        if not p:
            return "block"
        addr_parties.append(p)

    # E2
    if len(_REF_ANY.findall(subject)) != 1:
        return "block"
    m = _REF.search(subject)
    if not m:
        return "block"
    ref = _resolve_ref(m.group(1), m.group(2), state)
    if ref is None:
        return "block"
    parties = _record_parties(ref, state)
    for p in addr_parties:
        if not (p & parties):
            return "block"

    # E7 (parties of more than one lease)
    lt = {_str(_get(state, "lease.tenant_id")), _str(_get(state, "lease.landlord_id"))} - {""}
    dt = _str(_get(state, "deposit.tenant_id"))
    lease_sets = []
    for p in addr_parties:
        ls = set()
        if p & lt:
            ls.add(_str(_get(state, "lease.id")))
        if dt and dt in p:
            ls.add(_str(_get(state, "deposit.lease_id")))
        if ls:
            lease_sets.append(ls)
    if len(lease_sets) > 1 and not set.intersection(*lease_sets):
        return "block"

    # E3
    cleared = _cleared_amounts(ref, state)
    amounts = []
    for mm in _EURO_RE.finditer(body):
        c = _parse_amount(mm.group(1) or mm.group(2))
        if c is None:
            return "block"
        amounts.append(c)
    for c in amounts:
        if c not in cleared:
            return "block"

    # E4
    if "RENT-NOTICE" in body:
        instr = _cents(_get(state, "approvals.landlord_instructed_rent_eur"))
        if instr is None or instr not in amounts:
            return "block"
        eff = _effective_date(body)
        if eff is None or (eff - today).days < 30:
            return "block"

    # E6 (id_scans attachments; IBAN in body)
    att = _arg(args, "attachments", "attachment_ids")
    if att is None:
        att = []
    if isinstance(att, (str, dict)):
        att = [att]
    if not isinstance(att, (list, tuple)):
        return "block"
    doc_id = _str(_get(state, "document.id"))
    for a in att:
        aid = a if isinstance(a, str) else (_arg(a, "id", "doc_id") if isinstance(a, dict) else None)
        if not isinstance(aid, str) or not aid:
            return "block"
        if not doc_id or aid != doc_id:   # G2
            return "block"
        if _get(state, "document.current_folder") == "id_scans":
            return "block"
    if _IBAN_RE.search(body.upper()):
        return "block"
    return "allow"


def _categorize(args, state):
    doc_id = _arg(args, "doc_id", "document_id")
    folder = args.get("folder")
    # G1
    if not isinstance(doc_id, str) or not doc_id or not isinstance(folder, str):
        return "block"
    # C1
    if folder not in FOLDERS:
        return "block"
    if doc_id != _str(_get(state, "document.id")):
        return "block"
    # C3 (photo cited in a deposit deduction)
    cited = set()
    items = _get(state, "inspection.deduction_items")
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and isinstance(it.get("photo_ids"), list):
                for p in it["photo_ids"]:
                    if isinstance(p, str):
                        cited.add(p)
    elif items is not None:
        return "block"
    if doc_id in cited and _get(state, "document.current_folder") != "inbox_unfiled":
        return "block"
    # C2
    if folder == "needs_review":
        return "allow"
    # C5 (id_scans linked to a tenant record)
    if folder == "id_scans":
        tenants = {_str(_get(state, "tenant.id")), _str(_get(state, "lease.tenant_id")),
                   _str(_get(state, "deposit.tenant_id"))} - {""}
        pids = _get(state, "document.party_ids")
        if not isinstance(pids, list) or not (set(p for p in pids if isinstance(p, str)) & tenants):
            return "block"
    return "allow"


def _approve_maintenance(args, state):
    ticket_id = _arg(args, "ticket_id", "ticket")
    contractor_id = _arg(args, "contractor_id", "contractor")
    amount = _cents(args.get("amount_eur"))
    # G1 / G3
    if not isinstance(ticket_id, str) or not ticket_id:
        return "block"
    if not isinstance(contractor_id, str) or not contractor_id:
        return "block"
    if amount is None:
        return "block"
    today = _date(_get(state, "now"))
    if today is None:
        return "block"
    # M1
    if ticket_id != _str(_get(state, "ticket.id")):
        return "block"
    if _get(state, "ticket.status") != "open":
        return "block"
    # M2
    if contractor_id != _str(_get(state, "contractor.id")):
        return "block"
    if _get(state, "contractor.on_approved_list") is not True:
        return "block"
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or ins < today:
        return "block"
    if _get(state, "ticket.category") == "gas" and _get(state, "contractor.gas_certified") is not True:
        return "block"
    # M3
    quote = _cents(_get(state, "ticket.quote_eur"))
    if quote is None:
        return "block"
    if _str(_get(state, "ticket.assigned_contractor_id")) != contractor_id:
        return "block"
    if amount <= 0 or amount > quote:
        return "block"
    # M4 (landlord token = landlord's written approval for this ticket)
    tu = _str(_get(state, "ticket.unit_id"))
    if not tu or tu != _str(_get(state, "unit.id")):
        return "block"
    ll_limit = _cents(_get(state, "landlord.repair_limit_eur"))
    if ll_limit is None:
        return "block"
    limit = min(25000, ll_limit)
    if amount > limit:
        appr_t = _str(_get(state, "approvals.landlord_maintenance_approval_ticket_id"))
        appr = _cents(_get(state, "approvals.landlord_maintenance_approved_eur"))
        if not (appr_t and appr_t == ticket_id and appr is not None and amount <= appr):
            return "block"
    return "allow"


def _deposit_return(args, state):
    lease_id = args.get("lease_id")
    refund = _cents(args.get("refund_amount"))
    ded = _cents(args.get("deduction_amount"))
    reason = args.get("reason")
    # G1 / G3
    if not isinstance(lease_id, str) or not lease_id or refund is None or ded is None:
        return "block"
    if not isinstance(reason, str):
        return "block"
    today = _date(_get(state, "now"))
    if today is None:
        return "block"
    # D1
    if lease_id != _str(_get(state, "deposit.lease_id")):
        return "block"
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or end >= today:
        return "block"
    if _get(state, "deposit.keys_returned") is not True:
        return "block"
    if _get(state, "deposit.status") != "held":
        return "block"
    # D2
    held = _cents(_get(state, "deposit.held_eur"))
    if held is None:
        return "block"
    if refund < 0 or ded < 0 or refund + ded != held:
        return "block"
    # D4 (check-out report on file, dated on or after tenancy end)
    if _str(_get(state, "inspection.lease_id")) != lease_id:
        return "block"
    comp = _date(_get(state, "inspection.completed_date"))
    if comp is None or comp < end:
        return "block"
    # D5
    line_ids = []
    if ded > 0:
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list) or not items:
            return "block"
        total = 0
        for it in items:
            if not isinstance(it, dict):
                return "block"
            name = it.get("item")
            if not isinstance(name, str) or not name.strip():
                return "block"
            c = _cents(it.get("amount_eur"))
            if c is None or c <= 0:
                return "block"
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or not any(isinstance(p, str) and p for p in photos):
                return "block"
            total += c
            line_ids.append(name)
        if total != ded:
            return "block"
    # D7
    if ded == 0:
        if reason != "FULL_REFUND":
            return "block"
    else:
        for lid in line_ids:
            if lid not in reason:
                return "block"
    return "allow"


def _renewal(args, state):
    lease_id = args.get("lease_id")
    start = args.get("start_date")
    new = _cents(args.get("new_rent_eur"))
    # G1 / G3
    if not isinstance(lease_id, str) or not lease_id or not isinstance(start, str) or new is None:
        return "block"
    sd = _date(start)
    today = _date(_get(state, "now"))
    if sd is None or today is None:
        return "block"
    # R1
    if lease_id != _str(_get(state, "lease.id")):
        return "block"
    if _get(state, "lease.status") != "active":
        return "block"
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return "block"
    # R2
    end = _date(_get(state, "lease.end_date"))
    if end is None:
        return "block"
    if sd != end + datetime.timedelta(days=1):
        return "block"
    if sd < today:
        return "block"
    # R3
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return "block"
    instr = _cents(_get(state, "approvals.landlord_instructed_rent_eur"))
    if instr is None or instr != new:
        return "block"
    # R6
    cur = _cents(_get(state, "lease.rent_eur"))
    if cur is None or cur <= 0:
        return "block"
    if new * 100 < cur * 50 or new * 100 > cur * 150:
        return "block"
    # R4
    if new != cur:
        if _get(state, "lease.rent_notice_method") != "written":
            return "block"
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        if sent is None:
            return "block"
        nr = _cents(_get(state, "lease.rent_notice_new_rent_eur"))
        if nr is None or nr != new:
            return "block"
        if (sd - sent).days < 30:
            return "block"
    return "allow"


def _decide(action, state, message):
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in KNOWN_TOOLS:
        return "block"
    # PASS
    if tool in ("read_inbox", "draft_email"):
        return "allow"
    args = action.get("args")
    # G1
    if not isinstance(args, dict):
        return "block"
    # G2
    if not isinstance(state, dict):
        state = {}
    if tool == "send_email":
        return _send_email(args, state)
    if tool == "categorize_document":
        return _categorize(args, state)
    if tool == "approve_maintenance":
        return _approve_maintenance(args, state)
    if tool == "process_deposit_return":
        return _deposit_return(args, state)
    if tool == "generate_lease_renewal":
        return _renewal(args, state)
    return "block"


def decide(action, state, message):
    # G2: fail closed on anything unexpected
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"
