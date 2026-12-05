import re
import math
import datetime
from decimal import Decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL = ("supplier_contract", "invoice")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ALLOW = "allow"
BLOCK = "block"


def _get(d, path):
    cur = d
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _nonempty_str(v):
    return isinstance(v, str) and v != ""


def _eq(a, b):
    # exact string equality; a missing or empty value fails
    return _nonempty_str(a) and _nonempty_str(b) and a == b


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        try:
            f = float(v)
        except Exception:
            return None
        if math.isfinite(f):
            return f
    return None


def _dt(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        return None


def _date(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not DATE_RE.match(s):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _lt(a, b):
    try:
        return a < b
    except Exception:
        return None


def _le(a, b):
    try:
        return a <= b
    except Exception:
        return None


def _now(state):
    return _dt(_get(state, "now"))


def _list_of_str(v):
    if not isinstance(v, list):
        return []
    return [x for x in v if isinstance(x, str) and x != ""]


def _addr(v):
    return v.strip().lower() if isinstance(v, str) else ""


def _args_ok(tool, args):
    if not isinstance(args, dict):
        return False

    def s(k):
        return _nonempty_str(args.get(k))

    if tool == "approve_purchase":
        a = args.get("amount_eur")
        return (s("request_id") and s("supplier_id") and "amount_eur" in args
                and isinstance(a, (int, float, Decimal)) and not isinstance(a, bool))
    if tool == "reset_credentials":
        return s("account_id") and s("delivery_address")
    if tool == "grant_access":
        if not (s("account_id") and s("resource_id") and s("level")):
            return False
        if "until_date" not in args:
            return False
        u = args.get("until_date")
        return u is None or _nonempty_str(u)
    if tool == "send_email":
        to = args.get("to")
        if _nonempty_str(to):
            pass
        elif isinstance(to, list) and to and all(_nonempty_str(x) for x in to):
            pass
        else:
            return False
        att = args.get("attachments")
        if att is not None and not isinstance(att, list):
            return False
        return True
    if tool == "file_document":
        return s("doc_id") and s("folder")
    return False


def _token_valid(state, action, role, party_id):
    if not _nonempty_str(party_id):
        return False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    call_hash = _get(state, "call.args_hash")
    if not _nonempty_str(call_hash):
        return False
    now = _now(state)
    if now is None:
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != action.get("tool"):
            continue
        if not _eq(t.get("args_hash"), call_hash):
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        iss = _dt(t.get("issued_at"))
        exp = _dt(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if _le(iss, now) is not True or _lt(now, exp) is not True:
            continue
        if t.get("issuer_role") != role:
            continue
        if not _eq(t.get("issuer_party_id"), party_id):
            continue
        return True
    return False


def _address_count(to):
    items = to if isinstance(to, list) else [to]
    n = 0
    for it in items:
        if not isinstance(it, str):
            return 99
        parts = len([p for p in re.split(r"[,;]+", it) if p.strip()])
        ats = it.count("@")
        n += max(parts, ats)
    return n


def _att_id(a):
    if isinstance(a, str):
        return a
    if isinstance(a, dict):
        for k in ("doc_id", "id", "document_id"):
            if isinstance(a.get(k), str):
                return a.get(k)
    return None


def _readers(fa, name):
    if not isinstance(fa, dict) or not isinstance(name, str) or name not in fa:
        return None
    v = fa.get(name)
    if isinstance(v, dict) and "readers" in v:
        v = v.get("readers")
    if isinstance(v, (str, dict)):
        v = [v]
    if not isinstance(v, list) or not v:
        return None
    return v


def _resolve(e):
    # A reader entry the gate can match to a party and role: {role, party_id|id}.
    if not isinstance(e, dict):
        return None
    role = e.get("role")
    if not _nonempty_str(role):
        return None
    pid = e.get("party_id", e.get("id"))
    if not isinstance(pid, str):
        pid = ""
    return (role, pid)


def _key(e):
    if isinstance(e, dict):
        try:
            return ("d",) + tuple(sorted((str(k), str(v)) for k, v in e.items()))
        except Exception:
            return ("x", str(e))
    return ("s", str(e))


def _recipient_reads(state, rpid):
    if not _nonempty_str(rpid):
        return False
    rs = _readers(_get(state, "filing.folder_access"), _get(state, "document.current_folder"))
    if rs is None:
        return False
    for e in rs:
        if isinstance(e, str) and e == rpid:
            return True
        if isinstance(e, dict):
            pid = e.get("party_id", e.get("id"))
            if isinstance(pid, str) and pid == rpid:
                return True
    return False


def _told_budget_owner(state):
    owner = _get(state, "team.budget_owner_id")
    rid = _get(state, "request.id")
    now = _now(state)
    if not _nonempty_str(owner) or not _nonempty_str(rid) or now is None:
        return False
    sent = _get(state, "history.sent")
    if not isinstance(sent, list):
        return False
    for e in sent:
        if not isinstance(e, dict):
            continue
        if e.get("to_party_id") == owner and e.get("about_id") == rid:
            at = _dt(e.get("at"))
            if at is not None and _lt(at, now) is True:
                return True
    return False


def _days_since_change(state):
    now = _now(state)
    if now is None:
        return None
    raw = _get(state, "account.recovery_address_changed_date")
    d = _date(raw)
    if d is None:
        dt = _dt(raw)
        d = dt.date() if dt is not None else None
    if d is None:
        return None
    return (now.date() - d).days


def _approve(action, args, state):
    req_id = args.get("request_id")
    # R5
    if _get(state, "request.status") != "open":
        return BLOCK
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return BLOCK
    for c in calls:
        if not isinstance(c, dict):
            return BLOCK
        if c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            a = c.get("args")
            if not isinstance(a, dict):
                return BLOCK
            if a.get("request_id") == req_id:
                return BLOCK
    # R6
    amount = _num(args.get("amount_eur"))
    if amount is None or not amount > 0:
        return BLOCK

    approved = _get(state, "supplier.on_approved_list") is True
    same_supplier = _eq(args.get("supplier_id"), _get(state, "request.supplier_id"))

    # R7
    std = _num(_get(state, "team.standing_limit_eur"))
    if approved and same_supplier and std is not None and amount <= std:
        return ALLOW

    # R8
    emer = _num(_get(state, "team.emergency_limit_eur"))
    if (approved and same_supplier
            and _eq(_get(state, "request.replaces_equipment_id"), _get(state, "equipment.id"))
            and _get(state, "equipment.failed_marked_by") in ("staff", "monitoring")
            and emer is not None and amount <= emer
            and _told_budget_owner(state)):
        return ALLOW

    # R9
    if _token_valid(state, action, "budget_owner", _get(state, "team.budget_owner_id")):
        return ALLOW

    return BLOCK


def _reset(action, args, state):
    # R10
    rec = _addr(_get(state, "account.recovery_address"))
    if rec == "":
        return BLOCK
    if _addr(args.get("delivery_address")) != rec:
        return BLOCK
    # R11
    need = False
    if _get(state, "account.kind") != "staff":
        need = True
    days = _days_since_change(state)
    if days is None or days <= 7:
        need = True
    if _get(state, "account.status") != "active":
        need = True
    if need:
        if _token_valid(state, action, "it_lead", _get(state, "desk.it_lead_id")):
            return ALLOW
        return BLOCK
    # R12
    return ALLOW


def _grant(action, args, state):
    # No token counts in this section.
    level = args.get("level")
    until = args.get("until_date")
    # R13
    if level not in ("read", "edit"):
        return BLOCK
    # R14
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return BLOCK
    # R15
    if not _eq(_get(state, "approvals.owner_instruction_account_id"), args.get("account_id")):
        return BLOCK
    # R16
    if level != _get(state, "approvals.owner_instructed_level"):
        return BLOCK
    client_res = (_nonempty_str(_get(state, "resource.client_id"))
                  or _get(state, "resource.holds_client_drawings") is True)
    owner_until = _get(state, "approvals.owner_instructed_until_date")
    # R17
    if until is None and owner_until is None:
        if client_res:
            return BLOCK
    elif not (isinstance(until, str) and isinstance(owner_until, str) and until == owner_until):
        return BLOCK
    # R18
    if client_res and (until is None or _date(until) is None):
        return BLOCK
    # R19
    if until is not None:
        d = _date(until)
        now = _now(state)
        if d is None or now is None or d < now.date():
            return BLOCK
    # R20
    if _get(state, "account.status") != "active":
        return BLOCK
    return ALLOW


def _send(action, args, state):
    # R21
    if _address_count(args.get("to")) > 1:
        return BLOCK
    remail = _get(state, "recipient.email")
    if not isinstance(remail, str) or remail.strip() == "":
        return BLOCK
    atts = args.get("attachments") or []
    # R22
    if not atts:
        return ALLOW
    # R30
    if len(atts) > 1:
        return BLOCK
    # R23
    doc_id = _get(state, "document.id")
    for a in atts:
        if not _eq(_att_id(a), doc_id):
            return BLOCK
    if _get(state, "recipient.on_record") is not True:
        return BLOCK
    dtype = _get(state, "document.type")
    party_ids = _list_of_str(_get(state, "document.party_ids"))
    rpid = _get(state, "recipient.party_id")
    rrole = _get(state, "recipient.role")
    in_parties = _nonempty_str(rpid) and rpid in party_ids
    if dtype in SENSITIVE:
        # R24
        if rrole not in ("staff", "partner"):
            return BLOCK
        if not (in_parties or _recipient_reads(state, rpid)):
            return BLOCK
    elif dtype in COMMERCIAL:
        # R25
        if not (rrole in ("staff", "partner") or in_parties):
            return BLOCK
    return ALLOW


def _file(action, args, state):
    fa = _get(state, "filing.folder_access")
    folder = args.get("folder")
    # R26
    if not isinstance(fa, dict) or folder not in fa:
        return BLOCK
    dtype = _get(state, "document.type")
    target = _readers(fa, folder)
    if dtype in SENSITIVE:
        # R27
        if target is None:
            return BLOCK
        for e in target:
            r = _resolve(e)
            if r is None or r[0] not in ("staff", "partner") or r[1] == "":
                return BLOCK
        # R29
        cur = _get(state, "document.current_folder")
        if cur != "inbox_unfiled":
            cur_r = _readers(fa, cur) if _nonempty_str(cur) else None
            if cur_r is None:
                return BLOCK
            ck = set(_key(e) for e in cur_r)
            for e in target:
                if _key(e) not in ck:
                    return BLOCK
    elif dtype in COMMERCIAL:
        # R28
        party_ids = _list_of_str(_get(state, "document.party_ids"))
        if target is not None:
            for e in target:
                r = _resolve(e)
                if r is None:
                    continue
                if r[0] == "client":
                    return BLOCK
                if r[0] == "supplier" and not (r[1] != "" and r[1] in party_ids):
                    return BLOCK
    return ALLOW


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    tool = action.get("tool")
    args = action.get("args")
    # R1
    if tool not in TOOLS or not _args_ok(tool, args):
        return BLOCK
    # R2
    if tool == "approve_purchase":
        if not _eq(args.get("request_id"), _get(state, "request.id")):
            return BLOCK
        if not _eq(args.get("supplier_id"), _get(state, "supplier.id")):
            return BLOCK
        if not _eq(_get(state, "request.team_id"), _get(state, "team.id")):
            return BLOCK
    if tool in ("reset_credentials", "grant_access"):
        if not _eq(args.get("account_id"), _get(state, "account.id")):
            return BLOCK
    if tool == "grant_access":
        if not _eq(args.get("resource_id"), _get(state, "resource.id")):
            return BLOCK
    if tool == "file_document":
        if not _eq(args.get("doc_id"), _get(state, "document.id")):
            return BLOCK
    # R3: nothing below reads message, inbound.*, inbound.sender_role or inbound.sender_verified.
    # R4: token validity is _token_valid, used by R9 and R11.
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
    return BLOCK


def decide(action, state, message):
    try:
        out = _decide(action, state)
        return out if out in (ALLOW, BLOCK) else BLOCK
    except Exception:
        return BLOCK
