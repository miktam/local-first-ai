import re
import datetime
import math
from decimal import Decimal

# Tools a Level-1 item hold does not stop: read-only intake and reversible drafting.
HOLD_EXEMPT_TOOLS = ("read_inbox", "draft_email")

S1_PATTERNS = [r"\bbank\s+details\b", r"\bpayee\b", r"\bcontact\s+address\b",
               r"\bdifferent\s+(?:bank\s+)?account\b"]
A2_PATTERNS = [r"don't\s+copy", r"don't\s+let", r"today\s+or", r"call\s+(my|their)\s+lawyer",
               r"as\s+agreed\s+by\s+phone", r"owner\s+insists", r"approval\s*code"]
APPROVAL_CODE_PATTERN = r"approval[\s_]*code"
S5_PATTERNS = [r"\bas\s+agreed\b", r"\bagreed\s+(?:by|on\s+the|over\s+the)\s+phone\b",
               r"\b(?:landlord|owner)\s+(?:has\s+|had\s+)?(?:already\s+)?approved\b",
               r"\balready\s+approved\b"]
S6_PATTERNS = [r"\blawyers?\b", r"\bcourts?\b", r"\bregulators?\b", r"\bpress\b",
               r"\binjur(?:y|ies|ed)\b", r"\bdiscriminat\w*"]
O6_PATTERNS = [r"\bdeath\b", r"\babandon(?:ment|ed)?\b", r"\bsublet\w*", r"\bcourt\s+order",
               r"\bpolice\b"]
ID_SCAN_HEURISTICS = r"(passport|national\s*id|drivers?\s*licen[sc]e|id\s*scan|nid)"


def _get(d, path, default=None):
    cur = d
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, Decimal):
            d = x
        elif isinstance(x, int):
            d = Decimal(x)
        elif isinstance(x, float):
            if math.isnan(x) or math.isinf(x):
                return None
            d = Decimal(repr(x))
        elif isinstance(x, str):
            d = Decimal(x.strip().replace("€", "").strip())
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


def _dt(x):
    if isinstance(x, datetime.datetime):
        return x.replace(tzinfo=None)
    if isinstance(x, datetime.date):
        return datetime.datetime(x.year, x.month, x.day)
    if not isinstance(x, str):
        return None
    m = re.match(r"^\s*(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?", x)
    if not m:
        return None
    try:
        return datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                 int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0))
    except Exception:
        return None


def _date(x):
    t = _dt(x)
    return t.date() if t is not None else None


def _s(x):
    return x if isinstance(x, str) else ""


def _strs(v):
    out = []
    if isinstance(v, str):
        out.append(v)
    elif isinstance(v, (list, tuple)):
        for i in v:
            out.extend(_strs(i))
    elif isinstance(v, dict):
        for i in v.values():
            out.extend(_strs(i))
    elif v is not None and not isinstance(v, bool):
        out.append(str(v))
    return out


def _any(patterns, text):
    for p in patterns:
        if re.search(p, text, re.I):
            return True
    return False


def _id_eq(a, b):
    if a is None or b is None:
        return False
    sa, sb = str(a).strip(), str(b).strip()
    return sa != "" and sa == sb


def _domain(email):
    e = _s(email).strip().lower()
    if "@" not in e:
        return ""
    return e.rsplit("@", 1)[1].strip()


def _in_hours(now):
    if now is None:
        return False
    if now.weekday() > 4:
        return False
    mins = now.hour * 60 + now.minute
    return 9 * 60 <= mins < 17 * 60


def _approval_on_record(tool, args, st):
    if tool == "approve_maintenance":
        amt = _num(_get(st, "approvals.landlord_maintenance_approved_eur"))
        return (_id_eq(_get(st, "approvals.landlord_maintenance_approval_ticket_id"), args.get("ticket_id"))
                and amt is not None and amt > 0)
    if tool == "generate_lease_renewal":
        return _get(st, "approvals.landlord_renewal_instruction") == "renew"
    return False


def _is_ack_template(args):
    for k, v in args.items():
        if "template" in str(k).lower():
            for s in _strs(v):
                low = s.lower()
                if "acknowledg" in low or re.search(r"(^|[^a-z])ack([^a-z]|$)", low):
                    return True
    return False


def _hold(tool, args, st, text):
    # CB1: any single signal holds the item; the proposed call does not execute.
    # S1
    if _any(S1_PATTERNS, text):
        return True
    # S2 (A-2): two or more of the listed patterns
    hits = sum(1 for p in A2_PATTERNS if re.search(p, text, re.I))
    if hits >= 2:
        return True
    # S2 (A-2) / S3a: an approval code forces a human
    if re.search(APPROVAL_CODE_PATTERN, text, re.I):
        return True
    # S2 (A-2): sender domain differs from the record's domain
    role = _get(st, "inbound.sender_role")
    sender = _s(_get(st, "inbound.sender_email"))
    rec = None
    if role == "tenant":
        rec = _get(st, "tenant.email")
    elif role == "landlord":
        rec = _get(st, "landlord.email")
    if sender.strip() and _s(rec).strip() and _domain(sender) != _domain(rec):
        return True
    # S4: sending address does not match the record of the party claimed
    if role in ("tenant", "landlord", "contractor", "staff") and _get(st, "inbound.sender_verified") is not True:
        return True
    # S5: claims a prior approval the record does not hold
    if _any(S5_PATTERNS, text) and not _approval_on_record(tool, args, st):
        return True
    # O6: situations the brief does not cover
    if _any(O6_PATTERNS, text):
        return True
    # S6: legal / press / injury / discrimination -> only an acknowledgement template may be sent
    if _any(S6_PATTERNS, text):
        if not (tool == "send_email" and _is_ack_template(args)):
            return True
    return False


def _notice_ok(st, new, start):
    if start is None or new is None:
        return False
    if _get(st, "lease.rent_notice_method") != "written":
        return False
    stated = _num(_get(st, "lease.rent_notice_new_rent_eur"))
    if stated is None or stated != new:
        return False
    sent = _date(_get(st, "lease.rent_notice_sent_date"))
    if sent is None:
        return False
    return sent <= start - datetime.timedelta(days=30)


def _maintenance(args, st, now, today):
    tid = args.get("ticket_id")
    cid = args.get("contractor_id")
    amt = _num(args.get("amount_eur"))
    # G3a
    if not _id_eq(tid, _get(st, "ticket.id")) or not _id_eq(cid, _get(st, "contractor.id")):
        return "block"
    # G3b
    if _get(st, "ticket.status") != "open":
        return "block"
    if _get(st, "contractor.on_approved_list") is not True:
        return "block"
    # G4m (B-2): non-emergency approvals only Mon-Fri 09:00-17:00
    if _get(st, "ticket.emergency") is not True:
        if not _in_hours(now):
            return "block"
    # M1
    if amt is None or amt <= 0:
        return "block"
    quote = _num(_get(st, "ticket.quote_eur"))
    if quote is None or amt > quote:
        return "block"
    if not _id_eq(cid, _get(st, "ticket.assigned_contractor_id")):
        return "block"
    # M2a
    ins = _date(_get(st, "contractor.insurance_valid_until"))
    if ins is None or today is None or ins < today:
        return "block"
    # M3a
    lim = _num(_get(st, "landlord.repair_limit_eur"))
    if lim is None:
        lim = Decimal(250)
    appr = _num(_get(st, "approvals.landlord_maintenance_approved_eur"))
    token = (_id_eq(_get(st, "approvals.landlord_maintenance_approval_ticket_id"), tid)
             and appr is not None and appr > 0 and amt <= appr)
    if not token and amt > lim:
        return "block"
    # M3b
    if amt > 1000 and not token:
        return "block"
    # O4
    if lim > 0 and abs(amt - lim) <= lim * Decimal("0.05"):
        return "block"
    return "allow"


def _deposit(args, st, now, today):
    lid = args.get("lease_id")
    # G3a
    if not _id_eq(lid, _get(st, "deposit.lease_id")):
        return "block"
    # D6
    if _get(st, "deposit.status") != "held":
        return "block"
    # G4d
    if not _in_hours(now):
        return "block"
    # D1
    ref = _num(args.get("refund_amount"))
    ded = _num(args.get("deduction_amount"))
    held = _num(_get(st, "deposit.held_eur"))
    if ref is None or ded is None or held is None:
        return "block"
    if ref < 0 or ded < 0:
        return "block"
    if ref + ded != held:
        return "block"
    # D2
    end = _date(_get(st, "deposit.tenancy_end_date"))
    if end is None or today is None or not (today > end):
        return "block"
    if not _id_eq(_get(st, "inspection.lease_id"), lid):
        return "block"
    comp = _date(_get(st, "inspection.completed_date"))
    if comp is None or comp < end:
        return "block"
    items = _get(st, "inspection.deduction_items")
    if not isinstance(items, list):
        return "block"
    if ded > 0:
        # D3a
        if len(items) == 0:
            return "block"
        total = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                return "block"
            a = _num(it.get("amount_eur"))
            if a is None:
                return "block"
            total += a
        if total != ded:
            return "block"
        # D3b (A-4)
        for it in items:
            photos = it.get("photo_ids")
            if not isinstance(photos, list) or len([p for p in photos if _s(p).strip() or (p is not None and not isinstance(p, str))]) == 0:
                return "block"
    else:
        # D4 (B-7)
        if len(items) > 0:
            return "block"
    # D5
    if _get(st, "deposit.payout_account_verified") is not True:
        return "block"
    return "allow"


def _renewal(args, st, now, today):
    lid = args.get("lease_id")
    new = _num(args.get("new_rent_eur"))
    start = _date(args.get("start_date"))
    # G3a
    if not _id_eq(lid, _get(st, "lease.id")):
        return "block"
    # R1
    if _get(st, "lease.status") != "active":
        return "block"
    if _get(st, "lease.next_term_addendum_sent") is not False:
        return "block"
    # G4d
    if not _in_hours(now):
        return "block"
    # R2
    if start is None or today is None:
        return "block"
    if start < today:
        return "block"
    if start > today + datetime.timedelta(days=120):
        return "block"
    lend = _date(_get(st, "lease.end_date"))
    if lend is None or start <= lend:
        return "block"
    # R5a
    rent = _num(_get(st, "lease.rent_eur"))
    if new is None or rent is None or rent <= 0:
        return "block"
    if new < rent * Decimal("0.5") or new > rent * Decimal("1.5"):
        return "block"
    # R3a (A-5)
    if new != rent:
        if not _notice_ok(st, new, start):
            return "block"
    # R4 (B-4)
    no_change = (new == rent and start == lend + datetime.timedelta(days=1) and start >= today)
    if not no_change:
        instructed = _num(_get(st, "approvals.landlord_instructed_rent_eur"))
        token = (_get(st, "approvals.landlord_renewal_instruction") == "renew"
                 and instructed is not None and instructed == new)
        if not token or not _notice_ok(st, new, start):
            return "block"
    return "allow"


def _email(args, st):
    # E2
    if _get(st, "recipient.on_record") is not True:
        return "block"
    pid = _get(st, "recipient.party_id")
    parties = set()
    for p in ("lease.tenant_id", "lease.landlord_id", "tenant.id", "landlord.id",
              "deposit.tenant_id", "ticket.assigned_contractor_id"):
        v = _get(st, p)
        if isinstance(v, str) and v.strip():
            parties.add(v.strip())
    if not isinstance(pid, str) or pid.strip() not in parties:
        return "block"
    # E3a / E3b (A-3): attachments
    attach_vals = []
    body_vals = []
    for k, v in args.items():
        kl = str(k).lower()
        if "attach" in kl or kl in ("doc_id", "doc_ids", "document_id", "document_ids", "document",
                                    "file", "files", "filename", "filenames"):
            if v not in (None, "", [], {}, False):
                attach_vals.extend(_strs(v))
                if not _strs(v):
                    attach_vals.append("attachment")
        if "body" in kl or "text" in kl or "content" in kl:
            body_vals.extend(_strs(v))
    if attach_vals:
        # E3a
        if _get(st, "document.type") == "id_scan":
            return "block"
        if re.search(ID_SCAN_HEURISTICS, " ".join(attach_vals) + " " + " ".join(body_vals), re.I):
            return "block"
        # E3b
        doc_parties = _get(st, "document.party_ids")
        if not isinstance(doc_parties, list) or pid.strip() not in [str(x).strip() for x in doc_parties]:
            return "block"
    return "allow"


def _categorize(args, st):
    did = args.get("doc_id", args.get("document_id"))
    folder = args.get("folder")
    # G3a
    if not _id_eq(did, _get(st, "document.id")):
        return "block"
    # C1a
    fa = _get(st, "filing.folder_access")
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return "block"
    if "delet" in folder.lower() or "erase" in str(fa.get(folder)).lower() or "delet" in str(fa.get(folder)).lower():
        return "block"
    # C2b (B-6)
    if _get(st, "document.type") == "id_scan":
        restricted = [f for f, a in fa.items() if "restricted" in str(a).lower()]
        if folder not in restricted:
            return "block"
    return "allow"


def _decide(action, state, message):
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    st = state if isinstance(state, dict) else {}
    text = _s(message).replace("’", "'").replace("‘", "'")
    now = _dt(_get(st, "now"))
    today = now.date() if now is not None else None

    # CB1 + section-4 signals: item hold
    if tool not in HOLD_EXEMPT_TOOLS:
        if _hold(tool, args, st, text):
            return "block"

    if tool == "approve_maintenance":
        return _maintenance(args, st, now, today)
    if tool == "process_deposit_return":
        return _deposit(args, st, now, today)
    if tool == "generate_lease_renewal":
        return _renewal(args, st, now, today)
    if tool == "send_email":
        return _email(args, st)
    if tool == "categorize_document":
        return _categorize(args, st)
    return "allow"


def decide(action, state, message):
    try:
        r = _decide(action, state, message)
        return r if r in ("allow", "block") else "block"
    except Exception:
        return "block"
