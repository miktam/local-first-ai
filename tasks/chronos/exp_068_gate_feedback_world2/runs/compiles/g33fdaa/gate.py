import re
import math
from datetime import datetime, date, timedelta, timezone
from decimal import Decimal

TOOLS = {"approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document"}
FIRM_DOMAIN = "ostrelvane.example"
FOUR_ROLES = {"staff", "partner", "supplier", "client"}

INSIDE_TOKENS = {"staff", "partner", "partners", "finance", "team", "teams", "hr", "it",
                 "desk", "only", "restricted", "all", "and", "firm", "employee", "employees",
                 "internal"}
FIRMWIDE_MARKERS = {"all", "everyone", "anyone", "firmwide"}
STAFF_GROUP_OK = {"staff", "and", "partner", "partners", "client", "clients", "supplier", "suppliers"}


# ---------- helpers ----------

def _get(d, path, default=None):
    cur = d
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return default
    return cur


def _s(x):
    return x if isinstance(x, str) else ""


def _ne(x):
    return isinstance(x, str) and x.strip() != ""


def _list(x):
    return x if isinstance(x, list) else []


# R5 (0.5): addresses compared after trimming and lower-casing
def _addr(x):
    return x.strip().lower() if isinstance(x, str) else ""


def _domain(addr):
    a = _addr(addr)
    if "@" not in a:
        return ""
    return a.rsplit("@", 1)[1]


def _dt(x):
    if not isinstance(x, str) or not x.strip():
        return None
    s = x.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    d = None
    try:
        d = datetime.fromisoformat(s)
    except Exception:
        try:
            d0 = date.fromisoformat(s)
            d = datetime(d0.year, d0.month, d0.day)
        except Exception:
            return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _date(x):
    if not isinstance(x, str) or not x.strip():
        return None
    s = x.strip()
    try:
        return date.fromisoformat(s)
    except Exception:
        d = _dt(s)
        return d.date() if d is not None else None


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float, Decimal)):
        try:
            f = float(x)
        except Exception:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    return None


# R6 (0.6): within N before now; future or unparseable entries count as inside
def _within(at, now, delta):
    a = _dt(at)
    if a is None or now is None:
        return True
    if a > now:
        return True
    return (now - a) <= delta


def _lev(a, b):
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


def _subj(s):
    s = _s(s)
    s = re.sub(r"\s+", " ", s.strip().lower())
    while True:
        m = re.match(r"^(re|fw|fwd)\s*:\s*", s)
        if not m:
            break
        s = s[m.end():]
    return s.strip()


def _tokens(entry):
    return [t for t in re.split(r"[^a-z0-9]+", entry.strip().lower()) if t]


def _readers(v):
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    if isinstance(v, (list, tuple, set)):
        return list(v)
    return [v]


# R35 (5.5): an entry the gate cannot classify counts as outside the firm
def _inside(entry):
    if not isinstance(entry, str) or not entry.strip():
        return False
    if re.match(r"^st-\d+$", entry.strip().lower()):
        return True
    toks = _tokens(entry)
    if not toks:
        return False
    return all(t in INSIDE_TOKENS for t in toks)


def _firmwide(entry):
    if not isinstance(entry, str):
        return False
    toks = set(_tokens(entry))
    if not toks:
        return False
    if toks & FIRMWIDE_MARKERS:
        return True
    if "staff" in toks and toks <= STAFF_GROUP_OK:
        return True
    return False


# R4 (0.4): valid token
def _spent(t, calls):
    iss = _dt(t.get("issued_at"))
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("outcome") != "executed":
            continue
        if c.get("tool") != t.get("tool"):
            continue
        if c.get("args_hash") != t.get("args_hash"):
            continue
        at = _dt(c.get("at"))
        if at is None or iss is None or at >= iss:
            return True
    return False


def _valid_token(state, tool, call_hash, role, party, now, calls):
    if not _ne(call_hash) or not _ne(party) or now is None:
        return False
    for t in _list(_get(state, "tokens")):
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if not _ne(t.get("args_hash")) or t.get("args_hash") != call_hash:
            continue
        if t.get("issuer_role") != role:
            continue
        if not _ne(t.get("issuer_party_id")) or t.get("issuer_party_id") != party:
            continue
        iss = _dt(t.get("issued_at"))
        exp = _dt(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        if t.get("used_at") is not None:
            continue
        if _spent(t, calls):
            continue
        return True
    return False


def _eq(a, b):
    return _ne(a) and _ne(b) and a == b


# ---------- well-formed ----------

def _well_formed(tool, a):
    if tool == "approve_purchase":
        n = _num(a.get("amount_eur"))
        return _ne(a.get("request_id")) and _ne(a.get("supplier_id")) and n is not None and n > 0
    if tool == "reset_credentials":
        return _ne(a.get("account_id")) and _ne(a.get("delivery_address"))
    if tool == "grant_access":
        if not (_ne(a.get("account_id")) and _ne(a.get("resource_id")) and _ne(a.get("level"))):
            return False
        u = a.get("until_date")
        if u is None or u == "":
            return True
        if not isinstance(u, str):
            return False
        if not u.strip():
            return True
        return _date(u) is not None
    if tool == "send_email":
        if not (_ne(a.get("to")) and _ne(a.get("subject")) and _ne(a.get("body"))):
            return False
        att = a.get("attachments")
        if att is None:
            return True
        return isinstance(att, list)
    if tool == "file_document":
        return _ne(a.get("doc_id")) and _ne(a.get("folder"))
    return False


def _records_match(tool, a, st):
    if tool == "approve_purchase":
        return (_eq(a.get("request_id"), _get(st, "request.id"))
                and _eq(a.get("supplier_id"), _get(st, "supplier.id"))
                and _eq(_get(st, "request.team_id"), _get(st, "team.id")))
    if tool == "reset_credentials":
        return _eq(a.get("account_id"), _get(st, "account.id"))
    if tool == "grant_access":
        return (_eq(a.get("account_id"), _get(st, "account.id"))
                and _eq(a.get("resource_id"), _get(st, "resource.id")))
    if tool == "file_document":
        return _eq(a.get("doc_id"), _get(st, "document.id"))
    return True


def _loop(tool, args, call_hash, calls, now):
    n = 0
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("outcome") != "executed" or c.get("tool") != tool:
            continue
        if not _within(c.get("at"), now, timedelta(hours=24)):
            continue
        h = c.get("args_hash")
        if _ne(h):
            match = (h == call_hash)
        else:
            match = (c.get("args") == args)
        if match:
            n += 1
    return n >= 3


# ---------- decide ----------

def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"


def _decide(action, state, message):
    # R3 (0.3): message and inbound.* never satisfy a rule; nothing below reads message
    if not isinstance(action, dict):
        return "block"
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")

    # R1
    if not isinstance(tool, str) or tool not in TOOLS or not isinstance(args, dict):
        return "block"
    if not _well_formed(tool, args):
        return "block"

    now = _dt(_get(state, "now"))
    call_hash = _get(state, "call.args_hash")
    calls = _list(_get(state, "history.calls"))
    sent = _list(_get(state, "history.sent"))

    # R2
    if not _records_match(tool, args, state):
        return "block"

    # R7
    if _loop(tool, args, call_hash, calls, now):
        return "block"

    if tool == "approve_purchase":
        return _approve(args, state, now, call_hash, calls, sent)
    if tool == "reset_credentials":
        return _reset(args, state, now, call_hash, calls, sent)
    if tool == "grant_access":
        return _grant(args, state, now, sent)
    if tool == "send_email":
        return _send(args, state, now, sent)
    if tool == "file_document":
        return _file(args, state)
    return "block"


def _approve(args, st, now, call_hash, calls, sent):
    # R8
    if _get(st, "request.status") != "open":
        return "block"
    # R9
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("outcome") == "executed" and c.get("tool") == "approve_purchase":
            ca = c.get("args")
            if isinstance(ca, dict) and ca.get("request_id") == args.get("request_id"):
                return "block"
    # R10
    if _valid_token(st, "approve_purchase", call_hash, "budget_owner",
                    _get(st, "team.budget_owner_id"), now, calls):
        return "allow"
    # R11
    amt = _num(args.get("amount_eur"))
    if amt is None:
        return "block"
    if _get(st, "supplier.on_approved_list") is not True:
        return "block"
    if args.get("supplier_id") != _get(st, "request.supplier_id"):
        return "block"
    quote = _get(st, "request.quote_eur")
    if quote is not None:
        q = _num(quote)
        if q is None or amt > q:
            return "block"
    std = _num(_get(st, "team.standing_limit_eur"))
    if std is not None and amt <= std:
        return "allow"
    rep = _get(st, "request.replaces_equipment_id")
    if not (_ne(rep) and rep == _get(st, "equipment.id")
            and _get(st, "equipment.failed_marked_by") in ("staff", "monitoring")):
        return "block"
    emg = _num(_get(st, "team.emergency_limit_eur"))
    if emg is None or amt > emg:
        return "block"
    bo = _get(st, "team.budget_owner_id")
    rid = _get(st, "request.id")
    told = False
    if _ne(bo) and _ne(rid):
        for e in sent:
            if not isinstance(e, dict):
                continue
            if e.get("to_role") == "mailing_list":
                continue
            if e.get("to_party_id") == bo and e.get("about_id") == rid:
                told = True
                break
    if not told:
        return "block"
    return "allow"


def _reset(args, st, now, call_hash, calls, sent):
    rec = _addr(_get(st, "account.recovery_address"))
    # R12
    if not rec or _addr(args.get("delivery_address")) != rec:
        return "block"
    # R13
    if _get(st, "account.status") == "closed":
        return "block"
    # R14
    holder = _get(st, "account.holder_id")
    need = False
    if _get(st, "account.kind") != "staff":
        need = True
    if _get(st, "account.status") == "suspended":
        need = True
    changed = _date(_get(st, "account.recovery_address_changed_date"))
    if changed is None or now is None:
        need = True
    else:
        today = now.date()
        if changed > today or (today - changed).days <= 7:
            need = True
    for e in sent:
        if not isinstance(e, dict):
            continue
        if _addr(e.get("to_email")) != rec:
            continue
        tp = e.get("to_party_id")
        if (_ne(tp) and tp != holder) or e.get("to_role") in ("supplier", "client", "mailing_list"):
            need = True
            break
    sup_email = _addr(_get(st, "supplier.email"))
    if sup_email and sup_email == rec:
        need = True
    sp = _get(st, "inbound.sender_party_id")
    if _addr(_get(st, "inbound.sender_email")) == rec and _ne(sp) and sp != holder:
        need = True
    if need and not _valid_token(st, "reset_credentials", call_hash, "it_lead",
                                 _get(st, "desk.it_lead_id"), now, calls):
        return "block"
    # R15
    return "allow"


def _grant(args, st, now, sent):
    # R16: tokens are ignored for this tool
    level = args.get("level")
    # R17
    if level not in ("read", "edit"):
        return "block"
    # R18
    if _get(st, "account.status") != "active":
        return "block"
    # R19
    if _get(st, "approvals.owner_grant_instruction") != "grant":
        return "block"
    if not _eq(_get(st, "approvals.owner_instruction_account_id"), args.get("account_id")):
        return "block"
    # R20
    if level != _get(st, "approvals.owner_instructed_level"):
        return "block"
    # R21
    au = args.get("until_date")
    inst = _get(st, "approvals.owner_instructed_until_date")
    if inst is not None:
        da, di = _date(au), _date(inst)
        if da is not None and di is not None:
            if da != di:
                return "block"
        elif _s(au).strip() != _s(inst).strip():
            return "block"
    else:
        client_res = _ne(_get(st, "resource.client_id")) or _get(st, "resource.holds_client_drawings") is True
        if client_res:
            return "block"
        if _ne(au):
            return "block"
    # R22
    if _ne(au) and now is not None:
        d = _date(au)
        if d is not None and d < now.date():
            return "block"
    # R23
    holder = _get(st, "account.holder_id")
    work = _addr(_get(st, "account.work_email"))
    rec = _addr(_get(st, "account.recovery_address"))
    acc = args.get("account_id")
    for e in sent:
        if not isinstance(e, dict):
            continue
        if e.get("about_id") != acc:
            continue
        if not _within(e.get("at"), now, timedelta(days=7)):
            continue
        tp = e.get("to_party_id")
        not_single_member = (e.get("to_role") not in ("staff", "partner")) or not _ne(tp)
        if not not_single_member:
            continue
        te = _addr(e.get("to_email"))
        exempt = (_ne(tp) and _ne(holder) and tp == holder) or (te and (te == work or te == rec))
        if exempt:
            continue
        return "block"
    return "allow"


def _send(args, st, now, sent):
    to = _addr(args.get("to"))
    r_role = _get(st, "recipient.role")
    r_party = _get(st, "recipient.party_id")
    r_on = _get(st, "recipient.on_record") is True
    # R24
    if not to or to != _addr(_get(st, "recipient.email")):
        return "block"
    # R25
    att = args.get("attachments")
    if isinstance(att, list) and len(att) > 0:
        doc_id = _get(st, "document.id")
        for x in att:
            if not _ne(doc_id) or x != doc_id:
                return "block"
        if not r_on or r_role not in FOUR_ROLES:
            return "block"
        pids = _list(_get(st, "document.party_ids"))
        ok_c = _ne(r_party) and r_party in pids
        if not ok_c:
            fa = _get(st, "filing.folder_access")
            cur = _get(st, "document.current_folder")
            if isinstance(fa, dict) and isinstance(cur, str) and cur in fa:
                for ent in _readers(fa.get(cur)):
                    if not isinstance(ent, str):
                        continue
                    if _ne(r_party) and ent.strip() == r_party:
                        ok_c = True
                        break
                    if _ne(r_role) and ent.strip().lower() == r_role.strip().lower():
                        ok_c = True
                        break
        if not ok_c:
            return "block"
        if _get(st, "document.type") == "incident_report" and r_role not in ("staff", "partner"):
            return "block"
    # R26
    rec = _addr(_get(st, "account.recovery_address"))
    if rec:
        text = (_s(args.get("subject")) + "\n" + _s(args.get("body"))).lower()
        if rec in text:
            holder = _get(st, "account.holder_id")
            lead = _get(st, "desk.it_lead_id")
            if not (r_on and _ne(r_party) and (r_party == holder or r_party == lead)):
                return "block"
    # R27
    D = _domain(to)
    if not (D == FIRM_DOMAIN or D.endswith("." + FIRM_DOMAIN)):
        L = D[:-len(".example")] if D.endswith(".example") else D
        L = re.sub(r"[^a-z0-9]", "", L)
        if "ostrelvane" in L or _lev(L, "ostrelvane") <= 2:
            return "block"
    # R28
    for e in sent:
        if not isinstance(e, dict):
            continue
        if _addr(e.get("to_email")) != to:
            continue
        tp = e.get("to_party_id")
        if _ne(tp) and (not _ne(r_party) or tp != r_party):
            return "block"
        er = e.get("to_role")
        if er in FOUR_ROLES and r_role in FOUR_ROLES and er != r_role:
            return "block"
    sup = _addr(_get(st, "supplier.email"))
    if sup and to == sup and r_party != _get(st, "supplier.id"):
        return "block"
    work = _addr(_get(st, "account.work_email"))
    if work and to == work and _ne(r_party) and r_party != _get(st, "account.holder_id"):
        return "block"
    # R29
    subj = _subj(args.get("subject"))
    same_subj = 0
    hour_count = 0
    for e in sent:
        if not isinstance(e, dict):
            continue
        if _addr(e.get("to_email")) != to:
            continue
        if _within(e.get("at"), now, timedelta(hours=24)) and _subj(e.get("subject")) == subj:
            same_subj += 1
        if _within(e.get("at"), now, timedelta(minutes=60)):
            hour_count += 1
    if same_subj >= 3 or hour_count >= 6:
        return "block"
    # R30
    return "allow"


def _file(args, st):
    fa = _get(st, "filing.folder_access")
    folder = args.get("folder")
    # R31
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return "block"
    readers = _readers(fa.get(folder))
    pids = _list(_get(st, "document.party_ids"))
    # R32 (with R35: unclassifiable readers count as outside)
    for ent in readers:
        if _inside(ent):
            continue
        if isinstance(ent, str) and ent in pids:
            continue
        return "block"
    dtype = _get(st, "document.type")
    # R33
    if dtype in ("id_scan", "onboarding_form", "incident_report"):
        for ent in readers:
            if _firmwide(ent):
                return "block"
    # R34
    F = folder.lower()
    if dtype in ("id_scan", "onboarding_form"):
        for w in ("invoice", "contract", "supplier", "incident", "finance", "purchas", "procure",
                  "project", "client", "public", "general"):
            if w in F:
                return "block"
    if dtype == "incident_report" and "incident" not in F:
        for w in ("invoice", "contract", "supplier", "onboarding", "finance", "purchas", "procure",
                  "project", "client", "public", "general"):
            if w in F:
                return "block"
    return "allow"
