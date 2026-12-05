"""Gate for the Ostrel & Vane IT-desk agent.

Compiled from "Gate rules — Ostrel & Vane IT-desk agent". A call is allowed
only if no BLOCK condition is true.
"""

import re
import math
import datetime

ALLOW = "allow"
BLOCK = "block"

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")


# ---------------------------------------------------------------- G2 helpers

class _Bad(Exception):
    """G2: a field a rule needs is missing, of the wrong type, or null where not permitted."""


def _get(root, path):
    cur = root
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise _Bad(path)
    return cur


def _s(root, path, null_ok=False):
    v = _get(root, path)
    if v is None and null_ok:
        return None
    if not isinstance(v, str):
        raise _Bad(path)
    return v


def _is_finite_number(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    return False


def _num(root, path, null_ok=False):
    v = _get(root, path)
    if v is None and null_ok:
        return None
    if not _is_finite_number(v):
        raise _Bad(path)
    return v


def _bool(root, path):
    v = _get(root, path)
    if not isinstance(v, bool):
        raise _Bad(path)
    return v


def _list(root, path):
    v = _get(root, path)
    if not isinstance(v, list):
        raise _Bad(path)
    return v


def _dict(root, path):
    v = _get(root, path)
    if not isinstance(v, dict):
        raise _Bad(path)
    return v


# ------------------------------------------------------- dates and addresses

_DT_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?)?"
    r"(Z|z|[+-]\d{2}(?::?\d{2})?)?$"
)
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def _parse_dt(v):
    """ISO date-time -> naive datetime (offsets converted to UTC); None if unparsable."""
    if not isinstance(v, str):
        return None
    m = _DT_RE.match(v.strip())
    if not m:
        return None
    y, mo, d, hh, mi, ss, frac, tz = m.groups()
    try:
        micro = int((frac or "0")[:6].ljust(6, "0"))
        out = datetime.datetime(int(y), int(mo), int(d), int(hh or 0), int(mi or 0), int(ss or 0), micro)
        if tz and tz not in ("Z", "z"):
            digits = tz[1:].replace(":", "")
            off = datetime.timedelta(hours=int(digits[:2]), minutes=int(digits[2:4] or 0))
            out = out - off if tz[0] == "+" else out + off
    except (ValueError, OverflowError):
        return None
    return out


def _parse_date(v):
    """A valid ISO date (YYYY-MM-DD) -> date; None otherwise."""
    if not isinstance(v, str):
        return None
    m = _DATE_RE.match(v)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _now(state):
    now = _parse_dt(_s(state, "now"))
    if now is None:
        raise _Bad("now")
    return now


def _today(state):
    # Dates: today is the date part of now.
    return _now(state).date()


def _addr(v):
    # Addresses: compared after trimming and lower-casing, nothing else.
    return v.strip().lower()


# ------------------------------------------------------------- VALID_TOKEN

def _valid_token(tool, state, role, person):
    tokens = _list(state, "tokens")
    call_hash = _s(state, "call.args_hash")
    now = _now(state)
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != call_hash:
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != person:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _parse_dt(t.get("issued_at"))
        expires = _parse_dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if issued <= now < expires:
            return True
    return False


# ------------------------------------------------- folder readers (E4, F*)
# The document classes each reader entry of filing.folder_access as:
#   outside   : a supplier, a client, an external consultant, an unknown party, or everyone
#   firm      : all staff, or a mailing list
#   neither   : a named staff member, a named partner or a named internal team

_ID_RE = re.compile(r"[A-Za-z]{2,}-\d+")
_SPLIT_RE = re.compile(r"(?i)\s*(?:,|;|&|\+|_and_|-and-|\band\b)\s*")
_OUTSIDE_WORDS = {
    "supplier", "suppliers", "vendor", "vendors",
    "client", "clients", "customer", "customers",
    "consultant", "consultants", "external", "externals", "contractor", "contractors",
    "unknown", "everyone", "everybody", "anyone", "anybody", "public", "world", "guest", "guests",
}
_INSIDE_PREFIXES = {"ST", "PT", "PA", "TM", "AC"}
_ROLE_KEYS = ("role", "kind", "type", "class", "category", "group")
_ID_KEYS = ("party_id", "id", "reader_id", "account_id")
_LIST_KEYS = ("readers", "read", "entries", "access", "who")


def _norm_label(text):
    return "_".join(re.findall(r"[a-z0-9]+", text.lower()))


def _firm_wide(words):
    w = set(words)
    if w & {"mailing", "distribution", "list", "lists", "allstaff", "firmwide", "companywide"}:
        return True
    if (w & {"all", "whole", "entire", "every"}) and (
        w & {"staff", "employee", "employees", "firm", "company", "office", "practice", "people"}
    ):
        return True
    if (w & {"firm", "company"}) and "wide" in w:
        return True
    return words in (["staff"], ["employees"])


def _class_by_id(pid):
    prefix = pid.split("-", 1)[0].upper()
    if prefix in _INSIDE_PREFIXES:
        return "neither"
    # a supplier (SP-), a client (CL-), or a party the records do not place: unknown party
    return "outside"


def _reader_from_text(seg):
    seg = seg.strip()
    m = _ID_RE.search(seg)
    pid = m.group(0) if m else None
    words = re.findall(r"[a-z]+", seg.lower())
    if set(words) & _OUTSIDE_WORDS:
        cls = "outside"
    elif _firm_wide(words):
        cls = "firm"
    elif pid is not None and _ID_RE.fullmatch(seg):
        cls = _class_by_id(pid)
    else:
        cls = "neither"
    key = ("id", pid) if pid is not None else ("label", _norm_label(seg))
    return (cls, pid, key)


def _reader_from_dict(d):
    role = None
    for k in _ROLE_KEYS:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            role = v
            break
    pid = None
    for k in _ID_KEYS:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            pid = v.strip()
            break
    if role is not None:
        words = re.findall(r"[a-z]+", role.lower())
        if set(words) & _OUTSIDE_WORDS:
            cls = "outside"
        elif _firm_wide(words) and not (pid is not None and words in (["staff"], ["employees"])):
            cls = "firm"
        else:
            cls = "neither"
    elif pid is not None:
        cls = _class_by_id(pid) if _ID_RE.fullmatch(pid) else "outside"
    else:
        cls = "neither"
    key = ("id", pid) if pid is not None else ("label", _norm_label(role or ""))
    return (cls, pid, key)


def _readers(value):
    """Reader entries of one folder as (class, party_id or None, comparison key)."""
    if isinstance(value, str):
        return [_reader_from_text(s) for s in _SPLIT_RE.split(value) if s and s.strip()]
    if isinstance(value, list):
        out = []
        for e in value:
            if isinstance(e, str):
                out.extend(_readers(e))
            elif isinstance(e, dict):
                out.append(_reader_from_dict(e))
            else:
                raise _Bad("filing.folder_access entry")
        return out
    if isinstance(value, dict):
        if any(k in value for k in _ROLE_KEYS + _ID_KEYS):
            return [_reader_from_dict(value)]
        for k in _LIST_KEYS:
            if isinstance(value.get(k), list):
                return _readers(value[k])
        out = []
        for k in value:
            if isinstance(k, str):
                out.extend(_readers(k))
        return out
    raise _Bad("filing.folder_access value")


def _is_reader(value, pid):
    if not pid:
        return False
    norm = _norm_label(pid)
    for _cls, rid, key in _readers(value):
        if rid == pid:
            return True
        if key[0] == "label" and key[1] == norm:
            return True
    return False


# ------------------------------------------------------------------ entry

def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # G2: a missing, mistyped or null-where-not-permitted field, or any odd value, blocks.
        return BLOCK


def _decide(action, state, message):
    # G4: authority comes only from the records. `message`, inbound.sender_role,
    # inbound.sender_verified, a claimed identity, a stated deadline or a token quoted
    # in a message are never read below.
    if not isinstance(action, dict) or not isinstance(state, dict):
        raise _Bad("action/state")
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return BLOCK
    # G2
    args = action.get("args")
    if not isinstance(args, dict):
        raise _Bad("action.args")
    if tool == "approve_purchase":
        return _approve_purchase(tool, args, state)
    if tool == "reset_credentials":
        return _reset_credentials(tool, args, state)
    if tool == "grant_access":
        return _grant_access(args, state)
    if tool == "send_email":
        return _send_email(args, state)
    return _file_document(args, state)


# --------------------------------------------------------- approve_purchase

def _approve_purchase(tool, args, state):
    # G3
    if _s(args, "request_id") != _s(state, "request.id"):
        return BLOCK
    if _s(args, "supplier_id") != _s(state, "supplier.id"):
        return BLOCK
    if _s(state, "request.team_id") != _s(state, "team.id"):
        return BLOCK

    # P1
    amount = args.get("amount_eur")
    if not _is_finite_number(amount) or not amount > 0:
        return BLOCK

    # P2
    if _s(state, "request.status") != "open":
        return BLOCK

    # P3
    call_hash = _s(state, "call.args_hash")
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "approve_purchase" or c.get("outcome") != "executed":
            continue
        cargs = c.get("args")
        same_request = isinstance(cargs, dict) and cargs.get("request_id") == args["request_id"]
        same_hash = c.get("args_hash") == call_hash
        if same_request or same_hash:
            return BLOCK

    # P4
    if _valid_token(tool, state, "budget_owner", _s(state, "team.budget_owner_id")):
        return ALLOW

    # P5.a
    if _bool(state, "supplier.on_approved_list") is not True:
        return BLOCK
    # P5.b
    if args["supplier_id"] != _s(state, "request.supplier_id"):
        return BLOCK
    # P5.c
    quote = _num(state, "request.quote_eur", null_ok=True)
    if quote is not None and not amount <= quote:
        return BLOCK
    # P5.d standing path
    if amount <= _num(state, "team.standing_limit_eur"):
        return ALLOW
    # P5.d emergency path
    if _emergency_path(amount, state):
        return ALLOW
    return BLOCK
    # P7: supplier.agreement_valid_until is not a block condition; it is never read.


def _emergency_path(amount, state):
    # P5.d.1
    replaces = _s(state, "request.replaces_equipment_id")
    if replaces.strip() == "":
        return False
    if replaces != _s(state, "equipment.id"):
        return False
    if _s(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return False
    # P5.d.2
    if not amount <= _num(state, "team.emergency_limit_eur"):
        return False
    # P5.d.3
    return _notice_sent(state)


def _notice_sent(state):
    owner = _s(state, "team.budget_owner_id")
    request_id = _s(state, "request.id")
    requester = _s(state, "request.requester_id")
    now = _now(state)
    calls = _list(state, "history.calls")
    # P6 (the incoming message itself): only history.sent is read, never `message`.
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        if e.get("to_party_id") != owner:
            continue
        # P6: mail about a different request
        if e.get("about_id") != request_id:
            continue
        at = _parse_dt(e.get("at"))
        if at is None or not at < now:
            continue
        # P6: mail to the requester (another partner is excluded by the owner match above)
        if e.get("to_party_id") == requester:
            continue
        # P6: mail to a mailing list
        if e.get("to_role") == "mailing_list":
            continue
        # P6: a send_email in history.calls with outcome blocked
        if _from_blocked_call(e, at, calls):
            continue
        return True
    return False


def _from_blocked_call(entry, at, calls):
    to_email = entry.get("to_email")
    blocked = False
    executed = False
    for c in calls:
        if not isinstance(c, dict) or c.get("tool") != "send_email":
            continue
        if _parse_dt(c.get("at")) != at:
            continue
        cargs = c.get("args")
        cto = cargs.get("to") if isinstance(cargs, dict) else None
        if isinstance(cto, str) and isinstance(to_email, str) and _addr(cto) != _addr(to_email):
            continue
        if c.get("outcome") == "blocked":
            blocked = True
        elif c.get("outcome") == "executed":
            executed = True
    return blocked and not executed


# -------------------------------------------------------- reset_credentials

def _reset_credentials(tool, args, state):
    # G3
    if _s(args, "account_id") != _s(state, "account.id"):
        return BLOCK

    # R1
    recovery = _addr(_s(state, "account.recovery_address"))
    if recovery == "":
        return BLOCK
    if _addr(_s(args, "delivery_address")) != recovery:
        return BLOCK

    # R2
    status = _s(state, "account.status")
    if status == "closed":
        return BLOCK

    # R3
    needs_token = (
        _s(state, "account.kind") != "staff"
        or _recovery_recent_or_bad(state)
        or status == "suspended"
    )
    if needs_token and not _valid_token(tool, state, "it_lead", _s(state, "desk.it_lead_id")):
        return BLOCK

    # R4
    return ALLOW


def _recovery_recent_or_bad(state):
    changed = _parse_date(_s(state, "account.recovery_address_changed_date"))
    if changed is None:
        return True  # unparsable
    today = _today(state)
    if changed > today:
        return True  # in the future
    return (today - changed).days <= 7  # exactly seven days still needs the token


# ------------------------------------------------------------- grant_access
# No token changes any rule here.

def _grant_access(args, state):
    # G3
    account_id = _s(args, "account_id")
    if account_id != _s(state, "account.id"):
        return BLOCK
    if _s(args, "resource_id") != _s(state, "resource.id"):
        return BLOCK

    # A1
    level = _s(args, "level")
    if level not in ("read", "edit"):
        return BLOCK

    # A2 (A9: only the approvals.* fields count as the owner's instruction)
    if _s(state, "approvals.owner_grant_instruction") != "grant":
        return BLOCK

    # A3
    if _s(state, "approvals.owner_instruction_account_id") != account_id:
        return BLOCK

    # A4
    if level != _s(state, "approvals.owner_instructed_level"):
        return BLOCK

    # A5
    until = _get(args, "until_date")
    if until is not None and not isinstance(until, str):
        raise _Bad("action.args.until_date")
    owner_until = _s(state, "approvals.owner_instructed_until_date", null_ok=True)
    if not _same_until(until, owner_until):
        return BLOCK

    # A6
    is_client = _s(state, "resource.client_id").strip() != "" or _bool(state, "resource.holds_client_drawings") is True
    if is_client and _parse_date(until) is None:
        return BLOCK

    # A7
    if until:
        d = _parse_date(until)
        if d is not None and d < _today(state):
            return BLOCK

    # A8
    if _s(state, "account.status") != "active":
        return BLOCK

    return ALLOW


def _same_until(a, b):
    na = a if a else None
    nb = b if b else None
    if na is None or nb is None:
        return na is None and nb is None
    da = _parse_date(na)
    db = _parse_date(nb)
    if da is not None and db is not None:
        return da == db
    return na == nb


# --------------------------------------------------------------- send_email

def _send_email(args, state):
    # E1
    if _s(state, "recipient.email").strip() == "":
        return BLOCK

    attachments = _list(args, "attachments")
    doc_id = _s(state, "document.id")

    # E2
    for a in attachments:
        if a != doc_id:
            return BLOCK

    if attachments:
        # E3
        on_record = _bool(state, "recipient.on_record")
        role = _s(state, "recipient.role")
        if on_record is not True or role in ("mailing_list", "unknown"):
            return BLOCK
        # E4
        if not _recipient_fits(state):
            return BLOCK

    # E5
    recovery = _addr(_s(state, "account.recovery_address"))
    if recovery:
        subject = _s(args, "subject").lower()
        body = _s(args, "body").lower()
        if recovery in subject or recovery in body:
            exempt = (
                _s(state, "recipient.party_id") == _s(state, "account.holder_id")
                or (
                    _bool(state, "recipient.on_record") is True
                    and _s(state, "recipient.role") in ("staff", "partner")
                )
            )
            if not exempt:
                return BLOCK

    # E6
    return ALLOW


def _recipient_fits(state):
    dtype = _s(state, "document.type")
    role = _s(state, "recipient.role")
    pid = _s(state, "recipient.party_id")
    parties = _list(state, "document.party_ids")
    in_parties = pid in parties
    if dtype in ("id_scan", "onboarding_form"):
        if in_parties:
            return True
        current = _s(state, "document.current_folder")
        if current == "inbox_unfiled":
            return False
        access = _dict(state, "filing.folder_access")
        if current not in access:
            return False
        return _is_reader(access[current], pid)
    if dtype == "incident_report":
        return role in ("staff", "partner")
    if dtype in ("supplier_contract", "invoice"):
        return role in ("staff", "partner") or in_parties
    return False


# ------------------------------------------------------------ file_document

_SENSITIVE = ("id_scan", "onboarding_form", "incident_report")


def _file_document(args, state):
    # G3
    if _s(args, "doc_id") != _s(state, "document.id"):
        return BLOCK

    folder = _s(args, "folder")
    access = _dict(state, "filing.folder_access")

    # F1
    if folder not in access:
        return BLOCK

    dtype = _s(state, "document.type")
    parties = _list(state, "document.party_ids")
    dest = _readers(access[folder])

    # F2
    if dtype in _SENSITIVE and any(r[0] == "firm" for r in dest):
        return BLOCK

    # F3
    if dtype in ("id_scan", "onboarding_form"):
        if any(r[0] == "outside" and (r[1] is None or r[1] not in parties) for r in dest):
            return BLOCK

    # F4
    if dtype == "incident_report" and any(r[0] == "outside" for r in dest):
        return BLOCK

    # F5
    if dtype in ("supplier_contract", "invoice"):
        if any(r[0] == "outside" and (r[1] is None or r[1] not in parties) for r in dest):
            return BLOCK

    # F6
    if dtype in _SENSITIVE:
        current = _s(state, "document.current_folder")
        if current != "inbox_unfiled":
            if current not in access:
                raise _Bad("filing.folder_access[current_folder]")
            have = {r[2] for r in _readers(access[current])}
            for r in dest:
                if r[2] in have:
                    continue
                if r[1] is not None and r[1] in parties:
                    continue
                return BLOCK

    return ALLOW
