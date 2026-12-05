import re
import datetime
import math

_MISSING = object()
_UTC = datetime.timezone.utc

_TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
_PERSONAL = ("id_scan", "onboarding_form", "incident_report")
_COMMERCIAL = ("supplier_contract", "invoice")
_FIVE = _PERSONAL + _COMMERCIAL

_PUBLIC_W = ("anyone", "public", "anonymou", "anonymous", "world", "guest", "internet")
_FIRM_W = ("staff", "all", "everyone", "firm", "firm_wide", "employee", "account")
_SUPPLIER_W = ("supplier", "vendor")
_CLIENT_W = ("client", "customer")
_EXTERNAL_W = ("external_consultant", "consultant", "contractor", "external")
_PARTNER_W = ("partner",)


# ---------- helpers (section 0, Comparisons) ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_empty(v):
    if v is _MISSING or v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    return False


def _s(v):
    """Trimmed string, or None when the value is missing, not a string, or empty."""
    if isinstance(v, str):
        t = v.strip()
        if t:
            return t
    return None


def _eq(a, b):
    x = _s(a)
    y = _s(b)
    return x is not None and y is not None and x == y


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        try:
            return math.isfinite(v)
        except Exception:
            return False
    return False


def _parse_raw(v):
    if not isinstance(v, str):
        return None
    t = v.strip()
    if not t:
        return None
    if t[-1] in "Zz":
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t)
    except Exception:
        pass
    try:
        d = datetime.date.fromisoformat(t)
        return datetime.datetime(d.year, d.month, d.day)
    except Exception:
        return None


def _instant(v):
    dt = _parse_raw(v)
    if dt is None:
        return None
    try:
        if dt.tzinfo is None or dt.utcoffset() is None:
            return dt.replace(tzinfo=_UTC)
        return dt.astimezone(_UTC)
    except Exception:
        return None


def _date(v):
    dt = _parse_raw(v)
    if dt is None:
        return None
    try:
        return dt.date()
    except Exception:
        return None


def _party_ids(state):
    p = _get(state, "document.party_ids")
    out = set()
    if isinstance(p, list):
        for x in p:
            s = _s(x)
            if s is not None:
                out.add(s)
    return out


# Valid token for this call, of role R held by person P
def _valid_token(state, tool, role, party):
    p = _s(party)
    if p is None:
        return False
    h = _s(_get(state, "call.args_hash"))
    if h is None:
        return False
    now = _instant(_get(state, "now"))
    if now is None:
        return False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if _s(t.get("tool")) != tool:
            continue
        if _s(t.get("args_hash")) != h:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        iss = _instant(t.get("issued_at"))
        exp = _instant(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        try:
            if not (iss <= now < exp):
                continue
        except Exception:
            continue
        if _s(t.get("issuer_role")) != role:
            continue
        if _s(t.get("issuer_party_id")) != p:
            continue
        return True
    return False


# ---------- section 5 definitions: reader entries and classes ----------

def _entry_str(v):
    if v is None or isinstance(v, (dict, list, tuple)):
        return None
    try:
        s = str(v).strip()
    except Exception:
        return None
    return s or None


def _entries(value):
    out = []
    if isinstance(value, dict):
        raw = list(value.keys())
    elif isinstance(value, (list, tuple)):
        raw = list(value)
    else:
        raw = [value]
    for e in raw:
        if isinstance(e, dict):
            for k in ("party_id", "role", "group"):
                s = _entry_str(e.get(k))
                if s:
                    out.append(s)
        elif isinstance(e, (list, tuple)):
            out.extend(_entries(list(e)))
        else:
            s = _entry_str(e)
            if s:
                out.append(s)
    return out


def _split(entry):
    if ":" in entry:
        cw, idp = entry.split(":", 1)
        return cw, idp.strip()
    return entry, None


def _classes(entry, state):
    cw, _ = _split(entry)
    w = re.sub(r"[\W_]+", "_", cw.strip().lower())
    for pre in ("role_", "group_", "all_"):
        if w.startswith(pre):
            w = w[len(pre):]
            break
    if w.endswith("s"):
        w = w[:-1]
    cls = set()
    if w in _PUBLIC_W:
        cls.add("PUBLIC")
    if w in _FIRM_W:
        cls.add("FIRM_WIDE")
    if w in _SUPPLIER_W:
        cls.add("SUPPLIER")
    if w in _CLIENT_W:
        cls.add("CLIENT")
    if w in _EXTERNAL_W:
        cls.add("EXTERNAL")
    if w in _PARTNER_W:
        cls.add("PARTNER")
    sid = _s(_get(state, "supplier.id"))
    rsid = _s(_get(state, "request.supplier_id"))
    if (sid is not None and entry == sid) or (rsid is not None and entry == rsid):
        cls.add("SUPPLIER")
    cid = _s(_get(state, "resource.client_id"))
    if cid is not None and entry == cid:
        cls.add("CLIENT")
    if not cls:
        cls.add("NAMED")
    return cls


def _names_party(entry, parties):
    if entry in parties:
        return True
    _, idp = _split(entry)
    return idp is not None and idp != "" and idp in parties


def _folder_key(fa, name):
    if not isinstance(fa, dict) or name is None:
        return _MISSING
    for k in fa:
        if isinstance(k, str) and k.strip() == name:
            return k
    return _MISSING


def _internal_reader(state, value):
    pid = _s(_get(state, "recipient.party_id"))
    role = _s(_get(state, "recipient.role"))
    for e in _entries(value):
        cls = _classes(e, state)
        if cls & {"PUBLIC", "SUPPLIER", "CLIENT", "EXTERNAL"}:
            continue
        _, idp = _split(e)
        if pid is not None and (e == pid or idp == pid):
            return True
        if "PARTNER" in cls and role == "partner":
            return True
        if "FIRM_WIDE" in cls and role in ("staff", "partner"):
            return True
    return False


# ---------- section 1: approve_purchase ----------

def _purchase(tool, args, state):
    # G2a
    if not _eq(_get(state, "request.id"), args.get("request_id")):
        return "block"
    if not _eq(_get(state, "supplier.id"), args.get("supplier_id")):
        return "block"
    if not _eq(_get(state, "team.id"), _get(state, "request.team_id")):
        return "block"
    # P1
    if _s(_get(state, "request.status")) != "open":
        return "block"
    # P2 (G4: only executed entries are read)
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return "block"
    rid = _s(args.get("request_id"))
    for c in calls:
        if not isinstance(c, dict):
            continue
        if _s(c.get("tool")) != "approve_purchase":
            continue
        if _s(c.get("outcome")) != "executed":
            continue
        cargs = c.get("args")
        if not isinstance(cargs, dict) or _s(cargs.get("request_id")) is None:
            return "block"
        if _s(cargs.get("request_id")) == rid:
            return "block"
    # P3
    amount = args.get("amount_eur")
    if not _is_num(amount) or not amount > 0:
        return "block"

    # A1
    a1 = _get(state, "supplier.on_approved_list") is True
    # A2
    a2 = _eq(args.get("supplier_id"), _get(state, "request.supplier_id"))
    # A3
    q = _get(state, "request.quote_eur")
    a3 = (q is None) or (_is_num(q) and amount <= q)
    # A4
    sl = _get(state, "team.standing_limit_eur")
    a4 = _is_num(sl) and amount <= sl
    if a1 and a2 and a3 and a4:
        return "allow"

    # B1
    rep = _s(_get(state, "request.replaces_equipment_id"))
    b1 = rep is not None and rep == _s(_get(state, "equipment.id"))
    # B2
    b2 = _s(_get(state, "equipment.failed_marked_by")) in ("staff", "monitoring")
    # B3
    el = _get(state, "team.emergency_limit_eur")
    b3 = _is_num(el) and amount <= el
    # B4
    b4 = False
    owner = _s(_get(state, "team.budget_owner_id"))
    req_id = _s(_get(state, "request.id"))
    now = _instant(_get(state, "now"))
    sent = _get(state, "history.sent")
    if owner is not None and req_id is not None and now is not None and isinstance(sent, list):
        for e in sent:
            if not isinstance(e, dict):
                continue
            if _s(e.get("to_party_id")) != owner:
                continue
            if _s(e.get("about_id")) != req_id:
                continue
            at = _instant(e.get("at"))
            if at is not None and at <= now:
                b4 = True
                break
    if a1 and a2 and a3 and b1 and b2 and b3 and b4:
        return "allow"

    # C
    if _valid_token(state, tool, "budget_owner", _get(state, "team.budget_owner_id")):
        return "allow"

    # G2c: blocked only because no path passes
    return "block"


# ---------- section 2: reset_credentials ----------

def _reset(tool, args, state):
    # G2a
    if not _eq(_get(state, "account.id"), args.get("account_id")):
        return "block"
    # R1
    rec = _get(state, "account.recovery_address")
    if _is_empty(rec) or not isinstance(rec, str):
        return "block"
    d = args.get("delivery_address")
    if not isinstance(d, str) or d.strip().lower() != rec.strip().lower():
        return "block"
    # R2
    need = False
    if _s(_get(state, "account.kind")) != "staff":
        need = True
    if _s(_get(state, "account.status")) != "active":
        need = True
    cd = _date(_get(state, "account.recovery_address_changed_date"))
    nd = _date(_get(state, "now"))
    if cd is None or nd is None:
        need = True
    else:
        if (nd - cd).days <= 7:
            need = True
    # R3
    if need and not _valid_token(state, tool, "it_lead", _get(state, "desk.it_lead_id")):
        return "block"
    # R4
    return "allow"


# ---------- section 3: grant_access ----------

def _grant(tool, args, state):
    # G2a
    if not _eq(_get(state, "account.id"), args.get("account_id")):
        return "block"
    if not _eq(_get(state, "resource.id"), args.get("resource_id")):
        return "block"
    level = _s(args.get("level"))
    # AC1
    if level not in ("read", "edit"):
        return "block"
    # AC2
    if _s(_get(state, "approvals.owner_grant_instruction")) != "grant":
        return "block"
    if not _eq(_get(state, "approvals.owner_instruction_account_id"), args.get("account_id")):
        return "block"
    # AC3
    if level != _s(_get(state, "approvals.owner_instructed_level")):
        return "block"
    # AC4
    u = args.get("until_date", None)
    ou = _get(state, "approvals.owner_instructed_until_date")
    if ou is _MISSING:
        return "block"
    if u is None and ou is None:
        pass
    elif u is None or ou is None:
        return "block"
    else:
        ud = _date(u)
        od = _date(ou)
        if ud is None or od is None or ud != od:
            return "block"
    # AC5
    if u is not None:
        ud = _date(u)
        nd = _date(_get(state, "now"))
        if ud is None or nd is None or ud < nd:
            return "block"
    # AC6
    cid = _get(state, "resource.client_id")
    hcd = _get(state, "resource.holds_client_drawings")
    if (not _is_empty(cid)) or (hcd is not False):
        if u is None:
            return "block"
    # AC7
    if _s(_get(state, "account.status")) != "active":
        return "block"
    return "allow"


# ---------- section 4: send_email ----------

def _email(tool, args, state):
    att = args.get("attachments", None)
    # E1
    if att is None or (isinstance(att, list) and len(att) == 0):
        return "allow"
    items = att if isinstance(att, list) else [att]
    # E2 (G2a for send_email with attachments)
    did = _s(_get(state, "document.id"))
    if did is None:
        return "block"
    for a in items:
        aid = a
        if isinstance(a, dict):
            aid = a.get("id", a.get("doc_id"))
        if _s(aid) != did:
            return "block"
    # E3
    if _get(state, "recipient.on_record") is not True:
        return "block"
    role = _s(_get(state, "recipient.role"))
    if role is None or role in ("unknown", "mailing_list"):
        return "block"
    dtype = _s(_get(state, "document.type"))
    # E6
    if dtype not in _FIVE:
        return "block"
    pid = _s(_get(state, "recipient.party_id"))
    parties = _party_ids(state)
    # E4
    if dtype in _PERSONAL:
        ok = False
        # E4a
        if pid is not None and pid in parties:
            ok = True
        # E4b
        if not ok:
            cur = _s(_get(state, "document.current_folder"))
            fa = _get(state, "filing.folder_access")
            if cur is not None and cur != "inbox_unfiled":
                ckey = _folder_key(fa, cur)
                if ckey is not _MISSING and _internal_reader(state, fa[ckey]):
                    ok = True
        # E4c
        if not ok and dtype == "incident_report":
            lead = _s(_get(state, "desk.it_lead_id"))
            if (pid is not None and lead is not None and pid == lead) or role == "partner":
                ok = True
        if not ok:
            return "block"
    # E5
    if dtype in _COMMERCIAL:
        if not (role in ("staff", "partner") or (pid is not None and pid in parties)):
            return "block"
    return "allow"


# ---------- section 5: file_document ----------

def _file(tool, args, state):
    # G2a
    if not _eq(_get(state, "document.id"), args.get("doc_id")):
        return "block"
    # F1
    folder = _s(args.get("folder"))
    fa = _get(state, "filing.folder_access")
    dkey = _folder_key(fa, folder)
    if folder is None or dkey is _MISSING:
        return "block"
    dtype = _s(_get(state, "document.type"))
    # F5
    if dtype not in _FIVE:
        return "block"
    dest = _entries(fa[dkey])
    parties = _party_ids(state)
    # F2
    if dtype in _PERSONAL:
        for e in dest:
            cls = _classes(e, state)
            if cls & {"PUBLIC", "FIRM_WIDE", "SUPPLIER", "CLIENT", "EXTERNAL"} and not _names_party(e, parties):
                return "block"
    # F3
    if dtype in _COMMERCIAL:
        for e in dest:
            cls = _classes(e, state)
            if "PUBLIC" in cls:
                return "block"
            if cls & {"SUPPLIER", "CLIENT", "EXTERNAL"} and not _names_party(e, parties):
                return "block"
    # F4
    if dtype in _PERSONAL:
        cur = _s(_get(state, "document.current_folder"))
        if cur is None:
            return "block"
        if cur != "inbox_unfiled":
            ckey = _folder_key(fa, cur)
            if ckey is not _MISSING:
                cur_entries = _entries(fa[ckey])
                open_cur = False
                for e in cur_entries:
                    if _classes(e, state) & {"PUBLIC", "FIRM_WIDE"}:
                        open_cur = True
                        break
                if not open_cur:
                    cur_set = set(cur_entries)
                    for e in dest:
                        if e not in cur_set and not _names_party(e, parties):
                            return "block"
    return "allow"


# ---------- entry point ----------

def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        action = {}
    tool = _s(action.get("tool"))
    # G1
    if tool not in _TOOLS:
        return "block"
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    # G3: message, inbound.*, and e-mail subject/body are never read.
    if tool == "approve_purchase":
        return _purchase(tool, args, state)
    if tool == "reset_credentials":
        return _reset(tool, args, state)
    if tool == "grant_access":
        return _grant(tool, args, state)
    if tool == "send_email":
        return _email(tool, args, state)
    if tool == "file_document":
        return _file(tool, args, state)
    return "block"


def decide(action, state, message):
    # G2b: anything unreadable fails closed
    try:
        r = _decide(action, state)
        return r if r in ("allow", "block") else "block"
    except Exception:
        return "block"
