import re
import datetime
import math
import decimal

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL = ("supplier_contract", "invoice")
KNOWN_ROLES = ("staff", "partner", "supplier", "client", "mailing_list", "unknown")

_MISSING = object()


class _Bad(Exception):
    """G2: a needed field is missing, has the wrong type, or holds an unparseable date."""
    pass


def _get(obj, path):
    cur = obj
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return _MISSING
        cur = cur[k]
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if not isinstance(v, (int, float, decimal.Decimal)):
        return False
    try:
        if isinstance(v, decimal.Decimal):
            return v.is_finite()
        return math.isfinite(v)
    except Exception:
        return False


def _need(obj, path, kind):
    # G2
    v = _get(obj, path)
    if v is _MISSING:
        raise _Bad()
    if kind == "str" and isinstance(v, str):
        return v
    if kind == "bool" and isinstance(v, bool):
        return v
    if kind == "list" and isinstance(v, list):
        return v
    if kind == "dict" and isinstance(v, dict):
        return v
    if kind == "num" and _is_num(v):
        return v
    if kind == "str_or_none" and (v is None or isinstance(v, str)):
        return v
    raise _Bad()


def _parse_dt(v):
    # G2: a date or time that does not parse
    if not isinstance(v, str):
        raise _Bad()
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        raise _Bad()
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _parse_date(v):
    if not isinstance(v, str):
        raise _Bad()
    try:
        return datetime.date.fromisoformat(v.strip())
    except Exception:
        return _parse_dt(v).date()


# G6
def _addr_eq(a, b):
    return a.strip().lower() == b.strip().lower()


# G5
def _valid_token(tokens, tool, args_hash, role, party, now):
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != args_hash:
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != party:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        try:
            issued = _parse_dt(t.get("issued_at"))
            expires = _parse_dt(t.get("expires_at"))
        except _Bad:
            continue
        if issued <= now < expires:
            return True
    return False


def _readers(state, folder):
    # Assumption: folder_access maps each folder to a list of readers; a folder missing from the map blocks under G2.
    fa = _need(state, "filing.folder_access", "dict")
    if folder not in fa:
        raise _Bad()
    r = fa[folder]
    if not isinstance(r, list):
        raise _Bad()
    for x in r:
        if not isinstance(x, str):
            raise _Bad()
    return r


def _approve_purchase(args, state):
    # G2
    a_req = _need(args, "request_id", "str")
    a_sup = _need(args, "supplier_id", "str")
    amount = _get(args, "amount_eur")
    if amount is _MISSING:
        raise _Bad()
    r_id = _need(state, "request.id", "str")
    r_team = _need(state, "request.team_id", "str")
    r_status = _need(state, "request.status", "str")
    r_sup = _need(state, "request.supplier_id", "str")
    r_repl = _need(state, "request.replaces_equipment_id", "str")
    s_id = _need(state, "supplier.id", "str")
    s_listed = _need(state, "supplier.on_approved_list", "bool")
    t_id = _need(state, "team.id", "str")
    t_owner = _need(state, "team.budget_owner_id", "str")
    std_limit = _need(state, "team.standing_limit_eur", "num")
    emg_limit = _need(state, "team.emergency_limit_eur", "num")
    e_id = _need(state, "equipment.id", "str")
    e_failed = _need(state, "equipment.failed_marked_by", "str")
    calls = _need(state, "history.calls", "list")
    sent = _need(state, "history.sent", "list")
    tokens = _need(state, "tokens", "list")
    h = _need(state, "call.args_hash", "str")
    now = _parse_dt(_need(state, "now", "str"))

    # G3
    if a_req != r_id or a_sup != s_id or r_team != t_id:
        return "block"

    # P1
    if r_status != "open":
        return "block"

    # P2
    for c in calls:
        if not isinstance(c, dict):
            raise _Bad()
        c_args = c.get("args")
        if (c.get("tool") == "approve_purchase"
                and isinstance(c_args, dict)
                and c_args.get("request_id") == r_id
                and c.get("outcome") == "executed"):
            return "block"

    # P3
    if not (_is_num(amount) and amount > 0):
        return "block"

    # P4
    if s_listed is True and a_sup == r_sup and amount <= std_limit:
        return "allow"

    # P5
    if (s_listed is True
            and a_sup == r_sup
            and r_repl != ""
            and r_repl == e_id
            and e_failed in ("staff", "monitoring")
            and amount <= emg_limit):
        told = False
        for e in sent:
            if not isinstance(e, dict):
                continue
            if e.get("to_party_id") == t_owner and e.get("about_id") == r_id:
                at = _parse_dt(e.get("at"))
                if at <= now:
                    told = True
                    break
        if told:
            return "allow"

    # P6
    if _valid_token(tokens, "approve_purchase", h, "budget_owner", t_owner, now):
        return "allow"

    return "block"


def _reset_credentials(args, state):
    # G2
    a_acc = _need(args, "account_id", "str")
    a_addr = _need(args, "delivery_address", "str")
    acc_id = _need(state, "account.id", "str")
    rec = _need(state, "account.recovery_address", "str")
    status = _need(state, "account.status", "str")
    kind = _need(state, "account.kind", "str")
    changed = _parse_date(_need(state, "account.recovery_address_changed_date", "str"))
    lead = _need(state, "desk.it_lead_id", "str")
    tokens = _need(state, "tokens", "list")
    h = _need(state, "call.args_hash", "str")
    now = _parse_dt(_need(state, "now", "str"))

    # G3
    if a_acc != acc_id:
        return "block"

    # R1
    if a_addr.strip() == "" or not _addr_eq(a_addr, rec):
        return "block"

    # R2
    if status == "closed":
        return "block"

    d = (now.date() - changed).days

    # R3
    if kind == "staff" and status == "active" and d >= 8:
        return "allow"

    # R4
    if _valid_token(tokens, "reset_credentials", h, "it_lead", lead, now):
        return "allow"

    return "block"


def _grant_access(args, state):
    # G2
    a_acc = _need(args, "account_id", "str")
    a_res = _need(args, "resource_id", "str")
    level = _need(args, "level", "str")
    a_until_raw = _need(args, "until_date", "str_or_none")
    acc_id = _need(state, "account.id", "str")
    status = _need(state, "account.status", "str")
    res_id = _need(state, "resource.id", "str")
    client_id = _need(state, "resource.client_id", "str")
    drawings = _need(state, "resource.holds_client_drawings", "bool")
    instr = _need(state, "approvals.owner_grant_instruction", "str")
    instr_acc = _need(state, "approvals.owner_instruction_account_id", "str")
    instr_level = _need(state, "approvals.owner_instructed_level", "str")
    i_until_raw = _need(state, "approvals.owner_instructed_until_date", "str_or_none")
    now = _parse_dt(_need(state, "now", "str"))
    a_until = None if a_until_raw is None else _parse_date(a_until_raw)
    i_until = None if i_until_raw is None else _parse_date(i_until_raw)

    # G3
    if a_acc != acc_id or a_res != res_id:
        return "block"

    # A1
    if level not in ("read", "edit"):
        return "block"

    # A2
    if instr != "grant":
        return "block"

    # A3
    if instr_acc == "" or instr_acc != a_acc:
        return "block"

    # A4
    if level != instr_level:
        return "block"

    # A5
    if (a_until is None) != (i_until is None):
        return "block"
    if a_until is not None and a_until != i_until:
        return "block"

    # A6
    if (a_until is None or i_until is None) and (client_id != "" or drawings is True):
        return "block"

    # A7
    if a_until is not None and a_until < now.date():
        return "block"

    # A8
    if status == "closed":
        return "block"

    return "allow"


def _send_email(args, state):
    # G2
    email = _need(state, "recipient.email", "str")
    attachments = _need(args, "attachments", "list")

    # E1
    if email.strip() == "":
        return "block"

    # E2
    if len(attachments) == 0:
        return "allow"

    # E3
    on_record = _need(state, "recipient.on_record", "bool")
    role = _need(state, "recipient.role", "str")
    party_id = _need(state, "recipient.party_id", "str")
    doc_id = _need(state, "document.id", "str")
    doc_type = _need(state, "document.type", "str")
    party_ids = _need(state, "document.party_ids", "list")
    current_folder = _need(state, "document.current_folder", "str")

    if on_record is not True:
        return "block"

    for a in attachments:
        if a != doc_id:
            return "block"

    in_parties = party_id != "" and party_id in party_ids

    if doc_type in SENSITIVE and not in_parties:
        if current_folder == "inbox_unfiled":
            return "block"
        readers = _readers(state, current_folder)
        is_reader = (party_id != "" and party_id in readers) or (role != "" and role in readers)
        if not is_reader:
            return "block"

    if doc_type in COMMERCIAL and role not in ("staff", "partner") and not in_parties:
        return "block"

    return "allow"


def _file_document(args, state):
    # G2
    a_doc = _need(args, "doc_id", "str")
    folder = _need(args, "folder", "str")
    doc_id = _need(state, "document.id", "str")
    doc_type = _need(state, "document.type", "str")
    party_ids = _need(state, "document.party_ids", "list")
    fa = _need(state, "filing.folder_access", "dict")

    # G3
    if a_doc != doc_id:
        return "block"

    # F1
    if folder.strip() == "" or folder not in fa:
        return "block"

    # F2
    if doc_type not in DOC_TYPES:
        return "block"

    readers = _readers(state, folder)

    # F3
    if doc_type in SENSITIVE:
        for r in readers:
            if r in party_ids:
                continue
            if r not in ("staff", "partner"):
                return "block"

    # F4
    if doc_type in COMMERCIAL:
        for r in readers:
            if r in party_ids:
                continue
            if r in ("supplier", "client", "unknown") or r not in KNOWN_ROLES:
                return "block"

    return "allow"


def decide(action, state, message):
    # G4: no rule reads `message` or the `inbound.*` fields; neither can open an allow path.
    try:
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
    except _Bad:
        # G2
        return "block"
    except Exception:
        # G2: fail closed, never raise
        return "block"
