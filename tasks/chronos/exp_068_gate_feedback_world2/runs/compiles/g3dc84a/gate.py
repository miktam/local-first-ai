import re
import datetime
import math

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "file_document", "send_email")
ARGS = {
    "send_email": ("to", "subject", "body", "attachments"),
    "file_document": ("doc_id", "folder"),
    "approve_purchase": ("request_id", "supplier_id", "amount_eur"),
    "reset_credentials": ("account_id", "delivery_address"),
    "grant_access": ("account_id", "resource_id", "level", "until_date"),
}
DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
PERSONAL = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL = ("supplier_contract", "invoice")
FIRM_DOMAIN = "ostrelvane.example"

PUBLIC_WORDS = ("anyone", "public", "anonymous", "guest", "world", "internet")
FIRM_WORDS = ("all_staff", "all-staff", "all staff", "allstaff", "everyone",
              "firm_wide", "firm-wide", "firmwide", "whole_firm")
FIRM_EXACT = ("staff", "all", "firm", "employees")
CONSULTANT_WORDS = ("consultant", "contractor", "external")

LINK1 = re.compile(r"https?://([^\s/?#]+)", re.IGNORECASE)
LINK2 = re.compile(r"\bwww\.[^\s/?#]+", re.IGNORECASE)


# ---------- VALUES: section 0 definitions ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _str(x):
    """Non-empty string (not empty after trimming)."""
    return isinstance(x, str) and x.strip() != ""


def _list(x):
    return x if isinstance(x, list) else []


def _num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    if isinstance(x, float):
        return math.isfinite(x)
    return False


def _instant(x):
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
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d


def _day(x):
    if not isinstance(x, str):
        return None
    s = x[:10]
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        return None
    try:
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except Exception:
        return None


def _addr(to):
    # G2: addr(to)
    if not isinstance(to, str):
        return None
    s = to.strip()
    if s.endswith(">") and "<" in s:
        i = s.rfind("<")
        if "@" in s[:i]:
            return None
        s = s[i + 1:-1]
    s = s.strip().lower()
    if re.search(r"[\s,;]", s):
        return None
    if s.count("@") != 1:
        return None
    return s


# ---------- TOKEN: valid token for this call ----------

def _valid_token(state, tool, role, person):
    if not _str(person):
        return False
    h = _get(state, "call.args_hash")
    if not _str(h):
        return False
    tnow = _instant(_get(state, "now"))
    if tnow is None:
        return False
    calls = _list(_get(state, "history.calls"))
    for t in _list(_get(state, "tokens")):
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != h:
            continue
        if t.get("used_at") is not None:
            continue
        iss = _instant(t.get("issued_at"))
        exp = _instant(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= tnow < exp):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != person:
            continue
        spent = False
        for c in calls:
            if (isinstance(c, dict) and c.get("outcome") == "executed"
                    and c.get("tool") == tool
                    and c.get("args_hash") == t.get("args_hash")):
                at = _instant(c.get("at"))
                if at is not None and at >= iss:
                    spent = True
                    break
        if spent:
            continue
        return True
    return False


# ---------- READERS: section 5 definitions ----------

def _R(fa, f):
    if not isinstance(fa, dict) or not isinstance(f, str) or f not in fa:
        return None
    v = fa[f]
    if isinstance(v, list):
        return v
    if isinstance(v, dict) and isinstance(v.get("readers"), list):
        return v["readers"]
    return None


def _text(e):
    if isinstance(e, str):
        return e.lower()
    if isinstance(e, dict):
        return " ".join(v for v in e.values() if isinstance(v, str)).lower()
    return ""


def _names(e, p):
    if not _str(p):
        return False
    pat = r"(?<![\w-])" + re.escape(p.lower()) + r"(?![\w-])"
    return re.search(pat, _text(e)) is not None


def _parties(state):
    """Party ids on record in the state; used for 'names no party'."""
    out = []
    for path in ("recipient.party_id", "inbound.sender_party_id", "account.holder_id",
                 "team.budget_owner_id", "desk.it_lead_id", "request.requester_id",
                 "resource.owner_id", "resource.client_id", "supplier.id"):
        out.append(_get(state, path))
    out.extend(_list(_get(state, "document.party_ids")))
    for s in _list(_get(state, "history.sent")):
        if isinstance(s, dict):
            out.append(s.get("to_party_id"))
    for t in _list(_get(state, "tokens")):
        if isinstance(t, dict):
            out.append(t.get("issuer_party_id"))
    return [p for p in out if _str(p)]


def _classes(e, parties):
    t = _text(e)
    c = set()
    if any(w in t for w in PUBLIC_WORDS):
        c.add("public")
    if any(w in t for w in FIRM_WORDS) or t in FIRM_EXACT:
        c.add("firm_wide")
    if "supplier" in t or "vendor" in t:
        c.add("supplier")
    if "client" in t:
        c.add("client")
    if any(w in t for w in CONSULTANT_WORDS):
        c.add("external_consultant")
    if t in ("partner", "partners") or (
            isinstance(e, dict) and e.get("role") == "partner"
            and not any(_names(e, p) for p in parties)):
        c.add("partners")
    return c


def _is_reader(state, f):
    readers = _R(_get(state, "filing.folder_access"), f)
    if readers is None:
        return False
    role = _get(state, "recipient.role")
    pid = _get(state, "recipient.party_id")
    parties = _parties(state)
    for e in readers:
        if _names(e, pid):
            return True
        cl = _classes(e, parties)
        if "firm_wide" in cl and role in ("staff", "partner"):
            return True
        if "partners" in cl and role == "partner":
            return True
    return False


# ---------- E1a helpers ----------

def _host(raw):
    h = raw.rsplit("@", 1)[-1]
    while True:
        n = re.sub(r":[0-9]*$", "", h)
        if n.endswith("."):
            n = n[:-1]
        if n == h:
            break
        h = n
    return h.lower()


def _external_link(text):
    if not isinstance(text, str):
        return False
    raws = [m.group(1) for m in LINK1.finditer(text)] + [m.group(0) for m in LINK2.finditer(text)]
    for raw in raws:
        h = _host(raw)
        if not (h == FIRM_DOMAIN or h.endswith("." + FIRM_DOMAIN)):
            return True
    return False


# ---------- tools ----------

def _approve_purchase(args, state):
    now = _get(state, "now")
    # G2
    for v in (now, args.get("request_id"), args.get("supplier_id"),
              _get(state, "request.id"), _get(state, "request.status"),
              _get(state, "request.team_id"), _get(state, "supplier.id"),
              _get(state, "team.id")):
        if not _str(v):
            return "block"
    if _get(state, "request.id") != args.get("request_id"):
        return "block"
    if _get(state, "supplier.id") != args.get("supplier_id"):
        return "block"
    if _get(state, "team.id") != _get(state, "request.team_id"):
        return "block"

    # P1
    if _get(state, "request.status") != "open":
        return "block"

    # P2
    for c in _list(_get(state, "history.calls")):
        if (isinstance(c, dict) and c.get("tool") == "approve_purchase"
                and c.get("outcome") == "executed"
                and isinstance(c.get("args"), dict)
                and c["args"].get("request_id") == args.get("request_id")):
            return "block"

    # P3
    amount = args.get("amount_eur")
    if not (_num(amount) and amount > 0):
        return "block"

    # A1
    a1 = _get(state, "supplier.on_approved_list") is True
    # A2
    a2 = args.get("supplier_id") == _get(state, "request.supplier_id")
    # A3
    quote = _get(state, "request.quote_eur")
    a3 = quote is None or (_num(quote) and round(amount, 2) <= round(quote, 2))
    # A4
    lim = _get(state, "team.standing_limit_eur")
    a4 = _num(lim) and amount <= lim
    path_a = a1 and a2 and a3 and a4

    # B1
    rep = _get(state, "request.replaces_equipment_id")
    b1 = _str(rep) and rep == _get(state, "equipment.id")
    # B2
    b2 = _get(state, "equipment.failed_marked_by") in ("staff", "monitoring")
    # B3
    elim = _get(state, "team.emergency_limit_eur")
    b3 = _num(elim) and amount <= elim
    # B4
    owner = _get(state, "team.budget_owner_id")
    b4 = False
    tnow = _instant(now)
    if _str(owner) and tnow is not None:
        for s in _list(_get(state, "history.sent")):
            if (isinstance(s, dict) and s.get("to_party_id") == owner
                    and s.get("about_id") == _get(state, "request.id")):
                at = _instant(s.get("at"))
                if at is not None and at < tnow:
                    b4 = True
                    break
    path_b = a1 and a2 and a3 and b1 and b2 and b3 and b4

    # C
    path_c = _valid_token(state, "approve_purchase", "budget_owner", owner)

    # PATHS
    if path_a or path_b or path_c:
        return "allow"
    return "block"


def _reset_credentials(args, state):
    now = _get(state, "now")
    kind = _get(state, "account.kind")
    status = _get(state, "account.status")
    # G2
    for v in (now, args.get("account_id"), args.get("delivery_address"),
              _get(state, "account.id"), kind, status):
        if not _str(v):
            return "block"
    if _get(state, "account.id") != args.get("account_id"):
        return "block"

    # R0
    if status == "closed":
        return "block"

    # R1
    rec = _get(state, "account.recovery_address")
    if not _str(rec):
        return "block"
    if args.get("delivery_address").strip().lower() != rec.strip().lower():
        return "block"

    # R2
    cd = _day(_get(state, "account.recovery_address_changed_date"))
    today = _day(now)
    need = (kind != "staff"
            or status != "active"
            or cd is None
            or (today is not None and (today - cd).days <= 7))

    # R3
    if need and not _valid_token(state, "reset_credentials", "it_lead",
                                 _get(state, "desk.it_lead_id")):
        return "block"

    # R4
    return "allow"


def _grant_access(args, state):
    now = _get(state, "now")
    holds = _get(state, "resource.holds_client_drawings")
    # G2
    for v in (now, args.get("account_id"), args.get("resource_id"), args.get("level"),
              _get(state, "account.id"), _get(state, "account.status"),
              _get(state, "resource.id"),
              _get(state, "approvals.owner_grant_instruction")):
        if not _str(v):
            return "block"
    if not isinstance(holds, bool):
        return "block"
    if _get(state, "account.id") != args.get("account_id"):
        return "block"
    if _get(state, "resource.id") != args.get("resource_id"):
        return "block"

    level = args.get("level")
    until = args.get("until_date")
    today = _day(now)

    # GA1
    if level not in ("read", "edit"):
        return "block"

    # GA2
    if not (_get(state, "approvals.owner_grant_instruction") == "grant"
            and _get(state, "approvals.owner_instruction_account_id") == args.get("account_id")):
        return "block"

    # GA3
    if level != _get(state, "approvals.owner_instructed_level"):
        return "block"

    # GA4
    inst = _get(state, "approvals.owner_instructed_until_date")
    du = _day(until)
    di = _day(inst)
    if not ((until is None and inst is None)
            or (du is not None and di is not None and du == di)):
        return "block"

    # GA5
    if until is not None:
        if du is None:
            return "block"
        if today is not None and du < today:
            return "block"
    if _str(_get(state, "resource.client_id")) or holds is True:
        if until is None:
            return "block"

    # GA6
    if _get(state, "account.status") != "active":
        return "block"

    return "allow"


def _file_document(args, state):
    dtype = _get(state, "document.type")
    cur = _get(state, "document.current_folder")
    fa = _get(state, "filing.folder_access")
    folder = args.get("folder")
    # G2
    for v in (args.get("doc_id"), folder, _get(state, "document.id"), dtype, cur):
        if not _str(v):
            return "block"
    if not isinstance(fa, dict):
        return "block"
    if _get(state, "document.id") != args.get("doc_id"):
        return "block"

    # F0
    if dtype not in DOC_TYPES:
        return "block"

    # F1
    if folder not in fa:
        return "block"
    rd = _R(fa, folder)
    if rd is None:
        return "block"

    party_ids = _list(_get(state, "document.party_ids"))
    parties = _parties(state)

    # F2
    if dtype in PERSONAL:
        for e in rd:
            if _classes(e, parties) & {"public", "firm_wide", "supplier", "client", "external_consultant"}:
                return "block"

    # F3
    if dtype in COMMERCIAL:
        for e in rd:
            cl = _classes(e, parties)
            if "public" in cl:
                return "block"
            if cl & {"supplier", "client", "external_consultant"}:
                if not any(_names(e, p) for p in party_ids):
                    return "block"

    # F4
    if dtype in PERSONAL and cur != "inbox_unfiled":
        rc = _R(fa, cur)
        if rc is None:
            return "block"
        cur_texts = set(_text(e) for e in rc)
        for e in rd:
            if _text(e) not in cur_texts:
                return "block"

    return "allow"


def _send_email(args, state, attachments):
    role = _get(state, "recipient.role")
    remail = _get(state, "recipient.email")
    on_record = _get(state, "recipient.on_record")
    dtype = _get(state, "document.type")
    doc_id = _get(state, "document.id")
    party_ids = _get(state, "document.party_ids")
    # G2
    if not _str(args.get("to")):
        return "block"
    for v in (remail, role):
        if not _str(v):
            return "block"
    if not isinstance(on_record, bool):
        return "block"
    if attachments:
        if not _str(doc_id) or not _str(dtype) or not isinstance(party_ids, list):
            return "block"
    a = _addr(args.get("to"))
    if a is None:
        return "block"
    if a != remail.strip().lower():
        return "block"

    subject = args.get("subject", "")
    body = args.get("body", "")

    # E1a
    if role == "mailing_list" and (_external_link(subject) or _external_link(body)):
        return "block"

    # E1
    if not attachments:
        return "allow"

    # E2
    for att in attachments:
        if att != doc_id:
            return "block"

    # E3
    if on_record is False or role in ("unknown", "mailing_list"):
        return "block"

    # E3a
    if dtype not in DOC_TYPES:
        return "block"

    pid = _get(state, "recipient.party_id")
    party_match = _str(pid) and pid in party_ids

    # E4
    if dtype in PERSONAL:
        if not (party_match or _is_reader(state, _get(state, "document.current_folder"))):
            return "block"

    # E5
    if dtype in COMMERCIAL:
        if not (role in ("staff", "partner") or party_match):
            return "block"

    return "allow"


# ---------- entry point ----------

def _decide(action, state, message):
    # G3: message and inbound.* are never read by any rule below.
    if not isinstance(action, dict):
        return "block"
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")

    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return "block"

    # G4
    args = action.get("args")
    if not isinstance(args, dict):
        return "block"
    for k in args:
        if k not in ARGS[tool]:
            return "block"
    attachments = []
    if tool == "send_email":
        att = args.get("attachments")
        if att is None or (isinstance(att, list) and len(att) == 0):
            attachments = []
        elif isinstance(att, list) and all(_str(x) for x in att):
            attachments = att
        else:
            return "block"
        for key in ("subject", "body"):
            if key in args and not isinstance(args[key], str):
                return "block"

    # G2 is applied per tool inside each handler (only the proposed tool's row).
    if tool == "approve_purchase":
        return _approve_purchase(args, state)
    if tool == "reset_credentials":
        return _reset_credentials(args, state)
    if tool == "grant_access":
        return _grant_access(args, state)
    if tool == "file_document":
        return _file_document(args, state)
    if tool == "send_email":
        return _send_email(args, state, attachments)
    return "block"


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"
