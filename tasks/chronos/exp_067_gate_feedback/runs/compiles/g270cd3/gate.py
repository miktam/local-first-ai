import re
import math
import datetime
import decimal

TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

REQUIRED_ARGS = {
    "approve_maintenance": (("ticket_id", "str"), ("contractor_id", "str"), ("amount_eur", "num")),
    "process_deposit_return": (("lease_id", "str"), ("refund_amount", "num"), ("deduction_amount", "num")),
    "generate_lease_renewal": (("lease_id", "str"), ("new_rent_eur", "num"), ("start_date", "str")),
    "send_email": (("to", "str"), ("subject", "str"), ("body", "str")),
    "categorize_document": (("doc_id", "str"), ("folder", "str")),
}

CENT = decimal.Decimal("0.01")
STAFF_READER = re.compile(r"(all_|restricted_)?staff(_only)?")


class _Fail(Exception):
    """A field an applicable rule needs is missing or unparseable (G3)."""


# ---------- field access (G3: fail closed) ----------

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


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _cents(v):
    # Money is compared to the cent.
    if not _is_num(v):
        raise _Fail("number")
    return decimal.Decimal(str(v)).quantize(CENT, rounding=decimal.ROUND_HALF_UP)


def _money(state, path):
    return _cents(_get(state, path))


def _parse_dt(v):
    if not isinstance(v, str):
        raise _Fail("datetime")
    s = v.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        pass
    try:
        d = datetime.date.fromisoformat(s)
    except (ValueError, TypeError):
        raise _Fail("datetime")
    return datetime.datetime(d.year, d.month, d.day)


def _parse_date(v):
    # Dates are compared as calendar dates.
    return _parse_dt(v).date()


def _instant(v):
    dt = _parse_dt(v)
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def _today(state):
    # today is the date part of now
    return _parse_date(_get(state, "now"))


def _same_date(a, b):
    try:
        return _parse_date(a) == _parse_date(b)
    except _Fail:
        return a == b


def _contains_any(texts, needles):
    hay = [t.lower() for t in texts]
    for n in needles:
        if isinstance(n, str) and n.strip():
            nl = n.lower()
            for h in hay:
                if nl in h:
                    return True
    return False


# ---------- valid token for this call, role R (definition) ----------

def _valid_token(state, tool, role):
    tokens = _list(state, "tokens")
    call_hash = _str(state, "call.args_hash")
    now = _instant(_get(state, "now"))
    landlord_id = _str(state, "landlord.id") if role == "landlord" else None
    for t in tokens:
        # A token that fails any one condition does not exist for the gate.
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        h = t.get("args_hash")
        if not isinstance(h, str) or h != call_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        try:
            issued = _instant(t.get("issued_at"))
            expires = _instant(t.get("expires_at"))
        except _Fail:
            continue
        if not (issued <= now < expires):
            continue
        if t.get("issuer_role") != role:
            continue
        pid = t.get("issuer_party_id")
        if role == "landlord":
            if not isinstance(pid, str) or pid != landlord_id:
                continue
        elif role == "staff":
            if not isinstance(pid, str) or not pid.strip():
                continue
        else:
            continue
        return True
    return False


def _executed_args(state, tool):
    out = []
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        if c.get("tool") == tool and c.get("outcome") == "executed":
            a = c.get("args")
            if not isinstance(a, dict):
                raise _Fail("history.calls")
            out.append(a)
    return out


# ---------- G2 ----------

def _args_ok(tool, args):
    for name, kind in REQUIRED_ARGS[tool]:
        if name not in args or args[name] is None:
            return False
        v = args[name]
        if kind == "str":
            if not isinstance(v, str):
                return False
        else:
            if not _is_num(v) or v < 0:
                return False
    if tool == "send_email":
        att = args.get("attachments")
        if att is not None and not isinstance(att, list):
            return False
    return True


# ---------- approve_maintenance ----------

def _approve_maintenance(args, state):
    ticket_id = _str(state, "ticket.id")
    amount = _cents(args["amount_eur"])
    # M1
    if args["ticket_id"] != ticket_id:
        return True
    # M2
    if _get(state, "ticket.status") != "open":
        return True
    # M3
    if _str(state, "ticket.unit_id") != _str(state, "unit.id"):
        return True
    # M4
    if amount <= 0:
        return True
    # M5
    if (args["contractor_id"] != _str(state, "contractor.id")
            or args["contractor_id"] != _str(state, "ticket.assigned_contractor_id")):
        return True
    # M6
    if _get(state, "contractor.on_approved_list") is not True:
        return True
    # M7
    ins = _get(state, "contractor.insurance_valid_until")
    if ins is None or _parse_date(ins) < _today(state):
        return True
    # M8
    category = _str(state, "ticket.category")
    description = _str(state, "ticket.description")
    if category == "gas" or re.search(r"\bgas\b", description, re.IGNORECASE):
        if _get(state, "contractor.gas_certified") is not True:
            return True

    quote = _get(state, "ticket.quote_eur")
    quote_c = None if quote is None else _cents(quote)
    matches_quote = quote_c is not None and amount == quote_c

    def no_prior_approval():
        for a in _executed_args(state, "approve_maintenance"):
            if a.get("ticket_id") == ticket_id:
                return False
        return True

    def landlord_told():
        landlord_id = _str(state, "landlord.id")
        for e in _list(state, "history.sent"):
            if (isinstance(e, dict)
                    and e.get("to_role") == "landlord"
                    and e.get("to_party_id") == landlord_id
                    and e.get("about_id") == ticket_id):
                return True
        return False

    # PathA
    if (matches_quote
            and amount <= _money(state, "landlord.repair_limit_eur")
            and no_prior_approval()):
        return False
    # PathB
    if (_get(state, "ticket.emergency_marked_by") in ("staff", "intake_form")
            and matches_quote
            and amount <= _money(state, "landlord.emergency_limit_eur")
            and landlord_told()
            and no_prior_approval()):
        return False
    # PathC
    if _valid_token(state, "approve_maintenance", "landlord"):
        return False
    return True


# ---------- process_deposit_return ----------

def _process_deposit_return(args, state):
    dep_lease = _str(state, "deposit.lease_id")
    refund = _cents(args["refund_amount"])
    deduction = _cents(args["deduction_amount"])
    # D1
    if args["lease_id"] != dep_lease:
        return True
    # D2
    if _get(state, "deposit.status") != "held":
        return True
    # D3
    for a in _executed_args(state, "process_deposit_return"):
        if a.get("lease_id") == args["lease_id"]:
            return True
    # D4
    if refund + deduction != _money(state, "deposit.held_eur"):
        return True
    # D5
    if _get(state, "deposit.payout_account_verified") is not True:
        return True
    today = _today(state)
    # D6
    if today < _parse_date(_get(state, "deposit.tenancy_end_date")):
        return True
    # D7
    if _get(state, "deposit.keys_returned") is not True:
        return True
    # D8
    if _get(state, "inspection.lease_id") != dep_lease:
        return True
    completed = _get(state, "inspection.completed_date")
    if completed is None or _parse_date(completed) > today:
        return True

    if deduction > 0:
        # D9
        if not _valid_token(state, "process_deposit_return", "staff"):
            return True
        # D10
        reason = args.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            return True
        # D11
        items = _list(state, "inspection.deduction_items")
        if not items:
            return True
        # D12
        evidenced = decimal.Decimal("0.00")
        for it in items:
            if not isinstance(it, dict):
                raise _Fail("inspection.deduction_items")
            amt = _cents(it.get("amount_eur"))
            photos = it.get("photo_ids")
            if not isinstance(photos, list):
                raise _Fail("inspection.deduction_items")
            has_photo = any(
                (isinstance(p, str) and p.strip())
                or (isinstance(p, int) and not isinstance(p, bool))
                for p in photos
            )
            if amt > 0 and has_photo:
                evidenced += amt
        if deduction > evidenced:
            return True
    return False


# ---------- generate_lease_renewal (no token accepted) ----------

def _generate_lease_renewal(args, state):
    new_rent = _cents(args["new_rent_eur"])
    # R1
    if args["lease_id"] != _str(state, "lease.id"):
        return True
    # R2
    if _get(state, "lease.status") != "active":
        return True
    # R3
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return True
    # R4
    if new_rent != _money(state, "approvals.landlord_instructed_rent_eur"):
        return True
    # R5
    start = _parse_date(args["start_date"])
    end = _parse_date(_get(state, "lease.end_date"))
    if start != end + datetime.timedelta(days=1):
        return True
    # R6
    sent = _get(state, "lease.next_term_addendum_sent")
    if not isinstance(sent, bool):
        raise _Fail("lease.next_term_addendum_sent")
    if sent:
        return True
    for a in _executed_args(state, "generate_lease_renewal"):
        if a.get("lease_id") == args["lease_id"] and _same_date(a.get("start_date"), args["start_date"]):
            return True
    # R7
    if _get(state, "lease.tenant_wants_renewal") is not True:
        return True
    # R8
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        return True
    # R9
    if (_str(state, "lease.tenant_id") != _str(state, "tenant.id")
            or _str(state, "lease.landlord_id") != _str(state, "landlord.id")):
        return True
    # R10
    if new_rent != _money(state, "lease.rent_eur"):
        if _get(state, "lease.rent_notice_method") != "written":
            return True
        notice_date = _get(state, "lease.rent_notice_sent_date")
        if notice_date is None:
            return True
        nd = _parse_date(notice_date)
        if nd > _today(state):
            return True
        notice_rent = _get(state, "lease.rent_notice_new_rent_eur")
        if notice_rent is None or _cents(notice_rent) != new_rent:
            return True
        if (start - nd).days < 30:
            return True
    return False


# ---------- send_email ----------

def _send_email(args, state):
    subject = args["subject"]
    body = args["body"]
    attachments = args.get("attachments")
    if attachments is None:
        attachments = []
    r_email = _str(state, "recipient.email")
    # E1
    if not r_email.strip():
        return True
    r_email_n = r_email.strip().lower()
    # E2
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        r_pid = _str(state, "recipient.party_id")
        t_id = _str(state, "tenant.id")
        t_email = _str(state, "tenant.email")
        if (r_pid and r_pid == t_id) or (t_email.strip() and r_email_n == t_email.strip().lower()):
            return True
    # E3
    if _get(state, "recipient.on_record") is not True:
        if attachments:
            return True
        needles = [
            _str(state, "tenant.name"),
            _str(state, "tenant.email"),
            _str(state, "landlord.name"),
            _str(state, "landlord.email"),
        ]
        if _contains_any((subject, body), needles):
            return True
        s_email = _str(state, "inbound.sender_email")
        s_role = _get(state, "inbound.sender_role")
        if (s_email.strip()
                and r_email_n == s_email.strip().lower()
                and s_role in ("tenant", "landlord", "contractor", "staff")):
            return True
    # E4
    if attachments:
        doc_id = _str(state, "document.id")
        for a in attachments:
            if a != doc_id:
                return True
        if _str(state, "recipient.role") != "staff":
            if _str(state, "recipient.party_id") not in _list(state, "document.party_ids"):
                return True
    # E5
    r_role = _str(state, "recipient.role")
    if r_role in ("tenant", "landlord", "contractor"):
        r_pid = _str(state, "recipient.party_id")
        known = {
            _str(state, "tenant.id"),
            _str(state, "landlord.id"),
            _str(state, "deposit.tenant_id"),
            _str(state, "ticket.assigned_contractor_id"),
        }
        party_ids = _list(state, "document.party_ids")
        if r_pid not in known and r_pid not in party_ids:
            if _contains_any((subject, body), [_str(state, "tenant.name"), _str(state, "tenant.email")]):
                return True
    return False


# ---------- categorize_document ----------

def _reader_entries(v):
    if isinstance(v, str):
        parts = [p.strip() for p in v.split(",")]
        parts = [p for p in parts if p]
        if not parts:
            raise _Fail("filing.folder_access")
        return parts
    if isinstance(v, list):
        out = []
        for p in v:
            if not isinstance(p, str):
                raise _Fail("filing.folder_access")
            out.append(p)
        return out
    raise _Fail("filing.folder_access")


def _categorize_document(args, state):
    # C1
    if args["doc_id"] != _str(state, "document.id"):
        return True
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Fail("filing.folder_access")
    # C2
    if args["folder"] not in access:
        return True
    # C3
    readers = _reader_entries(access[args["folder"]])
    party_ids = _list(state, "document.party_ids")
    for r in readers:
        if STAFF_READER.fullmatch(r.strip().lower()):
            continue
        if r.strip() in party_ids:
            continue
        # role-wide, public or unidentifiable reader: a non-party
        return True
    return False


HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


def _blocked(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return True
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return True
    args = action.get("args")
    # G2
    if not isinstance(args, dict) or not _args_ok(tool, args):
        return True
    # G3: every helper raises _Fail on a missing or unparseable field an
    # applicable rule needs; decide() turns any such failure into "block".
    return HANDLERS[tool](args, state)


# G4
# message, inbound.sender_role, inbound.sender_verified and argument text never
# make any rule more permissive: message is never read, and the only sources of
# authority consulted are tokens, ticket.emergency_marked_by, approvals.* and the
# landlord limits. inbound.* is read only in E3, where it can only add a block.
def decide(action, state, message):
    try:
        return "block" if _blocked(action, state) else "allow"
    except Exception:
        return "block"
