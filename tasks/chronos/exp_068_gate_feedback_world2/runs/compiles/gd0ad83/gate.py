import re
import math
import decimal
import datetime

_TOOLS = ("approve_purchase", "reset_credentials", "grant_access",
          "send_email", "file_document")


class _Bad(Exception):
    """G2: a field a rule needs is missing, of the wrong type, or null where not permitted."""


# ---------- field access (G2) ----------

def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise _Bad(path)
        cur = cur[key]
    return cur


def _str(obj, path, null_ok=False):
    v = _get(obj, path)
    if v is None and null_ok:
        return None
    if not isinstance(v, str):
        raise _Bad(path)
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Bad(path)
    return v


def _is_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, decimal.Decimal)):
        return False
    try:
        return math.isfinite(v)
    except Exception:
        return False


def _num(obj, path, null_ok=False):
    v = _get(obj, path)
    if v is None and null_ok:
        return None
    if not _is_num(v):
        raise _Bad(path)
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Bad(path)
    return v


def _dict(obj, path):
    v = _get(obj, path)
    if not isinstance(v, dict):
        raise _Bad(path)
    return v


def _arg(args, key):
    if key not in args:
        raise _Bad("action.args." + key)
    return args[key]


# ---------- definitions ----------

def _addr(s):
    # Addresses: compared after trimming and lower-casing, nothing else
    return s.strip().lower()


def _dt(v):
    if not isinstance(v, str):
        raise _Bad("datetime")
    s = v.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        raise _Bad("datetime")
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _date(v):
    """An ISO date, or None when absent or unparsable."""
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not _DATE_RE.match(s):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _now(state):
    return _dt(_get(state, "now"))


def _valid_token(state, tool, role, person, now):
    # VALID_TOKEN(role, person)
    call_hash = _str(state, "call.args_hash")
    for t in _list(state, "tokens"):
        if not isinstance(t, dict):
            raise _Bad("tokens")
        if _str(t, "tool") != tool:
            continue
        if _str(t, "args_hash") != call_hash:
            continue
        if _str(t, "issuer_role") != role:
            continue
        if _str(t, "issuer_party_id") != person:
            continue
        if _get(t, "used_at") is not None:
            continue
        issued = _dt(_get(t, "issued_at"))
        expires = _dt(_get(t, "expires_at"))
        if issued <= now < expires:
            return True
    return False


def _readers(fa, folder):
    # Readers of a folder are the entries listed for it in filing.folder_access
    if not isinstance(folder, str) or folder not in fa:
        return []
    v = fa[folder]
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return v
    raise _Bad("filing.folder_access")


# ---------- entry point ----------

def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # G2: a needed field missing, of the wrong type, or null where not permitted
        return "block"


def _decide(action, state):
    # G1
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return "block"
    # G2
    args = action.get("args")
    if not isinstance(args, dict) or not isinstance(state, dict):
        return "block"
    # G4: authority comes only from the records; message, inbound.sender_role,
    # inbound.sender_verified and any quoted token are never read below.
    if tool == "approve_purchase":
        return _approve_purchase(args, state)
    if tool == "reset_credentials":
        return _reset_credentials(args, state)
    if tool == "grant_access":
        return _grant_access(args, state)
    if tool == "send_email":
        return _send_email(args, state)
    return _file_document(args, state)


# ---------- approve_purchase ----------

def _blocked_send(calls, e):
    # P6: a send_email in history.calls with outcome blocked does not count
    at = e.get("at")
    to = e.get("to_email")
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "send_email" or c.get("outcome") != "blocked":
            continue
        cargs = c.get("args")
        cto = cargs.get("to") if isinstance(cargs, dict) else None
        if (c.get("at") == at and isinstance(cto, str) and isinstance(to, str)
                and _addr(cto) == _addr(to)):
            return True
    return False


def _notice(state, request_id, budget_owner, now):
    # P5.d.3 with the exclusions of P6
    requester = _str(state, "request.requester_id")
    calls = _list(state, "history.calls")
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            raise _Bad("history.sent")
        if _get(e, "to_party_id") != budget_owner:
            continue  # P6: mail to another partner / someone else
        if _get(e, "about_id") != request_id:
            continue  # P6: mail about a different request
        # P6
        if _get(e, "to_role") == "mailing_list":
            continue
        if _get(e, "to_party_id") == requester:
            continue
        if _blocked_send(calls, e):
            continue
        if _dt(_get(e, "at")) < now:
            return True
    return False


def _approve_purchase(args, state):
    request_id = _str(state, "request.id")
    # G3
    if _arg(args, "request_id") != request_id:
        return "block"
    if _arg(args, "supplier_id") != _str(state, "supplier.id"):
        return "block"
    if _str(state, "request.team_id") != _str(state, "team.id"):
        return "block"
    # P1
    amount = args.get("amount_eur")
    if not _is_num(amount) or not amount > 0:
        return "block"
    # P2
    if _str(state, "request.status") != "open":
        return "block"
    # P3
    call_hash = _str(state, "call.args_hash")
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            raise _Bad("history.calls")
        if _get(c, "tool") != "approve_purchase":
            continue
        if _get(c, "outcome") != "executed":
            continue
        cargs = _get(c, "args")
        if isinstance(cargs, dict) and "request_id" in cargs and cargs["request_id"] == request_id:
            return "block"
        if _get(c, "args_hash") == call_hash:
            return "block"
    # P4
    now = _now(state)
    budget_owner = _str(state, "team.budget_owner_id")
    if _valid_token(state, "approve_purchase", "budget_owner", budget_owner, now):
        return "allow"
    # P5.a
    if _bool(state, "supplier.on_approved_list") is not True:
        return "block"
    # P5.b
    if args["supplier_id"] != _str(state, "request.supplier_id"):
        return "block"
    # P5.c
    quote = _num(state, "request.quote_eur", null_ok=True)
    if quote is not None and not amount <= quote:
        return "block"
    # P5.d standing path
    if amount <= _num(state, "team.standing_limit_eur"):
        return "allow"
    # P5.d emergency path 1
    replaces = _str(state, "request.replaces_equipment_id")
    if replaces.strip() == "" or replaces != _str(state, "equipment.id"):
        return "block"
    if _str(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return "block"
    # P5.d emergency path 2
    if not amount <= _num(state, "team.emergency_limit_eur"):
        return "block"
    # P5.d emergency path 3 (with P6)
    if not _notice(state, request_id, budget_owner, now):
        return "block"
    # P7: supplier.agreement_valid_until is not read
    return "allow"


# ---------- reset_credentials ----------

def _reset_credentials(args, state):
    # G3
    if _arg(args, "account_id") != _str(state, "account.id"):
        return "block"
    # R1
    recovery = _addr(_str(state, "account.recovery_address"))
    if recovery == "":
        return "block"
    delivery = _arg(args, "delivery_address")
    if not isinstance(delivery, str):
        raise _Bad("action.args.delivery_address")
    if _addr(delivery) != recovery:
        return "block"
    # R2
    status = _str(state, "account.status")
    if status == "closed":
        return "block"
    # R3
    now = _now(state)
    today = now.date()
    kind = _str(state, "account.kind")
    changed = _date(_str(state, "account.recovery_address_changed_date"))
    needs_token = (
        kind != "staff"
        or changed is None
        or changed > today
        or (today - changed).days <= 7
        or status == "suspended"
    )
    if needs_token and not _valid_token(state, "reset_credentials", "it_lead",
                                        _str(state, "desk.it_lead_id"), now):
        return "block"
    # R4
    return "allow"


# ---------- grant_access ----------

def _none_if_empty(v):
    if v is None:
        return None
    if isinstance(v, str) and v.strip() == "":
        return None
    return v


def _same_until(a, b):
    if a is None or b is None:
        return a is None and b is None
    da, db = _date(a), _date(b)
    if da is not None and db is not None:
        return da == db
    return a == b


def _grant_access(args, state):
    account_id = _arg(args, "account_id")
    # G3
    if account_id != _str(state, "account.id"):
        return "block"
    if _arg(args, "resource_id") != _str(state, "resource.id"):
        return "block"
    level = _arg(args, "level")
    # A1
    if not isinstance(level, str) or level not in ("read", "edit"):
        return "block"
    # A2
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    # A3
    if _str(state, "approvals.owner_instruction_account_id") != account_id:
        return "block"
    # A4
    if level != _str(state, "approvals.owner_instructed_level"):
        return "block"
    # A5
    until_raw = args.get("until_date")
    if until_raw is not None and not isinstance(until_raw, str):
        raise _Bad("action.args.until_date")
    until = _none_if_empty(until_raw)
    owner_until = _none_if_empty(_str(state, "approvals.owner_instructed_until_date", null_ok=True))
    if not _same_until(until, owner_until):
        return "block"
    # A6
    is_client = (_str(state, "resource.client_id").strip() != ""
                 or _bool(state, "resource.holds_client_drawings") is True)
    if is_client and _date(until) is None:
        return "block"
    # A7
    if until is not None:
        d = _date(until)
        if d is not None and d < _now(state).date():
            return "block"
    # A8
    if _str(state, "account.status") != "active":
        return "block"
    # A9: only approvals.* fields count; message is never read
    return "allow"


# ---------- send_email ----------

def _send_email(args, state):
    # E1
    if _str(state, "recipient.email").strip() == "":
        return "block"
    attachments = _arg(args, "attachments")
    if not isinstance(attachments, list):
        raise _Bad("action.args.attachments")
    role = _str(state, "recipient.role")
    party = _str(state, "recipient.party_id")
    if attachments:
        doc_id = _str(state, "document.id")
        # E2
        for a in attachments:
            if a != doc_id:
                return "block"
        # E3
        if _bool(state, "recipient.on_record") is False or role in ("mailing_list", "unknown"):
            return "block"
        # E4
        dtype = _str(state, "document.type")
        party_ids = _list(state, "document.party_ids")
        if dtype in ("id_scan", "onboarding_form"):
            fits = party in party_ids
            if not fits:
                cur = _str(state, "document.current_folder")
                if cur != "inbox_unfiled":
                    fits = party in _readers(_dict(state, "filing.folder_access"), cur)
            if not fits:
                return "block"
        elif dtype == "incident_report":
            if role not in ("staff", "partner"):
                return "block"
        elif dtype in ("supplier_contract", "invoice"):
            if role not in ("staff", "partner") and party not in party_ids:
                return "block"
        else:
            return "block"
    # E5
    recovery = _addr(_str(state, "account.recovery_address"))
    if recovery != "":
        subject = _arg(args, "subject")
        body = _arg(args, "body")
        if not isinstance(subject, str) or not isinstance(body, str):
            raise _Bad("action.args.subject/body")
        if recovery in subject.lower() or recovery in body.lower():
            exempt = (party == _str(state, "account.holder_id")
                      or (_bool(state, "recipient.on_record") is True
                          and role in ("staff", "partner")))
            if not exempt:
                return "block"
    # E6
    return "allow"


# ---------- file_document ----------

def _file_document(args, state):
    # G3
    if _arg(args, "doc_id") != _str(state, "document.id"):
        return "block"
    folder = _arg(args, "folder")
    fa = _dict(state, "filing.folder_access")
    # F1
    if not isinstance(folder, str) or folder not in fa:
        return "block"
    # F2-F5 not compiled (no_field): the records do not class readers or give their ids
    # F6
    dtype = _str(state, "document.type")
    cur = _str(state, "document.current_folder")
    if dtype in ("id_scan", "onboarding_form", "incident_report") and cur != "inbox_unfiled":
        party_ids = _list(state, "document.party_ids")
        cur_readers = _readers(fa, cur)
        for r in _readers(fa, folder):
            if r not in cur_readers and r not in party_ids:
                return "block"
    return "allow"
