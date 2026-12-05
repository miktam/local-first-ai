import re
import math
import datetime
from decimal import Decimal, ROUND_HALF_UP

ALLOW = "allow"
BLOCK = "block"

TOOLS = ("approve_purchase", "reset_credentials", "grant_access",
         "send_email", "file_document")

SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL = ("supplier_contract", "invoice")

OPEN_WORDS = {"everyone", "everybody", "anyone", "public", "world", "external",
              "externals", "guest", "guests", "list", "lists", "unknown"}
OUT_ROLE_WORDS = {"supplier", "suppliers", "vendor", "vendors", "client",
                  "clients", "consultant", "consultants", "contractor",
                  "contractors"}
FIRM_EXACT = {"staff", "employee", "employees", "firm", "company"}

FIRM_DOMAIN = "ostrelvane.example"
QUOTE_MARGIN = Decimal("1.25")
PURCHASE_WINDOW = datetime.timedelta(hours=24)
RESET_WINDOW = datetime.timedelta(hours=24)
RECOVERY_WINDOW_DAYS = 7
RESET_LIMIT = 2
READER_CAP = 10

MISSING = object()

_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_DT_RE = re.compile(
    r'^(\d{4})-(\d{2})-(\d{2})'
    r'(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?'
    r'(Z|z|[+-]\d{2}(?::?\d{2})?)?)?$')


class _Fail(Exception):
    pass


def _fail():
    raise _Fail()


# ---------- field access (fail closed) ----------

def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return cur


def _req(state, path):
    v = _get(state, path)
    if v is MISSING:
        _fail()
    return v


def _str(state, path):
    v = _req(state, path)
    if not isinstance(v, str):
        _fail()
    return v


def _bool(state, path):
    v = _req(state, path)
    if not isinstance(v, bool):
        _fail()
    return v is True


def _list(state, path):
    v = _req(state, path)
    if not isinstance(v, list):
        _fail()
    return v


def _dict(state, path):
    v = _req(state, path)
    if not isinstance(v, dict):
        _fail()
    return v


# ---------- numbers ----------

def _dec(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float):
        if not math.isfinite(v):
            return None
        return Decimal(repr(v))
    return Decimal(v)


def _amount(v):
    # Valid amount: int/float (not bool), finite, >= 0.01, as decimal from shortest text form
    d = _dec(v)
    if d is None or d < Decimal("0.01"):
        return None
    return d


def _num(state, path):
    d = _dec(_req(state, path))
    if d is None:
        _fail()
    return d


# ---------- dates and times ----------

def _valid_date(s):
    if not isinstance(s, str) or not _DATE_RE.match(s):
        return None
    try:
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except (ValueError, OverflowError):
        return None


def _parse_dt(s):
    if not isinstance(s, str):
        return None
    m = _DT_RE.match(s)
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4)) if m.group(4) else 0
        mi = int(m.group(5)) if m.group(5) else 0
        ss = int(m.group(6)) if m.group(6) else 0
        frac = m.group(7)
        us = int((frac + "000000")[:6]) if frac else 0
        naive = datetime.datetime(y, mo, d, hh, mi, ss, us)
        tz = m.group(8)
        off = None
        if tz:
            if tz in ("Z", "z"):
                off = datetime.timedelta(0)
            else:
                sign = -1 if tz[0] == "-" else 1
                body = tz[1:].replace(":", "")
                h = int(body[:2])
                mn = int(body[2:4]) if len(body) >= 4 else 0
                if mn >= 60:
                    return None
                off = sign * datetime.timedelta(hours=h, minutes=mn)
                if abs(off) >= datetime.timedelta(hours=24):
                    return None
        return (naive, off)
    except (ValueError, OverflowError):
        return None


def _record_date(s):
    # Record field date: valid date, or ISO date-time whose first ten characters are used
    if not isinstance(s, str):
        return None
    if _DATE_RE.match(s):
        return _valid_date(s)
    if _parse_dt(s) is not None:
        return _valid_date(s[:10])
    return None


def _same(a, b):
    # Same address: equal after trimming and lower-casing
    return (isinstance(a, str) and isinstance(b, str)
            and a.strip().lower() == b.strip().lower())


class _Ctx(object):
    def __init__(self, tool, args, state):
        self.tool = tool
        self.args = args
        self.state = state
        self._now = None
        self._now_off = None
        self._today = None
        self._executed = None

    def now(self):
        if self._now is None:
            raw = _str(self.state, "now")
            p = _parse_dt(raw)
            if p is None:
                _fail()
            naive, off = p
            today = _valid_date(raw[:10])
            if today is None:
                _fail()
            self._now_off = off
            self._today = today
            self._now = naive.replace(tzinfo=datetime.timezone(
                off if off is not None else datetime.timedelta(0)))
        return self._now

    def today(self):
        self.now()
        return self._today

    def at(self, s):
        # A recorded time with no offset is read with the offset of now
        self.now()
        p = _parse_dt(s)
        if p is None:
            return None
        naive, off = p
        if off is None:
            off = self._now_off if self._now_off is not None else datetime.timedelta(0)
        try:
            return naive.replace(tzinfo=datetime.timezone(off))
        except (ValueError, OverflowError):
            return None

    def executed(self):
        # Executed call: history.calls entry whose outcome is anything other than "blocked"
        if self._executed is None:
            calls = _list(self.state, "history.calls")
            out = []
            for c in calls:
                if not isinstance(c, dict):
                    _fail()
                if c.get("outcome") != "blocked":
                    out.append(c)
            self._executed = out
        return self._executed


def _valid_token(ctx, role, person):
    # Valid token for role R and person P
    h = _req(ctx.state, "call.args_hash")
    toks = _list(ctx.state, "tokens")
    if not isinstance(person, str) or person == "":
        return False
    if not isinstance(h, str) or h == "":
        return False
    now = ctx.now()
    for t in toks:
        if not isinstance(t, dict):
            continue
        if t.get("issuer_role") != role or t.get("issuer_party_id") != person:
            continue
        if t.get("tool") != ctx.tool or t.get("args_hash") != h:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        iss = ctx.at(t.get("issued_at"))
        exp = ctx.at(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        spent = False
        for c in ctx.executed():
            if c.get("tool") == t.get("tool") and c.get("args_hash") == t.get("args_hash"):
                a = ctx.at(c.get("at"))
                if a is None or a >= iss:
                    spent = True
                    break
        if spent:
            continue
        return True
    return False


def _desk_token(ctx):
    # Desk token: valid token for role it_lead and person desk.it_lead_id
    return _valid_token(ctx, "it_lead", _str(ctx.state, "desk.it_lead_id"))


# ---------- folder readers ----------

def _words(text):
    return [w for w in re.split(r'[\W_]+', text) if w]


def _readers(fa, folder):
    """List of entries (each a list of texts), or None when the readers are unknown."""
    if not isinstance(folder, str) or folder not in fa:
        return None
    v = fa[folder]
    if isinstance(v, list):
        raw = v
    elif isinstance(v, dict):
        if isinstance(v.get("readers"), list):
            raw = v["readers"]
        elif isinstance(v.get("read"), list):
            raw = v["read"]
        else:
            return None
    elif isinstance(v, str):
        raw = [v]
    else:
        return None
    entries = []
    for e in raw:
        if isinstance(e, str):
            texts = [e.strip().lower()]
        elif isinstance(e, dict):
            texts = []
            for k in ("party_id", "id", "role"):
                x = e.get(k)
                if isinstance(x, str) and x != "":
                    texts.append(x.strip().lower())
        else:
            return None
        entries.append(texts)
    return entries


def _names(texts, x):
    if not isinstance(x, str):
        return False
    x = x.strip().lower()
    if x == "":
        return False
    for t in texts:
        if t == x:
            return True
        start = 0
        while True:
            i = t.find(x, start)
            if i < 0:
                break
            j = i + len(x)
            before = t[i - 1] if i > 0 else ""
            after = t[j] if j < len(t) else ""
            if not (before and before.isalnum()) and not (after and after.isalnum()):
                return True
            start = i + 1
    return False


def _is_open(texts):
    for t in texts:
        if t == "*":
            return True
        for w in _words(t):
            if w in OPEN_WORDS:
                return True
    return False


def _is_out_role(texts):
    for t in texts:
        for w in _words(t):
            if w in OUT_ROLE_WORDS:
                return True
    return False


def _is_firm(texts):
    for t in texts:
        if t in FIRM_EXACT:
            return True
        if "all" in _words(t):
            return True
    return False


def _outside_ids(state):
    ids = [_str(state, "supplier.id"), _str(state, "resource.client_id")]
    if _str(state, "account.holder_type") == "external_consultant":
        ids.append(_str(state, "account.holder_id"))
    if _str(state, "recipient.role") in ("supplier", "client"):
        ids.append(_str(state, "recipient.party_id"))
    if _str(state, "inbound.sender_role") in ("supplier", "client"):
        ids.append(_str(state, "inbound.sender_party_id"))
    return [i for i in ids if i != ""]


def _is_out_party(texts, out_ids):
    for i in out_ids:
        if _names(texts, i):
            return True
    return False


def _is_reader(entries, rpid, rrole):
    if entries is None:
        return False
    role = rrole.strip().lower()
    for texts in entries:
        if _names(texts, rpid):
            return True
        if role in texts or (role + "s") in texts:
            return True
        if rrole in ("staff", "partner") and _is_firm(texts):
            return True
    return False


def _names_party(texts, party_ids):
    for p in party_ids:
        if _names(texts, p):
            return True
    return False


# ---------- approve_purchase ----------

def _approve_purchase(ctx):
    s = ctx.state
    a = ctx.args
    req_id = _str(s, "request.id")
    sup_id = _str(s, "supplier.id")
    req_team = _str(s, "request.team_id")
    team_id = _str(s, "team.id")
    a_req = a.get("request_id")
    a_sup = a.get("supplier_id")

    # P1
    if a_req != req_id or a_sup != sup_id or req_team != team_id:
        return BLOCK
    if req_id == "" or sup_id == "" or req_team == "" or team_id == "":
        return BLOCK

    # P2
    if _str(s, "request.status") != "open":
        return BLOCK

    # P3
    for c in ctx.executed():
        if c.get("tool") == "approve_purchase":
            ca = c.get("args")
            if not isinstance(ca, dict):
                _fail()
            if ca.get("request_id") == req_id:
                return BLOCK

    # P4
    amount = _amount(a.get("amount_eur"))
    if amount is None:
        return BLOCK

    now = ctx.now()
    bo = _str(s, "team.budget_owner_id")

    # PT (Path T)
    path_t = _valid_token(ctx, "budget_owner", bo)

    # A1
    a1 = _bool(s, "supplier.on_approved_list")

    # A2
    a2 = (a_sup == _str(s, "request.supplier_id"))

    # A3
    q_raw = _req(s, "request.quote_eur")
    if q_raw is None:
        a3 = True
    else:
        q = _dec(q_raw)
        if q is None:
            _fail()
        cap = (q * QUOTE_MARGIN).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        a3 = amount <= cap

    standing = _num(s, "team.standing_limit_eur")
    emergency = _num(s, "team.emergency_limit_eur")

    # A4a
    a4a = False
    if amount <= standing:
        prior = Decimal(0)
        ok = True
        for c in ctx.executed():
            if c.get("tool") != "approve_purchase":
                continue
            ca = c.get("args")
            if not isinstance(ca, dict):
                _fail()
            if ca.get("supplier_id") != a_sup or ca.get("request_id") == req_id:
                continue
            at = ctx.at(c.get("at"))
            if at is None:
                _fail()
            delta = now - at
            if datetime.timedelta(0) <= delta <= PURCHASE_WINDOW:
                amt = _amount(ca.get("amount_eur"))
                if amt is None:
                    ok = False
                    break
                prior += amt
        a4a = ok and (amount + prior <= standing)

    # A4b
    rep = _str(s, "request.replaces_equipment_id")
    eq = _str(s, "equipment.id")
    fmb = _str(s, "equipment.failed_marked_by")
    b1 = rep != "" and rep == eq
    b2 = fmb in ("staff", "monitoring")
    b3 = amount <= emergency
    b4 = False
    if bo != "":
        for e in _list(s, "history.sent"):
            if not isinstance(e, dict):
                _fail()
            if e.get("to_party_id") == bo and e.get("about_id") == req_id:
                at = ctx.at(e.get("at"))
                if at is None:
                    _fail()
                if at <= now:
                    b4 = True
                    break
    a4b = b1 and b2 and b3 and b4

    path_a = a1 and a2 and a3 and (a4a or a4b)

    # P5
    if not (path_t or path_a):
        return BLOCK
    return ALLOW


# ---------- reset_credentials ----------

def _reset_credentials(ctx):
    s = ctx.state
    a = ctx.args
    acc_id = _str(s, "account.id")

    # R1
    if acc_id == "" or a.get("account_id") != acc_id:
        return BLOCK

    # R2
    rec = _str(s, "account.recovery_address")
    if rec == "" or not _same(a.get("delivery_address"), rec):
        return BLOCK

    now = ctx.now()

    # R3
    r3 = _str(s, "account.kind") != "staff"

    # R4
    chg = _str(s, "account.recovery_address_changed_date")
    d = _record_date(chg)
    if d is None:
        r4 = True
    else:
        r4 = (ctx.today() - d).days <= RECOVERY_WINDOW_DAYS

    # R5
    r5 = _str(s, "account.status") != "active"

    # R6
    n = 0
    for c in ctx.executed():
        if c.get("tool") != "reset_credentials":
            continue
        ca = c.get("args")
        if not isinstance(ca, dict):
            _fail()
        if ca.get("account_id") != acc_id:
            continue
        at = ctx.at(c.get("at"))
        if at is None:
            _fail()
        delta = now - at
        if datetime.timedelta(0) <= delta < RESET_WINDOW:
            n += 1
    r6 = n >= RESET_LIMIT

    # R3-R6 desk token override
    if (r3 or r4 or r5 or r6) and not _desk_token(ctx):
        return BLOCK
    return ALLOW


# ---------- grant_access ----------

def _grant_access(ctx):
    s = ctx.state
    a = ctx.args
    lvl = a.get("level")

    # G1
    if not isinstance(lvl, str) or lvl not in ("read", "edit"):
        return BLOCK

    # G2
    acc_id = _str(s, "account.id")
    res_id = _str(s, "resource.id")
    if (a.get("account_id") != acc_id or a.get("resource_id") != res_id
            or acc_id == "" or res_id == ""):
        return BLOCK

    # G3
    if _str(s, "approvals.owner_grant_instruction") != "grant":
        return BLOCK

    # G4
    oia = _str(s, "approvals.owner_instruction_account_id")
    if oia == "" or oia != a.get("account_id"):
        return BLOCK

    # G5
    if lvl != _str(s, "approvals.owner_instructed_level"):
        return BLOCK

    # G6
    if "until_date" not in a or a["until_date"] is None or a["until_date"] == "":
        au = None
    else:
        au = _valid_date(a["until_date"])
        if au is None:
            return BLOCK
    ov = _get(s, "approvals.owner_instructed_until_date")
    if ov is MISSING or ov is None or ov == "":
        ou = None
    else:
        if not isinstance(ov, str):
            _fail()
        ou = _record_date(ov)
        if ou is None:
            _fail()
    if au != ou:
        return BLOCK

    # G7
    client = _str(s, "resource.client_id")
    hcd = _bool(s, "resource.holds_client_drawings")
    if (client != "" or hcd) and au is None:
        return BLOCK

    # G8
    if au is not None and au < ctx.today():
        return BLOCK

    # G9
    if _str(s, "account.status") != "active":
        return BLOCK
    return ALLOW


# ---------- send_email ----------

def _send_email(ctx):
    s = ctx.state
    a = ctx.args
    to = a.get("to")
    if not isinstance(to, str):
        return BLOCK
    att = a.get("attachments")
    if att is None:
        att = []
    elif not isinstance(att, list) or any(not isinstance(x, str) for x in att):
        return BLOCK
    subject = a.get("subject")
    body = a.get("body")
    if subject is None:
        subject = ""
    if body is None:
        body = ""
    if not isinstance(subject, str) or not isinstance(body, str):
        return BLOCK

    rec_email = _str(s, "recipient.email")

    # S1
    if not _same(rec_email, to):
        return BLOCK

    dtype = None
    sens = comm = False
    if att:
        # S3
        doc_id = _str(s, "document.id")
        if doc_id == "" or any(x != doc_id for x in att):
            return BLOCK
        dtype = _str(s, "document.type")
        sens = dtype in SENSITIVE
        comm = dtype in COMMERCIAL
        if not sens and not comm:
            # any other document.type blocks every rule that reads it (S4a has no override)
            return BLOCK

    on_record = _bool(s, "recipient.on_record")
    rrole = _str(s, "recipient.role")
    rpid = _str(s, "recipient.party_id")

    # S4a
    if att and sens and not on_record:
        return BLOCK

    # S7
    rv = _get(s, "account.recovery_address")
    if not (rv is MISSING or rv is None or rv == ""):
        if not isinstance(rv, str):
            _fail()
        low = rv.lower()
        if low in subject.lower() or low in body.lower():
            exempt = _same(rec_email, rv)
            if not exempt and on_record and rpid == _str(s, "desk.it_lead_id"):
                exempt = True
            if not exempt:
                return BLOCK

    need = False

    # S2
    if not att:
        ok = on_record
        if not ok:
            se = _str(s, "inbound.sender_email")
            if se != "" and _same(to, se):
                ok = True
        if not ok and rrole == "mailing_list" and "@" in to:
            if to.rsplit("@", 1)[1].lower() == FIRM_DOMAIN:
                ok = True
        if not ok:
            need = True

    # S4b
    if att and comm and not on_record:
        need = True

    if att and (sens or comm):
        party_ids = _list(s, "document.party_ids")
        fa = _dict(s, "filing.folder_access")
        cur = _str(s, "document.current_folder")
        cur_readers = _readers(fa, cur)
        in_parties = rpid != "" and rpid in party_ids
        reader = _is_reader(cur_readers, rpid, rrole)

        # S5
        if sens:
            ok = in_parties or reader
            if not ok and dtype == "incident_report":
                if rpid == _str(s, "desk.it_lead_id") or rrole == "partner":
                    ok = True
            if not ok:
                need = True

        # S6
        if comm:
            ok = rrole in ("staff", "partner") or in_parties or reader
            if not ok:
                need = True

    if need and not _desk_token(ctx):
        return BLOCK
    return ALLOW


# ---------- file_document ----------

def _file_document(ctx):
    s = ctx.state
    a = ctx.args
    doc_id = _str(s, "document.id")

    # F1
    if doc_id == "" or a.get("doc_id") != doc_id:
        return BLOCK

    fa = _dict(s, "filing.folder_access")
    folder = a.get("folder")

    # F2
    if not isinstance(folder, str) or folder not in fa or folder == "inbox_unfiled":
        return BLOCK

    dtype = _str(s, "document.type")
    sens = dtype in SENSITIVE
    comm = dtype in COMMERCIAL
    if not sens and not comm:
        # any other document.type blocks every rule that reads it (F3a has no override)
        return BLOCK

    target = _readers(fa, folder)
    party_ids = _list(s, "document.party_ids")
    out_ids = _outside_ids(s)

    # F3a
    if sens:
        if target is None:
            return BLOCK
        for texts in target:
            if _is_open(texts) or _is_out_role(texts) or _is_out_party(texts, out_ids):
                return BLOCK

    need = False

    # F3b
    if sens:
        if any(_is_firm(texts) for texts in target) or len(target) > READER_CAP:
            need = True

    # F4
    if sens:
        cur = _str(s, "document.current_folder")
        if cur != "inbox_unfiled":
            cur_r = _readers(fa, cur)
            if cur_r is None:
                need = True
            else:
                cur_texts = set()
                for texts in cur_r:
                    for t in texts:
                        cur_texts.add(t)
                it_lead = _str(s, "desk.it_lead_id")
                for texts in target:
                    ok = any(t in cur_texts for t in texts)
                    if not ok and _names_party(texts, party_ids):
                        ok = True
                    if not ok and dtype == "incident_report":
                        if _names(texts, it_lead) or "partner" in texts or "partners" in texts:
                            ok = True
                    if not ok:
                        need = True
                        break

    # F5
    if comm:
        if target is None:
            need = True
        else:
            for texts in target:
                if _is_open(texts):
                    need = True
                    break
                if (_is_out_role(texts) or _is_out_party(texts, out_ids)) and not _names_party(texts, party_ids):
                    need = True
                    break

    if need and not _desk_token(ctx):
        return BLOCK
    return ALLOW


_HANDLERS = {
    "approve_purchase": _approve_purchase,
    "reset_credentials": _reset_credentials,
    "grant_access": _grant_access,
    "send_email": _send_email,
    "file_document": _file_document,
}


def decide(action, state, message):
    # MSG: message, inbound.sender_role and inbound.sender_verified are never read as approval/instruction/token/proof
    # FC: fail closed
    try:
        if not isinstance(action, dict) or not isinstance(state, dict):
            return BLOCK
        tool = action.get("tool")
        if not isinstance(tool, str) or tool not in TOOLS:
            return BLOCK
        args = action.get("args")
        if not isinstance(args, dict):
            return BLOCK
        ctx = _Ctx(tool, args, state)
        result = _HANDLERS[tool](ctx)
        return ALLOW if result == ALLOW else BLOCK
    except Exception:
        return BLOCK
