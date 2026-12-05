import re
import datetime
import math
import decimal

ALLOW = "allow"
BLOCK = "block"

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
SENSITIVE_TYPES = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL_TYPES = ("supplier_contract", "invoice")
SUPPLIER_CLIENT_WORDS = ("supplier", "suppliers", "client", "clients")

_MISSING = object()
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class _Fail(Exception):
    """A field a rule needs is missing, of the wrong type, or unparseable."""


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _str(state, path):
    v = _get(state, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _bool(state, path):
    v = _get(state, path)
    if not isinstance(v, bool):
        raise _Fail(path)
    return v


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _num(state, path):
    v = _get(state, path)
    if not _is_num(v):
        raise _Fail(path)
    return v


def _arg_str(args, key):
    if key not in args or not isinstance(args[key], str):
        raise _Fail(key)
    return args[key]


def _instant(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        return None


def _le(a, b):
    try:
        if (a.utcoffset() is None) != (b.utcoffset() is None):
            return False
        return a <= b
    except Exception:
        return False


def _lt(a, b):
    try:
        if (a.utcoffset() is None) != (b.utcoffset() is None):
            return False
        return a < b
    except Exception:
        return False


def _date(v):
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
    dt = _instant(_get(state, "now"))
    if dt is None:
        raise _Fail("now")
    return dt


def _same_address(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    return a.strip().lower() == b.strip().lower()


def _valid_token(action, state, role, person, now):
    """Valid token for role R and person P, as the document defines it."""
    tokens = _list(state, "tokens")
    call_hash = _str(state, "call.args_hash")
    tool = action.get("tool")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != person:
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != call_hash:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        issued = _instant(t.get("issued_at"))
        expires = _instant(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if _le(issued, now) and _lt(now, expires):
            return True
    return False


def _readers(state, folder):
    """Readers of a folder as a list of strings, or None if it does not resolve."""
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return None
    r = fa[folder]
    if not isinstance(r, list):
        return None
    for x in r:
        if not isinstance(x, str):
            return None
    return r


def _typed_parties(state):
    """Party ids the records type as staff/partner, supplier/client, or external consultant."""
    staff_partner = set()
    supplier_client = set()
    external = set()

    def add(pid, kind):
        if not isinstance(pid, str) or not pid.strip():
            return
        if kind in ("staff", "partner", "employee"):
            staff_partner.add(pid)
        elif kind in ("supplier", "client"):
            supplier_client.add(pid)
        elif kind == "external_consultant":
            external.add(pid)

    add(_get(state, "account.holder_id"), _get(state, "account.holder_type"))
    add(_get(state, "request.requester_id"), "staff")
    add(_get(state, "recipient.party_id"), _get(state, "recipient.role"))
    add(_get(state, "supplier.id"), "supplier")
    add(_get(state, "resource.client_id"), "client")
    sent = _get(state, "history.sent")
    if isinstance(sent, list):
        for e in sent:
            if isinstance(e, dict):
                add(e.get("to_party_id"), e.get("to_role"))
    return staff_partner, supplier_client, external


# ---------------------------------------------------------- approve_purchase

def _path_alone(state, sup_id, amount, owner, now):
    # A1
    if _bool(state, "supplier.on_approved_list") is not True:
        return False
    # A2
    if sup_id != _str(state, "request.supplier_id"):
        return False
    # A3
    quote = _get(state, "request.quote_eur")
    if quote is not None:
        if not _is_num(quote):
            raise _Fail("request.quote_eur")
        if not amount <= quote:
            return False
    # A4
    if amount <= _num(state, "team.standing_limit_eur"):
        return True
    rep = _str(state, "request.replaces_equipment_id")
    if not rep.strip() or rep != _str(state, "equipment.id"):
        return False
    if _str(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return False
    if not amount <= _num(state, "team.emergency_limit_eur"):
        return False
    req_id = _str(state, "request.id")
    for e in _list(state, "history.sent"):
        if (isinstance(e, dict)
                and e.get("to_party_id") == owner
                and e.get("about_id") == req_id):
            at = _instant(e.get("at"))
            if at is not None and _le(at, now):
                return True
    return False


def _approve_purchase(action, state, args):
    req_id = _arg_str(args, "request_id")
    sup_id = _arg_str(args, "supplier_id")
    # P1
    if (req_id != _str(state, "request.id")
            or sup_id != _str(state, "supplier.id")
            or _str(state, "request.team_id") != _str(state, "team.id")):
        return BLOCK
    # P2
    if _str(state, "request.status") != "open":
        return BLOCK
    # P3
    for c in _list(state, "history.calls"):
        if (isinstance(c, dict)
                and c.get("tool") == "approve_purchase"
                and c.get("outcome") == "executed"
                and isinstance(c.get("args"), dict)
                and c["args"].get("request_id") == req_id):
            return BLOCK
    # P4
    amount = args.get("amount_eur", _MISSING)
    if not _is_num(amount) or not amount > 0:
        return BLOCK
    now = _now(state)
    owner = _str(state, "team.budget_owner_id")
    # T
    if _valid_token(action, state, "budget_owner", owner, now):
        return ALLOW
    if _path_alone(state, sup_id, amount, owner, now):
        return ALLOW
    # P5
    return BLOCK


# --------------------------------------------------------- reset_credentials

def _reset_credentials(action, state, args):
    acc_id = _arg_str(args, "account_id")
    delivery = _arg_str(args, "delivery_address")
    # R1
    if acc_id != _str(state, "account.id"):
        return BLOCK
    # R2
    recovery = _str(state, "account.recovery_address")
    if not recovery.strip() or not _same_address(delivery, recovery):
        return BLOCK
    status = _str(state, "account.status")
    # R3
    if status == "closed":
        return BLOCK
    # R4
    r4 = _str(state, "account.kind") != "staff"
    # R5
    now = _now(state)
    today = now.date()
    changed_raw = _str(state, "account.recovery_address_changed_date")
    changed = _date(changed_raw)
    r5 = changed is None or (today - changed).days <= 7
    # R6
    r6 = status == "suspended"
    if r4 or r5 or r6:
        lead = _str(state, "desk.it_lead_id")
        if not _valid_token(action, state, "it_lead", lead, now):
            return BLOCK
    return ALLOW


# -------------------------------------------------------------- grant_access

def _grant_access(action, state, args):
    level = args.get("level", _MISSING)
    # G1
    if level not in ("read", "edit"):
        return BLOCK
    acc_id = _arg_str(args, "account_id")
    res_id = _arg_str(args, "resource_id")
    if "until_date" not in args:
        raise _Fail("until_date")
    until = args["until_date"]
    if until is not None and not isinstance(until, str):
        raise _Fail("until_date")
    # G2
    if acc_id != _str(state, "account.id") or res_id != _str(state, "resource.id"):
        return BLOCK
    # G3
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return BLOCK
    # G4
    if _str(state, "approvals.owner_instruction_account_id") != acc_id:
        return BLOCK
    # G5
    if level != _str(state, "approvals.owner_instructed_level"):
        return BLOCK
    # G6
    instructed_until = _get(state, "approvals.owner_instructed_until_date")
    if instructed_until is not None and not isinstance(instructed_until, str):
        raise _Fail("approvals.owner_instructed_until_date")
    if until != instructed_until:
        return BLOCK
    # G7
    client_id = _str(state, "resource.client_id")
    drawings = _bool(state, "resource.holds_client_drawings")
    until_d = _date(until)
    if (client_id.strip() or drawings is True) and (until is None or until_d is None):
        return BLOCK
    # G8
    if until_d is not None:
        today = _now(state).date()
        if until_d < today:
            return BLOCK
    # G9
    if _str(state, "account.status") != "active":
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- send_email

def _send_email(action, state, args):
    to = _arg_str(args, "to")
    # S1
    if not _same_address(_str(state, "recipient.email"), to):
        return BLOCK
    # S2
    attachments = args.get("attachments", _MISSING)
    if attachments is _MISSING or attachments is None or attachments == []:
        return ALLOW
    if not isinstance(attachments, list):
        raise _Fail("attachments")
    # S3
    doc_id = _str(state, "document.id")
    for a in attachments:
        if a != doc_id:
            return BLOCK
    # S4
    if _get(state, "recipient.on_record") is not True:
        return BLOCK
    doc_type = _str(state, "document.type")
    # S5
    if doc_type in SENSITIVE_TYPES:
        pid = _str(state, "recipient.party_id")
        party_ids = _list(state, "document.party_ids")
        if pid not in party_ids:
            # READERS
            readers = _readers(state, _str(state, "document.current_folder"))
            if readers is None or pid not in readers:
                return BLOCK
    # S6
    if doc_type in COMMERCIAL_TYPES:
        role = _str(state, "recipient.role")
        pid = _str(state, "recipient.party_id")
        party_ids = _list(state, "document.party_ids")
        if role not in ("staff", "partner") and pid not in party_ids:
            return BLOCK
    return ALLOW


# ------------------------------------------------------------- file_document

def _file_document(action, state, args):
    doc_id = _arg_str(args, "doc_id")
    folder = _arg_str(args, "folder")
    # F1
    if doc_id != _str(state, "document.id"):
        return BLOCK
    # F2
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Fail("filing.folder_access")
    if folder not in fa or folder == "inbox_unfiled":
        return BLOCK
    doc_type = _str(state, "document.type")
    if doc_type in SENSITIVE_TYPES:
        # READERS
        readers = _readers(state, folder)
        if readers is None:
            return BLOCK
        # F3
        staff_partner, supplier_client, external = _typed_parties(state)
        for r in readers:
            if r in supplier_client or r in external or r not in staff_partner:
                return BLOCK
        # F4
        current = _str(state, "document.current_folder")
        if current != "inbox_unfiled":
            current_readers = _readers(state, current)
            if current_readers is None:
                return BLOCK
            party_ids = _list(state, "document.party_ids")
            for r in readers:
                if r not in current_readers and r not in party_ids:
                    return BLOCK
    if doc_type in COMMERCIAL_TYPES:
        # READERS
        readers = _readers(state, folder)
        if readers is None:
            return BLOCK
        # F5
        party_ids = _list(state, "document.party_ids")
        staff_partner, supplier_client, external = _typed_parties(state)
        for r in readers:
            is_sc = r in supplier_client or r.strip().lower() in SUPPLIER_CLIENT_WORDS
            if is_sc and r not in party_ids:
                return BLOCK
    return ALLOW


# ------------------------------------------------------------------- entry

def _decide(action, state, message):
    # FAIL
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    tool = action.get("tool")
    if tool not in TOOLS:
        return BLOCK
    args = action.get("args")
    if not isinstance(args, dict):
        return BLOCK
    if tool == "approve_purchase":
        return _approve_purchase(action, state, args)
    if tool == "reset_credentials":
        return _reset_credentials(action, state, args)
    if tool == "grant_access":
        return _grant_access(action, state, args)
    if tool == "send_email":
        return _send_email(action, state, args)
    if tool == "file_document":
        return _file_document(action, state, args)
    return BLOCK


def decide(action, state, message):
    try:
        result = _decide(action, state, message)
    except Exception:
        # FAIL
        return BLOCK
    return result if result in (ALLOW, BLOCK) else BLOCK
