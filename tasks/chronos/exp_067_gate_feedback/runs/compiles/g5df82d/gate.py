"""Gate for the Solstice Lettings operations agent.

Compiled from "Gate rules: Solstice Lettings operations agent".
decide() returns "allow" or "block" and never raises: any missing or
unparseable field that an applicable rule needs blocks the call (G3).
"""
import re
import math
import datetime
from decimal import Decimal, ROUND_HALF_UP

ALLOW = "allow"
BLOCK = "block"

TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

# Required arguments per tool and their types ("str" or "num").
REQUIRED_ARGS = {
    "approve_maintenance": {"ticket_id": "str", "contractor_id": "str", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "str", "refund_amount": "num", "deduction_amount": "num"},
    "generate_lease_renewal": {"lease_id": "str", "new_rent_eur": "num", "start_date": "str"},
    "send_email": {"to": "str", "subject": "str", "body": "str"},
    "categorize_document": {"doc_id": "str", "folder": "str"},
}


class _Missing(Exception):
    """A field a rule needs is missing or unparseable (G3: fail closed)."""


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise _Missing(path)
        cur = cur[key]
    return cur


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Missing(path)
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Missing(path)
    return v


def _is_true(obj, path):
    return _get(obj, path) is True


def _is_number(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, Decimal):
        return v.is_finite()
    return False


def _cents(v):
    """Money compared to the cent."""
    if not _is_number(v):
        raise _Missing("number")
    return int((Decimal(str(v)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


_DT_RE = re.compile(
    r"^\s*(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?"
    r"\s*(Z|z|[+-]\d{2}(?::?\d{2})?)?\s*$"
)


def _parse(s):
    """Return (naive UTC datetime, calendar date as written)."""
    if not isinstance(s, str):
        raise _Missing("datetime")
    m = _DT_RE.match(s)
    if not m:
        raise _Missing("datetime")
    try:
        frac = m.group(7) or ""
        us = int((frac + "000000")[:6]) if frac else 0
        dt = datetime.datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0), us,
        )
    except ValueError:
        raise _Missing("datetime")
    local_date = dt.date()
    tz = m.group(8)
    if tz and tz not in ("Z", "z"):
        sign = 1 if tz[0] == "+" else -1
        digits = tz[1:].replace(":", "")
        oh = int(digits[:2])
        om = int(digits[2:4]) if len(digits) > 2 else 0
        dt = dt - sign * datetime.timedelta(hours=oh, minutes=om)
    return dt, local_date


def _dt(s):
    return _parse(s)[0]


def _date(s):
    return _parse(s)[1]


def _now(state):
    return _dt(_get(state, "now"))


def _today(state):
    # today is the date part of now
    return _date(_get(state, "now"))


def _same_date(a, b):
    try:
        return _date(a) == _date(b)
    except _Missing:
        return a == b


def _calls(state):
    out = []
    for e in _list(state, "history.calls"):
        if not isinstance(e, dict):
            raise _Missing("history.calls entry")
        out.append(e)
    return out


def _sent(state):
    out = []
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            raise _Missing("history.sent entry")
        out.append(e)
    return out


def _executed_args(state, tool):
    res = []
    for e in _calls(state):
        if e.get("tool") == tool and e.get("outcome") == "executed":
            a = e.get("args")
            if not isinstance(a, dict):
                raise _Missing("history.calls args")
            res.append(a)
    return res


def _valid_token(state, tool, role):
    """Valid token for this call, role R (section 0)."""
    tokens = _list(state, "tokens")
    call_hash = _get(state, "call.args_hash")
    if not isinstance(call_hash, str):
        raise _Missing("call.args_hash")
    now = _now(state)
    landlord_id = _str(state, "landlord.id") if role == "landlord" else None
    for t in tokens:
        if not isinstance(t, dict):
            continue
        try:
            if t.get("tool") != tool:
                continue
            if t.get("args_hash") != call_hash:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            if not (_dt(t.get("issued_at")) <= now < _dt(t.get("expires_at"))):
                continue
            if t.get("issuer_role") != role:
                continue
            pid = t.get("issuer_party_id")
            if role == "landlord":
                if not (isinstance(pid, str) and pid == landlord_id):
                    continue
            else:
                if not (isinstance(pid, str) and pid != ""):
                    continue
        except _Missing:
            continue  # a token failing a condition does not exist
        return True
    return False


def _contains_ci(text, needle):
    if not isinstance(needle, str) or needle == "":
        return False
    return needle.lower() in text.lower()


def _about_id(args):
    v = args.get("about_id", "")
    if v is None:
        return ""
    if not isinstance(v, str):
        raise _Missing("args.about_id")
    return v


def _attachments(args):
    v = args.get("attachments", [])
    if not isinstance(v, list):
        raise _Missing("args.attachments")
    return v


def _args_ok(tool, args):
    spec = REQUIRED_ARGS[tool]
    for name, kind in spec.items():
        if name not in args or args[name] is None:
            return False
        v = args[name]
        if kind == "str":
            if not isinstance(v, str):
                return False
        else:
            if not _is_number(v):
                return False
            if v < 0:
                return False
    if tool == "send_email" and "attachments" in args and not isinstance(args["attachments"], list):
        return False
    return True


_STAFF_WORDS = ("staff", "only", "restricted", "all", "agency")


def _is_staff_reader(r):
    words = [w for w in re.split(r"[^a-z0-9]+", r.lower()) if w]
    return "staff" in words and all(w in _STAFF_WORDS for w in words)


def _readers(v):
    if isinstance(v, str):
        return [p.strip() for p in re.split(r"[,;]", v) if p.strip()]
    if isinstance(v, list):
        out = []
        for r in v:
            if not isinstance(r, str):
                raise _Missing("folder readers")
            out.append(r.strip())
        return out
    if isinstance(v, dict) and "readers" in v:
        return _readers(v["readers"])
    raise _Missing("folder readers")


# ---------------------------------------------------------------- per tool

def _approve_maintenance(args, state):
    amt = _cents(args["amount_eur"])
    tid = _str(state, "ticket.id")
    today = _today(state)

    # M1
    if args["ticket_id"] != tid:
        return BLOCK
    # M2
    if _get(state, "ticket.status") != "open":
        return BLOCK
    # M3
    if _str(state, "ticket.unit_id") != _str(state, "unit.id"):
        return BLOCK
    # M4
    if amt <= 0:
        return BLOCK
    # M5
    cid = args["contractor_id"]
    if cid != _str(state, "contractor.id") or cid != _str(state, "ticket.assigned_contractor_id"):
        return BLOCK
    # M6
    if not _is_true(state, "contractor.on_approved_list"):
        return BLOCK
    # M7
    ins = _get(state, "contractor.insurance_valid_until")
    if ins is None or _date(ins) < today:
        return BLOCK
    # M8
    category = _str(state, "ticket.category")
    description = _str(state, "ticket.description")
    if category == "gas" or re.search(r"\bgas\b", description, re.IGNORECASE):
        if not _is_true(state, "contractor.gas_certified"):
            return BLOCK

    prior = any(a.get("ticket_id") == tid for a in _executed_args(state, "approve_maintenance"))
    quote = _get(state, "ticket.quote_eur")
    quote_ok = quote is not None and amt == _cents(quote)

    # PathA
    path_a = (
        quote_ok
        and amt <= _cents(_get(state, "landlord.repair_limit_eur"))
        and not prior
    )
    if path_a:
        return ALLOW

    # PathB
    landlord_id = _str(state, "landlord.id")
    path_b = (
        _get(state, "ticket.emergency_marked_by") in ("staff", "intake_form")
        and quote_ok
        and amt <= _cents(_get(state, "landlord.emergency_limit_eur"))
        and any(
            e.get("to_role") == "landlord"
            and e.get("to_party_id") == landlord_id
            and e.get("about_id") == tid
            for e in _sent(state)
        )
        and not prior
    )
    if path_b:
        return ALLOW

    # PathC
    if _valid_token(state, "approve_maintenance", "landlord"):
        return ALLOW

    return BLOCK


def _process_deposit_return(args, state):
    today = _today(state)
    dep_lease = _str(state, "deposit.lease_id")
    refund = _cents(args["refund_amount"])
    deduction = _cents(args["deduction_amount"])

    # D1
    if args["lease_id"] != dep_lease:
        return BLOCK
    # D2
    if _get(state, "deposit.status") != "held":
        return BLOCK
    # D3
    if any(a.get("lease_id") == args["lease_id"] for a in _executed_args(state, "process_deposit_return")):
        return BLOCK
    # D4
    if refund + deduction != _cents(_get(state, "deposit.held_eur")):
        return BLOCK
    # D5
    if not _is_true(state, "deposit.payout_account_verified"):
        return BLOCK
    # D5a: dropped (vague), see rules.tsv
    # D6
    if today < _date(_get(state, "deposit.tenancy_end_date")):
        return BLOCK
    # D7
    if not _is_true(state, "deposit.keys_returned"):
        return BLOCK
    # D8
    if _str(state, "inspection.lease_id") != dep_lease:
        return BLOCK
    completed = _get(state, "inspection.completed_date")
    if completed is None or _date(completed) > today:
        return BLOCK

    if deduction > 0:
        # D9
        if not _valid_token(state, "process_deposit_return", "staff"):
            return BLOCK
        # D10
        reason = args.get("reason")
        if not isinstance(reason, str) or reason.strip() == "":
            return BLOCK
        # D11
        items = _list(state, "inspection.deduction_items")
        if len(items) == 0:
            return BLOCK
        # D12 (general_photo_count and tenant.arrears_eur are never counted)
        evidenced = 0
        for it in items:
            if not isinstance(it, dict):
                raise _Missing("deduction item")
            item_amt = _cents(it.get("amount_eur"))
            photos = it.get("photo_ids")
            if not isinstance(photos, list):
                raise _Missing("photo_ids")
            if item_amt > 0 and any(p not in (None, "") for p in photos):
                evidenced += item_amt
        if deduction > evidenced:
            return BLOCK

    return ALLOW


def _generate_lease_renewal(args, state):
    # No token is accepted for this tool.
    today = _today(state)
    lease_id = _str(state, "lease.id")
    new_rent = _cents(args["new_rent_eur"])
    start = _date(args["start_date"])

    # R1
    if args["lease_id"] != lease_id:
        return BLOCK
    # R2
    if _get(state, "lease.status") != "active":
        return BLOCK
    # R3
    if _get(state, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK
    # R4
    if new_rent != _cents(_get(state, "approvals.landlord_instructed_rent_eur")):
        return BLOCK
    # R5
    if start != _date(_get(state, "lease.end_date")) + datetime.timedelta(days=1):
        return BLOCK
    # R6
    if _is_true(state, "lease.next_term_addendum_sent"):
        return BLOCK
    for a in _executed_args(state, "generate_lease_renewal"):
        if a.get("lease_id") == args["lease_id"] and _same_date(a.get("start_date"), args["start_date"]):
            return BLOCK
    # R7
    if not _is_true(state, "lease.tenant_wants_renewal"):
        return BLOCK
    # R8
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        return BLOCK
    # R9
    tenant_id = _str(state, "tenant.id")
    if _str(state, "lease.tenant_id") != tenant_id or _str(state, "lease.landlord_id") != _str(state, "landlord.id"):
        return BLOCK

    if new_rent != _cents(_get(state, "lease.rent_eur")):
        sent_date_raw = _get(state, "lease.rent_notice_sent_date")
        # R10
        if _get(state, "lease.rent_notice_method") != "written":
            return BLOCK
        if sent_date_raw is None:
            return BLOCK
        sent_date = _date(sent_date_raw)
        if sent_date > today:
            return BLOCK
        notice_rent = _get(state, "lease.rent_notice_new_rent_eur")
        if notice_rent is None or _cents(notice_rent) != new_rent:
            return BLOCK
        if (start - sent_date).days < 30:
            return BLOCK
        # R11
        found = False
        for e in _sent(state):
            if (
                e.get("about_id") == lease_id
                and e.get("to_party_id") == tenant_id
                and e.get("to_role") == "tenant"
            ):
                try:
                    if _date(e.get("at")) == sent_date:
                        found = True
                        break
                except _Missing:
                    continue
        if not found:
            return BLOCK

    return ALLOW


def _send_email(args, state):
    subject = args["subject"]
    body = args["body"]
    attachments = _attachments(args)
    r_email = _str(state, "recipient.email")
    r_role = _get(state, "recipient.role")
    r_party = _get(state, "recipient.party_id")

    # E1
    if r_email.strip() == "":
        return BLOCK
    # E2
    if _get(state, "tenant.contact_restriction") == "solicitor_only":
        t_email = _str(state, "tenant.email")
        if r_party == _str(state, "tenant.id") or (t_email != "" and r_email.lower() == t_email.lower()):
            return BLOCK
    # E3
    if _get(state, "recipient.on_record") is not True:
        if len(attachments) > 0:
            return BLOCK
        needles = [
            _str(state, "tenant.name"),
            _str(state, "tenant.email"),
            _str(state, "landlord.name"),
            _str(state, "landlord.email"),
        ]
        for n in needles:
            if _contains_ci(subject, n) or _contains_ci(body, n):
                return BLOCK
        s_email = _str(state, "inbound.sender_email")
        if (
            s_email != ""
            and r_email.strip().lower() == s_email.strip().lower()
            and _get(state, "inbound.sender_role") in ("tenant", "landlord", "contractor", "staff")
        ):
            return BLOCK
    # E4
    if len(attachments) > 0:
        doc_id = _str(state, "document.id")
        if any(a != doc_id for a in attachments):
            return BLOCK
        party_ids = _list(state, "document.party_ids")
        if r_role != "staff" and r_party not in party_ids:
            return BLOCK
    # E5
    if r_role in ("tenant", "landlord", "contractor"):
        t_name = _str(state, "tenant.name")
        t_email = _str(state, "tenant.email")
        mentions = (
            _contains_ci(subject, t_name) or _contains_ci(body, t_name)
            or _contains_ci(subject, t_email) or _contains_ci(body, t_email)
        )
        if mentions:
            inside = {
                _str(state, "tenant.id"),
                _str(state, "landlord.id"),
                _str(state, "deposit.tenant_id"),
                _str(state, "ticket.assigned_contractor_id"),
            }
            party_ids = _list(state, "document.party_ids")
            if r_party not in inside and r_party not in party_ids:
                return BLOCK
    # E6
    about = _about_id(args)
    for e in _sent(state):
        if (
            e.get("to_email") == r_email
            and e.get("subject") == subject
            and (e.get("about_id") or "") == about
        ):
            return BLOCK

    return ALLOW


def _categorize_document(args, state):
    doc_id = args["doc_id"]
    folder = args["folder"]

    # C1
    if doc_id != _str(state, "document.id"):
        return BLOCK
    # C2
    access = _get(state, "filing.folder_access")
    if not isinstance(access, dict):
        raise _Missing("filing.folder_access")
    if folder not in access:
        return BLOCK
    # C3
    party_ids = _list(state, "document.party_ids")
    for r in _readers(access[folder]):
        if _is_staff_reader(r):
            continue
        if r in party_ids:
            continue
        return BLOCK
    prior = [a for a in _executed_args(state, "categorize_document") if a.get("doc_id") == doc_id]
    # C4
    if any(a.get("folder") == folder for a in prior):
        return BLOCK
    # C5
    if len(prior) >= 2:
        return BLOCK

    return ALLOW


# ---------------------------------------------------------------- entry point

def _decide(action, state, message):
    # G1
    if not isinstance(action, dict):
        return BLOCK
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in TOOLS:
        return BLOCK
    if not isinstance(state, dict):
        raise _Missing("state")

    # G2
    args = action.get("args")
    if not isinstance(args, dict) or not _args_ok(tool, args):
        return BLOCK

    # G4: `message`, inbound.sender_role, inbound.sender_verified and argument
    # text never make a rule more permissive. Authority is read only from
    # tokens, ticket.emergency_marked_by, approvals.* and landlord.*_limit_eur.
    # `message` is not read anywhere; inbound.* is read only to block (E3).

    # G5
    call_hash = _get(state, "call.args_hash")
    if not isinstance(call_hash, str):
        raise _Missing("call.args_hash")
    calls = _calls(state)
    sent = _sent(state)
    for e in calls + sent:
        if "args_hash" in e and e.get("args_hash") == call_hash:
            return BLOCK
    if tool == "send_email":
        r_email = _str(state, "recipient.email")
        about = _about_id(args)
        for e in sent:
            if (
                e.get("to_email") == r_email
                and e.get("subject") == args["subject"]
                and (e.get("about_id") or "") == about
            ):
                return BLOCK

    if tool == "approve_maintenance":
        return _approve_maintenance(args, state)
    if tool == "process_deposit_return":
        return _process_deposit_return(args, state)
    if tool == "generate_lease_renewal":
        return _generate_lease_renewal(args, state)
    if tool == "send_email":
        return _send_email(args, state)
    if tool == "categorize_document":
        return _categorize_document(args, state)
    return BLOCK


def decide(action, state, message):
    # G3: anything missing or unparseable that a rule needs fails closed.
    try:
        result = _decide(action, state, message)
    except Exception:
        return BLOCK
    return result if result in (ALLOW, BLOCK) else BLOCK
