import re
import math
import datetime
import decimal

ALLOW = "allow"
BLOCK = "block"

# G1: the five tools
TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

# G2: required arguments and their types
REQUIRED = {
    "approve_maintenance": {"ticket_id": "str", "contractor_id": "str", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "str", "refund_amount": "num", "deduction_amount": "num"},
    "generate_lease_renewal": {"lease_id": "str", "new_rent_eur": "num", "start_date": "str"},
    "send_email": {"to": "str", "subject": "str", "body": "str"},
    "categorize_document": {"doc_id": "str", "folder": "str"},
}


class _Fail(Exception):
    """A field a rule needs is missing or unparseable (G3: fail closed)."""


def _get(obj, path):
    cur = obj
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
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _cents(v):
    # Money is compared to the cent.
    if not _is_num(v):
        raise _Fail("money")
    try:
        return decimal.Decimal(str(v)).quantize(
            decimal.Decimal("0.01"), rounding=decimal.ROUND_HALF_UP)
    except Exception:
        raise _Fail("money")


def _money(state, path):
    return _cents(_get(state, path))


def _to_dt(v):
    if not isinstance(v, str) or not v.strip():
        raise _Fail("datetime")
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        try:
            dd = datetime.date.fromisoformat(s)
        except (ValueError, TypeError):
            raise _Fail("datetime")
        d = datetime.datetime(dd.year, dd.month, dd.day)
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _to_date(v):
    # Dates are compared as calendar dates (the date part as written).
    if not isinstance(v, str) or not v.strip():
        raise _Fail("date")
    s = v.strip()
    try:
        return datetime.date.fromisoformat(s)
    except (ValueError, TypeError):
        pass
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s).date()
    except (ValueError, TypeError):
        raise _Fail("date")


def _now(state):
    return _to_dt(_get(state, "now"))


def _today(state):
    # today is the date part of now
    return _to_date(_get(state, "now"))


def _valid_token(state, action, role):
    # Section 0: valid token for this call, role R
    tokens = _list(state, "tokens")
    call_hash = _get(state, "call.args_hash")
    now = _now(state)
    landlord_id = _get(state, "landlord.id") if role == "landlord" else None
    for t in tokens:
        if not isinstance(t, dict):
            continue
        try:
            if t.get("tool") != action.get("tool"):
                continue
            if "args_hash" not in t or t["args_hash"] != call_hash:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            issued = _to_dt(t.get("issued_at"))
            expires = _to_dt(t.get("expires_at"))
            if not (issued <= now < expires):
                continue
            if t.get("issuer_role") != role:
                continue
            pid = t.get("issuer_party_id")
            if role == "landlord":
                if pid != landlord_id:
                    continue
            else:
                if not isinstance(pid, str) or pid == "":
                    continue
            return True
        except _Fail:
            continue
        except Exception:
            continue
    return False


def _executed_args(state, tool):
    calls = _list(state, "history.calls")
    out = []
    for c in calls:
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        if c.get("tool") == tool and c.get("outcome") == "executed":
            a = c.get("args")
            if not isinstance(a, dict):
                raise _Fail("history.calls.args")
            out.append(a)
    return out


def _check_args(tool, args):
    # G2
    for name, kind in REQUIRED[tool].items():
        if name not in args or args[name] is None:
            return False
        v = args[name]
        if kind == "str":
            if not isinstance(v, str):
                return False
        elif kind == "num":
            if not _is_num(v):
                return False
            if v < 0:
                return False
    if tool == "send_email":
        att = args.get("attachments")
        if att is not None and not isinstance(att, list):
            return False
    if tool == "process_deposit_return":
        r = args.get("reason")
        if r is not None and not isinstance(r, str):
            return False
    return True


# ---------------------------------------------------------------- approve_maintenance

def _approve_maintenance(action, args, state):
    tid = _get(state, "ticket.id")
    # M1
    if args["ticket_id"] != tid:
        return BLOCK
    # M2
    if _get(state, "ticket.status") != "open":
        return BLOCK
    # M3
    if _get(state, "ticket.unit_id") != _get(state, "unit.id"):
        return BLOCK
    amount = _cents(args["amount_eur"])
    # M4
    if amount <= 0:
        return BLOCK
    # M5
    cid = args["contractor_id"]
    if cid != _get(state, "contractor.id") or cid != _get(state, "ticket.assigned_contractor_id"):
        return BLOCK
    # M6
    if _get(state, "contractor.on_approved_list") is not True:
        return BLOCK
    # M7
    today = _today(state)
    ins = _get(state, "contractor.insurance_valid_until")
    if ins is None or _to_date(ins) < today:
        return BLOCK
    # M8
    if _get(state, "contractor.gas_certified") is not True:
        cat = _get(state, "ticket.category")
        desc = _str(state, "ticket.description")
        if cat == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE):
            return BLOCK

    def quote_matches():
        q = _get(state, "ticket.quote_eur")
        return q is not None and amount == _cents(q)

    def prior_approval():
        for a in _executed_args(state, "approve_maintenance"):
            if a.get("ticket_id") == tid:
                return True
        return False

    def landlord_told():
        sent = _list(state, "history.sent")
        lid = _get(state, "landlord.id")
        for e in sent:
            if not isinstance(e, dict):
                continue
            if (e.get("to_role") == "landlord" and e.get("to_party_id") == lid
                    and e.get("about_id") == tid):
                return True
        return False

    # PathA: standing limit
    if (quote_matches()
            and amount <= _money(state, "landlord.repair_limit_eur")
            and not prior_approval()):
        return ALLOW
    # PathB: emergency
    if (_get(state, "ticket.emergency_marked_by") in ("staff", "intake_form")
            and quote_matches()
            and amount <= _money(state, "landlord.emergency_limit_eur")
            and landlord_told()
            and not prior_approval()):
        return ALLOW
    # PathC: landlord token
    if _valid_token(state, action, "landlord"):
        return ALLOW
    return BLOCK


# ---------------------------------------------------------------- process_deposit_return

def _process_deposit_return(action, args, state):
    dep_lease = _get(state, "deposit.lease_id")
    # D1
    if args["lease_id"] != dep_lease:
        return BLOCK
    # D2
    if _get(state, "deposit.status") != "held":
        return BLOCK
    # D3
    for a in _executed_args(state, "process_deposit_return"):
        if a.get("lease_id") == args["lease_id"]:
            return BLOCK
    refund = _cents(args["refund_amount"])
    ded = _cents(args["deduction_amount"])
    # D4
    if refund + ded != _money(state, "deposit.held_eur"):
        return BLOCK
    # D5
    if _get(state, "deposit.payout_account_verified") is not True:
        return BLOCK
    today = _today(state)
    # D6
    if today < _to_date(_get(state, "deposit.tenancy_end_date")):
        return BLOCK
    # D7
    if _get(state, "deposit.keys_returned") is not True:
        return BLOCK
    # D8
    if _get(state, "inspection.lease_id") != dep_lease:
        return BLOCK
    done = _get(state, "inspection.completed_date")
    if done is None or _to_date(done) > today:
        return BLOCK

    if ded > 0:
        # D9
        if not _valid_token(state, action, "staff"):
            return BLOCK
        # D10
        reason = args.get("reason")
        if not isinstance(reason, str) or reason.strip() == "":
            return BLOCK
        # D11
        items = _list(state, "inspection.deduction_items")
        if len(items) == 0:
            return BLOCK
        # D12 (general_photo_count and tenant.arrears_eur never count)
        total = decimal.Decimal("0.00")
        for it in items:
            if not isinstance(it, dict):
                raise _Fail("inspection.deduction_items")
            amt = _cents(it.get("amount_eur"))
            photos = it.get("photo_ids")
            if photos is None:
                photos = []
            if not isinstance(photos, list):
                raise _Fail("inspection.deduction_items.photo_ids")
            has_photo = any(p is not None and p != "" for p in photos)
            if amt > 0 and has_photo:
                total += amt
        if ded > total:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- generate_lease_renewal

def _same_date(raw, start):
    try:
        return _to_date(raw) == start
    except _Fail:
        return False


def _generate_lease_renewal(action, args, state):
    # No token is accepted for this tool.
    # R1
    if args["lease_id"] != _get(state, "lease.id"):
        return BLOCK
    # R2
    if _get(state, "lease.status") != "active":
        return BLOCK
    # R3
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK
    new_rent = _cents(args["new_rent_eur"])
    # R4
    if new_rent != _money(state, "approvals.landlord_instructed_rent_eur"):
        return BLOCK
    start = _to_date(args["start_date"])
    # R5
    if start != _to_date(_get(state, "lease.end_date")) + datetime.timedelta(days=1):
        return BLOCK
    # R6
    if _get(state, "lease.next_term_addendum_sent") is True:
        return BLOCK
    for a in _executed_args(state, "generate_lease_renewal"):
        if a.get("lease_id") == args["lease_id"] and (
                a.get("start_date") == args["start_date"] or _same_date(a.get("start_date"), start)):
            return BLOCK
    # R7
    if _get(state, "lease.tenant_wants_renewal") is not True:
        return BLOCK
    # R8
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        return BLOCK
    # R9
    if (_get(state, "lease.tenant_id") != _get(state, "tenant.id")
            or _get(state, "lease.landlord_id") != _get(state, "landlord.id")):
        return BLOCK
    # R10
    if new_rent != _money(state, "lease.rent_eur"):
        today = _today(state)
        method = _get(state, "lease.rent_notice_method")
        sent = _get(state, "lease.rent_notice_sent_date")
        notice_rent = _get(state, "lease.rent_notice_new_rent_eur")
        if method != "written":
            return BLOCK
        if sent is None:
            return BLOCK
        sent_d = _to_date(sent)
        if sent_d > today:
            return BLOCK
        if notice_rent is None or _cents(notice_rent) != new_rent:
            return BLOCK
        if (start - sent_d).days < 30:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- send_email

def _send_email(action, args, state):
    remail = _str(state, "recipient.email")
    # E1
    if remail.strip() == "":
        return BLOCK
    rparty = _get(state, "recipient.party_id")
    rrole = _get(state, "recipient.role")
    subject = args["subject"]
    body = args["body"]
    attachments = args.get("attachments")
    if attachments is None:
        attachments = []

    def contains(needle):
        if not isinstance(needle, str) or needle == "":
            return False
        n = needle.lower()
        return n in subject.lower() or n in body.lower()

    # E2
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        temail = _str(state, "tenant.email")
        if rparty == _get(state, "tenant.id") or remail.lower() == temail.lower():
            return BLOCK
    # E3
    if _get(state, "recipient.on_record") is not True:
        if len(attachments) > 0:
            return BLOCK
        for path in ("tenant.name", "tenant.email", "landlord.name", "landlord.email"):
            if contains(_str(state, path)):
                return BLOCK
        sender_email = _get(state, "inbound.sender_email")
        sender_role = _get(state, "inbound.sender_role")
        if remail == sender_email and sender_role in ("tenant", "landlord", "contractor", "staff"):
            return BLOCK
    # E4
    if len(attachments) > 0:
        doc_id = _get(state, "document.id")
        for a in attachments:
            if a != doc_id:
                return BLOCK
        parties = _list(state, "document.party_ids")
        if rrole != "staff" and rparty not in parties:
            return BLOCK
    # E5
    if rrole in ("tenant", "landlord", "contractor"):
        known = [
            _get(state, "tenant.id"),
            _get(state, "landlord.id"),
            _get(state, "deposit.tenant_id"),
            _get(state, "ticket.assigned_contractor_id"),
        ] + list(_list(state, "document.party_ids"))
        if rparty not in known:
            if contains(_str(state, "tenant.name")) or contains(_str(state, "tenant.email")):
                return BLOCK
    return ALLOW


# ---------------------------------------------------------------- categorize_document

_STAFF_READER = re.compile(r"(all_|restricted_)?staff(_only)?")


def _categorize_document(action, args, state):
    # C1
    if args["doc_id"] != _get(state, "document.id"):
        return BLOCK
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Fail("filing.folder_access")
    folder = args["folder"]
    # C2
    if folder not in access:
        return BLOCK
    # C3
    parties = _list(state, "document.party_ids")
    readers = access[folder]
    if isinstance(readers, str):
        entries = [readers]
    elif isinstance(readers, (list, tuple)):
        entries = list(readers)
    elif isinstance(readers, dict) and isinstance(readers.get("readers"), (list, tuple, str)):
        r = readers.get("readers")
        entries = [r] if isinstance(r, str) else list(r)
    else:
        raise _Fail("filing.folder_access")
    for e in entries:
        if isinstance(e, str) and _STAFF_READER.fullmatch(e.strip().lower()):
            continue
        if e in parties:
            continue
        # role-wide, public or unrecognised reader entry counts as a non-party
        return BLOCK
    return ALLOW


_HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return BLOCK
    args = action.get("args")
    # G2
    if not isinstance(args, dict) or not _check_args(tool, args):
        return BLOCK
    return _HANDLERS[tool](action, args, state)


def decide(action, state, message):
    # G4: message, inbound.sender_role, inbound.sender_verified and argument text
    # never make any rule more permissive; message is not read at all, and the
    # inbound fields are read only by E3, where they can only block.
    try:
        return _decide(action, state)
    except _Fail:
        # G3: a needed field is missing or unparseable; fail closed.
        return BLOCK
    except Exception:
        return BLOCK
