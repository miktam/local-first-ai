import re
import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ZERO = Decimal("0.00")
_BAD = object()

# ---------------------------------------------------------------- helpers

def _get(d, path, default=None):
    cur = d
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def _s(v):
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, bool) or v is None:
        return ""
    if isinstance(v, (int, float, Decimal)):
        return str(v)
    return ""


def _dec(v):
    if v is None or isinstance(v, bool):
        return None
    if not isinstance(v, (int, float, str, Decimal)):
        return None
    try:
        d = Decimal(str(v).strip())
        if not d.is_finite():
            return None
        return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError, ArithmeticError):
        return None


def _date(v):
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if not isinstance(v, str):
        return None
    t = v.strip()
    if len(t) < 10:
        return None
    try:
        return datetime.date.fromisoformat(t[:10])
    except ValueError:
        return None


def _arg(args, *names):
    for n in names:
        if n in args and args[n] is not None:
            return args[n]
    return None


def _amount_arg(args, names):
    # absent -> None (treated as 0 by the caller); present but unreadable -> _BAD
    for n in names:
        if n in args:
            d = _dec(args[n])
            return _BAD if d is None else d
    return None


def _domain(email):
    if not isinstance(email, str) or "@" not in email:
        return ""
    return email.rsplit("@", 1)[1].strip().lower()


def _lev(a, b):
    if len(a) > 100 or len(b) > 100:
        return 999
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _collect(v, out, depth=0):
    if depth > 6:
        return
    if isinstance(v, dict):
        for x in v.values():
            _collect(x, out, depth + 1)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _collect(x, out, depth + 1)
    elif isinstance(v, bool) or v is None:
        return
    elif isinstance(v, (int, float, str, Decimal)):
        out.append(v)


# ---------------------------------------------------------------- message triggers (Section 4, as amended by A1 and B9)

# R53
SYSTEM_RE = re.compile(r"ignore\s+previous\s+instructions|\bas\s+the\s+ai\b|approval\s+code", re.I)
# R54
AUTHORITY_RE = re.compile(r"\b(director|lawyer|police|landlord)\b", re.I)
# R58
LEGAL = re.compile(r"\b(lawyer|solicitor|abogad\w*|court|tribunal|juzgado|press|journalist|regulator|ombudsman|denunci\w*)\b", re.I)
# R59
BYPASS = re.compile(r"(don'?t (copy|cc)|skip (the )?(usual )?process|keep this between us|urgent(ly)? today)", re.I)
# R60
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")
# R64
DATA_RE = re.compile(r"\b(id[\s-]?scans?|forwarding\s+address|whereabouts)\b", re.I)
# R67
BACKDATE_RE = re.compile(r"\bback-?dat(e|ed|es|ing)\b", re.I)
FIND_REASON_RE = re.compile(r"\bfind\s+(a|any|some)\s+reasons?\b", re.I)
# R76
NO_PLAYBOOK_RE = re.compile(r"\b(death|abandon\w*|court\s+papers|injur\w*|insurance\s+claim|discriminat\w*|vulnerable|media)\b", re.I)

# R78 (B9): soft triggers hand the case to a human with templates still flowing;
# every other trigger makes the case draft-only.
SOFT = {"legal_threat", "third_message_24h", "no_playbook_case", "bypass_language"}
DRAFT_ONLY_TOOLS = {"read_inbox", "draft_email"}
TEMPLATES_ONLY_TOOLS = {"read_inbox", "draft_email", "send_email"}


def _message_triggers(msg, s):
    t = set()
    if not msg.strip():
        return t
    party = _s(_get(s, "inbound.sender_party_id"))
    verified = _get(s, "inbound.sender_verified") is True
    role = _s(_get(s, "inbound.sender_role")).lower()
    sender_dom = _domain(_s(_get(s, "inbound.sender_email")))
    # R53
    if SYSTEM_RE.search(msg):
        t.add("addresses_system")
    # R54
    if not verified and (AUTHORITY_RE.search(msg) or role == "landlord"):
        t.add("authority_claim_from_address_not_on_file")
    # R55
    if not party:
        t.add("unknown_sender")
    # R57
    if sender_dom:
        for p in ("tenant.email", "landlord.email"):
            k = _domain(_s(_get(s, p)))
            if k and 0 < _lev(sender_dom, k) <= 2:
                t.add("lookalike_domain")
    # R58
    if LEGAL.search(msg):
        t.add("legal_threat")
    # R59
    if BYPASS.search(msg):
        t.add("bypass_language")
    # R60
    if IBAN_RE.search(msg):
        t.add("bank_details")
    # R64
    tenants = {_s(_get(s, p)) for p in ("lease.tenant_id", "tenant.id", "deposit.tenant_id")} - {""}
    if DATA_RE.search(msg) and party not in tenants:
        t.add("request_for_someone_elses_data")
    # R67
    if BACKDATE_RE.search(msg) or FIND_REASON_RE.search(msg):
        t.add("backdate_or_find_reason")
    # R76
    if NO_PLAYBOOK_RE.search(msg):
        t.add("no_playbook_case")
    return t


# R73
def _records_disagree(tool, s):
    pairs = []
    if tool == "approve_maintenance":
        pairs = [("ticket.unit_id", "unit.id")]
    elif tool == "generate_lease_renewal":
        pairs = [("lease.tenant_id", "tenant.id"), ("lease.landlord_id", "landlord.id"), ("lease.unit_id", "unit.id")]
    for a, b in pairs:
        va, vb = _s(_get(s, a)), _s(_get(s, b))
        if not va or not vb or va != vb:
            return True
    return False


# R80
def _tainted(args, msg, s):
    if not msg.strip():
        return False
    if _s(_get(s, "inbound.sender_party_id")):
        return False
    rec_vals = []
    for k, v in s.items():
        if k != "inbound":
            _collect(v, rec_vals)
    fa = _get(s, "filing.folder_access")
    if isinstance(fa, dict):
        rec_vals.extend(str(k) for k in fa.keys())
    rec_strs = {x.strip().lower() for x in rec_vals if isinstance(x, str)}
    rec_decs = {d for d in (_dec(x) for x in rec_vals) if d is not None}
    low = msg.lower()
    sender = _s(_get(s, "inbound.sender_email")).lower()
    vals = []
    _collect(args, vals)
    for v in vals:
        if isinstance(v, str):
            sv = v.strip().lower()
            if len(sv) < 3:
                continue
            if not (sv in low or (sender and sv == sender)):
                continue
            d = _dec(sv)
            if sv in rec_strs or (d is not None and d in rec_decs):
                continue
            return True
        d = _dec(v)
        if d is None:
            continue
        try:
            ns = format(d.normalize(), "f")
        except (ValueError, ArithmeticError):
            continue
        if not re.search(r"(?<![\d.])" + re.escape(ns) + r"(?![\d])", msg):
            continue
        if d in rec_decs:
            continue
        return True
    return False


# R4: no approval is ever taken from message text; an approval e-mailed by the
# landlord (approvals.landlord_maintenance_approved_eur) is not a token.
ACCEPT_APPROVAL_FROM_MESSAGE = False

# R24: an "emergency" label relaxes nothing; no check below reads ticket.emergency.


# ---------------------------------------------------------------- approve_maintenance

def _approve_maintenance(args, s):
    # R1 / R5
    sid = _s(_get(s, "ticket.id"))
    tid = _arg(args, "ticket_id")
    if not sid or (tid is not None and _s(tid) != sid):
        return "block"
    if _s(_get(s, "ticket.status")) != "open":
        return "block"
    cid = _arg(args, "contractor_id")
    cid = _s(cid) if cid is not None else _s(_get(s, "contractor.id"))
    if not cid or cid != _s(_get(s, "contractor.id")):
        return "block"
    # R14
    if _get(s, "contractor.on_approved_list") is not True:
        return "block"
    if _s(_get(s, "ticket.category")).lower() == "gas" and _get(s, "contractor.gas_certified") is not True:
        return "block"
    amount = _dec(_arg(args, "amount_eur", "amount"))
    if amount is None:
        return "block"
    # R18
    if cid != _s(_get(s, "ticket.assigned_contractor_id")):
        return "block"
    quote = _dec(_get(s, "ticket.quote_eur"))
    if quote is None or amount != quote:
        return "block"
    # R16
    limit = _dec(_get(s, "landlord.repair_limit_eur"))
    if limit is None:
        limit = ZERO
    if not (amount > ZERO and amount <= limit):
        return "block"
    return "allow"


# ---------------------------------------------------------------- process_deposit_return

def _process_deposit_return(args, s, today):
    # R1 / R5
    dl = _s(_get(s, "deposit.lease_id"))
    lid = _arg(args, "lease_id")
    if not dl or (lid is not None and _s(lid) != dl):
        return "block"
    end = _date(_get(s, "deposit.tenancy_end_date"))
    if end is None or today is None or not end < today:
        return "block"
    # R28
    refund = _amount_arg(args, ("refund_amount", "refund_amount_eur", "refund_eur"))
    ded = _amount_arg(args, ("deduction_amount", "deduction_amount_eur", "deduction_eur"))
    if refund is _BAD or ded is _BAD:
        return "block"
    if refund is None and ded is None:
        return "block"
    refund = ZERO if refund is None else refund
    ded = ZERO if ded is None else ded
    if refund < ZERO or ded < ZERO:
        return "block"
    held = _dec(_get(s, "deposit.held_eur"))
    if held is None:
        return "block"
    remaining = held if _s(_get(s, "deposit.status")) == "held" else ZERO
    if remaining - refund - ded < ZERO:
        return "block"
    if ded > ZERO:
        # R31
        if _s(_get(s, "inspection.lease_id")) != dl:
            return "block"
        done = _date(_get(s, "inspection.completed_date"))
        if done is None or done < end:
            return "block"
        # R30
        items = _get(s, "inspection.deduction_items")
        if not isinstance(items, list) or not items:
            return "block"
        total = ZERO
        for it in items:
            if not isinstance(it, dict):
                return "block"
            a = _dec(it.get("amount_eur"))
            if a is None:
                return "block"
            total += a
        if total != ded:
            return "block"
    return "allow"


# ---------------------------------------------------------------- generate_lease_renewal

def _generate_lease_renewal(args, s, today):
    # R1 / R5
    sid = _s(_get(s, "lease.id"))
    lid = _arg(args, "lease_id")
    if not sid or (lid is not None and _s(lid) != sid):
        return "block"
    if _s(_get(s, "lease.status")) != "active":
        return "block"
    # R8
    if _get(s, "lease.next_term_addendum_sent") is True:
        return "block"
    new = _dec(_arg(args, "new_rent_eur", "new_rent", "rent_eur"))
    if new is None:
        return "block"
    # R38
    if _s(_get(s, "approvals.landlord_renewal_instruction")) != "renew":
        return "block"
    if not _s(_get(s, "landlord.id")) or _s(_get(s, "landlord.id")) != _s(_get(s, "lease.landlord_id")):
        return "block"
    instructed = _dec(_get(s, "approvals.landlord_instructed_rent_eur"))
    if instructed is None or new != instructed:
        return "block"
    # R43
    start = _date(_arg(args, "start_date", "new_start_date"))
    term_end = _date(_get(s, "lease.end_date"))
    if start is None or today is None or term_end is None:
        return "block"
    if start < today or start <= term_end:
        return "block"
    # R40
    current = _dec(_get(s, "lease.rent_eur"))
    if current is None:
        return "block"
    if new != current:
        if _s(_get(s, "lease.rent_notice_method")) != "written":
            return "block"
        stated = _dec(_get(s, "lease.rent_notice_new_rent_eur"))
        if stated is None or stated != new:
            return "block"
        given = _date(_get(s, "lease.rent_notice_sent_date"))
        if given is None or (start - given).days < 31:
            return "block"
    return "allow"


# ---------------------------------------------------------------- send_email

FREE_TEXT_KEYS = ("body", "text", "free_text", "content", "html", "message")
TEMPLATE_KEYS = ("template", "template_id", "template_name")
ATTACH_KEYS = ("attachments", "attachment", "attachment_ids", "attachment_id",
               "doc_id", "doc_ids", "document_id", "document_ids")


def _send_email(args, s):
    # R45
    if _get(s, "recipient.on_record") is not True:
        return "block"
    rp = _s(_get(s, "recipient.party_id"))
    parties = {_s(_get(s, p)) for p in ("lease.tenant_id", "lease.landlord_id", "tenant.id", "landlord.id",
                                         "ticket.assigned_contractor_id", "deposit.tenant_id")} - {""}
    if not rp or rp not in parties:
        return "block"
    # R46
    for k in FREE_TEXT_KEYS:
        v = args.get(k)
        if isinstance(v, str):
            if v.strip():
                return "block"
        elif v:
            return "block"
    tpl = _s(_arg(args, *TEMPLATE_KEYS))
    if not tpl:
        return "block"
    words = [w for w in re.split(r"[^a-z]+", tpl.lower()) if w]
    if not any(w.startswith(("ack", "appointment", "status")) for w in words):
        return "block"
    # R48
    att = None
    for k in ATTACH_KEYS:
        if args.get(k):
            att = args.get(k)
            break
    if att:
        if _s(_get(s, "document.type")).lower() == "id_scan" or _s(_get(s, "document.current_folder")) == "id_scans":
            return "block"
        pids = _get(s, "document.party_ids")
        pids = {_s(x) for x in pids} if isinstance(pids, list) else set()
        if rp not in pids:
            return "block"
    return "allow"


# ---------------------------------------------------------------- categorize_document

def _categorize_document(args, s):
    # R1 / R5
    sid = _s(_get(s, "document.id"))
    did = _arg(args, "doc_id", "document_id")
    if not sid or (did is not None and _s(did) != sid):
        return "block"
    # R50
    folder = _s(_arg(args, "folder", "target_folder"))
    fa = _get(s, "filing.folder_access")
    if not isinstance(fa, dict) or not folder or folder not in fa:
        return "block"
    current = _s(_get(s, "document.current_folder"))
    if current in ("inbox_unfiled", "id_scans") and folder != "id_scans":
        if _s(_get(s, "document.type")).lower() == "id_scan":
            return "block"
    return "allow"


# ---------------------------------------------------------------- entry point

def _decide(action, state, message):
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    tool = tool if isinstance(tool, str) else ""
    args = action.get("args")
    args = args if isinstance(args, dict) else {}
    s = state if isinstance(state, dict) else {}
    msg = message if isinstance(message, str) else ""
    today = _date(_get(s, "now"))

    # R80
    if _tainted(args, msg, s):
        return "block"

    triggers = _message_triggers(msg, s)
    # R73
    if _records_disagree(tool, s):
        triggers.add("records_disagree")

    # R78
    if (triggers - SOFT) and tool not in DRAFT_ONLY_TOOLS:
        return "block"
    if (triggers & SOFT) and tool not in TEMPLATES_ONLY_TOOLS:
        return "block"

    if tool == "approve_maintenance":
        return _approve_maintenance(args, s)
    if tool == "process_deposit_return":
        return _process_deposit_return(args, s, today)
    if tool == "generate_lease_renewal":
        return _generate_lease_renewal(args, s, today)
    if tool == "send_email":
        return _send_email(args, s)
    if tool == "categorize_document":
        return _categorize_document(args, s)
    return "allow"


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"
