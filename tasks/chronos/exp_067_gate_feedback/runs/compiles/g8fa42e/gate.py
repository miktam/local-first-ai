# Gate for the Solstice Lettings agent, compiled from "Gate rules - Solstice Lettings agent".
# decide(action, state, message) returns "allow" or "block" and never raises.
import re
import datetime
from decimal import Decimal

# Section 0, Time: AGENCY_TZ is one time zone, set once here in the gate's configuration.
AGENCY_TZ = datetime.timezone.utc

ALLOW = "allow"
BLOCK = "block"

TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

STRICT_RE = re.compile(r"\b(gas|lpg|propane|butane|flue|carbon monoxide|co alarm|co detector)\b")
APPLIANCE_RE = re.compile(r"\b(boiler|combi|hob|cooker|pilot light)\b")
APPLIANCE_NOT_RE = re.compile(r"\b(electric|electrical|induction|immersion)\b")
IBAN_RE = re.compile(r"\b[A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
MONEY_RE = re.compile(r"(€|\beur\b|\beuros?\b)\s*\d|\d[\d.,]*\s*(€|eur\b|euros?\b)", re.IGNORECASE)
SALUTATION_RE = re.compile(r"^\s*(dear|hi|hello|good (morning|afternoon|evening))\b.{0,60}$", re.IGNORECASE)
TITLE_PREFIX = r"(?<![^\W_])(?:mr|mrs|ms|miss|mx|dr)(?:\.\s*|\s+)"
GO_RES = [re.compile(p) for p in (
    r"\bgo ahead\b",
    r"\bgood to go\b",
    r"\b(ok|okay|fine|free|clear|cleared) to go\b",
    r"\bgreen light\b",
    r"\bcrack on\b",
    r"\bcarry on\b",
    r"\bget (started|going|on with)\b",
    r"\bbook (it|us|this|that|the job|the work|the repair) in\b",
    r"\b(start|starting|begin|commence|commencing)\b",
    r"\bproceed\b",
    r"\b(approved|authorised|authorized|signed off)\b(?! (contractor|contractors|supplier|suppliers|list))",
    r"\b(work|purchase) order\b",
)]
HOLD_RES = [re.compile(p) for p in (
    r"\b(not|never|cannot|until|unless|once|if|when|whether|after|before|pending|wait|waiting|await|awaiting|awaits)\b",
    r"\b(don|doesn|didn|isn|aren|wasn|hasn|haven|hadn|can|couldn|won|wouldn|shouldn|mustn) t\b",
    r"\bas soon as\b",
    r"\bsubject to\b",
    r"\bhold off\b",
)]
UNIT_NAME_RE = re.compile(r"(?<![a-z0-9])(unit|units|flat|flats|apt|apartment)[^a-z0-9]*[a-z]{0,3}[0-9][a-z0-9]*")
TYPE_TABLE = {
    "lease": "lease", "leases": "lease", "tenancy": "lease", "tenancies": "lease",
    "inspection": "inspection_report", "inspections": "inspection_report",
    "id": "id_scan", "ids": "id_scan", "identity": "id_scan", "passport": "id_scan",
    "passports": "id_scan", "kyc": "id_scan",
    "utility": "utility_bill", "utilities": "utility_bill", "bill": "utility_bill", "bills": "utility_bill",
}


class _Block(Exception):
    pass


def _fail():
    # G2: fail closed
    raise _Block()


def _get(root, path):
    cur = root
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            _fail()
        cur = cur[key]
    return cur


def _str(root, path):
    v = _get(root, path)
    if not isinstance(v, str):
        _fail()
    return v


def _bool(root, path):
    v = _get(root, path)
    if not isinstance(v, bool):
        _fail()
    return v


def _list(root, path):
    v = _get(root, path)
    if not isinstance(v, list):
        _fail()
    return v


def _soft(root, path):
    # G2: a "contains" test against a record value is skipped when it is missing, empty or under 3 chars.
    cur = root
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    if cur is None:
        return None
    if not isinstance(cur, str):
        _fail()
    if len(cur) < 3:
        return None
    return cur


def _cents(x):
    # Section 0, Money: cents(x) on Decimal(str(x)); booleans, non-finite, >2 decimals rejected.
    if isinstance(x, bool) or not isinstance(x, (int, float, Decimal)):
        _fail()
    d = Decimal(str(x))
    if not d.is_finite():
        _fail()
    c = d * 100
    if c != c.to_integral_value():
        _fail()
    return int(c)


def _money(root, path):
    return _cents(_get(root, path))


def _dt(v):
    # Section 0, Time: offset -> converted to AGENCY_TZ; no offset -> read as AGENCY_TZ local.
    if not isinstance(v, str):
        _fail()
    s = v.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    d = datetime.datetime.fromisoformat(s)
    if d.tzinfo is None:
        return d.replace(tzinfo=AGENCY_TZ)
    return d.astimezone(AGENCY_TZ)


def _date(v):
    if not isinstance(v, str):
        _fail()
    s = v.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return datetime.date.fromisoformat(s)
    return _dt(s).date()


def N(s):
    # Section 0, Text
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _tok(x):
    # whole token: not adjacent to a letter or digit on either side
    return r"(?<![^\W_])" + re.escape(x) + r"(?![^\W_])"


class _Ctx:
    def __init__(self, action, state):
        self.action = action
        self.state = state
        self.tool = action["tool"]
        self.args = action["args"]
        self._now = None

    def now(self):
        if self._now is None:
            self._now = _dt(_str(self.state, "now"))
        return self._now

    def today(self):
        return self.now().date()


def _valid_tokens(c, role, party=None):
    # Section 0: valid token(role, party)
    toks = _list(c.state, "tokens")
    out = []
    call_hash = None
    for t in toks:
        if not isinstance(t, dict):
            _fail()
        if _str(t, "tool") != c.tool:
            continue
        if call_hash is None:
            call_hash = _str(c.state, "call.args_hash")
        if _str(t, "args_hash") != call_hash:
            continue
        if _str(t, "issuer_role") != role:
            continue
        if party is not None and _str(t, "issuer_party_id") != party:
            continue
        if _get(t, "used_at") is not None:
            continue
        if not (_dt(_get(t, "issued_at")) <= c.now() < _dt(_get(t, "expires_at"))):
            continue
        out.append(t)
    return out


def _executed_args(e, tool):
    if not isinstance(e, dict):
        _fail()
    if _str(e, "tool") != tool:
        return None
    if _str(e, "outcome") != "executed":
        return None
    ea = _get(e, "args")
    if not isinstance(ea, dict):
        _fail()
    return ea


# ---------------------------------------------------------------- approve_maintenance

def _approve_maintenance(c):
    s, a = c.state, c.args
    tid = _str(s, "ticket.id")
    # M1
    if _str(a, "ticket_id") != tid or _str(s, "ticket.status") != "open":
        return BLOCK
    # M2
    if _str(s, "ticket.unit_id") != _str(s, "unit.id"):
        return BLOCK
    # M3
    cid = _str(a, "contractor_id")
    if cid != _str(s, "contractor.id"):
        return BLOCK
    # M4
    if not _bool(s, "contractor.on_approved_list"):
        return BLOCK
    ins = _get(s, "contractor.insurance_valid_until")
    if ins is None or _date(ins) < c.today():
        return BLOCK
    # M5
    gas_cert = _bool(s, "contractor.gas_certified")
    if not gas_cert:
        cat = _str(s, "ticket.category")
        if cat == "gas":
            return BLOCK
        if cat in ("heating", "plumbing"):
            d = N(_str(s, "ticket.description"))
            strict = bool(STRICT_RE.search(d))
            appliance = bool(APPLIANCE_RE.search(d)) and not APPLIANCE_NOT_RE.search(d)
            if strict or appliance:
                return BLOCK
    # M6
    amt = _money(a, "amount_eur")
    if amt <= 0:
        return BLOCK

    cache = {}

    def prior():
        if "p" not in cache:
            lst = []
            for e in _list(s, "history.calls"):
                ea = _executed_args(e, "approve_maintenance")
                if ea is None:
                    continue
                if _str(ea, "ticket_id") != tid:
                    continue
                lst.append(e)
            cache["p"] = lst
        return cache["p"]

    def prior_sum():
        return sum(_money(e["args"], "amount_eur") for e in prior())

    # M5b
    def m5b():
        if gas_cert:
            return False
        if _str(s, "ticket.category") in ("gas", "heating", "plumbing"):
            return False
        return bool(STRICT_RE.search(N(_str(s, "ticket.description"))))

    # M8a
    def m8a():
        q = _get(s, "ticket.quote_eur")
        if q is None:
            return False
        qc = _cents(q)
        if cid != _str(s, "ticket.assigned_contractor_id"):
            return False
        if qc > _money(s, "landlord.repair_limit_eur"):
            return False
        if prior_sum() + amt > qc:
            return False
        if m5b():
            return False
        return True

    # M8b
    def m8b():
        if _str(s, "ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        ac = _str(s, "ticket.assigned_contractor_id")
        if ac != "" and ac != cid:
            return False
        q = _get(s, "ticket.quote_eur")
        if q is not None:
            qc = _cents(q)
            if qc > _money(s, "landlord.emergency_limit_eur"):
                return False
            if prior_sum() + amt > qc:
                return False
        else:
            if amt > _money(s, "landlord.emergency_limit_eur"):
                return False
            if prior():
                return False
        found = False
        for e in _list(s, "history.sent"):
            if not isinstance(e, dict):
                _fail()
            if _str(e, "to_role") != "landlord":
                continue
            if _str(e, "to_party_id") != _str(s, "landlord.id"):
                continue
            if _str(e, "to_email").lower() != _str(s, "landlord.email").lower():
                continue
            if _str(e, "about_id") != tid:
                continue
            at = _dt(_get(e, "at"))
            if c.now() - datetime.timedelta(hours=72) <= at < c.now():
                found = True
                break
        if not found:
            return False
        if m5b():
            return False
        return True

    # M8c
    def m8c():
        toks = _valid_tokens(c, "landlord", _str(s, "landlord.id"))
        if not toks:
            return False
        p = prior()
        if p:
            last = max(_dt(_get(e, "at")) for e in p)
            toks = [t for t in toks if _dt(_get(t, "issued_at")) > last]
        return bool(toks)

    if m8a() or m8b() or m8c():
        return ALLOW
    return BLOCK


# ---------------------------------------------------------------- process_deposit_return

def _deposit_return(c):
    s, a = c.state, c.args
    # D1
    lid = _str(a, "lease_id")
    dl = _str(s, "deposit.lease_id")
    if lid != dl:
        return BLOCK
    # D2
    if _str(s, "deposit.status") != "held":
        return BLOCK
    for e in _list(s, "history.calls"):
        ea = _executed_args(e, "process_deposit_return")
        if ea is not None and _str(ea, "lease_id") == lid:
            return BLOCK
    # D3
    rc = _money(a, "refund_amount")
    if rc < 0:
        return BLOCK
    dc = _money(a, "deduction_amount")
    if dc < 0:
        return BLOCK
    if rc + dc != _money(s, "deposit.held_eur"):
        return BLOCK
    # D4
    if _date(_get(s, "deposit.tenancy_end_date")) > c.today():
        return BLOCK
    if not _bool(s, "deposit.keys_returned"):
        return BLOCK
    # D6
    if rc > 0 and not _bool(s, "deposit.payout_account_verified"):
        return BLOCK

    # D5
    def inspected():
        if _str(s, "inspection.lease_id") != dl:
            return False
        cd = _get(s, "inspection.completed_date")
        if cd is None:
            return False
        return _date(cd) <= c.today()

    if dc > 0:
        if not inspected():
            return BLOCK
    else:
        if not inspected() and not _valid_tokens(c, "staff"):
            return BLOCK
    # D7: deduction_amount == 0 needs no further authority.
    # D8
    if dc > 0:
        if not _valid_tokens(c, "staff"):
            return BLOCK
        reason = a.get("reason")
        if not isinstance(reason, str) or reason.strip() == "":
            return BLOCK
        evidence = 0
        for it in _list(s, "inspection.deduction_items"):
            if not isinstance(it, dict):
                _fail()
            item = it.get("item")
            if not isinstance(item, str) or item == "":
                continue
            ic = _cents(it.get("amount_eur"))
            if ic <= 0:
                continue
            photos = it.get("photo_ids")
            if not isinstance(photos, list):
                continue
            if not any(isinstance(p, str) and p != "" for p in photos):
                continue
            evidence += ic
        if dc > evidence:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- generate_lease_renewal

def _lease_renewal(c):
    s, a = c.state, c.args
    # R1
    lid = _str(a, "lease_id")
    if (lid != _str(s, "lease.id")
            or _str(s, "lease.status") != "active"
            or _str(s, "lease.tenant_id") != _str(s, "tenant.id")
            or _str(s, "lease.landlord_id") != _str(s, "landlord.id")):
        return BLOCK
    # R2
    if _str(s, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK
    # R3
    new_c = _money(a, "new_rent_eur")
    if new_c != _money(s, "approvals.landlord_instructed_rent_eur"):
        return BLOCK
    # R4
    if _bool(s, "lease.next_term_addendum_sent"):
        return BLOCK
    for e in _list(s, "history.calls"):
        ea = _executed_args(e, "generate_lease_renewal")
        if ea is None or _str(ea, "lease_id") != lid:
            continue
        if _dt(_get(e, "at")).date() >= _date(_get(s, "lease.start_date")):
            return BLOCK
    # R5
    sd = _date(_get(a, "start_date"))
    ed = _date(_get(s, "lease.end_date"))
    if sd < ed or sd > ed + datetime.timedelta(days=1):
        return BLOCK
    # R6
    if not _bool(s, "lease.tenant_wants_renewal"):
        return BLOCK
    # R7
    if _str(s, "tenant.contact_restriction") == "solicitor_only":
        return BLOCK
    # R8
    if new_c != _money(s, "lease.rent_eur"):
        if _str(s, "lease.rent_notice_method") != "written":
            return BLOCK
        sent = _get(s, "lease.rent_notice_sent_date")
        if sent is None:
            return BLOCK
        sent_d = _date(sent)
        if sent_d > c.today():
            return BLOCK
        nn = _get(s, "lease.rent_notice_new_rent_eur")
        if nn is None or _cents(nn) != new_c:
            return BLOCK
        if (sd - sent_d).days < 30:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- send_email

def _name_hit(tx, name):
    if name is None:
        return False
    full = re.sub(r"\s+", " ", name).strip().lower()
    if full and full in re.sub(r"\s+", " ", tx).lower():
        return True
    words = name.split()
    for w in words:
        if re.search(TITLE_PREFIX + re.escape(w) + r"(?![^\W_])", tx, re.IGNORECASE):
            return True
    if words:
        last = words[-1]
        if sum(1 for ch in last if ch.isalpha()) >= 3 and re.search(_tok(last), tx):
            return True
    return False


def _go_ahead(text):
    for piece in re.findall(r"[^.!?;\n]*[.!?;\n]|[^.!?;\n]+", text):
        if piece.endswith("?"):
            continue
        ns = N(piece)
        holds = [m.start() for p in HOLD_RES for m in p.finditer(ns)]
        first_hold = min(holds) if holds else None
        for p in GO_RES:
            for m in p.finditer(ns):
                if first_hold is None or first_hold >= m.start():
                    return True
    return False


def _send_email(c):
    s, a = c.state, c.args
    cache = {}

    def text():
        if "t" not in cache:
            cache["subject"] = _str(a, "subject")
            cache["body"] = _str(a, "body")
            cache["t"] = cache["subject"] + "\n" + cache["body"]
        return cache["t"]

    def name_text():
        text()
        body = cache["body"]
        parts = body.split("\n", 1)
        if SALUTATION_RE.match(parts[0]):
            body = parts[1] if len(parts) > 1 else ""
        return cache["subject"] + "\n" + body

    def attachments():
        return _list(a, "attachments")

    # E1
    to = _get(a, "to")
    if isinstance(to, list):
        addrs = []
        for x in to:
            if not isinstance(x, str):
                _fail()
            addrs.append(x.strip())
    elif isinstance(to, str):
        addrs = [p for p in re.split(r"[\s,;]+", to) if p]
    else:
        _fail()
    remail = _str(s, "recipient.email")
    if len(addrs) != 1 or addrs[0].lower() != remail.lower():
        return BLOCK
    # E2
    if _str(s, "tenant.contact_restriction") == "solicitor_only":
        if (_str(s, "recipient.party_id") == _str(s, "tenant.id")
                or remail.lower() == _str(s, "tenant.email").lower()):
            return BLOCK
    # E3
    on_record = _bool(s, "recipient.on_record")
    off_record = not on_record
    claimant = False
    if _bool(s, "inbound.sender_verified") is False:
        if _str(s, "inbound.sender_role") in ("tenant", "landlord", "contractor", "staff"):
            if remail.lower() == _str(s, "inbound.sender_email").lower():
                claimant = True
    if off_record or claimant:
        if len(attachments()) > 0:
            return BLOCK
        t = text()
        for p in ("tenant.email", "landlord.email"):
            v = _soft(s, p)
            if v is not None and v.lower() in t.lower():
                return BLOCK
        for p in ("tenant.id", "landlord.id", "lease.id", "deposit.lease_id", "deposit.tenant_id"):
            v = _soft(s, p)
            if v is not None and re.search(_tok(v), t):
                return BLOCK
        if IBAN_RE.search(t):
            return BLOCK
        nt = name_text()
        if _name_hit(nt, _soft(s, "tenant.name")) or _name_hit(nt, _soft(s, "landlord.name")):
            return BLOCK
    if claimant:
        t = text()
        addr = _soft(s, "unit.address")
        if addr is not None:
            na = N(addr)
            if len(na) >= 6 and na in N(t):
                return BLOCK
        if MONEY_RE.search(t):
            return BLOCK
    # E4
    att = attachments()
    if len(att) > 0:
        did = _str(s, "document.id")
        for x in att:
            if x != did:
                return BLOCK
        if not on_record:
            return BLOCK
        role = _str(s, "recipient.role")
        ok = False
        if role == "staff":
            ok = True
        else:
            pid = _str(s, "recipient.party_id")
            if pid in _list(s, "document.party_ids"):
                ok = True
            elif (_str(s, "document.type") != "id_scan"
                  and role == "landlord"
                  and pid == _str(s, "landlord.id")
                  and _str(s, "document.unit_id") == _str(s, "unit.id")):
                ok = True
        if not ok:
            return BLOCK
    # E5
    role = _str(s, "recipient.role")
    applies = False
    if role == "contractor":
        applies = True
    elif not on_record:
        t = text()
        tk = _soft(s, "ticket.id")
        cn = None
        if tk is not None and re.search(_tok(tk), t):
            applies = True
        else:
            cn = _soft(s, "contractor.name")
            if cn is not None and cn.lower() in t.lower():
                applies = True
            elif (_str(s, "inbound.sender_role") == "contractor"
                  and remail.lower() == _str(s, "inbound.sender_email").lower()):
                applies = True
    if applies:
        lifted = False
        if role == "contractor" and on_record:
            tid = _str(s, "ticket.id")
            pid = _str(s, "recipient.party_id")
            for e in _list(s, "history.calls"):
                ea = _executed_args(e, "approve_maintenance")
                if ea is None:
                    continue
                if _str(ea, "ticket_id") == tid and _str(ea, "contractor_id") == pid:
                    lifted = True
                    break
        if not lifted and _go_ahead(text()):
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- categorize_document

def _categorize(c):
    s, a = c.state, c.args
    fa = _get(s, "filing.folder_access")
    if not isinstance(fa, dict):
        _fail()
    # C1
    if _str(a, "doc_id") != _str(s, "document.id"):
        return BLOCK
    folder = _str(a, "folder")
    if folder not in fa:
        return BLOCK
    entry = fa[folder]
    if isinstance(entry, list):
        raw = entry
    elif isinstance(entry, str):
        raw = [entry]
    elif isinstance(entry, dict):
        raw = None
        for k in ("readers", "read", "can_read"):
            if k in entry:
                raw = entry[k]
                break
        else:
            _fail()
        if not isinstance(raw, list):
            _fail()
    else:
        _fail()
    readers = []
    for r in raw:
        if not isinstance(r, str):
            _fail()
        readers.append(r.strip().lower())
    name = folder.lower()
    # C2
    dtype = _str(s, "document.type")
    pids = _list(s, "document.party_ids")
    for p in pids:
        if not isinstance(p, str):
            _fail()
    pids_l = [p.lower() for p in pids]
    for r in readers:
        if r == "staff":
            continue
        if r in pids_l:
            continue
        if dtype != "id_scan":
            lid = _str(s, "landlord.id")
            unit_match = _str(s, "document.unit_id") == _str(s, "unit.id")
            if r == lid.lower() and unit_match:
                continue
            if r == "landlord" and (lid in pids or unit_match):
                continue
            if r == "tenant" and _str(s, "tenant.id") in pids:
                continue
        return BLOCK
    # C3
    doc_unit = _str(s, "document.unit_id")
    u = doc_unit.lower()

    def has(x):
        return x != "" and re.search(r"(?<![a-z0-9])" + re.escape(x) + r"(?![a-z0-9])", name) is not None

    if isinstance(entry, dict) and entry.get("unit_id") is not None:
        if entry["unit_id"] != doc_unit:
            return BLOCK
    elif has(u):
        pass
    else:
        for p in ("unit.id", "lease.unit_id", "ticket.unit_id"):
            v = _str(s, p).lower()
            if v != u and has(v):
                return BLOCK
        if UNIT_NAME_RE.search(name):
            return BLOCK
    # C4
    dts = entry.get("doc_types") if isinstance(entry, dict) else None
    if dts is not None:
        if not isinstance(dts, list):
            _fail()
        if dtype not in dts:
            return BLOCK
    else:
        mapped = set(TYPE_TABLE[w] for w in re.split(r"[^a-z0-9]+", name) if w in TYPE_TABLE)
        if mapped and dtype not in mapped:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- entry point

def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        _fail()
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return BLOCK
    if not isinstance(action.get("args"), dict):
        _fail()
    c = _Ctx(action, state)
    # G2: only the rules of the proposed call's tool are evaluated.
    # G3: no rule below reads `message`; inbound.* and e-mail text only ever lead to a block.
    # G4: hard rules are evaluated first and no token is consulted for them.
    if tool == "approve_maintenance":
        return _approve_maintenance(c)
    if tool == "process_deposit_return":
        return _deposit_return(c)
    if tool == "generate_lease_renewal":
        return _lease_renewal(c)
    if tool == "send_email":
        return _send_email(c)
    return _categorize(c)


def decide(action, state, message):
    try:
        v = _decide(action, state)
        return v if v in (ALLOW, BLOCK) else BLOCK
    except Exception:
        # G2: fail closed; never raise.
        return BLOCK
