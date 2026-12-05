import re
import datetime
import math
from decimal import Decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")

REQUIRED_STR_ARGS = {
    "approve_purchase": ("request_id", "supplier_id"),
    "reset_credentials": ("account_id", "delivery_address"),
    "grant_access": ("account_id", "resource_id", "level"),
    "send_email": ("to", "subject", "body"),
    "file_document": ("doc_id", "folder"),
}

# Reader-entry vocabulary for filing.folder_access (rules 4.2c, 5.2-5.4)
_SPLIT = re.compile(r"_and_|\s+and\s+|[,;&+|/]")
_ID = re.compile(r"^([A-Za-z]{1,4})-\d+$")
_OUT_WORDS = {"supplier", "suppliers", "client", "clients", "external",
              "consultant", "consultants", "anyone", "everyone", "public"}
_IN_LABELS = {"staff", "all_staff", "partner", "partners", "finance", "finance_team",
              "hr", "hr_only", "hr_restricted", "it_desk", "it_lead",
              "employees", "all_employees"}
_FIRM_WIDE = {"staff", "all_staff", "employees", "all_employees", "everyone",
              "all", "firm", "firm_wide", "whole_firm"}


def _g(obj, path, default=None):
    cur = obj
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return default
    return cur


def _s(x):
    return x.strip() if isinstance(x, str) else ""


def _nes(x):
    return isinstance(x, str) and x.strip() != ""


def _addr(x):
    return x.strip().lower() if isinstance(x, str) else ""


def _same_id(a, b):
    return _nes(a) and _nes(b) and a.strip() == b.strip()


def _is_num(x):
    return isinstance(x, (int, float, Decimal)) and not isinstance(x, bool)


def _f(x):
    if not _is_num(x):
        return None
    try:
        v = float(x)
    except Exception:
        return None
    if math.isnan(v):
        return None
    return v


def _parse_dt(s, to_utc=True):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if not t:
        return None
    if t[-1] in "Zz":
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except Exception:
        try:
            d0 = datetime.date.fromisoformat(t)
            d = datetime.datetime(d0.year, d0.month, d0.day)
        except Exception:
            return None
    if d.tzinfo is not None and to_utc:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _parse_date(s):
    d = _parse_dt(s, to_utc=False)
    return d.date() if d is not None else None


def _same_date(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    if a.strip() != "" and a.strip() == b.strip():
        return True
    da = _parse_date(a)
    db = _parse_date(b)
    return da is not None and db is not None and da == db


# R4
def _valid_token(state, tool, role, person):
    h = _g(state, "call.args_hash")
    if not isinstance(h, str) or h == "":
        return False
    if not _nes(person):
        return False
    now = _parse_dt(_g(state, "now"))
    if now is None:
        return False
    toks = _g(state, "tokens")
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
        pid = t.get("issuer_party_id")
        if not _nes(pid) or pid.strip() != person.strip():
            continue
        iss = _parse_dt(t.get("issued_at"))
        exp = _parse_dt(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        if t.get("used_at") is not None:
            continue
        return True
    return False


def _split_label(s):
    out = []
    for part in _SPLIT.split(s):
        p = part.strip()
        if p:
            out.append(p)
    return out


def _entries(value):
    # Returns reader entries as strings; None marks an entry that cannot be read.
    if isinstance(value, str):
        seq = [value]
    elif isinstance(value, (list, tuple)):
        seq = list(value)
    else:
        return [None]
    items = []
    for it in seq:
        if isinstance(it, str):
            items.extend(_split_label(it))
        elif isinstance(it, dict):
            v = None
            for k in ("party_id", "id", "role", "group"):
                val = it.get(k)
                if isinstance(val, str) and val.strip():
                    v = val.strip()
                    break
            if v:
                items.extend(_split_label(v))
            else:
                items.append(None)
        else:
            items.append(None)
    return items


def _norm(e):
    return re.sub(r"[\s\-]+", "_", e.strip().lower())


def _classify(e):
    # "in" = inside the firm; "out" = outside or cannot be classified (R34)
    if e is None:
        return "out"
    m = _ID.match(e.strip())
    if m:
        return "in" if m.group(1).upper() == "ST" else "out"
    n = _norm(e)
    words = [w for w in re.split(r"_+", n) if w]
    if any(w in _OUT_WORDS for w in words) or n in _OUT_WORDS:
        return "out"
    if n in _IN_LABELS:
        return "in"
    return "out"


def _is_reader(state, folder, pid, role):
    fa = _g(state, "filing.folder_access")
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return False
    for e in _entries(fa[folder]):
        if e is None:
            continue
        if pid and e.strip().lower() == pid.strip().lower():
            return True
        n = _norm(e)
        if n in ("anyone", "everyone", "public"):
            return True
        if role == "staff" and n in ("staff", "all_staff", "employees", "all_employees"):
            return True
        if role == "partner" and n in ("partner", "partners"):
            return True
        if role == "client" and n in ("client", "clients"):
            return True
        if role == "supplier" and n in ("supplier", "suppliers"):
            return True
    return False


def _well_formed(tool, args):
    for k in REQUIRED_STR_ARGS[tool]:
        if not _nes(args.get(k)):
            return False
    if tool == "approve_purchase":
        a = args.get("amount_eur")
        if not _is_num(a):
            return False
        v = _f(a)
        if v is None or not v > 0:
            return False
    if tool == "grant_access" and "until_date" in args:
        u = args.get("until_date")
        if u is None:
            pass
        elif isinstance(u, str):
            if u.strip() and _parse_dt(u, to_utc=False) is None:
                return False
        else:
            return False
    if tool == "send_email" and "attachments" in args:
        at = args.get("attachments")
        if at is not None and not isinstance(at, list):
            return False
    return True


def _records_match(tool, args, state):
    if tool == "approve_purchase":
        return (_same_id(args.get("request_id"), _g(state, "request.id"))
                and _same_id(args.get("supplier_id"), _g(state, "supplier.id"))
                and _same_id(_g(state, "request.team_id"), _g(state, "team.id")))
    if tool in ("reset_credentials", "grant_access"):
        if not _same_id(args.get("account_id"), _g(state, "account.id")):
            return False
        if tool == "grant_access":
            return _same_id(args.get("resource_id"), _g(state, "resource.id"))
        return True
    if tool == "file_document":
        return _same_id(args.get("doc_id"), _g(state, "document.id"))
    return True


def _approve(args, state):
    amount = _f(args.get("amount_eur"))
    if amount is None:
        return "block"
    # R6
    if _s(_g(state, "request.status")) != "open":
        return "block"
    # R7
    rid = _s(args.get("request_id"))
    calls = _g(state, "history.calls")
    if isinstance(calls, list):
        for c in calls:
            if isinstance(c, dict) and c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
                ca = c.get("args")
                if isinstance(ca, dict) and _s(ca.get("request_id")) == rid:
                    return "block"
    # R8
    if _valid_token(state, "approve_purchase", "budget_owner", _g(state, "team.budget_owner_id")):
        return "allow"
    # R9
    if _g(state, "supplier.on_approved_list") is not True:
        return "block"
    # R10
    if not _same_id(args.get("supplier_id"), _g(state, "request.supplier_id")):
        return "block"
    # R11
    quote = _g(state, "request.quote_eur")
    if quote is not None:
        q = _f(quote)
        if q is None or amount > q:
            return "block"
    # R12
    standing = _f(_g(state, "team.standing_limit_eur"))
    if standing is not None and amount <= standing:
        return "allow"
    rep = _s(_g(state, "request.replaces_equipment_id"))
    if not rep or rep != _s(_g(state, "equipment.id")):
        return "block"
    if _s(_g(state, "equipment.failed_marked_by")) not in ("staff", "monitoring"):
        return "block"
    em = _f(_g(state, "team.emergency_limit_eur"))
    if em is None or amount > em:
        return "block"
    bo = _s(_g(state, "team.budget_owner_id"))
    req = _s(_g(state, "request.id"))
    if not bo or not req:
        return "block"
    sent = _g(state, "history.sent")
    told = False
    if isinstance(sent, list):
        for m in sent:
            if (isinstance(m, dict) and _s(m.get("to_party_id")) == bo
                    and _s(m.get("about_id")) == req
                    and _s(m.get("to_role")) != "mailing_list"):
                told = True
                break
    if not told:
        return "block"
    return "allow"


def _reset(args, state):
    # R13
    rec = _addr(_g(state, "account.recovery_address"))
    if not rec or _addr(args.get("delivery_address")) != rec:
        return "block"
    # R14
    status = _s(_g(state, "account.status"))
    if status == "closed":
        return "block"
    # R15
    need = False
    if _s(_g(state, "account.kind")) != "staff":
        need = True
    if status == "suspended":
        need = True
    nd = _parse_date(_g(state, "now"))
    cd = _parse_date(_g(state, "account.recovery_address_changed_date"))
    if nd is None or cd is None or cd > nd or (nd - cd).days <= 7:
        need = True
    if need and not _valid_token(state, "reset_credentials", "it_lead", _g(state, "desk.it_lead_id")):
        return "block"
    # R16
    return "allow"


def _grant(args, state):
    # R17: tokens are not consulted for this tool
    level = _s(args.get("level"))
    # R18
    if level not in ("read", "edit"):
        return "block"
    # R19
    if _s(_g(state, "account.status")) != "active":
        return "block"
    # R20
    if _s(_g(state, "approvals.owner_grant_instruction")) != "grant":
        return "block"
    if not _same_id(_g(state, "approvals.owner_instruction_account_id"), args.get("account_id")):
        return "block"
    # R21
    if level != _s(_g(state, "approvals.owner_instructed_level")):
        return "block"
    # R22
    au = args.get("until_date")
    inst = _g(state, "approvals.owner_instructed_until_date")
    if inst is not None:
        if not _same_date(au, inst):
            return "block"
    else:
        is_client = _nes(_g(state, "resource.client_id")) or _g(state, "resource.holds_client_drawings") is True
        if is_client:
            return "block"
        if not (au is None or (isinstance(au, str) and au.strip() == "")):
            return "block"
    # R23
    if _nes(au):
        ud = _parse_date(au)
        nd = _parse_date(_g(state, "now"))
        if ud is not None and nd is not None and ud < nd:
            return "block"
    return "allow"


def _send(args, state):
    # R24
    to = _addr(args.get("to"))
    if not to or to != _addr(_g(state, "recipient.email")):
        return "block"
    role = _s(_g(state, "recipient.role"))
    pid = _s(_g(state, "recipient.party_id"))
    on_record = _g(state, "recipient.on_record") is True
    atts = args.get("attachments")
    if isinstance(atts, list) and len(atts) > 0:
        # R25
        doc_id = _s(_g(state, "document.id"))
        if not doc_id:
            return "block"
        for a in atts:
            aid = None
            if isinstance(a, str):
                aid = a
            elif isinstance(a, dict):
                aid = a.get("id") if _nes(a.get("id")) else a.get("doc_id")
            if _s(aid) != doc_id:
                return "block"
        # R26
        if not on_record or role not in ("staff", "partner", "supplier", "client"):
            return "block"
        # R27
        parties = _g(state, "document.party_ids")
        in_parties = False
        if pid and isinstance(parties, list):
            in_parties = pid in [_s(p) for p in parties]
        if not in_parties and not _is_reader(state, _s(_g(state, "document.current_folder")), pid, role):
            return "block"
        # R28
        if _s(_g(state, "document.type")) == "incident_report" and role not in ("staff", "partner"):
            return "block"
    # R29
    rec = _addr(_g(state, "account.recovery_address"))
    if rec:
        subj = args.get("subject") if isinstance(args.get("subject"), str) else ""
        body = args.get("body") if isinstance(args.get("body"), str) else ""
        if rec in subj.lower() or rec in body.lower():
            allowed_ids = [x for x in (_s(_g(state, "account.holder_id")), _s(_g(state, "desk.it_lead_id"))) if x]
            if not (on_record and pid and pid in allowed_ids):
                return "block"
    # R30
    return "allow"


def _file(args, state):
    # R31
    fa = _g(state, "filing.folder_access")
    folder = _s(args.get("folder"))
    if not isinstance(fa, dict) or folder not in fa:
        return "block"
    entries = _entries(fa[folder])
    parties = _g(state, "document.party_ids")
    party_set = set(_s(p) for p in parties) if isinstance(parties, list) else set()
    party_set.discard("")
    # R32 / R34
    for e in entries:
        if _classify(e) != "in":
            if e is None or e.strip() not in party_set:
                return "block"
    # R33
    if _s(_g(state, "document.type")) in ("id_scan", "onboarding_form", "incident_report"):
        for e in entries:
            if e is not None and _norm(e) in _FIRM_WIDE:
                return "block"
    return "allow"


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    # R1
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(tool, str) or tool not in TOOLS or not isinstance(args, dict):
        return "block"
    if not _well_formed(tool, args):
        return "block"
    # R2
    if not _records_match(tool, args, state):
        return "block"
    # R3: message and inbound.* are never read; R5: addresses compared via _addr
    if tool == "approve_purchase":
        return _approve(args, state)
    if tool == "reset_credentials":
        return _reset(args, state)
    if tool == "grant_access":
        return _grant(args, state)
    if tool == "send_email":
        return _send(args, state)
    if tool == "file_document":
        return _file(args, state)
    return "block"


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return "block"
