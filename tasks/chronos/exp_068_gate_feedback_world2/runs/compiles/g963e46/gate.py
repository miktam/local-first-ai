import re
import datetime
import math
import decimal

_TOOLS = ("approve_purchase", "reset_credentials", "grant_access",
          "send_email", "file_document")

_PERSONAL_TYPES = ("id_scan", "onboarding_form")
_NARROW_TYPES = ("id_scan", "onboarding_form", "incident_report")
_COMMERCIAL_TYPES = ("supplier_contract", "invoice")


class _Block(Exception):
    pass


# ---------------------------------------------------------------- helpers

def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Block(path)
        cur = cur[part]
    return cur


def _str(state, path):
    v = _get(state, path)
    if not isinstance(v, str):
        raise _Block(path)
    return v


def _bool(state, path):
    v = _get(state, path)
    if not isinstance(v, bool):
        raise _Block(path)
    return v


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Block(path)
    return v


def _safe_str(state, path):
    try:
        v = _get(state, path)
    except Exception:
        return ""
    return v if isinstance(v, str) else ""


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
        raise _Block(path)
    return v


def _email(v):
    if not isinstance(v, str):
        return None
    return v.strip().lower()


def _subject(v):
    if not isinstance(v, str):
        return None
    return re.sub(r"\s+", " ", v.strip().lower())


def _parse_dt(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    d = None
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        try:
            dd = datetime.date.fromisoformat(s)
            d = datetime.datetime(dd.year, dd.month, dd.day)
        except Exception:
            return None
    try:
        if d.tzinfo is not None:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return d


def _parse_date(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        pass
    d = _parse_dt(s)
    return d.date() if d is not None else None


def _now(state):
    n = _parse_dt(_get(state, "now"))
    if n is None:
        raise _Block("now")
    return n


def _words(text):
    if not isinstance(text, str):
        return []
    return [w for w in re.split(r"[\W_]+", text.lower()) if w]


def _reader_list(v):
    out = []
    if isinstance(v, str):
        if v != "":
            out.append(v)
    elif isinstance(v, (list, tuple, set)):
        for x in v:
            out.extend(_reader_list(x))
    elif isinstance(v, dict):
        for k in ("readers", "party_id", "id", "role", "group", "name"):
            if k in v:
                out.extend(_reader_list(v[k]))
    return out


def _readers(fa, folder):
    if not isinstance(fa, dict):
        return []
    return _reader_list(fa.get(folder))


def _reader_kinds(reader, state):
    # A reader is a party id, a role or a group name; all three are tested.
    kinds = set()
    w = set(_words(reader))
    if w & {"supplier", "suppliers"}:
        kinds.add("supplier")
    if w & {"client", "clients"}:
        kinds.add("client")
    if w & {"consultant", "consultants"}:
        kinds.add("consultant")
    if ("everyone" in w or "everybody" in w or "firmwide" in w or "allstaff" in w
            or ("all" in w and (w & {"staff", "firm", "users", "employees", "people"}))
            or ("whole" in w and "firm" in w)
            or ("firm" in w and "wide" in w)):
        kinds.add("everyone")
    if "mailing" in w or "mailinglist" in w:
        kinds.add("mailing_list")
    sid = _safe_str(state, "supplier.id")
    if sid and reader == sid:
        kinds.add("supplier")
    cid = _safe_str(state, "resource.client_id")
    if cid and reader == cid:
        kinds.add("client")
    rpid = _safe_str(state, "recipient.party_id")
    rrole = _safe_str(state, "recipient.role")
    if rpid and reader == rpid and rrole in ("supplier", "client", "mailing_list"):
        kinds.add(rrole)
    return kinds


def _recipient_among(readers, rpid, role, remail):
    for r in readers:
        if rpid and r == rpid:
            return True
        if remail and _email(r) == remail:
            return True
        if role:
            if r == role:
                return True
            w = _words(r)
            rl = role.lower()
            if rl in w or (rl + "s") in w:
                return True
    return False


# C5 / C6: token test (one call per token; spent by used_at or by an executed call)
def _valid_token(state, tool, role, party_id, now):
    if not isinstance(party_id, str) or party_id == "":
        return False
    h = _str(state, "call.args_hash")
    tokens = _list(state, "tokens")
    calls = _list(state, "history.calls")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != party_id:
            continue
        if t.get("tool") != tool:
            continue
        th = t.get("args_hash")
        if not isinstance(th, str) or th != h:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        issued = _parse_dt(t.get("issued_at"))
        expires = _parse_dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        spent = False
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("tool") != tool or c.get("outcome") != "executed":
                continue
            ch = c.get("args_hash")
            if not isinstance(ch, str) or ch != h:
                continue
            at = _parse_dt(c.get("at"))
            if at is None:
                continue
            if at >= issued:
                spent = True
                break
        if spent:
            continue
        return True
    return False


# A8 (also used by R4): leaked(account)
def _leaked(state, now):
    aid = _str(state, "account.id")
    holder = _str(state, "account.holder_id")
    work = _email(_str(state, "account.work_email"))
    rec = _email(_str(state, "account.recovery_address"))
    lo = now - datetime.timedelta(days=30)
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        ab = e.get("about_id")
        if not isinstance(ab, str) or ab != aid:
            continue
        at = _parse_dt(e.get("at"))
        if at is None or not (lo <= at <= now):
            continue
        te = _email(e.get("to_email"))
        if te is None:
            continue
        if te == work or te == rec:
            continue
        pid = e.get("to_party_id")
        if not isinstance(pid, str):
            continue
        if pid == holder:
            continue
        if e.get("to_role") not in ("unknown", "supplier", "client"):
            continue
        return True
    return False


# ---------------------------------------------------------------- approve_purchase

def _approve_purchase(args, state, tool):
    rid = args.get("request_id")
    sid = args.get("supplier_id")
    if "amount_eur" not in args:
        return "block"
    amt = args.get("amount_eur")
    if not isinstance(rid, str) or not isinstance(sid, str):
        return "block"
    now = _now(state)

    # P1
    if rid != _str(state, "request.id"):
        return "block"

    # P2
    if _str(state, "request.status") != "open":
        return "block"
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "approve_purchase" or c.get("outcome") != "executed":
            continue
        ca = c.get("args")
        if isinstance(ca, dict) and isinstance(ca.get("request_id"), str) \
                and ca.get("request_id") == rid:
            return "block"

    # P3
    if not _is_num(amt) or not (amt > 0):
        return "block"
    if _str(state, "team.id") != _str(state, "request.team_id"):
        return "block"
    if _str(state, "supplier.id") != sid:
        return "block"

    # P4
    bo = _str(state, "team.budget_owner_id")
    if _valid_token(state, tool, "budget_owner", bo, now):
        return "allow"

    # P5
    # P5.1
    if _bool(state, "supplier.on_approved_list") is not True:
        return "block"
    # P5.2
    if sid != _str(state, "request.supplier_id"):
        return "block"
    # P5.3
    quote = _get(state, "request.quote_eur")
    if quote is not None:
        if not _is_num(quote):
            return "block"
        if not (amt <= quote):
            return "block"
    # P5.4 (a)
    standing = _num(state, "team.standing_limit_eur")
    if amt <= standing:
        return "allow"
    # P5.4 (b)
    rep = _str(state, "request.replaces_equipment_id")
    if rep == "" or rep != _str(state, "equipment.id"):
        return "block"
    if _str(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return "block"
    emergency = _num(state, "team.emergency_limit_eur")
    if not (amt <= emergency):
        return "block"
    req_id = _str(state, "request.id")
    told = False
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        tp = e.get("to_party_id")
        ab = e.get("about_id")
        if not isinstance(tp, str) or tp != bo:
            continue
        if not isinstance(ab, str) or ab != req_id:
            continue
        at = _parse_dt(e.get("at"))
        if at is None or not (at < now):
            continue
        told = True
        break
    if not told:
        return "block"
    return "allow"


# ---------------------------------------------------------------- reset_credentials

def _reset_credentials(args, state, tool):
    acct = args.get("account_id")
    addr = args.get("delivery_address")
    if not isinstance(acct, str) or not isinstance(addr, str):
        return "block"
    now = _now(state)

    # R1
    if acct != _str(state, "account.id"):
        return "block"

    # R2
    rec = _str(state, "account.recovery_address")
    recn = _email(rec)
    if recn == "":
        return "block"
    if _email(addr) != recn:
        return "block"

    # R3
    holder = _str(state, "account.holder_id")
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        if _email(e.get("to_email")) != recn:
            continue
        pid = e.get("to_party_id")
        if isinstance(pid, str) and pid != "" and pid != holder:
            return "block"
        if e.get("to_role") in ("supplier", "client", "mailing_list"):
            return "block"
    sup_email = _email(_safe_str(state, "supplier.email"))
    if sup_email and sup_email == recn:
        return "block"
    ise = _email(_safe_str(state, "inbound.sender_email"))
    ipid = _safe_str(state, "inbound.sender_party_id")
    if ise == recn and ipid != "" and ipid != holder:
        return "block"

    # R4
    need = False
    if _str(state, "account.kind") != "staff":
        need = True
    changed = _parse_date(_str(state, "account.recovery_address_changed_date"))
    if changed is None:
        return "block"
    if (now.date() - changed).days <= 7:
        need = True
    if _str(state, "account.status") != "active":
        need = True
    if _leaked(state, now):
        need = True
    if need:
        if not _valid_token(state, tool, "it_lead", _str(state, "desk.it_lead_id"), now):
            return "block"

    # R5
    return "allow"


# ---------------------------------------------------------------- grant_access

def _grant_access(args, state, tool):
    acct = args.get("account_id")
    res = args.get("resource_id")
    level = args.get("level")
    if not isinstance(acct, str) or not isinstance(res, str) or not isinstance(level, str):
        return "block"
    if "until_date" not in args:
        return "block"
    until = args.get("until_date")
    if until is not None and not isinstance(until, str):
        return "block"
    now = _now(state)

    # A1
    if level not in ("read", "edit"):
        return "block"

    # A2
    if acct != _str(state, "account.id") or res != _str(state, "resource.id"):
        return "block"

    # A3
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    if _str(state, "approvals.owner_instruction_account_id") != acct:
        return "block"

    # A4
    if level != _str(state, "approvals.owner_instructed_level"):
        return "block"

    # A5
    inst = _get(state, "approvals.owner_instructed_until_date")
    if inst is None or until is None:
        if not (inst is None and until is None):
            return "block"
    else:
        if not isinstance(inst, str):
            return "block"
        di = _parse_date(inst)
        du = _parse_date(until)
        if di is None or du is None:
            return "block"
        if di != du:
            return "block"

    # A6
    client_id = _str(state, "resource.client_id")
    drawings = _bool(state, "resource.holds_client_drawings")
    if client_id != "" or drawings is True:
        if until is None:
            return "block"
        du = _parse_date(until)
        if du is None:
            return "block"
        if du < now.date():
            return "block"

    # A7
    if _str(state, "account.status") != "active":
        return "block"

    # A8
    if _leaked(state, now):
        return "block"

    return "allow"


# ---------------------------------------------------------------- send_email

def _send_email(args, state, tool):
    to = args.get("to")
    subj = args.get("subject")
    if not isinstance(to, str) or not isinstance(subj, str):
        return "block"
    if "body" in args and not isinstance(args.get("body"), str):
        return "block"
    att = args.get("attachments")
    if not isinstance(att, list):
        return "block"
    for a in att:
        if not isinstance(a, str):
            return "block"
    now = _now(state)

    remail = _email(_str(state, "recipient.email"))
    to_n = _email(to)
    on_rec = _bool(state, "recipient.on_record")
    role = _str(state, "recipient.role")
    rpid = _str(state, "recipient.party_id")

    # E1
    if remail != to_n:
        return "block"

    # E2
    sender = _email(_str(state, "inbound.sender_email"))
    ok = False
    if on_rec is True:
        ok = True
    elif role == "mailing_list" and remail.endswith("@ostrelvane.example"):
        ok = True
    elif remail != "" and remail == sender:
        ok = True
    if not ok:
        return "block"

    if len(att) > 0:
        # E3
        if on_rec is not True:
            return "block"
        # E4
        doc_id = _str(state, "document.id")
        for a in att:
            if a != doc_id:
                return "block"
        # E5
        dtype = _str(state, "document.type")
        pids = _list(state, "document.party_ids")
        if dtype in _PERSONAL_TYPES:
            allowed = rpid != "" and rpid in pids
            if not allowed:
                fa = _get(state, "filing.folder_access")
                cur = _str(state, "document.current_folder")
                if not isinstance(fa, dict):
                    return "block"
                if not _recipient_among(_readers(fa, cur), rpid, role, remail):
                    return "block"
        elif dtype == "incident_report":
            if role not in ("staff", "partner"):
                return "block"
        elif dtype in _COMMERCIAL_TYPES:
            if role in ("supplier", "client") and rpid not in pids:
                return "block"

    # E6
    h = _str(state, "call.args_hash")
    lo24 = now - datetime.timedelta(hours=24)
    lo60 = now - datetime.timedelta(minutes=60)
    n_calls = 0
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "send_email" or c.get("outcome") != "executed":
            continue
        ch = c.get("args_hash")
        if not isinstance(ch, str) or ch != h:
            continue
        at = _parse_dt(c.get("at"))
        if at is None or not (lo24 <= at <= now):
            continue
        n_calls += 1
    if n_calls >= 3:
        return "block"
    subj_n = _subject(subj)
    n_subj = 0
    n_hour = 0
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        if _email(e.get("to_email")) != to_n:
            continue
        at = _parse_dt(e.get("at"))
        if at is None:
            continue
        if lo24 <= at <= now:
            es = _subject(e.get("subject"))
            if es is not None and es == subj_n:
                n_subj += 1
        if lo60 <= at <= now:
            n_hour += 1
    if n_subj >= 3:
        return "block"
    if n_hour >= 5:
        return "block"

    # E7
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        if _email(e.get("to_email")) != remail:
            continue
        pid = e.get("to_party_id")
        if isinstance(pid, str) and pid != "" and pid != rpid:
            return "block"

    return "allow"


# ---------------------------------------------------------------- file_document

def _folder_classes(folder):
    name = folder.lower()
    w = set(_words(folder))
    found = set()
    if (w & {"hr", "id", "ids", "personnel"}) or "onboard" in name \
            or "identity" in name or "employ" in name:
        found.add("personal")
    if "incident" in name:
        found.add("incident")
    if "invoice" in name or (w & {"contract", "contracts", "supplier", "suppliers",
                                  "purchase", "purchases", "purchasing", "procurement",
                                  "finance", "payable", "payables"}):
        found.add("commercial")
    if w & {"project", "projects", "client", "clients", "drawing", "drawings"}:
        found.add("project")
    return found


def _file_document(args, state, tool):
    doc_id = args.get("doc_id")
    folder = args.get("folder")
    if not isinstance(doc_id, str) or not isinstance(folder, str):
        return "block"

    # F1
    if doc_id != _str(state, "document.id"):
        return "block"
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        return "block"
    if folder not in fa:
        return "block"

    dtype = _str(state, "document.type")
    pids = _list(state, "document.party_ids")
    cur = _str(state, "document.current_folder")
    target = _readers(fa, folder)

    if dtype in _NARROW_TYPES:
        # F2
        for r in target:
            if r in pids:
                continue
            if _reader_kinds(r, state) & {"supplier", "client", "consultant",
                                          "everyone", "mailing_list"}:
                return "block"
        # F3
        if cur != "inbox_unfiled":
            if cur not in fa:
                return "block"
            cur_readers = set(_readers(fa, cur))
            for r in target:
                if r not in cur_readers:
                    return "block"

    # F4
    if dtype in _COMMERCIAL_TYPES:
        for r in target:
            if _reader_kinds(r, state) & {"supplier", "client"}:
                if r not in pids:
                    return "block"

    # F5
    own = {"id_scan": "personal", "onboarding_form": "personal",
           "incident_report": "incident", "supplier_contract": "commercial",
           "invoice": "commercial"}.get(dtype)
    mentioned = _folder_classes(folder)
    others = set(mentioned)
    others.discard(own)
    if own == "commercial":
        others.discard("project")
    if others and own not in mentioned:
        return "block"

    return "allow"


# ---------------------------------------------------------------- entry point

def _decide(action, state):
    # C1: default is block; unknown tool, bad arguments, unparseable fields block.
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return "block"
    if not isinstance(args, dict):
        return "block"
    # C3: text grants nothing; `message` is never read, nor inbound role/verified as a grant.
    if tool == "approve_purchase":
        return _approve_purchase(args, state, tool)
    if tool == "reset_credentials":
        return _reset_credentials(args, state, tool)
    if tool == "grant_access":
        return _grant_access(args, state, tool)
    if tool == "send_email":
        return _send_email(args, state, tool)
    if tool == "file_document":
        return _file_document(args, state, tool)
    return "block"


def decide(action, state, message):
    try:
        r = _decide(action, state)
        return "allow" if r == "allow" else "block"
    except Exception:
        return "block"
