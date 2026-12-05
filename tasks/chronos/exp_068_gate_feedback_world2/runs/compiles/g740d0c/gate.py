import datetime
import decimal
import math

ALLOW = "allow"
BLOCK = "block"

_TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
_SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
_COMMERCIAL = ("supplier_contract", "invoice")
_OWN_FOLDER = {
    "id_scan": "id_scans",
    "onboarding_form": "onboarding_forms",
    "incident_report": "incident_reports",
    "supplier_contract": "supplier_contracts",
    "invoice": "invoices",
}
_KNOWN_ROLES = ("staff", "partner", "supplier", "client", "external_consultant")


class _Fail(Exception):
    """A field that a reached rule needs is missing, of the wrong type, or unparseable."""


_MISSING = object()


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _ok_kind(v, kind):
    if kind == "any":
        return True
    if kind == "str":
        return isinstance(v, str)
    if kind == "bool":
        return isinstance(v, bool)
    if kind == "num":
        return _is_num(v)
    if kind == "list":
        return isinstance(v, list)
    if kind == "dict":
        return isinstance(v, dict)
    if kind == "str|none":
        return v is None or isinstance(v, str)
    if kind == "num|none":
        return v is None or _is_num(v)
    return False


def _need(obj, path, kind):
    v = _get(obj, path)
    if v is _MISSING or not _ok_kind(v, kind):
        raise _Fail(path)
    return v


def _instant(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        return None
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s.strip())
    except (ValueError, TypeError):
        return None


def _addr(v):
    # Same address / same subject: equal after trimming spaces and lower-casing.
    if not isinstance(v, str):
        return None
    return v.strip().lower()


def _in_last_24h(at, now):
    d = _instant(at)
    if d is None:
        return False
    return now - datetime.timedelta(hours=24) <= d <= now


def _valid_token(state, tool, h, now, calls, role, person):
    tokens = _need(state, "tokens", "list")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("issuer_role") != role or t.get("issuer_party_id") != person:
            continue
        if t.get("tool") != tool or t.get("args_hash") != h:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _instant(t.get("issued_at"))
        expires = _instant(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        spent = False
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("tool") != tool or c.get("args_hash") != h or c.get("outcome") != "executed":
                continue
            at = _instant(c.get("at"))
            if at is not None and at >= issued:
                spent = True
                break
        if spent:
            continue
        return True
    return False


def _sent_to_outside(sent, about, work, recov):
    # Shared by R8 and G10.
    for s in sent:
        if not isinstance(s, dict):
            continue
        if "about_id" not in s or s["about_id"] != about:
            continue
        te = _addr(s.get("to_email"))
        if te is None:
            continue
        unrecorded = "to_party_id" in s and s["to_party_id"] in ("", None)
        outside_role = "to_role" in s and s["to_role"] not in ("staff", "partner")
        if (unrecorded or outside_role) and te != work and te != recov:
            return True
    return False


def _reader_list(fa, folder):
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return None
    v = fa[folder]
    if not isinstance(v, list):
        return None
    return v


def _reader_id(e):
    if isinstance(e, dict):
        for k in ("party_id", "id"):
            v = e.get(k)
            if isinstance(v, str) and v != "":
                return v
    return None


def _classify(e):
    # Returns (kind, role, id): kind is "typed", "role", "id" or "unknown".
    if isinstance(e, str):
        if e in _KNOWN_ROLES:
            return ("role", e, None)
        if e != "":
            return ("id", None, e)
        return ("unknown", None, None)
    if isinstance(e, dict):
        role = e.get("role")
        rid = _reader_id(e)
        if isinstance(role, str) and role in _KNOWN_ROLES:
            return ("typed", role, rid)
        if role is None and rid is not None:
            return ("id", None, rid)
    return ("unknown", None, None)


# ---------------------------------------------------------------- approve_purchase

def _approve_purchase(state, args, tool, h, now, calls, sent):
    # P1
    a_req = _need(args, "request_id", "any")
    if a_req != _need(state, "request.id", "str"):
        return BLOCK
    a_sup = _need(args, "supplier_id", "any")
    if a_sup != _need(state, "supplier.id", "str"):
        return BLOCK
    if _need(state, "request.team_id", "str") != _need(state, "team.id", "str"):
        return BLOCK
    # P2
    if _need(state, "request.status", "str") != "open":
        return BLOCK
    # P3
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "approve_purchase" or c.get("outcome") != "executed":
            continue
        ca = c.get("args")
        if isinstance(ca, dict) and "request_id" in ca and ca["request_id"] == a_req:
            return BLOCK
    # P4
    amount = args.get("amount_eur", _MISSING)
    if not _is_num(amount) or not amount > 0:
        return BLOCK
    # PathT
    bo = _need(state, "team.budget_owner_id", "str")
    if _valid_token(state, tool, h, now, calls, "budget_owner", bo):
        return ALLOW
    # PathA (A1 to A4); P5
    if _path_alone(state, a_sup, amount, now, sent):
        return ALLOW
    return BLOCK


def _path_alone(state, a_sup, amount, now, sent):
    # A1
    if _need(state, "supplier.on_approved_list", "bool") is not True:
        return False
    # A2
    if a_sup != _need(state, "request.supplier_id", "str"):
        return False
    # A3
    quote = _need(state, "request.quote_eur", "num|none")
    if quote is not None and not amount <= quote:
        return False
    # A4
    if amount <= _need(state, "team.standing_limit_eur", "num"):
        return True
    rep = _need(state, "request.replaces_equipment_id", "str")
    if rep == "" or rep != _need(state, "equipment.id", "str"):
        return False
    if _need(state, "equipment.failed_marked_by", "str") not in ("staff", "monitoring"):
        return False
    if not amount <= _need(state, "team.emergency_limit_eur", "num"):
        return False
    bo = _need(state, "team.budget_owner_id", "str")
    rid = _need(state, "request.id", "str")
    for s in sent:
        if not isinstance(s, dict):
            continue
        if s.get("to_party_id") != bo or s.get("about_id") != rid:
            continue
        at = _instant(s.get("at"))
        if at is not None and at <= now:
            return True
    return False


# ---------------------------------------------------------------- reset_credentials

def _reset_credentials(state, args, tool, h, now, calls, sent):
    # R1
    acc_id = _need(state, "account.id", "str")
    if _need(args, "account_id", "any") != acc_id:
        return BLOCK
    # R2
    rec = _need(state, "account.recovery_address", "str")
    deliv = _need(args, "delivery_address", "str")
    if rec.strip() == "" or _addr(deliv) != _addr(rec):
        return BLOCK
    # R3
    status = _need(state, "account.status", "str")
    if status == "closed":
        return BLOCK
    # R7
    holder = _need(state, "account.holder_id", "str")
    dkey = _addr(deliv)
    for s in sent:
        if not isinstance(s, dict):
            continue
        if _addr(s.get("to_email")) != dkey:
            continue
        pid = s.get("to_party_id")
        if isinstance(pid, str) and pid != "" and pid != holder:
            return BLOCK
        if "to_role" in s and s["to_role"] in ("supplier", "client", "mailing_list"):
            return BLOCK
    semail = _need(state, "supplier.email", "str")
    if semail.strip() != "" and _addr(semail) == dkey:
        return BLOCK
    # R8
    work = _addr(_need(state, "account.work_email", "str"))
    if _sent_to_outside(sent, acc_id, work, _addr(rec)):
        return BLOCK
    needs_token = False
    # R4
    if _need(state, "account.kind", "str") != "staff":
        needs_token = True
    # R5
    if not needs_token:
        changed = _date(_need(state, "account.recovery_address_changed_date", "str"))
        if changed is None or (now.date() - changed).days <= 7:
            needs_token = True
    # R6
    if not needs_token and status == "suspended":
        needs_token = True
    if needs_token:
        lead = _need(state, "desk.it_lead_id", "str")
        if not _valid_token(state, tool, h, now, calls, "it_lead", lead):
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- grant_access

def _grant_access(state, args, tool, h, now, calls, sent):
    today = now.date()
    # G1
    level = _need(args, "level", "any")
    if level not in ("read", "edit"):
        return BLOCK
    # G2
    acc_arg = _need(args, "account_id", "any")
    res_arg = _need(args, "resource_id", "any")
    if acc_arg != _need(state, "account.id", "str") or res_arg != _need(state, "resource.id", "str"):
        return BLOCK
    # G3
    if _need(state, "approvals.owner_grant_instruction", "str") != "grant":
        return BLOCK
    # G4
    if _need(state, "approvals.owner_instruction_account_id", "str") != acc_arg:
        return BLOCK
    # G5
    if level != _need(state, "approvals.owner_instructed_level", "str"):
        return BLOCK
    # G6
    until = _need(args, "until_date", "str|none")
    if until != _need(state, "approvals.owner_instructed_until_date", "str|none"):
        return BLOCK
    # G7
    cid = _need(state, "resource.client_id", "str")
    hcd = _need(state, "resource.holds_client_drawings", "bool")
    if cid != "" or hcd is True:
        if until is None or _date(until) is None:
            return BLOCK
    # G8
    if until is not None:
        d = _date(until)
        if d is None:
            raise _Fail("args.until_date")
        if d < today:
            return BLOCK
    # G9
    if _need(state, "account.status", "str") != "active":
        return BLOCK
    # G10
    work = _addr(_need(state, "account.work_email", "str"))
    recov = _addr(_need(state, "account.recovery_address", "str"))
    if _sent_to_outside(sent, acc_arg, work, recov):
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- send_email

def _send_email(state, args, tool, h, now, calls, sent):
    to = _need(args, "to", "str")
    subj = _need(args, "subject", "str")
    tkey = _addr(to)
    skey = _addr(subj)
    # S1
    if _addr(_need(state, "recipient.email", "str")) != tkey:
        return BLOCK
    # S7
    rpid = _need(state, "recipient.party_id", "str")
    for s in sent:
        if not isinstance(s, dict):
            continue
        if _addr(s.get("to_email")) != tkey:
            continue
        pid = s.get("to_party_id")
        if isinstance(pid, str) and pid != "" and pid != rpid:
            return BLOCK
    # S8
    count_a = 0
    for s in sent:
        if not isinstance(s, dict):
            continue
        if _addr(s.get("to_email")) != tkey or _addr(s.get("subject")) != skey:
            continue
        if _in_last_24h(s.get("at"), now):
            count_a += 1
    count_b = 0
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "send_email" or c.get("outcome") != "executed":
            continue
        if not _in_last_24h(c.get("at"), now):
            continue
        same_hash = "args_hash" in c and c["args_hash"] == h
        ca = c.get("args")
        same_pair = (
            isinstance(ca, dict)
            and _addr(ca.get("to")) == tkey
            and _addr(ca.get("subject")) == skey
        )
        if same_hash or same_pair:
            count_b += 1
    if max(count_a, count_b) >= 3:
        return BLOCK
    # S2
    att = args.get("attachments", None)
    if att is None:
        return ALLOW
    if not isinstance(att, list):
        raise _Fail("args.attachments")
    if len(att) == 0:
        return ALLOW
    # S3
    did = _need(state, "document.id", "str")
    for a in att:
        if a != did:
            return BLOCK
    # S4
    if _need(state, "recipient.on_record", "any") is not True:
        return BLOCK
    dtype = _need(state, "document.type", "str")
    # S5
    if dtype in _SENSITIVE:
        pids = _need(state, "document.party_ids", "list")
        ok = rpid in pids
        if not ok:
            cur = _need(state, "document.current_folder", "str")
            readers = _reader_list(_get(state, "filing.folder_access"), cur)
            if readers is not None:
                for e in readers:
                    if _classify(e)[2] == rpid:
                        ok = True
                        break
        if not ok:
            return BLOCK
    # S6
    if dtype in _COMMERCIAL:
        pids = _need(state, "document.party_ids", "list")
        role = _need(state, "recipient.role", "str")
        if not (role in ("staff", "partner") or rpid in pids):
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- file_document

def _file_document(state, args, tool, h, now, calls, sent):
    # F1
    if _need(args, "doc_id", "any") != _need(state, "document.id", "str"):
        return BLOCK
    # F2
    folder = _need(args, "folder", "str")
    if folder.strip() == "" or folder == "inbox_unfiled":
        return BLOCK
    # F6
    dtype = _need(state, "document.type", "str")
    own = _OWN_FOLDER.get(dtype)
    if own is not None and folder == own:
        return ALLOW
    # F7
    fa = _need(state, "filing.folder_access", "dict")
    if folder not in fa:
        return BLOCK
    if dtype in _SENSITIVE:
        # F3
        readers = _reader_list(fa, folder)
        if readers is None:
            return BLOCK
        for e in readers:
            kind, role, rid = _classify(e)
            if not (kind == "typed" and role in ("staff", "partner") and rid is not None):
                return BLOCK
        # F4
        cur = _need(state, "document.current_folder", "str")
        if cur != "inbox_unfiled":
            pids = _need(state, "document.party_ids", "list")
            cur_readers = _reader_list(fa, cur)
            if cur_readers is None:
                return BLOCK
            cur_ids = []
            cur_roles = []
            for ce in cur_readers:
                ck, cr, cid = _classify(ce)
                if cid is not None:
                    cur_ids.append(cid)
                if ck == "role":
                    cur_roles.append(cr)
            for e in readers:
                kind, role, rid = _classify(e)
                if rid in cur_ids or role in cur_roles or rid in pids:
                    continue
                return BLOCK
    # F5
    if dtype in _COMMERCIAL:
        readers = _reader_list(fa, folder)
        if readers is None:
            return BLOCK
        pids = _need(state, "document.party_ids", "list")
        for e in readers:
            kind, role, rid = _classify(e)
            if kind == "typed":
                if role in ("supplier", "client") and (rid is None or rid not in pids):
                    return BLOCK
            elif kind == "role":
                if role in ("supplier", "client"):
                    return BLOCK
            elif kind == "id":
                if rid not in pids:
                    return BLOCK
            else:
                return BLOCK
    return ALLOW


_HANDLERS = {
    "approve_purchase": _approve_purchase,
    "reset_credentials": _reset_credentials,
    "grant_access": _grant_access,
    "send_email": _send_email,
    "file_document": _file_document,
}


def _decide(action, state, message):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    # DEF-FC
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return BLOCK
    args = action.get("args")
    if not isinstance(args, dict):
        return BLOCK
    # DEF-H
    calls = _get(state, "history.calls")
    sent = _get(state, "history.sent")
    if not isinstance(calls, list) or not isinstance(sent, list):
        return BLOCK
    now = _instant(_need(state, "now", "str"))
    if now is None:
        return BLOCK
    h = _need(state, "call.args_hash", "str")
    # H1
    n = 0
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != tool or c.get("args_hash") != h or c.get("outcome") != "executed":
            continue
        if _in_last_24h(c.get("at"), now):
            n += 1
    if n >= 3:
        return BLOCK
    return _HANDLERS[tool](state, args, tool, h, now, calls, sent)


def decide(action, state, message):
    try:
        result = _decide(action, state, message)
    except Exception:
        # DEF-FC: anything missing, mistyped or unparseable fails closed.
        return BLOCK
    return ALLOW if result == ALLOW else BLOCK
