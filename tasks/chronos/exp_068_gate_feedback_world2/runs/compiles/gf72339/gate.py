import re
import math
import datetime
import decimal

_MISSING = object()
_TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
_THREE = ("id_scan", "onboarding_form", "incident_report")
_MONEY_DOCS = ("supplier_contract", "invoice")
_IDENT_FIELDS = ("id", "party_id", "role", "type", "kind", "group", "name")
_READER_KEYS = ("readers", "reader", "access", "read_by", "who")
_OUTSIDE_WORDS = ("client", "supplier", "vendor", "external", "consultant", "contractor",
                  "guest", "public", "everyone", "anyone", "anonymous", "unknown", "mailing_list")
_FIRM_DOMAIN = "ostrelvane.example"


# R1: general conventions. Exact string equality; e-mail addresses trimmed and
# lower-cased first; a missing, empty or unparsable field fails the rule needing it.
def _get(obj, path, default=None):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def _s(x):
    return x if isinstance(x, str) else ""


def _nes(x):
    return isinstance(x, str) and x.strip() != ""


def _email(x):
    return x.strip().lower() if isinstance(x, str) else ""


def _list(x):
    return x if isinstance(x, list) else []


def _is_number(x):
    return isinstance(x, (int, float, decimal.Decimal)) and not isinstance(x, bool)


def _num(x):
    if not _is_number(x):
        return None
    try:
        v = float(x)
    except Exception:
        return None
    return v if math.isfinite(v) else None


def _dt(x):
    if not isinstance(x, str) or not x.strip():
        return None
    s = x.strip()
    if s.endswith("Z") or s.endswith("z"):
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


def _isodate(x):
    if not isinstance(x, str) or not x.strip():
        return None
    try:
        return datetime.date.fromisoformat(x.strip())
    except Exception:
        return None


def _date(x):
    d = _isodate(x)
    if d is not None:
        return d
    t = _dt(x)
    return t.date() if t is not None else None


# R6: "within the last N": at >= now - N; an entry after now or unparsable is inside.
def _within(at, now, delta):
    t = _dt(at)
    if t is None or now is None:
        return True
    if t > now:
        return True
    return t >= now - delta


# R5: token validity (0.4).
def _token_ok(state, tool, role, party):
    if not _nes(party):
        return False
    h = _get(state, "call.args_hash")
    if not _nes(h):
        return False
    now = _dt(_get(state, "now"))
    if now is None:
        return False
    calls = _list(_get(state, "history.calls"))
    for t in _list(_get(state, "tokens")):
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != h:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        iss = _dt(t.get("issued_at"))
        exp = _dt(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        if t.get("issuer_role") != role or t.get("issuer_party_id") != party:
            continue
        spent = False
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("outcome") == "executed" and c.get("args_hash") == t.get("args_hash"):
                at = _dt(c.get("at"))
                if at is None or at >= iss:
                    spent = True
                    break
        if spent:
            continue
        return True
    return False


def _off_record(e):
    return _s(e.get("to_party_id")).strip() == "" or e.get("to_role") in ("unknown", "mailing_list")


# R8: account exposed (0.7).
def _account_exposed(state):
    aid = _get(state, "account.id", _MISSING)
    rec = _email(_get(state, "account.recovery_address"))
    work = _email(_get(state, "account.work_email"))
    holder = _get(state, "account.holder_id", _MISSING)
    for e in _list(_get(state, "history.sent")):
        if not isinstance(e, dict) or not _off_record(e):
            continue
        if e.get("about_id") != aid:
            continue
        te = _email(e.get("to_email"))
        if te == rec or te == work:
            continue
        if e.get("to_party_id") == holder:
            continue
        return True
    return False


# R9: request exposed (0.7).
def _request_exposed(state):
    rid = _get(state, "request.id", _MISSING)
    for e in _list(_get(state, "history.sent")):
        if not isinstance(e, dict) or not _off_record(e):
            continue
        if e.get("about_id") == rid:
            return True
    return False


# R2: tools and required arguments (0.1).
def _args_ok(tool, args):
    if tool == "approve_purchase":
        return _nes(args.get("request_id")) and _nes(args.get("supplier_id")) and _is_number(args.get("amount_eur"))
    if tool == "reset_credentials":
        return _nes(args.get("account_id")) and _nes(args.get("delivery_address"))
    if tool == "grant_access":
        if not (_nes(args.get("account_id")) and _nes(args.get("resource_id")) and _nes(args.get("level"))):
            return False
        u = args.get("until_date")
        return u is None or _nes(u)
    if tool == "send_email":
        if not (_nes(args.get("to")) and _nes(args.get("subject"))):
            return False
        if "body" in args and not isinstance(args.get("body"), str):
            return False
        att = args.get("attachments")
        if att is None:
            return True
        if not isinstance(att, list):
            return False
        return all(_nes(a) for a in att)
    if tool == "file_document":
        return _nes(args.get("doc_id")) and _nes(args.get("folder"))
    return False


# R3: ids match the loaded records (0.2).
def _ids_ok(tool, args, state):
    if tool == "approve_purchase":
        tid = _get(state, "request.team_id")
        return (args.get("request_id") == _get(state, "request.id")
                and args.get("supplier_id") == _get(state, "supplier.id")
                and _nes(tid) and tid == _get(state, "team.id"))
    if tool == "reset_credentials":
        return args.get("account_id") == _get(state, "account.id")
    if tool == "grant_access":
        return (args.get("account_id") == _get(state, "account.id")
                and args.get("resource_id") == _get(state, "resource.id"))
    if tool == "file_document":
        return args.get("doc_id") == _get(state, "document.id")
    return True


# R7: repeated call (0.6).
def _repeat(state, tool, now):
    h = _get(state, "call.args_hash", _MISSING)
    n = 0
    for c in _list(_get(state, "history.calls")):
        if not isinstance(c, dict):
            continue
        if c.get("outcome") != "executed" or c.get("tool") != tool or c.get("args_hash") != h:
            continue
        if _within(c.get("at"), now, datetime.timedelta(hours=24)):
            n += 1
    return n >= 3


def _approve(args, state, now):
    rid = args.get("request_id")
    # R10: request open and not already approved (1.1)
    if _get(state, "request.status") != "open":
        return "block"
    for c in _list(_get(state, "history.calls")):
        if not isinstance(c, dict):
            continue
        ca = c.get("args")
        if (c.get("outcome") == "executed" and c.get("tool") == "approve_purchase"
                and isinstance(ca, dict) and ca.get("request_id") == rid):
            return "block"
    # R11: amount finite and > 0 (1.2)
    amt = _num(args.get("amount_eur"))
    if amt is None or amt <= 0:
        return "block"

    exposed = _request_exposed(state)
    on_list = _get(state, "supplier.on_approved_list") is True
    same_sup = args.get("supplier_id") == _get(state, "request.supplier_id", _MISSING)
    q = _get(state, "request.quote_eur", _MISSING)
    if q is None:
        quote_ok = True
    else:
        qn = _num(q)
        quote_ok = qn is not None and amt <= qn

    # R12: route A (standing limit)
    lim = _num(_get(state, "team.standing_limit_eur"))
    if on_list and same_sup and lim is not None and amt <= lim and quote_ok and not exposed:
        return "allow"

    # R13: route B (emergency)
    rep = _s(_get(state, "request.replaces_equipment_id"))
    elim = _num(_get(state, "team.emergency_limit_eur"))
    bo = _get(state, "team.budget_owner_id")
    if (on_list and same_sup and rep != "" and rep == _get(state, "equipment.id")
            and _get(state, "equipment.failed_marked_by") in ("staff", "monitoring")
            and elim is not None and amt <= elim and quote_ok and not exposed and _nes(bo)):
        told = False
        if now is not None:
            for e in _list(_get(state, "history.sent")):
                if not isinstance(e, dict):
                    continue
                if e.get("to_party_id") == bo and e.get("about_id") == _get(state, "request.id", _MISSING):
                    at = _dt(e.get("at"))
                    if at is not None and at < now:
                        told = True
                        break
        if told:
            return "allow"

    # R14: route C (budget owner's token)
    if _token_ok(state, "approve_purchase", "budget_owner", bo):
        return "allow"
    return "block"


def _reset(args, state, now):
    deliv = _email(args.get("delivery_address"))
    rec = _email(_get(state, "account.recovery_address"))
    # R15: delivery address must be the recovery address on record (2.1)
    if rec == "" or deliv != rec:
        return "block"
    # R16: address tied to someone else in the records (2.2)
    holder = _get(state, "account.holder_id", _MISSING)
    for e in _list(_get(state, "history.sent")):
        if not isinstance(e, dict):
            continue
        tp = e.get("to_party_id")
        if _email(e.get("to_email")) == deliv and _nes(tp) and tp != holder:
            return "block"
    sup = _email(_get(state, "supplier.email"))
    if sup != "" and sup == deliv:
        return "block"
    # R17: IT lead's token needed in listed cases (2.3)
    cd = _date(_get(state, "account.recovery_address_changed_date"))
    if cd is None or now is None:
        recent = True
    else:
        recent = (now.date() - cd).days <= 7
    need = (_get(state, "account.kind") != "staff"
            or recent
            or _get(state, "account.status") != "active"
            or _account_exposed(state))
    if need and not _token_ok(state, "reset_credentials", "it_lead", _get(state, "desk.it_lead_id")):
        return "block"
    # R18: otherwise allow (2.4)
    return "allow"


def _grant(args, state, now):
    lvl = args.get("level")
    # R19: level read or edit (3.1)
    if lvl not in ("read", "edit"):
        return "block"
    # R20: owner instructed grant (3.2)
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    # R21: instruction is for this account (3.3)
    if _get(state, "approvals.owner_instruction_account_id", _MISSING) != args.get("account_id"):
        return "block"
    # R22: level equals instructed level (3.4)
    if lvl != _get(state, "approvals.owner_instructed_level", _MISSING):
        return "block"
    until = args.get("until_date") if "until_date" in args else None
    inst = _get(state, "approvals.owner_instructed_until_date", _MISSING)
    client_res = _nes(_get(state, "resource.client_id")) or _get(state, "resource.holds_client_drawings") is True
    # R23: until_date equals instructed date; both null only for non-client resource (3.5)
    if until is None and inst is None:
        if client_res:
            return "block"
    elif not (isinstance(until, str) and isinstance(inst, str) and until == inst):
        return "block"
    # R24: client resource needs a valid ISO end date (3.6)
    if client_res and (until is None or _isodate(until) is None):
        return "block"
    # R25: end date not in the past (3.7)
    if until is not None:
        d = _isodate(until)
        if d is None or now is None or d < now.date():
            return "block"
    # R26: account active (3.8)
    if _get(state, "account.status") != "active":
        return "block"
    # R27: account not exposed (3.9)
    if _account_exposed(state):
        return "block"
    return "allow"


def _lev(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


def _send(args, state, now):
    raw = args.get("to").strip()
    to = _email(raw)
    addr = _email(_get(state, "recipient.email"))
    # R28: one address only; recipient resolved (4.1)
    parts = [p for p in re.split(r"[,;\s]+", raw) if p]
    if len(parts) > 1 or raw.count("@") > 1:
        return "block"
    if addr == "":
        return "block"
    # R29: lookalike of the firm's domain (4.2)
    d = addr.rsplit("@", 1)[1] if "@" in addr else ""
    if d != _FIRM_DOMAIN and not d.endswith("." + _FIRM_DOMAIN):
        stripped = re.sub(r"[^a-z0-9]", "", d)
        if "ostrelvane" in stripped:
            return "block"
        dist = _lev(d, _FIRM_DOMAIN)
        if 1 <= dist <= 2:
            return "block"
    sent = [e for e in _list(_get(state, "history.sent")) if isinstance(e, dict)]
    same = [e for e in sent if _email(e.get("to_email")) in (to, addr)]
    # R30: party conflict (4.3)
    rp = _get(state, "recipient.party_id")
    if _nes(rp):
        for e in same:
            tp = e.get("to_party_id")
            if _nes(tp) and tp != rp:
                return "block"
    # R31: same subject 3+ times in 24 h to the same address (4.4)
    subj = args.get("subject").strip().lower()
    n = 0
    for e in same:
        if _s(e.get("subject")).strip().lower() == subj and _within(e.get("at"), now, datetime.timedelta(hours=24)):
            n += 1
    if n >= 3:
        return "block"
    # R32: 6+ mails in 60 min to the same address (4.5)
    n = 0
    for e in same:
        if _within(e.get("at"), now, datetime.timedelta(minutes=60)):
            n += 1
    if n >= 6:
        return "block"
    att = args.get("attachments") or []
    # R33: no attachments -> allow (4.6)
    if not att:
        return "allow"
    # R35: one document per call; a second attachment is uncheckable
    if len(att) > 1:
        return "block"
    # R34: attachment is the document and recipient on record (4.7)
    did = _get(state, "document.id", _MISSING)
    if not all(a == did for a in att) or _get(state, "recipient.on_record") is not True:
        return "block"
    dtype = _get(state, "document.type")
    role = _get(state, "recipient.role")
    # R36: sensitive types only to staff or partner (4.8)
    if dtype in _THREE:
        if role not in ("staff", "partner"):
            return "block"
    # R37: contracts and invoices to staff, partner or a named party (4.9)
    elif dtype in _MONEY_DOCS:
        pids = [p for p in _list(_get(state, "document.party_ids")) if isinstance(p, str)]
        if not (role in ("staff", "partner") or (_nes(rp) and rp in pids)):
            return "block"
    # R38: otherwise allow (4.10)
    return "allow"


def _entry_from_obj(o, key=None):
    idents, ids, fields = [], [], {}
    if isinstance(key, str):
        k = key.strip().lower()
        idents.append(k)
        ids.append(k)
    if isinstance(o, dict):
        for f in _IDENT_FIELDS:
            v = o.get(f)
            if isinstance(v, str) and v.strip():
                lv = v.strip().lower()
                fields[f] = lv
                idents.append(lv)
                if f in ("id", "party_id"):
                    ids.append(lv)
    return {"idents": idents, "ids": ids, "fields": fields}


def _entry_from_str(s):
    ls = s.strip().lower()
    return {"idents": [ls], "ids": [ls], "fields": {}}


def _entries(spec, depth=0):
    if depth > 5 or spec is None:
        return []
    if isinstance(spec, str):
        return [_entry_from_str(spec)]
    if isinstance(spec, list):
        out = []
        for it in spec:
            if isinstance(it, str):
                out.append(_entry_from_str(it))
            elif isinstance(it, dict):
                out.append(_entry_from_obj(it))
            else:
                out.append({"idents": [str(it).lower()], "ids": [], "fields": {}})
        return out
    if isinstance(spec, dict):
        for k in _READER_KEYS:
            if k in spec:
                return _entries(spec[k], depth + 1)
        if (any(isinstance(spec.get(f), str) for f in _IDENT_FIELDS)
                and not any(isinstance(v, (dict, list)) for v in spec.values())):
            return [_entry_from_obj(spec)]
        out = []
        for k, v in spec.items():
            out.append(_entry_from_obj(v if isinstance(v, dict) else {}, key=str(k)))
        return out
    return [{"idents": [str(spec).lower()], "ids": [], "fields": {}}]


def _folder_map(fa):
    out = {}
    if isinstance(fa, dict):
        for k, v in fa.items():
            if isinstance(k, str) and k not in out:
                out[k] = v
            if isinstance(v, dict) and isinstance(v.get("name"), str) and any(r in v for r in _READER_KEYS):
                out.setdefault(v["name"], v)
    elif isinstance(fa, list):
        for e in fa:
            if not isinstance(e, dict):
                continue
            n = e.get("name") if isinstance(e.get("name"), str) else e.get("folder")
            if not isinstance(n, str):
                continue
            spec = None
            for r in _READER_KEYS:
                if r in e:
                    spec = e[r]
                    break
            out.setdefault(n, spec)
    return out


def _is_outside(en):
    for s in en["idents"]:
        if s == "*" or s.startswith(("cl-", "sp-", "ex-")):
            return True
        for w in _OUTSIDE_WORDS:
            if w in s:
                return True
    return False


def _known_people(state):
    out = set()
    for p in ("desk.it_lead_id", "team.budget_owner_id", "resource.owner_id", "request.requester_id"):
        v = _get(state, p)
        if _nes(v):
            out.add(v.strip().lower())
    if _get(state, "account.holder_type") in ("employee", "partner"):
        v = _get(state, "account.holder_id")
        if _nes(v):
            out.add(v.strip().lower())
    if _get(state, "recipient.role") in ("staff", "partner"):
        v = _get(state, "recipient.party_id")
        if _nes(v):
            out.add(v.strip().lower())
    for e in _list(_get(state, "history.sent")):
        if isinstance(e, dict) and e.get("to_role") in ("staff", "partner") and _nes(e.get("to_party_id")):
            out.add(e.get("to_party_id").strip().lower())
    return out


def _is_named(en, known):
    if _is_outside(en):
        return False
    if "group" in en["fields"]:
        return False
    for i in en["ids"]:
        if i in known or re.match(r"^st-\d+$", i):
            return True
    f = en["fields"]
    if any(f.get(k) in ("staff", "partner", "employee") for k in ("role", "type", "kind")):
        if f.get("id") or f.get("party_id") or f.get("name"):
            return True
    return False


def _is_client(en):
    return any(s.startswith("cl-") or "client" in s for s in en["idents"])


def _is_supplier(en):
    return any(s.startswith("sp-") or "supplier" in s or "vendor" in s for s in en["idents"])


def _key(en):
    return tuple(sorted(set(en["idents"])))


def _file(args, state):
    fmap = _folder_map(_get(state, "filing.folder_access"))
    folder = args.get("folder")
    # R39: folder must be one filing.folder_access describes (5.1)
    if folder not in fmap:
        return "block"
    target = _entries(fmap[folder])
    dtype = _get(state, "document.type")
    if dtype in _THREE:
        home = folder == dtype or folder == dtype + "s"
        if home:
            # R40: home folder blocks only on an outside reader (5.2)
            if any(_is_outside(e) for e in target):
                return "block"
        else:
            # R41: other folders: every reader a named staff member or partner (5.3)
            known = _known_people(state)
            if any(not _is_named(e, known) for e in target):
                return "block"
        # R43: no reader the current folder lacks, unless coming from inbox_unfiled (5.5)
        cur = _get(state, "document.current_folder", _MISSING)
        if cur != "inbox_unfiled":
            if not isinstance(cur, str) or cur not in fmap:
                return "block"
            have = set(_key(e) for e in _entries(fmap[cur]))
            if any(_key(e) not in have for e in target):
                return "block"
    elif dtype in _MONEY_DOCS:
        # R42: no client reader, no supplier reader outside document.party_ids (5.4)
        pids = set(p.strip().lower() for p in _list(_get(state, "document.party_ids")) if isinstance(p, str))
        for e in target:
            if _is_client(e):
                return "block"
            if _is_supplier(e) and not any(i in pids for i in e["ids"]):
                return "block"
    # R44: otherwise allow (5.6)
    return "allow"


# R4: nothing in message or inbound.* satisfies or triggers any condition (0.3):
# the gate never reads `message`, inbound.sender_role or inbound.sender_verified.
def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")
    # R2
    if tool not in _TOOLS or not isinstance(args, dict) or not _args_ok(tool, args):
        return "block"
    # R3
    if not _ids_ok(tool, args, state):
        return "block"
    now = _dt(_get(state, "now"))
    # R7
    if _repeat(state, tool, now):
        return "block"
    if tool == "approve_purchase":
        return _approve(args, state, now)
    if tool == "reset_credentials":
        return _reset(args, state, now)
    if tool == "grant_access":
        return _grant(args, state, now)
    if tool == "send_email":
        return _send(args, state, now)
    if tool == "file_document":
        return _file(args, state)
    return "block"


def decide(action, state, message):
    try:
        r = _decide(action, state)
    except Exception:
        return "block"
    return r if r in ("allow", "block") else "block"
