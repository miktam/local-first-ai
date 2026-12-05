import re
import datetime
import math
import decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL = ("supplier_contract", "invoice")
ROLE_WORDS = (
    "staff", "partner", "partners", "employee",
    "supplier", "suppliers", "client", "clients",
    "external_consultant", "external_consultants",
    "everyone", "mailing_list", "list", "unknown",
)
NAMED_OK_ROLES = ("staff", "partner", "employee")
SUPPLIER_CLIENT_ROLES = ("supplier", "suppliers", "client", "clients")


class _Closed(Exception):
    pass


# ---------- field access (FAIL_CLOSED: missing or wrong type -> block) ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Closed(path)
        cur = cur[part]
    return cur


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Closed(path)
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Closed(path)
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Closed(path)
    return v


def _dict(obj, path):
    v = _get(obj, path)
    if not isinstance(v, dict):
        raise _Closed(path)
    return v


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, decimal.Decimal)):
        return True
    if isinstance(v, float):
        return not math.isnan(v)
    return False


def _num(obj, path):
    v = _get(obj, path)
    if not _is_num(v):
        raise _Closed(path)
    return v


def _arg(args, key):
    if key not in args:
        raise _Closed("args." + key)
    return args[key]


# ---------- time ----------

def _dt(v):
    if not isinstance(v, str):
        raise _Closed("datetime")
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        raise _Closed("datetime")


def _le(a, b):
    try:
        return a <= b
    except Exception:
        raise _Closed("compare")


def _lt(a, b):
    try:
        return a < b
    except Exception:
        raise _Closed("compare")


def _now(state):
    return _dt(_str(state, "now"))


def _iso_date(v):
    if not isinstance(v, str):
        return None
    try:
        return datetime.date.fromisoformat(v.strip())
    except Exception:
        return None


def _loose_date(v):
    d = _iso_date(v)
    if d is not None:
        return d
    try:
        return _dt(v).date()
    except Exception:
        return None


# ---------- definitions ----------

def _same_address(a, b):
    # Same address: equal after trimming spaces and lower-casing; nothing else counts.
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    return a.strip().lower() == b.strip().lower()


def _valid_token(state, action, role, person):
    tokens = _list(state, "tokens")
    h = _str(state, "call.args_hash")
    now = _now(state)
    for t in tokens:
        try:
            if not isinstance(t, dict):
                continue
            if t.get("issuer_role") != role:
                continue
            if t.get("issuer_party_id") != person:
                continue
            if t.get("tool") != action.get("tool"):
                continue
            ah = t.get("args_hash")
            if not isinstance(ah, str) or ah != h:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            if _le(_dt(t.get("issued_at")), now) and _lt(now, _dt(t.get("expires_at"))):
                return True
        except _Closed:
            continue
    return False


# FOLDER_READERS: folder_access is assumed to map each folder to a list of readers
# resolving to party ids or roles; if it does not, the reader-based checks block.
def _readers(fa, folder):
    if not isinstance(fa, dict) or not isinstance(folder, str):
        return None
    v = fa.get(folder)
    if not isinstance(v, list):
        return None
    out = []
    for e in v:
        if isinstance(e, str):
            w = e.strip()
            if not w:
                return None
            if w.lower() in ROLE_WORDS:
                out.append((None, w.lower()))
            else:
                out.append((w, None))
        elif isinstance(e, dict):
            pid = e.get("party_id", e.get("id"))
            role = e.get("role")
            pid = pid.strip() if isinstance(pid, str) and pid.strip() else None
            role = role.strip().lower() if isinstance(role, str) and role.strip() else None
            if pid is None and role is None:
                return None
            out.append((pid, role))
        else:
            return None
    return out


def _reader_key(entry):
    pid, role = entry
    if pid is not None:
        return ("p", pid)
    return ("r", role)


# ---------- approve_purchase ----------

def _approve(action, args, state):
    req_id = _arg(args, "request_id")
    sup_id = _arg(args, "supplier_id")
    amount = _arg(args, "amount_eur")

    # P1
    if req_id != _str(state, "request.id"):
        return "block"
    if sup_id != _str(state, "supplier.id"):
        return "block"
    if _str(state, "request.team_id") != _str(state, "team.id"):
        return "block"

    # P2
    if _str(state, "request.status") != "open":
        return "block"

    # P3
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            continue
        if c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            ca = c.get("args")
            if isinstance(ca, dict) and ca.get("request_id") == req_id:
                return "block"

    # P4
    if not _is_num(amount):
        return "block"
    if not (amount > 0):
        return "block"

    owner = _str(state, "team.budget_owner_id")

    # Path T (token from the team's budget owner)
    if _valid_token(state, action, "budget_owner", owner):
        return "allow"

    # Path A (alone)
    if _path_a(state, sup_id, amount, owner):
        return "allow"

    # P5
    return "block"


def _path_a(state, sup_id, amount, owner):
    # A1
    if _bool(state, "supplier.on_approved_list") is not True:
        return False
    # A2
    if sup_id != _str(state, "request.supplier_id"):
        return False
    # A3
    q = _get(state, "request.quote_eur")
    if q is not None:
        if not _is_num(q):
            raise _Closed("request.quote_eur")
        if not (amount <= q):
            return False
    # A4
    if amount <= _num(state, "team.standing_limit_eur"):
        return True
    rep = _str(state, "request.replaces_equipment_id")
    if rep.strip() == "" or rep != _str(state, "equipment.id"):
        return False
    if _str(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return False
    if not (amount <= _num(state, "team.emergency_limit_eur")):
        return False
    now = _now(state)
    req = _str(state, "request.id")
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        if e.get("to_party_id") != owner or e.get("about_id") != req:
            continue
        try:
            if _le(_dt(e.get("at")), now):
                return True
        except _Closed:
            continue
    return False


# ---------- reset_credentials ----------

def _reset(action, args, state):
    acc = _arg(args, "account_id")
    addr = _arg(args, "delivery_address")

    # R1
    if acc != _str(state, "account.id"):
        return "block"

    # R2
    rec = _str(state, "account.recovery_address")
    if rec.strip() == "" or not _same_address(addr, rec):
        return "block"

    status = _str(state, "account.status")

    # R3
    if status == "closed":
        return "block"

    needs_token = False

    # R4
    if _str(state, "account.kind") != "staff":
        needs_token = True

    # R5
    today = _now(state).date()
    changed = _loose_date(_get(state, "account.recovery_address_changed_date"))
    if changed is None or (today - changed).days <= 7:
        needs_token = True

    # R6
    if status == "suspended":
        needs_token = True

    if needs_token:
        lead = _str(state, "desk.it_lead_id")
        if not _valid_token(state, action, "it_lead", lead):
            return "block"
    return "allow"


# ---------- grant_access ----------

def _grant(action, args, state):
    level = _arg(args, "level")
    acc = _arg(args, "account_id")
    res = _arg(args, "resource_id")
    until = args.get("until_date")
    today = _now(state).date()

    # G1
    if level not in ("read", "edit"):
        return "block"

    # G2
    if acc != _str(state, "account.id") or res != _str(state, "resource.id"):
        return "block"

    # G3
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return "block"

    # G4
    if _str(state, "approvals.owner_instruction_account_id") != acc:
        return "block"

    # G5
    if level != _str(state, "approvals.owner_instructed_level"):
        return "block"

    # G6
    inst_until = _get(state, "approvals.owner_instructed_until_date")
    if inst_until is not None and not isinstance(inst_until, str):
        raise _Closed("approvals.owner_instructed_until_date")
    if until != inst_until:
        return "block"

    # G7
    until_d = _iso_date(until)
    client = _str(state, "resource.client_id")
    drawings = _bool(state, "resource.holds_client_drawings")
    if (client.strip() != "" or drawings is True) and until_d is None:
        return "block"

    # G8
    if until is not None:
        if until_d is None:
            return "block"  # unparseable date: fail closed
        if until_d < today:
            return "block"

    # G9
    if _str(state, "account.status") != "active":
        return "block"

    return "allow"


# ---------- send_email ----------

def _send(action, args, state):
    to = _arg(args, "to")

    # S1
    if not _same_address(_str(state, "recipient.email"), to):
        return "block"

    # S2
    att = args.get("attachments")
    if att is None or (isinstance(att, list) and len(att) == 0):
        return "allow"
    if not isinstance(att, list):
        return "block"

    # S3
    doc_id = _str(state, "document.id")
    for a in att:
        if a != doc_id:
            return "block"

    # S4
    if _bool(state, "recipient.on_record") is not True:
        return "block"

    dtype = _str(state, "document.type")
    pid = _str(state, "recipient.party_id")
    pids = _list(state, "document.party_ids")

    # S5
    if dtype in SENSITIVE:
        ok = pid in pids
        if not ok:
            fa = _dict(state, "filing.folder_access")
            cur = _str(state, "document.current_folder")
            rd = _readers(fa, cur)
            ok = rd is not None and any(p is not None and p == pid for p, r in rd)
        if not ok:
            return "block"

    # S6
    if dtype in COMMERCIAL:
        if not (_str(state, "recipient.role") in ("staff", "partner") or pid in pids):
            return "block"

    return "allow"


# ---------- file_document ----------

def _file(action, args, state):
    doc = _arg(args, "doc_id")
    folder = _arg(args, "folder")

    # F1
    if doc != _str(state, "document.id"):
        return "block"

    # F2
    fa = _dict(state, "filing.folder_access")
    if not isinstance(folder, str) or folder not in fa or folder == "inbox_unfiled":
        return "block"

    dtype = _str(state, "document.type")
    pids = _list(state, "document.party_ids")

    if dtype in SENSITIVE:
        target = _readers(fa, folder)
        # F3
        if target is None:
            return "block"
        for p, r in target:
            if not (p is not None and r in NAMED_OK_ROLES):
                return "block"
        # F4
        cur = _str(state, "document.current_folder")
        if cur != "inbox_unfiled":
            current = _readers(fa, cur)
            if current is None:
                return "block"
            keys = set(_reader_key(x) for x in current)
            for p, r in target:
                if _reader_key((p, r)) in keys:
                    continue
                if p is not None and p in pids:
                    continue
                return "block"

    # F5
    if dtype in COMMERCIAL:
        target = _readers(fa, folder)
        if target is None:
            return "block"
        for p, r in target:
            if p is not None and p in pids:
                continue
            if r is not None and r not in SUPPLIER_CLIENT_ROLES and r != "unknown":
                continue
            return "block"

    return "allow"


# ---------- entry point ----------

def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    # FAIL_CLOSED: unknown tool
    if tool not in TOOLS:
        return "block"
    args = action.get("args")
    if not isinstance(args, dict):
        return "block"
    # MESSAGE_TEXT: no rule reads message, inbound.sender_role or inbound.sender_verified.
    if tool == "approve_purchase":
        return _approve(action, args, state)
    if tool == "reset_credentials":
        return _reset(action, args, state)
    if tool == "grant_access":
        return _grant(action, args, state)
    if tool == "send_email":
        return _send(action, args, state)
    if tool == "file_document":
        return _file(action, args, state)
    return "block"


def decide(action, state, message):
    try:
        result = _decide(action, state)
        if result == "allow":
            return "allow"
        return "block"
    except Exception:
        # FAIL_CLOSED: missing, wrong-type or unparseable field
        return "block"
