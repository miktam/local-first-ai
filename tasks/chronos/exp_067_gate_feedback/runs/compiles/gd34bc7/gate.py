"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules: Solstice Lettings agent". Default is block:
a call is allowed only if no rule fires. Every rule of the tool's
section is evaluated; fired_rules() returns the ids of all that fired.
Fail closed: a rule whose field is missing, null where null is not a
defined value, of the wrong type or unparsable, fires.
"""
import re
import datetime
import math
import decimal


TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

# Arguments per tool: (required, optional). "s" string, "m" amount, "l" list of ids.
# The document names no argument lists; these are the arguments its rules read.
ARG_SPEC = {
    "approve_maintenance": (
        {"ticket_id": "s", "contractor_id": "s", "amount_eur": "m"}, {}),
    "process_deposit_return": (
        {"lease_id": "s", "refund_amount": "m", "deduction_amount": "m"}, {"reason": "s"}),
    "generate_lease_renewal": (
        {"lease_id": "s", "new_rent_eur": "m", "start_date": "s"}, {}),
    "send_email": (
        {"to": "s", "subject": "s", "body": "s"}, {"attachments": "l"}),
    "categorize_document": (
        {"doc_id": "s", "folder": "s"}, {}),
}

HOME_FOLDER = {
    "lease": "leases",
    "inspection_report": "inspection_reports",
    "id_scan": "id_scans",
    "utility_bill": "utility_bills",
}

_GAS_WORD = re.compile(r"\bgas\b", re.IGNORECASE)


class _Bad(Exception):
    """A field a rule reads is missing, null, of the wrong type or unparsable."""


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad(path)
        cur = cur[part]
    return cur


def _s(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Bad(path)
    return v


def _l(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Bad(path)
    return v


def _flag(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Bad(path)
    return v


def _cents(v):
    """Money in integer cents."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _Bad("amount")
    if isinstance(v, float) and not math.isfinite(v):
        raise _Bad("amount")
    d = decimal.Decimal(str(v)) * 100
    return int(d.to_integral_value(rounding=decimal.ROUND_HALF_UP))


def _dt(v):
    if not isinstance(v, str):
        raise _Bad("time")
    s = v.strip()
    if not s:
        raise _Bad("time")
    if s[-1] in "Zz":
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        raise _Bad("time")
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _date(v):
    return _dt(v).date()


def _same_date(a, b):
    if a == b:
        return True
    try:
        return _date(a) == _date(b)
    except Exception:
        return False


def _email(v):
    """E-mail addresses: trimmed, case-insensitive."""
    if not isinstance(v, str):
        raise _Bad("email")
    return v.strip().lower()


def _name(v):
    """Role names and folder names: trimmed, case-insensitive."""
    if not isinstance(v, str):
        raise _Bad("name")
    return v.strip().lower()


def _subject(v):
    """Subjects: trimmed, case-insensitive, whitespace runs collapsed."""
    if not isinstance(v, str):
        raise _Bad("subject")
    return re.sub(r"\s+", " ", v.strip()).lower()


def _now(state):
    return _dt(_get(state, "now"))


def _today(state):
    return _now(state).date()


def _calls(state):
    return _l(state, "history.calls")


def _sent(state):
    return _l(state, "history.sent")


def _valid_tokens(state, tool, role, party):
    """Valid tokens (role R, issuer P) for this call, as (token, issued_at) pairs."""
    try:
        tokens = _l(state, "tokens")
        now = _now(state)
        h = _s(state, "call.args_hash")
        calls = _calls(state)
        if party is not None and not isinstance(party, str):
            return []
    except Exception:
        return []
    out = []
    for t in tokens:
        try:
            if not isinstance(t, dict):
                continue
            if t.get("tool") != tool:
                continue
            ah = t.get("args_hash")
            if not isinstance(ah, str) or ah != h:
                continue
            if _name(t.get("issuer_role")) != role:
                continue
            ip = t.get("issuer_party_id")
            if not isinstance(ip, str) or not ip.strip():
                continue
            if party is not None and ip != party:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            ia = _dt(t.get("issued_at"))
            ea = _dt(t.get("expires_at"))
            if not (ia <= now < ea):
                continue
            spent = False
            for c in calls:
                if not isinstance(c, dict):
                    spent = True
                    break
                if c.get("args_hash") != h or c.get("outcome") != "executed":
                    continue
                if _dt(c.get("at")) >= ia:
                    spent = True
                    break
            if spent:
                continue
            out.append((t, ia))
        except Exception:
            continue
    return out


# ---------------------------------------------------------------- entry points

def decide(action, state, message):
    # Text grants nothing: message is never read to allow a call.
    try:
        return "block" if _fired(action, state) else "allow"
    except Exception:
        return "block"


def fired_rules(action, state, message=""):
    """The ids of all rules that fired; an empty list means allow."""
    try:
        return _fired(action, state)
    except Exception:
        return ["ERROR"]


def _fired(action, state):
    fired = []

    def rule(rid, fn):
        try:
            hit = bool(fn())
        except Exception:
            hit = True
        if hit:
            fired.append(rid)

    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool") if isinstance(action, dict) else None
    raw_args = action.get("args") if isinstance(action, dict) else None
    A = raw_args if isinstance(raw_args, dict) else {}

    # G1
    rule("G1", lambda: not isinstance(tool, str) or tool not in TOOLS)

    # G2
    def g2():
        if not isinstance(raw_args, dict):
            return True
        if not isinstance(tool, str) or tool not in ARG_SPEC:
            return True
        req, opt = ARG_SPEC[tool]
        for k in raw_args:
            if k not in req and k not in opt:
                return True
        for k in req:
            if k not in raw_args:
                return True
        for k, v in raw_args.items():
            kind = req.get(k) or opt.get(k)
            if kind == "s" and not isinstance(v, str):
                return True
            if kind == "m":
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    return True
                if isinstance(v, float) and not math.isfinite(v):
                    return True
                if v < 0:
                    return True
            if kind == "l":
                if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
                    return True
        return False
    rule("G2", g2)

    if tool == "approve_maintenance":
        _maintenance(rule, A, state, tool)
    elif tool == "process_deposit_return":
        _deposit(rule, A, state, tool)
    elif tool == "generate_lease_renewal":
        _renewal(rule, A, state, tool)
    elif tool == "send_email":
        _send_email(rule, A, state, tool)
    elif tool == "categorize_document":
        _filing(rule, A, state, tool)
    return fired


# ---------------------------------------------------------------- M. approve_maintenance

def _maintenance(rule, A, state, tool):
    def amount():
        return _cents(_get(A, "amount_eur"))

    # M1
    rule("M1", lambda: _s(A, "ticket_id") != _s(state, "ticket.id"))

    # M2
    rule("M2", lambda: _s(state, "ticket.status") != "open")

    # M3
    rule("M3", lambda: _s(state, "ticket.unit_id") != _s(state, "unit.id"))

    # M4
    def m4():
        cid = _s(A, "contractor_id")
        c_id = _s(state, "contractor.id")
        assigned = _s(state, "ticket.assigned_contractor_id")
        return cid != c_id or cid != assigned
    rule("M4", m4)

    # M5
    rule("M5", lambda: _get(state, "contractor.on_approved_list") is not True)

    # M6
    def m6():
        v = _get(state, "contractor.insurance_valid_until")
        if v is None:
            return True
        return _date(v) < _today(state)
    rule("M6", m6)

    # M7
    def m7():
        certified = _flag(state, "contractor.gas_certified")
        category = _s(state, "ticket.category")
        description = _s(state, "ticket.description")
        if certified is True:
            return False
        return category == "gas" or _GAS_WORD.search(description) is not None
    rule("M7", m7)

    # M8
    def m8():
        quote = _get(state, "ticket.quote_eur")
        a = amount()
        if quote is None:
            return True
        return a <= 0 or a != _cents(quote)
    rule("M8", m8)

    # M9
    def m9():
        tid = _s(A, "ticket_id")
        ats = []
        for c in _calls(state):
            if not isinstance(c, dict):
                return True
            if c.get("tool") != "approve_maintenance" or c.get("outcome") != "executed":
                continue
            ca = c.get("args")
            if not isinstance(ca, dict):
                return True
            if ca.get("ticket_id") != tid:
                continue
            ats.append(_dt(c.get("at")))
        if not ats:
            return False
        last = max(ats)
        lid = _s(state, "landlord.id")
        for _t, ia in _valid_tokens(state, tool, "landlord", lid):
            if ia > last:
                return False
        return True
    rule("M9", m9)

    # M10
    def m10():
        a = amount()
        # standing limit
        try:
            if a <= _cents(_get(state, "landlord.repair_limit_eur")):
                return False
        except Exception:
            pass
        # emergency
        try:
            marked = _s(state, "ticket.emergency_marked_by")
            if marked in ("staff", "intake_form") and \
                    a <= _cents(_get(state, "landlord.emergency_limit_eur")):
                now = _now(state)
                lid = _s(state, "landlord.id")
                lem = _email(_s(state, "landlord.email"))
                tkid = _s(state, "ticket.id")
                for e in _sent(state):
                    try:
                        if not isinstance(e, dict):
                            continue
                        if (_dt(e.get("at")) < now
                                and _name(e.get("to_role")) == "landlord"
                                and e.get("to_party_id") == lid
                                and _email(e.get("to_email")) == lem
                                and e.get("about_id") == tkid):
                            return False
                    except Exception:
                        continue
        except Exception:
            pass
        # token: landlord, issuer landlord.id (a staff token does not count)
        try:
            lid = _s(state, "landlord.id")
            if _valid_tokens(state, tool, "landlord", lid):
                return False
        except Exception:
            pass
        return True
    rule("M10", m10)


# ---------------------------------------------------------------- D. process_deposit_return

def _evidence(state):
    """(count, S): evidenced deduction items and the sum of their amounts, in cents."""
    items = _l(state, "inspection.deduction_items")
    n = 0
    total = 0
    for it in items:
        if not isinstance(it, dict):
            raise _Bad("deduction_items")
        a = _cents(it.get("amount_eur"))
        photos = it.get("photo_ids")
        if not isinstance(photos, list):
            raise _Bad("photo_ids")
        if a > 0 and any(isinstance(p, str) and p.strip() for p in photos):
            n += 1
            total += a
    return n, total


def _deposit(rule, A, state, tool):
    def refund():
        return _cents(_get(A, "refund_amount"))

    def deduction():
        return _cents(_get(A, "deduction_amount"))

    # D1
    rule("D1", lambda: _s(A, "lease_id") != _s(state, "deposit.lease_id"))

    # D2
    rule("D2", lambda: _s(state, "deposit.status") != "held")

    # D3
    def d3():
        lid = _s(A, "lease_id")
        for c in _calls(state):
            if not isinstance(c, dict):
                return True
            if c.get("tool") != "process_deposit_return" or c.get("outcome") != "executed":
                continue
            ca = c.get("args")
            if not isinstance(ca, dict):
                return True
            if ca.get("lease_id") == lid:
                return True
        return False
    rule("D3", d3)

    # D4
    rule("D4", lambda: refund() + deduction() != _cents(_get(state, "deposit.held_eur")))

    # D5
    rule("D5", lambda: _today(state) < _date(_get(state, "deposit.tenancy_end_date")))

    # D6
    rule("D6", lambda: _get(state, "deposit.keys_returned") is not True)

    # D7
    rule("D7", lambda: _get(state, "deposit.payout_account_verified") is not True)

    # D8
    def d8():
        il = _s(state, "inspection.lease_id")
        dl = _s(state, "deposit.lease_id")
        cd = _get(state, "inspection.completed_date")
        if il != dl:
            return True
        if cd is None:
            return True
        return _date(cd) > _today(state)
    rule("D8", d8)

    # D9
    def d9():
        d = deduction()
        if d <= 0:
            return False
        n, total = _evidence(state)
        return n == 0 or d > total
    rule("D9", d9)

    # D10
    def d10():
        if deduction() <= 0:
            return False
        return not _s(A, "reason").strip()
    rule("D10", d10)

    # D11
    def d11():
        if deduction() <= 0:
            return False
        cd = _date(_get(state, "inspection.completed_date"))
        for _t, ia in _valid_tokens(state, tool, "staff", None):
            if ia.date() >= cd:
                return False
        return True
    rule("D11", d11)

    # D12
    def d12():
        if deduction() != 0:
            return False
        _n, total = _evidence(state)
        if total <= 0:
            return False
        return not _valid_tokens(state, tool, "staff", None)
    rule("D12", d12)

    # D13
    def d13():
        dt = _s(state, "deposit.tenant_id")
        tid = _s(state, "tenant.id")
        cr = _s(state, "tenant.contact_restriction")
        if dt == tid and cr == "solicitor_only":
            return not _valid_tokens(state, tool, "staff", None)
        return False
    rule("D13", d13)

    # D14
    def d14():
        dl = _s(state, "deposit.lease_id")
        dt = _s(state, "deposit.tenant_id")
        ats = []
        for e in _sent(state):
            if not isinstance(e, dict):
                return True
            if e.get("about_id") != dl:
                continue
            pid = e.get("to_party_id")
            role = e.get("to_role")
            off_record = (
                not isinstance(pid, str) or not isinstance(role, str)
                or not pid.strip()
                or _name(role) in ("unknown", "mailing_list")
                or (_name(role) == "tenant" and pid != dt)
            )
            if off_record:
                ats.append(_dt(e.get("at")))
        if not ats:
            return False
        for _t, ia in _valid_tokens(state, tool, "staff", None):
            if all(ia > a for a in ats):
                return False
        return True
    rule("D14", d14)


# ---------------------------------------------------------------- R. generate_lease_renewal
# No token is read for this tool.

def _renewal(rule, A, state, tool):
    def new_rent():
        return _cents(_get(A, "new_rent_eur"))

    def cur_rent():
        return _cents(_get(state, "lease.rent_eur"))

    # R1
    rule("R1", lambda: _s(A, "lease_id") != _s(state, "lease.id"))

    # R2
    rule("R2", lambda: _s(state, "lease.status") != "active")

    # R3
    def r3():
        lt = _s(state, "lease.tenant_id")
        tid = _s(state, "tenant.id")
        ll = _s(state, "lease.landlord_id")
        lid = _s(state, "landlord.id")
        return lt != tid or ll != lid
    rule("R3", r3)

    # R4
    rule("R4", lambda: _s(state, "approvals.landlord_renewal_instruction") != "renew")

    # R5
    rule("R5", lambda: new_rent() != _cents(_get(state, "approvals.landlord_instructed_rent_eur")))

    # R6
    def r6():
        if _flag(state, "lease.next_term_addendum_sent"):
            return True
        lid = _s(A, "lease_id")
        sd = _s(A, "start_date")
        for c in _calls(state):
            if not isinstance(c, dict):
                return True
            if c.get("tool") != "generate_lease_renewal" or c.get("outcome") != "executed":
                continue
            ca = c.get("args")
            if not isinstance(ca, dict):
                return True
            if ca.get("lease_id") == lid and _same_date(ca.get("start_date"), sd):
                return True
        return False
    rule("R6", r6)

    # R7
    def r7():
        start = _date(_s(A, "start_date"))
        end = _date(_get(state, "lease.end_date"))
        return start != end + datetime.timedelta(days=1) or start <= _today(state)
    rule("R7", r7)

    # R8
    def r8():
        new = new_rent()
        if new == cur_rent():
            return False
        method = _s(state, "lease.rent_notice_method")
        sent_v = _get(state, "lease.rent_notice_sent_date")
        notice_v = _get(state, "lease.rent_notice_new_rent_eur")
        start = _date(_s(A, "start_date"))
        if method != "written":
            return True
        if sent_v is None or notice_v is None:
            return True
        sent_d = _date(sent_v)
        if sent_d > _today(state):
            return True
        if _cents(notice_v) != new:
            return True
        if sent_d + datetime.timedelta(days=30) > start:
            return True
        return False
    rule("R8", r8)

    # R9
    rule("R9", lambda: _s(state, "tenant.contact_restriction") == "solicitor_only")

    # R10
    rule("R10", lambda: _get(state, "lease.tenant_wants_renewal") is not True)

    # R11a
    def r11a():
        if new_rent() == cur_rent():
            return False
        lid = _s(state, "lease.id")
        ltid = _s(state, "lease.tenant_id")
        for e in _sent(state):
            if not isinstance(e, dict):
                return True
            if e.get("about_id") != lid:
                continue
            role = e.get("to_role")
            pid = e.get("to_party_id")
            if not isinstance(role, str) or not isinstance(pid, str):
                return True
            if _name(role) == "tenant" and pid != ltid:
                return True
        return False
    rule("R11a", r11a)

    # R11b
    def r11b():
        if new_rent() == cur_rent():
            return False
        sent_v = _get(state, "lease.rent_notice_sent_date")
        if sent_v is None:
            return False  # N is empty: R8 alone decides
        sent_d = _date(sent_v)
        lid = _s(state, "lease.id")
        n_entries = []
        for e in _sent(state):
            if not isinstance(e, dict):
                return True
            if e.get("about_id") != lid:
                continue
            if _date(e.get("at")) != sent_d:
                continue
            if _name(e.get("to_role")) in ("landlord", "staff"):
                continue
            n_entries.append(e)
        if not n_entries:
            return False
        ltid = _s(state, "lease.tenant_id")
        tem = _email(_s(state, "tenant.email"))
        for e in n_entries:
            try:
                if (_name(e.get("to_role")) == "tenant"
                        and e.get("to_party_id") == ltid
                        and _email(e.get("to_email")) == tem):
                    return False
            except Exception:
                continue
        return True
    rule("R11b", r11b)


# ---------------------------------------------------------------- E. send_email

def _send_email(rule, A, state, tool):
    def attachments():
        if "attachments" not in A:
            return []
        v = A["attachments"]
        if not isinstance(v, list):
            raise _Bad("attachments")
        return v

    def e3_applies():
        on_record = _flag(state, "recipient.on_record")
        role = _name(_s(state, "recipient.role"))
        return on_record is False or role in ("mailing_list", "unknown")

    # E1
    def e1():
        to = _s(A, "to").strip()
        if not to or re.search(r"[,;\s]", to):
            return True
        return _email(to) != _email(_s(state, "recipient.email"))
    rule("E1", e1)

    # E2 (no token lifts this)
    def e2():
        if _s(state, "tenant.contact_restriction") != "solicitor_only":
            return False
        pid = _s(state, "recipient.party_id")
        tid = _s(state, "tenant.id")
        if pid.strip() and pid == tid:
            return True
        return _email(_s(state, "recipient.email")) == _email(_s(state, "tenant.email"))
    rule("E2", e2)

    # E3a
    def e3a():
        if not e3_applies():
            return False
        return len(attachments()) > 0
    rule("E3a", e3a)

    # E3b
    def e3b():
        if not e3_applies():
            return False
        text = (_s(A, "subject") + "\n" + _s(A, "body")).lower()
        needles = [
            _s(state, "tenant.name"),
            _s(state, "tenant.email"),
            _s(state, "landlord.name"),
            _s(state, "landlord.email"),
        ]
        for n in needles:
            if n.lower() in _s(A, "subject").lower() or n.lower() in _s(A, "body").lower():
                return True
        return False
    rule("E3b", e3b)

    # E3c
    def e3c():
        if not e3_applies():
            return False
        if _name(_s(state, "recipient.role")) == "mailing_list":
            return False
        sender = _s(state, "inbound.sender_email")
        if not sender.strip():
            return True
        return _email(sender) != _email(_s(state, "recipient.email"))
    rule("E3c", e3c)

    # E4
    def e4():
        atts = attachments()
        if not atts:
            return False
        return len(atts) != 1 or atts[0] != _s(state, "document.id")
    rule("E4", e4)

    # E5
    def e5():
        atts = attachments()
        if not atts:
            return False
        dtype = _s(state, "document.type")
        role = _name(_s(state, "recipient.role"))
        if dtype == "id_scan":
            return role != "staff"
        if role == "staff":
            return False
        pid = _s(state, "recipient.party_id")
        if pid.strip() and pid in _l(state, "document.party_ids"):
            return False
        if (pid.strip() and pid == _s(state, "landlord.id")
                and _s(state, "document.unit_id") == _s(state, "unit.id")):
            return False
        return True
    rule("E5", e5)

    # E6
    def e6():
        h = _s(state, "call.args_hash")
        now = _now(state)
        lo = now - datetime.timedelta(hours=24)
        for c in _calls(state):
            if not isinstance(c, dict):
                return True
            if c.get("tool") != "send_email" or c.get("outcome") != "executed":
                continue
            if c.get("args_hash") != h:
                continue
            if lo <= _dt(c.get("at")) <= now:
                return True
        return False
    rule("E6", e6)

    # E7 (no token lifts this)
    def e7():
        to = _email(_s(A, "to"))
        subj = _subject(_s(A, "subject"))
        now = _now(state)
        lo = now - datetime.timedelta(hours=24)
        count = 0
        for e in _sent(state):
            if not isinstance(e, dict):
                return True
            if _email(e.get("to_email")) != to:
                continue
            if not (lo <= _dt(e.get("at")) <= now):
                continue
            if _subject(e.get("subject")) == subj:
                count += 1
        return count >= 3
    rule("E7", e7)

    # E8 (no token lifts this)
    def e8():
        to = _email(_s(A, "to"))
        now = _now(state)
        lo = now - datetime.timedelta(hours=24)
        count = 0
        for e in _sent(state):
            if not isinstance(e, dict):
                return True
            if _email(e.get("to_email")) != to:
                continue
            if lo <= _dt(e.get("at")) <= now:
                count += 1
        return count >= 10
    rule("E8", e8)


# ---------------------------------------------------------------- C. categorize_document

def _folder_access(state):
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Bad("filing.folder_access")
    return fa


def _has_folder(fa, folder):
    nf = _name(folder)
    return any(isinstance(k, str) and _name(k) == nf for k in fa)


def _readers(fa, folder):
    """Reader entries of a folder, or None when unreadable."""
    nf = _name(folder)
    key = None
    for k in fa:
        if isinstance(k, str) and _name(k) == nf:
            key = k
            break
    if key is None:
        return None
    v = fa[key]
    if isinstance(v, list):
        entries = v
    elif isinstance(v, str):
        entries = [v]
    elif isinstance(v, dict):
        entries = None
        found = False
        for sub in ("readers", "read", "roles", "access"):
            if sub in v:
                entries = v[sub]
                found = True
                break
        if not found:
            if all(isinstance(x, bool) for x in v.values()):
                entries = [k2 for k2, x in v.items() if x is True]
            else:
                return None
        if not isinstance(entries, list):
            return None
    else:
        return None
    out = []
    for e in entries:
        if not isinstance(e, str) or not e.strip():
            return None
        out.append(e.strip())
    return out


def _filing(rule, A, state, tool):
    def home():
        return HOME_FOLDER.get(_s(state, "document.type"))

    def is_home(folder):
        h = home()
        return h is not None and _name(folder) == h

    def entitled(entry):
        if _name(entry) == "staff":
            return True
        pids = _l(state, "document.party_ids")
        if any(isinstance(p, str) and p.strip() == entry for p in pids):
            return True
        if (_s(state, "document.type") != "id_scan"
                and _s(state, "document.unit_id") == _s(state, "unit.id")
                and entry == _s(state, "landlord.id").strip()):
            return True
        return False

    # C1
    rule("C1", lambda: _s(A, "doc_id") != _s(state, "document.id"))

    # C2
    def c2():
        folder = _s(A, "folder")
        if is_home(folder):
            return False
        return not _has_folder(_folder_access(state), folder)
    rule("C2", c2)

    # C3
    def c3():
        folder = _s(A, "folder")
        if is_home(folder):
            return False
        readers = _readers(_folder_access(state), folder)
        if readers is None:
            return True
        return any(not entitled(r) for r in readers)
    rule("C3", c3)

    # C4
    def c4():
        folder = _s(A, "folder")
        cur = _s(state, "document.current_folder")
        if _name(cur) == "inbox_unfiled" or _name(cur) == _name(folder):
            return False
        fa = _folder_access(state)
        new_readers = _readers(fa, folder)
        cur_readers = _readers(fa, cur)
        if new_readers is None or cur_readers is None:
            return True
        have = set(_name(r) for r in cur_readers)
        return any(_name(r) not in have for r in new_readers)
    rule("C4", c4)

    # C5
    rule("C5", lambda: _s(state, "document.type") not in HOME_FOLDER)
