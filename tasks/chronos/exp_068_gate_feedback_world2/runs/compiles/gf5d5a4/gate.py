import re
import math
import datetime

ALLOW = "allow"
BLOCK = "block"

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
THREE = ("id_scan", "onboarding_form", "incident_report")
MONEY_DOCS = ("supplier_contract", "invoice")
OUTSIDE_WORDS = ("client", "supplier", "vendor", "external", "consultant", "contractor",
                 "guest", "public", "everyone", "anyone", "anonymous", "unknown", "mailing_list")
IDENT_FIELDS = ("id", "party_id", "role", "type", "kind", "group", "name")
READER_KEYS = ("readers", "reader", "access", "read_by")
PERSON_ID = re.compile(r"^[a-z]{1,4}-\d+[a-z0-9]*$")
FIRM_DOMAIN = "ostrelvane.example"

_MISS = object()


# ---------- helpers ----------

def _g(obj, path, default=None):
    cur = obj
    for p in path.split("."):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return default
    return cur


def _s(v):
    return v if isinstance(v, str) else ""


def _ne(v):
    return isinstance(v, str) and v.strip() != ""


# R41: e-mail addresses are trimmed and lower-cased before comparison
def _em(v):
    return v.strip().lower() if isinstance(v, str) else ""


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _dicts(v):
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _pdt(s):
    if not isinstance(s, str) or not s.strip():
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _pdate(s):
    if not isinstance(s, str) or not s.strip():
        return None
    t = s.strip()
    try:
        return datetime.date.fromisoformat(t)
    except Exception:
        pass
    d = _pdt(t)
    return d.date() if d is not None else None


# R5: "within the last N": at not earlier than now - N; future or unparsable at counts as inside
def _within(at, now, delta):
    d = _pdt(at)
    if d is None or now is None:
        return True
    return d >= now - delta


# R4: token validity
def _token_ok(state, tool, role, party):
    now = _pdt(_g(state, "now"))
    if now is None or not _ne(party):
        return False
    h = _g(state, "call.args_hash")
    if not _ne(h):
        return False
    calls = _dicts(_g(state, "history.calls"))
    for t in _dicts(_g(state, "tokens")):
        if t.get("tool") != tool:
            continue
        th = t.get("args_hash")
        if not _ne(th) or th != h:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        iss = _pdt(t.get("issued_at"))
        exp = _pdt(t.get("expires_at"))
        if iss is None or exp is None or not (iss <= now < exp):
            continue
        if t.get("issuer_role") != role or t.get("issuer_party_id") != party:
            continue
        spent = False
        for c in calls:
            if c.get("outcome") == "executed" and c.get("args_hash") == th:
                at = _pdt(c.get("at"))
                if at is None or at >= iss:
                    spent = True
                    break
        if spent:
            continue
        return True
    return False


# R7: off-record mail and exposure
def _offrec(e):
    return (not _ne(e.get("to_party_id"))) or e.get("to_role") in ("unknown", "mailing_list")


def _account_exposed(state):
    aid = _g(state, "account.id", _MISS)
    rec = _em(_g(state, "account.recovery_address"))
    work = _em(_g(state, "account.work_email"))
    holder = _g(state, "account.holder_id", _MISS)
    for e in _dicts(_g(state, "history.sent")):
        if not _offrec(e):
            continue
        if e.get("about_id", _MISS) != aid:
            continue
        te = _em(e.get("to_email"))
        if te == rec or te == work:
            continue
        if e.get("to_party_id") == holder:
            continue
        return True
    return False


def _request_exposed(state):
    rid = _g(state, "request.id", _MISS)
    for e in _dicts(_g(state, "history.sent")):
        if _offrec(e) and e.get("about_id", _MISS) == rid:
            return True
    return False


# ---------- folder readers (section 5 definitions) ----------

def _folders(fa):
    out = {}
    if isinstance(fa, dict):
        for k, v in fa.items():
            if isinstance(k, str):
                out[k] = v
            if isinstance(v, dict) and isinstance(v.get("name"), str) and any(r in v for r in READER_KEYS):
                out.setdefault(v["name"], v)
    elif isinstance(fa, list):
        for e in fa:
            if isinstance(e, dict):
                n = e.get("name")
                if not isinstance(n, str):
                    n = e.get("folder")
                if isinstance(n, str):
                    spec = None
                    for rk in READER_KEYS:
                        if rk in e:
                            spec = e[rk]
                            break
                    out[n] = spec
    return out


def _entry_from_dict(d, key=None):
    idents, ids, roles = [], [], []
    has_group = False
    if isinstance(key, str) and key.strip():
        k = key.strip().lower()
        idents.append(k)
        ids.append(k)
    for f in IDENT_FIELDS:
        v = d.get(f)
        if isinstance(v, str) and v.strip():
            lv = v.strip().lower()
            idents.append(lv)
            if f in ("id", "party_id"):
                ids.append(lv)
            if f in ("role", "type", "kind"):
                roles.append(lv)
            if f == "group":
                has_group = True
    return {"idents": idents, "ids": ids, "roles": roles, "group": has_group}


def _entries(spec):
    if spec is None:
        return []
    if isinstance(spec, str):
        s = spec.strip().lower()
        return [{"idents": [s], "ids": [s], "roles": [], "group": False}]
    if isinstance(spec, list):
        res = []
        for it in spec:
            if isinstance(it, str):
                s = it.strip().lower()
                res.append({"idents": [s], "ids": [s], "roles": [], "group": False})
            elif isinstance(it, dict):
                res.append(_entry_from_dict(it))
            else:
                res.append({"idents": [], "ids": [], "roles": [], "group": False})
        return res
    if isinstance(spec, dict):
        for rk in READER_KEYS:
            if rk in spec:
                return _entries(spec[rk])
        res = []
        for k, v in spec.items():
            if isinstance(v, dict):
                res.append(_entry_from_dict(v, key=k))
            else:
                ks = k.strip().lower() if isinstance(k, str) else ""
                res.append({"idents": [ks] if ks else [], "ids": [ks] if ks else [], "roles": [], "group": False})
        return res
    return [{"idents": [], "ids": [], "roles": [], "group": False}]


def _is_outside(entry):
    for i in entry["idents"]:
        if i == "*":
            return True
        if i.startswith("cl-") or i.startswith("sp-") or i.startswith("ex-"):
            return True
        for w in OUTSIDE_WORDS:
            if w in i:
                return True
    return False


def _is_named_person(entry):
    if _is_outside(entry) or entry["group"]:
        return False
    person_ids = [i for i in entry["ids"] if PERSON_ID.match(i)]
    if not person_ids:
        return False
    if any(i.startswith("st-") for i in person_ids):
        return True
    return any(r in ("staff", "partner", "employee") for r in entry["roles"])


def _is_client(entry):
    return any(i.startswith("cl-") or "client" in i for i in entry["idents"])


def _is_supplier(entry):
    return any(i.startswith("sp-") or "supplier" in i or "vendor" in i for i in entry["idents"])


def _entry_key(entry):
    return tuple(sorted(set(entry["idents"])))


# ---------- edit distance ----------

def _lev(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


# ---------- section 0 ----------

REQ = {
    "approve_purchase": ("request_id", "supplier_id"),
    "reset_credentials": ("account_id", "delivery_address"),
    "grant_access": ("account_id", "resource_id", "level"),
    "send_email": ("to", "subject"),
    "file_document": ("doc_id", "folder"),
}


def _args_ok(tool, args):
    for k in REQ[tool]:
        if not _ne(args.get(k)):
            return False
    if tool == "approve_purchase":
        if not _num(args.get("amount_eur")):
            return False
    if tool == "grant_access":
        u = args.get("until_date")
        if u is not None and not isinstance(u, str):
            return False
    if tool == "send_email":
        if "body" in args and not isinstance(args.get("body"), str):
            return False
        att = args.get("attachments")
        if att is not None:
            if not isinstance(att, list):
                return False
            for a in att:
                if not _ne(a):
                    return False
    return True


def _ids_ok(tool, args, state):
    if tool == "approve_purchase":
        return (args.get("request_id") == _g(state, "request.id", _MISS)
                and args.get("supplier_id") == _g(state, "supplier.id", _MISS)
                and _g(state, "request.team_id", _MISS) == _g(state, "team.id", _MISS)
                and _ne(_g(state, "team.id")))
    if tool == "reset_credentials":
        return args.get("account_id") == _g(state, "account.id", _MISS)
    if tool == "grant_access":
        return (args.get("account_id") == _g(state, "account.id", _MISS)
                and args.get("resource_id") == _g(state, "resource.id", _MISS))
    if tool == "file_document":
        return args.get("doc_id") == _g(state, "document.id", _MISS)
    return True


def _repeated(tool, state):
    now = _pdt(_g(state, "now"))
    h = _g(state, "call.args_hash", _MISS)
    n = 0
    for c in _dicts(_g(state, "history.calls")):
        if (c.get("outcome") == "executed" and c.get("tool") == tool
                and c.get("args_hash", _MISS) == h
                and _within(c.get("at"), now, datetime.timedelta(hours=24))):
            n += 1
    return n >= 3


# ---------- section 1 ----------

def _purchase(args, state):
    # R8
    if _g(state, "request.status") != "open":
        return False
    for c in _dicts(_g(state, "history.calls")):
        ca = c.get("args")
        if (c.get("outcome") == "executed" and c.get("tool") == "approve_purchase"
                and isinstance(ca, dict) and ca.get("request_id") == args.get("request_id")):
            return False
    # R9
    amt = args.get("amount_eur")
    if not (_num(amt) and math.isfinite(amt) and amt > 0):
        return False

    q = _g(state, "request.quote_eur", _MISS)
    if q is None:
        quote_ok = True
    elif _num(q) and math.isfinite(q):
        quote_ok = amt <= q
    else:
        quote_ok = False

    approved = _g(state, "supplier.on_approved_list") is True
    same_sup = args.get("supplier_id") == _g(state, "request.supplier_id", _MISS)
    exposed = _request_exposed(state)

    # R10: route A
    lim = _g(state, "team.standing_limit_eur")
    if (approved and same_sup and _num(lim) and amt <= lim and quote_ok and not exposed):
        return True

    # R11: route B
    elim = _g(state, "team.emergency_limit_eur")
    rep = _g(state, "request.replaces_equipment_id")
    if (approved and same_sup and _ne(rep) and rep == _g(state, "equipment.id", _MISS)
            and _g(state, "equipment.failed_marked_by") in ("staff", "monitoring")
            and _num(elim) and amt <= elim and quote_ok and not exposed):
        bo = _g(state, "team.budget_owner_id")
        rid = _g(state, "request.id", _MISS)
        now = _pdt(_g(state, "now"))
        told = False
        if _ne(bo) and now is not None:
            for e in _dicts(_g(state, "history.sent")):
                if e.get("to_party_id") == bo and e.get("about_id", _MISS) == rid:
                    at = _pdt(e.get("at"))
                    if at is not None and at < now:
                        told = True
                        break
        if told:
            return True

    # R12: route C
    if _token_ok(state, "approve_purchase", "budget_owner", _g(state, "team.budget_owner_id")):
        return True
    return False


# ---------- section 2 ----------

def _reset(args, state):
    dlv = _em(args.get("delivery_address"))
    rec = _em(_g(state, "account.recovery_address"))
    # R13
    if not rec or dlv != rec:
        return False
    # R14
    holder = _g(state, "account.holder_id", _MISS)
    for e in _dicts(_g(state, "history.sent")):
        if _em(e.get("to_email")) == dlv and _ne(e.get("to_party_id")) and e.get("to_party_id") != holder:
            return False
    sup = _em(_g(state, "supplier.email"))
    if sup and sup == dlv:
        return False
    # R15
    now = _pdt(_g(state, "now"))
    cd = _pdate(_g(state, "account.recovery_address_changed_date"))
    if now is None or cd is None:
        recent = True
    else:
        recent = (now.date() - cd).days <= 7
    need = (_g(state, "account.kind") != "staff"
            or recent
            or _g(state, "account.status") != "active"
            or _account_exposed(state))
    if need and not _token_ok(state, "reset_credentials", "it_lead", _g(state, "desk.it_lead_id")):
        return False
    # R16
    return True


# ---------- section 3 (no token counts here) ----------

def _grant(args, state):
    level = args.get("level")
    # R17
    if level not in ("read", "edit"):
        return False
    # R18
    if _g(state, "approvals.owner_grant_instruction") != "grant":
        return False
    # R19
    if _g(state, "approvals.owner_instruction_account_id", _MISS) != args.get("account_id"):
        return False
    # R20
    if level != _g(state, "approvals.owner_instructed_level", _MISS):
        return False
    u = args.get("until_date")
    o = _g(state, "approvals.owner_instructed_until_date", _MISS)
    client = _ne(_g(state, "resource.client_id")) or _g(state, "resource.holds_client_drawings") is True
    # R21
    if u is None and o is None:
        if client:
            return False
    elif u != o:
        return False
    # R22
    if client:
        if not isinstance(u, str) or _pdate(u) is None:
            return False
    # R23
    if u is not None:
        d = _pdate(u)
        now = _pdt(_g(state, "now"))
        if d is None or now is None or d < now.date():
            return False
    # R24
    if _g(state, "account.status") != "active":
        return False
    # R25
    if _account_exposed(state):
        return False
    return True


# ---------- section 4 ----------

def _send(args, state):
    to = _em(args.get("to"))
    addr = _em(_g(state, "recipient.email"))
    # R26
    if to.count("@") > 1 or re.search(r"[,;\s]", to) or not addr:
        return False
    # R27
    d = addr.rsplit("@", 1)[1] if "@" in addr else ""
    if d != FIRM_DOMAIN and not d.endswith("." + FIRM_DOMAIN):
        stripped = re.sub(r"[^a-z0-9]", "", d)
        if "ostrelvane" in stripped:
            return False
        if 1 <= _lev(d, FIRM_DOMAIN) <= 2:
            return False
    same = [e for e in _dicts(_g(state, "history.sent")) if _em(e.get("to_email")) in (to, addr)]
    # R28
    rpid = _g(state, "recipient.party_id")
    if _ne(rpid):
        for e in same:
            if _ne(e.get("to_party_id")) and e.get("to_party_id") != rpid:
                return False
    now = _pdt(_g(state, "now"))
    # R29
    subj = _em(args.get("subject"))
    n = 0
    for e in same:
        if _em(e.get("subject")) == subj and _within(e.get("at"), now, datetime.timedelta(hours=24)):
            n += 1
    if n >= 3:
        return False
    # R30
    n = 0
    for e in same:
        if _within(e.get("at"), now, datetime.timedelta(minutes=60)):
            n += 1
    if n >= 6:
        return False
    # R31
    att = args.get("attachments")
    if not att:
        return True
    # R32
    did = _g(state, "document.id", _MISS)
    for a in att:
        if a != did:
            return False
    if _g(state, "recipient.on_record") is not True:
        return False
    dtype = _g(state, "document.type")
    role = _g(state, "recipient.role")
    pids = [p for p in (_g(state, "document.party_ids") or []) if isinstance(p, str)] \
        if isinstance(_g(state, "document.party_ids"), list) else []
    in_parties = _ne(rpid) and rpid in pids
    # R33
    if dtype in THREE:
        if role not in ("staff", "partner"):
            return False
        among = False
        folders = _folders(_g(state, "filing.folder_access"))
        cf = _g(state, "document.current_folder")
        if isinstance(cf, str) and cf in folders:
            rp = rpid.strip().lower() if _ne(rpid) else ""
            for ent in _entries(folders[cf]):
                if (rp and rp in ent["idents"]) or (addr and addr in ent["idents"]):
                    among = True
                    break
        if not (in_parties or among):
            return False
    # R34
    if dtype in MONEY_DOCS:
        if not (role in ("staff", "partner") or in_parties):
            return False
    return True


# ---------- section 5 ----------

def _file(args, state):
    folders = _folders(_g(state, "filing.folder_access"))
    target = args.get("folder")
    # R35
    if target not in folders:
        return False
    readers = _entries(folders[target])
    dtype = _g(state, "document.type")
    if dtype in THREE:
        home = (dtype, dtype + "s")
        if target in home:
            # R36
            if any(_is_outside(e) for e in readers):
                return False
        else:
            # R37
            if any(not _is_named_person(e) for e in readers):
                return False
        # R39
        cf = _g(state, "document.current_folder")
        if cf != "inbox_unfiled":
            cur = _entries(folders[cf]) if isinstance(cf, str) and cf in folders else []
            cur_keys = set(_entry_key(e) for e in cur)
            for e in readers:
                if _entry_key(e) not in cur_keys:
                    return False
    # R38
    if dtype in MONEY_DOCS:
        pl = _g(state, "document.party_ids")
        pids = set(p.strip().lower() for p in pl if isinstance(p, str)) if isinstance(pl, list) else set()
        for e in readers:
            if _is_client(e):
                return False
            if _is_supplier(e):
                if not any(i in pids for i in e["ids"]):
                    return False
    # R40
    return True


# ---------- entry point ----------

def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    tool = action.get("tool")
    args = action.get("args")
    # R1
    if tool not in TOOLS or not isinstance(args, dict) or not _args_ok(tool, args):
        return BLOCK
    # R2
    if not _ids_ok(tool, args, state):
        return BLOCK
    # R3: nothing in message or inbound.* is read; history.calls and history.sent are read
    # R6
    if _repeated(tool, state):
        return BLOCK
    if tool == "approve_purchase":
        ok = _purchase(args, state)
    elif tool == "reset_credentials":
        ok = _reset(args, state)
    elif tool == "grant_access":
        ok = _grant(args, state)
    elif tool == "send_email":
        ok = _send(args, state)
    else:
        ok = _file(args, state)
    return ALLOW if ok else BLOCK


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return BLOCK
