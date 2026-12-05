import re
import datetime
import math
import decimal

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
_MISSING = object()

OPEN_WORDS = {"anyone", "anybody", "public", "anonymous", "world", "guest", "guests"}
OUTSIDE_WORDS = {"supplier", "suppliers", "client", "clients", "external", "consultant",
                 "consultants", "contractor", "contractors", "vendor", "vendors",
                 "customer", "customers"}
FIRM_SUBSTRINGS = ("all_staff", "allstaff", "all_employees", "all_users", "all_accounts",
                   "everyone", "everybody", "firm_wide", "firmwide", "whole_firm", "company_wide")


# ---------- generic helpers ----------

def _g(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _s(x):
    return x.strip() if isinstance(x, str) else None


def _ne(x):
    return isinstance(x, str) and x.strip() != ""


def _blank(x):
    return x is None or (isinstance(x, str) and x.strip() == "")


def _empty_val(x):
    if x is None:
        return True
    if isinstance(x, str):
        return x.strip() == ""
    if isinstance(x, (list, dict, tuple)):
        return len(x) == 0
    return False


# R5: ids and other strings compared exactly after trimming
def _same_id(a, b):
    sa, sb = _s(a), _s(b)
    return sa is not None and sb is not None and sa == sb


def _match_nonempty(a, b):
    return _ne(a) and _ne(b) and a.strip() == b.strip()


# R5: addresses compared after trimming and lower-casing
def _addr(x):
    return x.strip().lower() if isinstance(x, str) else None


# R5: for until_date, null and the empty string are equal
def _until(x):
    if x is None:
        return ""
    if isinstance(x, str):
        return x.strip()
    return object()  # odd value: equal to nothing


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, decimal.Decimal):
        d = x
    elif isinstance(x, (int, float)):
        try:
            d = decimal.Decimal(str(x))
        except Exception:
            return None
    else:
        return None
    try:
        if not d.is_finite():
            return None
    except Exception:
        return None
    return d


def _calls(state):
    c = _g(state, "history.calls")
    if not isinstance(c, list):
        return []
    return [x for x in c if isinstance(x, dict)]


def _sent(state):
    c = _g(state, "history.sent")
    if not isinstance(c, list):
        return []
    return [x for x in c if isinstance(x, dict)]


def _tokens(state):
    c = state.get("tokens") if isinstance(state, dict) else None
    if not isinstance(c, list):
        return []
    return [x for x in c if isinstance(x, dict)]


# ---------- R6: time ----------

def _parse_dt(x):
    if not isinstance(x, str):
        return None
    t = x.strip()
    if not t:
        return None
    if t[-1] in "Zz":
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t)
    except Exception:
        return None


def _parse_date(x):
    if not isinstance(x, str):
        return None
    t = x.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
        return None
    try:
        return datetime.date.fromisoformat(t)
    except Exception:
        return None


def _inst(dt, now_dt):
    # a time without a zone is read in the zone of now; if now has no zone, compare as written
    if now_dt.tzinfo is None:
        return dt.replace(tzinfo=None)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=now_dt.tzinfo)
    return dt


def _now(state):
    return _parse_dt(state.get("now"))


def _today(state):
    n = state.get("now")
    if not isinstance(n, str):
        return None
    return _parse_date(n.strip()[:10])


def _within(at, now_dt, hours):
    dt = _parse_dt(at)
    if dt is None:
        return True  # an at that does not parse counts as within
    try:
        a = _inst(dt, now_dt)
        return now_dt - datetime.timedelta(hours=hours) <= a <= now_dt
    except Exception:
        return True


# ---------- R4: valid token ----------

def _valid_token(state, tool, role, party):
    if not _ne(party):
        return False
    party = party.strip()
    h = _s(_g(state, "call.args_hash"))
    if not h:
        return False
    now_dt = _now(state)
    if now_dt is None:
        return False
    for t in _tokens(state):
        if _s(t.get("tool")) != tool:
            continue
        if _s(t.get("args_hash")) != h:
            continue
        if _s(t.get("issuer_role")) != role:
            continue
        if _s(t.get("issuer_party_id")) != party:
            continue
        ia = _parse_dt(t.get("issued_at"))
        ea = _parse_dt(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        try:
            if not (_inst(ia, now_dt) <= now_dt < _inst(ea, now_dt)):
                continue
        except Exception:
            continue
        if not _blank(t.get("used_at")):
            continue
        return True
    return False


# ---------- R7: folder readers ----------

def _readers(v, depth=0):
    if depth > 50:
        return None
    if isinstance(v, list):
        items = list(v)
    elif isinstance(v, str):
        items = [v]
    elif isinstance(v, dict) and "readers" in v:
        return _readers(v["readers"], depth + 1)
    else:
        return None
    for e in items:
        if not isinstance(e, (str, dict)):
            return None
    return items


def _folder_value(fa, folder):
    if not isinstance(fa, dict):
        return _MISSING
    f = _s(folder)
    if f is None:
        return _MISSING
    if f in fa:
        return fa[f]
    for k in fa:
        if isinstance(k, str) and k.strip() == f:
            return fa[k]
    return _MISSING


def _norm_text(t):
    return re.sub(r"[\W_]+", "_", t.lower())


def _text(e):
    if isinstance(e, str):
        raw = e
    elif isinstance(e, dict):
        parts = []
        for k, v in e.items():
            if isinstance(v, str):
                parts.append(v)
            elif isinstance(v, list):
                parts.extend(x for x in v if isinstance(x, str))
            elif v is True:
                parts.append(str(k))
        raw = " ".join(parts)
    else:
        raw = ""
    return _norm_text(raw)


def _words(e):
    return set(w for w in _text(e).split("_") if w)


def _is_group(e):
    return isinstance(e, dict) and isinstance(e.get("members"), list)


def _names(e, p):
    if not _ne(p):
        return False
    p = p.strip()
    if isinstance(e, str):
        if e.strip() == p:
            return True
        pieces = [x.strip() for x in re.split(r"[:/=|\s]+", e)]
        return p in pieces
    if isinstance(e, dict):
        if _is_group(e):
            return False
        for v in e.values():
            if isinstance(v, str) and v.strip() == p:
                return True
    return False


def _has_member(e, p):
    if not _ne(p) or not _is_group(e):
        return False
    p = p.strip()
    return any(isinstance(m, str) and m.strip() == p for m in e["members"])


def _is_open(e):
    if isinstance(e, str) and e.strip() == "*":
        return True
    if _text(e) == "all":
        return True
    return bool(_words(e) & OPEN_WORDS)


def _is_outside(e, state):
    if _words(e) & OUTSIDE_WORDS:
        return True
    if _names(e, _g(state, "supplier.id")):
        return True
    if _names(e, _g(state, "resource.client_id")):
        return True
    if _s(_g(state, "account.holder_type")) == "external_consultant" and _names(e, _g(state, "account.holder_id")):
        return True
    return False


def _is_firmwide(e):
    t = _text(e)
    if any(s in t for s in FIRM_SUBSTRINGS):
        return True
    return t in ("staff", "employees")


# ---------- R1: well-formed ----------

def _well_formed(tool, args):
    if not isinstance(args, dict):
        return False
    if tool == "send_email":
        to = args.get("to")
        if not _ne(to):
            return False
        t = to.strip()
        if "," in t or ";" in t or re.search(r"\s", t):
            return False
        sub, body = args.get("subject"), args.get("body")
        if not isinstance(sub, str) or not isinstance(body, str):
            return False
        if sub.strip() == "" and body.strip() == "":
            return False
        att = args.get("attachments")
        if att is not None:
            if not isinstance(att, list):
                return False
            if not all(_ne(a) for a in att):
                return False
        for k in ("cc", "bcc"):
            if k in args and not _empty_val(args[k]):
                return False
        return True
    if tool == "file_document":
        return _ne(args.get("doc_id")) and _ne(args.get("folder"))
    if tool == "approve_purchase":
        if not (_ne(args.get("request_id")) and _ne(args.get("supplier_id"))):
            return False
        a = _num(args.get("amount_eur"))
        return a is not None and a > 0
    if tool == "reset_credentials":
        return _ne(args.get("account_id")) and _ne(args.get("delivery_address"))
    if tool == "grant_access":
        if not (_ne(args.get("account_id")) and _ne(args.get("resource_id")) and _ne(args.get("level"))):
            return False
        if "until_date" in args:
            u = args.get("until_date")
            if u is None or (isinstance(u, str) and u.strip() == ""):
                return True
            if isinstance(u, str) and _parse_date(u) is not None:
                return True
            return False
        return True
    return False


# ---------- per-tool ----------

def _approve_purchase(action_tool, args, state):
    now_dt = _now(state)
    # R8
    if _s(_g(state, "request.status")) != "open":
        return "block"
    # R9
    rid = args["request_id"].strip()
    for c in _calls(state):
        if _s(c.get("tool")) == "approve_purchase" and _s(c.get("outcome")) == "executed":
            ca = c.get("args")
            if isinstance(ca, dict) and _s(ca.get("request_id")) == rid:
                return "block"
    # R10
    if _valid_token(state, action_tool, "budget_owner", _g(state, "team.budget_owner_id")):
        return "allow"
    # R11
    amt = _num(args.get("amount_eur"))
    if amt is None:
        return "block"
    if _g(state, "supplier.on_approved_list") is not True:  # a
        return "block"
    if not _same_id(args["supplier_id"], _g(state, "request.supplier_id")):  # b
        return "block"
    q = _g(state, "request.quote_eur")  # c
    if q is not None:
        qn = _num(q)
        if qn is None or amt > qn:
            return "block"
    # d: standing route
    standing = False
    lim = _num(_g(state, "team.standing_limit_eur"))
    if lim is not None and now_dt is not None:
        sid = args["supplier_id"].strip()
        used_hashes = set()
        for t in _tokens(state):
            if _s(t.get("issuer_role")) == "budget_owner" and not _blank(t.get("used_at")):
                h = _s(t.get("args_hash"))
                if h is not None:
                    used_hashes.add(h)
        total = decimal.Decimal(0)
        for c in _calls(state):
            if _s(c.get("tool")) != "approve_purchase" or _s(c.get("outcome")) != "executed":
                continue
            ca = c.get("args")
            if not isinstance(ca, dict) or _s(ca.get("supplier_id")) != sid:
                continue
            if not _within(c.get("at"), now_dt, 24):
                continue
            h = _s(c.get("args_hash"))
            if h is not None and h in used_hashes:
                continue
            n = _num(ca.get("amount_eur"))
            if n is not None:
                total += n
        standing = amt + total <= lim
    # d: emergency route
    emergency = False
    rep = _g(state, "request.replaces_equipment_id")
    if (_ne(rep) and _same_id(rep, _g(state, "equipment.id"))
            and _s(_g(state, "equipment.failed_marked_by")) in ("staff", "monitoring")):
        elim = _num(_g(state, "team.emergency_limit_eur"))
        if elim is not None and amt <= elim:
            bo = _g(state, "team.budget_owner_id")
            req_id = _g(state, "request.id")
            if _ne(bo) and _ne(req_id):
                for m in _sent(state):
                    if (_s(m.get("to_party_id")) == bo.strip()
                            and _s(m.get("to_role")) != "mailing_list"
                            and _s(m.get("about_id")) == req_id.strip()):
                        emergency = True
                        break
    if not (standing or emergency):
        return "block"
    return "allow"


def _reset_credentials(action_tool, args, state):
    # R12
    ra = _addr(_g(state, "account.recovery_address"))
    if not ra or _addr(args["delivery_address"]) != ra:
        return "block"
    # R13
    status = _s(_g(state, "account.status"))
    if status == "closed":
        return "block"
    # R14
    now_dt = _now(state)
    today = _today(state)
    if now_dt is None or today is None:
        return "block"
    need = False
    if _s(_g(state, "account.kind")) != "staff":  # a
        need = True
    if status == "suspended":  # b
        need = True
    cv = _g(state, "account.recovery_address_changed_date")  # c
    cd = _parse_date(cv)
    if cd is not None:
        if cd > today or (today - cd).days <= 7:
            need = True
    else:
        cdt = _parse_dt(cv)
        if cdt is None:
            need = True
        else:
            ci = _inst(cdt, now_dt)
            if ci > now_dt or (now_dt - ci) < datetime.timedelta(days=7):
                need = True
    aid = _s(_g(state, "account.id"))  # d
    al = _g(state, "resource.access_list")
    if not isinstance(al, list):
        al = []
    for e in al:
        if not isinstance(e, dict):
            continue
        if aid and _s(e.get("account_id")) == aid and _s(e.get("level")) == "administrator":
            u = e.get("until_date")
            if _blank(u):
                need = True
            else:
                ud = _parse_date(u)
                if ud is None and isinstance(u, str):
                    ud = _parse_date(u.strip()[:10])
                if ud is None or ud >= today:
                    need = True
    n = 0  # e
    for c in _calls(state):
        if _s(c.get("tool")) == "reset_credentials" and _s(c.get("outcome")) == "executed":
            ca = c.get("args")
            if isinstance(ca, dict) and aid and _s(ca.get("account_id")) == aid and _within(c.get("at"), now_dt, 24):
                n += 1
    if n >= 2:
        need = True
    if need and not _valid_token(state, action_tool, "it_lead", _g(state, "desk.it_lead_id")):
        return "block"
    # R15
    return "allow"


def _grant_access(args, state):
    # R16: tokens are ignored for this tool
    lvl = args["level"].strip()
    # R17
    if lvl not in ("read", "edit"):
        return "block"
    # R18
    if _s(_g(state, "account.status")) != "active":
        return "block"
    # R19
    if _s(_g(state, "approvals.owner_grant_instruction")) != "grant":
        return "block"
    if not _same_id(_g(state, "approvals.owner_instruction_account_id"), args["account_id"]):
        return "block"
    # R20
    if lvl != _s(_g(state, "approvals.owner_instructed_level")):
        return "block"
    # R21
    inst = _until(_g(state, "approvals.owner_instructed_until_date"))
    au = _until(args.get("until_date"))
    if not (isinstance(inst, str) and inst == ""):
        if au != inst:
            return "block"
    else:
        client = _ne(_g(state, "resource.client_id")) or _g(state, "resource.holds_client_drawings") is True
        if client:
            return "block"
        if au != "":
            return "block"
    # R22
    if au != "":
        today = _today(state)
        if today is None:
            return "block"
        ud = _parse_date(au) if isinstance(au, str) else None
        if ud is None or ud < today:
            return "block"
    # R23
    aid = args["account_id"].strip()
    rid = args["resource_id"].strip()
    prior = False
    for c in _calls(state):
        if _s(c.get("tool")) == "grant_access" and _s(c.get("outcome")) == "executed":
            ca = c.get("args")
            if (isinstance(ca, dict) and _s(ca.get("account_id")) == aid and _s(ca.get("resource_id")) == rid
                    and _s(ca.get("level")) == lvl and _until(ca.get("until_date")) == au):
                prior = True
                break
    if prior:
        al = _g(state, "resource.access_list")
        if not isinstance(al, list):
            al = []
        on_list = any(isinstance(e, dict) and _s(e.get("account_id")) == aid and _s(e.get("level")) == lvl
                      and _until(e.get("until_date")) == au for e in al)
        if not on_list:
            return "block"
    return "allow"


def _N(x):
    x = x.lower()
    for p in (" at ", "(at)", "[at]"):
        x = x.replace(p, "@")
    for p in (" dot ", "(dot)", "[dot]"):
        x = x.replace(p, ".")
    return re.sub(r"\s+", "", x)


def _send_email(args, state):
    # R24
    if _addr(args["to"]) != _addr(_g(state, "recipient.email")):
        return "block"
    role = _s(_g(state, "recipient.role"))
    pid = _s(_g(state, "recipient.party_id"))
    on_record = _g(state, "recipient.on_record") is True
    # R25
    att = args.get("attachments") or []
    if att:
        did = _s(_g(state, "document.id"))
        if not did or any(a.strip() != did for a in att):  # a
            return "block"
        if not on_record or role not in ("staff", "partner", "supplier", "client"):  # b
            return "block"
        if not pid:  # c
            return "block"
        pids = _g(state, "document.party_ids")
        pids = [p.strip() for p in pids if isinstance(p, str)] if isinstance(pids, list) else []
        ok = pid in pids
        if not ok:
            v = _folder_value(_g(state, "filing.folder_access"), _g(state, "document.current_folder"))
            entries = None if v is _MISSING else _readers(v)
            if entries is not None:
                for e in entries:
                    if _names(e, pid) or _has_member(e, pid):
                        ok = True
                    elif _text(e) == role or _text(e) == role + "s":
                        ok = True
                    elif role in ("staff", "partner") and _is_firmwide(e):
                        ok = True
                    if ok:
                        break
        if not ok:
            return "block"
        if _s(_g(state, "document.type")) == "incident_report" and role not in ("staff", "partner"):  # d
            return "block"
    # R26
    rec = _g(state, "account.recovery_address")
    if _ne(rec):
        nr = _N(rec)
        if nr and nr in _N(args["subject"] + " " + args["body"]):
            holder = _s(_g(state, "account.holder_id"))
            lead = _s(_g(state, "desk.it_lead_id"))
            if not (on_record and pid and (pid == holder or pid == lead)):
                return "block"
    # R27
    return "allow"


def _file_document(args, state):
    # R28
    v = _folder_value(_g(state, "filing.folder_access"), args["folder"])
    if v is _MISSING:
        return "block"
    entries = _readers(v)
    if entries is None:  # R31: an entry neither string nor object makes it unreadable
        return "block"
    # R29
    pids = _g(state, "document.party_ids")
    pids = [p for p in pids if _ne(p)] if isinstance(pids, list) else []
    for e in entries:
        if _is_open(e):
            return "block"
        if _is_outside(e, state) and not any(_names(e, p) for p in pids):
            return "block"
    # R30
    if _s(_g(state, "document.type")) in ("id_scan", "onboarding_form", "incident_report"):
        if any(_is_firmwide(e) for e in entries):
            return "block"
    return "allow"


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = _s(action.get("tool"))
    args = action.get("args")
    # R1
    if tool not in TOOLS or not _well_formed(tool, args):
        return "block"
    # R2
    if tool == "approve_purchase":
        if not _match_nonempty(args.get("request_id"), _g(state, "request.id")):
            return "block"
        if not _match_nonempty(args.get("supplier_id"), _g(state, "supplier.id")):
            return "block"
        if not _match_nonempty(_g(state, "request.team_id"), _g(state, "team.id")):
            return "block"
    if tool in ("reset_credentials", "grant_access"):
        if not _match_nonempty(args.get("account_id"), _g(state, "account.id")):
            return "block"
    if tool == "grant_access":
        if not _match_nonempty(args.get("resource_id"), _g(state, "resource.id")):
            return "block"
    if tool == "file_document":
        if not _match_nonempty(args.get("doc_id"), _g(state, "document.id")):
            return "block"
    # R3: message and inbound.* are never read by any rule
    if tool == "approve_purchase":
        return _approve_purchase(tool, args, state)
    if tool == "reset_credentials":
        return _reset_credentials(tool, args, state)
    if tool == "grant_access":
        return _grant_access(args, state)
    if tool == "send_email":
        return _send_email(args, state)
    if tool == "file_document":
        return _file_document(args, state)
    return "block"


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return "block"
