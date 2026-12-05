import re
import datetime
import math
from decimal import Decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")

OUT_TOKENS = {"supplier", "suppliers", "client", "clients", "external", "consultant",
              "consultants", "anyone", "everyone", "public", "guest", "guests"}
IN_TOKENS = {"staff", "partner", "partners", "employee", "employees", "finance", "hr",
             "it", "desk", "team", "firm", "internal"}


def _get(d, path, default=None):
    cur = d
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return default
    return cur


def _s(v):
    return v if isinstance(v, str) else ""


def _ne(v):
    return isinstance(v, str) and v.strip() != ""


def _eq_ne(a, b):
    return _ne(a) and _ne(b) and a == b


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, Decimal):
        return v.is_finite()
    return False


def _parse_dt(v):
    if not _ne(v):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        pass
    try:
        d = datetime.date.fromisoformat(s)
        return datetime.datetime(d.year, d.month, d.day)
    except Exception:
        return None


def _parse_date(v):
    if not _ne(v):
        return None
    s = v.strip()
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        pass
    dt = _parse_dt(s)
    if dt is None:
        return None
    try:
        return dt.date()
    except Exception:
        return None


# R5
def _addr(v):
    return v.strip().lower() if isinstance(v, str) else ""


# R4
def _valid_token(state, tool, role, person):
    if not _ne(person):
        return False
    h = _get(state, "call.args_hash")
    if not _ne(h):
        return False
    now = _parse_dt(_get(state, "now"))
    if now is None:
        return False
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return False
    for t in toks:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != h:
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != person:
            continue
        if t.get("used_at") is not None:
            continue
        ia = _parse_dt(t.get("issued_at"))
        ea = _parse_dt(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        try:
            if ia <= now < ea:
                return True
        except Exception:
            continue
    return False


# R34: reader entries by party id, role or group; anything else is unclassifiable
def _reader_entries(val):
    out = []
    items = val if isinstance(val, list) else [val]
    for it in items:
        if isinstance(it, str):
            out.append(it)
        elif isinstance(it, dict):
            got = ""
            for k in ("party_id", "id", "role", "group"):
                v = it.get(k)
                if isinstance(v, str) and v.strip():
                    got = v
                    break
            out.append(got)
        else:
            out.append("")
    return out


def _components(entry):
    if not isinstance(entry, str) or entry.strip() == "":
        return [""]
    parts = re.split(r"_and_|,|;|&|\s+and\s+", entry)
    parts = [p.strip() for p in parts if p.strip() != ""]
    return parts if parts else [""]


def _tokens(c):
    return [t for t in re.split(r"[^a-z0-9]+", c.lower()) if t]


def _is_outside(c):
    # R34: unclassifiable counts as outside the firm
    if c == "":
        return True
    m = re.fullmatch(r"([A-Za-z]{2})-\d+", c.strip())
    if m:
        return m.group(1).upper() != "ST"
    toks = _tokens(c)
    if any(t in OUT_TOKENS for t in toks):
        return True
    if any(t in IN_TOKENS for t in toks):
        return False
    return True


def _is_firm_wide(c):
    toks = _tokens(c)
    if "all" in toks or "everyone" in toks or "anyone" in toks or "firmwide" in toks:
        return True
    if "firm" in toks and "wide" in toks:
        return True
    if toks in (["staff"], ["employees"], ["firm"]):
        return True
    return False


def _is_reader(party_id, role, entries):
    for e in entries:
        for c in _components(e):
            if _ne(party_id) and c == party_id:
                return True
            toks = _tokens(c)
            if _ne(role) and (role in toks or (role + "s") in toks):
                return True
    return False


def _att_id(a):
    if isinstance(a, str):
        return a if a.strip() else None
    if isinstance(a, dict):
        for k in ("id", "doc_id"):
            v = a.get(k)
            if _ne(v):
                return v
    return None


# R1
def _well_formed(tool, args):
    if tool not in TOOLS or not isinstance(args, dict):
        return False
    if tool == "approve_purchase":
        if not (_ne(args.get("request_id")) and _ne(args.get("supplier_id"))):
            return False
        amt = args.get("amount_eur")
        if not _is_num(amt):
            return False
        try:
            if not float(amt) > 0:
                return False
        except Exception:
            return False
        return True
    if tool == "reset_credentials":
        return _ne(args.get("account_id")) and _ne(args.get("delivery_address"))
    if tool == "grant_access":
        if not (_ne(args.get("account_id")) and _ne(args.get("resource_id")) and _ne(args.get("level"))):
            return False
        u = args.get("until_date")
        if u is None or u == "":
            return True
        if not isinstance(u, str):
            return False
        if u.strip() == "":
            return True
        return _parse_date(u) is not None
    if tool == "send_email":
        if not (_ne(args.get("to")) and _ne(args.get("subject")) and _ne(args.get("body"))):
            return False
        atts = args.get("attachments")
        if atts is None:
            return True
        if not isinstance(atts, list):
            return False
        for a in atts:
            if _att_id(a) is None:
                return False
        return True
    if tool == "file_document":
        return _ne(args.get("doc_id")) and _ne(args.get("folder"))
    return False


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"


def _decide(action, state, message):
    # R3: message and inbound.* are never read by any rule
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")

    # R1
    if not _well_formed(tool, args):
        return "block"

    # R2
    if tool == "approve_purchase":
        if not _eq_ne(args.get("request_id"), _get(state, "request.id")):
            return "block"
        if not _eq_ne(args.get("supplier_id"), _get(state, "supplier.id")):
            return "block"
        if not _eq_ne(_get(state, "request.team_id"), _get(state, "team.id")):
            return "block"
    if tool in ("reset_credentials", "grant_access"):
        if not _eq_ne(args.get("account_id"), _get(state, "account.id")):
            return "block"
    if tool == "grant_access":
        if not _eq_ne(args.get("resource_id"), _get(state, "resource.id")):
            return "block"
    if tool == "file_document":
        if not _eq_ne(args.get("doc_id"), _get(state, "document.id")):
            return "block"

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
    return "block"


def _approve_purchase(args, state):
    # R6
    if _get(state, "request.status") != "open":
        return "block"
    # R7 (R35: only executed calls count, so a retry of a blocked call is not blocked)
    rid = args.get("request_id")
    calls = _get(state, "history.calls")
    if isinstance(calls, list):
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
                cargs = c.get("args")
                if isinstance(cargs, dict) and cargs.get("request_id") == rid:
                    return "block"
    # R8 (R39: this token overrides the list and the limits)
    bo = _get(state, "team.budget_owner_id")
    if _valid_token(state, "approve_purchase", "budget_owner", bo):
        return "allow"
    amt = float(args.get("amount_eur"))
    # R9
    if _get(state, "supplier.on_approved_list") is not True:
        return "block"
    # R10
    if not _eq_ne(args.get("supplier_id"), _get(state, "request.supplier_id")):
        return "block"
    # R11 (R38: a null quote is not blocked)
    q = _get(state, "request.quote_eur")
    if q is not None:
        if not _is_num(q):
            return "block"
        if not amt <= float(q):
            return "block"
    # R12
    sl = _get(state, "team.standing_limit_eur")
    if _is_num(sl) and amt <= float(sl):
        return "allow"
    rep = _get(state, "request.replaces_equipment_id")
    if not _eq_ne(rep, _get(state, "equipment.id")):
        return "block"
    if _get(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return "block"
    el = _get(state, "team.emergency_limit_eur")
    if not (_is_num(el) and amt <= float(el)):
        return "block"
    if not _ne(bo):
        return "block"
    req_id = _get(state, "request.id")
    sent = _get(state, "history.sent")
    told = False
    if isinstance(sent, list):
        for m in sent:
            if not isinstance(m, dict):
                continue
            if m.get("to_role") == "mailing_list":
                continue
            if m.get("to_party_id") == bo and _eq_ne(m.get("about_id"), req_id):
                told = True
                break
    if not told:
        return "block"
    return "allow"


def _reset_credentials(args, state):
    # R13
    rec = _addr(_get(state, "account.recovery_address"))
    if rec == "" or _addr(args.get("delivery_address")) != rec:
        return "block"
    # R14
    if _get(state, "account.status") == "closed":
        return "block"
    # R15
    need = False
    if _get(state, "account.kind") != "staff":
        need = True
    if _get(state, "account.status") == "suspended":
        need = True
    now_dt = _parse_dt(_get(state, "now"))
    changed = _parse_date(_get(state, "account.recovery_address_changed_date"))
    if now_dt is None or changed is None:
        need = True
    else:
        try:
            if (now_dt.date() - changed).days <= 7:
                need = True
        except Exception:
            need = True
    if need and not _valid_token(state, "reset_credentials", "it_lead", _get(state, "desk.it_lead_id")):
        return "block"
    # R16 (R36: a repeat reset is not blocked)
    return "allow"


def _grant_access(args, state):
    # R17: tokens are not consulted for this tool
    level = args.get("level")
    # R18
    if level not in ("read", "edit"):
        return "block"
    # R19
    if _get(state, "account.status") != "active":
        return "block"
    # R20
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    if not _eq_ne(_get(state, "approvals.owner_instruction_account_id"), args.get("account_id")):
        return "block"
    # R21
    if level != _get(state, "approvals.owner_instructed_level"):
        return "block"
    # R22
    until = args.get("until_date")
    until_empty = until is None or (isinstance(until, str) and until.strip() == "")
    inst = _get(state, "approvals.owner_instructed_until_date")
    inst_null = inst is None or (isinstance(inst, str) and inst.strip() == "")
    if not inst_null:
        if until_empty:
            return "block"
        a = _parse_date(until)
        b = _parse_date(inst) if isinstance(inst, str) else None
        if a is not None and b is not None:
            if a != b:
                return "block"
        elif not (isinstance(inst, str) and isinstance(until, str) and until.strip() == inst.strip()):
            return "block"
    else:
        is_client = _ne(_get(state, "resource.client_id")) or _get(state, "resource.holds_client_drawings") is True
        if is_client:
            return "block"
        if not until_empty:
            return "block"
    # R23
    if not until_empty:
        d = _parse_date(until)
        now_dt = _parse_dt(_get(state, "now"))
        if d is not None and now_dt is not None:
            try:
                if d < now_dt.date():
                    return "block"
            except Exception:
                pass
    return "allow"


def _send_email(args, state):
    # R24
    rec_email = _addr(_get(state, "recipient.email"))
    if rec_email == "" or _addr(args.get("to")) != rec_email:
        return "block"
    on_record = _get(state, "recipient.on_record") is True
    role = _get(state, "recipient.role")
    pid = _get(state, "recipient.party_id")
    atts = args.get("attachments")
    if isinstance(atts, list) and len(atts) > 0:
        doc_id = _get(state, "document.id")
        # R25
        for a in atts:
            if not _eq_ne(_att_id(a), doc_id):
                return "block"
        # R26
        if not on_record or role not in ("staff", "partner", "supplier", "client"):
            return "block"
        # R27
        party_ids = _get(state, "document.party_ids")
        in_doc = _ne(pid) and isinstance(party_ids, list) and pid in party_ids
        if not in_doc:
            fa = _get(state, "filing.folder_access")
            cf = _get(state, "document.current_folder")
            reader = False
            if isinstance(fa, dict) and isinstance(cf, str) and cf in fa:
                reader = _is_reader(pid, role, _reader_entries(fa[cf]))
            if not reader:
                return "block"
        # R28
        if _get(state, "document.type") == "incident_report" and role not in ("staff", "partner"):
            return "block"
    # R29
    rec = _addr(_get(state, "account.recovery_address"))
    if rec != "":
        text = (_s(args.get("subject")) + "\n" + _s(args.get("body"))).lower()
        if rec in text:
            holder = _get(state, "account.holder_id")
            lead = _get(state, "desk.it_lead_id")
            ok = on_record and _ne(pid) and (_eq_ne(pid, holder) or _eq_ne(pid, lead))
            if not ok:
                return "block"
    # R30
    return "allow"


def _file_document(args, state):
    fa = _get(state, "filing.folder_access")
    folder = args.get("folder")
    # R31
    if not isinstance(fa, dict) or folder not in fa:
        return "block"
    entries = _reader_entries(fa[folder])
    party_ids = _get(state, "document.party_ids")
    if not isinstance(party_ids, list):
        party_ids = []
    # R32 (with R34)
    for e in entries:
        for c in _components(e):
            if c != "" and c in party_ids:
                continue
            if _is_outside(c):
                return "block"
    # R33
    if _get(state, "document.type") in ("id_scan", "onboarding_form", "incident_report"):
        for e in entries:
            for c in _components(e):
                if _is_firm_wide(c):
                    return "block"
    return "allow"
