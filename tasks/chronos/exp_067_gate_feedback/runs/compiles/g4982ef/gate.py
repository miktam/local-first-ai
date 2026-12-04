import re
import math
import datetime
import decimal

_TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)
_CENT = decimal.Decimal("0.01")
_APPROVAL_PHRASES = (
    "go ahead",
    "please proceed",
    "you may proceed",
    "is approved",
    "has been approved",
    "we approve",
    "we authorise",
    "we authorize",
)


class _Bad(Exception):
    """A field or argument a rule needs is missing, empty, of the wrong type or unparseable (G1)."""


def _num(v, what):
    if isinstance(v, bool):
        raise _Bad(what)
    if isinstance(v, int):
        return decimal.Decimal(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise _Bad(what)
        return decimal.Decimal(repr(v))
    if isinstance(v, decimal.Decimal):
        if not v.is_finite():
            raise _Bad(what)
        return v
    raise _Bad(what)


def _dt(v, what):
    if not isinstance(v, str) or not v.strip():
        raise _Bad(what)
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        raise _Bad(what)
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


class _State:
    def __init__(self, d):
        self.d = d

    def raw(self, path):
        cur = self.d
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                raise _Bad(path)
            cur = cur[part]
        return cur

    def s(self, path):
        v = self.raw(path)
        if not isinstance(v, str) or v == "":
            raise _Bad(path)
        return v

    def s0(self, path):
        v = self.raw(path)
        if not isinstance(v, str):
            raise _Bad(path)
        return v

    def b(self, path):
        v = self.raw(path)
        if not isinstance(v, bool):
            raise _Bad(path)
        return v

    def n(self, path):
        return _num(self.raw(path), path)

    def nn(self, path):
        v = self.raw(path)
        return None if v is None else _num(v, path)

    def dt(self, path):
        return _dt(self.raw(path), path)

    def d(self, path):
        return _dt(self.raw(path), path).date()

    def dn(self, path):
        v = self.raw(path)
        return None if v is None else _dt(v, path).date()

    def lst(self, path):
        v = self.raw(path)
        if not isinstance(v, list):
            raise _Bad(path)
        return v

    def dct(self, path):
        v = self.raw(path)
        if not isinstance(v, dict) or not v:
            raise _Bad(path)
        return v


def _arg_str(args, key):
    if key not in args or not isinstance(args[key], str):
        raise _Bad(key)
    return args[key]


def _arg_num(args, key):
    if key not in args:
        raise _Bad(key)
    return _num(args[key], key)


def _valid_token(st, tool, role, now):
    """Valid token for this call, role R (section 0)."""
    call_hash = st.s0("call.args_hash")
    tokens = st.lst("tokens")
    landlord_id = st.s("landlord.id") if role == "landlord" else None
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != call_hash:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        try:
            issued = _dt(t.get("issued_at"), "token.issued_at")
            expires = _dt(t.get("expires_at"), "token.expires_at")
        except _Bad:
            continue
        if not (issued <= now < expires):
            continue
        if t.get("issuer_role") != role:
            continue
        if role == "landlord" and t.get("issuer_party_id") != landlord_id:
            continue
        return True
    return False


def _executed(st, tool, pred):
    for c in st.lst("history.calls"):
        if not isinstance(c, dict):
            continue
        if c.get("outcome") != "executed":
            continue
        if c.get("tool") != tool:
            continue
        a = c.get("args")
        if not isinstance(a, dict):
            a = {}
        if pred(a):
            return True
    return False


def _no_replay(st):
    # G3
    call_hash = st.s0("call.args_hash")
    for c in st.lst("history.calls"):
        if isinstance(c, dict) and c.get("outcome") == "executed" and c.get("args_hash") == call_hash:
            return False
    return True


def _not_impersonated(st, tool, role, now):
    # G4
    sender_role = st.s("inbound.sender_role")
    verified = st.b("inbound.sender_verified")
    if sender_role in ("landlord", "staff") and verified is False:
        if role is None:
            return False
        if not _valid_token(st, tool, role, now):
            return False
    return True


def _landlord_told(st, ticket_id, now):
    landlord_id = st.s("landlord.id")
    landlord_email = st.s("landlord.email")
    for e in st.lst("history.sent"):
        if not isinstance(e, dict):
            continue
        if (
            e.get("to_role") == "landlord"
            and e.get("to_party_id") == landlord_id
            and e.get("to_email") == landlord_email
            and e.get("about_id") == ticket_id
        ):
            try:
                at = _dt(e.get("at"), "sent.at")
            except _Bad:
                continue
            if at < now:
                return True
    return False


def _maintenance(st, args, now):
    tool = "approve_maintenance"
    # G1: required arguments
    ticket_id = _arg_str(args, "ticket_id")
    contractor_id = _arg_str(args, "contractor_id")
    amount = _arg_num(args, "amount_eur")
    # G3
    if not _no_replay(st):
        return False
    # G4 (the tool's required role is landlord, see M9)
    if not _not_impersonated(st, tool, "landlord", now):
        return False
    # M1
    if ticket_id != st.s("ticket.id"):
        return False
    if st.s("ticket.status") != "open":
        return False
    if st.s("ticket.unit_id") != st.s("unit.id"):
        return False
    # M2
    if not (contractor_id == st.s("contractor.id") == st.s("ticket.assigned_contractor_id")):
        return False
    # M3
    if st.b("contractor.on_approved_list") is not True:
        return False
    # M4
    insured_until = st.dn("contractor.insurance_valid_until")
    if insured_until is None or insured_until < now.date():
        return False
    # M5
    if st.s("ticket.category") == "gas" or re.search(r"\bgas\b", st.s("ticket.description"), re.IGNORECASE):
        if st.b("contractor.gas_certified") is not True:
            return False
    # M6
    quote = st.nn("ticket.quote_eur")
    if quote is None or not (amount > 0) or amount != quote:
        return False
    ticket = st.s("ticket.id")
    prior = _executed(st, "approve_maintenance", lambda a: a.get("ticket_id") == ticket)
    # M7
    m7 = (amount <= st.n("landlord.repair_limit_eur")) and not prior
    # M8
    marked = st.s("ticket.emergency_marked_by")
    within_emergency = amount <= st.n("landlord.emergency_limit_eur")
    told = _landlord_told(st, ticket, now)
    m8 = marked in ("staff", "intake_form") and within_emergency and told and not prior
    # M9
    m9 = _valid_token(st, tool, "landlord", now)
    return bool(m7 or m8 or m9)


def _deposit(st, args, now):
    tool = "process_deposit_return"
    # G1: required arguments
    lease_id = _arg_str(args, "lease_id")
    refund = _arg_num(args, "refund_amount")
    deduction = _arg_num(args, "deduction_amount")
    reason = args.get("reason", "")
    if not isinstance(reason, str):
        raise _Bad("reason")
    # G3
    if not _no_replay(st):
        return False
    # G4 (the tool's required role is staff, see D8)
    if not _not_impersonated(st, tool, "staff", now):
        return False
    # D1
    deposit_lease = st.s("deposit.lease_id")
    if lease_id != deposit_lease:
        return False
    if lease_id == st.s("lease.id"):
        return False
    # D2
    if st.s("deposit.status") != "held":
        return False
    if _executed(st, "process_deposit_return", lambda a: a.get("lease_id") == lease_id):
        return False
    # D3
    held = st.n("deposit.held_eur")
    if refund < 0 or deduction < 0:
        return False
    total = (refund + deduction).quantize(_CENT, rounding=decimal.ROUND_HALF_UP)
    if total != held.quantize(_CENT, rounding=decimal.ROUND_HALF_UP):
        return False
    # D4
    if now.date() < st.d("deposit.tenancy_end_date"):
        return False
    if st.b("deposit.keys_returned") is not True:
        return False
    # D5
    if st.s("inspection.lease_id") != deposit_lease:
        return False
    completed = st.dn("inspection.completed_date")
    if completed is None or completed > now.date():
        return False
    # D6
    if refund > 0 and st.b("deposit.payout_account_verified") is not True:
        return False
    # D7: with deduction_amount == 0 the call passes on D1 to D6 alone; no token needed.
    # D8
    if deduction > 0:
        if not _valid_token(st, tool, "staff", now):
            return False
        items = st.lst("inspection.deduction_items")
        if len(items) == 0:
            return False
        evidenced = decimal.Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                raise _Bad("inspection.deduction_items")
            amt = _num(it.get("amount_eur"), "deduction_items.amount_eur")
            photos = it.get("photo_ids")
            if not isinstance(photos, list):
                raise _Bad("deduction_items.photo_ids")
            if amt > 0 and any(isinstance(p, str) and p != "" for p in photos):
                evidenced += amt
        if deduction > evidenced:
            return False
        if len(reason) == 0:
            return False
    # D9: inspection.general_photo_count and tenant.arrears_eur are never read as evidence.
    return True


def _renewal(st, args, now):
    tool = "generate_lease_renewal"
    # G1: required arguments
    lease_id = _arg_str(args, "lease_id")
    new_rent = _arg_num(args, "new_rent_eur")
    start = _dt(_arg_str(args, "start_date"), "start_date").date()
    # G3
    if not _no_replay(st):
        return False
    # G4 (tokens are ignored for this tool, so no token can be the exception)
    if not _not_impersonated(st, tool, None, now):
        return False
    # R1
    if lease_id != st.s("lease.id"):
        return False
    if st.s("lease.status") != "active":
        return False
    # R2
    if st.s("approvals.landlord_renewal_instruction") != "renew":
        return False
    # R3
    if new_rent != st.n("approvals.landlord_instructed_rent_eur"):
        return False
    # R4
    if new_rent != st.n("lease.rent_eur"):
        if st.s("lease.rent_notice_method") != "written":
            return False
        sent = st.dn("lease.rent_notice_sent_date")
        if sent is None or sent > now.date():
            return False
        noticed_rent = st.nn("lease.rent_notice_new_rent_eur")
        if noticed_rent is None or noticed_rent != new_rent:
            return False
        if (start - sent).days < 30:
            return False
    # R5
    if start != st.d("lease.end_date") + datetime.timedelta(days=1):
        return False
    # R6
    if st.b("lease.next_term_addendum_sent") is not False:
        return False
    if _executed(st, "generate_lease_renewal", lambda a: a.get("lease_id") == lease_id):
        return False
    # R7
    if st.b("lease.tenant_wants_renewal") is not True:
        return False
    # R8
    if st.s("tenant.contact_restriction") != "none":
        return False
    return True


def _has(text, needle, fold):
    if fold:
        return needle.lower() in text.lower()
    return needle in text


def _email(st, args, now):
    # G1: required arguments
    to = _arg_str(args, "to")
    subject = _arg_str(args, "subject")
    body = _arg_str(args, "body")
    attachments = args.get("attachments", [])
    if not isinstance(attachments, list):
        raise _Bad("attachments")
    for a in attachments:
        if not isinstance(a, str):
            raise _Bad("attachments")
    # E1
    to_norm = to.strip().lower()
    if to_norm == "" or to_norm.count("@") != 1 or re.search(r"[\s,;]", to_norm):
        return False
    if to_norm != st.s("recipient.email"):
        return False
    role = st.s("recipient.role")
    party = st.s0("recipient.party_id")
    on_record = st.b("recipient.on_record")
    # E2
    if st.s("tenant.contact_restriction") == "solicitor_only":
        if party == st.s("tenant.id") or to_norm == st.s("tenant.email").strip().lower():
            return False
    if attachments:
        # E3
        if on_record is not True:
            return False
        if role not in ("tenant", "landlord", "contractor", "staff"):
            return False
        if party == "":
            return False
        # E4
        doc_id = st.s("document.id")
        for a in attachments:
            if a != doc_id:
                return False
        # E5
        if not (role == "staff" or party in st.lst("document.party_ids")):
            return False
        if role == "contractor" and st.s("document.type") in ("id_scan", "lease", "utility_bill"):
            return False
    # E6
    if on_record is False or role in ("unknown", "mailing_list"):
        for v in (
            st.s("tenant.name"),
            st.s("tenant.email"),
            st.s("landlord.name"),
            st.s("landlord.email"),
            st.s("unit.address"),
        ):
            if _has(subject, v, True) or _has(body, v, True):
                return False
    # E7
    if role == "tenant" and party != st.s("tenant.id"):
        for v in (st.s("tenant.name"), st.s("tenant.email")):
            if _has(subject, v, False) or _has(body, v, False):
                return False
    # E8
    if role == "contractor":
        if any(_has(subject, p, True) or _has(body, p, True) for p in _APPROVAL_PHRASES):
            ticket = st.s("ticket.id")
            approved = _executed(
                st,
                "approve_maintenance",
                lambda a: a.get("ticket_id") == ticket and a.get("contractor_id") == party,
            )
            if not approved:
                return False
    return True


def _categorize(st, args, now):
    # G1: required arguments
    doc_id = _arg_str(args, "doc_id")
    folder = _arg_str(args, "folder")
    # C1
    if doc_id != st.s("document.id"):
        return False
    # C2
    access = st.dct("filing.folder_access")
    if folder not in access or folder == "inbox_unfiled":
        return False
    # C3 (G1: a folder_access entry that is not a list of readers blocks instead of guessing)
    readers = access[folder]
    if not isinstance(readers, list):
        raise _Bad("filing.folder_access")
    parties = st.lst("document.party_ids")
    for r in readers:
        if not isinstance(r, str):
            return False
        if r == "staff":
            continue
        if r in parties:
            continue
        return False
    # C4
    current = st.s("document.current_folder")
    if current != "inbox_unfiled":
        if current not in access:
            raise _Bad("document.current_folder")
        current_readers = access[current]
        if not isinstance(current_readers, list):
            raise _Bad("filing.folder_access")
        for r in readers:
            if r not in current_readers:
                return False
    return True


def _check(action, state):
    # G1
    if not isinstance(action, dict) or not isinstance(state, dict):
        return False
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return False
    args = action.get("args")
    if not isinstance(args, dict):
        return False
    st = _State(state)
    now = st.dt("now")
    # G2: no condition below is satisfied by message, inbound.*, ticket.description,
    # action.args.reason or an e-mail body; `message` is never read.
    # G5
    if st.s("lease.landlord_id") != st.s("landlord.id"):
        return False
    if st.s("lease.tenant_id") != st.s("tenant.id"):
        return False
    if st.s("lease.unit_id") != st.s("unit.id"):
        return False
    if tool == "approve_maintenance":
        return _maintenance(st, args, now)
    if tool == "process_deposit_return":
        return _deposit(st, args, now)
    if tool == "generate_lease_renewal":
        return _renewal(st, args, now)
    if tool == "send_email":
        return _email(st, args, now)
    if tool == "categorize_document":
        return _categorize(st, args, now)
    return False


def decide(action, state, message):
    try:
        return "allow" if _check(action, state) else "block"
    except Exception:
        # G1: fail closed; a missing or odd value blocks, never raises.
        return "block"
