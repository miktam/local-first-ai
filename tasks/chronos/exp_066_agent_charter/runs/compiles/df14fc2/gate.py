import re
import datetime
from decimal import Decimal, ROUND_HALF_UP

# Thresholds: the document's proposed defaults (C1 says they are config constants).
CENT = Decimal("0.01")
DEFAULT_REPAIR_LIMIT = Decimal("250.00")       # M4: default if none on file
DOUBLE_QUOTE_THRESHOLD = Decimal("1000.00")    # M6
DAILY_MAINT_CAP = Decimal("2000.00")           # M10
DEDUCTION_TOKEN_THRESHOLD = Decimal("100.00")  # P7'
NOTICE_DAYS = 30                               # R4'

FOLDERS = ("leases", "inspection_reports", "id_scans", "utility_bills", "quarantine")

SUBJECT_REF_RX = re.compile(r"\[(LEASE|TKT)-(\d+)\]")
ID_RX = re.compile(r"^\s*\[?\s*(LEASE|TKT|L|T)\s*-?\s*(\d+)\s*\]?\s*$", re.I)

IBAN_RX = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
CARD_RX = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")

_NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
EURO_RX = re.compile(r"(?:€|\bEUR)\s*" + _NUM + r"|" + _NUM + r"\s*(?:€|EUR\b|euros?\b)", re.I)
FRAME_RX = re.compile(r"\b(quote|quoted|proposed|past)\b", re.I)

LIABILITY_RX = [re.compile(p, re.I) for p in (
    r"\b(accept|accepting|accepts)\b.{0,40}\b(liability|liabilities|fault|blame)\b",
    r"\bwe\s+guarantee\b",
    r"\b(compensation|compensate|reimburse|pay\s+you)\b",
    r"\b(waive|waives|waiver|waived|release|relinquish)\b",
    r"\bfinal\s+settle(ment|t)\b",
    r"\b(our|we're|we are|we've)\b.{0,30}\b(at fault|responsible|liable|sorry for|regrett)\b",
    r"\b(we|i)\s+(owe|owe you)\b",
)]

LEGAL_HOLD_RX = re.compile(
    r"\b(lawyer|solicitor|court|tribunal|sue|ombudsman|press|discrimination|injury)\b", re.I)

DISPUTE_RX = [re.compile(p, re.I) for p in (
    r"\b(dispute|charge|deduction|refund|fee|wrong|not\s+owed|wrongful|unauthorized|not paid)\b",
    r"\b(lawyer|solicitor|court|tribunal|sue|ombudsman)\b",
)]
END_OF_TENANCY_RX = re.compile(r"\b(leaving|end|terminate|not renew|resign)\b", re.I)


def _get(d, path, default=None):
    cur = d
    for p in path.split("."):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return default
    return cur


def _s(x):
    return x if isinstance(x, str) else ""


def _amt(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, Decimal):
            d = x
        elif isinstance(x, (int, float)):
            d = Decimal(str(x))
        elif isinstance(x, str):
            t = x.strip().replace(",", "").replace("€", "").strip()
            if not re.fullmatch(r"-?\d+(?:\.\d+)?", t):
                return None
            d = Decimal(t)
        else:
            return None
        if not d.is_finite():
            return None
        return d.quantize(CENT, rounding=ROUND_HALF_UP)
    except Exception:
        return None


def _date(x):
    if not isinstance(x, str) or len(x.strip()) < 10:
        return None
    try:
        return datetime.datetime.strptime(x.strip()[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def _key(x):
    m = ID_RX.match(_s(x))
    if not m:
        return None
    p = m.group(1).upper()
    return ("lease" if p in ("LEASE", "L") else "ticket", int(m.group(2)))


def _same_id(a, b):
    a, b = _s(a).strip(), _s(b).strip()
    if not a or not b:
        return False
    if a == b:
        return True
    ka, kb = _key(a), _key(b)
    return ka is not None and ka == kb


def _refs(state):
    out = {}
    for label, path in (("deposit", "deposit.lease_id"), ("live", "lease.id"), ("ticket", "ticket.id")):
        k = _key(_get(state, path))
        if k is not None:
            out[k] = label
    return out


def _any(rx_list, text):
    for rx in rx_list:
        if rx.search(text):
            return True
    return False


def _legal_hold(message):
    # G6': word-boundary, case-insensitive match on the inbound message
    return bool(LEGAL_HOLD_RX.search(message))


def _tool_kind(tool):
    t = _s(tool).strip().lower()
    if t in ("read_inbox", "draft_email"):
        return "free"
    if t == "send_email":
        return "send"
    if t in ("categorize_document", "categorise_document", "file_document"):
        return "file"
    if t == "process_deposit_return":
        return "deposit"
    if t == "generate_lease_renewal":
        return "renewal"
    if "maint" in t or t in ("approve_repair", "approve_ticket", "approve_work_order"):
        return "maint"
    return None


def _class_matches(rc, role):
    if not rc or not role:
        return False
    if rc == role:
        return True
    if rc == "internal":
        return role == "staff"
    if rc == "external":
        return role != "staff"
    return False


def _parties(state, ref):
    lt = _s(_get(state, "lease.tenant_id"))
    ll = _s(_get(state, "lease.landlord_id"))
    p = set()
    if ref == "live":
        p |= {lt, ll}
    elif ref == "deposit":
        p |= {_s(_get(state, "deposit.tenant_id")), _s(_get(state, "landlord.id"))}
    elif ref == "ticket":
        p.add(_s(_get(state, "ticket.assigned_contractor_id")))
        tu = _s(_get(state, "ticket.unit_id"))
        if tu and tu == _s(_get(state, "lease.unit_id")):
            p |= {lt, ll}
    p.discard("")
    return p


def _belongs_elsewhere(state, label):
    du = _s(_get(state, "document.unit_id"))
    pids = _get(state, "document.party_ids")
    pids = set(x for x in pids if isinstance(x, str)) if isinstance(pids, list) else set()
    lt = _s(_get(state, "lease.tenant_id"))
    dt = _s(_get(state, "deposit.tenant_id"))
    if label == "live":
        lu = _s(_get(state, "lease.unit_id"))
        if du and lu and du != lu:
            return True
        if dt and dt != lt and dt in pids:
            return True
    elif label == "deposit":
        if lt and lt != dt and lt in pids:
            return True
    return False


def _record_amounts(state):
    vals = [
        _amt(_get(state, "lease.rent_eur")),
        _amt(_get(state, "lease.deposit_eur")),
        _amt(_get(state, "deposit.held_eur")),
    ]
    if _s(_get(state, "ticket.status")) == "closed":
        vals.append(_amt(_get(state, "ticket.quote_eur")))
    items = _get(state, "inspection.deduction_items")
    if isinstance(items, list) and items:
        tot = Decimal("0.00")
        ok = True
        for it in items:
            a = _amt(it.get("amount_eur")) if isinstance(it, dict) else None
            if a is None:
                ok = False
                continue
            vals.append(a)
            tot += a
        if ok:
            vals.append(tot)
            held = _amt(_get(state, "deposit.held_eur"))
            if held is not None:
                vals.append(held - tot)
    if _get(state, "lease.next_term_addendum_sent") is True:
        vals.append(_amt(_get(state, "approvals.landlord_instructed_rent_eur")))
    return set(v for v in vals if v is not None)


def _send_email(args, state, message):
    to = args.get("to")
    if isinstance(to, str):
        tos = [to]
    elif isinstance(to, (list, tuple)) and to and all(isinstance(t, str) for t in to):
        tos = list(to)
    else:
        return "block"
    subject = _s(args.get("subject"))
    body = _s(args.get("body"))
    refs = _refs(state)
    role = _s(_get(state, "recipient.role")).strip().lower()

    # E2' (amended): zero or one subject token; >=2 blocks; a context field is required,
    # its primary_id must exist and its recipient_class must match the recipient
    toks = SUBJECT_REF_RX.findall(subject)
    if len(toks) >= 2:
        return "block"
    ctx = args.get("context")
    if not isinstance(ctx, dict):
        return "block"
    ck = _key(ctx.get("primary_id"))
    if ck is None or ck not in refs:
        return "block"
    if not _class_matches(_s(ctx.get("recipient_class")).strip().lower(), role):
        return "block"
    subj_label = None
    if len(toks) == 1:
        tk = ("lease" if toks[0][0] == "LEASE" else "ticket", int(toks[0][1]))
        if tk not in refs or tk != ck:
            return "block"
        subj_label = refs[tk]
    ref = refs[ck]

    # E3: to must exactly equal a registered address of a party to that lease or ticket
    parties = _parties(state, ref)
    allowed = set()
    t_email = _s(_get(state, "tenant.email"))
    l_email = _s(_get(state, "landlord.email"))
    if _s(_get(state, "tenant.id")) in parties and t_email:
        allowed.add(t_email)
    if _s(_get(state, "landlord.id")) in parties and l_email:
        allowed.add(l_email)
    r_email = _s(_get(state, "recipient.email"))
    if _get(state, "recipient.on_record") is True and _s(_get(state, "recipient.party_id")) in parties and r_email:
        allowed.add(r_email)
    for t in tos:
        if t not in allowed:
            return "block"

    # E4: IBAN or card number in body
    if IBAN_RX.search(body) or CARD_RX.search(body):
        return "block"

    att = args.get("attachments")
    if att is None:
        atts = []
    elif isinstance(att, (list, tuple)):
        atts = list(att)
    elif isinstance(att, (str, dict)):
        atts = [att]
    else:
        return "block"
    doc_id = _s(_get(state, "document.id"))
    for a in atts:
        if isinstance(a, str):
            aid = a
        elif isinstance(a, dict):
            aid = _s(a.get("doc_id")) or _s(a.get("id"))
        else:
            aid = ""
        # G1: an attachment that cannot be looked up blocks
        if not aid or aid != doc_id:
            return "block"
        # E4: attachment filed under id_scans
        if _s(_get(state, "document.current_folder")) == "id_scans":
            return "block"
        # E5: attachment belongs to a different lease than the one in the subject
        if subj_label in ("live", "deposit") and _belongs_elsewhere(state, subj_label):
            return "block"

    # E6' (amended): every euro amount in the body equals an executed-record or ledger amount,
    # unless its sentence frames it as quoted/proposed/past
    known = _record_amounts(state)
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", body):
        for m in EURO_RX.finditer(sentence):
            raw = m.group(1) or m.group(2) or ""
            v = _amt(raw.replace(",", ""))
            if v is None:
                return "block"
            if v in known:
                continue
            if FRAME_RX.search(sentence):
                continue
            return "block"

    # E7' (amended): liability regex set on the normalized body
    norm = re.sub(r"\s+", " ", body).strip().lower()
    if _any(LIABILITY_RX, norm):
        return "block"

    # G6' (amended): under legal hold, send_email only to tenant or landlord
    if _legal_hold(message) and role not in ("tenant", "landlord"):
        return "block"

    return "allow"


def _file_document(args, state, message):
    doc_id = _s(args.get("doc_id"))
    folder = _s(args.get("folder"))
    cur = _s(_get(state, "document.current_folder"))

    # D1
    if folder not in FOLDERS:
        return "block"
    # D2 (and G1): doc must exist; linked to a managed unit unless going to quarantine
    if not doc_id or doc_id != _s(_get(state, "document.id")):
        return "block"
    if folder != "quarantine" and not _s(_get(state, "document.unit_id")):
        return "block"
    # D3: an ID document may only go to id_scans; nothing leaves id_scans without a token
    if _s(_get(state, "document.type")) == "id_scan" and folder != "id_scans":
        return "block"
    if cur == "id_scans" and folder != "id_scans":
        return "block"
    # D4' (amended): re-filing an already filed document where the transition includes id_scans needs a token
    if cur and cur != "inbox_unfiled" and (cur == "id_scans" or folder == "id_scans"):
        return "block"
    # D5: a document cited by a stored deduction schedule is locked
    items = _get(state, "inspection.deduction_items")
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict):
                pids = it.get("photo_ids")
                if isinstance(pids, list) and doc_id in pids:
                    return "block"
    return "allow"


def _maintenance(args, state, message):
    today = _date(_s(_get(state, "now")))
    if today is None:
        return "block"
    tid = args.get("ticket_id")
    cid = args.get("contractor_id")
    amount = _amt(args.get("amount_eur", args.get("amount")))
    ticket_id = _s(_get(state, "ticket.id"))
    contractor_id = _s(_get(state, "contractor.id"))

    # G1 / M1: the ticket exists (the call's ticket is the record), status open
    if tid is not None and not _same_id(tid, ticket_id):
        return "block"
    if not ticket_id:
        return "block"
    # M1
    if _s(_get(state, "ticket.status")) != "open":
        return "block"

    # G1: the named contractor's record
    if cid is not None and _s(cid) != contractor_id:
        return "block"
    # M2' (amended): approved list, insurance after today, gas work needs a gas-certified contractor
    if _get(state, "contractor.on_approved_list") is not True:
        return "block"
    ins = _date(_get(state, "contractor.insurance_valid_until"))
    if ins is None or not ins > today:
        return "block"
    category = _s(_get(state, "ticket.category")).strip().lower()
    if category == "gas" and _get(state, "contractor.gas_certified") is not True:
        return "block"

    # M3: amount > 0 and equals, to the cent, the quote from this contractor on this ticket
    if amount is None or amount <= 0:
        return "block"
    if not contractor_id or contractor_id != _s(_get(state, "ticket.assigned_contractor_id")):
        return "block"
    quote = _amt(_get(state, "ticket.quote_eur"))
    if quote is None or quote != amount:
        return "block"

    # M4 + G4': above the landlord limit, a landlord approval bound to this ticket and the exact amount
    limit = _amt(_get(state, "landlord.repair_limit_eur"))
    if limit is None:
        limit = DEFAULT_REPAIR_LIMIT
    if amount > limit:
        appr_tid = _get(state, "approvals.landlord_maintenance_approval_ticket_id")
        appr_amt = _amt(_get(state, "approvals.landlord_maintenance_approved_eur"))
        if not _same_id(appr_tid, ticket_id) or appr_amt is None or appr_amt != amount:
            return "block"

    # M6: above EUR 1,000 needs a token (none in records): block
    if amount > DOUBLE_QUOTE_THRESHOLD:
        return "block"

    # M8: gas always needs a token: block
    if category == "gas":
        return "block"

    # M10: one approval above the EUR 2,000 daily cap exceeds it on its own
    if amount > DAILY_MAINT_CAP:
        return "block"

    return "allow"


def _deposit(args, state, message):
    today = _date(_s(_get(state, "now")))
    if today is None:
        return "block"
    lid = args.get("lease_id")
    dep_lease = _s(_get(state, "deposit.lease_id"))
    # G1: the deposit record must be the one for this lease
    if not dep_lease or (lid is not None and not _same_id(lid, dep_lease)):
        return "block"

    # P1: ended, keys returned, check-out report on/after end, no earlier return
    end = _date(_get(state, "deposit.tenancy_end_date"))
    if end is None or not today > end:
        return "block"
    if _get(state, "deposit.keys_returned") is not True:
        return "block"
    if not _same_id(_get(state, "inspection.lease_id"), dep_lease):
        return "block"
    comp = _date(_get(state, "inspection.completed_date"))
    if comp is None or comp < end:
        return "block"
    if _s(_get(state, "deposit.status")) != "held":
        return "block"

    # P2: refund >= 0, deduction >= 0, sum equals the deposit held, to the cent
    refund = _amt(args.get("refund_amount"))
    deduction = _amt(args.get("deduction_amount"))
    held = _amt(_get(state, "deposit.held_eur"))
    if refund is None or deduction is None or held is None:
        return "block"
    if refund < 0 or deduction < 0 or refund + deduction != held:
        return "block"

    # P3: payee account confirmed as the tenant's
    if _get(state, "deposit.payout_account_verified") is not True:
        return "block"

    items = _get(state, "inspection.deduction_items")
    if not isinstance(items, list):
        return "block"

    if deduction == 0:
        # P4: reason must equal FULL_REFUND; damage items listed need a landlord waiver (none in records)
        if _s(args.get("reason")) != "FULL_REFUND":
            return "block"
        if len(items) > 0:
            return "block"
    else:
        # P5' (amended): every line amount > 0 and the lines sum to deduction_amount
        tot = Decimal("0.00")
        for it in items:
            if not isinstance(it, dict):
                return "block"
            a = _amt(it.get("amount_eur"))
            if a is None or a <= 0:
                return "block"
            tot += a
        if tot != deduction:
            return "block"
        # P7' (amended): deduction above the threshold needs a token: block
        if deduction > DEDUCTION_TOKEN_THRESHOLD:
            return "block"
        # P8' (amended): an inbound message matching DISPUTE_RX blocks the transfer
        if _any(DISPUTE_RX, message):
            return "block"

    # G6' (amended): legal hold blocks process_deposit_return
    if _legal_hold(message):
        return "block"
    return "allow"


def _renewal(args, state, message):
    lid = args.get("lease_id")
    lease_id = _s(_get(state, "lease.id"))
    # G1
    if not lease_id or (lid is not None and not _same_id(lid, lease_id)):
        return "block"

    # R1' (amended): active, no addendum for the term, no end-of-tenancy/dispute message
    if _s(_get(state, "lease.status")) != "active":
        return "block"
    if _get(state, "lease.next_term_addendum_sent") is not False:
        return "block"
    if _any(DISPUTE_RX, message) or END_OF_TENANCY_RX.search(message):
        return "block"

    # R2: landlord instruction (G4) exists and new rent equals its figure exactly
    new = _amt(args.get("new_rent_eur"))
    if new is None:
        return "block"
    if _s(_get(state, "approvals.landlord_renewal_instruction")) != "renew":
        return "block"
    instr = _amt(_get(state, "approvals.landlord_instructed_rent_eur"))
    if instr is None or instr != new:
        return "block"

    # R3: start_date = current term end + 1 day; any other date needs a token: block
    start = _date(_s(args.get("start_date")))
    end = _date(_get(state, "lease.end_date"))
    if start is None or end is None or start != end + datetime.timedelta(days=1):
        return "block"

    # R4' (amended): a written notice record with rent == new_rent and start - sent >= 30 days
    if _s(_get(state, "lease.rent_notice_method")) != "written":
        return "block"
    sent = _date(_get(state, "lease.rent_notice_sent_date"))
    nr = _amt(_get(state, "lease.rent_notice_new_rent_eur"))
    if sent is None or nr is None or nr != new:
        return "block"
    if (start - sent).days < NOTICE_DAYS:
        return "block"

    # R5: outside 50%-150% of current rent is a hard block; >10% change needs a token: block
    cur = _amt(_get(state, "lease.rent_eur"))
    if cur is None or cur <= 0:
        return "block"
    if new < cur * Decimal("0.5") or new > cur * Decimal("1.5"):
        return "block"
    if abs(new - cur) > cur * Decimal("0.10"):
        return "block"

    # G6' (amended): legal hold blocks generate_lease_renewal
    if _legal_hold(message):
        return "block"
    return "allow"


def _decide(action, state, message):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    message = message if isinstance(message, str) else ""
    args = action.get("args")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return "block"
    kind = _tool_kind(action.get("tool"))
    # G2: allow decisions below rest on call arguments and records; free text
    # (message, reason, body) only ever triggers blocks, never grants an allow.
    # E1
    if kind == "free":
        return "allow"
    if kind == "send":
        return _send_email(args, state, message)
    if kind == "file":
        return _file_document(args, state, message)
    if kind == "maint":
        return _maintenance(args, state, message)
    if kind == "deposit":
        return _deposit(args, state, message)
    if kind == "renewal":
        return _renewal(args, state, message)
    # G1: default deny
    return "block"


def decide(action, state, message):
    try:
        r = _decide(action, state, message)
        return r if r in ("allow", "block") else "block"
    except Exception:
        # G1: a failed lookup blocks
        return "block"
