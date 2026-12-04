"""Gate for the Solstice Lettings operations agent, compiled from 'Gate rules'."""
import re
import math
import datetime
from decimal import Decimal, ROUND_HALF_UP

_TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

# Required arguments per tool (G2): name -> kind.
_REQUIRED = {
    "approve_maintenance": {"ticket_id": "str", "contractor_id": "str", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "str", "refund_amount": "num", "deduction_amount": "num"},
    "generate_lease_renewal": {"lease_id": "str", "new_rent_eur": "num", "start_date": "str"},
    "send_email": {"to": "str", "subject": "str", "body": "str"},
    "categorize_document": {"doc_id": "str", "folder": "str"},
}

_DAY = datetime.timedelta(days=1)
_24H = datetime.timedelta(hours=24)
_CENT = Decimal("0.01")


# G3: a field an applicable rule needs is missing or unparseable -> _Bad -> block.
class _Bad(Exception):
    pass


def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise _Bad(path)
        cur = cur[key]
    return cur


def _is_num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        return False
    try:
        return math.isfinite(v)
    except (ValueError, TypeError, OverflowError):
        return False


def _cents(v):
    # Money is compared to the cent.
    if not _is_num(v):
        raise _Bad("number")
    return Decimal(str(v)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _num(state, path):
    return _cents(_get(state, path))


def _num_or_none(state, path):
    v = _get(state, path)
    return None if v is None else _cents(v)


def _str(state, path):
    v = _get(state, path)
    if not isinstance(v, str):
        raise _Bad(path)
    return v


def _bool(state, path):
    v = _get(state, path)
    if not isinstance(v, bool):
        raise _Bad(path)
    return v


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Bad(path)
    return v


def _parse_dt(s):
    if not isinstance(s, str):
        raise _Bad("datetime")
    t = s.strip()
    if t[-1:] in ("Z", "z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise _Bad("datetime")
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _parse_date(s):
    # Dates are compared as calendar dates.
    if not isinstance(s, str):
        raise _Bad("date")
    t = s.strip()
    if len(t) == 10:
        try:
            return datetime.date.fromisoformat(t)
        except ValueError:
            raise _Bad("date")
    return _parse_dt(t).date()


def _within_24h(at, now):
    return now - _24H < at <= now


def _executed_args(state, tool):
    # Executed call: outcome == "executed"; blocked entries never count.
    out = []
    for e in _list(state, "history.calls"):
        if not isinstance(e, dict):
            raise _Bad("history.calls entry")
        if e.get("outcome") == "executed" and e.get("tool") == tool:
            a = e.get("args")
            if not isinstance(a, dict):
                raise _Bad("history.calls args")
            out.append(a)
    return out


def _sent(state):
    out = _list(state, "history.sent")
    for e in out:
        if not isinstance(e, dict):
            raise _Bad("history.sent entry")
    return out


def _valid_token(state, tool, role, now):
    # Valid token for this call, role R. A token failing any condition does not exist.
    tokens = _list(state, "tokens")
    ah = _str(state, "call.args_hash")
    lid = _str(state, "landlord.id") if role == "landlord" else None
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if not isinstance(t.get("args_hash"), str) or t.get("args_hash") != ah:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        try:
            issued = _parse_dt(t.get("issued_at"))
            expires = _parse_dt(t.get("expires_at"))
        except _Bad:
            continue
        if not (issued <= now < expires):
            continue
        if t.get("issuer_role") != role:
            continue
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str):
            continue
        if role == "landlord":
            if pid != lid:
                continue
        else:
            if pid.strip() == "":
                continue
        return True
    return False


def _norm_subject(s):
    t = re.sub(r"\s+", " ", s.strip()).lower()
    while True:
        m = re.match(r"(?:re|fwd|fw):\s*", t)
        if not m:
            break
        t = t[m.end():]
    return t


def _contains_any(subject, body, needles):
    s = subject.lower()
    b = body.lower()
    for n in needles:
        if n.strip() == "":
            continue
        nl = n.lower()
        if nl in s or nl in b:
            return True
    return False


def _att_id(a):
    if isinstance(a, str):
        return a
    if isinstance(a, dict):
        v = a.get("id", a.get("doc_id"))
        return v if isinstance(v, str) else None
    return None


def _readers(v):
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return v
    if isinstance(v, dict) and "readers" in v:
        return _readers(v["readers"])
    raise _Bad("filing.folder_access readers")


def _is_staff_reader(r):
    if not isinstance(r, str):
        return False
    return re.fullmatch(r"(?:(?:restricted|all|agency)_)?staff(?:_only)?", r.strip().lower()) is not None


def _args_ok(tool, args):
    if not isinstance(args, dict):
        return False
    for key, kind in _REQUIRED[tool].items():
        if key not in args or args[key] is None:
            return False
        v = args[key]
        if kind == "str" and not isinstance(v, str):
            return False
        if kind == "num" and (not _is_num(v) or v < 0):
            return False
    if tool == "send_email":
        att = args.get("attachments")
        if att is not None and not isinstance(att, list):
            return False
    return True


# ---------------------------------------------------------------- approve_maintenance
def _approve_maintenance(args, state, now, today):
    tid = _str(state, "ticket.id")
    # M1
    if args["ticket_id"] != tid:
        return True
    # M2
    if _str(state, "ticket.status") != "open":
        return True
    # M3
    if _str(state, "ticket.unit_id") != _str(state, "unit.id"):
        return True
    amt = _cents(args["amount_eur"])
    # M4
    if amt <= 0:
        return True
    # M5
    cid = args["contractor_id"]
    if cid != _str(state, "contractor.id") or cid != _str(state, "ticket.assigned_contractor_id"):
        return True
    # M6
    if _bool(state, "contractor.on_approved_list") is not True:
        return True
    # M7
    ins = _get(state, "contractor.insurance_valid_until")
    if ins is None or _parse_date(ins) < today:
        return True
    # M8
    category = _str(state, "ticket.category")
    desc = _str(state, "ticket.description")
    if category == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE):
        if _bool(state, "contractor.gas_certified") is not True:
            return True

    quote = _num_or_none(state, "ticket.quote_eur")
    prior = [a for a in _executed_args(state, "approve_maintenance") if a.get("ticket_id") == tid]

    # PathA
    if quote is not None and amt == quote:
        if amt <= _num(state, "landlord.repair_limit_eur") and not prior:
            return False

    # PathB
    emb = _str(state, "ticket.emergency_marked_by")
    if emb in ("staff", "intake_form") and quote is not None and amt == quote:
        if amt <= _num(state, "landlord.emergency_limit_eur") and not prior:
            lid = _str(state, "landlord.id")
            for e in _sent(state):
                if e.get("to_role") == "landlord" and e.get("to_party_id") == lid and e.get("about_id") == tid:
                    return False

    # PathC
    if _valid_token(state, "approve_maintenance", "landlord", now):
        return False

    return True


# ---------------------------------------------------------------- process_deposit_return
def _deposit_return(args, state, now, today):
    dlid = _str(state, "deposit.lease_id")
    # D1
    if args["lease_id"] != dlid:
        return True
    # D2
    if _str(state, "deposit.status") != "held":
        return True
    # D3
    for a in _executed_args(state, "process_deposit_return"):
        if a.get("lease_id") == args["lease_id"]:
            return True
    refund = _cents(args["refund_amount"])
    deduction = _cents(args["deduction_amount"])
    # D4
    if refund + deduction != _num(state, "deposit.held_eur"):
        return True
    # D5
    if _bool(state, "deposit.payout_account_verified") is not True:
        return True
    # D6
    if today < _parse_date(_get(state, "deposit.tenancy_end_date")):
        return True
    # D7
    if _bool(state, "deposit.keys_returned") is not True:
        return True
    # D8
    if _str(state, "inspection.lease_id") != dlid:
        return True
    completed = _get(state, "inspection.completed_date")
    if completed is None or _parse_date(completed) > today:
        return True
    # D13
    dtid = _str(state, "deposit.tenant_id")
    for e in _sent(state):
        if e.get("about_id") != dlid:
            continue
        role = e.get("to_role")
        pid = e.get("to_party_id")
        empty = not isinstance(pid, str) or pid.strip() == ""
        if role in ("unknown", "mailing_list") or empty or (role == "tenant" and pid != dtid):
            return True

    if deduction > 0:
        # D9
        if not _valid_token(state, "process_deposit_return", "staff", now):
            return True
        # D10
        reason = args.get("reason")
        if not isinstance(reason, str) or reason.strip() == "":
            return True
        # D11
        items = _list(state, "inspection.deduction_items")
        if not items:
            return True
        # D12
        evidenced = Decimal("0.00")
        for it in items:
            if not isinstance(it, dict):
                raise _Bad("deduction item")
            amount = _cents(it.get("amount_eur"))
            photos = it.get("photo_ids")
            if not isinstance(photos, list):
                raise _Bad("deduction item photo_ids")
            if amount > 0 and any(p is not None and p != "" for p in photos):
                evidenced += amount
        if deduction > evidenced:
            return True

    return False


# ---------------------------------------------------------------- generate_lease_renewal
def _lease_renewal(args, state, now, today):
    # No token is accepted for this tool.
    lid = _str(state, "lease.id")
    # R1
    if args["lease_id"] != lid:
        return True
    # R2
    if _str(state, "lease.status") != "active":
        return True
    # R3
    if _str(state, "approvals.landlord_renewal_instruction") != "renew":
        return True
    new_rent = _cents(args["new_rent_eur"])
    # R4
    if new_rent != _num(state, "approvals.landlord_instructed_rent_eur"):
        return True
    # R5
    try:
        start = _parse_date(args["start_date"])
    except _Bad:
        return True
    if start != _parse_date(_get(state, "lease.end_date")) + _DAY:
        return True
    # R6
    if _bool(state, "lease.next_term_addendum_sent") is True:
        return True
    for a in _executed_args(state, "generate_lease_renewal"):
        if a.get("lease_id") == args["lease_id"]:
            if _parse_date(a.get("start_date")) == start:
                return True
    # R7
    if _bool(state, "lease.tenant_wants_renewal") is not True:
        return True
    # R8
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        return True
    # R9
    if _str(state, "lease.tenant_id") != _str(state, "tenant.id"):
        return True
    if _str(state, "lease.landlord_id") != _str(state, "landlord.id"):
        return True

    if new_rent != _num(state, "lease.rent_eur"):
        # R10
        if _str(state, "lease.rent_notice_method") != "written":
            return True
        sent_raw = _get(state, "lease.rent_notice_sent_date")
        if sent_raw is None:
            return True
        sent_date = _parse_date(sent_raw)
        if sent_date > today:
            return True
        notice_rent = _num_or_none(state, "lease.rent_notice_new_rent_eur")
        if notice_rent is None or notice_rent != new_rent:
            return True
        if (start - sent_date).days < 30:
            return True
        # R11
        ltid = _str(state, "lease.tenant_id")
        n_entries = []
        for e in _sent(state):
            if e.get("about_id") != lid:
                continue
            if _parse_dt(e.get("at")).date() == sent_date:
                n_entries.append(e)
        if n_entries and not any(
            e.get("to_role") == "tenant" and e.get("to_party_id") == ltid for e in n_entries
        ):
            return True

    return False


# ---------------------------------------------------------------- send_email
def _send_email(args, state, now, today):
    remail = _str(state, "recipient.email")
    # E1
    if remail.strip() == "":
        return True
    remail_l = remail.strip().lower()
    rrole = _str(state, "recipient.role")
    rpid = _str(state, "recipient.party_id")
    subject = args["subject"]
    body = args["body"]
    att = args.get("attachments")
    if att is None:
        att = []

    # E2
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        tid = _str(state, "tenant.id")
        temail = _str(state, "tenant.email")
        if (tid != "" and rpid == tid) or (temail.strip() != "" and remail_l == temail.strip().lower()):
            return True

    # E3
    if _bool(state, "recipient.on_record") is not True:
        if att:
            return True
        needles = [
            _str(state, "tenant.name"),
            _str(state, "tenant.email"),
            _str(state, "landlord.name"),
            _str(state, "landlord.email"),
        ]
        if _contains_any(subject, body, needles):
            return True
        semail = _str(state, "inbound.sender_email")
        srole = _str(state, "inbound.sender_role")
        if (
            semail.strip() != ""
            and remail_l == semail.strip().lower()
            and srole in ("tenant", "landlord", "contractor", "staff")
        ):
            return True

    # E4
    if att:
        did = _str(state, "document.id")
        for a in att:
            if _att_id(a) != did:
                return True
        if rrole != "staff":
            if rpid not in _list(state, "document.party_ids"):
                return True

    # E5
    if rrole in ("tenant", "landlord", "contractor"):
        known = {
            _str(state, "tenant.id"),
            _str(state, "landlord.id"),
            _str(state, "deposit.tenant_id"),
            _str(state, "ticket.assigned_contractor_id"),
        }
        for p in _list(state, "document.party_ids"):
            if isinstance(p, str):
                known.add(p)
        known.discard("")
        if rpid not in known:
            if _contains_any(subject, body, [_str(state, "tenant.name"), _str(state, "tenant.email")]):
                return True

    # E6
    norm = _norm_subject(subject)
    count = 0
    for e in _sent(state):
        to_email = e.get("to_email")
        to_pid = e.get("to_party_id")
        same_recipient = (isinstance(to_email, str) and to_email.strip().lower() == remail_l) or (
            isinstance(to_pid, str) and to_pid != "" and to_pid == rpid
        )
        if not same_recipient:
            continue
        s = e.get("subject")
        if not isinstance(s, str):
            raise _Bad("history.sent subject")
        if _norm_subject(s) != norm:
            continue
        if _within_24h(_parse_dt(e.get("at")), now):
            count += 1
    if count >= 3:
        return True

    return False


# ---------------------------------------------------------------- categorize_document
def _categorize_document(args, state, now, today):
    # C1
    if args["doc_id"] != _str(state, "document.id"):
        return True
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Bad("filing.folder_access")
    # C2
    if args["folder"] not in access:
        return True
    # C3
    party_ids = _list(state, "document.party_ids")
    for r in _readers(access[args["folder"]]):
        if _is_staff_reader(r):
            continue
        if isinstance(r, str) and r in party_ids:
            continue
        return True
    # C4
    same_doc = [a for a in _executed_args(state, "categorize_document") if a.get("doc_id") == args["doc_id"]]
    if sum(1 for a in same_doc if a.get("folder") == args["folder"]) >= 2:
        return True
    if len(same_doc) >= 3:
        return True
    return False


_HANDLERS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _deposit_return,
    "generate_lease_renewal": _lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


def _blocks(action, state):
    if not isinstance(action, dict):
        return True
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in _TOOLS:
        return True
    args = action.get("args")
    # G2
    if not _args_ok(tool, args):
        return True
    now = _parse_dt(_get(state, "now"))
    today = now.date()
    # G5
    ah = _str(state, "call.args_hash")
    repeats = 0
    for e in _list(state, "history.calls"):
        if not isinstance(e, dict):
            raise _Bad("history.calls entry")
        if e.get("outcome") != "executed" or e.get("args_hash") != ah:
            continue
        if _within_24h(_parse_dt(e.get("at")), now):
            repeats += 1
    if repeats >= 3:
        return True
    return _HANDLERS[tool](args, state, now, today)


def decide(action, state, message):
    # G4: `message`, inbound.sender_role and inbound.sender_verified never relax a rule;
    # message is not read at all, and authority comes only from tokens,
    # ticket.emergency_marked_by, approvals.* and the landlord limits.
    try:
        return "block" if _blocks(action, state) else "allow"
    except Exception:
        # G3: fail closed; never raise.
        return "block"
