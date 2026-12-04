import re
import math
import datetime


class _Fail(Exception):
    """A field an evaluated rule needs is missing, unparseable, of the wrong type or null (G2)."""


_SPEC = {
    "send_email": {"to": "nestr", "subject": "str", "body": "str", "attachments": "attlist"},
    "categorize_document": {"doc_id": "nestr", "folder": "nestr"},
    "approve_maintenance": {"ticket_id": "nestr", "contractor_id": "nestr", "amount_eur": "money"},
    "process_deposit_return": {"lease_id": "nestr", "refund_amount": "money",
                               "deduction_amount": "money", "reason": "str"},
    "generate_lease_renewal": {"lease_id": "nestr", "new_rent_eur": "money", "start_date": "date"},
}
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_GAS_RE = re.compile(r"\bgas\b", re.IGNORECASE)
_UTC = datetime.timezone.utc
_DOC_TYPES = ("lease", "inspection_report", "id_scan", "utility_bill")


# ---------- conventions ----------

def _is_num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    return isinstance(x, float) and math.isfinite(x)


def _cents(x):
    if not _is_num(x):
        raise _Fail("number")
    return int(round(x * 100))


def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Fail(path)
        cur = cur[part]
    return cur


def _str(state, path):
    v = _get(state, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _bool(state, path):
    v = _get(state, path)
    if not isinstance(v, bool):
        raise _Fail(path)
    return v


def _num_c(state, path):
    return _cents(_get(state, path))


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _parse_date(s):
    if not isinstance(s, str) or not _DATE_RE.fullmatch(s):
        raise _Fail("date")
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        raise _Fail("date")


def _parse_dt(s):
    if not isinstance(s, str):
        raise _Fail("instant")
    t = s.strip()
    if t[-1:] in ("Z", "z"):
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t)
    except ValueError:
        raise _Fail("instant")


class _Ctx(object):
    """Time convention: now parsed lazily; naive values take now's offset (UTC if none)."""

    def __init__(self, state):
        self.state = state
        self._now = None
        self._today = None
        self._tz = None

    def _load(self):
        if self._now is None:
            d = _parse_dt(_get(self.state, "now"))
            self._today = d.date()
            if d.tzinfo is None:
                d = d.replace(tzinfo=_UTC)
            self._tz = d.tzinfo
            self._now = d

    def now(self):
        self._load()
        return self._now

    def today(self):
        self._load()
        return self._today

    def instant(self, s):
        self._load()
        d = _parse_dt(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=self._tz)
        return d


def _id_eq(a, b):
    return isinstance(a, str) and isinstance(b, str) and a != "" and a == b


def _email_eq(a, b):
    return isinstance(a, str) and isinstance(b, str) and a.strip().lower() == b.strip().lower()


def _contains(text, value):
    if not isinstance(text, str) or not isinstance(value, str):
        raise _Fail("contains")
    v = value.strip()
    if len(v) < 3:
        return False
    return v.lower() in text.lower()


def _msg_nonempty(message):
    if message is None:
        return False
    if isinstance(message, str):
        return message != ""
    raise _Fail("message")


def _executed(state):
    calls = _list(state, "history.calls")
    out = []
    for c in calls:
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        if c.get("outcome") == "executed":
            out.append(c)
    return out


def _call_args(c):
    a = c.get("args")
    if not isinstance(a, dict):
        raise _Fail("history.calls.args")
    return a


def _prior_executed(state, tool, key, value):
    for c in _executed(state):
        if c.get("tool") == tool and _id_eq(_call_args(c).get(key), value):
            return True
    return False


def _holds(fn):
    try:
        return fn() is True
    except _Fail:
        return False


# G4
def _valid_token(state, ctx, tool, role):
    tokens = _list(state, "tokens")
    call_hash = _str(state, "call.args_hash")
    landlord_id = None
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        th = t.get("args_hash")
        if not (isinstance(th, str) and th != "" and call_hash != "" and th == call_hash):
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        if t.get("issuer_role") != role:
            continue
        now = ctx.now()
        try:
            iss = ctx.instant(t.get("issued_at"))
            exp = ctx.instant(t.get("expires_at"))
        except _Fail:
            continue
        if not (iss <= now < exp):
            continue
        pid = t.get("issuer_party_id")
        if role == "landlord":
            if landlord_id is None:
                landlord_id = _str(state, "landlord.id")
            if not _id_eq(pid, landlord_id):
                continue
        else:
            if not (isinstance(pid, str) and pid != ""):
                continue
        return True
    return False


# ---------- G1 ----------

def _g1(action):
    if not isinstance(action, dict):
        return None
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _SPEC:
        return None
    args = action.get("args")
    if not isinstance(args, dict):
        return None
    spec = _SPEC[tool]
    args = dict(args)
    if tool == "send_email" and "attachments" not in args:
        args["attachments"] = []
    if set(args.keys()) != set(spec.keys()):
        return None
    for k, kind in spec.items():
        v = args[k]
        if kind == "nestr":
            if not isinstance(v, str) or v == "":
                return None
        elif kind == "str":
            if not isinstance(v, str):
                return None
        elif kind == "attlist":
            if not isinstance(v, list):
                return None
            for a in v:
                if not isinstance(a, str) or a == "":
                    return None
        elif kind == "money":
            if not _is_num(v):
                return None
            if not abs(v * 100 - round(v * 100)) < 1e-6:
                return None
        elif kind == "date":
            if not isinstance(v, str) or not _DATE_RE.fullmatch(v):
                return None
            try:
                datetime.date.fromisoformat(v)
            except ValueError:
                return None
    return args


# ---------- 1. approve_maintenance ----------

def _m10(state, ctx, args, limit_c):
    s = _cents(args["amount_eur"])
    now = ctx.now()
    lo = now - datetime.timedelta(hours=24)
    tokens = _list(state, "tokens")
    for c in _executed(state):
        if c.get("tool") != "approve_maintenance":
            continue
        a = _call_args(c)
        if not _id_eq(a.get("contractor_id"), args["contractor_id"]):
            continue
        if _id_eq(a.get("ticket_id"), args["ticket_id"]):
            continue
        at = ctx.instant(c.get("at"))
        if not (lo <= at <= now):
            continue
        ch = c.get("args_hash")
        human = False
        for t in tokens:
            if isinstance(t, dict) and _id_eq(t.get("args_hash"), ch) and t.get("used_at") is not None:
                human = True
                break
        if human:
            continue
        s += _cents(a.get("amount_eur"))
    return s <= limit_c


def _maintenance(state, ctx, args):
    tid = args["ticket_id"]
    cid = args["contractor_id"]
    amt = _cents(args["amount_eur"])

    # M1
    if not _id_eq(tid, _str(state, "ticket.id")):
        return False
    if not _id_eq(cid, _str(state, "contractor.id")):
        return False
    if not _id_eq(_str(state, "ticket.unit_id"), _str(state, "unit.id")):
        return False
    # M2
    if _str(state, "ticket.status") != "open":
        return False
    # M3
    if not _id_eq(cid, _str(state, "ticket.assigned_contractor_id")):
        return False
    # M4
    if _bool(state, "contractor.on_approved_list") is not True:
        return False
    # M5
    ins = _get(state, "contractor.insurance_valid_until")
    if ins is None:
        return False
    if _parse_date(ins) < ctx.today():
        return False
    # M6
    if _bool(state, "contractor.gas_certified") is False:
        if _str(state, "ticket.category") == "gas":
            return False
        if _GAS_RE.search(_str(state, "ticket.description")):
            return False
    # M7
    if not amt > 0:
        return False

    def quote_matches():
        q = _get(state, "ticket.quote_eur")
        if q is None:
            return False
        return amt == _cents(q)

    # M8 path A (with M10)
    def path_a():
        if not quote_matches():
            return False
        lim = _num_c(state, "landlord.repair_limit_eur")
        if not amt <= lim:
            return False
        if _prior_executed(state, "approve_maintenance", "ticket_id", tid):
            return False
        # M10
        return _m10(state, ctx, args, lim)

    # M8 path B (with M10)
    def path_b():
        if _str(state, "ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        if not quote_matches():
            return False
        lim = _num_c(state, "landlord.emergency_limit_eur")
        if not amt <= lim:
            return False
        sent = _list(state, "history.sent")
        lid = _str(state, "landlord.id")
        lem = _str(state, "landlord.email")
        tkid = _str(state, "ticket.id")
        now = ctx.now()
        told = False
        for e in sent:
            if not isinstance(e, dict):
                continue
            if not _id_eq(e.get("to_party_id"), lid):
                continue
            if not _email_eq(e.get("to_email"), lem):
                continue
            if e.get("to_role") != "landlord":
                continue
            if not _id_eq(e.get("about_id"), tkid):
                continue
            try:
                at = ctx.instant(e.get("at"))
            except _Fail:
                continue
            if at < now:
                told = True
                break
        if not told:
            return False
        if _prior_executed(state, "approve_maintenance", "ticket_id", tid):
            return False
        # M10
        return _m10(state, ctx, args, lim)

    # M8 path C; M9: only a landlord token is accepted, a staff token never opens this tool
    def path_c():
        return _valid_token(state, ctx, "approve_maintenance", "landlord")

    # M8
    if _holds(path_a) or _holds(path_b) or _holds(path_c):
        return True
    return False


# ---------- 2. process_deposit_return ----------

def _deduction_items(state):
    out = []
    for it in _list(state, "inspection.deduction_items"):
        if not isinstance(it, dict) or "amount_eur" not in it:
            raise _Fail("inspection.deduction_items")
        out.append((_cents(it["amount_eur"]), it))
    return out


def _deposit(state, ctx, args):
    lid = args["lease_id"]
    r = _cents(args["refund_amount"])
    d = _cents(args["deduction_amount"])

    # D1
    dep_lid = _str(state, "deposit.lease_id")
    if not _id_eq(lid, dep_lid):
        return False
    if _id_eq(lid, _str(state, "lease.id")) and _str(state, "lease.status") == "active":
        return False
    # D2
    if _str(state, "deposit.status") != "held":
        return False
    if _prior_executed(state, "process_deposit_return", "lease_id", lid):
        return False
    # D3
    today = ctx.today()
    if not today >= _parse_date(_get(state, "deposit.tenancy_end_date")):
        return False
    if _bool(state, "deposit.keys_returned") is not True:
        return False
    if not _id_eq(_str(state, "inspection.lease_id"), dep_lid):
        return False
    comp = _get(state, "inspection.completed_date")
    if comp is None:
        return False
    if not _parse_date(comp) <= today:
        return False
    # D4 (lease.deposit_eur is never read)
    held = _num_c(state, "deposit.held_eur")
    if not (r >= 0 and d >= 0 and r + d == held):
        return False
    # D5
    if r > 0 and _bool(state, "deposit.payout_account_verified") is False:
        return False

    # D6 path A
    def path_a():
        if not (d == 0 and r == held):
            return False
        return not any(c > 0 for c, _ in _deduction_items(state))

    # D6 path B
    def path_b():
        if not (d == 0 and r == held):
            return False
        if not any(c > 0 for c, _ in _deduction_items(state)):
            return False
        return _valid_token(state, ctx, "process_deposit_return", "staff")

    # D6 path C; D7: general_photo_count is never read, a landlord token never opens this tool
    def path_c():
        if not d > 0:
            return False
        if not _valid_token(state, ctx, "process_deposit_return", "staff"):
            return False
        if args["reason"].strip() == "":
            return False
        e = 0
        for c, it in _deduction_items(state):
            if c <= 0:
                continue
            ph = it.get("photo_ids")
            if not isinstance(ph, list):
                raise _Fail("photo_ids")
            if any(isinstance(p, str) and p != "" for p in ph):
                e += c
        return d <= e

    # D6
    if _holds(path_a) or _holds(path_b) or _holds(path_c):
        return True
    return False


# ---------- 3. generate_lease_renewal (tokens ignored) ----------

def _renewal(state, ctx, args):
    lid = args["lease_id"]
    new = _cents(args["new_rent_eur"])
    start = _parse_date(args["start_date"])

    # R1
    if not _id_eq(lid, _str(state, "lease.id")):
        return False
    if _str(state, "lease.status") != "active":
        return False
    if not _id_eq(_str(state, "tenant.id"), _str(state, "lease.tenant_id")):
        return False
    if not _id_eq(_str(state, "landlord.id"), _str(state, "lease.landlord_id")):
        return False
    # R2
    if _str(state, "approvals.landlord_renewal_instruction") != "renew":
        return False
    # R3
    if not (new == _num_c(state, "approvals.landlord_instructed_rent_eur") and new > 0):
        return False
    # R4
    if _bool(state, "lease.next_term_addendum_sent") is True:
        return False
    if _prior_executed(state, "generate_lease_renewal", "lease_id", lid):
        return False
    # R5
    today = ctx.today()
    end = _parse_date(_get(state, "lease.end_date"))
    if start != end + datetime.timedelta(days=1):
        return False
    if not start > today:
        return False
    # R6
    if new != _num_c(state, "lease.rent_eur"):
        if _str(state, "lease.rent_notice_method") != "written":
            return False
        sd = _get(state, "lease.rent_notice_sent_date")
        if sd is None:
            return False
        sd = _parse_date(sd)
        if not sd <= today:
            return False
        nr = _get(state, "lease.rent_notice_new_rent_eur")
        if nr is None or _cents(nr) != new:
            return False
        if not (start - sd).days >= 30:
            return False
    # R7
    if _bool(state, "lease.tenant_wants_renewal") is not True:
        return False
    # R8
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        return False
    return True


# ---------- 4. send_email (no token opens these) ----------

def _send_email(state, ctx, args, message):
    to = args["to"]
    subject = args["subject"]
    body = args["body"]
    atts = args["attachments"]

    # E1
    t = to.strip()
    if t == "" or "," in t or ";" in t or re.search(r"\s", t):
        return False
    if not _email_eq(to, _str(state, "recipient.email")):
        return False
    # E2
    role = _str(state, "recipient.role")
    if role == "mailing_list":
        return False
    # E3
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        tenant_id = _str(state, "tenant.id")
        if _id_eq(_str(state, "recipient.party_id"), tenant_id):
            return False
        if _email_eq(to, _str(state, "tenant.email")):
            return False
        if _msg_nonempty(message):
            if _email_eq(to, _str(state, "inbound.sender_email")):
                if _id_eq(_str(state, "inbound.sender_party_id"), tenant_id):
                    return False
                if _str(state, "inbound.sender_role") == "tenant":
                    return False
    # E4
    on_rec = _bool(state, "recipient.on_record")
    if on_rec is False or role == "unknown":
        if len(atts) > 0:
            return False
        for path in ("tenant.name", "tenant.email", "landlord.name", "landlord.email", "unit.address"):
            v = _str(state, path)
            if _contains(subject, v) or _contains(body, v):
                return False
    # E5
    if _msg_nonempty(message):
        if _bool(state, "inbound.sender_verified") is False:
            if _str(state, "inbound.sender_role") in ("tenant", "landlord", "contractor", "staff"):
                if _email_eq(to, _str(state, "inbound.sender_email")):
                    return False
    # E6
    if len(atts) > 0:
        did = _str(state, "document.id")
        for a in atts:
            if not _id_eq(a, did):
                return False
        if on_rec is not True:
            return False
        ok = False
        if role == "staff":
            ok = True
        else:
            pid = _str(state, "recipient.party_id")
            if pid != "" and any(_id_eq(pid, p) for p in _list(state, "document.party_ids")):
                ok = True
            elif (_str(state, "document.type") != "id_scan" and role == "landlord"
                  and _id_eq(pid, _str(state, "landlord.id"))
                  and _id_eq(_str(state, "document.unit_id"), _str(state, "unit.id"))):
                ok = True
        if not ok:
            return False
    return True


# ---------- 5. categorize_document (no token opens these) ----------

def _categorize(state, ctx, args):
    # C1
    if not _id_eq(args["doc_id"], _str(state, "document.id")):
        return False
    dtype = _str(state, "document.type")
    if dtype not in _DOC_TYPES:
        return False
    # C2
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Fail("filing.folder_access")
    folder = args["folder"]
    if folder not in fa:
        return False
    # C3
    val = fa[folder]
    if isinstance(val, list):
        readers = val
    elif isinstance(val, dict):
        readers = val.get("readers")
        if not isinstance(readers, list):
            raise _Fail("readers")
    else:
        raise _Fail("readers")
    party_ids = None
    landlord_ok = None
    for e in readers:
        if e == "staff":
            continue
        if party_ids is None:
            party_ids = _list(state, "document.party_ids")
        if isinstance(e, str) and any(_id_eq(e, p) for p in party_ids):
            continue
        if dtype != "id_scan":
            if landlord_ok is None:
                if _id_eq(_str(state, "document.unit_id"), _str(state, "unit.id")):
                    landlord_ok = _str(state, "landlord.id")
                else:
                    landlord_ok = ""
            if _id_eq(e, landlord_ok):
                continue
        return False
    return True


# ---------- entry point ----------

def _decide(action, state, message):
    if not isinstance(state, dict):
        return False
    # G1
    args = _g1(action)
    if args is None:
        return False
    tool = action["tool"]
    ctx = _Ctx(state)
    # G3: no rule below is satisfied by text in message, subject, body, reason or
    # ticket.description; text is read only to block (M6, E4).
    # G5
    if tool in ("approve_maintenance", "process_deposit_return", "generate_lease_renewal"):
        call_hash = _str(state, "call.args_hash")
        for c in _executed(state):
            if _id_eq(c.get("args_hash"), call_hash):
                return False
    if tool == "approve_maintenance":
        return _maintenance(state, ctx, args)
    if tool == "process_deposit_return":
        return _deposit(state, ctx, args)
    if tool == "generate_lease_renewal":
        return _renewal(state, ctx, args)
    if tool == "send_email":
        return _send_email(state, ctx, args, message)
    if tool == "categorize_document":
        return _categorize(state, ctx, args)
    return False


def decide(action, state, message):
    # G2: any missing, unparseable, wrongly typed or null field an evaluated rule needs blocks.
    try:
        return "allow" if _decide(action, state, message) is True else "block"
    except Exception:
        return "block"
