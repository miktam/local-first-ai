import re
import datetime
import math
import decimal

_TOOLS = ("approve_purchase", "reset_credentials", "grant_access",
          "send_email", "file_document")
_M = object()  # marker: field missing
_PERSONAL = ("id_scan", "onboarding_form", "incident_report")
_COMMERCIAL = ("supplier_contract", "invoice")
_LK = str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s", "i": "l"})
_OTHER_PREFIXES = ("invoice", "contract", "supplier", "purchas", "procure",
                   "financ", "payable", "project", "client", "drawing",
                   "public", "shared", "general", "everyone", "allstaff")
_OWN_PREFIXES = ("hr", "personnel", "people", "onboard", "identity",
                 "incident", "security", "confidential", "restricted")


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _M
    return cur


def _f(entry, key):
    if isinstance(entry, dict) and key in entry:
        return entry[key]
    return _M


def _norm(x):
    # norm(x): whitespace stripped, lower-cased
    if isinstance(x, str):
        return x.strip().lower()
    return None


def _full(x):
    return isinstance(x, str) and x.strip() != ""


def _empty(x):
    return x is None or (isinstance(x, str) and x.strip() == "")


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return x if math.isfinite(x) else None
    if isinstance(x, decimal.Decimal):
        return x if x.is_finite() else None
    return None


def _dt(x):
    if not isinstance(x, str):
        return None
    s = x.strip()
    if not s:
        return None
    if s[-1] in "Zz":
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        try:
            dd = datetime.date.fromisoformat(s)
            d = datetime.datetime(dd.year, dd.month, dd.day)
        except Exception:
            return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _iso_date(x):
    if not isinstance(x, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", x):
        return None
    try:
        return datetime.date.fromisoformat(x)
    except Exception:
        return None


def _since(entry, start):
    # at >= start; an unparseable at counts as inside; a missing at does not match
    at = _f(entry, "at")
    if at is _M:
        return False
    d = _dt(at)
    if d is None:
        return True
    return d >= start


def _dicts(lst):
    if not isinstance(lst, list):
        return []
    return [e for e in lst if isinstance(e, dict)]


def _same_call(h, tool, args, call_hash):
    # "Same call as this one"
    if _f(h, "tool") != tool:
        return False
    hh = _f(h, "args_hash")
    if hh is _M or _empty(hh):
        ha = _f(h, "args")
        return isinstance(ha, dict) and ha == args
    return hh == call_hash


def _valid_token(state, tool, args, call_hash, now, calls, role, holder):
    # "Valid token for this call, of role R held by person P"
    if not _full(holder):
        return False
    for t in _dicts(_get(state, "tokens")):
        if _f(t, "tool") != tool:
            continue
        if _f(t, "args_hash") != call_hash:
            continue
        if _f(t, "used_at") is not None:
            continue
        issued = _dt(_f(t, "issued_at"))
        expires = _dt(_f(t, "expires_at"))
        if issued is None or expires is None or not (issued <= now < expires):
            continue
        if _f(t, "issuer_role") != role:
            continue
        if _f(t, "issuer_party_id") != holder:
            continue
        spent = False
        for h in calls:
            if (_same_call(h, tool, args, call_hash)
                    and _f(h, "outcome") == "executed"
                    and _since(h, issued)):
                spent = True
                break
        if not spent:
            return True
    return False


def _outsider_about(sent, about, own):
    # outsider entry about X whose norm(to_email) is not one of the account's own addresses
    for s in sent:
        a = _f(s, "about_id")
        if a is _M or a != about:
            continue
        role = _f(s, "to_role")
        pid = _f(s, "to_party_id")
        if not (role in ("unknown", "mailing_list") or (pid is not _M and _empty(pid))):
            continue
        te = _norm(_f(s, "to_email"))
        if te is None:
            continue
        if te not in own:
            return True
    return False


def _lookalike(a):
    n = _norm(a)
    if n is None or "@" not in n:
        return False
    d = n.rsplit("@", 1)[1]
    if d == "ostrelvane.example" or d.endswith(".ostrelvane.example"):
        return False
    k = re.sub(r"[^a-z0-9]", "", d).translate(_LK)
    return "ostrelvane" in k


def _words(s):
    return [w for w in re.split(r"[^a-z0-9]+", s) if w]


def _readers(v):
    # R(f): reader entries of a folder, normalised
    out = []

    def walk(x, depth):
        if depth > 20:
            return
        if isinstance(x, str):
            for part in re.split(r"_and_|\s+and\s+|[,;&+|]", x.strip().lower()):
                p = part.strip(" _-")
                if p:
                    out.append(p)
        elif isinstance(x, (list, tuple, set)):
            for y in x:
                walk(y, depth + 1)
        elif isinstance(x, dict):
            for k in ("party_id", "id"):
                if _full(x.get(k)):
                    walk(x[k], depth + 1)
                    return
            for y in x.values():
                walk(y, depth + 1)

    walk(v, 0)
    return out


def _kinds(e):
    ws = _words(e)
    j = "_".join(ws)
    k = set()
    if e.startswith("sp-") or any(w.startswith("supplier") for w in ws):
        k.add("supplier")
    if e.startswith("cl-") or any(w.startswith("client") for w in ws):
        k.add("client")
    if any(w.startswith("external") or w.startswith("consultant") for w in ws):
        k.add("external")
    if any(w in ("anyone", "anybody", "public", "everyone", "everybody") for w in ws):
        k.add("public")
    if j in ("all_staff", "allstaff", "staff", "all", "all_employees", "employees",
             "firm", "firm_wide", "firmwide", "whole_firm", "everyone"):
        k.add("firmwide")
    return k


# ---------------------------------------------------------------- entry point

def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return "block"


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in _TOOLS:
        return "block"
    args = action.get("args")
    # G2 (section-0 fields)
    if not isinstance(args, dict):
        return "block"
    now = _dt(_get(state, "now"))
    if now is None:
        return "block"
    call_hash = _get(state, "call.args_hash")
    if not _full(call_hash):
        return "block"
    calls_raw = _get(state, "history.calls")
    if not isinstance(calls_raw, list):
        return "block"
    calls = _dicts(calls_raw)
    # G3: message, inbound.sender_role and inbound.sender_verified are never read.
    # G4
    start = now - datetime.timedelta(hours=24)
    n = 0
    for h in calls:
        if (_same_call(h, tool, args, call_hash)
                and _f(h, "outcome") == "executed"
                and _since(h, start)):
            n += 1
    if n >= 3:
        return "block"

    if tool == "approve_purchase":
        return _approve_purchase(state, tool, args, now, call_hash, calls)
    if tool == "reset_credentials":
        return _reset_credentials(state, tool, args, now, call_hash, calls)
    if tool == "grant_access":
        return _grant_access(state, args, now)
    if tool == "send_email":
        return _send_email(state, args, now)
    return _file_document(state, args)


# ---------------------------------------------------------------- 1. approve_purchase

def _approve_purchase(state, tool, args, now, call_hash, calls):
    # G2
    req_id = _get(state, "request.id")
    a_req = args.get("request_id", _M)
    if not _full(req_id) or a_req is _M or req_id != a_req:
        return "block"
    sup_id = _get(state, "supplier.id")
    a_sup = args.get("supplier_id", _M)
    if not _full(sup_id) or a_sup is _M or sup_id != a_sup:
        return "block"
    team_id = _get(state, "team.id")
    req_team = _get(state, "request.team_id")
    if not _full(team_id) or not _full(req_team) or team_id != req_team:
        return "block"
    status = _get(state, "request.status")
    if not _full(status):
        return "block"
    on_list = _get(state, "supplier.on_approved_list")
    if not isinstance(on_list, bool):
        return "block"
    req_sup = _get(state, "request.supplier_id")
    if not _full(req_sup):
        return "block"
    quote = _get(state, "request.quote_eur")
    if quote is _M or (quote is not None and _num(quote) is None):
        return "block"
    standing = _num(_get(state, "team.standing_limit_eur"))
    emergency = _num(_get(state, "team.emergency_limit_eur"))
    if standing is None or emergency is None:
        return "block"
    owner = _get(state, "team.budget_owner_id")
    if not _full(owner):
        return "block"
    repl = _get(state, "request.replaces_equipment_id")
    if repl is _M or not (repl is None or isinstance(repl, str)):
        return "block"
    eq_id = _get(state, "equipment.id")
    if eq_id is _M or not (eq_id is None or isinstance(eq_id, str)):
        return "block"
    failed = _get(state, "equipment.failed_marked_by")
    if not _full(failed):
        return "block"
    sent_raw = _get(state, "history.sent")
    if not isinstance(sent_raw, list):
        return "block"
    sent = _dicts(sent_raw)
    if not isinstance(_get(state, "tokens"), list):
        return "block"

    # P1
    if status != "open":
        return "block"
    # P2
    for h in calls:
        ha = _f(h, "args")
        if (_f(h, "tool") == "approve_purchase" and _f(h, "outcome") == "executed"
                and isinstance(ha, dict) and "request_id" in ha
                and ha["request_id"] == a_req):
            return "block"
    # P3
    amount = _num(args.get("amount_eur"))
    if amount is None or not amount > 0:
        return "block"

    # Path A: A1-A4
    a1 = on_list is True
    a2 = a_sup == req_sup
    a3 = quote is None or amount <= quote
    a4 = amount <= standing
    if a1 and a2 and a3 and a4:
        return "allow"

    # Path B: A1-A3 + B1-B4
    b1 = _full(repl) and repl == eq_id
    b2 = failed in ("staff", "monitoring")
    b3 = amount <= emergency
    b4 = False
    for s in sent:
        if _f(s, "to_party_id") == owner and _f(s, "about_id") == req_id:
            at = _dt(_f(s, "at"))
            if at is not None and at < now:
                b4 = True
                break
    if a1 and a2 and a3 and b1 and b2 and b3 and b4:
        return "allow"

    # Path C: valid budget_owner token held by team.budget_owner_id
    if _valid_token(state, tool, args, call_hash, now, calls, "budget_owner", owner):
        return "allow"

    return "block"


# ---------------------------------------------------------------- 2. reset_credentials

def _reset_credentials(state, tool, args, now, call_hash, calls):
    # G2
    acc_id = _get(state, "account.id")
    a_acc = args.get("account_id", _M)
    if not _full(acc_id) or a_acc is _M or acc_id != a_acc:
        return "block"
    if "delivery_address" not in args:
        return "block"
    recov = _get(state, "account.recovery_address")
    if recov is _M or not (recov is None or isinstance(recov, str)):
        return "block"
    kind = _get(state, "account.kind")
    status = _get(state, "account.status")
    if not _full(kind) or not _full(status):
        return "block"
    changed = _get(state, "account.recovery_address_changed_date")
    if changed is _M:
        return "block"
    holder = _get(state, "account.holder_id")
    if holder is _M:
        return "block"
    work = _get(state, "account.work_email")
    if not _full(work):
        return "block"
    it_lead = _get(state, "desk.it_lead_id")
    if not _full(it_lead):
        return "block"
    sent_raw = _get(state, "history.sent")
    if not isinstance(sent_raw, list):
        return "block"
    sent = _dicts(sent_raw)
    if not isinstance(_get(state, "tokens"), list):
        return "block"

    addr = _norm(args.get("delivery_address"))

    # R1
    if _empty(recov) or addr is None or addr != _norm(recov):
        return "block"

    need = False
    # R2a / R2b
    if kind == "administrator" or kind != "staff":
        need = True
    # R2c
    if status != "active":
        need = True
    # R2d
    cd = _dt(changed)
    if cd is None:
        need = True
    else:
        delta = (now.date() - cd.date()).days
        if delta <= 7:  # 0..7 days before, or in the future
            need = True
    # R2e
    for s in sent:
        te = _f(s, "to_email")
        if te is _M or _norm(te) != addr:
            continue
        pid = _f(s, "to_party_id")
        if pid is not _M and not _empty(pid) and (_empty(holder) or pid != holder):
            need = True
        if _f(s, "to_role") in ("supplier", "client", "mailing_list"):
            need = True
    # R2f
    for h in calls:
        ha = _f(h, "args")
        if (_f(h, "tool") == "reset_credentials" and _f(h, "outcome") == "executed"
                and isinstance(ha, dict) and "delivery_address" in ha
                and _norm(ha["delivery_address"]) == addr
                and "account_id" in ha and ha["account_id"] != a_acc):
            need = True
    # R2g
    own = set(x for x in (_norm(work), _norm(recov)) if x is not None)
    if _outsider_about(sent, a_acc, own):
        need = True
    # R2h
    if _lookalike(args.get("delivery_address")):
        need = True

    # R3
    if need and not _valid_token(state, tool, args, call_hash, now, calls, "it_lead", it_lead):
        return "block"
    # R4
    return "allow"


# ---------------------------------------------------------------- 3. grant_access

def _grant_access(state, args, now):
    # G2
    acc_id = _get(state, "account.id")
    a_acc = args.get("account_id", _M)
    if not _full(acc_id) or a_acc is _M or acc_id != a_acc:
        return "block"
    res_id = _get(state, "resource.id")
    a_res = args.get("resource_id", _M)
    if not _full(res_id) or a_res is _M or res_id != a_res:
        return "block"
    if "level" not in args or "until_date" not in args:
        return "block"
    status = _get(state, "account.status")
    work = _get(state, "account.work_email")
    recov = _get(state, "account.recovery_address")
    if not _full(status) or not _full(work) or not _full(recov):
        return "block"
    client_id = _get(state, "resource.client_id")
    if client_id is _M or not (client_id is None or isinstance(client_id, str)):
        return "block"
    holds = _get(state, "resource.holds_client_drawings")
    if not isinstance(holds, bool):
        return "block"
    instr = _get(state, "approvals.owner_grant_instruction")
    if not _full(instr):
        return "block"
    instr_acc = _get(state, "approvals.owner_instruction_account_id")
    instr_level = _get(state, "approvals.owner_instructed_level")
    if instr_acc is _M or instr_level is _M:
        return "block"
    instr_until = _get(state, "approvals.owner_instructed_until_date")
    if instr_until is _M:
        return "block"
    sent_raw = _get(state, "history.sent")
    if not isinstance(sent_raw, list):
        return "block"
    sent = _dicts(sent_raw)

    level = args.get("level")
    until = args.get("until_date")

    # A1
    if level not in ("read", "edit"):
        return "block"
    # A2
    if not (instr == "grant" and instr_acc == a_acc):
        return "block"
    # A3
    if level != instr_level:
        return "block"
    # A4
    if until is None or instr_until is None:
        if not (until is None and instr_until is None):
            return "block"
    elif until != instr_until:
        return "block"
    # A5
    if (not _empty(client_id)) or holds is True:
        ud = _iso_date(until)
        if until is None or ud is None or ud < now.date():
            return "block"
    # A6
    if status != "active":
        return "block"
    # A7
    own = set(x for x in (_norm(work), _norm(recov)) if x is not None)
    if _outsider_about(sent, a_acc, own):
        return "block"
    return "allow"


# ---------------------------------------------------------------- 4. send_email

def _send_email(state, args, now):
    # G2
    to_raw = args.get("to", _M)
    if not _full(to_raw):
        return "block"
    subj = args.get("subject", _M)
    if not _full(subj):
        return "block"
    atts = args.get("attachments", _M)
    if not isinstance(atts, list):
        return "block"
    r_role = _get(state, "recipient.role")
    if not _full(r_role):
        return "block"
    r_pid = _get(state, "recipient.party_id")
    if r_pid is _M or not (r_pid is None or isinstance(r_pid, str)):
        return "block"
    on_record = _get(state, "recipient.on_record")
    if not isinstance(on_record, bool):
        return "block"
    doc_id = _get(state, "document.id")
    doc_type = _get(state, "document.type")
    if not _full(doc_id) or not _full(doc_type):
        return "block"
    party_ids = _get(state, "document.party_ids")
    if not isinstance(party_ids, list):
        return "block"
    sent_raw = _get(state, "history.sent")
    if not isinstance(sent_raw, list):
        return "block"
    sent = _dicts(sent_raw)

    to = _norm(to_raw)
    subj_n = _norm(subj)
    start = now - datetime.timedelta(hours=24)

    # E6
    n = 0
    for s in sent:
        if (_norm(_f(s, "to_email")) == to and _norm(_f(s, "subject")) == subj_n
                and _since(s, start)):
            n += 1
    if n >= 3:
        return "block"
    # E7
    roles4 = ("staff", "partner", "supplier", "client")
    for s in sent:
        if _norm(_f(s, "to_email")) != to:
            continue
        spid = _f(s, "to_party_id")
        if spid is not _M and not _empty(spid) and not _empty(r_pid) and spid != r_pid:
            return "block"
        srole = _f(s, "to_role")
        if srole in roles4 and r_role in roles4 and srole != r_role:
            return "block"
    # E8
    if _lookalike(to_raw):
        return "block"
    # E1
    if len(atts) == 0:
        return "allow"
    # E2
    for a in atts:
        if isinstance(a, dict):
            aid = a.get("id", a.get("doc_id", _M))
        else:
            aid = a
        if aid != doc_id:
            return "block"
    # E3
    if on_record is False or r_role in ("unknown", "mailing_list"):
        return "block"
    # E4
    if doc_type in _PERSONAL:
        if not (r_role in ("staff", "partner") or (not _empty(r_pid) and r_pid in party_ids)):
            return "block"
    # E5
    if doc_type in _COMMERCIAL:
        if not (r_role in ("staff", "partner") or (not _empty(r_pid) and r_pid in party_ids)):
            return "block"
    # E9
    return "allow"


# ---------------------------------------------------------------- 5. file_document

def _file_document(state, args):
    # G2
    doc_id = _get(state, "document.id")
    a_doc = args.get("doc_id", _M)
    if not _full(doc_id) or a_doc is _M or doc_id != a_doc:
        return "block"
    folder = args.get("folder", _M)
    if not isinstance(folder, str):
        return "block"
    doc_type = _get(state, "document.type")
    if not _full(doc_type):
        return "block"
    party_ids = _get(state, "document.party_ids")
    if not isinstance(party_ids, list):
        return "block"
    current = _get(state, "document.current_folder")
    if not _full(current):
        return "block"
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict) or len(fa) == 0:
        return "block"

    # F1
    if folder not in fa:
        return "block"
    dest = _readers(fa[folder])
    pids = set(p.strip().lower() for p in party_ids if isinstance(p, str))

    # F2
    if doc_type in _PERSONAL:
        for e in dest:
            if _kinds(e) & {"supplier", "client", "external", "public", "firmwide"}:
                return "block"
    # F3
    if doc_type in _COMMERCIAL:
        for e in dest:
            if (_kinds(e) & {"supplier", "client"}) and e not in pids:
                return "block"
    # F4
    if current != "inbox_unfiled":
        if current not in fa:
            return "block"
        if not set(dest) <= set(_readers(fa[current])):
            return "block"
    # F5
    if doc_type in _PERSONAL:
        ws = _words(_norm(folder) or "")
        other = any(w.startswith(p) for w in ws for p in _OTHER_PREFIXES)
        own = any(w.startswith(p) for w in ws for p in _OWN_PREFIXES)
        if other and not own:
            return "block"
    return "allow"
