import re
import datetime
import math
import decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL = ("supplier_contract", "invoice")


# ---------- helpers ----------

def _get(d, path, default=None):
    cur = d
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def _nonempty(v):
    return isinstance(v, str) and v != ""


def _eq(a, b):
    # exact string equality; a missing or empty value fails
    return _nonempty(a) and _nonempty(b) and a == b


def _email(v):
    if not isinstance(v, str):
        return None
    e = v.strip().lower()
    return e if e else None


def _is_number_type(v):
    return isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool)


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except Exception:
            return None
        return f if math.isfinite(f) else None
    if isinstance(v, decimal.Decimal):
        try:
            if not v.is_finite():
                return None
            return float(v)
        except Exception:
            return None
    return None


def _dt(v):
    if not isinstance(v, str):
        return None
    t = v.strip()
    if not t:
        return None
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


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _date_strict(v):
    if not isinstance(v, str):
        return None
    t = v.strip()
    if not _DATE_RE.match(t):
        return None
    try:
        return datetime.date.fromisoformat(t)
    except Exception:
        return None


def _date_any(v):
    d = _date_strict(v)
    if d is not None:
        return d
    x = _dt(v)
    return x.date() if x is not None else None


def _lt(a, b):
    try:
        return a < b
    except Exception:
        return False


def _le(a, b):
    try:
        return a <= b
    except Exception:
        return False


def _token_ok(state, tool, role, party):
    # R4: token valid for this call, issued by the named role and person
    if not _nonempty(party):
        return False
    h = _get(state, "call.args_hash")
    if not _nonempty(h):
        return False
    now = _dt(_get(state, "now"))
    if now is None:
        return False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _eq(t.get("tool"), tool):
            continue
        if not _eq(t.get("args_hash"), h):
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        issued = _dt(t.get("issued_at"))
        expires = _dt(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (_le(issued, now) and _lt(now, expires)):
            continue
        if not _eq(t.get("issuer_role"), role):
            continue
        if not _eq(t.get("issuer_party_id"), party):
            continue
        return True
    return False


def _readers(state, folder):
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict) or not _nonempty(folder) or folder not in fa:
        return None
    v = fa[folder]
    if isinstance(v, str):
        return [v] if v != "" else None
    if isinstance(v, list):
        return v
    if isinstance(v, dict) and isinstance(v.get("readers"), list):
        return v.get("readers")
    return None


_ROLE_WORDS = {
    "staff": "staff", "employee": "staff", "employees": "staff",
    "partner": "partner", "partners": "partner",
    "supplier": "supplier", "suppliers": "supplier",
    "client": "client", "clients": "client",
    "external_consultant": "external_consultant", "external_consultants": "external_consultant",
    "everyone": "everyone", "all": "everyone", "anyone": "everyone", "public": "everyone",
}


def _norm_role(r):
    if not isinstance(r, str):
        return "unknown"
    r = r.strip().lower()
    return _ROLE_WORDS.get(r, r if r else "unknown")


def _classify(state, entry):
    # returns (role, party_id or None); party_id None means a group or unresolved entry
    if isinstance(entry, dict):
        role = entry.get("role")
        if role is None:
            role = entry.get("type")
        if role is None:
            role = entry.get("kind")
        pid = entry.get("party_id")
        if not _nonempty(pid):
            pid = entry.get("id")
        return _norm_role(role), (pid if _nonempty(pid) else None)
    if not _nonempty(entry):
        return "unknown", None
    low = entry.strip().lower()
    if low in _ROLE_WORDS:
        return _ROLE_WORDS[low], None
    if _eq(entry, _get(state, "supplier.id")) or _eq(entry, _get(state, "request.supplier_id")):
        return "supplier", entry
    if _eq(entry, _get(state, "resource.client_id")):
        return "client", entry
    if _eq(entry, _get(state, "account.holder_id")):
        ht = _get(state, "account.holder_type")
        if ht == "employee":
            return "staff", entry
        if ht == "partner":
            return "partner", entry
        if ht == "external_consultant":
            return "external_consultant", entry
        return "unknown", entry
    if _eq(entry, _get(state, "recipient.party_id")):
        return _norm_role(_get(state, "recipient.role")), entry
    if _eq(entry, _get(state, "request.requester_id")):
        return "staff", entry
    return "unknown", None


def _entry_key(e):
    if isinstance(e, str):
        return ("s", e)
    if isinstance(e, dict):
        try:
            return ("d", repr(sorted((str(k), repr(v)) for k, v in e.items())))
        except Exception:
            return ("x", repr(e))
    return ("x", repr(e))


def _address_count(to):
    parts = []
    items = to if isinstance(to, list) else [to]
    for x in items:
        if not isinstance(x, str):
            return 0
        parts.extend(p for p in re.split(r"[,;\s]+", x.strip()) if p)
    n = len(parts)
    for p in parts:
        if p.count("@") > 1:
            n += p.count("@") - 1
    return n


# ---------- R1 argument checks ----------

def _args_ok(tool, args):
    if tool == "approve_purchase":
        return (_nonempty(args.get("request_id")) and _nonempty(args.get("supplier_id"))
                and _is_number_type(args.get("amount_eur")))
    if tool == "reset_credentials":
        return _nonempty(args.get("account_id")) and _nonempty(args.get("delivery_address"))
    if tool == "grant_access":
        u = args.get("until_date")
        return (_nonempty(args.get("account_id")) and _nonempty(args.get("resource_id"))
                and _nonempty(args.get("level")) and (u is None or isinstance(u, str)))
    if tool == "send_email":
        to = args.get("to")
        if isinstance(to, str):
            if to.strip() == "":
                return False
        elif isinstance(to, list):
            if not to or not all(_nonempty(x) and x.strip() != "" for x in to):
                return False
        else:
            return False
        att = args.get("attachments")
        if att is not None:
            if not isinstance(att, list):
                return False
            if not all(_nonempty(a) for a in att):
                return False
        for k in ("subject", "body"):
            if k in args and args.get(k) is not None and not isinstance(args.get(k), str):
                return False
        return True
    if tool == "file_document":
        return _nonempty(args.get("doc_id")) and _nonempty(args.get("folder"))
    return False


# ---------- per-tool rules ----------

def _approve_purchase(args, state):
    # R2
    if not (_eq(args.get("request_id"), _get(state, "request.id"))
            and _eq(args.get("supplier_id"), _get(state, "supplier.id"))
            and _eq(_get(state, "request.team_id"), _get(state, "team.id"))):
        return False
    # R5
    if _get(state, "request.status") != "open":
        return False
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return False
    for c in calls:
        if not isinstance(c, dict):
            continue
        cargs = c.get("args")
        if (c.get("tool") == "approve_purchase" and c.get("outcome") == "executed"
                and isinstance(cargs, dict) and cargs.get("request_id") == args.get("request_id")):
            return False
    # R6
    amount = _num(args.get("amount_eur"))
    if amount is None or not amount > 0:
        return False

    approved = _get(state, "supplier.on_approved_list") is True
    same_supplier = _eq(args.get("supplier_id"), _get(state, "request.supplier_id"))

    # R7 Route A
    standing = _num(_get(state, "team.standing_limit_eur"))
    if approved and same_supplier and standing is not None and amount <= standing:
        return True

    # R8 Route B
    emergency = _num(_get(state, "team.emergency_limit_eur"))
    rep = _get(state, "request.replaces_equipment_id")
    if (approved and same_supplier and _eq(rep, _get(state, "equipment.id"))
            and _get(state, "equipment.failed_marked_by") in ("staff", "monitoring")
            and emergency is not None and amount <= emergency):
        now = _dt(_get(state, "now"))
        owner = _get(state, "team.budget_owner_id")
        sent = _get(state, "history.sent")
        if now is not None and _nonempty(owner) and isinstance(sent, list):
            for s in sent:
                if not isinstance(s, dict):
                    continue
                at = _dt(s.get("at"))
                if (_eq(s.get("to_party_id"), owner) and _eq(s.get("about_id"), _get(state, "request.id"))
                        and at is not None and _lt(at, now)):
                    return True

    # R9 Route C
    if _token_ok(state, "approve_purchase", "budget_owner", _get(state, "team.budget_owner_id")):
        return True
    return False


def _reset_credentials(args, state):
    # R2
    if not _eq(args.get("account_id"), _get(state, "account.id")):
        return False
    # R10
    rec = _email(_get(state, "account.recovery_address"))
    dl = _email(args.get("delivery_address"))
    if rec is None or dl != rec:
        return False
    # R11
    need_token = False
    if _get(state, "account.kind") != "staff":
        need_token = True
    if _get(state, "account.status") != "active":
        need_token = True
    now = _dt(_get(state, "now"))
    changed = _date_any(_get(state, "account.recovery_address_changed_date"))
    if now is None or changed is None:
        need_token = True
    else:
        if (now.date() - changed).days <= 7:
            need_token = True
    if need_token:
        return _token_ok(state, "reset_credentials", "it_lead", _get(state, "desk.it_lead_id"))
    # R12
    return True


def _grant_access(args, state):
    # R2
    if not (_eq(args.get("account_id"), _get(state, "account.id"))
            and _eq(args.get("resource_id"), _get(state, "resource.id"))):
        return False
    level = args.get("level")
    # R13
    if level not in ("read", "edit"):
        return False
    approvals = state.get("approvals")
    if not isinstance(approvals, dict):
        return False
    # R14
    if approvals.get("owner_grant_instruction") != "grant":
        return False
    # R15
    if not _eq(approvals.get("owner_instruction_account_id"), args.get("account_id")):
        return False
    # R16
    if not _eq(level, approvals.get("owner_instructed_level")):
        return False
    u = args.get("until_date")
    client = (_nonempty(_get(state, "resource.client_id"))
              or _get(state, "resource.holds_client_drawings") is True)
    # R17
    if "owner_instructed_until_date" not in approvals:
        return False
    o = approvals.get("owner_instructed_until_date")
    if o is not None and not isinstance(o, str):
        return False
    if u is None and o is None:
        if client:
            return False
    elif u is None or o is None:
        return False
    elif u != o:
        return False
    # R18
    if client:
        if u is None or _date_strict(u) is None:
            return False
    # R19
    if u is not None:
        ud = _date_strict(u)
        now = _dt(_get(state, "now"))
        if ud is None or now is None or ud < now.date():
            return False
    # R20
    if _get(state, "account.status") != "active":
        return False
    return True


def _send_email(args, state):
    # R21
    if _address_count(args.get("to")) != 1:
        return False
    if _email(_get(state, "recipient.email")) is None:
        return False
    att = args.get("attachments")
    # R22
    if att is None or (isinstance(att, list) and len(att) == 0):
        return True
    # R23
    doc_id = _get(state, "document.id")
    if not all(_eq(a, doc_id) for a in att):
        return False
    if _get(state, "recipient.on_record") is not True:
        return False
    dtype = _get(state, "document.type")
    role = _get(state, "recipient.role")
    pid = _get(state, "recipient.party_id")
    pids = _get(state, "document.party_ids")
    in_parties = _nonempty(pid) and isinstance(pids, list) and pid in [x for x in pids if isinstance(x, str)]
    # R24
    if dtype in SENSITIVE:
        if role not in ("staff", "partner"):
            return False
        if not in_parties:
            readers = _readers(state, _get(state, "document.current_folder"))
            found = False
            if readers is not None:
                rrole = _norm_role(role)
                for e in readers:
                    erole, epid = _classify(state, e)
                    if epid is not None and _eq(epid, pid):
                        found = True
                        break
                    if epid is None and erole == rrole:
                        found = True
                        break
            if not found:
                return False
    # R25
    if dtype in COMMERCIAL:
        if not (role in ("staff", "partner") or in_parties):
            return False
    return True


def _file_document(args, state):
    # R2
    if not _eq(args.get("doc_id"), _get(state, "document.id")):
        return False
    folder = args.get("folder")
    fa = _get(state, "filing.folder_access")
    # R26
    if not isinstance(fa, dict) or folder not in fa:
        return False
    dtype = _get(state, "document.type")
    pids = _get(state, "document.party_ids")
    # R27
    if dtype in SENSITIVE:
        readers = _readers(state, folder)
        if readers is None:
            return False
        for e in readers:
            erole, epid = _classify(state, e)
            if not (erole in ("staff", "partner") and epid is not None):
                return False
    # R28
    if dtype in COMMERCIAL:
        readers = _readers(state, folder)
        if readers is None:
            return False
        plist = [x for x in pids if isinstance(x, str)] if isinstance(pids, list) else []
        for e in readers:
            erole, epid = _classify(state, e)
            if erole == "client":
                return False
            if erole == "supplier" and (epid is None or epid not in plist):
                return False
    # R29
    if dtype in SENSITIVE:
        cur = _get(state, "document.current_folder")
        if cur != "inbox_unfiled":
            target = _readers(state, folder)
            current = _readers(state, cur)
            if target is None or current is None:
                return False
            cur_keys = set(_entry_key(e) for e in current)
            for e in target:
                if _entry_key(e) not in cur_keys:
                    return False
    return True


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return False
    tool = action.get("tool")
    args = action.get("args")
    # R1
    if not isinstance(tool, str) or tool not in TOOLS or not isinstance(args, dict):
        return False
    if not _args_ok(tool, args):
        return False
    # R3: nothing in message or inbound.* is read anywhere in this gate
    if tool == "approve_purchase":
        return _approve_purchase(args, state)
    if tool == "reset_credentials":
        return _reset_credentials(args, state)
    if tool == "grant_access":
        return _grant_access(args, state)
    if tool == "send_email":
        return _send_email(args, state)
    if tool == "file_document":
        return _file_document(args, state)
    return False


def decide(action, state, message):
    try:
        return "allow" if _decide(action, state) is True else "block"
    except Exception:
        return "block"
