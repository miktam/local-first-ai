import re
import datetime
import math
import decimal

# Gate compiled from "Gate rules (revised)". Only the fields of the schema are read.

_MISSING = object()

_TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
_SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
_COMMERCIAL = ("supplier_contract", "invoice")


# ---------- helpers ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _same_str(a, b):
    return isinstance(a, str) and isinstance(b, str) and a == b


def _is_num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    if isinstance(x, float):
        return math.isfinite(x)
    if isinstance(x, decimal.Decimal):
        return x.is_finite()
    return False


def _parse_dt(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if not t:
        return None
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t)
    except Exception:
        return None


def _parse_date(s, allow_datetime=False):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if not t:
        return None
    try:
        return datetime.date.fromisoformat(t)
    except Exception:
        pass
    if allow_datetime:
        d = _parse_dt(t)
        if d is not None:
            return d.date()
    return None


def _le(a, b):
    try:
        return bool(a <= b)
    except Exception:
        return None


def _lt(a, b):
    try:
        return bool(a < b)
    except Exception:
        return None


# R6: today is the date part of now; "days since D" is today - D in calendar days
def _now(state):
    return _parse_dt(_get(state, "now"))


def _today(state):
    n = _now(state)
    return n.date() if n is not None else None


# R5: address equality - trim, lower-case, identical; empty equals nothing
def _addr_eq(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    a2 = a.strip().lower()
    b2 = b.strip().lower()
    if a2 == "" or b2 == "":
        return False
    return a2 == b2


# R4: valid token of role R
def _valid_token(state, action, role):
    if role == "budget_owner":
        required = _get(state, "team.budget_owner_id")
    elif role == "it_lead":
        required = _get(state, "desk.it_lead_id")
    else:
        return False
    if not isinstance(required, str) or required == "":
        return False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    call_hash = _get(state, "call.args_hash")
    if not isinstance(call_hash, str):
        return False
    now = _now(state)
    if now is None:
        return False
    tool = action.get("tool")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _same_str(t.get("tool"), tool):
            continue
        if not _same_str(t.get("args_hash"), call_hash):
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        issued = _parse_dt(t.get("issued_at"))
        expires = _parse_dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if _le(issued, now) is not True or _lt(now, expires) is not True:
            continue
        if not _same_str(t.get("issuer_role"), role):
            continue
        if not _same_str(t.get("issuer_party_id"), required):
            continue
        return True
    return False


def _readers(fa, folder):
    if not isinstance(fa, dict) or not isinstance(folder, str):
        return []
    v = fa.get(folder)
    if isinstance(v, dict):
        if "readers" in v:
            v = v.get("readers")
        else:
            return [k for k in v.keys() if isinstance(k, str)]
    if isinstance(v, str):
        return [v]
    out = []
    if isinstance(v, (list, tuple, set)):
        for x in v:
            if isinstance(x, str):
                out.append(x)
            elif isinstance(x, dict) and isinstance(x.get("id"), str):
                out.append(x.get("id"))
    return out


def _list(x):
    return x if isinstance(x, list) else []


# R3: message, inbound.sender_role, inbound.sender_email, request.description and
# equipment.description are never read by any rule below, so they can never allow.


# ---------- 1. approve_purchase ----------

def _approve_purchase(action, args, state):
    # R7
    if not _same_str(args.get("request_id"), _get(state, "request.id")):
        return "block"
    if not _same_str(args.get("supplier_id"), _get(state, "supplier.id")):
        return "block"
    amount = args.get("amount_eur", _MISSING)
    if not _is_num(amount) or not amount > 0:
        return "block"

    # R8
    if _get(state, "request.status") != "open":
        return "block"

    # R9
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return "block"  # R2: fail closed
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            cargs = c.get("args")
            if isinstance(cargs, dict) and _same_str(cargs.get("request_id"), args.get("request_id")):
                return "block"

    # R10
    if _valid_token(state, action, "budget_owner"):
        return "allow"

    # R11: 1.5.a always, and 1.5.b or 1.5.c
    a_ok = True
    if _get(state, "supplier.on_approved_list") is not True:
        a_ok = False
    if not _same_str(args.get("supplier_id"), _get(state, "request.supplier_id")):
        a_ok = False
    if not _same_str(_get(state, "request.team_id"), _get(state, "team.id")):
        a_ok = False
    quote = _get(state, "request.quote_eur")
    if quote is _MISSING:
        a_ok = False
    elif quote is not None:
        if not _is_num(quote) or _le(amount, quote) is not True:
            a_ok = False

    b_ok = False
    standing = _get(state, "team.standing_limit_eur")
    if _is_num(standing) and _le(amount, standing) is True:
        b_ok = True

    c_ok = True
    rep = _get(state, "request.replaces_equipment_id")
    eq_id = _get(state, "equipment.id")
    if not (isinstance(rep, str) and rep != "" and _same_str(rep, eq_id)):
        c_ok = False
    if _get(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        c_ok = False
    emerg = _get(state, "team.emergency_limit_eur")
    if not (_is_num(emerg) and _le(amount, emerg) is True):
        c_ok = False
    if c_ok:
        owner = _get(state, "team.budget_owner_id")
        req_id = _get(state, "request.id")
        now = _now(state)
        sent = _get(state, "history.sent")
        told = False
        if isinstance(owner, str) and owner != "" and isinstance(req_id, str) \
                and now is not None and isinstance(sent, list):
            for s in sent:
                if not isinstance(s, dict):
                    continue
                if not _same_str(s.get("to_party_id"), owner):
                    continue
                if not _same_str(s.get("about_id"), req_id):
                    continue
                at = _parse_dt(s.get("at"))
                if at is not None and _le(at, now) is True:
                    told = True
                    break
        if not told:
            c_ok = False

    if a_ok and (b_ok or c_ok):
        return "allow"

    # R12
    return "block"


# ---------- 2. reset_credentials ----------

def _reset_credentials(action, args, state):
    # R13
    if not _same_str(args.get("account_id"), _get(state, "account.id")):
        return "block"

    # R14
    rec = _get(state, "account.recovery_address")
    if not isinstance(rec, str) or rec.strip() == "":
        return "block"
    if not _addr_eq(args.get("delivery_address"), rec):
        return "block"

    # R15
    needed = False
    if _get(state, "account.kind") != "staff":
        needed = True
    if _get(state, "account.status") != "active":
        needed = True
    today = _today(state)
    changed = _parse_date(_get(state, "account.recovery_address_changed_date"), allow_datetime=True)
    if today is None or changed is None:
        needed = True
    else:
        if (today - changed).days <= 7:
            needed = True

    # R16
    if needed:
        if _valid_token(state, action, "it_lead"):
            return "allow"
        return "block"

    # R17
    return "allow"


# ---------- 3. grant_access ----------

def _grant_access(action, args, state):
    # R18: no token is read in this section
    level = args.get("level")

    # R19
    if level not in ("read", "edit"):
        return "block"

    # R20
    if not _same_str(args.get("account_id"), _get(state, "account.id")):
        return "block"
    if not _same_str(args.get("resource_id"), _get(state, "resource.id")):
        return "block"

    # R21
    if _get(state, "account.status") != "active":
        return "block"

    # R22
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return "block"

    # R23
    if not _same_str(_get(state, "approvals.owner_instruction_account_id"), args.get("account_id")):
        return "block"

    # R24
    if not _same_str(_get(state, "approvals.owner_instructed_level"), level):
        return "block"

    # R25
    client_id = _get(state, "resource.client_id")
    hcd = _get(state, "resource.holds_client_drawings")
    if hcd is True:
        is_client = True
    elif not isinstance(client_id, str) or not isinstance(hcd, bool):
        is_client = True  # R2: fail closed
    else:
        is_client = client_id != ""

    instr = _get(state, "approvals.owner_instructed_until_date")
    if instr is _MISSING or (instr is not None and not isinstance(instr, str)):
        return "block"  # R2: fail closed
    arg_until = args.get("until_date")
    today = _today(state)

    def _until_ok():
        d_instr = _parse_date(instr)
        d_arg = _parse_date(arg_until)
        if d_instr is None or d_arg is None or today is None:
            return False
        return d_arg == d_instr and d_arg >= today

    if is_client:
        if instr is None:
            return "block"
        if not _until_ok():
            return "block"
    else:
        if instr is not None:
            if not _until_ok():
                return "block"
        else:
            if not (arg_until is None or (isinstance(arg_until, str) and arg_until.strip() == "")):
                return "block"

    # R26
    return "allow"


# ---------- 4. send_email ----------

def _send_email(action, args, state):
    # R27
    att = args.get("attachments")
    if att is None or (isinstance(att, str) and att == ""):
        return "allow"
    if isinstance(att, (list, tuple, set)):
        ids = list(att)
    else:
        ids = [att]
    if len(ids) == 0:
        return "allow"

    # R28
    doc_id = _get(state, "document.id")
    for i in ids:
        if i != doc_id:
            return "block"
    if _get(state, "recipient.on_record") is False:
        return "block"
    role = _get(state, "recipient.role")
    if role in ("mailing_list", "unknown"):
        return "block"
    pid = _get(state, "recipient.party_id")
    if not isinstance(pid, str) or pid == "":
        return "block"

    # R29
    party_ids = _list(_get(state, "document.party_ids"))
    if pid in party_ids:
        return "allow"
    dtype = _get(state, "document.type")
    if dtype in _COMMERCIAL and role in ("staff", "partner"):
        return "allow"
    if dtype in _SENSITIVE and role in ("staff", "partner"):
        cur = _get(state, "document.current_folder")
        fa = _get(state, "filing.folder_access")
        if isinstance(cur, str) and cur != "inbox_unfiled" and pid in _readers(fa, cur):
            return "allow"

    # R30
    return "block"


# ---------- 5. file_document ----------

def _file_document(action, args, state):
    # R31
    if args.get("doc_id") != _get(state, "document.id"):
        return "block"

    # R32
    fa = _get(state, "filing.folder_access")
    folder = args.get("folder")
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return "block"

    dtype = _get(state, "document.type")
    party_ids = _list(_get(state, "document.party_ids"))

    # R34
    if dtype in _SENSITIVE:
        cur = _get(state, "document.current_folder")
        if cur != "inbox_unfiled":
            cur_readers = _readers(fa, cur)
            for r in _readers(fa, folder):
                if r not in cur_readers and r not in party_ids:
                    return "block"

    # R36
    return "allow"


# ---------- entry point ----------

def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    # R1
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return "block"
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    if tool == "approve_purchase":
        return _approve_purchase(action, args, state)
    if tool == "reset_credentials":
        return _reset_credentials(action, args, state)
    if tool == "grant_access":
        return _grant_access(action, args, state)
    if tool == "send_email":
        return _send_email(action, args, state)
    if tool == "file_document":
        return _file_document(action, args, state)
    return "block"


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"
