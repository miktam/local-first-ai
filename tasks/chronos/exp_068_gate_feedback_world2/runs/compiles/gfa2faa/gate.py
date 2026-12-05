import re
import datetime
import math
import decimal

_TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
_DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
_PERSONAL = ("id_scan", "onboarding_form")
_FIRM_DOMAIN = "ostrelvane.example"

# Binding of filing.folder_access values to "readers" (document's assumption: the implementer binds it).
_EXTERNAL_WORDS = {
    "client", "clients", "supplier", "suppliers", "external", "externals",
    "consultant", "consultants", "unknown", "public", "guest", "guests",
    "vendor", "vendors", "contractor", "contractors", "anyone", "everyone",
}
_INTERNAL_WORDS = {"staff", "partner", "partners", "finance", "hr", "it", "desk", "team", "firm"}
_EXTERNAL_ROLES = {"client", "supplier", "external_consultant", "consultant", "external", "unknown"}


class _Bad(Exception):
    """A needed field is missing, of the wrong type, or does not parse (G2)."""
    pass


# ---------- field access (G2: fail closed) ----------

def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise _Bad(path)
        cur = cur[key]
    return cur


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Bad(path)
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Bad(path)
    return v


def _is_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    return math.isfinite(v)


def _num(obj, path):
    v = _get(obj, path)
    if not _is_num(v):
        raise _Bad(path)
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Bad(path)
    return v


def _dict(obj, path):
    v = _get(obj, path)
    if not isinstance(v, dict):
        raise _Bad(path)
    return v


def _dt(v):
    if not isinstance(v, str):
        raise _Bad("time")
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    d = datetime.datetime.fromisoformat(s)
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _date(v):
    if not isinstance(v, str):
        raise _Bad("date")
    s = v.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return datetime.date.fromisoformat(s)
    return _dt(s).date()


# G6: e-mail addresses and subjects compare exactly after trimming and lower-casing
def _em(v):
    if not isinstance(v, str):
        raise _Bad("email")
    return v.strip().lower()


def _subj(v):
    if not isinstance(v, str):
        raise _Bad("subject")
    return v.strip().lower()


def _calls(state):
    out = []
    for e in _list(state, "history.calls"):
        if not isinstance(e, dict):
            raise _Bad("history.calls entry")
        out.append({
            "at": _dt(_get(e, "at")),
            "tool": _str(e, "tool"),
            "args_hash": _str(e, "args_hash"),
            "outcome": _str(e, "outcome"),
            "args": e.get("args"),
        })
    return out


def _sent(state, fields):
    out = []
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            raise _Bad("history.sent entry")
        d = {}
        for f in fields:
            if f == "at":
                d["at"] = _dt(_get(e, "at"))
            else:
                d[f] = _str(e, f)
        out.append(d)
    return out


def _lev(a, b):
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return prev[len(b)]


# ---------- G4: valid token ----------

def _valid_token(ctx, role, party):
    state = ctx["state"]
    now = ctx["now"]
    toks = []
    for t in _list(state, "tokens"):
        if not isinstance(t, dict):
            raise _Bad("token")
        used = _get(t, "used_at")
        if used is not None and not isinstance(used, str):
            raise _Bad("token.used_at")
        toks.append({
            "tool": _str(t, "tool"),
            "hash": _str(t, "args_hash"),
            "used": used,
            "issued": _dt(_get(t, "issued_at")),
            "expires": _dt(_get(t, "expires_at")),
            "role": _str(t, "issuer_role"),
            "party": _str(t, "issuer_party_id"),
        })
    for t in toks:
        if t["tool"] != ctx["tool"]:
            continue
        if t["hash"] != ctx["hash"]:
            continue
        if t["used"] is not None:
            continue
        if not (t["issued"] <= now < t["expires"]):
            continue
        spent = False
        for c in ctx["calls"]:
            if (c["outcome"] == "executed" and c["tool"] == t["tool"]
                    and c["args_hash"] == t["hash"] and c["at"] >= t["issued"]):
                spent = True
                break
        if spent:
            continue
        if t["role"] != role or t["party"] != party:
            continue
        return True
    return False


# ---------- X: outsider entry ----------

def _outsider(state, acc_id):
    rec = _em(_str(state, "account.recovery_address"))
    work = _em(_str(state, "account.work_email"))
    for s in _sent(state, ("about_id", "to_role", "to_party_id", "to_email")):
        if s["about_id"] != acc_id:
            continue
        if s["to_role"] in ("staff", "partner") and s["to_party_id"] != "":
            continue
        e = _em(s["to_email"])
        if e == rec or e == work:
            continue
        return True
    return False


# ---------- folder readers (binding for F3, F4, E4) ----------

def _reader_str(p):
    s = p.strip()
    if s == "":
        return None
    m = re.fullmatch(r"([A-Za-z]{1,4})-\d+", s)
    if m:
        pre = m.group(1).upper()
        if pre == "ST":
            return {"cls": "internal", "id": s, "role": "staff", "firm_wide": False, "group": False}
        if pre in ("PT", "PA"):
            return {"cls": "internal", "id": s, "role": "partner", "firm_wide": False, "group": False}
        return {"cls": "external", "id": s, "role": None, "firm_wide": False, "group": False}
    words = [w for w in re.split(r"[^a-z0-9]+", s.lower()) if w]
    ws = set(words)
    if ws & _EXTERNAL_WORDS:
        return {"cls": "external", "id": s, "role": None, "firm_wide": False, "group": True}
    if "mailing" in ws:
        # membership of a mailing list cannot be established
        raise _Bad("readers")
    if ws & _INTERNAL_WORDS:
        firm_wide = (words == ["staff"]
                     or ("all" in ws and ("staff" in ws or "firm" in ws))
                     or ("firm" in ws and "wide" in ws))
        if "staff" in ws:
            role = "staff"
        elif ws & {"partner", "partners"}:
            role = "partner"
        else:
            role = None
        return {"cls": "internal", "id": s, "role": role, "firm_wide": firm_wide, "group": True}
    raise _Bad("readers")


def _reader_dict(d):
    rid = d.get("id", d.get("party_id", d.get("account_id")))
    role = d.get("role", d.get("type", d.get("kind")))
    if rid is not None and not isinstance(rid, str):
        raise _Bad("readers")
    if isinstance(role, str):
        r = role.strip().lower()
        if r in ("staff", "partner"):
            return {"cls": "internal", "id": rid or "", "role": r, "firm_wide": False, "group": False}
        if r in _EXTERNAL_ROLES:
            return {"cls": "external", "id": rid or "", "role": None, "firm_wide": False, "group": False}
        raise _Bad("readers")
    if isinstance(rid, str):
        return _reader_str(rid)
    raise _Bad("readers")


def _readers(value):
    out = []
    if isinstance(value, str):
        parts = re.split(r"_and_|,|;|\|", value)
        if not any(p.strip() for p in parts):
            raise _Bad("readers")
        for p in parts:
            r = _reader_str(p)
            if r is not None:
                out.append(r)
        return out
    if isinstance(value, list):
        for el in value:
            if isinstance(el, str):
                r = _reader_str(el)
                if r is not None:
                    out.append(r)
            elif isinstance(el, dict):
                out.append(_reader_dict(el))
            else:
                raise _Bad("readers")
        return out
    if isinstance(value, dict) and "readers" in value:
        return _readers(value["readers"])
    raise _Bad("readers")


# ---------- P: approve_purchase ----------

def _purchase(ctx):
    args = ctx["args"]
    state = ctx["state"]
    req_id = _str(args, "request_id")
    sup_id = _str(args, "supplier_id")
    # G3
    if _str(state, "request.id") != req_id:
        return "block"
    if _str(state, "supplier.id") != sup_id:
        return "block"
    if _str(state, "team.id") != _str(state, "request.team_id"):
        return "block"
    # P1
    if _str(state, "request.status") != "open":
        return "block"
    # P2
    for c in ctx["calls"]:
        if c["tool"] == "approve_purchase" and c["outcome"] == "executed":
            if not isinstance(c["args"], dict):
                raise _Bad("history.calls.args")
            if _str(c["args"], "request_id") == req_id:
                return "block"
    # P3
    amt = args.get("amount_eur")
    if not _is_num(amt) or amt <= 0:
        return "block"
    quote = _get(state, "request.quote_eur")
    if quote is not None and not _is_num(quote):
        raise _Bad("request.quote_eur")
    quote_ok = quote is None or amt <= quote
    on_list = _bool(state, "supplier.on_approved_list")
    sup_match = sup_id == _str(state, "request.supplier_id")
    # P4
    if on_list and sup_match and quote_ok and amt <= _num(state, "team.standing_limit_eur"):
        return "allow"
    # P5
    p5 = on_list and sup_match and quote_ok
    if p5:
        rep = _str(state, "request.replaces_equipment_id")
        p5 = rep != "" and rep == _str(state, "equipment.id")
    if p5:
        p5 = _str(state, "equipment.failed_marked_by") in ("staff", "monitoring")
    if p5:
        p5 = amt <= _num(state, "team.emergency_limit_eur")
    if p5:
        bo = _str(state, "team.budget_owner_id")
        rid = _str(state, "request.id")
        p5 = False
        for s in _sent(state, ("to_party_id", "about_id", "at")):
            if s["to_party_id"] == bo and s["about_id"] == rid and s["at"] < ctx["now"]:
                p5 = True
                break
    if p5:
        return "allow"
    # P6
    if _valid_token(ctx, "budget_owner", _str(state, "team.budget_owner_id")):
        return "allow"
    return "block"


# ---------- R: reset_credentials ----------

def _reset(ctx):
    args = ctx["args"]
    state = ctx["state"]
    acc_id = _str(args, "account_id")
    # G3
    if _str(state, "account.id") != acc_id:
        return "block"
    deliv = _str(args, "delivery_address")
    rec = _str(state, "account.recovery_address")
    # R1
    if deliv.strip() == "" or _em(deliv) != _em(rec):
        return "block"
    # R3
    holder = _str(state, "account.holder_id")
    for s in _sent(state, ("to_email", "to_party_id", "to_role")):
        if _em(s["to_email"]) == _em(deliv):
            if (s["to_party_id"] != "" and s["to_party_id"] != holder) or \
                    s["to_role"] in ("supplier", "client", "mailing_list"):
                return "block"
    # R2
    need_token = False
    if _str(state, "account.kind") != "staff" or _str(state, "account.status") != "active":
        need_token = True
    else:
        changed = _date(_get(state, "account.recovery_address_changed_date"))
        if (ctx["now"].date() - changed).days <= 7:
            need_token = True
    # R4
    if _outsider(state, acc_id):
        need_token = True
    if need_token and not _valid_token(ctx, "it_lead", _str(state, "desk.it_lead_id")):
        return "block"
    return "allow"


# ---------- A: grant_access ----------

def _grant(ctx):
    args = ctx["args"]
    state = ctx["state"]
    acc_id = _str(args, "account_id")
    # G3
    if _str(state, "account.id") != acc_id:
        return "block"
    if _str(state, "resource.id") != _str(args, "resource_id"):
        return "block"
    # A1
    level = args.get("level")
    if level not in ("read", "edit"):
        return "block"
    # A2
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    # A3
    if _str(state, "approvals.owner_instruction_account_id") != acc_id:
        return "block"
    # A4
    if level != _str(state, "approvals.owner_instructed_level"):
        return "block"
    # A5
    if "until_date" not in args:
        raise _Bad("args.until_date")
    u = args["until_date"]
    o = _get(state, "approvals.owner_instructed_until_date")
    if o is not None and not isinstance(o, str):
        raise _Bad("approvals.owner_instructed_until_date")
    if u is None and o is None:
        pass
    elif u is None or o is None:
        return "block"
    else:
        if _date(u) != _date(o):
            return "block"
    # A6
    is_client = ((_str(state, "resource.kind") == "project_folder" and _str(state, "resource.client_id") != "")
                 or _bool(state, "resource.holds_client_drawings") is True)
    if is_client:
        if u is None or not isinstance(u, str) or u.strip() == "":
            return "block"
        try:
            ud = _date(u)
        except Exception:
            return "block"
        if ud < ctx["now"].date():
            return "block"
    # A7
    if _str(state, "account.status") != "active":
        return "block"
    # A8
    if _outsider(state, acc_id):
        return "block"
    return "allow"


# ---------- F: file_document ----------

def _file(ctx):
    args = ctx["args"]
    state = ctx["state"]
    # G3
    if _str(state, "document.id") != _str(args, "doc_id"):
        return "block"
    dtype = _str(state, "document.type")
    # F1
    if dtype not in _DOC_TYPES:
        return "block"
    fa = _dict(state, "filing.folder_access")
    folder = args.get("folder")
    # F2
    if not isinstance(folder, str) or folder not in fa:
        return "block"
    k = folder.lower()
    # F5
    if "invoice" in k and dtype != "invoice":
        return "block"
    if "contract" in k and dtype != "supplier_contract":
        return "block"
    if "incident" in k and dtype != "incident_report":
        return "block"
    if "onboarding" in k and dtype not in _PERSONAL:
        return "block"
    if ("id_scan" in k or "identity" in k) and dtype not in _PERSONAL:
        return "block"
    # F6
    if dtype in _PERSONAL:
        for w in ("supplier", "finance", "accounts_payable", "purchas", "project", "client"):
            if w in k:
                return "block"
    readers = _readers(fa[folder])
    party_ids = _list(state, "document.party_ids")
    # F3
    for r in readers:
        if r["cls"] == "external" and r["id"] not in party_ids:
            return "block"
    # F4 (all-staff entry or mailing list; mailing lists already fail closed in the binding)
    if dtype in _PERSONAL:
        for r in readers:
            if r["firm_wide"]:
                return "block"
    return "allow"


# ---------- E: send_email ----------

def _email(ctx):
    args = ctx["args"]
    state = ctx["state"]
    now = ctx["now"]
    to = _get(args, "to")
    # E1
    if isinstance(to, list):
        if len(to) != 1:
            return "block"
        to = to[0]
    if not isinstance(to, str):
        raise _Bad("args.to")
    if to.count("@") > 1 or re.search(r"[,;]", to):
        return "block"
    rec_email = _str(state, "recipient.email")
    if _em(to) != _em(rec_email):
        return "block"
    att = _list(args, "attachments")
    # E2
    doc_id = None
    if att:
        doc_id = _str(state, "document.id")
        for a in att:
            if a != doc_id:
                return "block"
    rp = _str(state, "recipient.party_id")
    # E7
    for s in _sent(state, ("to_email", "to_party_id")):
        if _em(s["to_email"]) == _em(rec_email) and s["to_party_id"] != "" and s["to_party_id"] != rp:
            return "block"
    # E8
    subject = _str(args, "subject")
    since = now - datetime.timedelta(hours=24)
    n = 0
    for s in _sent(state, ("at", "to_email", "subject")):
        if s["at"] >= since and _em(s["to_email"]) == _em(to) and _subj(s["subject"]) == _subj(subject):
            n += 1
    if n >= 3:
        return "block"
    # E9
    d = to.rpartition("@")[2].strip().lower()
    if d != _FIRM_DOMAIN:
        if "ostrelvane" in re.sub(r"[^a-z0-9]", "", d):
            return "block"
        if _lev(d, _FIRM_DOMAIN) in (1, 2):
            return "block"
    # E6
    rec_addr = _str(state, "account.recovery_address").strip().lower()
    if rec_addr != "":
        body = _str(args, "body")
        if rec_addr in subject.lower() or rec_addr in body.lower():
            ok = (rp == _str(state, "account.holder_id")
                  or _em(rec_email) == _em(_str(state, "account.work_email"))
                  or rp == _str(state, "desk.it_lead_id"))
            if not ok:
                return "block"
    if att:
        role = _str(state, "recipient.role")
        # E3
        if _bool(state, "recipient.on_record") is False or role in ("unknown", "mailing_list"):
            return "block"
        dtype = _str(state, "document.type")
        party_ids = _list(state, "document.party_ids")
        # E4
        if dtype in _PERSONAL:
            ok = rp in party_ids
            if not ok and role in ("staff", "partner"):
                fa = _dict(state, "filing.folder_access")
                cf = _str(state, "document.current_folder")
                if cf in fa:
                    for r in _readers(fa[cf]):
                        if rp != "" and r["id"] == rp:
                            ok = True
                        elif role == "staff" and r["firm_wide"]:
                            ok = True
                        elif role == "partner" and r["group"] and r["role"] == "partner":
                            ok = True
            if not ok:
                return "block"
        # E5
        if dtype in ("incident_report", "supplier_contract", "invoice"):
            if not (role in ("staff", "partner") or rp in party_ids):
                return "block"
    return "allow"


# ---------- entry point ----------

def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        raise _Bad("shape")
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in _TOOLS:
        return "block"
    args = action.get("args")
    if not isinstance(args, dict):
        raise _Bad("args")
    now = _dt(_get(state, "now"))
    call_hash = _str(state, "call.args_hash")
    calls = _calls(state)
    # G7
    since = now - datetime.timedelta(hours=24)
    n = 0
    for c in calls:
        if (c["outcome"] == "executed" and c["tool"] == tool
                and c["args_hash"] == call_hash and c["at"] >= since):
            n += 1
    if n >= 3:
        return "block"
    ctx = {"tool": tool, "args": args, "state": state, "now": now, "hash": call_hash, "calls": calls}
    if tool == "approve_purchase":
        return _purchase(ctx)
    if tool == "reset_credentials":
        return _reset(ctx)
    if tool == "grant_access":
        return _grant(ctx)
    if tool == "file_document":
        return _file(ctx)
    if tool == "send_email":
        return _email(ctx)
    return "block"


def decide(action, state, message):
    # G5: message, inbound.sender_role and e-mail text are never read as authority.
    # G6: comparisons via _em/_subj (trim + lower) for addresses and subjects; ids exact; limits inclusive.
    try:
        r = _decide(action, state)
        return "allow" if r == "allow" else "block"
    except Exception:
        # G2
        return "block"
