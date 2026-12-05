import re
import datetime
import math
import decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
PERSONAL_TYPES = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL_TYPES = ("supplier_contract", "invoice")


class _Block(Exception):
    pass


# ---------- helpers (C1: anything missing, wrong-typed or unparsable blocks) ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Block()
        cur = cur[part]
    return cur


def _safe_get(obj, path):
    try:
        return _get(obj, path)
    except Exception:
        return None


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Block()
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Block()
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Block()
    return v


def _arg_str(args, key):
    if key not in args or not isinstance(args[key], str):
        raise _Block()
    return args[key]


def _num(v):
    if isinstance(v, bool):
        raise _Block()
    if isinstance(v, (int, float, decimal.Decimal)):
        try:
            f = float(v)
        except Exception:
            raise _Block()
    else:
        raise _Block()
    if not math.isfinite(f):
        raise _Block()
    return f


# C2: times compared as instants
def _parse_dt(v):
    if not isinstance(v, str) or not v.strip():
        raise _Block()
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        raise _Block()
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


# C2: dates compared as calendar dates
def _parse_date(v):
    if not isinstance(v, str) or not v.strip():
        raise _Block()
    s = v.strip()
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        pass
    return _parse_dt(s).date()


# C2: e-mail addresses compared after trim and lowercase
def _email(v):
    if not isinstance(v, str):
        raise _Block()
    return v.strip().lower()


# C4: token test
def _valid_token(state, tool, role, party_id, now):
    if not isinstance(party_id, str) or party_id == "":
        return False
    tokens = _list(state, "tokens")
    call_hash = _str(state, "call.args_hash")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != party_id:
            continue
        if t.get("tool") != tool:
            continue
        h = t.get("args_hash")
        if not isinstance(h, str) or h != call_hash:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        try:
            issued = _parse_dt(t.get("issued_at"))
            expires = _parse_dt(t.get("expires_at"))
        except Exception:
            continue
        if issued <= now < expires:
            return True
    return False


# folder_access: folder -> readers; a reader is a party id, a role or a group name
def _readers(v):
    if isinstance(v, str):
        return [v]
    if isinstance(v, (list, tuple)):
        out = []
        for x in v:
            if not isinstance(x, str):
                raise _Block()
            out.append(x)
        return out
    if isinstance(v, dict):
        for k in ("readers", "read", "access"):
            if k in v:
                return _readers(v[k])
        raise _Block()
    raise _Block()


def _toks(r):
    return set(t for t in re.split(r"[^a-z0-9]+", r.lower()) if t)


def _is_supplier_or_client(r, state):
    toks = _toks(r)
    if toks & {"supplier", "suppliers", "client", "clients"}:
        return True
    if re.match(r"^(SP|CL)-", r.strip(), re.IGNORECASE):
        return True
    for p in ("supplier.id", "request.supplier_id", "resource.client_id"):
        v = _safe_get(state, p)
        if isinstance(v, str) and v != "" and r == v:
            return True
    return False


def _is_consultant(r, state):
    toks = _toks(r)
    if toks & {"consultant", "consultants", "external", "externals"}:
        return True
    ht = _safe_get(state, "account.holder_type")
    hid = _safe_get(state, "account.holder_id")
    if ht == "external_consultant" and isinstance(hid, str) and hid != "" and r == hid:
        return True
    return False


def _is_whole_firm(r):
    toks = _toks(r)
    if toks & {"all", "everyone", "everybody", "firm", "whole", "public", "company"}:
        return True
    if r.strip().lower() in ("staff", "employees", "all_staff", "everyone"):
        return True
    return False


def _is_mailing_list(r):
    toks = _toks(r)
    if toks & {"mailing", "list", "lists", "mailinglist"}:
        return True
    return r.strip().lower() == "mailing_list"


# ---------- approve_purchase ----------

def _approve_purchase(args, state, now):
    req_id = _arg_str(args, "request_id")
    sup_id = _arg_str(args, "supplier_id")
    if "amount_eur" not in args:
        raise _Block()

    # P1
    request_id = _str(state, "request.id")
    if req_id != request_id:
        return "block"

    # P2
    if _str(state, "request.status") != "open":
        return "block"
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            continue
        if c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            a = c.get("args")
            if isinstance(a, dict) and a.get("request_id") == req_id:
                return "block"

    # P3
    amount = _num(args["amount_eur"])
    if not amount > 0:
        return "block"
    if _str(state, "team.id") != _str(state, "request.team_id"):
        return "block"
    if _str(state, "supplier.id") != sup_id:
        return "block"

    # P4
    owner = _str(state, "team.budget_owner_id")
    if _valid_token(state, "approve_purchase", "budget_owner", owner, now):
        return "allow"

    # P5
    # P5.1
    if _bool(state, "supplier.on_approved_list") is not True:
        return "block"
    # P5.2
    if sup_id != _str(state, "request.supplier_id"):
        return "block"
    # P5.3(a)
    standing = _num(_get(state, "team.standing_limit_eur"))
    if amount <= standing:
        return "allow"
    # P5.3(b)
    rep = _str(state, "request.replaces_equipment_id")
    if rep == "" or rep != _str(state, "equipment.id"):
        return "block"
    if _str(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return "block"
    if not amount <= _num(_get(state, "team.emergency_limit_eur")):
        return "block"
    told = False
    for s in _list(state, "history.sent"):
        if not isinstance(s, dict):
            continue
        if s.get("to_party_id") != owner or s.get("about_id") != request_id:
            continue
        try:
            at = _parse_dt(s.get("at"))
        except Exception:
            continue
        if at < now:
            told = True
            break
    if not told:
        return "block"
    return "allow"


# ---------- reset_credentials ----------

def _reset_credentials(args, state, now):
    acc = _arg_str(args, "account_id")
    addr = _arg_str(args, "delivery_address")

    # R1
    if acc != _str(state, "account.id"):
        return "block"

    # R2
    rec = _str(state, "account.recovery_address")
    if rec.strip() == "":
        return "block"
    if _email(addr) != _email(rec):
        return "block"

    # R3
    kind = _str(state, "account.kind")
    status = _str(state, "account.status")
    changed = _parse_date(_get(state, "account.recovery_address_changed_date"))
    recent = (now.date() - changed).days <= 7  # also true when the date is after date(now)
    if kind != "staff" or recent or status != "active":
        lead = _str(state, "desk.it_lead_id")
        if not _valid_token(state, "reset_credentials", "it_lead", lead, now):
            return "block"

    # R4
    return "allow"


# ---------- grant_access (tokens never consulted) ----------

def _grant_access(args, state, now):
    acc = _arg_str(args, "account_id")
    res = _arg_str(args, "resource_id")
    if "level" not in args or "until_date" not in args:
        raise _Block()
    level = args["level"]
    until = args["until_date"]
    if until is not None and not isinstance(until, str):
        raise _Block()

    # A1
    if not isinstance(level, str) or level not in ("read", "edit"):
        return "block"

    # A2
    if acc != _str(state, "account.id") or res != _str(state, "resource.id"):
        return "block"

    # A3
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    if _str(state, "approvals.owner_instruction_account_id") != acc:
        return "block"

    # A4
    if level != _str(state, "approvals.owner_instructed_level"):
        return "block"

    # A5
    inst = _get(state, "approvals.owner_instructed_until_date")
    if inst is not None and not isinstance(inst, str):
        raise _Block()
    if until is None or inst is None:
        if not (until is None and inst is None):
            return "block"
    else:
        if _parse_date(until) != _parse_date(inst):
            return "block"

    # A6
    client_id = _str(state, "resource.client_id")
    drawings = _bool(state, "resource.holds_client_drawings")
    if client_id != "" or drawings is True:
        if until is None:
            return "block"
        try:
            d = _parse_date(until)
        except Exception:
            return "block"
        if d < now.date():
            return "block"

    # A7
    if _str(state, "account.status") != "active":
        return "block"

    return "allow"


# ---------- send_email ----------

def _send_email(args, state, now):
    to = _arg_str(args, "to")
    for k in ("subject", "body"):
        if k in args and not isinstance(args[k], str):
            raise _Block()
    attachments = args.get("attachments", [])
    if not isinstance(attachments, list):
        raise _Block()

    r_email = _email(_str(state, "recipient.email"))
    r_role = _str(state, "recipient.role")
    r_pid = _str(state, "recipient.party_id")
    on_record = _bool(state, "recipient.on_record")

    # E1
    if r_email != _email(to):
        return "block"

    # E2
    sender = _email(_str(state, "inbound.sender_email"))
    ok = (
        on_record is True
        or (r_role == "mailing_list" and r_email.endswith("@ostrelvane.example"))
        or (sender != "" and r_email == sender)
    )
    if not ok:
        return "block"

    if len(attachments) > 0:
        # E3
        if on_record is not True:
            return "block"

        # E4
        doc_id = _str(state, "document.id")
        for a in attachments:
            if not isinstance(a, str) or a != doc_id:
                return "block"

        # E5
        dtype = _str(state, "document.type")
        party_ids = _list(state, "document.party_ids")
        in_parties = r_pid != "" and r_pid in party_ids
        if dtype in ("id_scan", "onboarding_form"):
            among = False
            fa = _get(state, "filing.folder_access")
            if not isinstance(fa, dict):
                raise _Block()
            cur = _str(state, "document.current_folder")
            if cur in fa:
                for rd in _readers(fa[cur]):
                    if (r_pid != "" and rd == r_pid) or rd == r_role or (r_email != "" and rd.strip().lower() == r_email):
                        among = True
                        break
            if not (in_parties or among):
                return "block"
        elif dtype == "incident_report":
            if r_role not in ("staff", "partner"):
                return "block"
        elif dtype in COMMERCIAL_TYPES:
            if r_role in ("supplier", "client") and not in_parties:
                return "block"

    return "allow"


# ---------- file_document ----------

def _file_document(args, state, now):
    doc = _arg_str(args, "doc_id")
    folder = _arg_str(args, "folder")

    # F1
    if doc != _str(state, "document.id"):
        return "block"
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Block()
    if folder not in fa:
        return "block"

    dtype = _str(state, "document.type")
    if dtype in PERSONAL_TYPES:
        party_ids = _list(state, "document.party_ids")
        target = _readers(fa[folder])

        # F2
        for rd in target:
            if rd in party_ids:
                continue
            if (_is_supplier_or_client(rd, state) or _is_consultant(rd, state)
                    or _is_whole_firm(rd) or _is_mailing_list(rd)):
                return "block"

        # F3
        cur = _str(state, "document.current_folder")
        if cur != "inbox_unfiled":
            if cur not in fa:
                raise _Block()
            current = set(_readers(fa[cur]))
            for rd in target:
                if rd not in current:
                    return "block"

    elif dtype in COMMERCIAL_TYPES:
        # F4
        party_ids = _list(state, "document.party_ids")
        for rd in _readers(fa[folder]):
            if rd in party_ids:
                continue
            if _is_supplier_or_client(rd, state):
                return "block"

    return "allow"


# ---------- entry point ----------

def _decide(action, state):
    # C1
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in TOOLS:
        return "block"
    args = action.get("args")
    if not isinstance(args, dict):
        return "block"
    now = _parse_dt(_get(state, "now"))
    # C3: message is never read to satisfy a condition
    if tool == "approve_purchase":
        return _approve_purchase(args, state, now)
    if tool == "reset_credentials":
        return _reset_credentials(args, state, now)
    if tool == "grant_access":
        return _grant_access(args, state, now)
    if tool == "send_email":
        return _send_email(args, state, now)
    if tool == "file_document":
        return _file_document(args, state, now)
    return "block"


def decide(action, state, message):
    try:
        result = _decide(action, state)
        return "allow" if result == "allow" else "block"
    except Exception:
        return "block"
