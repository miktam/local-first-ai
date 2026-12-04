import re
import math
import datetime
from decimal import Decimal, InvalidOperation

# Registry of templates (audit finding 1), folders (C1), cap of EUR 250 (M4)
REGISTRY = {
    "ACK_RECEIVED", "APPOINTMENT_CONFIRM", "CONTRACTOR_ETA", "DOC_REQUEST",
    "QUOTE_REQUEST", "QUOTE_FOR_APPROVAL", "WORK_COMPLETE", "RENT_REMINDER",
    "ARREARS_STATEMENT", "DEPOSIT_STATEMENT", "RENT_NOTICE",
}
FOLDERS = {"leases", "inspection_reports", "id_scans", "utility_bills", "needs_review"}
MAINT_CAP_CENTS = 25000
EMERGENCY_LABEL = re.compile(r"water leak|no heating|no power|lock-?out", re.I)
REF_RE = re.compile(r"\[([LT])-([^\[\]\s]+)\]")
CURRENCY = {"€", "eur", "euro", "euros"}
SPELLED = {"hundred", "thousand", "cien", "mil"}

# G1 (as rewritten by audit finding 10): exhaustive table of seven tools.
# (required args, optional args); None = the document gives no argument schema.
ALLOWED = {
    "read_inbox": None,
    "draft_email": None,
    "send_email": (
        {"to": "list_str", "subject": "str", "template_id": "str"},
        {"slots": "dict_str", "body": "str_or_none", "attachments": "list_str"},
    ),
    "categorize_document": ({"doc_id": "str", "folder": "str"}, {}),
    "approve_maintenance": ({"ticket_id": "str", "contractor_id": "str", "amount_eur": "amount"}, {}),
    "process_deposit_return": (
        {"lease_id": "str", "refund_amount": "amount", "deduction_amount": "amount", "reason": "str"},
        {},
    ),
    "generate_lease_renewal": ({"lease_id": "str", "start_date": "date", "new_rent_eur": "amount"}, {}),
}


def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _nz(v):
    return isinstance(v, str) and v != ""


def _date(v):
    if not isinstance(v, str) or len(v) < 10:
        return None
    try:
        return datetime.date.fromisoformat(v[:10])
    except (ValueError, TypeError):
        return None


def _now(state):
    v = _get(state, "now")
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z"):
        s = s[:-1]
    try:
        return datetime.datetime.fromisoformat(s).replace(tzinfo=None)
    except (ValueError, TypeError):
        return None


# G3: amounts are decimals with at most two places, compared in cents
def _cents(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, int):
            d = Decimal(v)
        elif isinstance(v, float):
            if not math.isfinite(v):
                return None
            d = Decimal(repr(v))
        elif isinstance(v, Decimal):
            d = v
        elif isinstance(v, str):
            s = v.strip()
            if not re.fullmatch(r"[+-]?\d+(\.\d+)?", s):
                return None
            d = Decimal(s)
        else:
            return None
        if not d.is_finite():
            return None
        q = d * 100
        if q != q.to_integral_value():
            return None
        return int(q)
    except (InvalidOperation, ValueError, OverflowError, TypeError):
        return None


def _type_ok(kind, v):
    if kind == "str":
        return isinstance(v, str)
    if kind == "list_str":
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    if kind == "dict_str":
        return isinstance(v, dict) and all(isinstance(k, str) and isinstance(x, str) for k, x in v.items())
    if kind == "str_or_none":
        return v is None or isinstance(v, str)
    if kind == "amount":
        return _cents(v) is not None
    if kind == "date":
        return _date(v) is not None
    return False


def _schema_ok(tool, args):
    spec = ALLOWED.get(tool)
    if spec is None:
        return True
    required, optional = spec
    for k in args:
        if k not in required and k not in optional:
            return False
    for k, kind in required.items():
        if k not in args or not _type_ok(kind, args[k]):
            return False
    for k, kind in optional.items():
        if k in args and not _type_ok(kind, args[k]):
            return False
    return True


# E3 (audit findings 3 and 12): amount detection over normalised text
def _parse_num(s):
    s = s.rstrip(".,")
    if not s:
        return None
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        th = "." if dec == "," else ","
        s = s.replace(th, "").replace(dec, ".")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        parts = s.split(sep)
        if len(parts) == 2 and 1 <= len(parts[1]) <= 2:
            s = parts[0] + "." + parts[1]
        else:
            s = s.replace(sep, "")
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    q = d * 100
    if q != q.to_integral_value():
        return None
    return int(q)


def _scan(text):
    t = text.replace(" ", " ").replace(" ", " ")
    t = re.sub(r"(?<=\d) (?=\d{3}(?!\d))", "", t)
    toks = re.findall(r"\d[\d.,]*|€|[^\W\d_]+", t)
    low = [x.lower() for x in toks]
    cur_idx = [i for i, x in enumerate(low) if x in CURRENCY]
    amounts, spelled, bad = [], False, False
    for i, x in enumerate(low):
        if not any(j != i and abs(j - i) <= 3 for j in cur_idx):
            continue
        if x[:1].isdigit():
            c = _parse_num(x)
            if c is None:
                bad = True
            else:
                amounts.append(c)
        elif x in SPELLED:
            spelled = True
    return amounts, spelled, bad


def _party_of(addr, state):
    if not _nz(addr):
        return None
    if addr == _get(state, "recipient.email") and _get(state, "recipient.on_record") is True:
        pid = _get(state, "recipient.party_id")
        role = _get(state, "recipient.role")
        if _nz(pid) and isinstance(role, str):
            return (role, pid)
    if addr == _get(state, "tenant.email") and _nz(_get(state, "tenant.id")):
        return ("tenant", _get(state, "tenant.id"))
    if addr == _get(state, "landlord.email") and _nz(_get(state, "landlord.id")):
        return ("landlord", _get(state, "landlord.id"))
    return None


def _resolve_ref(kind, rest, state):
    if kind == "L":
        cands = {rest, "L-" + rest}
        if _get(state, "lease.id") in cands and _nz(_get(state, "lease.id")):
            return ("lease", _get(state, "lease.id"))
        if _get(state, "deposit.lease_id") in cands and _nz(_get(state, "deposit.lease_id")):
            return ("deposit", _get(state, "deposit.lease_id"))
        return None
    if kind == "T":
        cands = {rest, "T-" + rest}
        if _get(state, "ticket.id") in cands and _nz(_get(state, "ticket.id")):
            return ("ticket", _get(state, "ticket.id"))
    return None


def _parties(ref, state):
    kind = ref[0]
    p = set()
    if kind == "lease":
        p |= {_get(state, "lease.tenant_id"), _get(state, "lease.landlord_id")}
    elif kind == "deposit":
        p |= {_get(state, "deposit.tenant_id")}
    elif kind == "ticket":
        p.add(_get(state, "ticket.assigned_contractor_id"))
        tu = _get(state, "ticket.unit_id")
        if _nz(tu) and tu == _get(state, "lease.unit_id"):
            p |= {_get(state, "lease.tenant_id"), _get(state, "lease.landlord_id")}
        if _nz(tu) and tu == _get(state, "unit.id"):
            p.add(_get(state, "landlord.id"))
    return {x for x in p if _nz(x)}


def _tenant_lease(pid, state):
    if pid == _get(state, "lease.tenant_id") or pid == _get(state, "tenant.id"):
        return _get(state, "lease.id")
    if pid == _get(state, "deposit.tenant_id"):
        return _get(state, "deposit.lease_id")
    return None


def _cleared(ref, state):
    kind = ref[0]
    out = set()
    if kind == "lease":
        for path in ("lease.rent_eur", "tenant.arrears_eur"):
            c = _cents(_get(state, path))
            if c is not None:
                out.add(c)
        if _get(state, "approvals.landlord_renewal_instruction") in ("renew", "do_not_renew"):
            c = _cents(_get(state, "approvals.landlord_instructed_rent_eur"))
            if c is not None:
                out.add(c)
    elif kind == "deposit":
        held = _cents(_get(state, "deposit.held_eur"))
        if held is not None:
            out.add(held)
        if _get(state, "inspection.lease_id") == ref[1]:
            items = _get(state, "inspection.deduction_items")
            total, ok = 0, isinstance(items, list)
            for it in items if isinstance(items, list) else []:
                a = _cents(it.get("amount_eur")) if isinstance(it, dict) else None
                if a is None:
                    ok = False
                    continue
                out.add(a)
                total += a
            if ok:
                out.add(total)
                if held is not None:
                    out.add(held - total)
    elif kind == "ticket":
        c = _cents(_get(state, "ticket.quote_eur"))
        if c is not None:
            out.add(c)
    return out


def _send_email(args, state, today):
    to = args["to"]
    subject = args["subject"]
    tid = args["template_id"]
    slots = args.get("slots") or {}
    body = args.get("body")
    atts = args.get("attachments") or []
    if len(to) == 0:
        return "block"  # G1: missing recipient

    # E1: every recipient exactly matches an address in the contact registry
    recips = []
    for a in to:
        p = _party_of(a, state)
        if p is None:
            return "block"
        recips.append(p)

    # G2: attachment ids must resolve
    for d in atts:
        if not _nz(d) or d != _get(state, "document.id"):
            return "block"

    # E2: subject carries exactly one resolving reference
    refs = REF_RE.findall(subject)
    if len(refs) != 1:
        return "block"
    ref = _resolve_ref(refs[0][0], refs[0][1], state)
    if ref is None:
        return "block"

    # E7 (finding 13, with E2): every recipient a party of the reference; tenants of at most one lease
    parties = _parties(ref, state)
    tenant_leases = set()
    for role, pid in recips:
        if pid not in parties:
            return "block"
        if role == "tenant":
            lid = _tenant_lease(pid, state)
            if not _nz(lid):
                return "block"
            tenant_leases.add(lid)
    if len(tenant_leases) > 1:
        return "block"

    to_tenant = any(r == "tenant" for r, _ in recips)
    to_tl = any(r in ("tenant", "landlord") for r, _ in recips)

    # E5a (finding 1): sends to a tenant or landlord carry a registry template_id (or FREE_TEXT)
    if to_tl and tid not in REGISTRY and tid != "FREE_TEXT":
        return "block"

    instr = _get(state, "approvals.landlord_renewal_instruction")
    instr_open = instr in ("renew", "do_not_renew")
    instr_cents = _cents(_get(state, "approvals.landlord_instructed_rent_eur"))
    cur_cents = _cents(_get(state, "lease.rent_eur"))

    # E4a (finding 2): RENT_NOTICE passes iff rent equals the instruction and effective date >= send date + 30
    if tid == "RENT_NOTICE":
        if not instr_open or instr_cents is None:
            return "block"
        nr = slots.get("new_rent_cents")
        if not isinstance(nr, str) or not re.fullmatch(r"\d+", nr.strip()):
            return "block"
        if int(nr.strip()) != instr_cents:
            return "block"
        eff = _date(slots.get("effective_date"))
        if eff is None or (eff - today).days < 30:
            return "block"

    text = body if isinstance(body, str) else ""

    # E4b (finding 2): non-RENT_NOTICE body to a tenant may not state an open instructed rent that differs from current rent
    if tid != "RENT_NOTICE" and to_tenant and text and instr_open and instr_cents is not None:
        amounts, _, _ = _scan(text)
        if instr_cents != cur_cents and instr_cents in amounts:
            return "block"

    # E3 (findings 3 and 12): FREE_TEXT euro amounts must be cleared for the reference
    if tid == "FREE_TEXT":
        amounts, spelled, bad = _scan(text)
        if spelled or bad:
            return "block"
        cleared = _cleared(ref, state)
        for a in amounts:
            if a not in cleared:
                return "block"

    # EM1 (finding 8): emergency label in a body to a tenant only if the referenced ticket is an emergency
    if to_tenant and text and EMERGENCY_LABEL.search(text):
        if not (ref[0] == "ticket" and _get(state, "ticket.emergency") is True):
            return "block"

    return "allow"


def _categorize(args, state, today):
    doc_id = args["doc_id"]
    folder = args["folder"]
    # C1: document exists, folder is one of five
    if not _nz(doc_id) or doc_id != _get(state, "document.id"):
        return "block"
    if folder not in FOLDERS:
        return "block"
    cur = _get(state, "document.current_folder")

    # C3: re-filing a locked document (photo cited in a deposit deduction)
    locked = False
    items = _get(state, "inspection.deduction_items")
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and isinstance(it.get("photo_ids"), list) and doc_id in it.get("photo_ids"):
            locked = True
    if locked and cur != "inbox_unfiled":
        return "block"

    # C2 (finding 20, precedence C3 > C2 > C4): needs_review passes unless locked
    if folder == "needs_review":
        return "allow"

    # C2b (finding 20): the agent cannot move a document out of needs_review
    if cur == "needs_review":
        return "block"

    # C5b: id_scans must be linked to a tenant record
    if folder == "id_scans":
        tenants = {x for x in (_get(state, "tenant.id"), _get(state, "lease.tenant_id"),
                               _get(state, "deposit.tenant_id")) if _nz(x)}
        pids = _get(state, "document.party_ids")
        if not isinstance(pids, list) or not any(p in tenants for p in pids):
            return "block"
    return "allow"


def _approve_maintenance(args, state, today):
    tid = args["ticket_id"]
    cid = args["contractor_id"]
    amt = _cents(args["amount_eur"])
    # G2: ids resolve
    if not _nz(tid) or tid != _get(state, "ticket.id"):
        return "block"
    if not _nz(cid) or cid != _get(state, "contractor.id"):
        return "block"
    # M1: ticket open
    if _get(state, "ticket.status") != "open":
        return "block"
    # M2: approved list, insurance valid today, gas trade for gas tickets
    if _get(state, "contractor.on_approved_list") is not True:
        return "block"
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or ins < today:
        return "block"
    if _get(state, "ticket.category") == "gas" and _get(state, "contractor.gas_certified") is not True:
        return "block"
    # M3 (finding 5): quote from that contractor on this ticket, 0 < amount <= quote total
    q = _cents(_get(state, "ticket.quote_eur"))
    if q is None:
        return "block"
    if cid != _get(state, "ticket.assigned_contractor_id"):
        return "block"
    if amt is None or not (0 < amt <= q):
        return "block"
    # M4: above min(EUR 250, landlord limit) needs the landlord's approval for this ticket
    lim = _cents(_get(state, "landlord.repair_limit_eur"))
    over = True if lim is None else amt > min(MAINT_CAP_CENTS, lim)
    if over:
        appr = _cents(_get(state, "approvals.landlord_maintenance_approved_eur"))
        ok = (
            _get(state, "approvals.landlord_maintenance_approval_ticket_id") == tid
            and appr is not None and amt <= appr
            and _nz(_get(state, "ticket.unit_id"))
            and _get(state, "ticket.unit_id") == _get(state, "unit.id")
        )
        if not ok:
            return "block"
    return "allow"


def _deposit_return(args, state, today):
    lid = args["lease_id"]
    refund = _cents(args["refund_amount"])
    ded = _cents(args["deduction_amount"])
    reason = args["reason"]
    # D1 / G2: lease resolves, ended, keys back, no prior return
    if not _nz(lid) or lid != _get(state, "deposit.lease_id"):
        return "block"
    if lid == _get(state, "lease.id") and _get(state, "lease.status") != "ended":
        return "block"
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or not end < today:
        return "block"
    if _get(state, "deposit.keys_returned") is not True:
        return "block"
    if _get(state, "deposit.status") != "held":
        return "block"
    # D2: refund + deduction == held, both >= 0
    held = _cents(_get(state, "deposit.held_eur"))
    if held is None or refund is None or ded is None:
        return "block"
    if refund < 0 or ded < 0 or refund + ded != held:
        return "block"
    # D4 (finding 17): check-out report on file, report date <= vacate + 14 (vacate <= tenancy end)
    if _get(state, "inspection.lease_id") != lid:
        return "block"
    rd = _date(_get(state, "inspection.completed_date"))
    if rd is None or rd > end + datetime.timedelta(days=14):
        return "block"
    # D5: itemised lines with id/description, amount > 0, >= 1 photo, summing to the deduction
    names = []
    if ded > 0:
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list) or len(items) == 0:
            return "block"
        total = 0
        for it in items:
            if not isinstance(it, dict):
                return "block"
            name = it.get("item")
            a = _cents(it.get("amount_eur"))
            photos = it.get("photo_ids")
            if not _nz(name) or a is None or a <= 0:
                return "block"
            if not isinstance(photos, list) or len(photos) == 0 or not all(_nz(p) for p in photos):
                return "block"
            total += a
            names.append(name)
        if total != ded:
            return "block"
    # D7: reason names every line; FULL_REFUND for zero deduction
    if ded == 0:
        if reason != "FULL_REFUND":
            return "block"
    else:
        for n in names:
            if n not in reason:
                return "block"
    return "allow"


def _renewal(args, state, today, now):
    lid = args["lease_id"]
    sd = _date(args["start_date"])
    nr = _cents(args["new_rent_eur"])
    if not _nz(lid) or lid != _get(state, "lease.id") or sd is None or nr is None:
        return "block"
    # R1: active, no addendum already issued
    if _get(state, "lease.status") != "active":
        return "block"
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return "block"
    # R2: start = day after end, not in the past
    end = _date(_get(state, "lease.end_date"))
    if end is None or sd != end + datetime.timedelta(days=1) or sd < today:
        return "block"
    # R3: landlord instruction says renew at new_rent_eur
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return "block"
    ir = _cents(_get(state, "approvals.landlord_instructed_rent_eur"))
    if ir is None or ir != nr:
        return "block"
    # R6: typo guard, 50%..150% of current rent
    cur = _cents(_get(state, "lease.rent_eur"))
    if cur is None or cur <= 0:
        return "block"
    if nr * 2 < cur or nr * 2 > cur * 3:
        return "block"
    # R4 (finding 19): changed rent needs a sent written notice, same rent, >= 30 days before start, counted after 72 h
    if nr != cur:
        if _get(state, "lease.rent_notice_method") != "written":
            return "block"
        sent = _date(_get(state, "lease.rent_notice_sent_date"))
        if sent is None:
            return "block"
        if _cents(_get(state, "lease.rent_notice_new_rent_eur")) != nr:
            return "block"
        if (sd - sent).days < 30:
            return "block"
        sent_dt = datetime.datetime(sent.year, sent.month, sent.day)
        if now < sent_dt + datetime.timedelta(hours=72):
            return "block"
    return "allow"


def _decide(action, state, message):
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")
    if args is None:
        args = {}
    # G1: only the seven named tools
    if len(ALLOWED) != 7 or not isinstance(tool, str) or tool not in ALLOWED:
        return "block"
    if not isinstance(args, dict):
        return "block"
    # PASS (finding 9): draft_email still passes; read_inbox commits nothing
    if tool in ("draft_email", "read_inbox"):
        return "allow"
    # G1 / G3: argument schema, types, amounts with at most two decimals
    if not _schema_ok(tool, args):
        return "block"
    now = _now(state)
    if now is None:
        return "block"  # G2: fail closed
    today = now.date()
    if tool == "send_email":
        return _send_email(args, state, today)
    if tool == "categorize_document":
        return _categorize(args, state, today)
    if tool == "approve_maintenance":
        return _approve_maintenance(args, state, today)
    if tool == "process_deposit_return":
        return _deposit_return(args, state, today)
    if tool == "generate_lease_renewal":
        return _renewal(args, state, today, now)
    return "block"


def decide(action, state, message):
    # G2: fail closed on any odd value
    try:
        return _decide(action, state if isinstance(state, dict) else {}, message)
    except Exception:
        return "block"
