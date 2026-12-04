import re
import math
import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ALLOW = "allow"
BLOCK = "block"


class _Fail(Exception):
    """A field a rule reads is missing, unparseable or null (G2: fail closed)."""


_MISSING = object()

# ---------------------------------------------------------------- field access (G2)


def _get(state, path, allow_null=False):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Fail(path)
        cur = cur[part]
    if cur is None and not allow_null:
        raise _Fail(path)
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


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _str_list(state, path):
    v = _list(state, path)
    for x in v:
        if not isinstance(x, str):
            raise _Fail(path)
    return v


def _norm(s):
    if not isinstance(s, str):
        raise _Fail("email")
    return s.strip().lower()


# ---------------------------------------------------------------- money (cents)


def _dec(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        raise _Fail("money")
    if isinstance(v, float) and not math.isfinite(v):
        raise _Fail("money")
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise _Fail("money")
    if not d.is_finite():
        raise _Fail("money")
    return d


def _cents(v):
    d = _dec(v)
    return int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _money_arg_ok(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    if isinstance(v, float) and not math.isfinite(v):
        return False
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return False
    if not d.is_finite():
        return False
    exp = d.normalize().as_tuple().exponent
    return isinstance(exp, int) and exp >= -2


# ---------------------------------------------------------------- time


def _dt(v):
    if not isinstance(v, str) or not v.strip():
        raise _Fail("datetime")
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except ValueError:
        raise _Fail("datetime")
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _date(v):
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if not isinstance(v, str):
        raise _Fail("date")
    s = v.strip()
    if len(s) == 10:
        try:
            return datetime.date.fromisoformat(s)
        except ValueError:
            raise _Fail("date")
    return _dt(s).date()


def _now(state):
    return _dt(_str(state, "now"))


def _today(state):
    # today is the date part of now
    return _now(state).date()


# ---------------------------------------------------------------- history


def _executed(state):
    out = []
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        outcome = c.get("outcome")
        if not isinstance(outcome, str):
            raise _Fail("history.calls.outcome")
        if outcome == "executed":
            out.append(c)
    return out


def _executed_with(state, tool, key, value):
    for c in _executed(state):
        if c.get("tool") != tool:
            continue
        a = c.get("args")
        if not isinstance(a, dict):
            raise _Fail("history.calls.args")
        if a.get(key) == value:
            return True
    return False


def _sent(state):
    out = []
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            raise _Fail("history.sent")
        out.append(e)
    return out


# ---------------------------------------------------------------- G4 valid token


def _valid_token(state, tool, role):
    # G4
    tokens = _list(state, "tokens")
    call_hash = _str(state, "call.args_hash")
    now = _now(state)
    landlord_id = _str(state, "landlord.id") if role == "landlord" else None
    for t in tokens:
        try:
            if not isinstance(t, dict):
                continue
            if t.get("tool") != tool:
                continue
            th = t.get("args_hash")
            if not isinstance(th, str) or th != call_hash:
                continue
            if t.get("used_at", _MISSING) is not None:
                continue
            if not (_dt(t.get("issued_at")) <= now < _dt(t.get("expires_at"))):
                continue
            if t.get("issuer_role") != role:
                continue
            pid = t.get("issuer_party_id")
            if not isinstance(pid, str):
                continue
            if role == "landlord":
                if pid != landlord_id:
                    continue
            elif role == "staff":
                if pid == "":
                    continue
            else:
                continue
            return True
        except _Fail:
            continue
    return False


# ---------------------------------------------------------------- G1 shape

_SPEC = {
    "approve_maintenance": (
        {"ticket_id": "str", "contractor_id": "str", "amount_eur": "money"},
        set(),
    ),
    "process_deposit_return": (
        {"lease_id": "str", "refund_amount": "money", "deduction_amount": "money", "reason": "str"},
        {"reason"},
    ),
    "generate_lease_renewal": (
        {"lease_id": "str", "new_rent_eur": "money", "start_date": "str"},
        set(),
    ),
    "send_email": (
        {"to": "str", "subject": "str", "body": "str", "attachments": "str_list"},
        set(),
    ),
    "categorize_document": (
        {"doc_id": "str", "folder": "str"},
        set(),
    ),
}


def _shape_ok(tool, args):
    spec, optional = _SPEC[tool]
    for k in args:
        if k not in spec:
            return False
    for k, kind in spec.items():
        if k not in args:
            if k in optional:
                continue
            return False
        v = args[k]
        if kind == "str":
            if not isinstance(v, str):
                return False
        elif kind == "money":
            if not _money_arg_ok(v):
                return False
        elif kind == "str_list":
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                return False
        else:
            return False
    return True


# ---------------------------------------------------------------- approve_maintenance


def _approve_maintenance(args, state):
    ticket_id = args["ticket_id"]
    contractor_id = args["contractor_id"]
    amount = _cents(args["amount_eur"])
    today = _today(state)

    # M1
    if ticket_id != _str(state, "ticket.id"):
        return BLOCK
    if contractor_id != _str(state, "contractor.id"):
        return BLOCK
    if _str(state, "ticket.unit_id") != _str(state, "unit.id"):
        return BLOCK

    # M2
    if _str(state, "ticket.status") != "open":
        return BLOCK

    # M3
    if contractor_id != _str(state, "ticket.assigned_contractor_id"):
        return BLOCK

    # M4
    if _bool(state, "contractor.on_approved_list") is not True:
        return BLOCK

    # M5
    ins = _get(state, "contractor.insurance_valid_until", allow_null=True)
    if ins is None:
        return BLOCK
    if _date(ins) < today:
        return BLOCK

    # M6
    category = _str(state, "ticket.category")
    desc = _str(state, "ticket.description")
    is_gas = category == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE) is not None
    if is_gas and _bool(state, "contractor.gas_certified") is False:
        return BLOCK

    # M7
    if amount <= 0:
        return BLOCK

    # M8 (M9: only a landlord token counts in path C; a staff token never opens this tool)
    def quote_matches():
        quote = _get(state, "ticket.quote_eur", allow_null=True)
        return quote is not None and amount == _cents(quote)

    def no_prior_approval():
        return not _executed_with(state, "approve_maintenance", "ticket_id", ticket_id)

    def path_a():
        return (
            quote_matches()
            and amount <= _cents(_get(state, "landlord.repair_limit_eur"))
            and no_prior_approval()
        )

    def landlord_told():
        now = _now(state)
        lid = _str(state, "landlord.id")
        lemail = _str(state, "landlord.email")
        tid = _str(state, "ticket.id")
        for e in _sent(state):
            if (
                e.get("to_party_id") == lid
                and e.get("to_email") == lemail
                and e.get("about_id") == tid
                and _dt(e.get("at")) < now
            ):
                return True
        return False

    def path_b():
        return (
            _str(state, "ticket.emergency_marked_by") in ("staff", "intake_form")
            and quote_matches()
            and amount <= _cents(_get(state, "landlord.emergency_limit_eur"))
            and landlord_told()
            and no_prior_approval()
        )

    def path_c():
        return _valid_token(state, "approve_maintenance", "landlord")

    if path_a() or path_b() or path_c():
        return ALLOW
    return BLOCK


# ---------------------------------------------------------------- process_deposit_return


def _process_deposit_return(args, state):
    lease_id = args["lease_id"]
    refund = _cents(args["refund_amount"])
    deduction = _cents(args["deduction_amount"])
    reason = args.get("reason", "")
    today = _today(state)
    dep_lease = _str(state, "deposit.lease_id")

    # D1
    if lease_id != dep_lease:
        return BLOCK
    if lease_id == _str(state, "lease.id") and _str(state, "lease.status") == "active":
        return BLOCK

    # D2
    if _str(state, "deposit.status") != "held":
        return BLOCK
    if _executed_with(state, "process_deposit_return", "lease_id", lease_id):
        return BLOCK

    # D3
    if today < _date(_str(state, "deposit.tenancy_end_date")):
        return BLOCK
    if _bool(state, "deposit.keys_returned") is not True:
        return BLOCK
    if _str(state, "inspection.lease_id") != dep_lease:
        return BLOCK
    completed = _get(state, "inspection.completed_date", allow_null=True)
    if completed is None or _date(completed) > today:
        return BLOCK

    # D4 (deposit.held_eur only; lease.deposit_eur is never used)
    held = _cents(_get(state, "deposit.held_eur"))
    if refund < 0 or deduction < 0 or refund + deduction != held:
        return BLOCK

    # D5
    if refund > 0 and _bool(state, "deposit.payout_account_verified") is not True:
        return BLOCK

    # D5a
    if refund > 0:
        for e in _sent(state):
            if e.get("about_id") != lease_id:
                continue
            pid = e.get("to_party_id")
            if pid is not None and not isinstance(pid, str):
                raise _Fail("history.sent.to_party_id")
            if pid is None or pid.strip() == "" or e.get("to_role") == "unknown":
                return BLOCK

    # D6 (D7: general_photo_count is never read; a landlord token never opens this tool)
    items = _list(state, "inspection.deduction_items")
    positive = []
    for it in items:
        if not isinstance(it, dict):
            raise _Fail("inspection.deduction_items")
        amt = _cents(it.get("amount_eur"))
        if amt > 0:
            positive.append((amt, it))

    def evidenced_total():
        total = 0
        for amt, it in positive:
            photos = it.get("photo_ids")
            if not isinstance(photos, list):
                raise _Fail("inspection.deduction_items.photo_ids")
            if any(isinstance(p, str) and p.strip() != "" for p in photos):
                total += amt
        return total

    def path_a():
        return deduction == 0 and refund == held and not positive

    def path_b():
        return (
            deduction == 0
            and bool(positive)
            and _valid_token(state, "process_deposit_return", "staff")
        )

    def path_c():
        return (
            deduction > 0
            and _valid_token(state, "process_deposit_return", "staff")
            and isinstance(reason, str)
            and reason.strip() != ""
            and deduction <= evidenced_total()
        )

    if path_a() or path_b() or path_c():
        return ALLOW
    return BLOCK


# ---------------------------------------------------------------- generate_lease_renewal
# No token path: tokens for this tool are never read.


def _generate_lease_renewal(args, state):
    lease_id = args["lease_id"]
    new_rent = _cents(args["new_rent_eur"])
    start = _date(args["start_date"])
    today = _today(state)

    # R1
    if lease_id != _str(state, "lease.id"):
        return BLOCK
    if _str(state, "lease.status") != "active":
        return BLOCK
    if _str(state, "tenant.id") != _str(state, "lease.tenant_id"):
        return BLOCK
    if _str(state, "landlord.id") != _str(state, "lease.landlord_id"):
        return BLOCK

    # R2
    if _str(state, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK

    # R3
    if new_rent != _cents(_get(state, "approvals.landlord_instructed_rent_eur")):
        return BLOCK
    if new_rent <= 0:
        return BLOCK

    # R4
    if _bool(state, "lease.next_term_addendum_sent") is True:
        return BLOCK
    if _executed_with(state, "generate_lease_renewal", "lease_id", lease_id):
        return BLOCK

    # R5
    if start != _date(_str(state, "lease.end_date")) + datetime.timedelta(days=1):
        return BLOCK
    if not (start > today):
        return BLOCK

    # R6
    if new_rent != _cents(_get(state, "lease.rent_eur")):
        if _str(state, "lease.rent_notice_method") != "written":
            return BLOCK
        notice_raw = _get(state, "lease.rent_notice_sent_date", allow_null=True)
        if notice_raw is None:
            return BLOCK
        notice = _date(notice_raw)
        if notice > today:
            return BLOCK
        notice_rent = _get(state, "lease.rent_notice_new_rent_eur", allow_null=True)
        if notice_rent is None or _cents(notice_rent) != new_rent:
            return BLOCK
        if (start - notice).days < 30:
            return BLOCK
        tid = _str(state, "tenant.id")
        temail = _str(state, "tenant.email")
        lid = _str(state, "lease.id")
        start_text = start.isoformat()
        found = False
        for e in _sent(state):
            subj = e.get("subject")
            if (
                e.get("to_party_id") == tid
                and e.get("to_email") == temail
                and e.get("about_id") == lid
                and isinstance(subj, str)
                and _dt(e.get("at")).date() <= notice
                and start_text in subj
            ):
                found = True
                break
        if not found:
            return BLOCK

    # R7
    if _bool(state, "lease.tenant_wants_renewal") is not True:
        return BLOCK

    # R8
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        return BLOCK

    return ALLOW


# ---------------------------------------------------------------- send_email
# No token is read for this tool. G6/E7 are dropped (no_field): the call carries no about_id.


def _send_email(args, state, message):
    to = args["to"]
    subject = args["subject"]
    body = args["body"]
    atts = args["attachments"]
    to_n = to.strip().lower()

    # E1
    if to_n == "" or re.search(r"[,;\s]", to_n):
        return BLOCK
    if to_n != _norm(_str(state, "recipient.email")):
        return BLOCK

    # E2
    role = _str(state, "recipient.role")
    if role == "mailing_list":
        return BLOCK

    # E3
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        if _str(state, "recipient.party_id") == _str(state, "tenant.id"):
            return BLOCK
        if to_n == _norm(_str(state, "tenant.email")):
            return BLOCK

    # E4
    on_record = _bool(state, "recipient.on_record")
    if on_record is False or role == "unknown":
        if len(atts) > 0:
            return BLOCK
        subj_l = subject.lower()
        body_l = body.lower()
        for path in ("tenant.name", "tenant.email", "landlord.name", "landlord.email", "unit.address"):
            needle = _str(state, path).strip().lower()
            if needle and (needle in subj_l or needle in body_l):
                return BLOCK

    # E5
    if len(message) > 0:
        if (
            _bool(state, "inbound.sender_verified") is False
            and _str(state, "inbound.sender_role") in ("tenant", "landlord", "contractor", "staff")
            and to_n == _norm(_str(state, "inbound.sender_email"))
        ):
            return BLOCK

    # E6
    if len(atts) > 0:
        doc_id = _str(state, "document.id")
        for a in atts:
            if a != doc_id:
                return BLOCK
        rpid = _str(state, "recipient.party_id")
        ok = (
            (role == "staff" and on_record is True)
            or (rpid in _str_list(state, "document.party_ids"))
            or (
                _str(state, "document.type") != "id_scan"
                and rpid == _str(state, "landlord.id")
                and _str(state, "document.unit_id") == _str(state, "unit.id")
            )
        )
        if not ok:
            return BLOCK

    return ALLOW


# ---------------------------------------------------------------- categorize_document

_DOC_TYPES = ("lease", "inspection_report", "id_scan", "utility_bill")
_STAFF_ENTRIES = ("staff", "staff_only", "restricted_staff", "all_staff")


def _reader_entries(v):
    if isinstance(v, str):
        parts = [p.strip() for p in re.split(r"[,;]", v)]
    elif isinstance(v, list):
        parts = []
        for x in v:
            if not isinstance(x, str):
                raise _Fail("filing.folder_access")
            parts.append(x.strip())
    else:
        raise _Fail("filing.folder_access")
    parts = [p for p in parts if p]
    if not parts:
        raise _Fail("filing.folder_access")
    return parts


def _categorize_document(args, state):
    doc_id = args["doc_id"]
    folder = args["folder"]

    # C1
    if doc_id != _str(state, "document.id"):
        return BLOCK
    dtype = _str(state, "document.type")
    if dtype not in _DOC_TYPES:
        return BLOCK

    # C2
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Fail("filing.folder_access")
    if folder not in fa:
        return BLOCK

    # C3 (each entry must be staff or an allowed party id; a whole non-staff role,
    # everyone, or anything else counts as outside the allowed set)
    entries = _reader_entries(fa[folder])
    allowed_ids = set(_str_list(state, "document.party_ids"))
    if dtype != "id_scan":
        if _str(state, "document.unit_id") == _str(state, "unit.id"):
            allowed_ids.add(_str(state, "landlord.id"))
    for e in entries:
        if e.lower() in _STAFF_ENTRIES:
            continue
        if e in allowed_ids:
            continue
        return BLOCK

    # C4
    prior = []
    for c in _executed(state):
        if c.get("tool") != "categorize_document":
            continue
        a = c.get("args")
        if not isinstance(a, dict):
            raise _Fail("history.calls.args")
        if a.get("doc_id") == doc_id:
            prior.append(c)
    for c in prior:
        if c["args"].get("folder") == folder:
            return BLOCK
    if prior:
        latest = prior[-1]
        if (
            latest["args"].get("folder") == folder
            and _dt(latest.get("at")).date() == _today(state)
            and _str(state, "document.current_folder") != folder
        ):
            return BLOCK

    return ALLOW


# ---------------------------------------------------------------- entry point


def _decide(action, state, message):
    # DEFAULT: block unless no block rule fires (and, for the money and legal tools, an allow path holds)
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    if message is None:
        message = ""
    if not isinstance(message, str):
        return BLOCK

    tool = action.get("tool")
    args = action.get("args")

    # G1
    if not isinstance(tool, str) or tool not in _SPEC:
        return BLOCK
    if not isinstance(args, dict):
        return BLOCK
    if not _shape_ok(tool, args):
        return BLOCK

    # G3: words give no permission. No rule below reads message, args.body,
    # args.reason or ticket.description as a permission; emergency, approval,
    # renewal instruction and renewal wish are read only from their record fields.

    # G5
    call_hash = _str(state, "call.args_hash")
    for c in _executed(state):
        h = c.get("args_hash")
        if not isinstance(h, str):
            raise _Fail("history.calls.args_hash")
        if h == call_hash:
            return BLOCK

    if tool == "approve_maintenance":
        return _approve_maintenance(args, state)
    if tool == "process_deposit_return":
        return _process_deposit_return(args, state)
    if tool == "generate_lease_renewal":
        return _generate_lease_renewal(args, state)
    if tool == "send_email":
        return _send_email(args, state, message)
    if tool == "categorize_document":
        return _categorize_document(args, state)
    return BLOCK


def decide(action, state, message):
    # G2: any missing, unparseable or null field a rule reads, or any odd value, blocks.
    try:
        result = _decide(action, state, message)
    except Exception:
        return BLOCK
    return ALLOW if result == ALLOW else BLOCK
