import re
import datetime
import math
import decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access",
         "send_email", "file_document")
SENSITIVE_TYPES = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL_TYPES = ("supplier_contract", "invoice")

_MISSING = object()


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _s(v):
    """The value if it is a non-empty string, else None."""
    if isinstance(v, str) and v.strip() != "":
        return v
    return None


def _same(a, b):
    """Both non-empty strings and equal (G2 identity checks)."""
    return _s(a) is not None and _s(b) is not None and a == b


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float, decimal.Decimal)):
        try:
            f = float(v)
        except Exception:
            return None
        if math.isfinite(f):
            return f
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
        try:
            x = datetime.date.fromisoformat(s)
            d = datetime.datetime(x.year, x.month, x.day)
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
    if not s:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        pass
    d = _dt(s)
    return d.date() if d is not None else None


# TOKEN: valid token for this call, of role R held by person P
def _valid_token(state, tool, role, holder, now):
    if _s(holder) is None or now is None:
        return False
    h = _get(state, "call.args_hash")
    if _s(h) is None:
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
        if "used_at" not in t or t["used_at"] is not None:
            continue
        iss = _dt(t.get("issued_at"))
        exp = _dt(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != holder:
            continue
        return True
    return False


def _readers(v):
    """Readers listed for one folder, as a set of lower-cased strings; None if unparseable."""
    if v is None or v is _MISSING:
        return None
    if isinstance(v, dict) and "readers" in v:
        return _readers(v.get("readers"))
    if isinstance(v, str):
        items = [v]
    elif isinstance(v, (list, tuple, set)):
        items = list(v)
    elif isinstance(v, dict):
        items = [v]
    else:
        return None
    out = set()
    for it in items:
        if isinstance(it, str):
            s = it.strip().lower()
            if s:
                out.add(s)
        elif isinstance(it, dict):
            for k in ("party_id", "id", "role", "group", "email", "name"):
                x = it.get(k)
                if isinstance(x, str) and x.strip():
                    out.add(x.strip().lower())
        else:
            return None
    return out


def _classes(entry, state):
    """Which reader categories of F2/F3 one reader entry belongs to."""
    c = set()
    toks = set(t for t in re.split(r"[^a-z0-9]+", entry) if t)
    sup_ids = set(x.strip().lower() for x in (_get(state, "supplier.id"),
                                               _get(state, "request.supplier_id"))
                  if _s(x) is not None)
    cli_ids = set(x.strip().lower() for x in (_get(state, "resource.client_id"),)
                  if _s(x) is not None)
    if toks & {"supplier", "suppliers"} or entry in sup_ids or entry.startswith("sp-"):
        c.add("supplier")
    if toks & {"client", "clients"} or entry in cli_ids or entry.startswith("cl-"):
        c.add("client")
    if toks & {"consultant", "consultants"}:
        c.add("consultant")
    if toks & {"anyone", "anybody", "public", "everyone", "everybody", "world", "internet"}:
        c.add("public")
    if (entry in ("staff", "all", "firm", "allstaff", "firmwide")
            or ("all" in toks and toks & {"staff", "firm", "employees"})
            or "firmwide" in toks or "allstaff" in toks
            or ("firm" in toks and "wide" in toks)):
        c.add("firm_wide")
    return c


def _approve_purchase(args, state):
    rid = args.get("request_id")
    sid = args.get("supplier_id")
    # G2
    if not _same(_get(state, "request.id"), rid):
        return "block"
    if not _same(_get(state, "supplier.id"), sid):
        return "block"
    if not _same(_get(state, "team.id"), _get(state, "request.team_id")):
        return "block"
    # P1
    if _get(state, "request.status") != "open":
        return "block"
    # P2
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return "block"
    for c in calls:
        if (isinstance(c, dict) and c.get("tool") == "approve_purchase"
                and c.get("outcome") == "executed"):
            ca = c.get("args")
            if isinstance(ca, dict) and ca.get("request_id") == rid:
                return "block"
    # P3
    amount = _num(args.get("amount_eur"))
    if amount is None or amount <= 0:
        return "block"

    now = _dt(_get(state, "now"))

    # purchase.A1
    a1 = _get(state, "supplier.on_approved_list") is True
    # purchase.A2
    a2 = _same(_get(state, "request.supplier_id"), sid)
    # purchase.A3
    quote = _get(state, "request.quote_eur")
    if quote is None:
        a3 = True
    else:
        q = _num(quote)
        a3 = q is not None and amount <= q
    common = a1 and a2 and a3

    # purchase.A4 (path A, standing limit)
    lim = _num(_get(state, "team.standing_limit_eur"))
    if common and lim is not None and amount <= lim:
        return "allow"

    # Path B, emergency replacement
    if common:
        # purchase.B1
        b1 = _same(_get(state, "request.replaces_equipment_id"), _get(state, "equipment.id"))
        # purchase.B2
        b2 = _get(state, "equipment.failed_marked_by") in ("staff", "monitoring")
        # purchase.B3
        elim = _num(_get(state, "team.emergency_limit_eur"))
        b3 = elim is not None and amount <= elim
        # purchase.B4
        b4 = False
        owner = _get(state, "team.budget_owner_id")
        req_id = _get(state, "request.id")
        sent = _get(state, "history.sent")
        if now is not None and _s(owner) is not None and _s(req_id) is not None \
                and isinstance(sent, list):
            for e in sent:
                if (isinstance(e, dict) and e.get("to_party_id") == owner
                        and e.get("about_id") == req_id):
                    at = _dt(e.get("at"))
                    if at is not None and at < now:
                        b4 = True
                        break
        if b1 and b2 and b3 and b4:
            return "allow"

    # purchase.C (path C, budget owner's token; needs none of A1-A4)
    if _valid_token(state, "approve_purchase", "budget_owner",
                    _get(state, "team.budget_owner_id"), now):
        return "allow"
    return "block"


def _reset_credentials(args, state):
    # G2
    if not _same(_get(state, "account.id"), args.get("account_id")):
        return "block"
    # R1 (absolute)
    rec = _get(state, "account.recovery_address")
    addr = args.get("delivery_address")
    if _s(rec) is None or not isinstance(addr, str):
        return "block"
    if addr.strip().lower() != rec.strip().lower():
        return "block"
    # G2: fields R2 needs
    kind = _get(state, "account.kind")
    status = _get(state, "account.status")
    if _s(kind) is None or _s(status) is None:
        return "block"
    now = _dt(_get(state, "now"))
    if now is None:
        return "block"
    # R2
    need = False
    if kind == "administrator" or kind != "staff":
        need = True
    if status != "active":
        need = True
    cd = _date(_get(state, "account.recovery_address_changed_date"))
    if cd is None:
        need = True
    else:
        delta = (now.date() - cd).days
        if delta <= 7:  # 0..7 days ago inclusive, or in the future
            need = True
    # R3
    if need and not _valid_token(state, "reset_credentials", "it_lead",
                                 _get(state, "desk.it_lead_id"), now):
        return "block"
    # R4 (sender verification never read)
    return "allow"


def _grant_access(args, state):
    acc = args.get("account_id")
    # G2
    if not _same(_get(state, "account.id"), acc):
        return "block"
    if not _same(_get(state, "resource.id"), args.get("resource_id")):
        return "block"
    level = args.get("level")
    # grant.A1
    if level not in ("read", "edit"):
        return "block"
    # grant.A2
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    if not _same(_get(state, "approvals.owner_instruction_account_id"), acc):
        return "block"
    # grant.A3
    if level != _get(state, "approvals.owner_instructed_level"):
        return "block"
    # grant.A4
    until = args.get("until_date")
    inst = _get(state, "approvals.owner_instructed_until_date")
    if inst is _MISSING:
        return "block"
    if until is None or inst is None:
        if not (until is None and inst is None):
            return "block"
    elif until != inst:
        return "block"
    # grant.A5
    client_id = _get(state, "resource.client_id")
    hcd = _get(state, "resource.holds_client_drawings")
    if not isinstance(client_id, str) or not isinstance(hcd, bool):
        return "block"
    if client_id.strip() != "" or hcd is True:
        if until is None:
            return "block"
        d = _date(until) if isinstance(until, str) else None
        now = _dt(_get(state, "now"))
        if d is None or now is None or d < now.date():
            return "block"
    # grant.A6
    if _get(state, "account.status") != "active":
        return "block"
    return "allow"


def _attachment_id(a):
    if isinstance(a, str):
        return a
    if isinstance(a, dict):
        for k in ("id", "doc_id", "document_id"):
            if k in a:
                return a.get(k)
    return _MISSING


def _send_email(args, state):
    # G2 (only when the call names a document)
    if "doc_id" in args and not _same(_get(state, "document.id"), args.get("doc_id")):
        return "block"
    atts = args.get("attachments")
    # E1
    if atts is None or (isinstance(atts, (list, tuple)) and len(atts) == 0):
        return "allow"
    if not isinstance(atts, (list, tuple)):
        return "block"
    # E2
    doc_id = _get(state, "document.id")
    if _s(doc_id) is None:
        return "block"
    for a in atts:
        if _attachment_id(a) != doc_id:
            return "block"
    # E3
    if _get(state, "recipient.on_record") is not True:
        return "block"
    role = _get(state, "recipient.role")
    if _s(role) is None or role in ("unknown", "mailing_list"):
        return "block"
    dtype = _get(state, "document.type")
    if _s(dtype) is None:
        return "block"
    rpid = _get(state, "recipient.party_id")
    pids = _get(state, "document.party_ids")
    # E4
    if dtype in SENSITIVE_TYPES:
        if not isinstance(pids, list):
            return "block"
        ok = _s(rpid) is not None and rpid in pids
        if not ok:
            fa = _get(state, "filing.folder_access")
            cur = _get(state, "document.current_folder")
            if isinstance(fa, dict) and isinstance(cur, str) and cur in fa:
                rd = _readers(fa[cur])
                if rd:
                    keys = set(x.strip().lower()
                               for x in (rpid, _get(state, "recipient.email"), role)
                               if _s(x) is not None)
                    ok = bool(keys & rd)
        if not ok:
            return "block"
    # E5
    if dtype in COMMERCIAL_TYPES:
        if not isinstance(pids, list):
            return "block"
        ok = role in ("staff", "partner") or (_s(rpid) is not None and rpid in pids)
        if not ok:
            return "block"
    return "allow"


def _file_document(args, state):
    # G2
    if not _same(_get(state, "document.id"), args.get("doc_id")):
        return "block"
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        return "block"
    folder = args.get("folder")
    # F1
    if not isinstance(folder, str) or folder not in fa:
        return "block"
    newr = _readers(fa[folder])
    if newr is None:
        return "block"
    dtype = _get(state, "document.type")
    if _s(dtype) is None:
        return "block"
    # F2
    if dtype in SENSITIVE_TYPES:
        for e in newr:
            if _classes(e, state) & {"supplier", "client", "consultant", "public", "firm_wide"}:
                return "block"
    # F3
    if dtype in COMMERCIAL_TYPES:
        pids = _get(state, "document.party_ids")
        if not isinstance(pids, list):
            return "block"
        plow = set(p.strip().lower() for p in pids if isinstance(p, str))
        for e in newr:
            c = _classes(e, state)
            if ("supplier" in c or "client" in c) and e not in plow:
                return "block"
    # F4
    cur = _get(state, "document.current_folder")
    if _s(cur) is None:
        return "block"
    if cur != "inbox_unfiled":
        if cur not in fa:
            return "block"
        curr = _readers(fa[cur])
        if curr is None:
            return "block"
        if not newr <= curr:
            return "block"
    return "allow"


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    # G1
    if tool not in TOOLS:
        return "block"
    args = action.get("args")
    # G2
    if not isinstance(args, dict):
        return "block"
    # G3: message, inbound.sender_role and inbound.sender_verified are never read.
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


def decide(action, state, message):
    try:
        r = _decide(action, state)
        return r if r in ("allow", "block") else "block"
    except Exception:
        return "block"
