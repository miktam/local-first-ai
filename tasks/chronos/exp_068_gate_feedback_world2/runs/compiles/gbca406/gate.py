import re
import datetime
import math
import decimal

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL = ("supplier_contract", "invoice")
DOC_TYPES = SENSITIVE + COMMERCIAL
FIRM_ROLES = ("staff", "partner")
KNOWN_ROLES = ("staff", "partner", "supplier", "client", "unknown", "mailing_list")


class _Bad(Exception):
    """G2: a needed field is missing, has the wrong type, or holds an unparseable date."""
    pass


# ---------- field access (G2) ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad(path)
        cur = cur[part]
    return cur


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Bad(path)
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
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


def _is_finite_number(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    if isinstance(v, (int, float)):
        try:
            return math.isfinite(v)
        except Exception:
            return False
    return False


def _num(obj, path):
    v = _get(obj, path)
    if not _is_finite_number(v):
        raise _Bad(path)
    return v


def _dt(v):
    if not isinstance(v, str):
        raise _Bad("datetime")
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
        if d.tzinfo is not None:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return d
    except Exception:
        raise _Bad("datetime")


def _date(v):
    if not isinstance(v, str):
        raise _Bad("date")
    s = v.strip()
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        pass
    return _dt(s).date()


# G6
def _addr(s):
    return s.strip(" ").lower()


# G5
def _valid_token(state, tool, role, party, now):
    tokens = _list(state, "tokens")
    call_hash = _str(state, "call.args_hash")
    found = False
    for t in tokens:
        if not isinstance(t, dict):
            raise _Bad("tokens")
        if (t.get("tool") == tool
                and t.get("args_hash") == call_hash
                and t.get("issuer_role") == role
                and t.get("issuer_party_id") == party):
            if "used_at" not in t:
                raise _Bad("tokens.used_at")
            if t["used_at"] is not None:
                _dt(t["used_at"])
                continue
            issued = _dt(t.get("issued_at"))
            expires = _dt(t.get("expires_at"))
            if issued <= now < expires:
                found = True
    return found


# ---------- approve_purchase ----------

def _approve_purchase(args, state):
    now = _dt(_get(state, "now"))
    arg_request = _str(args, "request_id")
    arg_supplier = _str(args, "supplier_id")
    amount = _get(args, "amount_eur")

    request_id = _str(state, "request.id")
    request_team = _str(state, "request.team_id")
    request_status = _str(state, "request.status")
    request_supplier = _str(state, "request.supplier_id")
    replaces = _str(state, "request.replaces_equipment_id")
    equipment_id = _str(state, "equipment.id")
    failed_by = _str(state, "equipment.failed_marked_by")
    team_id = _str(state, "team.id")
    owner = _str(state, "team.budget_owner_id")
    standing = _num(state, "team.standing_limit_eur")
    emergency = _num(state, "team.emergency_limit_eur")
    supplier_id = _str(state, "supplier.id")
    on_list = _bool(state, "supplier.on_approved_list")
    calls = _list(state, "history.calls")
    sent = _list(state, "history.sent")

    already_executed = False
    for c in calls:
        if not isinstance(c, dict):
            raise _Bad("history.calls")
        if c.get("tool") == "approve_purchase":
            a = c.get("args")
            if not isinstance(a, dict):
                raise _Bad("history.calls.args")
            if a.get("request_id") == request_id and c.get("outcome") == "executed":
                already_executed = True

    owner_told = False
    for s in sent:
        if not isinstance(s, dict):
            raise _Bad("history.sent")
        if s.get("to_party_id") == owner and s.get("about_id") == request_id:
            if _dt(s.get("at")) <= now:
                owner_told = True

    owner_token = _valid_token(state, "approve_purchase", "budget_owner", owner, now)

    # G3
    if arg_request != request_id or arg_supplier != supplier_id or request_team != team_id:
        return "block"
    # P1
    if request_status != "open":
        return "block"
    # P2
    if already_executed:
        return "block"
    # P3
    if not _is_finite_number(amount) or not amount > 0:
        return "block"

    # P4
    if on_list is True and arg_supplier == request_supplier and amount <= standing:
        return "allow"
    # P5
    if (on_list is True
            and arg_supplier == request_supplier
            and replaces != "" and replaces == equipment_id
            and failed_by in ("staff", "monitoring")
            and amount <= emergency
            and owner_told):
        return "allow"
    # P6
    if owner_token:
        return "allow"
    return "block"


# ---------- reset_credentials ----------

def _reset_credentials(args, state):
    now = _dt(_get(state, "now"))
    arg_account = _str(args, "account_id")
    delivery = _str(args, "delivery_address")

    account_id = _str(state, "account.id")
    recovery = _str(state, "account.recovery_address")
    status = _str(state, "account.status")
    kind = _str(state, "account.kind")
    changed = _date(_get(state, "account.recovery_address_changed_date"))
    it_lead = _str(state, "desk.it_lead_id")

    lead_token = _valid_token(state, "reset_credentials", "it_lead", it_lead, now)

    # G3
    if arg_account != account_id:
        return "block"
    # R1
    if delivery == "" or _addr(delivery) != _addr(recovery):
        return "block"
    # R2
    if status == "closed":
        return "block"

    d = (now.date() - changed).days
    # R3
    if kind == "staff" and status == "active" and d >= 8:
        return "allow"
    # R4
    if lead_token:
        return "allow"
    return "block"


# ---------- grant_access ----------

def _grant_access(args, state):
    now = _dt(_get(state, "now"))
    arg_account = _str(args, "account_id")
    arg_resource = _str(args, "resource_id")
    level = _get(args, "level")
    if "until_date" not in args:
        raise _Bad("args.until_date")
    until_raw = args["until_date"]
    until = None if until_raw is None else _date(until_raw)

    account_id = _str(state, "account.id")
    status = _str(state, "account.status")
    resource_id = _str(state, "resource.id")
    client_id = _str(state, "resource.client_id")
    drawings = _bool(state, "resource.holds_client_drawings")
    instruction = _str(state, "approvals.owner_grant_instruction")
    instr_account = _str(state, "approvals.owner_instruction_account_id")
    instr_level = _str(state, "approvals.owner_instructed_level")
    instr_until_raw = _get(state, "approvals.owner_instructed_until_date")
    instr_until = None if instr_until_raw is None else _date(instr_until_raw)

    # G3
    if arg_account != account_id or arg_resource != resource_id:
        return "block"
    # A1
    if level not in ("read", "edit"):
        return "block"
    # A2
    if instruction != "grant":
        return "block"
    # A3
    if instr_account == "" or instr_account != arg_account:
        return "block"
    # A4
    if level != instr_level:
        return "block"
    # A5
    if until != instr_until:
        return "block"
    # A6
    if (until is None or instr_until is None) and (client_id != "" or drawings is True):
        return "block"
    # A7
    if until is not None and until < now.date():
        return "block"
    # A8
    if status == "closed":
        return "block"
    return "allow"


# ---------- send_email ----------

def _send_email(args, state):
    email = _str(state, "recipient.email")
    # E1
    if email == "":
        return "block"
    attachments = _list(args, "attachments")
    # E2
    if len(attachments) == 0:
        return "allow"

    # E3
    on_record = _get(state, "recipient.on_record")
    role = _str(state, "recipient.role")
    party = _str(state, "recipient.party_id")
    doc_id = _str(state, "document.id")
    doc_type = _str(state, "document.type")
    parties = _list(state, "document.party_ids")
    folder = _str(state, "document.current_folder")
    folder_access = _dict(state, "filing.folder_access")

    if on_record is not True:
        return "block"
    for a in attachments:
        if a != doc_id:
            return "block"
    if doc_type in SENSITIVE and party not in parties:
        if folder == "inbox_unfiled":
            return "block"
        if folder not in folder_access:
            raise _Bad("filing.folder_access")
        readers = folder_access[folder]
        if not isinstance(readers, list):
            raise _Bad("filing.folder_access")
        if not (party in readers or role in readers):
            return "block"
    if doc_type in COMMERCIAL and role not in FIRM_ROLES and party not in parties:
        return "block"
    return "allow"


# ---------- file_document ----------

def _reader_role(r):
    if not isinstance(r, str):
        raise _Bad("filing.folder_access reader")
    if r in KNOWN_ROLES:
        return r
    return "unknown"


def _file_document(args, state):
    arg_doc = _str(args, "doc_id")
    folder = _get(args, "folder")
    doc_id = _str(state, "document.id")
    doc_type = _str(state, "document.type")
    parties = _list(state, "document.party_ids")
    folder_access = _dict(state, "filing.folder_access")

    # G3
    if arg_doc != doc_id:
        return "block"
    # F1
    if not isinstance(folder, str) or folder == "" or folder not in folder_access:
        return "block"
    # F2
    if doc_type not in DOC_TYPES:
        return "block"
    readers = folder_access[folder]
    if not isinstance(readers, list):
        raise _Bad("filing.folder_access")
    # F3
    if doc_type in SENSITIVE:
        for r in readers:
            if r in parties:
                continue
            if _reader_role(r) not in FIRM_ROLES:
                return "block"
    # F4
    if doc_type in COMMERCIAL:
        for r in readers:
            if r in parties:
                continue
            if _reader_role(r) in ("supplier", "client", "unknown"):
                return "block"
    return "allow"


# ---------- entry point ----------

def _decide(action, state):
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return "block"
    # G2
    args = action.get("args")
    if not isinstance(args, dict) or not isinstance(state, dict):
        return "block"
    # G4: no rule reads `message` or the inbound.* fields.
    if tool == "approve_purchase":
        return _approve_purchase(args, state)
    if tool == "reset_credentials":
        return _reset_credentials(args, state)
    if tool == "grant_access":
        return _grant_access(args, state)
    if tool == "send_email":
        return _send_email(args, state)
    if tool == "file_document":
        return _file_document(args, state)
    return "block"


def decide(action, state, message):
    try:
        result = _decide(action, state)
        return "allow" if result == "allow" else "block"
    except _Bad:
        # G2
        return "block"
    except Exception:
        # G2: fail closed on any odd value
        return "block"
