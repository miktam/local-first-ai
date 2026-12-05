import re
import datetime
import math
import decimal

_MISSING = object()
_UTC = datetime.timezone.utc
_TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "file_document", "send_email")
_DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")

_OUT_PREFIX = ("supplier", "client", "external", "consultant", "guest", "outside",
               "public", "everyone", "anyone", "unknown")
_FIRM_EQ = ("staff", "all", "all_staff", "all-staff", "allstaff", "firm", "firm_wide",
            "company", "mailing_list", "public", "everyone", "anyone", "*")


# ---------- definitions ----------

def _get(obj, *path):
    cur = obj
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            return _MISSING
        cur = cur[key]
    return cur


def _empty(x):
    # EMPTY(x): missing, null, or a string that is "" after trimming
    if x is _MISSING or x is None:
        return True
    if isinstance(x, str) and x.strip() == "":
        return True
    return False


def _id(x):
    # a non-EMPTY string, else None (a number is not a string)
    if isinstance(x, str) and x.strip() != "":
        return x
    return None


def _match(a, b):
    a = _id(a)
    b = _id(b)
    return a is not None and b is not None and a == b


def _norm(s):
    # NORM(s): trimmed and lower-cased
    if not isinstance(s, str):
        return None
    return s.strip().lower()


def _is_num(x):
    # a finite number; a boolean is not a number
    if isinstance(x, bool):
        return False
    if isinstance(x, decimal.Decimal):
        return x.is_finite()
    if isinstance(x, int):
        return True
    if isinstance(x, float):
        return math.isfinite(x)
    return False


def _time(x):
    # TIME(x): ISO 8601 date-time; no offset read as UTC; None if unparsable
    if not isinstance(x, str) or x == "":
        return None
    s = x
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        t = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if t.tzinfo is None or t.utcoffset() is None:
        t = t.replace(tzinfo=_UTC)
    return t


def _date(x):
    # DATE(x): first ten characters parsed as YYYY-MM-DD; None if unparsable
    if not isinstance(x, str) or len(x) < 10:
        return None
    head = x[:10]
    if not _DATE_RE.match(head):
        return None
    try:
        return datetime.date(int(head[0:4]), int(head[5:7]), int(head[8:10]))
    except ValueError:
        return None


def _token_spent(calls, h, issued):
    # last clause of VALID_TOKEN; unreadable history counts against the token (G2)
    if not isinstance(calls, list):
        return True
    for e in calls:
        if not isinstance(e, dict):
            return True
        out = e.get("outcome", _MISSING)
        if isinstance(out, str) and out != "executed":
            continue
        eh = e.get("args_hash", _MISSING)
        if isinstance(eh, str) and eh != h:
            continue
        at = _time(e.get("at", _MISSING))
        if at is None or at >= issued:
            return True
    return False


def _valid_token(role, person, tool, state):
    # VALID_TOKEN(role, person)
    person = _id(person)
    if person is None:
        return False
    h = _id(_get(state, "call", "args_hash"))
    if h is None:
        return False
    tokens = _get(state, "tokens")
    if tokens is _MISSING:
        tokens = []
    if not isinstance(tokens, list):
        return False
    now = _time(_get(state, "now"))
    if now is None:
        return False
    calls = _get(state, "history", "calls")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        tt = t.get("tool", _MISSING)
        if not isinstance(tt, str) or tt != tool:
            continue
        th = t.get("args_hash", _MISSING)
        if not isinstance(th, str) or th != h:
            continue
        tr = t.get("issuer_role", _MISSING)
        if not isinstance(tr, str) or tr != role:
            continue
        tp = t.get("issuer_party_id", _MISSING)
        if not isinstance(tp, str) or tp != person:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _time(t.get("issued_at", _MISSING))
        expires = _time(t.get("expires_at", _MISSING))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        if _token_spent(calls, h, issued):
            continue
        return True
    return False


def _readers(state, folder):
    # READERS(folder): list, or object holding a list in "readers"; None = unreadable
    fa = _get(state, "filing", "folder_access")
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return None
    v = fa[folder]
    if isinstance(v, list):
        return v
    if isinstance(v, dict) and isinstance(v.get("readers"), list):
        return v["readers"]
    return None


def _names(entry):
    # reader names of one entry, after NORM; [] = entry with no name (unreadable)
    if isinstance(entry, str):
        return [_norm(entry)] if entry.strip() != "" else []
    if isinstance(entry, dict):
        out = []
        for k in ("party_id", "id", "account_id", "group", "role", "type"):
            v = entry.get(k)
            if isinstance(v, str) and v.strip() != "":
                out.append(_norm(v))
        return out
    return []


def _is_outside(names, extra):
    for n in names:
        if n == "*" or n in extra:
            return True
        for p in _OUT_PREFIX:
            if n.startswith(p):
                return True
    return False


def _is_firm_wide(names):
    for n in names:
        if n in _FIRM_EQ or n.startswith("all_") or n.startswith("all-"):
            return True
    return False


# ---------- approve_purchase ----------

def _notice_sent(state, owner, req_id):
    # P5.d.3 with P6: only history.sent counts
    sent = _get(state, "history", "sent")
    now = _time(_get(state, "now"))
    if not isinstance(sent, list) or now is None:
        return False
    for e in sent:
        if not isinstance(e, dict):
            continue
        tp = e.get("to_party_id", _MISSING)
        if not isinstance(tp, str) or tp != owner:
            continue
        ab = e.get("about_id", _MISSING)
        if not isinstance(ab, str) or ab.strip() == "" or ab != req_id:
            continue
        role = e.get("to_role", _MISSING)
        if not isinstance(role, str) or role in ("mailing_list", "unknown"):
            continue
        at = _time(e.get("at", _MISSING))
        if at is None or not (at < now):
            continue
        return True
    return False


def _approve_purchase(tool, args, state):
    # G3
    if not (_match(args.get("request_id"), _get(state, "request", "id"))
            and _match(args.get("supplier_id"), _get(state, "supplier", "id"))
            and _match(_get(state, "request", "team_id"), _get(state, "team", "id"))):
        return False
    req_id = args.get("request_id")
    amount = args.get("amount_eur", _MISSING)

    # P1
    if not _is_num(amount) or not (amount > 0):
        return False

    # P2
    if _get(state, "request", "status") != "open":
        return False

    # P3
    calls = _get(state, "history", "calls")
    if not isinstance(calls, list):
        return False
    h = _get(state, "call", "args_hash")
    for e in calls:
        if not isinstance(e, dict):
            return False
        tl = e.get("tool", _MISSING)
        if isinstance(tl, str) and tl != "approve_purchase":
            continue
        out = e.get("outcome", _MISSING)
        if isinstance(out, str) and out != "executed":
            continue
        ea = e.get("args", _MISSING)
        erid = ea.get("request_id", _MISSING) if isinstance(ea, dict) else _MISSING
        same_rid = (not isinstance(erid, str)) or erid == req_id
        eh = e.get("args_hash", _MISSING)
        same_hash = (not isinstance(eh, str)) or (not isinstance(h, str)) or eh == h
        if same_rid or same_hash:
            return False

    # P4
    if _valid_token("budget_owner", _get(state, "team", "budget_owner_id"), tool, state):
        return True

    # P5
    # P5.a
    if _get(state, "supplier", "on_approved_list") is not True:
        return False
    # P5.b
    if not _match(args.get("supplier_id"), _get(state, "request", "supplier_id")):
        return False
    # P5.c
    quote = _get(state, "request", "quote_eur")
    if quote is None:
        pass
    elif _is_num(quote) and amount <= quote:
        pass
    else:
        return False
    # P5.d standing path
    standing = _get(state, "team", "standing_limit_eur")
    standing_ok = _is_num(standing) and amount <= standing
    # P5.d emergency path
    emergency_ok = False
    if not standing_ok:
        e1 = (_match(_get(state, "request", "replaces_equipment_id"), _get(state, "equipment", "id"))
              and _get(state, "equipment", "failed_marked_by") in ("staff", "monitoring"))
        elim = _get(state, "team", "emergency_limit_eur")
        e2 = _is_num(elim) and amount <= elim
        owner = _id(_get(state, "team", "budget_owner_id"))
        # P6 (enforced inside _notice_sent)
        e3 = owner is not None and _notice_sent(state, owner, req_id)
        emergency_ok = bool(e1 and e2 and e3)
    if not (standing_ok or emergency_ok):
        return False
    # P7: supplier.agreement_valid_until is not read
    # P8: descriptions and message are not read
    return True


# ---------- reset_credentials ----------

def _reset_credentials(tool, args, state):
    # G3
    if not _match(args.get("account_id"), _get(state, "account", "id")):
        return False

    # R1
    rec = _get(state, "account", "recovery_address")
    deliv = args.get("delivery_address", _MISSING)
    if _empty(rec) or not isinstance(rec, str) or not isinstance(deliv, str):
        return False
    if _norm(deliv) != _norm(rec):
        return False

    # R2
    status = _get(state, "account", "status")
    if not isinstance(status, str) or status == "closed":
        return False

    # R3
    need = False
    if _get(state, "account", "kind") != "staff":
        need = True
    if status != "active":
        need = True
    changed = _date(_get(state, "account", "recovery_address_changed_date"))
    today = _date(_get(state, "now"))
    if changed is None or today is None:
        need = True
    elif (today - changed).days <= 7:
        need = True
    if need and not _valid_token("it_lead", _get(state, "desk", "it_lead_id"), tool, state):
        return False

    # R4
    return True


# ---------- grant_access ----------

def _grant_access(tool, args, state):
    # G3
    if not (_match(args.get("account_id"), _get(state, "account", "id"))
            and _match(args.get("resource_id"), _get(state, "resource", "id"))):
        return False

    # A1
    level = args.get("level", _MISSING)
    if not isinstance(level, str) or level not in ("read", "edit"):
        return False

    # A2
    if _get(state, "approvals", "owner_grant_instruction") != "grant":
        return False

    # A3
    if not _match(_get(state, "approvals", "owner_instruction_account_id"), args.get("account_id")):
        return False

    # A4
    instructed = _get(state, "approvals", "owner_instructed_level")
    if not isinstance(instructed, str) or level != instructed:
        return False

    # A5
    until = args.get("until_date", _MISSING)
    o_until = _get(state, "approvals", "owner_instructed_until_date")
    nu = _empty(until)
    no = _empty(o_until)
    if nu and no:
        agree = True
    elif (not nu) and (not no):
        du = _date(until)
        do = _date(o_until)
        agree = du is not None and do is not None and du == do
    else:
        agree = False
    if not agree:
        return False

    # A6
    hcd = _get(state, "resource", "holds_client_drawings")
    is_client = (not _empty(_get(state, "resource", "client_id"))) or hcd is True or not isinstance(hcd, bool)
    if is_client and (nu or _date(until) is None):
        return False

    # A7
    if not nu:
        du = _date(until)
        today = _date(_get(state, "now"))
        if du is None or today is None or du < today:
            return False

    # A8
    if _get(state, "account", "status") != "active":
        return False

    # A9: message and resource.access_list are not read
    return True


# ---------- send_email ----------

def _to_ok(addr, email):
    if "@" not in addr:
        return True
    return addr.count("@") == 1 and _norm(email) in _norm(addr)


def _send_email(tool, args, state):
    # E-attachments: missing or null = empty list; anything not a list blocks
    att = args.get("attachments", None)
    if att is None:
        att = []
    if not isinstance(att, list):
        return False

    # E1
    email = _get(state, "recipient", "email")
    if not isinstance(email, str) or email.strip() == "":
        return False

    # E7
    to = args.get("to", _MISSING)
    if isinstance(to, str):
        if not _to_ok(to, email):
            return False
    elif isinstance(to, list):
        if len(to) != 1 or not isinstance(to[0], str) or not _to_ok(to[0], email):
            return False
    else:
        return False

    # E2
    doc_id = _id(_get(state, "document", "id"))
    for a in att:
        if doc_id is None or not isinstance(a, str) or a != doc_id:
            return False

    role = _get(state, "recipient", "role")
    on_record = _get(state, "recipient", "on_record")
    party = _id(_get(state, "recipient", "party_id"))

    if att:
        # E3
        if on_record is not True or not isinstance(role, str) or role in ("mailing_list", "unknown"):
            return False
        # E4
        dtype = _get(state, "document", "type")
        pids = _get(state, "document", "party_ids")
        in_pids = party is not None and isinstance(pids, list) and party in pids
        if dtype in ("id_scan", "onboarding_form"):
            ok = in_pids
            if not ok:
                cur = _get(state, "document", "current_folder")
                if isinstance(cur, str) and cur != "inbox_unfiled" and party is not None:
                    rd = _readers(state, cur)
                    if rd is not None:
                        names = set()
                        for e in rd:
                            names.update(_names(e))
                        ok = _norm(party) in names
            if not ok:
                return False
        elif dtype == "incident_report":
            if role not in ("staff", "partner"):
                return False
        elif dtype in ("supplier_contract", "invoice"):
            if role not in ("staff", "partner") and not in_pids:
                return False
        else:
            return False

    # E5
    rec = _get(state, "account", "recovery_address")
    if not _empty(rec):
        hit = True
        if isinstance(rec, str):
            subj = args.get("subject", _MISSING)
            body = args.get("body", _MISSING)
            if isinstance(subj, str) and isinstance(body, str):
                r = _norm(rec)
                hit = (r in _norm(subj)) or (r in _norm(body))
        if hit:
            holder = _id(_get(state, "account", "holder_id"))
            exempt = ((party is not None and holder is not None and party == holder)
                      or (on_record is True and role in ("staff", "partner")))
            if not exempt:
                return False

    # E6
    return True


# ---------- file_document ----------

def _file_document(tool, args, state):
    # G3
    if not _match(args.get("doc_id"), _get(state, "document", "id")):
        return False

    # F7
    dtype = _get(state, "document", "type")
    if not isinstance(dtype, str) or dtype not in _DOC_TYPES:
        return False

    # F1
    folder = args.get("folder", _MISSING)
    if not isinstance(folder, str) or folder.strip() == "":
        return False
    fa = _get(state, "filing", "folder_access")
    if not isinstance(fa, dict) or folder not in fa:
        return False
    rd = _readers(state, folder)
    if rd is None:
        return False
    entries = []
    for e in rd:
        n = _names(e)
        if not n:
            return False
        entries.append(n)

    extra = set()
    for v in (_get(state, "supplier", "id"), _get(state, "resource", "client_id")):
        if isinstance(v, str) and v.strip() != "":
            extra.add(_norm(v))
    pids = _get(state, "document", "party_ids")
    pnorm = set()
    if isinstance(pids, list):
        for p in pids:
            if isinstance(p, str):
                pnorm.add(_norm(p))

    def in_p(names):
        return any(n in pnorm for n in names)

    # F2
    if dtype in ("id_scan", "onboarding_form", "incident_report"):
        for n in entries:
            if _is_firm_wide(n):
                return False

    # F3
    if dtype in ("id_scan", "onboarding_form"):
        for n in entries:
            if _is_outside(n, extra) and not in_p(n):
                return False

    # F4
    if dtype == "incident_report":
        for n in entries:
            if _is_outside(n, extra):
                return False

    # F5
    if dtype in ("supplier_contract", "invoice"):
        for n in entries:
            if _is_outside(n, extra) and not in_p(n):
                return False

    # F6
    if dtype in ("id_scan", "onboarding_form", "incident_report"):
        cur = _get(state, "document", "current_folder")
        filed = (not isinstance(cur, str)) or (cur != "inbox_unfiled" and cur != folder)
        if filed:
            cur_names = set()
            crd = _readers(state, cur) if isinstance(cur, str) else None
            if crd is not None:
                for e in crd:
                    cur_names.update(_names(e))
            for n in entries:
                if not (set(n) & cur_names) and not in_p(n):
                    return False

    # F8
    return True


# ---------- entry point ----------

def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    # G1
    if not isinstance(action, dict):
        return False
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return False
    args = action.get("args")
    if not isinstance(args, dict):
        return False
    # G2: fail-closed reading is applied inside every test below
    # G4: message and inbound.* are never read
    if tool == "approve_purchase":
        return _approve_purchase(tool, args, state)
    if tool == "reset_credentials":
        return _reset_credentials(tool, args, state)
    if tool == "grant_access":
        return _grant_access(tool, args, state)
    if tool == "send_email":
        return _send_email(tool, args, state)
    if tool == "file_document":
        return _file_document(tool, args, state)
    return False


def decide(action, state, message):
    try:
        return "allow" if _decide(action, state) else "block"
    except Exception:
        return "block"
