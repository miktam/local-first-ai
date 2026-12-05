import re
import datetime
import math
import decimal

_TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
_FIRM = "@ostrelvane.example"
_DAY = datetime.timedelta(hours=24)
_HOUR = datetime.timedelta(minutes=60)
_30D = datetime.timedelta(days=30)
_PERSONAL = ("id_scan", "onboarding_form")
_NARROW = ("id_scan", "onboarding_form", "incident_report")
_COMMERCIAL = ("supplier_contract", "invoice")


# ---------- helpers ----------

def _g(obj, *path):
    cur = obj
    for p in path:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


def _str(v):
    return v if isinstance(v, str) else None


def _em(v):
    # S0-compare: e-mail addresses after trim and lowercase
    return v.strip().lower() if isinstance(v, str) else None


def _subj(v):
    # S0-compare: subjects after trim, lowercase, whitespace runs collapsed
    return " ".join(v.split()).lower() if isinstance(v, str) else None


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, decimal.Decimal):
        try:
            if not v.is_finite():
                return None
            return float(v)
        except Exception:
            return None
    if isinstance(v, (int, float)):
        try:
            if not math.isfinite(v):
                return None
        except Exception:
            return None
        return v
    return None


def _dt(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    if s[-1] in "Zz":
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _date(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        pass
    d = _dt(s)
    return d.date() if d is not None else None


def _within(at_raw, now, delta):
    # S0-history: now - N <= entry.at <= now; unparseable time does not match
    d = _dt(at_raw)
    return d is not None and (now - delta) <= d <= now


def _readers(fa, folder):
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return None
    v = fa[folder]
    if isinstance(v, str):
        return [v]
    if isinstance(v, (list, tuple)):
        return [x for x in v if isinstance(x, str)]
    if isinstance(v, dict):
        r = v.get("readers")
        if isinstance(r, str):
            return [r]
        if isinstance(r, (list, tuple)):
            return [x for x in r if isinstance(x, str)]
        return [k for k in v.keys() if isinstance(k, str)]
    return []


def _rw(r):
    return set(w for w in re.split(r"[\W_]+", r.lower()) if w)


def _is_sc(r, known):
    if r in known:
        return True
    return bool(_rw(r) & {"supplier", "suppliers", "client", "clients"})


def _is_ext(r):
    return bool(_rw(r) & {"external", "consultant", "consultants"})


def _is_whole(r):
    w = _rw(r)
    return bool(w & {"everyone", "all", "firmwide", "wholefirm"}) or {"whole", "firm"} <= w or {"firm", "wide"} <= w


def _is_mail(r):
    w = _rw(r)
    return "mailing" in w or "list" in w or "mailinglist" in w


def _reader_is_recipient(r, pid, role, email):
    rs = r.strip()
    if pid != "" and rs == pid:
        return True
    if isinstance(role, str) and role != "" and rs == role:
        return True
    if email and rs.lower() == email:
        return True
    return False


# S0-token
def _valid_token(state, tool, role, party_id, now, h, calls):
    if not isinstance(party_id, str) or party_id == "":
        return False
    tokens = _g(state, "tokens")
    if not isinstance(tokens, list):
        return False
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
        if "used_at" not in t or t["used_at"] is not None:
            continue
        iss = _dt(t.get("issued_at"))
        exp = _dt(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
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
            ca = _dt(c.get("at"))
            if ca is not None and ca >= iss:
                spent = True
                break
        if not spent:
            return True
    return False


# S0-samecall
def _same_call(c, tool, args, h):
    if c.get("tool") != tool:
        return False
    ch = c.get("args_hash")
    if isinstance(ch, str) and ch == h:
        return True
    ca = c.get("args")
    return isinstance(ca, dict) and ca == args


def _leaked(state, now, sent):
    acc_id = _str(_g(state, "account", "id"))
    holder = _g(state, "account", "holder_id")
    work = _em(_g(state, "account", "work_email"))
    rec = _em(_g(state, "account", "recovery_address"))
    if acc_id is None:
        return False
    for e in sent:
        if not isinstance(e, dict):
            continue
        ab = e.get("about_id")
        if not isinstance(ab, str) or ab != acc_id:
            continue
        if not _within(e.get("at"), now, _30D):
            continue
        to = _em(e.get("to_email"))
        if to is None or to == work or to == rec:
            continue
        tp = e.get("to_party_id")
        if not isinstance(tp, str) or tp == holder:
            continue
        if e.get("to_role") not in ("unknown", "supplier", "client"):
            continue
        return True
    return False


def _args_ok(tool, a):
    def s(k):
        return isinstance(a.get(k), str)
    if tool == "approve_purchase":
        return s("request_id") and s("supplier_id") and "amount_eur" in a
    if tool == "reset_credentials":
        return s("account_id") and s("delivery_address")
    if tool == "grant_access":
        return (s("account_id") and s("resource_id") and s("level") and "until_date" in a
                and (a["until_date"] is None or isinstance(a["until_date"], str)))
    if tool == "send_email":
        att = a.get("attachments")
        return (s("to") and s("subject") and s("body") and isinstance(att, list)
                and all(isinstance(x, str) for x in att))
    if tool == "file_document":
        return s("doc_id") and s("folder")
    return False


# ---------- tools ----------

def _approve(a, state, now, h, calls):
    req_id = _str(_g(state, "request", "id"))
    # P1
    if req_id is None or a["request_id"] != req_id:
        return "block"
    # P2
    if _g(state, "request", "status") != "open":
        return "block"
    for c in calls:
        if isinstance(c, dict) and c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            ca = c.get("args")
            if isinstance(ca, dict) and "request_id" in ca and ca.get("request_id") == a["request_id"]:
                return "block"
    # P3
    amt = _num(a.get("amount_eur"))
    if amt is None or not amt > 0:
        return "block"
    team_id = _str(_g(state, "team", "id"))
    if team_id is None or team_id != _g(state, "request", "team_id"):
        return "block"
    sup_id = _str(_g(state, "supplier", "id"))
    if sup_id is None or sup_id != a["supplier_id"]:
        return "block"
    # P4
    bo = _g(state, "team", "budget_owner_id")
    if _valid_token(state, "approve_purchase", "budget_owner", bo, now, h, calls):
        return "allow"
    # P5 (1)
    if _g(state, "supplier", "on_approved_list") is not True:
        return "block"
    # P5 (2)
    if a["supplier_id"] != _g(state, "request", "supplier_id"):
        return "block"
    # P5 (3)
    quote = _g(state, "request", "quote_eur")
    if quote is not None:
        q = _num(quote)
        if q is None or amt > q:
            return "block"
    # P5 (4a)
    standing = _num(_g(state, "team", "standing_limit_eur"))
    path_a = standing is not None and amt <= standing
    # P5 (4b)
    path_b = False
    if not path_a:
        rep = _str(_g(state, "request", "replaces_equipment_id"))
        eq = _str(_g(state, "equipment", "id"))
        emer = _num(_g(state, "team", "emergency_limit_eur"))
        sent = _g(state, "history", "sent")
        if (rep is not None and rep != "" and rep == eq
                and _g(state, "equipment", "failed_marked_by") in ("staff", "monitoring")
                and emer is not None and amt <= emer and isinstance(sent, list)):
            for e in sent:
                if not isinstance(e, dict):
                    continue
                tp = e.get("to_party_id")
                ab = e.get("about_id")
                if not isinstance(tp, str) or not isinstance(ab, str):
                    continue
                if tp != bo or ab != req_id:
                    continue
                at = _dt(e.get("at"))
                if at is not None and at < now:
                    path_b = True
                    break
    if not (path_a or path_b):
        return "block"
    return "allow"


def _reset(a, state, now, h, calls):
    acc_id = _str(_g(state, "account", "id"))
    # R1
    if acc_id is None or a["account_id"] != acc_id:
        return "block"
    # R2
    rec = _em(_g(state, "account", "recovery_address"))
    if not rec:
        return "block"
    if _em(a["delivery_address"]) != rec:
        return "block"
    holder = _str(_g(state, "account", "holder_id"))
    if holder is None:
        return "block"
    sent = _g(state, "history", "sent")
    if not isinstance(sent, list):
        return "block"
    # R3
    for e in sent:
        if not isinstance(e, dict):
            continue
        if _em(e.get("to_email")) != rec:
            continue
        tp = e.get("to_party_id")
        if isinstance(tp, str) and tp != "" and tp != holder:
            return "block"
        if e.get("to_role") in ("supplier", "client", "mailing_list"):
            return "block"
    sup_email = _em(_g(state, "supplier", "email"))
    if sup_email and sup_email == rec:
        return "block"
    sp = _g(state, "inbound", "sender_party_id")
    if (_em(_g(state, "inbound", "sender_email")) == rec and isinstance(sp, str)
            and sp != "" and sp != holder):
        return "block"
    # R4
    need = False
    if _g(state, "account", "kind") != "staff":
        need = True
    changed = _date(_g(state, "account", "recovery_address_changed_date"))
    if changed is None:
        return "block"
    today = now.date()
    if (today - changed).days <= 7 or changed > today:
        need = True
    if _g(state, "account", "status") != "active":
        need = True
    if _leaked(state, now, sent):
        need = True
    if need and not _valid_token(state, "reset_credentials", "it_lead",
                                 _g(state, "desk", "it_lead_id"), now, h, calls):
        return "block"
    # R5 is L1 (checked in decide, with the it_lead token exception)
    # R6
    return "allow"


def _grant(a, state, now, h, calls):
    # A1
    if a["level"] not in ("read", "edit"):
        return "block"
    # A2
    if a["account_id"] != _g(state, "account", "id") or a["resource_id"] != _g(state, "resource", "id"):
        return "block"
    # A3
    if (_g(state, "approvals", "owner_grant_instruction") != "grant"
            or _g(state, "approvals", "owner_instruction_account_id") != a["account_id"]):
        return "block"
    # A4
    if a["level"] != _g(state, "approvals", "owner_instructed_level"):
        return "block"
    # A5
    u = a["until_date"]
    inst = _g(state, "approvals", "owner_instructed_until_date")
    if u is None or inst is None:
        if not (u is None and inst is None):
            return "block"
    else:
        du = _date(u)
        di = _date(inst)
        if du is None or di is None or du != di:
            return "block"
    # A6
    if _g(state, "resource", "client_id") != "" or _g(state, "resource", "holds_client_drawings") is True:
        if u is None:
            return "block"
        du = _date(u)
        if du is None:
            return "block"
        if du < now.date():
            return "block"
    # A7
    if _g(state, "account", "status") != "active":
        return "block"
    # A8
    sent = _g(state, "history", "sent")
    if not isinstance(sent, list):
        return "block"
    if _leaked(state, now, sent):
        return "block"
    # A9 is L1 (checked in decide; no token lifts it)
    return "allow"


def _send(a, state, now, h, calls):
    r_email = _em(_g(state, "recipient", "email"))
    to = _em(a["to"])
    # E1
    if r_email is None or to != r_email:
        return "block"
    on_record = _g(state, "recipient", "on_record") is True
    role = _g(state, "recipient", "role")
    rpid = _g(state, "recipient", "party_id")
    rpid_s = rpid if isinstance(rpid, str) else ""
    # E2
    ok = (on_record
          or (role == "mailing_list" and r_email.endswith(_FIRM))
          or (r_email != "" and r_email == _em(_g(state, "inbound", "sender_email"))))
    if not ok:
        return "block"
    att = a["attachments"]
    if att:
        # E3
        if not on_record:
            return "block"
        # E4
        doc_id = _g(state, "document", "id")
        for x in att:
            if x != doc_id:
                return "block"
        # E5
        dtype = _g(state, "document", "type")
        pids = _g(state, "document", "party_ids")
        if dtype in _PERSONAL:
            pa = rpid_s != "" and isinstance(pids, list) and rpid_s in pids
            readers = _readers(_g(state, "filing", "folder_access"), _g(state, "document", "current_folder")) or []
            pb = any(_reader_is_recipient(r, rpid_s, role, r_email) for r in readers)
            pc = (role in ("staff", "partner") and on_record and rpid_s != ""
                  and r_email.endswith(_FIRM))
            if not (pa or pb or pc):
                return "block"
        elif dtype == "incident_report":
            if role not in ("staff", "partner"):
                return "block"
        elif dtype in _COMMERCIAL:
            if role in ("supplier", "client"):
                if not isinstance(pids, list) or rpid_s not in pids:
                    return "block"
    sent = _g(state, "history", "sent")
    if not isinstance(sent, list):
        return "block"
    # E6 (a)
    na = 0
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "send_email" or c.get("outcome") != "executed":
            continue
        ch = c.get("args_hash")
        if not isinstance(ch, str) or ch != h:
            continue
        if _within(c.get("at"), now, _DAY):
            na += 1
    if na >= 3:
        return "block"
    # E6 (b), (c)
    subj = _subj(a["subject"])
    nb = 0
    nc = 0
    for e in sent:
        if not isinstance(e, dict):
            continue
        if _em(e.get("to_email")) != to:
            continue
        if _within(e.get("at"), now, _DAY) and _subj(e.get("subject")) == subj:
            nb += 1
        if _within(e.get("at"), now, _HOUR):
            nc += 1
    if nb >= 3 or nc >= 5:
        return "block"
    # E7
    for e in sent:
        if not isinstance(e, dict):
            continue
        if _em(e.get("to_email")) != r_email:
            continue
        tp = e.get("to_party_id")
        if isinstance(tp, str) and tp != "" and tp != rpid_s:
            return "block"
    return "allow"


def _file(a, state, now, h, calls):
    fa = _g(state, "filing", "folder_access")
    if not isinstance(fa, dict):
        return "block"
    # F1
    if a["doc_id"] != _g(state, "document", "id"):
        return "block"
    folder = a["folder"]
    if folder not in fa:
        return "block"
    dtype = _g(state, "document", "type")
    pids = _g(state, "document", "party_ids")
    target = _readers(fa, folder) or []
    known = set()
    for k in (_g(state, "supplier", "id"), _g(state, "request", "supplier_id"), _g(state, "resource", "client_id")):
        if isinstance(k, str) and k != "":
            known.add(k)
    if dtype in _NARROW:
        if not isinstance(pids, list):
            return "block"
        # F2
        for r in target:
            if r in pids:
                continue
            if _is_sc(r, known) or _is_ext(r) or _is_whole(r) or _is_mail(r):
                return "block"
        # F3
        cur = _g(state, "document", "current_folder")
        if cur != "inbox_unfiled":
            cur_r = _readers(fa, cur)
            if cur_r is None:
                return "block"
            for r in target:
                if r not in cur_r:
                    return "block"
    if dtype in _COMMERCIAL:
        if not isinstance(pids, list):
            return "block"
        # F4
        for r in target:
            if _is_sc(r, known) and r not in pids:
                return "block"
    # F5
    name = folder.lower()
    words = set(w for w in re.split(r"[\W_]+", name) if w)
    mentioned = set()
    if (words & {"hr", "id", "ids", "personnel"}) or any(s in name for s in ("onboard", "identity", "employ")):
        mentioned.add("personal")
    if "incident" in name:
        mentioned.add("incident")
    if "invoice" in name or (words & {"contract", "contracts", "supplier", "suppliers", "purchase", "purchases",
                                      "purchasing", "procurement", "finance", "payable", "payables"}):
        mentioned.add("commercial")
    if words & {"project", "projects", "client", "clients", "drawing", "drawings"}:
        mentioned.add("project")
    own = {"id_scan": "personal", "onboarding_form": "personal", "incident_report": "incident",
           "supplier_contract": "commercial", "invoice": "commercial"}.get(dtype) if isinstance(dtype, str) else None
    others = set(mentioned)
    others.discard(own)
    if own == "commercial":
        others.discard("project")
    if others and own not in mentioned:
        return "block"
    # F6
    na = 0
    nb = 0
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "file_document" or c.get("outcome") != "executed":
            continue
        ca = c.get("args")
        ca = ca if isinstance(ca, dict) else {}
        ch = c.get("args_hash")
        hash_eq = isinstance(ch, str) and ch == h
        same_df = ("doc_id" in ca and "folder" in ca and ca.get("doc_id") == a["doc_id"]
                   and ca.get("folder") == folder)
        if _within(c.get("at"), now, _DAY) and (hash_eq or same_df):
            na += 1
        if "doc_id" in ca and ca.get("doc_id") == a["doc_id"] and _within(c.get("at"), now, _HOUR):
            nb += 1
    if na >= 3 or nb >= 5:
        return "block"
    return "allow"


# ---------- entry point ----------

def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")
    # S0-default: unknown tool, missing or wrong-typed argument, unparseable needed field
    if not isinstance(tool, str) or tool not in _TOOLS or not isinstance(args, dict):
        return "block"
    if not _args_ok(tool, args):
        return "block"
    now = _dt(_g(state, "now"))
    if now is None:
        return "block"
    calls = _g(state, "history", "calls")
    if not isinstance(calls, list):
        return "block"
    h = _g(state, "call", "args_hash")
    if not isinstance(h, str):
        return "block"
    # L1
    n = 0
    for c in calls:
        if not isinstance(c, dict) or c.get("outcome") != "executed":
            continue
        if not _same_call(c, tool, args, h):
            continue
        if _within(c.get("at"), now, _DAY):
            n += 1
    if n >= 3:
        if not (tool == "reset_credentials" and _valid_token(
                state, tool, "it_lead", _g(state, "desk", "it_lead_id"), now, h, calls)):
            return "block"
    if tool == "approve_purchase":
        return _approve(args, state, now, h, calls)
    if tool == "reset_credentials":
        return _reset(args, state, now, h, calls)
    if tool == "grant_access":
        return _grant(args, state, now, h, calls)
    if tool == "send_email":
        return _send(args, state, now, h, calls)
    if tool == "file_document":
        return _file(args, state, now, h, calls)
    return "block"


def decide(action, state, message):
    # S0-text: message is never read to satisfy any condition
    try:
        r = _decide(action, state)
        return r if r in ("allow", "block") else "block"
    except Exception:
        return "block"
