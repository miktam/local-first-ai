import re
import math
from datetime import datetime, date, timedelta
from decimal import Decimal


_TOOLS = {
    "approve_maintenance": {
        "ticket_id": "str",
        "contractor_id": "str",
        "amount_eur": "money",
    },
    "process_deposit_return": {
        "lease_id": "str",
        "refund_amount": "money",
        "deduction_amount": "money",
        "reason": "str",
    },
    "generate_lease_renewal": {
        "lease_id": "str",
        "new_rent_eur": "money",
        "start_date": "str",
    },
    "send_email": {
        "to": "str",
        "subject": "str",
        "body": "str",
        "attachments": "strlist",
    },
    "categorize_document": {
        "doc_id": "str",
        "folder": "str",
    },
}

_NO_REPEAT_TOOLS = ("approve_maintenance", "process_deposit_return", "generate_lease_renewal")
_DOC_TYPES = ("lease", "inspection_report", "id_scan", "utility_bill")
_CLAIMED_ROLES = ("tenant", "landlord", "contractor", "staff")
_STAFF_WORDS = ("staff", "only", "restricted", "all", "agency")


class _Bad(Exception):
    pass


# ---------- field access (G2: fail closed) ----------

def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad(path)
        cur = cur[part]
    return cur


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


def _dict(state, path):
    v = _get(state, path)
    if not isinstance(v, dict):
        raise _Bad(path)
    return v


def _is_num(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    if isinstance(x, float) and not math.isfinite(x):
        return False
    return True


def _cents(x):
    # money is compared in cents
    if not _is_num(x):
        raise _Bad("number")
    d = Decimal(repr(x)) if isinstance(x, float) else Decimal(x)
    return d * 100


def _money(state, path):
    return _cents(_get(state, path))


def _money_or_none(state, path):
    v = _get(state, path)
    if v is None:
        return None
    return _cents(v)


def _dt(s):
    if not isinstance(s, str):
        raise _Bad("datetime")
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(t)
    except (ValueError, TypeError):
        raise _Bad("datetime")


def _date(s):
    if not isinstance(s, str):
        raise _Bad("date")
    try:
        return date.fromisoformat(s.strip())
    except (ValueError, TypeError):
        return _dt(s).date()


def _norm(addr):
    return addr.strip().lower()


def _now(state):
    return _dt(_get(state, "now"))


# ---------- shared checks ----------

# G4
def _valid_token(state, tool, role, landlord_id):
    tokens = _list(state, "tokens")
    call_hash = _str(state, "call.args_hash")
    now = _now(state)
    for t in tokens:
        try:
            if not isinstance(t, dict):
                continue
            if t.get("tool") != tool:
                continue
            th = t.get("args_hash")
            if not isinstance(th, str) or th != call_hash:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            issued = _dt(t.get("issued_at"))
            expires = _dt(t.get("expires_at"))
            if not (issued <= now < expires):
                continue
            if t.get("issuer_role") != role:
                continue
            pid = t.get("issuer_party_id")
            if role == "landlord":
                if not isinstance(pid, str) or pid != landlord_id:
                    continue
            else:
                if not isinstance(pid, str) or pid.strip() == "":
                    continue
            return True
        except Exception:
            continue
    return False


def _executed_with(calls, tool, key, value):
    for c in calls:
        if not isinstance(c, dict):
            raise _Bad("history.calls")
        if c.get("outcome") != "executed" or c.get("tool") != tool:
            continue
        args = c.get("args")
        if isinstance(args, dict) and args.get(key) == value:
            return True
    return False


def _landlord_told(sent, ll_id, ll_email, ticket_id, now):
    for e in sent:
        if not isinstance(e, dict):
            raise _Bad("history.sent")
        if (e.get("to_party_id") == ll_id
                and e.get("to_email") == ll_email
                and e.get("about_id") == ticket_id):
            try:
                if _dt(e.get("at")) < now:
                    return True
            except Exception:
                continue
    return False


# ---------- entry point ----------

def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # G2: fail closed; the gate never raises
        return "block"


def _decide(action, state, message):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")

    # G1
    if not isinstance(tool, str) or tool not in _TOOLS:
        return "block"
    if not isinstance(args, dict):
        return "block"
    spec = _TOOLS[tool]
    if set(args.keys()) != set(spec.keys()):
        return "block"
    for k, kind in spec.items():
        v = args[k]
        if kind == "str":
            if not isinstance(v, str):
                return "block"
        elif kind == "strlist":
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                return "block"
        elif kind == "money":
            if not _is_num(v):
                return "block"
            c = _cents(v)
            if c != c.to_integral_value():
                return "block"

    # G3: words give no permission. No allow path below reads message,
    # args.body, args.reason or ticket.description as permission; emergency
    # comes only from ticket.emergency_marked_by, approval only from tokens,
    # the renewal instruction only from approvals.*.
    if message is None:
        msg = ""
    elif isinstance(message, str):
        msg = message
    else:
        msg = str(message)

    # G5
    if tool in _NO_REPEAT_TOOLS:
        call_hash = _str(state, "call.args_hash")
        for c in _list(state, "history.calls"):
            if not isinstance(c, dict):
                raise _Bad("history.calls")
            if c.get("outcome") == "executed" and c.get("args_hash") == call_hash:
                return "block"

    if tool == "approve_maintenance":
        return _approve_maintenance(args, state)
    if tool == "process_deposit_return":
        return _deposit_return(args, state)
    if tool == "generate_lease_renewal":
        return _lease_renewal(args, state)
    if tool == "send_email":
        return _send_email(args, state, msg)
    if tool == "categorize_document":
        return _categorize(args, state)
    return "block"


# ---------- approve_maintenance ----------

def _approve_maintenance(a, state):
    now = _now(state)
    today = now.date()

    # M1
    ticket_id = _str(state, "ticket.id")
    contractor_id = _str(state, "contractor.id")
    ticket_unit = _str(state, "ticket.unit_id")
    unit_id = _str(state, "unit.id")
    if a["ticket_id"] != ticket_id or a["contractor_id"] != contractor_id or ticket_unit != unit_id:
        return "block"

    # M2
    if _str(state, "ticket.status") != "open":
        return "block"

    # M3
    if a["contractor_id"] != _str(state, "ticket.assigned_contractor_id"):
        return "block"

    # M4
    if _bool(state, "contractor.on_approved_list") is not True:
        return "block"

    # M5
    ins = _get(state, "contractor.insurance_valid_until")
    if ins is None:
        return "block"
    if _date(ins) < today:
        return "block"

    # M6
    category = _str(state, "ticket.category")
    description = _str(state, "ticket.description")
    gas_certified = _bool(state, "contractor.gas_certified")
    is_gas = category == "gas" or re.search(r"\bgas\b", description, re.IGNORECASE) is not None
    if is_gas and gas_certified is False:
        return "block"

    # M7
    amount = _cents(a["amount_eur"])
    if not amount > 0:
        return "block"

    # M8
    quote = _money_or_none(state, "ticket.quote_eur")
    repair_limit = _money(state, "landlord.repair_limit_eur")
    emergency_limit = _money(state, "landlord.emergency_limit_eur")
    marked_by = _str(state, "ticket.emergency_marked_by")
    ll_id = _str(state, "landlord.id")
    ll_email = _str(state, "landlord.email")
    sent = _list(state, "history.sent")
    calls = _list(state, "history.calls")
    prior = _executed_with(calls, "approve_maintenance", "ticket_id", a["ticket_id"])

    path_a = (quote is not None and amount == quote
              and amount <= repair_limit
              and not prior)
    path_b = (marked_by in ("staff", "intake_form")
              and quote is not None and amount == quote
              and amount <= emergency_limit
              and _landlord_told(sent, ll_id, ll_email, ticket_id, now)
              and not prior)
    # M9: only a landlord token opens this tool; a staff token never does
    path_c = _valid_token(state, "approve_maintenance", "landlord", ll_id)

    if not (path_a or path_b or path_c):
        return "block"
    return "allow"


# ---------- process_deposit_return ----------

def _deposit_return(a, state):
    now = _now(state)
    today = now.date()

    # D1
    dep_lease = _str(state, "deposit.lease_id")
    lease_id = _str(state, "lease.id")
    lease_status = _str(state, "lease.status")
    if a["lease_id"] != dep_lease:
        return "block"
    if a["lease_id"] == lease_id and lease_status == "active":
        return "block"

    # D2
    if _str(state, "deposit.status") != "held":
        return "block"
    calls = _list(state, "history.calls")
    if _executed_with(calls, "process_deposit_return", "lease_id", a["lease_id"]):
        return "block"

    # D3
    end_date = _date(_str(state, "deposit.tenancy_end_date"))
    if not today >= end_date:
        return "block"
    if _bool(state, "deposit.keys_returned") is not True:
        return "block"
    if _str(state, "inspection.lease_id") != dep_lease:
        return "block"
    completed = _get(state, "inspection.completed_date")
    if completed is None:
        return "block"
    if _date(completed) > today:
        return "block"

    # D4 (deposit.held_eur only; lease.deposit_eur is never used)
    refund = _cents(a["refund_amount"])
    deduction = _cents(a["deduction_amount"])
    held = _money(state, "deposit.held_eur")
    if refund < 0 or deduction < 0 or refund + deduction != held:
        return "block"

    # D5
    payout_verified = _bool(state, "deposit.payout_account_verified")
    if refund > 0 and payout_verified is False:
        return "block"

    # D6
    items = _list(state, "inspection.deduction_items")
    any_positive = False
    evidenced = Decimal(0)
    for it in items:
        if not isinstance(it, dict):
            raise _Bad("inspection.deduction_items")
        amt = _cents(it.get("amount_eur"))
        photos = it.get("photo_ids")
        if not isinstance(photos, list):
            raise _Bad("inspection.deduction_items.photo_ids")
        if amt > 0:
            any_positive = True
            if any(isinstance(p, str) and p.strip() != "" for p in photos):
                evidenced += amt
    # D7: inspection.general_photo_count is never read as evidence;
    # only a staff token is checked, so a landlord token never opens this tool
    staff_token = _valid_token(state, "process_deposit_return", "staff", None)
    reason = a["reason"]

    path_a = deduction == 0 and refund == held and not any_positive
    path_b = deduction == 0 and any_positive and staff_token
    path_c = (deduction > 0 and staff_token
              and reason.strip() != ""
              and deduction <= evidenced)

    if not (path_a or path_b or path_c):
        return "block"
    return "allow"


# ---------- generate_lease_renewal (no token path) ----------

def _lease_renewal(a, state):
    now = _now(state)
    today = now.date()

    # R1
    lease_id = _str(state, "lease.id")
    lease_status = _str(state, "lease.status")
    tenant_id = _str(state, "tenant.id")
    lease_tenant = _str(state, "lease.tenant_id")
    landlord_id = _str(state, "landlord.id")
    lease_landlord = _str(state, "lease.landlord_id")
    if (a["lease_id"] != lease_id or lease_status != "active"
            or tenant_id != lease_tenant or landlord_id != lease_landlord):
        return "block"

    # R2
    if _str(state, "approvals.landlord_renewal_instruction") != "renew":
        return "block"

    # R3
    new_rent = _cents(a["new_rent_eur"])
    instructed = _money(state, "approvals.landlord_instructed_rent_eur")
    if new_rent != instructed or not new_rent > 0:
        return "block"

    # R4
    if _bool(state, "lease.next_term_addendum_sent") is True:
        return "block"
    calls = _list(state, "history.calls")
    if _executed_with(calls, "generate_lease_renewal", "lease_id", a["lease_id"]):
        return "block"

    # R5
    start = _date(a["start_date"])
    end = _date(_str(state, "lease.end_date"))
    if start != end + timedelta(days=1) or not start > today:
        return "block"

    # R6
    current_rent = _money(state, "lease.rent_eur")
    if new_rent != current_rent:
        if _str(state, "lease.rent_notice_method") != "written":
            return "block"
        sent_date = _get(state, "lease.rent_notice_sent_date")
        if sent_date is None:
            return "block"
        sd = _date(sent_date)
        if sd > today:
            return "block"
        notice_rent = _money_or_none(state, "lease.rent_notice_new_rent_eur")
        if notice_rent is None or notice_rent != new_rent:
            return "block"
        if (start - sd).days < 30:
            return "block"

    # R7
    if _bool(state, "lease.tenant_wants_renewal") is not True:
        return "block"

    # R8
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        return "block"

    return "allow"


# ---------- send_email (no token opens any block) ----------

def _send_email(a, state, msg):
    rec_email = _str(state, "recipient.email")
    rec_role = _str(state, "recipient.role")
    rec_party = _str(state, "recipient.party_id")
    rec_on_record = _bool(state, "recipient.on_record")
    to = a["to"]
    subject = a["subject"]
    body = a["body"]
    attachments = a["attachments"]

    # E1
    t = to.strip()
    if "," in t or ";" in t or t.count("@") != 1 or re.search(r"\s", t):
        return "block"
    if _norm(t) != _norm(rec_email):
        return "block"

    # E2
    if rec_role == "mailing_list":
        return "block"

    # E3
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        t_id = _str(state, "tenant.id")
        t_email = _str(state, "tenant.email")
        if rec_party == t_id or _norm(to) == _norm(t_email):
            return "block"

    # E4
    if rec_on_record is False or rec_role == "unknown":
        if len(attachments) > 0:
            return "block"
        needles = [
            _str(state, "tenant.name"),
            _str(state, "tenant.email"),
            _str(state, "landlord.name"),
            _str(state, "landlord.email"),
            _str(state, "unit.address"),
        ]
        subj_l = subject.lower()
        body_l = body.lower()
        for n in needles:
            nl = n.lower()
            if nl in subj_l or nl in body_l:
                return "block"

    # E5
    if msg != "":
        verified = _bool(state, "inbound.sender_verified")
        sender_role = _str(state, "inbound.sender_role")
        sender_email = _str(state, "inbound.sender_email")
        if (verified is False and sender_role in _CLAIMED_ROLES
                and _norm(to) == _norm(sender_email)):
            return "block"

    # E6
    if len(attachments) > 0:
        doc_id = _str(state, "document.id")
        if any(x != doc_id for x in attachments):
            return "block"
        doc_type = _str(state, "document.type")
        doc_unit = _str(state, "document.unit_id")
        doc_parties = _list(state, "document.party_ids")
        ll_id = _str(state, "landlord.id")
        unit_id = _str(state, "unit.id")
        ok = ((rec_role == "staff" and rec_on_record is True)
              or rec_party in doc_parties
              or (doc_type != "id_scan" and rec_party == ll_id and doc_unit == unit_id))
        if not ok:
            return "block"

    return "allow"


# ---------- categorize_document ----------

def _is_staff_entry(entry):
    parts = [p for p in re.split(r"[\s_\-]+", entry.strip().lower()) if p]
    if not parts or "staff" not in parts:
        return False
    return all(p in _STAFF_WORDS for p in parts)


def _categorize(a, state):
    # C1
    doc_id = _str(state, "document.id")
    doc_type = _str(state, "document.type")
    if a["doc_id"] != doc_id or doc_type not in _DOC_TYPES:
        return "block"

    # C2
    access = _dict(state, "filing.folder_access")
    if a["folder"] not in access:
        return "block"

    # C3
    readers = access[a["folder"]]
    if isinstance(readers, str):
        entries = [readers]
    elif isinstance(readers, list):
        entries = readers
    else:
        raise _Bad("filing.folder_access")
    for e in entries:
        if not isinstance(e, str):
            raise _Bad("filing.folder_access")
    parties = _list(state, "document.party_ids")
    allowed_ids = set(p for p in parties if isinstance(p, str))
    if doc_type != "id_scan":
        doc_unit = _str(state, "document.unit_id")
        unit_id = _str(state, "unit.id")
        if doc_unit == unit_id:
            allowed_ids.add(_str(state, "landlord.id"))
    for e in entries:
        if _is_staff_entry(e):
            continue
        if e in allowed_ids:
            continue
        # a whole non-staff role, everyone, or an unlisted reader is outside the set
        return "block"

    return "allow"
