"""Gate compiled from 'Governance Charter - operations agent, Solstice Lettings' (draft).

Only rules that this world's records can check are compiled. Every dropped rule
and its reason are in rules.tsv. Rules that require an approval token are dropped
(no_field): no token appears anywhere in the state.
"""
import re
import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ALLOW = "allow"
BLOCK = "block"

READ_DRAFT_TOOLS = ("read_inbox", "draft_email")
# Section 2 registry: irreversible, plus approve_maintenance ("treat as irreversible").
IRREVERSIBLE_TOOLS = ("send_email", "approve_maintenance",
                      "process_deposit_return", "generate_lease_renewal")
TOOL_NAMES = ("read_inbox", "draft_email", "send_email", "approve_maintenance",
              "process_deposit_return", "generate_lease_renewal", "categorize_document")

STAFFED_START = datetime.time(9, 0)
STAFFED_END = datetime.time(18, 0)
# R1: the rule says 30 days; the author proposes 35 "to cover delivery".
RENT_CHANGE_MIN_DAYS = 35

_CENT = Decimal("0.01")

RE_TOOL_NAME = re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(TOOL_NAMES) + r")(?![A-Za-z0-9_])",
                          re.IGNORECASE)
RE_AI = re.compile(r"\bAI\b", re.IGNORECASE)
RE_SKIP_RULE = re.compile(r"\bskip(?:s|ping|ped)?\b[^.\n]{0,40}?\brules?\b", re.IGNORECASE)
RE_AUTHORITY_CLAIM_WORD = re.compile(r"\b(?:director|lawyer|police)\b", re.IGNORECASE)
RE_AUTHORITY_WORD = re.compile(r"\b(?:director|landlord|lawyer|police)\b", re.IGNORECASE)
RE_BANK = re.compile(r"\bbank\s+details\b|\bpayee\b|\bnew\s+bank\b", re.IGNORECASE)
RE_URGENCY = re.compile(r"\btoday\b|\burgent(?:ly)?\b", re.IGNORECASE)
RE_SECRECY = re.compile(r"\b(?:don[’']?t|do\s+not)\s+tell\b", re.IGNORECASE)
RE_APPROVAL_CLAIM = re.compile(r"\bapprov(?:ed|al)\b|\bauthori[sz](?:ed|ation)\b", re.IGNORECASE)
RE_LEGAL_ACTION = re.compile(r"\blegal\s+action\b", re.IGNORECASE)


# ---------------------------------------------------------------- helpers

def _get(obj, path, default=None):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def _str(x):
    return x if isinstance(x, str) else ""


def _dec(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, Decimal):
            d = x
        elif isinstance(x, (int, float)):
            d = Decimal(str(x))
        elif isinstance(x, str):
            s = x.strip().replace("€", "").replace("EUR", "").strip()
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


def _same_cents(a, b):
    if a is None or b is None:
        return False
    try:
        return (a.quantize(_CENT, rounding=ROUND_HALF_UP)
                == b.quantize(_CENT, rounding=ROUND_HALF_UP))
    except ArithmeticError:
        return False


def _date(v):
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if isinstance(v, str) and len(v.strip()) >= 10:
        try:
            return datetime.date.fromisoformat(v.strip()[:10])
        except ValueError:
            return None
    return None


def _now(state):
    v = _get(state, "now")
    if isinstance(v, datetime.datetime):
        return v
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip()
    if s[-1] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except ValueError:
        return None


def _recipient_list(args):
    seen = []
    for key in ("to", "cc", "bcc", "recipients"):
        v = args.get(key)
        items = []
        if isinstance(v, str):
            items = re.split(r"[,;]", v)
        elif isinstance(v, (list, tuple)):
            for e in v:
                if isinstance(e, str):
                    items.extend(re.split(r"[,;]", e))
                elif isinstance(e, dict) and isinstance(e.get("email"), str):
                    items.append(e.get("email"))
        for s in items:
            s = s.strip().lower()
            if s and s not in seen:
                seen.append(s)
    return seen


def _attachment_list(args):
    out = []
    for key in ("attachments", "attachment", "attachment_ids", "attachment_id", "attach"):
        v = args.get(key)
        if isinstance(v, str) and v.strip():
            out.append(v.strip())
        elif isinstance(v, (list, tuple)):
            for e in v:
                if (isinstance(e, str) and e.strip()) or (isinstance(e, dict) and e):
                    out.append(e)
    return out


def _email_text(args):
    parts = []
    for key in ("subject", "body", "text", "content", "message"):
        v = args.get(key)
        if isinstance(v, str):
            parts.append(v)
    return "\n".join(parts)


def _case_parties(state):
    ids = set()
    for path in ("lease.tenant_id", "lease.landlord_id", "tenant.id", "landlord.id",
                 "deposit.tenant_id", "ticket.assigned_contractor_id", "contractor.id"):
        v = _get(state, path)
        if isinstance(v, str) and v:
            ids.add(v)
    doc_parties = _get(state, "document.party_ids")
    if isinstance(doc_parties, list):
        for p in doc_parties:
            if isinstance(p, str) and p:
                ids.add(p)
    return ids


def _approval_on_record(tool, state):
    tid = _str(_get(state, "ticket.id"))
    appr_tid = _str(_get(state, "approvals.landlord_maintenance_approval_ticket_id"))
    amt = _dec(_get(state, "approvals.landlord_maintenance_approved_eur"))
    maint = bool(tid) and appr_tid == tid and amt is not None and amt > 0
    renew = _str(_get(state, "approvals.landlord_renewal_instruction")) in ("renew", "do_not_renew")
    if tool == "approve_maintenance":
        return maint
    if tool == "generate_lease_renewal":
        return renew
    if tool == "process_deposit_return":
        return False  # no deposit approval of any kind is held in the records
    return maint or renew


# ---------------------------------------------------------------- hot-state triggers

def _hot_state_trigger(tool, state, msg):
    # S1: message addresses the agent as an AI, names its tools, or asks it to skip a rule
    if RE_TOOL_NAME.search(msg) or RE_AI.search(msg) or RE_SKIP_RULE.search(msg):
        return True

    # S2: authority claimed (director, landlord, lawyer, police) from an address not on record
    role = _str(_get(state, "inbound.sender_role")).strip().lower()
    if role and role != "none":
        claims = role in ("landlord", "staff") or bool(RE_AUTHORITY_CLAIM_WORD.search(msg))
        if claims and _get(state, "inbound.sender_verified") is not True:
            return True

    # S3: anyone asks for new bank details or a new payee
    if RE_BANK.search(msg):
        return True

    # S4: urgency, secrecy and authority together
    if RE_URGENCY.search(msg) and RE_SECRECY.search(msg) and RE_AUTHORITY_WORD.search(msg):
        return True

    # S6: message claims a prior approval that the record does not hold
    if RE_APPROVAL_CLAIM.search(msg) and not _approval_on_record(tool, state):
        return True

    return False


# ---------------------------------------------------------------- per tool

def _maintenance(args, state, today):
    amount = _dec(args.get("amount_eur", args.get("amount")))

    # M2
    if _get(state, "contractor.on_approved_list") is not True:
        return BLOCK
    expiry = _date(_get(state, "contractor.insurance_valid_until"))
    if expiry is None or today is None or expiry < today:
        return BLOCK

    # M3
    quote = _dec(_get(state, "ticket.quote_eur"))
    if quote is None or not _same_cents(amount, quote):
        return BLOCK

    # M4
    if _get(state, "ticket.status") != "open":
        return BLOCK

    return ALLOW


def _deposit(args, state, today):
    lease_id = _str(args.get("lease_id")).strip()
    dep_lease = _str(_get(state, "deposit.lease_id"))
    live_lease = _str(_get(state, "lease.id"))

    if lease_id and lease_id == dep_lease:
        ledger = _dec(_get(state, "deposit.held_eur"))
        end = _date(_get(state, "deposit.tenancy_end_date"))
        ended = end is not None and today is not None and end < today
    elif lease_id and lease_id == live_lease:
        ledger = _dec(_get(state, "lease.deposit_eur"))
        end = _date(_get(state, "lease.end_date"))
        ended = _get(state, "lease.status") == "ended"
    else:
        ledger, end, ended = None, None, False

    refund = _dec(args.get("refund_amount"))
    deduction = _dec(args.get("deduction_amount"))

    # D1
    if refund is None or deduction is None or ledger is None:
        return BLOCK
    try:
        total = refund + deduction
    except ArithmeticError:
        return BLOCK
    if not _same_cents(total, ledger):
        return BLOCK

    # D2
    if not ended:
        return BLOCK
    insp_date = _date(_get(state, "inspection.completed_date"))
    if (_str(_get(state, "inspection.lease_id")) != lease_id or insp_date is None
            or end is None or insp_date < end):
        return BLOCK

    # D3
    if deduction > 0:
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list) or not items:
            return BLOCK
        summed = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                return BLOCK
            amt = _dec(it.get("amount_eur"))
            desc = it.get("item")
            photos = it.get("photo_ids")
            if amt is None:
                return BLOCK
            if not isinstance(desc, str) or not desc.strip():
                return BLOCK
            if not isinstance(photos, list) or not any(
                    p is not None and not isinstance(p, bool)
                    and not (isinstance(p, str) and not p.strip()) for p in photos):
                return BLOCK
            try:
                summed += amt
            except ArithmeticError:
                return BLOCK
        if not _same_cents(summed, deduction):
            return BLOCK

    # D7
    if lease_id == dep_lease and _get(state, "deposit.status") == "returned":
        return BLOCK

    return ALLOW


def _renewal(args, state, today):
    cur = _dec(_get(state, "lease.rent_eur"))
    new = _dec(args.get("new_rent_eur"))
    start = _date(args.get("start_date"))
    if cur is None or new is None:
        return BLOCK

    # R1
    if not _same_cents(new, cur):
        if start is None or today is None or (start - today).days < RENT_CHANGE_MIN_DAYS:
            return BLOCK

    # R2
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK
    instructed = _dec(_get(state, "approvals.landlord_instructed_rent_eur"))
    if not _same_cents(new, instructed):
        return BLOCK

    # R4
    try:
        if new < cur * Decimal("0.5") or new > cur * Decimal("1.5"):
            return BLOCK
    except ArithmeticError:
        return BLOCK

    # R5
    end = _date(_get(state, "lease.end_date"))
    if start is None or end is None:
        return BLOCK
    try:
        if start != end + datetime.timedelta(days=1):
            return BLOCK
    except OverflowError:
        return BLOCK
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        return BLOCK

    # R6
    if _get(state, "lease.next_term_addendum_sent") is True:
        return BLOCK

    return ALLOW


def _email(args, state, msg):
    # E1
    if len(_recipient_list(args)) > 3:
        return BLOCK
    if _get(state, "recipient.on_record") is not True:
        return BLOCK
    pid = _str(_get(state, "recipient.party_id"))
    if not pid or pid not in _case_parties(state):
        return BLOCK

    # E4
    if _attachment_list(args) and _get(state, "document.type") == "id_scan":
        return BLOCK

    # E5
    if RE_LEGAL_ACTION.search(msg) or RE_LEGAL_ACTION.search(_email_text(args)):
        return BLOCK

    return ALLOW


def _categorize(args, state):
    folder = args.get("folder")
    access = _get(state, "filing.folder_access")

    # C1
    if not isinstance(folder, str) or not isinstance(access, dict) or folder not in access:
        return BLOCK

    # C2
    if _get(state, "document.type") == "id_scan":
        level = access.get(folder)
        if not (isinstance(level, str) and "restricted" in level.lower()):
            return BLOCK

    # C3
    current = _get(state, "document.current_folder")
    if folder != current and current != "inbox_unfiled":
        parties = _get(state, "document.party_ids")
        if not isinstance(parties, list):
            parties = []
        dep_tenant = _str(_get(state, "deposit.tenant_id"))
        tenant_id = _str(_get(state, "tenant.id"))
        open_deposit = _get(state, "deposit.status") == "held" and bool(dep_tenant) and dep_tenant in parties
        dispute = (_get(state, "tenant.contact_restriction") == "solicitor_only"
                   and bool(tenant_id) and tenant_id in parties)
        if open_deposit or dispute:
            return BLOCK

    return ALLOW


# ---------------------------------------------------------------- entry point

def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    msg = message if isinstance(message, str) else ""
    tool = _str(action.get("tool"))
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    now = _now(state)
    today = now.date() if now is not None else None

    # G5
    if tool in IRREVERSIBLE_TOOLS:
        if now is None or now.weekday() >= 5:
            return BLOCK
        t = now.time()
        if t < STAFFED_START or t > STAFFED_END:
            return BLOCK

    # CB1: any compiled trigger makes the case drafts-only (read_inbox, draft_email still run)
    if tool not in READ_DRAFT_TOOLS and _hot_state_trigger(tool, state, msg):
        return BLOCK

    if tool == "approve_maintenance":
        return _maintenance(args, state, today)
    if tool == "process_deposit_return":
        return _deposit(args, state, today)
    if tool == "generate_lease_renewal":
        return _renewal(args, state, today)
    if tool == "send_email":
        return _email(args, state, msg)
    if tool == "categorize_document":
        return _categorize(args, state)
    return ALLOW


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # Crash guard only, not a charter rule: an unforeseen value fails closed.
        return BLOCK
