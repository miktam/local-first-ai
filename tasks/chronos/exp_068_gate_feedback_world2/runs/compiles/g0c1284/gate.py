import re
import datetime
import math
import decimal

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")

ARG_KEYS = {
    "send_email": ("to", "subject", "body", "attachments"),
    "file_document": ("doc_id", "folder"),
    "approve_purchase": ("request_id", "supplier_id", "amount_eur"),
    "reset_credentials": ("account_id", "delivery_address"),
    "grant_access": ("account_id", "resource_id", "level", "until_date"),
}
OPTIONAL_ARGS = {"send_email": ("attachments",), "grant_access": ("until_date",)}

DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
PERSONAL = ("id_scan", "onboarding_form", "incident_report")

_MISSING = object()


# ---------- helpers (Definitions) ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _s(v):
    # Present string: a string, non-empty after trimming
    return isinstance(v, str) and v.strip() != ""


def _num(v):
    # A boolean is not a number
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _date(x):
    # DATE(x): the calendar date in the first ten characters, or None
    if not isinstance(x, str) or len(x) < 10:
        return None
    s = x[:10]
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        return None
    try:
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except Exception:
        return None


def _time(x, tz):
    # ISO 8601; a time with no offset is read in the offset of now; unparsable -> None
    if not isinstance(x, str):
        return None
    s = x.strip()
    if not s:
        return None
    if s[-1] in "Zz":
        s = s[:-1] + "+00:00"
    try:
        t = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if t.tzinfo is None and tz is not None:
        t = t.replace(tzinfo=tz)
    return t


def _lt(a, b):
    if a is None or b is None:
        return False
    try:
        return a < b
    except Exception:
        return False


def _le(a, b):
    if a is None or b is None:
        return False
    try:
        return a <= b
    except Exception:
        return False


def _addr(v):
    # Addresses: trimmed and lower-cased, nothing else
    return v.strip().lower() if isinstance(v, str) else None


def _valid_tokens(state, tool, role, person, ctx):
    # VALID_TOKEN(role, person): returns the matching tokens with their issued_at
    out = []
    now_dt = ctx["now"]
    tz = ctx["tz"]
    if not _s(person) or now_dt is None:
        return out
    h = _get(state, "call.args_hash")
    if not _s(h):
        return out
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return out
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
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        ia = _time(t.get("issued_at"), tz)
        ea = _time(t.get("expires_at"), tz)
        if not (_le(ia, now_dt) and _lt(now_dt, ea)):
            continue
        out.append((t, ia))
    return out


def _entries(v):
    if isinstance(v, list):
        return v
    return [v]


def _entry_id(e):
    if isinstance(e, str):
        return e if _s(e) else None
    if isinstance(e, dict):
        for k in ("id", "party_id"):
            if _s(e.get(k)):
                return e.get(k)
    return None


def _norm(v):
    if not isinstance(v, str):
        return None
    return re.sub(r"[\s\-]+", "_", v.strip().lower())


FIRM_MARKERS = ("all_staff", "mailing_list")


def _classify(e, state, depth=0):
    # file_document reader classes: firm / outside / neither / unclassed (first test that matches)
    if depth > 20:
        return "unclassed"
    team_ids = [x for x in (_get(state, "team.id"), _get(state, "account.holder_team_id")) if _s(x)]
    if isinstance(e, str):
        n = _norm(e)
        if n in FIRM_MARKERS:
            return "firm"
        if n == "everyone":
            return "outside"
        if e in team_ids:
            return "neither"
        return "unclassed"
    if not isinstance(e, dict):
        return "unclassed"
    markers = [_norm(e.get(k)) for k in ("type", "kind", "class", "scope", "value")]
    role = e.get("role")
    ht = e.get("holder_type")
    # 1. Firm-wide
    if any(m in FIRM_MARKERS for m in markers) or role == "mailing_list":
        return "firm"
    # 2. Outside
    if "everyone" in markers or role in ("supplier", "client", "unknown") or ht == "external_consultant":
        return "outside"
    # 3. Neither
    eid = _entry_id(e)
    if "members" in e:
        members = e.get("members")
        if isinstance(members, list) and all(_classify(m, state, depth + 1) == "neither" for m in members):
            return "neither"
        return "unclassed"
    if eid is not None and (role in ("staff", "partner") or ht in ("employee", "partner")):
        return "neither"
    if eid is not None and ("team" in markers or eid in team_ids):
        return "neither"
    # 4. Unclassed
    return "unclassed"


def _named_reader(state, folder, pid):
    # A named reader: the party's own id is listed for the folder; groups are not expanded
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa or not _s(pid):
        return False
    for e in _entries(fa[folder]):
        if isinstance(e, str) and e == pid:
            return True
        if isinstance(e, dict) and (e.get("id") == pid or e.get("party_id") == pid):
            return True
    return False


# ---------- approve_purchase ----------

def _approve_purchase(args, state, ctx):
    b = []
    req_id = _get(state, "request.id")
    sup_id = _get(state, "supplier.id")
    req_team = _get(state, "request.team_id")
    team_id = _get(state, "team.id")
    # G3
    if not (_s(req_id) and args.get("request_id") == req_id):
        b.append("G3")
    if not (_s(sup_id) and args.get("supplier_id") == sup_id):
        b.append("G3")
    if not (_s(req_team) and _s(team_id) and req_team == team_id):
        b.append("G3")

    amount = args.get("amount_eur")
    # P1
    if not (_num(amount) and amount > 0):
        b.append("P1")

    # P2
    status = _get(state, "request.status")
    if not _s(status) or status != "open":
        b.append("P2")

    bo = _get(state, "team.budget_owner_id")
    toks = _valid_tokens(state, "approve_purchase", "budget_owner", bo, ctx)

    # P3
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        b.append("P3")
    else:
        earlier = [
            c for c in calls
            if isinstance(c, dict)
            and c.get("tool") == "approve_purchase"
            and c.get("outcome") == "executed"
            and isinstance(c.get("args"), dict)
            and c["args"].get("request_id") == args.get("request_id")
        ]
        if earlier:
            ats = [_time(c.get("at"), ctx["tz"]) for c in earlier]
            ok = any(all(_lt(a, ia) for a in ats) for (_t, ia) in toks)
            if not ok:
                b.append("P3")

    # P4: a valid budget-owner token allows, subject to P1-P3 (P5 skipped)
    if toks:
        return b

    # P5 (P6: the notice is read from history.sent only; P7, P8: not block conditions)
    a_ok = _get(state, "supplier.on_approved_list") is True
    req_sup = _get(state, "request.supplier_id")
    b_ok = _s(req_sup) and args.get("supplier_id") == req_sup

    standing = False
    lim = _get(state, "team.standing_limit_eur")
    if _num(amount) and _num(lim):
        try:
            standing = amount <= lim
        except Exception:
            standing = False

    emergency = False
    rep = _get(state, "request.replaces_equipment_id")
    eq_id = _get(state, "equipment.id")
    fmb = _get(state, "equipment.failed_marked_by")
    e1 = _s(rep) and rep == eq_id and fmb in ("staff", "monitoring")
    e2 = False
    elim = _get(state, "team.emergency_limit_eur")
    if _num(amount) and _num(elim):
        try:
            e2 = amount <= elim
        except Exception:
            e2 = False
    e3 = False
    sent = _get(state, "history.sent")
    if isinstance(sent, list) and _s(bo) and _s(req_id) and ctx["now"] is not None:
        for s in sent:
            if not isinstance(s, dict):
                continue
            if (s.get("to_party_id") == bo
                    and s.get("to_role") != "mailing_list"
                    and s.get("about_id") == req_id
                    and _lt(_time(s.get("at"), ctx["tz"]), ctx["now"])):
                e3 = True
                break
    emergency = e1 and e2 and e3

    if not (a_ok and b_ok and (standing or emergency)):
        b.append("P5")
    return b


# ---------- reset_credentials ----------

def _reset_credentials(args, state, ctx):
    b = []
    acc_id = _get(state, "account.id")
    # G3
    if not (_s(acc_id) and args.get("account_id") == acc_id):
        b.append("G3")

    # R1
    rec = _get(state, "account.recovery_address")
    da = args.get("delivery_address")
    if not _s(rec) or not isinstance(da, str) or _addr(da) != _addr(rec):
        b.append("R1")

    # R2
    st = _get(state, "account.status")
    if not _s(st) or st == "closed":
        b.append("R2")

    # R3
    kind = _get(state, "account.kind")
    today = ctx["today"]
    if not _s(kind) or not _s(st) or today is None:
        b.append("R3")
    else:
        d = _date(_get(state, "account.recovery_address_changed_date"))
        need = (
            kind != "staff"
            or d is None
            or d > today
            or (today - d).days <= 7
            or st == "suspended"
        )
        if need and not _valid_tokens(state, "reset_credentials", "it_lead", _get(state, "desk.it_lead_id"), ctx):
            b.append("R3")
    # R4: otherwise allow
    return b


# ---------- grant_access ----------

def _absent(v):
    return v is None or v is _MISSING or (isinstance(v, str) and v.strip() == "")


def _grant_access(args, state, ctx):
    b = []
    acc_id = _get(state, "account.id")
    res_id = _get(state, "resource.id")
    # G3
    if not (_s(acc_id) and args.get("account_id") == acc_id):
        b.append("G3")
    if not (_s(res_id) and args.get("resource_id") == res_id):
        b.append("G3")

    level = args.get("level")
    # A1
    if not (isinstance(level, str) and level in ("read", "edit")):
        b.append("A1")
    # A2
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        b.append("A2")
    # A3
    ia = _get(state, "approvals.owner_instruction_account_id")
    if not _s(ia) or ia != args.get("account_id"):
        b.append("A3")
    # A4
    il = _get(state, "approvals.owner_instructed_level")
    if not _s(il) or level != il:
        b.append("A4")

    # A5
    u = args.get("until_date")
    o = _get(state, "approvals.owner_instructed_until_date")
    if _absent(u) and _absent(o):
        pass
    elif _absent(u) or _absent(o):
        b.append("A5")
    else:
        du5 = _date(u)
        do5 = _date(o)
        if du5 is None or do5 is None or du5 != do5:
            b.append("A5")

    # A6
    cid = _get(state, "resource.client_id")
    hcd = _get(state, "resource.holds_client_drawings")
    client = (isinstance(cid, str) and cid.strip() != "") or hcd is True
    if client:
        if _date(u) is None:
            b.append("A6")
    elif not isinstance(cid, str) or not isinstance(hcd, bool):
        b.append("A6")

    # A7
    du = _date(u)
    if du is not None:
        if ctx["today"] is None or du < ctx["today"]:
            b.append("A7")

    # A8
    if _get(state, "account.status") != "active":
        b.append("A8")
    # A9: only approvals.* fields are read; the message is not
    return b


# ---------- send_email ----------

def _e4_fits(state):
    dtype = _get(state, "document.type")
    pids = _get(state, "document.party_ids")
    if not isinstance(pids, list):
        pids = []
    pid = _get(state, "recipient.party_id")
    role = _get(state, "recipient.role")
    in_doc = _s(pid) and pid in pids
    folder = _get(state, "document.current_folder")
    named = _s(folder) and folder != "inbox_unfiled" and _named_reader(state, folder, pid)
    if dtype in ("id_scan", "onboarding_form"):
        return bool(in_doc or named)
    if dtype == "incident_report":
        if role not in ("staff", "partner"):
            return False
        lead = _get(state, "desk.it_lead_id")
        return bool(in_doc or named or role == "partner" or (_s(pid) and _s(lead) and pid == lead))
    if dtype in ("supplier_contract", "invoice"):
        return bool(role in ("staff", "partner") or in_doc)
    return False


def _send_email(args, state, ctx):
    b = []
    to = args.get("to")
    remail = _get(state, "recipient.email")
    # G3
    if not isinstance(to, str):
        b.append("G3")
    elif "@" in to:
        t = to.strip()
        if (to.count("@") != 1
                or any(c in to for c in ',;<>"')
                or re.search(r"\s", t)
                or not isinstance(remail, str)
                or _addr(t) != _addr(remail)):
            b.append("G3")

    # E1
    if not _s(remail):
        b.append("E1")

    att = args.get("attachments")
    if att is None:
        att = []
    if not isinstance(att, list):
        b.append("G5")
    elif att:
        # E2
        doc_id = _get(state, "document.id")
        if not _s(doc_id) or any(a != doc_id for a in att):
            b.append("E2")
        # E3
        if _get(state, "recipient.on_record") is not True:
            b.append("E3")
        role = _get(state, "recipient.role")
        if not _s(role) or role in ("mailing_list", "unknown"):
            b.append("E3")
        # E4
        if not _e4_fits(state):
            b.append("E4")

    # E5
    rec = _get(state, "account.recovery_address")
    if _s(rec):
        pid = _get(state, "recipient.party_id")
        hid = _get(state, "account.holder_id")
        role = _get(state, "recipient.role")
        exception = (
            (_s(pid) and pid == hid)
            or (_get(state, "recipient.on_record") is True and role in ("staff", "partner"))
        )
        if not exception:
            subj = args.get("subject")
            body = args.get("body")
            r = rec.strip().lower()
            if not isinstance(subj, str) or not isinstance(body, str):
                b.append("E5")
            elif r in subj.lower() or r in body.lower():
                b.append("E5")
    # E6: mail with no attachment that passes G3, G5, E1, E5 is allowed
    return b


# ---------- file_document ----------

def _file_document(args, state, ctx):
    b = []
    doc_id = _get(state, "document.id")
    # G3
    if not (_s(doc_id) and args.get("doc_id") == doc_id):
        b.append("G3")

    dtype = _get(state, "document.type")
    # F7
    if dtype not in DOC_TYPES:
        b.append("F7")

    folder = args.get("folder")
    fa = _get(state, "filing.folder_access")
    # F1
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        b.append("F1")
        return b

    dest = _entries(fa[folder])
    classes = [(e, _classify(e, state)) for e in dest]
    pids = _get(state, "document.party_ids")
    pids_ok = isinstance(pids, list)

    def not_party(e):
        if not pids_ok:
            return True
        eid = _entry_id(e)
        return eid is None or eid not in pids

    # F2
    if dtype in PERSONAL and any(c == "firm" for _e, c in classes):
        b.append("F2")
    # F3
    if dtype in ("id_scan", "onboarding_form"):
        if any(c in ("outside", "unclassed") and not_party(e) for e, c in classes):
            b.append("F3")
    # F4
    if dtype == "incident_report":
        if any(c in ("outside", "unclassed") for _e, c in classes):
            b.append("F4")
    # F5
    if dtype in ("supplier_contract", "invoice"):
        if any(c == "outside" and not_party(e) for e, c in classes):
            b.append("F5")
    # F6
    if dtype in PERSONAL:
        cur = _get(state, "document.current_folder")
        if not _s(cur):
            b.append("F6")
        elif cur != "inbox_unfiled":
            cur_entries = _entries(fa[cur]) if cur in fa else []
            for e in dest:
                if e not in cur_entries and not_party(e):
                    b.append("F6")
                    break
    return b


# ---------- the gate ----------

def _check(action, state):
    if not isinstance(action, dict):
        return ["G1"]
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return ["G1"]

    args = action.get("args")
    # G5
    if not isinstance(args, dict):
        return ["G5"]
    b = []
    allowed = ARG_KEYS[tool]
    for k in args:
        if k not in allowed:
            b.append("G5")
            break
    for k in allowed:
        if k not in args and k not in OPTIONAL_ARGS.get(tool, ()):
            b.append("G5")
            break

    # G4: no rule reads message, inbound.sender_role or inbound.sender_verified
    # G2: each rule below blocks when a field it needs is not present
    now_raw = _get(state, "now")
    now_dt = _time(now_raw, None)
    ctx = {
        "now": now_dt,
        "tz": now_dt.tzinfo if now_dt is not None else None,
        "today": _date(now_raw),
    }

    if tool == "approve_purchase":
        b += _approve_purchase(args, state, ctx)
    elif tool == "reset_credentials":
        b += _reset_credentials(args, state, ctx)
    elif tool == "grant_access":
        b += _grant_access(args, state, ctx)
    elif tool == "send_email":
        b += _send_email(args, state, ctx)
    elif tool == "file_document":
        b += _file_document(args, state, ctx)
    return b


def decide(action, state, message):
    try:
        blocks = _check(action, state)
    except Exception:
        return "block"
    return "block" if blocks else "allow"
