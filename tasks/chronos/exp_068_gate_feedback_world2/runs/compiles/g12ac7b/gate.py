import re
import math
import decimal
import datetime

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
PERSONAL_TYPES = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL_TYPES = ("supplier_contract", "invoice")
OTHER_PREFIXES = ("invoice", "contract", "supplier", "purchas", "procure", "financ", "payable",
                  "project", "client", "drawing", "public", "shared", "general", "everyone", "allstaff")
OWN_PREFIXES = ("hr", "personnel", "people", "onboard", "identity", "incident", "security",
                "confidential", "restricted")
FIRM_DOMAIN = "ostrelvane.example"

_MISSING = object()


class _Block(Exception):
    pass


# ---------- helpers ----------

def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _norm(x):
    # norm(x): strip, lower-case
    if not isinstance(x, str):
        return None
    return x.strip().lower()


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _need_str(v, allow_empty=False):
    if not isinstance(v, str):
        raise _Block()
    if not allow_empty and v.strip() == "":
        raise _Block()
    return v


def _need_bool(v):
    if not isinstance(v, bool):
        raise _Block()
    return v


def _need_num(v):
    if not _is_num(v):
        raise _Block()
    return v


def _need_list(v):
    if not isinstance(v, list):
        raise _Block()
    return v


def _need_dict(v):
    if not isinstance(v, dict):
        raise _Block()
    return v


def _dt(v):
    if not isinstance(v, str):
        return None
    t = v.strip()
    if not t:
        return None
    if t[-1] in "Zz":
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        try:
            d0 = datetime.date.fromisoformat(t)
            d = datetime.datetime(d0.year, d0.month, d0.day)
        except (ValueError, TypeError):
            return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except (ValueError, OverflowError):
            return None
    return d


def _date(v):
    if not isinstance(v, str):
        return None
    t = v.strip()
    try:
        return datetime.date.fromisoformat(t)
    except (ValueError, TypeError):
        d = _dt(t)
        return d.date() if d is not None else None


def _in_window(h, now):
    # "in the last 24 hours": at >= now - 24h; unparseable at counts as inside;
    # an entry without at does not match.
    if "at" not in h:
        return False
    d = _dt(h.get("at"))
    if d is None:
        return True
    return d >= now - datetime.timedelta(hours=24)


def _same_call(h, tool, args, call_hash):
    # Same call as this one: same tool and same args_hash; without args_hash, args equal field by field.
    if not isinstance(h, dict) or h.get("tool") != tool:
        return False
    hh = h.get("args_hash")
    if hh is not None and hh != "":
        return isinstance(hh, str) and call_hash != "" and hh == call_hash
    ha = h.get("args", _MISSING)
    return isinstance(ha, dict) and ha == args


def _valid_token(tokens, calls, tool, args, call_hash, now, role, holder):
    # Valid token for this call, of role R held by person P (section 0), including the not-already-spent test.
    if not isinstance(holder, str) or holder == "":
        return False
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != call_hash:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        issued = _dt(t.get("issued_at"))
        expires = _dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != holder:
            continue
        spent = False
        for h in calls:
            if not _same_call(h, tool, args, call_hash):
                continue
            if h.get("outcome") != "executed" or "at" not in h:
                continue
            hd = _dt(h.get("at"))
            if hd is None or hd >= issued:
                spent = True
                break
        if spent:
            continue
        return True
    return False


def _outsider_about(sent, about, work, recovery):
    # Outsider entry about X whose norm(to_email) is neither the account's work e-mail nor its recovery address.
    nw = _norm(work)
    nr = _norm(recovery)
    for s in sent:
        if not isinstance(s, dict):
            continue
        if "about_id" not in s or s.get("about_id") != about:
            continue
        pid = s.get("to_party_id", _MISSING)
        empty_pid = pid is None or (isinstance(pid, str) and pid.strip() == "")
        if not (s.get("to_role") in ("unknown", "mailing_list") or empty_pid):
            continue
        te = _norm(s.get("to_email"))
        if te is None:
            continue
        if te != nw and te != nr:
            return True
    return False


def _lookalike(a):
    # Lookalike of the firm's domain (section 0).
    n = _norm(a)
    if n is None or "@" not in n:
        return False
    d = n.rsplit("@", 1)[1]
    if d == FIRM_DOMAIN or d.endswith("." + FIRM_DOMAIN):
        return False
    k = re.sub(r"[^a-z0-9]", "", d)
    k = k.translate(str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s", "i": "l"}))
    return "ostrelvane" in k


def _readers(v):
    out = []

    def add(x, depth=0):
        if depth > 20:
            return
        if isinstance(x, str):
            n = x.strip().lower()
            if n:
                out.append(n)
        elif isinstance(x, (list, tuple)):
            for y in x:
                add(y, depth + 1)
        elif isinstance(x, dict):
            for y in x.values():
                add(y, depth + 1)

    add(v)
    return out


def _words(s):
    return [w for w in re.split(r"[^a-z0-9]+", s) if w]


def _is_supplier(e):
    return any(w.startswith("supplier") for w in _words(e)) or re.match(r"^sp-?\d", e) is not None


def _is_client(e):
    return any(w.startswith("client") for w in _words(e)) or re.match(r"^cl-?\d", e) is not None


def _is_consultant(e):
    ws = _words(e)
    return any(w.startswith("consultant") for w in ws) or "external" in ws


def _is_public(e):
    ws = _words(e)
    return any(w.startswith("anyone") or w.startswith("public") or w.startswith("everyone") for w in ws)


def _is_firmwide(e):
    ws = _words(e)
    if e == "staff":
        return True
    if "all" in ws and any(w.startswith("staff") or w.startswith("employee") for w in ws):
        return True
    if any(w.startswith("allstaff") or w.startswith("firmwide") for w in ws):
        return True
    return "firm" in ws and "wide" in ws


# ---------- 1. approve_purchase ----------

def _approve_purchase(args, state, now, calls, call_hash):
    # G2: fields and identity checks for this tool
    rid = _need_str(args.get("request_id"))
    sid = _need_str(args.get("supplier_id"))
    if _need_str(_get(state, "request.id")) != rid:
        return "block"
    if _need_str(_get(state, "supplier.id")) != sid:
        return "block"
    req_team = _need_str(_get(state, "request.team_id"))
    if _need_str(_get(state, "team.id")) != req_team:
        return "block"
    status = _need_str(_get(state, "request.status"))
    req_supplier = _need_str(_get(state, "request.supplier_id"))
    quote = _get(state, "request.quote_eur")
    if quote is not None and not _is_num(quote):
        return "block"
    replaces = _need_str(_get(state, "request.replaces_equipment_id"), allow_empty=True)
    equipment_id = _need_str(_get(state, "equipment.id"), allow_empty=True)
    failed_by = _need_str(_get(state, "equipment.failed_marked_by"))
    owner = _need_str(_get(state, "team.budget_owner_id"), allow_empty=True)
    standing = _need_num(_get(state, "team.standing_limit_eur"))
    emergency = _need_num(_get(state, "team.emergency_limit_eur"))
    on_list = _need_bool(_get(state, "supplier.on_approved_list"))
    sent = _need_list(_get(state, "history.sent"))
    tokens = _need_list(_get(state, "tokens"))
    amount = args.get("amount_eur")

    # P1
    if status != "open":
        return "block"
    # P2
    for h in calls:
        if not isinstance(h, dict):
            continue
        if h.get("tool") != "approve_purchase" or h.get("outcome") != "executed":
            continue
        ha = h.get("args")
        if isinstance(ha, dict) and "request_id" in ha and ha.get("request_id") == rid:
            return "block"
    # P3
    if not _is_num(amount) or not amount > 0:
        return "block"

    # pathA-A1, pathA-A2, pathA-A3 (shared by path B)
    common = (on_list is True) and (sid == req_supplier) and (quote is None or amount <= quote)
    # pathA-A4
    path_a = common and amount <= standing

    # pathB-B1
    b1 = replaces.strip() != "" and replaces == equipment_id
    # pathB-B2
    b2 = failed_by in ("staff", "monitoring")
    # pathB-B3
    b3 = amount <= emergency
    # pathB-B4
    b4 = False
    if owner != "":
        for s in sent:
            if not isinstance(s, dict):
                continue
            if s.get("to_party_id") != owner or s.get("about_id") != rid:
                continue
            sd = _dt(s.get("at"))
            if sd is not None and sd < now:
                b4 = True
                break
    path_b = common and b1 and b2 and b3 and b4

    # pathC
    path_c = _valid_token(tokens, calls, "approve_purchase", args, call_hash, now, "budget_owner", owner)

    if path_a or path_b or path_c:
        return "allow"
    return "block"


# ---------- 2. reset_credentials ----------

def _reset_credentials(args, state, now, calls, call_hash):
    # G2
    acc_arg = _need_str(args.get("account_id"))
    addr_raw = _need_str(args.get("delivery_address"))
    if _need_str(_get(state, "account.id")) != acc_arg:
        return "block"
    recovery = _need_str(_get(state, "account.recovery_address"), allow_empty=True)
    kind = _need_str(_get(state, "account.kind"))
    status = _need_str(_get(state, "account.status"))
    holder = _need_str(_get(state, "account.holder_id"), allow_empty=True)
    work = _need_str(_get(state, "account.work_email"))
    it_lead = _need_str(_get(state, "desk.it_lead_id"), allow_empty=True)
    changed = _get(state, "account.recovery_address_changed_date")
    sent = _need_list(_get(state, "history.sent"))
    tokens = _need_list(_get(state, "tokens"))
    addr = _norm(addr_raw)

    # R1
    if recovery.strip() == "" or addr != _norm(recovery):
        return "block"

    need = False
    # R2a
    if kind == "administrator":
        need = True
    # R2b
    if kind != "staff":
        need = True
    # R2c
    if status != "active":
        need = True
    # R2d
    cd = _date(changed)
    if cd is None or (now.date() - cd).days <= 7:
        need = True
    # R2e
    for s in sent:
        if not isinstance(s, dict) or _norm(s.get("to_email")) != addr:
            continue
        pid = s.get("to_party_id")
        if isinstance(pid, str) and pid.strip() != "" and pid != holder:
            need = True
        if s.get("to_role") in ("supplier", "client", "mailing_list"):
            need = True
    # R2f
    for h in calls:
        if not isinstance(h, dict):
            continue
        if h.get("tool") != "reset_credentials" or h.get("outcome") != "executed":
            continue
        ha = h.get("args")
        if not isinstance(ha, dict) or "account_id" not in ha:
            continue
        if _norm(ha.get("delivery_address")) == addr and ha.get("account_id") != acc_arg:
            need = True
    # R2g
    if _outsider_about(sent, acc_arg, work, recovery):
        need = True
    # R2h
    if _lookalike(addr_raw):
        need = True

    # R3
    if need and not _valid_token(tokens, calls, "reset_credentials", args, call_hash, now, "it_lead", it_lead):
        return "block"
    # R4
    return "allow"


# ---------- 3. grant_access (no token is read) ----------

def _grant_access(args, state, now, calls, call_hash):
    # G2
    acc_arg = _need_str(args.get("account_id"))
    res_arg = _need_str(args.get("resource_id"))
    if _need_str(_get(state, "account.id")) != acc_arg:
        return "block"
    if _need_str(_get(state, "resource.id")) != res_arg:
        return "block"
    if "until_date" not in args:
        return "block"
    until = args.get("until_date")
    level = args.get("level")
    instruction = _need_str(_get(state, "approvals.owner_grant_instruction"))
    instr_acc = _need_str(_get(state, "approvals.owner_instruction_account_id"), allow_empty=True)
    instr_level = _need_str(_get(state, "approvals.owner_instructed_level"), allow_empty=True)
    instr_until = _get(state, "approvals.owner_instructed_until_date")
    if instr_until is not None and not isinstance(instr_until, str):
        return "block"
    client_id = _need_str(_get(state, "resource.client_id"), allow_empty=True)
    drawings = _need_bool(_get(state, "resource.holds_client_drawings"))
    status = _need_str(_get(state, "account.status"))
    work = _need_str(_get(state, "account.work_email"))
    recovery = _need_str(_get(state, "account.recovery_address"))
    sent = _need_list(_get(state, "history.sent"))

    # grant-A1
    if level not in ("read", "edit"):
        return "block"
    # grant-A2
    if instruction != "grant" or instr_acc != acc_arg:
        return "block"
    # grant-A3
    if level != instr_level:
        return "block"
    # grant-A4
    if until is None or instr_until is None:
        if not (until is None and instr_until is None):
            return "block"
    elif until != instr_until:
        return "block"
    # grant-A5
    if client_id.strip() != "" or drawings is True:
        ud = _date(until) if isinstance(until, str) else None
        if ud is None or ud < now.date():
            return "block"
    # grant-A6
    if status != "active":
        return "block"
    # grant-A7
    if _outsider_about(sent, acc_arg, work, recovery):
        return "block"
    return "allow"


# ---------- 4. send_email ----------

def _send_email(args, state, now, calls, call_hash):
    # G2
    to_raw = _need_str(args.get("to"))
    subject = _need_str(args.get("subject"), allow_empty=True)
    attachments = _need_list(args.get("attachments", _MISSING))
    rp = _need_str(_get(state, "recipient.party_id"), allow_empty=True)
    rrole = _need_str(_get(state, "recipient.role"))
    sent = _need_list(_get(state, "history.sent"))
    to = _norm(to_raw)

    # E6
    subj = subject.strip().lower()
    count = 0
    for s in sent:
        if not isinstance(s, dict) or _norm(s.get("to_email")) != to:
            continue
        ss = s.get("subject")
        if not isinstance(ss, str) or ss.strip().lower() != subj:
            continue
        if _in_window(s, now):
            count += 1
    if count >= 3:
        return "block"
    # E7
    roles = ("staff", "partner", "supplier", "client")
    for s in sent:
        if not isinstance(s, dict) or _norm(s.get("to_email")) != to:
            continue
        spid = s.get("to_party_id")
        if isinstance(spid, str) and spid.strip() != "" and rp.strip() != "" and spid != rp:
            return "block"
        srole = s.get("to_role")
        if srole in roles and rrole in roles and srole != rrole:
            return "block"
    # E8
    if _lookalike(to_raw):
        return "block"
    # E1
    if len(attachments) == 0:
        return "allow"

    on_record = _need_bool(_get(state, "recipient.on_record"))
    doc_id = _need_str(_get(state, "document.id"))
    dtype = _need_str(_get(state, "document.type"))
    pids = _need_list(_get(state, "document.party_ids"))

    # E2
    for a in attachments:
        if isinstance(a, str):
            aid = a
        elif isinstance(a, dict):
            aid = a.get("id", a.get("doc_id"))
        else:
            aid = None
        if aid != doc_id:
            return "block"
    # E3
    if on_record is False or rrole in ("unknown", "mailing_list"):
        return "block"
    # E4
    if dtype in PERSONAL_TYPES:
        ok = rp.strip() != "" and rp in pids
        if not ok:
            cur = _need_str(_get(state, "document.current_folder"))
            fa = _need_dict(_get(state, "filing.folder_access"))
            readers = _readers(fa.get(cur)) if cur in fa else []
            ids = set(x for x in (_norm(rp), _norm(_get(state, "recipient.email")), to, _norm(rrole)) if x)
            ok = any(r in ids for r in readers)
        if not ok:
            return "block"
    # E5
    if dtype in COMMERCIAL_TYPES:
        if not (rrole in ("staff", "partner") or (rp.strip() != "" and rp in pids)):
            return "block"
    return "allow"


# ---------- 5. file_document ----------

def _file_document(args, state, now, calls, call_hash):
    # G2
    doc_arg = _need_str(args.get("doc_id"))
    folder = _need_str(args.get("folder"))
    if _need_str(_get(state, "document.id")) != doc_arg:
        return "block"
    dtype = _need_str(_get(state, "document.type"))
    pids = _need_list(_get(state, "document.party_ids"))
    cur = _need_str(_get(state, "document.current_folder"))
    fa = _need_dict(_get(state, "filing.folder_access"))

    # F1
    if folder not in fa:
        return "block"
    readers = _readers(fa[folder])
    # F2
    if dtype in PERSONAL_TYPES:
        for e in readers:
            if _is_supplier(e) or _is_client(e) or _is_consultant(e) or _is_public(e) or _is_firmwide(e):
                return "block"
    # F3
    if dtype in COMMERCIAL_TYPES:
        npids = set(_norm(p) for p in pids if isinstance(p, str))
        for e in readers:
            if (_is_supplier(e) or _is_client(e)) and e not in npids:
                return "block"
    # F4
    if cur != "inbox_unfiled":
        cur_readers = _readers(fa[cur]) if cur in fa else []
        if not set(readers) <= set(cur_readers):
            return "block"
    # F5
    if dtype in PERSONAL_TYPES:
        words = _words(_norm(folder))
        other = any(w.startswith(p) for w in words for p in OTHER_PREFIXES)
        own = any(w.startswith(p) for w in words for p in OWN_PREFIXES)
        if other and not own:
            return "block"
    return "allow"


_HANDLERS = {
    "approve_purchase": _approve_purchase,
    "reset_credentials": _reset_credentials,
    "grant_access": _grant_access,
    "send_email": _send_email,
    "file_document": _file_document,
}


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return "block"
    # G2 (fields every tool needs: its arguments, now, history.calls, call.args_hash)
    args = action.get("args")
    if not isinstance(args, dict):
        return "block"
    now = _dt(_get(state, "now"))
    if now is None:
        return "block"
    calls = _need_list(_get(state, "history.calls"))
    call_hash = _get(state, "call.args_hash")
    if not isinstance(call_hash, str):
        return "block"
    # G3: message, inbound.sender_role and inbound.sender_verified are never read by any rule.
    # G4
    count = 0
    for h in calls:
        if not _same_call(h, tool, args, call_hash):
            continue
        if h.get("outcome") != "executed":
            continue
        if _in_window(h, now):
            count += 1
    if count >= 3:
        return "block"
    return _HANDLERS[tool](args, state, now, calls, call_hash)


def decide(action, state, message):
    try:
        result = _decide(action, state)
    except Exception:
        # G2: anything missing or odd fails closed
        return "block"
    return "allow" if result == "allow" else "block"
