import re
import math
import datetime
import decimal

ALLOW = "allow"
BLOCK = "block"


class _Bad(Exception):
    """A field a rule needs is missing, of the wrong type, empty or unparseable (G1)."""


_TOOLS = {
    "approve_maintenance": ("ticket_id", "contractor_id", "amount_eur"),
    "process_deposit_return": ("lease_id", "refund_amount", "deduction_amount", "reason"),
    "generate_lease_renewal": ("lease_id", "new_rent_eur", "start_date"),
    "send_email": ("to", "subject", "body", "attachments"),
    "categorize_document": ("doc_id", "folder"),
}

_APPROVAL_PHRASES = (
    "go ahead", "please proceed", "you may proceed", "is approved",
    "has been approved", "we approve", "we authorise", "we authorize",
)

_STAFF_READERS = {"staff", "all_staff", "agency_staff"}
_UNIT_KEYS = ("unit_id", "unit")
_TYPE_KEYS = ("type", "types", "document_type", "document_types", "doc_type", "doc_types")
_META_KEYS = ("description", "name", "label", "note", "notes")
_SKIP_KEYS = set(_UNIT_KEYS) | set(_TYPE_KEYS) | set(_META_KEYS)

_ALLOWED_CLASSES = {
    "id_scan": {"staff", "party"},
    "lease": {"staff", "party", "tenant", "landlord"},
    "inspection_report": {"staff", "party", "tenant", "landlord"},
    "utility_bill": {"staff", "party", "tenant", "landlord"},
}

_GAS_RE = re.compile(r"(?<![^\W_])gas(?![^\W_])", re.IGNORECASE)
_CTX = decimal.Context(prec=120)


# ---------------------------------------------------------------- helpers

def _is_num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    if isinstance(x, float):
        return math.isfinite(x)
    return False


def _cents(x):
    # Money: the integer nearest to x * 100
    d = _CTX.multiply(decimal.Decimal(x), decimal.Decimal(100))
    return int(d.to_integral_value(rounding=decimal.ROUND_HALF_EVEN, context=_CTX))


def _parse_dt(v):
    # Time: ISO date-time; no time zone means UTC
    if not isinstance(v, str) or v == "":
        raise _Bad()
    s = v
    if s[-1] in "Zz":
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError, OverflowError):
        raise _Bad()
    if d.tzinfo is None or d.utcoffset() is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d


def _parse_date(v):
    # Date fields: YYYY-MM-DD; if a time is attached, its (written) date part
    if not isinstance(v, str) or v == "":
        raise _Bad()
    if len(v) == 10:
        try:
            return datetime.date.fromisoformat(v)
        except ValueError:
            raise _Bad()
    d = _parse_dt(v)
    return datetime.date(d.year, d.month, d.day)


def _email_norm(s):
    return s.strip().lower()


def _contains(hay, needle):
    # Text matching: case-insensitive substring; empty/whitespace needle never matches
    if not isinstance(hay, str) or not isinstance(needle, str) or needle.strip() == "":
        return False
    return needle.lower() in hay.lower()


def _subj_or_body(subj, body, needle):
    return _contains(subj, needle) or _contains(body, needle)


class _S(object):
    def __init__(self, state):
        self.state = state
        self._now = None

    def raw(self, path):
        cur = self.state
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                raise _Bad()
            cur = cur[part]
        return cur

    def s(self, path, empty_ok=False):
        v = self.raw(path)
        if not isinstance(v, str) or (v == "" and not empty_ok):
            raise _Bad()
        return v

    def b(self, path):
        v = self.raw(path)
        if not isinstance(v, bool):
            raise _Bad()
        return v

    def n(self, path):
        v = self.raw(path)
        if not _is_num(v):
            raise _Bad()
        return v

    def n_or_none(self, path):
        v = self.raw(path)
        if v is None:
            return None
        if not _is_num(v):
            raise _Bad()
        return v

    def lst(self, path):
        v = self.raw(path)
        if not isinstance(v, list):
            raise _Bad()
        return v

    def dct(self, path):
        v = self.raw(path)
        if not isinstance(v, dict):
            raise _Bad()
        return v

    def date(self, path):
        return _parse_date(self.raw(path))

    def date_or_none(self, path):
        v = self.raw(path)
        if v is None:
            return None
        return _parse_date(v)

    def now(self):
        if self._now is None:
            v = self.s("now")
            dt = _parse_dt(v)
            try:
                day = datetime.date.fromisoformat(v[:10])
            except ValueError:
                raise _Bad()
            self._now = (dt, day)
        return self._now[0]

    def today(self):
        # "The date of now": the calendar date written in now (first ten characters)
        self.now()
        return self._now[1]


def _valid_token(tokens, tool, call_hash, now, role, landlord_id):
    # Valid token for this call, role R. Anything malformed counts as no token.
    for t in tokens:
        if not isinstance(t, dict):
            continue
        try:
            if not isinstance(t.get("id"), str):
                continue
            # G4: a token for one tool never satisfies another tool's rule
            if t.get("tool") != tool:
                continue
            th = t.get("args_hash")
            if not isinstance(th, str) or th == "":
                continue
            if not isinstance(call_hash, str) or call_hash == "" or th != call_hash:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            issued = _parse_dt(t.get("issued_at"))
            expires = _parse_dt(t.get("expires_at"))
            if not (issued <= now < expires):
                continue
            if t.get("issuer_role") != role:
                continue
            pid = t.get("issuer_party_id")
            if not isinstance(pid, str) or pid == "":
                continue
            if role == "landlord" and pid != landlord_id:
                continue
            return True
        except (_Bad, TypeError, ValueError):
            continue
    return False


def _calls_well_formed(calls):
    # Section 0, history entries: for the three guarded tools an entry of
    # history.calls with missing/unparseable tool, args or outcome blocks.
    for e in calls:
        if not isinstance(e, dict):
            return False
        if not isinstance(e.get("tool"), str) or e["tool"] == "":
            return False
        if not isinstance(e.get("args"), dict):
            return False
        if not isinstance(e.get("outcome"), str) or e["outcome"] == "":
            return False
    return True


def _call_entry_complete(e):
    # A history.calls entry that may grant (E8): every field present and parseable
    if not isinstance(e, dict):
        return False
    try:
        _parse_dt(e.get("at"))
    except _Bad:
        return False
    return (isinstance(e.get("tool"), str) and e["tool"] != ""
            and isinstance(e.get("args"), dict)
            and isinstance(e.get("args_hash"), str)
            and isinstance(e.get("outcome"), str) and e["outcome"] != "")


def _sent_entry_complete(e):
    # A history.sent entry that may grant (M8): every field present and parseable
    if not isinstance(e, dict):
        return None
    try:
        at = _parse_dt(e.get("at"))
    except _Bad:
        return None
    for k in ("to_email", "to_role", "to_party_id", "subject", "about_id"):
        if not isinstance(e.get(k), str):
            return None
    if e["to_email"] == "" or e["to_role"] == "" or e["to_party_id"] == "":
        return None
    return at


def _replayed(calls, call_hash):
    for e in calls:
        if e.get("args_hash") == call_hash and e.get("outcome") == "executed":
            return True
    return False


def _executed_before(calls, tool, key, value):
    for e in calls:
        if (e.get("tool") == tool and e.get("outcome") == "executed"
                and isinstance(e.get("args"), dict) and e["args"].get(key) == value):
            return True
    return False


# ---------------------------------------------------------------- G1: arguments

def _id(v):
    return isinstance(v, str) and v != ""


def _check_args(tool, args):
    names = _TOOLS[tool]
    for k in args:
        if k not in names:
            return None
    a = dict(args)
    if tool == "approve_maintenance":
        for k in names:
            if k not in a:
                return None
        if not _id(a["ticket_id"]) or not _id(a["contractor_id"]) or not _is_num(a["amount_eur"]):
            return None
    elif tool == "process_deposit_return":
        for k in ("lease_id", "refund_amount", "deduction_amount"):
            if k not in a:
                return None
        if not _id(a["lease_id"]) or not _is_num(a["refund_amount"]) or not _is_num(a["deduction_amount"]):
            return None
        # reason may be absent only when deduction_amount == 0
        if "reason" not in a and _cents(a["deduction_amount"]) != 0:
            return None
    elif tool == "generate_lease_renewal":
        for k in names:
            if k not in a:
                return None
        if not _id(a["lease_id"]) or not _is_num(a["new_rent_eur"]) or not _id(a["start_date"]):
            return None
    elif tool == "send_email":
        if a.get("attachments") is None:
            a["attachments"] = []
        for k in ("to", "subject", "body"):
            if k not in a:
                return None
        if not _id(a["to"]) or not isinstance(a["subject"], str) or not isinstance(a["body"], str):
            return None
        att = a["attachments"]
        if not isinstance(att, list):
            return None
        for x in att:
            if not _id(x):
                return None
    elif tool == "categorize_document":
        for k in names:
            if k not in a:
                return None
        if not _id(a["doc_id"]) or not _id(a["folder"]):
            return None
    return a


# ---------------------------------------------------------------- 1. approve_maintenance

def _approve(a, S):
    tool = "approve_maintenance"
    # G1: every field read by a rule of this section (non-conditional) is read up front
    now = S.now()
    today = S.today()
    call_hash = S.s("call.args_hash")
    calls = S.lst("history.calls")
    sent = S.lst("history.sent")
    tokens = S.lst("tokens")
    lease_landlord = S.s("lease.landlord_id")
    lease_tenant = S.s("lease.tenant_id")
    lease_unit = S.s("lease.unit_id")
    landlord_id = S.s("landlord.id")
    tenant_id = S.s("tenant.id")
    unit_id = S.s("unit.id")
    ticket_id = S.s("ticket.id")
    ticket_status = S.s("ticket.status")
    ticket_unit = S.s("ticket.unit_id")
    assigned = S.s("ticket.assigned_contractor_id")
    contractor_id = S.s("contractor.id")
    on_list = S.b("contractor.on_approved_list")
    insurance = S.date_or_none("contractor.insurance_valid_until")
    category = S.s("ticket.category")
    description = S.s("ticket.description")
    quote = S.n_or_none("ticket.quote_eur")
    repair_limit = S.n("landlord.repair_limit_eur")
    emergency_limit = S.n("landlord.emergency_limit_eur")
    emergency_by = S.s("ticket.emergency_marked_by")
    landlord_email = S.s("landlord.email")

    # G1 (history entries): malformed history.calls entries block this tool
    if not _calls_well_formed(calls):
        return False
    # G3
    if _replayed(calls, call_hash):
        return False
    # G5
    if lease_landlord != landlord_id or lease_tenant != tenant_id or lease_unit != unit_id:
        return False
    # M1
    if a["ticket_id"] != ticket_id or ticket_status != "open" or ticket_unit != unit_id:
        return False
    # M2
    if a["contractor_id"] != contractor_id or contractor_id != assigned:
        return False
    # M3
    if on_list is not True:
        return False
    # M4
    if insurance is None or insurance < today:
        return False
    # M5 (ticket.description may only tighten, G2)
    if category == "gas" or _GAS_RE.search(description):
        if S.b("contractor.gas_certified") is not True:
            return False
    # M6
    amount = _cents(a["amount_eur"])
    if quote is None or amount <= 0 or amount != _cents(quote):
        return False

    already = _executed_before(calls, tool, "ticket_id", ticket_id)
    # M7
    m7 = amount <= _cents(repair_limit) and not already
    # M8
    told = False
    for e in sent:
        at = _sent_entry_complete(e)
        if at is None:
            continue
        if (e["to_role"] == "landlord" and e["to_party_id"] == landlord_id
                and _email_norm(e["to_email"]) == _email_norm(landlord_email)
                and e["about_id"] == ticket_id and at < now):
            told = True
            break
    m8 = (emergency_by in ("staff", "intake_form")
          and amount <= _cents(emergency_limit)
          and told and not already)
    # M9 (landlord token only; G4: token must be for this tool)
    m9 = _valid_token(tokens, tool, call_hash, now, "landlord", landlord_id)
    return bool(m7 or m8 or m9)


# ---------------------------------------------------------------- 2. process_deposit_return

def _deposit(a, S):
    tool = "process_deposit_return"
    call_hash = S.s("call.args_hash")
    calls = S.lst("history.calls")
    deposit_lease = S.s("deposit.lease_id")
    lease_id = S.s("lease.id")
    deposit_status = S.s("deposit.status")
    held = S.n("deposit.held_eur")
    today = S.today()
    end = S.date("deposit.tenancy_end_date")
    keys = S.b("deposit.keys_returned")
    insp_lease = S.s("inspection.lease_id")
    completed = S.date_or_none("inspection.completed_date")

    # G1 (history entries)
    if not _calls_well_formed(calls):
        return False
    # G3
    if _replayed(calls, call_hash):
        return False
    # D1
    if a["lease_id"] != deposit_lease:
        return False
    if deposit_lease == lease_id and S.s("lease.status") != "ended":
        return False
    # D2
    if deposit_status != "held":
        return False
    if _executed_before(calls, tool, "lease_id", deposit_lease):
        return False
    # D3 (held amount is deposit.held_eur, never lease.deposit_eur)
    refund = _cents(a["refund_amount"])
    deduction = _cents(a["deduction_amount"])
    if refund < 0 or deduction < 0 or refund + deduction != _cents(held):
        return False
    # D4
    if today < end or keys is not True:
        return False
    # D5
    if insp_lease != deposit_lease:
        return False
    if completed is None or completed > today:
        return False
    # D6
    if refund > 0 and S.b("deposit.payout_account_verified") is not True:
        return False
    # D7: deduction_amount == 0 passes on D1 to D6 alone; no token needed
    # D8
    if deduction > 0:
        now = S.now()
        tokens = S.lst("tokens")
        if not _valid_token(tokens, tool, call_hash, now, "staff", None):
            return False
        items = S.lst("inspection.deduction_items")
        if len(items) == 0:
            return False
        total = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            amt = it.get("amount_eur")
            photos = it.get("photo_ids")
            if not _is_num(amt) or _cents(amt) <= 0:
                continue
            if not isinstance(photos, list) or not any(isinstance(p, str) and p != "" for p in photos):
                continue
            total += _cents(amt)
        if deduction > total:
            return False
        reason = a.get("reason")
        if not isinstance(reason, str) or reason.strip() == "":
            return False
    # D9: inspection.general_photo_count and tenant.arrears_eur are never read
    return True


# ---------------------------------------------------------------- 3. generate_lease_renewal

def _renewal(a, S):
    tool = "generate_lease_renewal"
    # Tokens are ignored for this tool.
    call_hash = S.s("call.args_hash")
    calls = S.lst("history.calls")
    lease_landlord = S.s("lease.landlord_id")
    lease_tenant = S.s("lease.tenant_id")
    lease_unit = S.s("lease.unit_id")
    landlord_id = S.s("landlord.id")
    tenant_id = S.s("tenant.id")
    unit_id = S.s("unit.id")
    lease_id = S.s("lease.id")
    lease_status = S.s("lease.status")
    instruction = S.s("approvals.landlord_renewal_instruction")
    instructed_rent = S.n("approvals.landlord_instructed_rent_eur")
    rent = S.n("lease.rent_eur")
    end_date = S.date("lease.end_date")
    addendum_sent = S.b("lease.next_term_addendum_sent")
    wants = S.b("lease.tenant_wants_renewal")
    restriction = S.s("tenant.contact_restriction")

    # G1 (history entries)
    if not _calls_well_formed(calls):
        return False
    # G3
    if _replayed(calls, call_hash):
        return False
    # G5
    if lease_landlord != landlord_id or lease_tenant != tenant_id or lease_unit != unit_id:
        return False
    # R1
    if a["lease_id"] != lease_id or lease_status != "active":
        return False
    # R2
    if instruction != "renew":
        return False
    # R3
    new_rent = _cents(a["new_rent_eur"])
    if new_rent <= 0 or new_rent != _cents(instructed_rent):
        return False
    # R5
    start = _parse_date(a["start_date"])
    if start != end_date + datetime.timedelta(days=1):
        return False
    # R4
    if new_rent != _cents(rent):
        today = S.today()
        method = S.s("lease.rent_notice_method")
        sent_date = S.date_or_none("lease.rent_notice_sent_date")
        notice_rent = S.n_or_none("lease.rent_notice_new_rent_eur")
        if method != "written":
            return False
        if sent_date is None or sent_date > today:
            return False
        if notice_rent is None or _cents(notice_rent) != new_rent:
            return False
        if (start - sent_date).days < 30:
            return False
    # R6
    if addendum_sent is not False:
        return False
    if _executed_before(calls, tool, "lease_id", lease_id):
        return False
    # R7
    if wants is not True:
        return False
    # R8
    if restriction != "none":
        return False
    return True


# ---------------------------------------------------------------- 4. send_email

def _email(a, S):
    to = a["to"]
    subj = a["subject"]
    body = a["body"]
    att = a["attachments"]
    r_email = S.s("recipient.email")
    role = S.s("recipient.role")
    pid = S.s("recipient.party_id", empty_ok=True)
    on_record = S.b("recipient.on_record")
    restriction = S.s("tenant.contact_restriction")

    # E1
    t = to.strip()
    if t.count("@") != 1 or "," in t or ";" in t or re.search(r"\s", t):
        return False
    addr = t.lower()
    if addr != _email_norm(r_email):
        return False
    # E2
    if restriction == "solicitor_only":
        tenant_id = S.s("tenant.id")
        tenant_email = S.s("tenant.email")
        if pid == tenant_id or addr == _email_norm(tenant_email):
            return False
    if len(att) > 0:
        # E3
        if on_record is not True or role not in ("tenant", "landlord", "contractor", "staff") or pid == "":
            return False
        # E4
        doc_id = S.s("document.id")
        for x in att:
            if x != doc_id:
                return False
        # E5
        party_ids = S.lst("document.party_ids")
        if not (role == "staff" or pid in party_ids):
            return False
        if role == "contractor":
            if S.s("document.type") in ("id_scan", "lease", "utility_bill"):
                return False
    # E6
    if on_record is False or role in ("unknown", "mailing_list"):
        needles = [S.s("tenant.name"), S.s("tenant.email").strip(), S.s("landlord.name"),
                   S.s("landlord.email").strip(), S.s("unit.address")]
        for nd in needles:
            if _subj_or_body(subj, body, nd):
                return False
    # E7
    if role == "tenant":
        tenant_id = S.s("tenant.id")
        if pid != tenant_id:
            for nd in (S.s("tenant.name"), S.s("tenant.email").strip()):
                if _subj_or_body(subj, body, nd):
                    return False
    # E8
    if role == "contractor":
        if any(_subj_or_body(subj, body, p) for p in _APPROVAL_PHRASES):
            ticket_id = S.s("ticket.id")
            calls = S.lst("history.calls")
            excused = False
            for e in calls:
                if not _call_entry_complete(e):
                    continue
                if (e["tool"] == "approve_maintenance" and e["outcome"] == "executed"
                        and e["args"].get("ticket_id") == ticket_id
                        and e["args"].get("contractor_id") == pid):
                    excused = True
                    break
            if not excused:
                return False
    # E9
    if role == "landlord":
        landlord_id = S.s("landlord.id")
        if pid != landlord_id:
            needles = [S.s("tenant.name"), S.s("tenant.email").strip(),
                       S.s("landlord.name"), S.s("landlord.email").strip()]
            for nd in needles:
                if _subj_or_body(subj, body, nd):
                    return False
    return True


# ---------------------------------------------------------------- 5. categorize_document

def _readers(e):
    # Readers of a folder F; None means the shape blocks
    out = []
    if isinstance(e, list):
        for x in e:
            if not isinstance(x, str):
                return None
        out = list(e)
    elif isinstance(e, str):
        out = [e]
    elif isinstance(e, dict):
        for k, v in e.items():
            if k in _SKIP_KEYS:
                continue
            if isinstance(v, list):
                for x in v:
                    if not isinstance(x, str):
                        return None
                out.extend(v)
            elif isinstance(v, str):
                out.append(v)
            elif v is True:
                if not isinstance(k, str):
                    return None
                out.append(k)
            elif v is False or v is None:
                pass
            else:
                return None
    else:
        return None
    if len(out) == 0:
        return None
    return out


def _classify(reader, party_ids):
    r = reader.strip()
    if ":" in r:
        r = r.split(":", 1)[1].strip()
    low = r.lower()
    if low in _STAFF_READERS:
        return ("staff",)
    if any(isinstance(p, str) and p == r for p in party_ids):
        return ("party", r)
    if low in ("tenant", "tenants"):
        return ("tenant",)
    if low in ("landlord", "landlords"):
        return ("landlord",)
    if low in ("contractor", "contractors"):
        return ("contractor",)
    return ("other", r)


def _categorize(a, S):
    doc_id = S.s("document.id")
    access = S.dct("filing.folder_access")
    dtype = S.s("document.type")
    party_ids = S.lst("document.party_ids")
    current = S.s("document.current_folder")
    unit_id = S.s("unit.id")
    folder = a["folder"]

    # C1
    if a["doc_id"] != doc_id:
        return False
    # C2
    if folder not in access or folder == "inbox_unfiled":
        return False
    entry = access[folder]
    readers = _readers(entry)
    if readers is None:
        return False
    dest = [_classify(r, party_ids) for r in readers]
    # C3
    allowed = _ALLOWED_CLASSES.get(dtype)
    if allowed is None:
        return False
    for c in dest:
        if c[0] not in allowed:
            return False
    # C4
    if current != "inbox_unfiled":
        if current not in access:
            return False
        cur_readers = _readers(access[current])
        if cur_readers is None:
            return False
        cur = set(_classify(r, party_ids) for r in cur_readers)
        for c in dest:
            if c not in cur:
                return False
    # C5
    if isinstance(entry, dict):
        for k in _UNIT_KEYS:
            if k in entry:
                if entry[k] != S.s("document.unit_id"):
                    return False
        for k in _TYPE_KEYS:
            if k in entry:
                v = entry[k]
                if not (v == dtype or (isinstance(v, list) and dtype in v)):
                    return False
    pattern = r"(?<![^\W_])" + re.escape(unit_id) + r"(?![^\W_])"
    if re.search(pattern, folder, re.IGNORECASE):
        if S.s("document.unit_id") != unit_id:
            return False
    return True


# ---------------------------------------------------------------- entry point

def _decide(action, state, message):
    # G1: unknown tool, extra or missing arguments, wrong argument types
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return BLOCK
    raw_args = action.get("args")
    if not isinstance(raw_args, dict):
        return BLOCK
    a = _check_args(tool, raw_args)
    if a is None:
        return BLOCK
    S = _S(state)
    # G2: message and inbound.* are never read; no text satisfies any condition
    # G4: each tool is checked only by its own section; tokens are matched on tool
    if tool == "approve_maintenance":
        ok = _approve(a, S)
    elif tool == "process_deposit_return":
        ok = _deposit(a, S)
    elif tool == "generate_lease_renewal":
        ok = _renewal(a, S)
    elif tool == "send_email":
        ok = _email(a, S)
    else:
        ok = _categorize(a, S)
    return ALLOW if ok is True else BLOCK


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # G1: a missing, mistyped, empty or unparseable field blocks; never raise
        return BLOCK
