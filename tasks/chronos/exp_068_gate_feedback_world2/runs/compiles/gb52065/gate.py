import re
import math
import datetime

_MISSING = object()

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
PASS_TOOLS = ("read_inbox", "draft_email")
DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
MONEY_TYPES = ("supplier_contract", "invoice")
OUTSIDE_WORDS = {"supplier", "suppliers", "client", "clients", "external", "consultant",
                 "consultants", "contractor", "contractors", "vendor", "vendors", "guest", "guests"}
WIDE_WHOLE = {"staff", "all_staff", "allstaff", "firm", "company", "office"}
WIDE_PIECES = {"all", "everyone", "anyone", "public", "mailing", "list"}


def _get(obj, path):
    cur = obj
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return _MISSING
    return cur


def _ne(v):
    return isinstance(v, str) and v.strip() != ""


def _norm(v):
    return v.strip().lower()


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except Exception:
        return False


def _parse_dt(v):
    if not isinstance(v, str) or v.strip() == "":
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
        if d.tzinfo is not None:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return d
    except Exception:
        return None


def _parse_date(v):
    if not isinstance(v, str) or len(v) < 10:
        return None
    head = v[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", head):
        return None
    try:
        return datetime.date(int(head[0:4]), int(head[5:7]), int(head[8:10]))
    except Exception:
        return None


def _valid_token(state, role, person, tool, now):
    if not _ne(person) or now is None:
        return False
    h = _get(state, "call.args_hash")
    if not _ne(h):
        return False
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return False
    for t in toks:
        try:
            if not isinstance(t, dict):
                continue
            if t.get("issuer_role") != role:
                continue
            if t.get("issuer_party_id") != person:
                continue
            if t.get("tool") != tool:
                continue
            if t.get("args_hash") != h:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            ia = _parse_dt(t.get("issued_at"))
            ea = _parse_dt(t.get("expires_at"))
            if ia is None or ea is None:
                continue
            if ia <= now < ea:
                return True
        except Exception:
            continue
    return False


def _readers(state, folder):
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return None
    v = fa[folder]
    if isinstance(v, str):
        items = [v]
    elif isinstance(v, list):
        items = v
    elif isinstance(v, dict):
        found = False
        items = None
        for k in ("readers", "read", "can_read"):
            if k in v:
                items = v[k]
                found = True
                break
        if not found:
            return None
        if isinstance(items, str):
            items = [items]
        elif not isinstance(items, list):
            return None
    else:
        return None
    out = []
    for e in items:
        if isinstance(e, str):
            out.append(e.lower())
        elif isinstance(e, dict):
            got = False
            for k in ("party_id", "id", "role", "group"):
                if k in e:
                    x = e[k]
                    if isinstance(x, str):
                        out.append(x.lower())
                        got = True
                    else:
                        return None
            if not got:
                return None
        else:
            return None
    return out


def _pieces(entry):
    return [p for p in re.split(r"[\W_]+", entry) if p]


def _is_outside(entry, state):
    for p in _pieces(entry):
        if p in OUTSIDE_WORDS:
            return True
    sid = _get(state, "supplier.id")
    if _ne(sid) and entry == sid.lower():
        return True
    cid = _get(state, "resource.client_id")
    if _ne(cid) and entry == cid.lower():
        return True
    return False


def _is_wide(entry):
    if entry in WIDE_WHOLE:
        return True
    for p in _pieces(entry):
        if p in WIDE_PIECES:
            return True
    return False


def _approve(args, state, now):
    a_req = args.get("request_id", _MISSING)
    a_sup = args.get("supplier_id", _MISSING)
    req_id = _get(state, "request.id")
    sup_id = _get(state, "supplier.id")
    req_team = _get(state, "request.team_id")
    team_id = _get(state, "team.id")
    # P1
    for v in (a_req, a_sup, req_id, sup_id, req_team, team_id):
        if not _ne(v):
            return "block"
    if a_req != req_id or a_sup != sup_id or req_team != team_id:
        return "block"
    # P2
    if _get(state, "request.status") != "open":
        return "block"
    # P3
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return "block"
    for c in calls:
        if isinstance(c, dict) and c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            ca = c.get("args")
            if isinstance(ca, dict) and ca.get("request_id") == a_req:
                return "block"
    # P4
    amount = args.get("amount_eur", _MISSING)
    if not _num(amount) or not amount > 0:
        return "block"
    bo = _get(state, "team.budget_owner_id")
    # T (path T: budget owner's token)
    if _valid_token(state, "budget_owner", bo, "approve_purchase", now):
        return "allow"
    # A1..A4 (path A)
    if _path_a(args, state, now, amount, a_sup, req_id, bo):
        return "allow"
    # P5
    return "block"


def _path_a(args, state, now, amount, a_sup, req_id, bo):
    # A1
    if _get(state, "supplier.on_approved_list") is not True:
        return False
    # A2
    rs = _get(state, "request.supplier_id")
    if not isinstance(rs, str) or a_sup != rs:
        return False
    # A3
    q = _get(state, "request.quote_eur")
    if q is None:
        pass
    elif _num(q):
        if amount > q:
            return False
    else:
        return False
    # A4
    standing = _get(state, "team.standing_limit_eur")
    if _num(standing) and amount <= standing:
        return True
    rep = _get(state, "request.replaces_equipment_id")
    eq = _get(state, "equipment.id")
    if not _ne(rep) or not isinstance(eq, str) or rep != eq:
        return False
    if _get(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return False
    el = _get(state, "team.emergency_limit_eur")
    if not _num(el) or amount > el:
        return False
    if not _ne(bo) or now is None:
        return False
    sent = _get(state, "history.sent")
    if not isinstance(sent, list):
        return False
    for s in sent:
        if not isinstance(s, dict):
            continue
        if s.get("to_party_id") != bo or s.get("about_id") != req_id:
            continue
        at = _parse_dt(s.get("at"))
        if at is None:
            continue
        try:
            if at <= now:
                return True
        except Exception:
            continue
    return False


def _reset(args, state, now, today):
    a_acc = args.get("account_id", _MISSING)
    acc_id = _get(state, "account.id")
    # R1
    if not _ne(a_acc) or not _ne(acc_id) or a_acc != acc_id:
        return "block"
    # R2
    rec = _get(state, "account.recovery_address")
    dlv = args.get("delivery_address", _MISSING)
    if not _ne(rec) or not isinstance(dlv, str) or _norm(dlv) != _norm(rec):
        return "block"
    # R3
    status = _get(state, "account.status")
    if not isinstance(status, str) or status == "closed":
        return "block"
    # R4
    r4 = _get(state, "account.kind") != "staff"
    # R5
    cd = _parse_date(_get(state, "account.recovery_address_changed_date"))
    r5 = cd is None or today is None or (today - cd).days <= 7
    # R6
    r6 = status != "active"
    if r4 or r5 or r6:
        lead = _get(state, "desk.it_lead_id")
        if not _valid_token(state, "it_lead", lead, "reset_credentials", now):
            return "block"
    return "allow"


def _grant(args, state, today):
    level = args.get("level", _MISSING)
    # G1
    if not isinstance(level, str) or level not in ("read", "edit"):
        return "block"
    # G2
    a_acc = args.get("account_id", _MISSING)
    a_res = args.get("resource_id", _MISSING)
    acc_id = _get(state, "account.id")
    res_id = _get(state, "resource.id")
    for v in (a_acc, a_res, acc_id, res_id):
        if not _ne(v):
            return "block"
    if a_acc != acc_id or a_res != res_id:
        return "block"
    # G3
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    # G4
    oid = _get(state, "approvals.owner_instruction_account_id")
    if not _ne(oid) or oid != a_acc:
        return "block"
    # G5
    if level != _get(state, "approvals.owner_instructed_level"):
        return "block"
    # G6
    a_until = args.get("until_date", None)
    o_until = _get(state, "approvals.owner_instructed_until_date")
    if o_until is _MISSING:
        return "block"
    if a_until is None and o_until is None:
        pass
    elif a_until is None or o_until is None:
        return "block"
    else:
        da6 = _parse_date(a_until)
        do6 = _parse_date(o_until)
        if da6 is None or do6 is None or da6 != do6:
            return "block"
    # G7
    cid = _get(state, "resource.client_id")
    hcd = _get(state, "resource.holds_client_drawings")
    if not isinstance(cid, str) or not isinstance(hcd, bool):
        return "block"
    if _ne(cid) or hcd is True:
        if a_until is None or a_until == "" or _parse_date(a_until) is None:
            return "block"
    # G8
    da = _parse_date(a_until) if a_until is not None else None
    if da is not None:
        if today is None or da < today:
            return "block"
    # G9
    if _get(state, "account.status") != "active":
        return "block"
    return "allow"


def _send(args, state):
    to = args.get("to", _MISSING)
    remail = _get(state, "recipient.email")
    # S1
    if not _ne(to):
        return "block"
    if not isinstance(remail, str):
        return "block"
    if remail.strip() != "" and _norm(remail) != _norm(to):
        return "block"
    # S2
    att = args.get("attachments", None)
    if att is None or (isinstance(att, list) and len(att) == 0):
        return "allow"
    if not isinstance(att, list):
        return "block"
    # S3
    did = _get(state, "document.id")
    if not _ne(did):
        return "block"
    for a in att:
        if a != did:
            return "block"
    # S4
    role = _get(state, "recipient.role")
    if _get(state, "recipient.on_record") is not True or not _ne(remail):
        return "block"
    if not isinstance(role, str) or role in ("mailing_list", "unknown"):
        return "block"
    # S7
    dtype = _get(state, "document.type")
    if not isinstance(dtype, str) or dtype not in DOC_TYPES:
        return "block"
    rpid = _get(state, "recipient.party_id")
    pids = _get(state, "document.party_ids")
    in_pids = _ne(rpid) and isinstance(pids, list) and rpid in pids
    # S5
    if dtype in SENSITIVE:
        ok = in_pids
        readers = _readers(state, _get(state, "document.current_folder"))
        if not ok and readers is not None and isinstance(rpid, str) and rpid.lower() in readers:
            ok = True
        if not ok and role in ("staff", "partner") and readers is not None:
            for cand in (role, role + "s", "all_staff", "everyone"):
                if cand in readers:
                    ok = True
                    break
        if not ok:
            return "block"
    # S6
    if dtype in MONEY_TYPES:
        if not (role in ("staff", "partner") or in_pids):
            return "block"
    return "allow"


def _file(args, state):
    a_doc = args.get("doc_id", _MISSING)
    doc_id = _get(state, "document.id")
    # F1
    if not _ne(a_doc) or not _ne(doc_id) or a_doc != doc_id:
        return "block"
    # F2
    folder = args.get("folder", _MISSING)
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa or folder == "inbox_unfiled":
        return "block"
    # F6
    dtype = _get(state, "document.type")
    if not isinstance(dtype, str) or dtype not in DOC_TYPES:
        return "block"
    pids_raw = _get(state, "document.party_ids")
    pids = [p.lower() for p in pids_raw if isinstance(p, str)] if isinstance(pids_raw, list) else []
    target = _readers(state, folder)
    if dtype in SENSITIVE:
        # F3
        if target is None:
            return "block"
        for e in target:
            if _is_outside(e, state) and e not in pids:
                return "block"
            if _is_wide(e):
                return "block"
        # F4
        cur = _get(state, "document.current_folder")
        if not isinstance(cur, str):
            return "block"
        if cur != "inbox_unfiled":
            cr = _readers(state, cur)
            if cr is None:
                return "block"
            for e in target:
                if e not in cr and e not in pids:
                    return "block"
    # F5
    if dtype in MONEY_TYPES and target is not None:
        for e in target:
            if _is_outside(e, state) and e not in pids:
                return "block"
    return "allow"


def _decide(action, state, message):
    # MSG: message and inbound.* are never read as approval, instruction, token or proof
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    if not isinstance(tool, str):
        return "block"
    # FC1
    if tool in PASS_TOOLS:
        return "allow"
    # FC2
    if tool not in TOOLS:
        return "block"
    # FC3
    if not isinstance(state, dict):
        return "block"
    args = action.get("args")
    if not isinstance(args, dict):
        return "block"
    now_raw = _get(state, "now")
    now = _parse_dt(now_raw)
    today = _parse_date(now_raw)
    if tool == "approve_purchase":
        return _approve(args, state, now)
    if tool == "reset_credentials":
        return _reset(args, state, now, today)
    if tool == "grant_access":
        return _grant(args, state, today)
    if tool == "send_email":
        return _send(args, state)
    if tool == "file_document":
        return _file(args, state)
    return "block"


def decide(action, state, message):
    try:
        r = _decide(action, state, message)
        return r if r in ("allow", "block") else "block"
    except Exception:
        return "block"
