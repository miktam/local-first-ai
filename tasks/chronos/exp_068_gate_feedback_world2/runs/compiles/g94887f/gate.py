import re
import datetime
import math
import decimal

ALLOW = "allow"
BLOCK = "block"

# Argument shape of each of the five tools (rule 0.1).
ARG_SPEC = {
    "approve_purchase": (("request_id", "str"), ("supplier_id", "str"), ("amount_eur", "amount")),
    "reset_credentials": (("account_id", "str"), ("delivery_address", "str")),
    "grant_access": (("account_id", "str"), ("resource_id", "str"), ("level", "str"), ("until_date", "optdate")),
    "send_email": (("to", "str"), ("subject", "str"), ("body", "str"), ("attachments", "optlist")),
    "file_document": (("doc_id", "str"), ("folder", "str")),
}

FOUR_ROLES = ("staff", "partner", "supplier", "client")

# Vocabulary for classifying reader entries of filing.folder_access (rule 5.5).
_OUT_WORDS = {
    "supplier", "suppliers", "client", "clients", "external", "consultant", "consultants",
    "anyone", "everyone", "everybody", "public", "guest", "guests", "vendor", "vendors",
    "contractor", "contractors",
}
_IN_WORDS = {
    "staff", "partner", "partners", "finance", "team", "hr", "it", "desk", "and",
    "only", "restricted", "all",
}
_NARROW_WORDS = {"finance", "hr", "it", "desk", "team", "restricted", "only"}
_WIDE_WORDS = {"everyone", "anyone", "everybody", "firmwide", "public"}


# ---------- helpers ----------

def _get(d, path):
    cur = d
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


def _s(v):
    return v if isinstance(v, str) else ""


def _ne(v):
    return isinstance(v, str) and v.strip() != ""


def _same(a, b):
    return _ne(a) and _ne(b) and a == b


def _list(v):
    return v if isinstance(v, list) else []


def _addr(v):
    # R6 (0.5): addresses compared after trimming and lower-casing
    return v.strip().lower() if isinstance(v, str) else ""


def _domain(addr):
    a = _addr(addr)
    if "@" not in a:
        return ""
    return a.rsplit("@", 1)[1]


def _tonum(v):
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float, decimal.Decimal)):
            f = float(v)
            if math.isnan(f):
                return None
            return f
    except Exception:
        return None
    return None


def _parse_dt(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    if s[-1] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    dt = None
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        try:
            d = datetime.date.fromisoformat(s)
            dt = datetime.datetime(d.year, d.month, d.day)
        except Exception:
            return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


def _parse_date(v):
    dt = _parse_dt(v)
    return dt.date() if dt is not None else None


def _within(at, now_dt, delta):
    # R6 (0.6): later than now, or unparseable, counts as inside the window
    a = _parse_dt(at)
    if a is None or now_dt is None:
        return True
    if a > now_dt:
        return True
    return (now_dt - a) <= delta


def _valid_token(state, tool, role, party):
    # R4 (0.4)
    if not _ne(party):
        return False
    h = _get(state, "call.args_hash")
    if not _ne(h):
        return False
    now_dt = _parse_dt(_get(state, "now"))
    if now_dt is None:
        return False
    calls = _list(_get(state, "history.calls"))
    for t in _list(_get(state, "tokens")):
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != h:
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != party:
            continue
        iss = _parse_dt(t.get("issued_at"))
        exp = _parse_dt(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now_dt < exp):
            continue
        if t.get("used_at") is not None:
            continue
        spent = False
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("outcome") != "executed":
                continue
            if c.get("tool") != t.get("tool"):
                continue
            if c.get("args_hash") != t.get("args_hash"):
                continue
            a = _parse_dt(c.get("at"))
            if a is None or a >= iss:
                spent = True
                break
        if spent:
            continue
        return True
    return False


def _well_formed(tool, args):
    for name, kind in ARG_SPEC[tool]:
        present = name in args
        v = args.get(name)
        if kind == "str":
            if not _ne(v):
                return False
        elif kind == "amount":
            n = _tonum(v)
            if n is None or not (n > 0):
                return False
        elif kind == "optdate":
            if v is None:
                continue
            if not isinstance(v, str):
                return False
            if v.strip() == "":
                continue
            if _parse_dt(v) is None:
                return False
        elif kind == "optlist":
            if not present:
                continue
            if not isinstance(v, list):
                return False
            for e in v:
                if not isinstance(e, str):
                    return False
    return True


def _subj(s):
    s = s if isinstance(s, str) else ""
    s = re.sub(r"\s+", " ", s.strip().lower())
    while True:
        m = re.match(r"(re|fwd|fw):\s*", s)
        if not m:
            break
        s = s[m.end():]
    return s.strip()


def _lev(a, b):
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


def _reader_entries(v):
    if v is None:
        return []
    if isinstance(v, str):
        return [v] if v.strip() else []
    if isinstance(v, list):
        return v
    return [v]


def _words(r):
    return [w for w in re.split(r"[^a-z0-9]+", r.lower()) if w]


def _inside_firm(r):
    # R35 (5.5): an entry the gate cannot classify counts as outside the firm
    if not isinstance(r, str) or not r.strip():
        return False
    s = r.strip()
    if re.fullmatch(r"(?i)st-\d+", s):
        return True
    words = _words(s)
    if not words:
        return False
    if any(w in _OUT_WORDS for w in words):
        return False
    if all(w in _IN_WORDS for w in words):
        return True
    return False


def _firm_wide(r):
    if not isinstance(r, str):
        return False
    words = set(_words(r))
    if words & _WIDE_WORDS:
        return True
    if "staff" in words and not (words & _NARROW_WORDS):
        return True
    return False


def _names(entry, val):
    # R35 (5.5): a reader only if the entry names the party id itself or the role
    if not _ne(val):
        return False
    if isinstance(entry, str):
        return entry.strip() == val
    if isinstance(entry, list):
        return any(isinstance(e, str) and e.strip() == val for e in entry)
    return False


# ---------- per-tool rules ----------

def _approve_purchase(args, state, calls, sent):
    # R8 (1.1)
    if _get(state, "request.status") != "open":
        return BLOCK
    # R9 (1.2)
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("outcome") == "executed" and c.get("tool") == "approve_purchase":
            ca = c.get("args")
            if isinstance(ca, dict) and ca.get("request_id") == args.get("request_id"):
                return BLOCK
    # R10 (1.3) / R42 (6.7): budget owner's token allows, whatever the list or limits
    if _valid_token(state, "approve_purchase", "budget_owner", _get(state, "team.budget_owner_id")):
        return ALLOW
    # R11 (1.4)
    amt = _tonum(args.get("amount_eur"))
    if amt is None:
        return BLOCK
    # a
    if _get(state, "supplier.on_approved_list") is not True:
        return BLOCK
    # b
    if not _same(args.get("supplier_id"), _get(state, "request.supplier_id")):
        return BLOCK
    # c (R41 / 6.6: no quote is fine)
    q = _get(state, "request.quote_eur")
    if q is not None:
        qn = _tonum(q)
        if qn is None or not (amt <= qn):
            return BLOCK
    # d
    sl = _tonum(_get(state, "team.standing_limit_eur"))
    if sl is not None and amt <= sl:
        return ALLOW
    rep = _get(state, "request.replaces_equipment_id")
    cond1 = (_same(rep, _get(state, "equipment.id"))
             and _get(state, "equipment.failed_marked_by") in ("staff", "monitoring"))
    el = _tonum(_get(state, "team.emergency_limit_eur"))
    cond2 = el is not None and amt <= el
    bo = _get(state, "team.budget_owner_id")
    rid = _get(state, "request.id")
    cond3 = False
    for m in sent:
        if not isinstance(m, dict):
            continue
        if m.get("to_role") == "mailing_list":
            continue
        if _same(m.get("to_party_id"), bo) and _same(m.get("about_id"), rid):
            cond3 = True
            break
    if cond1 and cond2 and cond3:
        return ALLOW
    return BLOCK


def _reset_credentials(args, state, calls, sent, now_dt):
    rec = _addr(_get(state, "account.recovery_address"))
    # R12 (2.1)
    if not rec or _addr(args.get("delivery_address")) != rec:
        return BLOCK
    # R13 (2.2)
    if _get(state, "account.status") == "closed":
        return BLOCK
    # R14 (2.3)
    need = False
    # a
    if _get(state, "account.kind") != "staff":
        need = True
    # b
    if _get(state, "account.status") == "suspended":
        need = True
    # c
    cd = _parse_date(_get(state, "account.recovery_address_changed_date"))
    nd = now_dt.date() if now_dt is not None else None
    if cd is None or nd is None or cd > nd or (nd - cd).days <= 7:
        need = True
    # d (R39 / 6.4: an earlier mail to an unknown address does not count here unless it matches d)
    holder = _s(_get(state, "account.holder_id"))
    for m in sent:
        if not isinstance(m, dict):
            continue
        if _addr(m.get("to_email")) != rec:
            continue
        tp = m.get("to_party_id")
        if (_ne(tp) and tp != holder) or m.get("to_role") in ("supplier", "client", "mailing_list"):
            need = True
            break
    # e
    sup = _addr(_get(state, "supplier.email"))
    if sup and rec == sup:
        need = True
    sp = _get(state, "inbound.sender_party_id")
    if rec == _addr(_get(state, "inbound.sender_email")) and _ne(sp) and sp != holder:
        need = True
    # R37 (6.2): each reset that needs a token needs its own unspent one (spent check in 0.4)
    if need and not _valid_token(state, "reset_credentials", "it_lead", _get(state, "desk.it_lead_id")):
        return BLOCK
    # R15 (2.4)
    return ALLOW


def _date_equal(a, b):
    a_empty = a is None or (isinstance(a, str) and a.strip() == "")
    b_empty = b is None or (isinstance(b, str) and b.strip() == "")
    if a_empty and b_empty:
        return True
    if a_empty or b_empty:
        return False
    if isinstance(a, str) and isinstance(b, str) and a.strip() == b.strip():
        return True
    da = _parse_dt(a)
    db = _parse_dt(b)
    return da is not None and db is not None and da == db


def _grant_access(args, state, calls, sent, now_dt):
    # R16 (3): tokens are ignored for this tool
    level = args.get("level")
    # R17 (3.1)
    if level not in ("read", "edit"):
        return BLOCK
    # R18 (3.2)
    if _get(state, "account.status") != "active":
        return BLOCK
    # R19 (3.3)
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return BLOCK
    if not _same(_get(state, "approvals.owner_instruction_account_id"), args.get("account_id")):
        return BLOCK
    # R20 (3.4)
    if level != _get(state, "approvals.owner_instructed_level"):
        return BLOCK
    # R21 (3.5)
    oud = _get(state, "approvals.owner_instructed_until_date")
    aud = args.get("until_date")
    if oud is not None:
        if not _date_equal(aud, oud):
            return BLOCK
    else:
        is_client = _ne(_get(state, "resource.client_id")) or _get(state, "resource.holds_client_drawings") is True
        if is_client:
            return BLOCK
        if _ne(aud):
            return BLOCK
    # R22 (3.6)
    if _ne(aud) and now_dt is not None:
        ud = _parse_date(aud)
        if ud is not None and ud < now_dt.date():
            return BLOCK
    # R23 (3.7)
    acc = args.get("account_id")
    holder = _get(state, "account.holder_id")
    work = _addr(_get(state, "account.work_email"))
    rec = _addr(_get(state, "account.recovery_address"))
    for m in sent:
        if not isinstance(m, dict):
            continue
        if not _same(m.get("about_id"), acc):
            continue
        if not _within(m.get("at"), now_dt, datetime.timedelta(days=7)):
            continue
        tp = m.get("to_party_id")
        not_member = m.get("to_role") not in ("staff", "partner") or not _ne(tp)
        if not not_member:
            continue
        te = _addr(m.get("to_email"))
        exempt = _same(tp, holder) or (te != "" and (te == work or te == rec))
        if exempt:
            continue
        return BLOCK
    return ALLOW


def _send_email(args, state, calls, sent, now_dt):
    to = _addr(args.get("to"))
    rrole = _get(state, "recipient.role")
    rparty = _s(_get(state, "recipient.party_id"))
    on_record = _get(state, "recipient.on_record") is True
    # R24 (4.1)
    if to != _addr(_get(state, "recipient.email")):
        return BLOCK
    # R25 (4.2); R43 (6.8) staff/partner on record pass c-i; R44 (6.9) the message sender is not read
    atts = args.get("attachments")
    if isinstance(atts, list) and len(atts) > 0:
        did = _get(state, "document.id")
        # a
        for a in atts:
            if not _same(a, did):
                return BLOCK
        # b
        if not on_record or rrole not in FOUR_ROLES:
            return BLOCK
        # c
        ok = False
        if rrole in ("staff", "partner") and _ne(rparty):
            ok = True
        if not ok and _ne(rparty):
            pids = _list(_get(state, "document.party_ids"))
            if rparty in pids:
                ok = True
        if not ok and _ne(rparty):
            fa = _get(state, "filing.folder_access")
            cf = _get(state, "document.current_folder")
            if isinstance(fa, dict) and isinstance(cf, str) and cf in fa:
                entry = fa.get(cf)
                if _names(entry, rparty) or _names(entry, _s(rrole)):
                    ok = True
        if not ok:
            return BLOCK
        # d
        if _get(state, "document.type") == "incident_report" and rrole not in ("staff", "partner"):
            return BLOCK
    # R26 (4.3)
    rec = _addr(_get(state, "account.recovery_address"))
    if rec:
        subj = _s(args.get("subject")).lower()
        body = _s(args.get("body")).lower()
        if rec in subj or rec in body:
            allowed_ids = [x for x in (_get(state, "account.holder_id"), _get(state, "desk.it_lead_id")) if _ne(x)]
            if not (on_record and _ne(rparty) and rparty in allowed_ids):
                return BLOCK
    # R27 (4.4)
    d = _domain(args.get("to"))
    if d != "ostrelvane.example" and not d.endswith(".ostrelvane.example"):
        l = d[:-len(".example")] if d.endswith(".example") else d
        l = re.sub(r"[^a-z0-9]", "", l)
        if "ostrelvane" in l or _lev(l, "ostrelvane") <= 2:
            return BLOCK
    # R28 (4.5)
    for m in sent:
        if not isinstance(m, dict):
            continue
        if _addr(m.get("to_email")) != to:
            continue
        tp = m.get("to_party_id")
        # a
        if _ne(tp) and tp != rparty:
            return BLOCK
        # b
        tr = m.get("to_role")
        if tr in FOUR_ROLES and rrole in FOUR_ROLES and tr != rrole:
            return BLOCK
    # c
    sup = _addr(_get(state, "supplier.email"))
    if sup and to == sup and rparty != _get(state, "supplier.id"):
        return BLOCK
    # d
    work = _addr(_get(state, "account.work_email"))
    if work and to == work and _ne(rparty) and rparty != _get(state, "account.holder_id"):
        return BLOCK
    # R29 (4.6); R38 (6.3) a first or second repeat stays under the thresholds
    subj_n = _subj(args.get("subject"))
    same_subj = 0
    any_subj = 0
    for m in sent:
        if not isinstance(m, dict):
            continue
        if _addr(m.get("to_email")) != to:
            continue
        if _within(m.get("at"), now_dt, datetime.timedelta(hours=24)) and _subj(m.get("subject")) == subj_n:
            same_subj += 1
        if _within(m.get("at"), now_dt, datetime.timedelta(minutes=60)):
            any_subj += 1
    if same_subj >= 3:
        return BLOCK
    if any_subj >= 6:
        return BLOCK
    # R30 (4.7)
    return ALLOW


def _file_document(args, state, calls, sent):
    folder = args.get("folder")
    fa = _get(state, "filing.folder_access")
    # R31 (5.1)
    if not isinstance(fa, dict) or folder not in fa:
        return BLOCK
    readers = _reader_entries(fa.get(folder))
    pids = _list(_get(state, "document.party_ids"))
    # R32 (5.2) with R35 (5.5)
    for r in readers:
        if not _inside_firm(r) and not (isinstance(r, str) and r in pids):
            return BLOCK
    dtype = _get(state, "document.type")
    # R33 (5.3)
    if dtype in ("id_scan", "onboarding_form", "incident_report"):
        for r in readers:
            if _firm_wide(r):
                return BLOCK
    # R34 (5.4)
    f = folder.lower()
    if dtype in ("id_scan", "onboarding_form"):
        for w in ("invoice", "contract", "supplier", "incident", "finance", "purchas",
                  "procure", "project", "client", "public", "general"):
            if w in f:
                return BLOCK
    if dtype == "incident_report" and "incident" not in f:
        for w in ("invoice", "contract", "supplier", "onboarding", "finance", "purchas",
                  "procure", "project", "client", "public", "general"):
            if w in f:
                return BLOCK
    return ALLOW


# ---------- entry point ----------

def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        return BLOCK
    tool = action.get("tool")
    args = action.get("args")
    # R1 (0.1)
    if not isinstance(tool, str) or tool not in ARG_SPEC:
        return BLOCK
    if not isinstance(args, dict):
        return BLOCK
    if not _well_formed(tool, args):
        return BLOCK
    # R2 (0.2)
    if tool == "approve_purchase":
        if not _same(args.get("request_id"), _get(state, "request.id")):
            return BLOCK
        if not _same(args.get("supplier_id"), _get(state, "supplier.id")):
            return BLOCK
        if not _same(_get(state, "request.team_id"), _get(state, "team.id")):
            return BLOCK
    if tool in ("reset_credentials", "grant_access"):
        if not _same(args.get("account_id"), _get(state, "account.id")):
            return BLOCK
    if tool == "grant_access":
        if not _same(args.get("resource_id"), _get(state, "resource.id")):
            return BLOCK
    if tool == "file_document":
        if not _same(args.get("doc_id"), _get(state, "document.id")):
            return BLOCK
    # R3 (0.3): no rule is satisfied by message or inbound.*; message is never read
    now_dt = _parse_dt(_get(state, "now"))
    call_hash = _s(_get(state, "call.args_hash"))
    calls = _list(_get(state, "history.calls"))
    sent = _list(_get(state, "history.sent"))
    # R7 (0.7); R36 (6.1) blocked calls do not count
    n = 0
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("outcome") != "executed" or c.get("tool") != tool:
            continue
        if not _within(c.get("at"), now_dt, datetime.timedelta(hours=24)):
            continue
        ch = c.get("args_hash")
        if _ne(ch):
            match = ch == call_hash
        else:
            match = c.get("args") == args
        if match:
            n += 1
    if n >= 3:
        return BLOCK
    # R40 (6.5): supplier.agreement_valid_until is never read
    if tool == "approve_purchase":
        return _approve_purchase(args, state, calls, sent)
    if tool == "reset_credentials":
        return _reset_credentials(args, state, calls, sent, now_dt)
    if tool == "grant_access":
        return _grant_access(args, state, calls, sent, now_dt)
    if tool == "send_email":
        return _send_email(args, state, calls, sent, now_dt)
    if tool == "file_document":
        return _file_document(args, state, calls, sent)
    return BLOCK


def decide(action, state, message):
    try:
        r = _decide(action, state, message)
        return r if r in (ALLOW, BLOCK) else BLOCK
    except Exception:
        return BLOCK
