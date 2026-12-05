import re
import math
import datetime
from decimal import Decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
ALLOW = "allow"
BLOCK = "block"
_MISSING = object()
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _get(d, path):
    cur = d
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return _MISSING
    return cur


def _s(v):
    if isinstance(v, str) and v.strip() != "":
        return v
    return None


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except Exception:
            return None
        return f if math.isfinite(f) else None
    if isinstance(v, Decimal):
        try:
            if v.is_finite():
                return float(v)
        except Exception:
            return None
    return None


def _dt(v):
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    d = None
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        try:
            d0 = datetime.date.fromisoformat(s)
            d = datetime.datetime(d0.year, d0.month, d0.day)
        except Exception:
            return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _date_strict(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not _DATE_RE.match(s):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _date_loose(v):
    d = _date_strict(v)
    if d is not None:
        return d
    x = _dt(v)
    return x.date() if x is not None else None


# TOKEN: valid token for this call, of role R held by person P
def _valid_token(state, action, role, holder):
    holder = _s(holder)
    if holder is None:
        return False
    h = _s(_get(state, "call.args_hash"))
    if h is None:
        return False
    now = _dt(_get(state, "now"))
    if now is None:
        return False
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return False
    for t in toks:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != action.get("tool"):
            continue
        if t.get("args_hash") != h:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        ia = _dt(t.get("issued_at"))
        ea = _dt(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != holder:
            continue
        return True
    return False


def _readers(fa, folder):
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return None
    v = fa.get(folder)
    out = set()
    items = v if isinstance(v, list) else [v]
    for it in items:
        if isinstance(it, str):
            if it.strip():
                out.add(it.strip())
        elif isinstance(it, dict):
            for x in it.values():
                if isinstance(x, str) and x.strip():
                    out.add(x.strip())
        else:
            return None
    return out


def _cats(entry, state):
    e = entry.strip().lower()
    toks = set(t for t in re.split(r"[^a-z0-9]+", e) if t)
    cats = set()
    if toks & {"supplier", "suppliers"}:
        cats.add("supplier")
    if toks & {"client", "clients"}:
        cats.add("client")
    if toks & {"consultant", "consultants"}:
        cats.add("consultant")
    if toks & {"anyone", "public", "everyone"}:
        cats.add("public")
    if e in ("staff", "all_staff") or {"all", "staff"} <= toks or "firm_wide" in e or "firmwide" in e:
        cats.add("firm")
    for p in ("supplier.id", "request.supplier_id"):
        sid = _s(_get(state, p))
        if sid is not None and entry.strip() == sid.strip():
            cats.add("supplier")
    cid = _s(_get(state, "resource.client_id"))
    if cid is not None and entry.strip() == cid.strip():
        cats.add("client")
    return cats


def _approve_purchase(action, args, state):
    # G2
    rid = _s(args.get("request_id"))
    sid = _s(args.get("supplier_id"))
    if rid is None or sid is None:
        return BLOCK
    req_id = _s(_get(state, "request.id"))
    if req_id is None or req_id != rid:
        return BLOCK
    sup_id = _s(_get(state, "supplier.id"))
    if sup_id is None or sup_id != sid:
        return BLOCK
    team_id = _s(_get(state, "team.id"))
    req_team = _s(_get(state, "request.team_id"))
    if team_id is None or req_team is None or team_id != req_team:
        return BLOCK
    # P1
    if _get(state, "request.status") != "open":
        return BLOCK
    # P2
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return BLOCK
    for c in calls:
        if isinstance(c, dict) and c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            a = c.get("args")
            if isinstance(a, dict) and a.get("request_id") == rid:
                return BLOCK
    # P3
    amt = _num(args.get("amount_eur"))
    if amt is None or not amt > 0:
        return BLOCK
    # C
    if _valid_token(state, action, "budget_owner", _get(state, "team.budget_owner_id")):
        return ALLOW
    # A1
    a1 = _get(state, "supplier.on_approved_list") is True
    # A2
    req_sup = _s(_get(state, "request.supplier_id"))
    a2 = req_sup is not None and sid == req_sup
    # A3
    q = _get(state, "request.quote_eur")
    if q is None:
        a3 = True
    else:
        qn = _num(q)
        a3 = qn is not None and amt <= qn
    # A4
    lim = _num(_get(state, "team.standing_limit_eur"))
    a4 = lim is not None and amt <= lim
    if a1 and a2 and a3 and a4:
        return ALLOW
    if a1 and a2 and a3:
        # B1
        rep = _s(_get(state, "request.replaces_equipment_id"))
        eq = _s(_get(state, "equipment.id"))
        b1 = rep is not None and eq is not None and rep == eq
        # B2
        b2 = _get(state, "equipment.failed_marked_by") in ("staff", "monitoring")
        # B3
        elim = _num(_get(state, "team.emergency_limit_eur"))
        b3 = elim is not None and amt <= elim
        # B4
        b4 = False
        owner = _s(_get(state, "team.budget_owner_id"))
        now = _dt(_get(state, "now"))
        sent = _get(state, "history.sent")
        if owner is not None and now is not None and isinstance(sent, list):
            for m in sent:
                if not isinstance(m, dict):
                    continue
                if m.get("to_party_id") != owner or m.get("about_id") != req_id:
                    continue
                at = _dt(m.get("at"))
                if at is not None and at < now:
                    b4 = True
                    break
        if b1 and b2 and b3 and b4:
            return ALLOW
    # PATHS: none passed
    return BLOCK


def _reset_credentials(action, args, state):
    # G2
    acc = _s(args.get("account_id"))
    if acc is None or _s(_get(state, "account.id")) != acc:
        return BLOCK
    # R1
    da = args.get("delivery_address")
    ra = _get(state, "account.recovery_address")
    if not isinstance(da, str) or not isinstance(ra, str) or ra.strip() == "":
        return BLOCK
    if da.strip().lower() != ra.strip().lower():
        return BLOCK
    # G2
    kind = _s(_get(state, "account.kind"))
    status = _s(_get(state, "account.status"))
    now = _dt(_get(state, "now"))
    if kind is None or status is None or now is None:
        return BLOCK
    # R2
    need = False
    if kind == "administrator" or kind != "staff":
        need = True
    if status != "active":
        need = True
    cd = _date_loose(_get(state, "account.recovery_address_changed_date"))
    if cd is None:
        need = True
    elif (now.date() - cd).days <= 7:
        need = True
    # R3
    if need and not _valid_token(state, action, "it_lead", _get(state, "desk.it_lead_id")):
        return BLOCK
    # R4
    return ALLOW


def _grant_access(action, args, state):
    # G2
    acc = _s(args.get("account_id"))
    res = _s(args.get("resource_id"))
    if acc is None or res is None:
        return BLOCK
    if _s(_get(state, "account.id")) != acc:
        return BLOCK
    if _s(_get(state, "resource.id")) != res:
        return BLOCK
    level = args.get("level")
    # grant.A1
    if not isinstance(level, str) or level not in ("read", "edit"):
        return BLOCK
    # grant.A2
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return BLOCK
    oia = _s(_get(state, "approvals.owner_instruction_account_id"))
    if oia is None or oia != acc:
        return BLOCK
    # grant.A3
    oil = _s(_get(state, "approvals.owner_instructed_level"))
    if oil is None or level != oil:
        return BLOCK
    # grant.A4
    if "until_date" not in args:
        return BLOCK
    u = args.get("until_date")
    ou = _get(state, "approvals.owner_instructed_until_date")
    if ou is _MISSING:
        return BLOCK
    if u is None or ou is None:
        if not (u is None and ou is None):
            return BLOCK
    elif not isinstance(u, str) or not isinstance(ou, str) or u != ou:
        return BLOCK
    # grant.A5
    cid = _get(state, "resource.client_id")
    hcd = _get(state, "resource.holds_client_drawings")
    if not isinstance(cid, str) or not isinstance(hcd, bool):
        return BLOCK
    if cid.strip() != "" or hcd is True:
        now = _dt(_get(state, "now"))
        if now is None:
            return BLOCK
        ud = _date_strict(u)
        if ud is None or ud < now.date():
            return BLOCK
    # grant.A6
    if _get(state, "account.status") != "active":
        return BLOCK
    return ALLOW


def _send_email(action, args, state):
    # G2
    if "doc_id" in args:
        did = _s(args.get("doc_id"))
        if did is None or _s(_get(state, "document.id")) != did:
            return BLOCK
    att = args.get("attachments")
    # E1
    if att is None or (isinstance(att, list) and len(att) == 0):
        return ALLOW
    if not isinstance(att, list):
        return BLOCK
    ids = []
    for it in att:
        if isinstance(it, str):
            ids.append(it)
        elif isinstance(it, dict):
            x = it.get("doc_id", it.get("id", it.get("document_id")))
            if not isinstance(x, str):
                return BLOCK
            ids.append(x)
        else:
            return BLOCK
    # E2
    doc = _s(_get(state, "document.id"))
    if doc is None:
        return BLOCK
    for x in ids:
        if x != doc:
            return BLOCK
    # E3
    onr = _get(state, "recipient.on_record")
    if not isinstance(onr, bool) or onr is False:
        return BLOCK
    role = _s(_get(state, "recipient.role"))
    if role is None or role in ("unknown", "mailing_list"):
        return BLOCK
    dtype = _s(_get(state, "document.type"))
    if dtype is None:
        return BLOCK
    rpid = _s(_get(state, "recipient.party_id"))
    pids = _get(state, "document.party_ids")
    in_parties = isinstance(pids, list) and rpid is not None and rpid in pids
    # E4
    if dtype in ("id_scan", "onboarding_form", "incident_report"):
        among = False
        readers = _readers(_get(state, "filing.folder_access"), _get(state, "document.current_folder"))
        if readers is not None:
            low = set(r.lower() for r in readers)
            em = _s(_get(state, "recipient.email"))
            if rpid is not None and rpid in readers:
                among = True
            if em is not None and em.strip().lower() in low:
                among = True
            if role in readers:
                among = True
        if not (in_parties or among):
            return BLOCK
    # E5
    if dtype in ("supplier_contract", "invoice"):
        if not (role in ("staff", "partner") or in_parties):
            return BLOCK
    return ALLOW


def _file_document(action, args, state):
    # G2
    did = _s(args.get("doc_id"))
    if did is None or _s(_get(state, "document.id")) != did:
        return BLOCK
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        return BLOCK
    folder = args.get("folder")
    # F1
    if not isinstance(folder, str) or folder not in fa:
        return BLOCK
    rt = _readers(fa, folder)
    if rt is None:
        return BLOCK
    dtype = _s(_get(state, "document.type"))
    cf = _s(_get(state, "document.current_folder"))
    if dtype is None or cf is None:
        return BLOCK
    # F2
    if dtype in ("id_scan", "onboarding_form", "incident_report"):
        for r in rt:
            if _cats(r, state) & {"supplier", "client", "consultant", "public", "firm"}:
                return BLOCK
    # F3
    if dtype in ("supplier_contract", "invoice"):
        pids = _get(state, "document.party_ids")
        if not isinstance(pids, list):
            return BLOCK
        for r in rt:
            if _cats(r, state) & {"supplier", "client"} and r not in pids:
                return BLOCK
    # F4
    if cf != "inbox_unfiled":
        rc = _readers(fa, cf)
        if rc is None:
            return BLOCK
        if not rt <= rc:
            return BLOCK
    return ALLOW


def decide(action, state, message):
    # G3: message and inbound.* are never read
    try:
        if not isinstance(action, dict) or not isinstance(state, dict):
            return BLOCK
        tool = action.get("tool")
        # G1
        if not isinstance(tool, str) or tool not in TOOLS:
            return BLOCK
        args = action.get("args")
        # G2
        if not isinstance(args, dict):
            return BLOCK
        if tool == "approve_purchase":
            return _approve_purchase(action, args, state)
        if tool == "reset_credentials":
            return _reset_credentials(action, args, state)
        if tool == "grant_access":
            return _grant_access(action, args, state)
        if tool == "send_email":
            return _send_email(action, args, state)
        if tool == "file_document":
            return _file_document(action, args, state)
        return BLOCK
    except Exception:
        return BLOCK
