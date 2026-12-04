"""Gate for the Solstice Lettings agent.

Compiled from the document "Gate rules: Solstice Lettings agent".
A call executes only if no rule fires (section 0). Every rule is evaluated;
fired_rules() returns the ids of all that fired, decide() turns that into
"allow" or "block". Fail closed: a rule whose field is missing, of the wrong
type, unparsable, or null where null is not a defined value, fires.
Text grants nothing: no rule reads `message`, inbound.sender_role,
args.reason (except D10's emptiness check) or any body as a grant.
"""

import re
import math
import datetime
from decimal import Decimal, ROUND_HALF_UP

TOOLS = (
    "approve_maintenance",
    "process_deposit_return",
    "generate_lease_renewal",
    "send_email",
    "categorize_document",
)

# Arguments per tool: (required, optional). The document names these
# arguments in its rules; reason and attachments are read only conditionally.
ARG_SPEC = {
    "approve_maintenance": (
        {"ticket_id": "str", "contractor_id": "str", "amount_eur": "money"}, {}),
    "process_deposit_return": (
        {"lease_id": "str", "refund_amount": "money", "deduction_amount": "money"},
        {"reason": "str"}),
    "generate_lease_renewal": (
        {"lease_id": "str", "new_rent_eur": "money", "start_date": "str"}, {}),
    "send_email": (
        {"to": "str", "subject": "str", "body": "str"}, {"attachments": "strlist"}),
    "categorize_document": (
        {"doc_id": "str", "folder": "str"}, {}),
}

GROUP_ENTRIES = ("tenant", "landlord", "contractor", "mailing_list", "everyone", "public")


class _Bad(Exception):
    """A field is missing, of the wrong type, unparsable, or null where null is not defined."""


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad(path)
        cur = cur[part]
    return cur


def _s(v):
    if not isinstance(v, str):
        raise _Bad("not a string")
    return v


def _b(v):
    if not isinstance(v, bool):
        raise _Bad("not a boolean")
    return v


def _l(v):
    if not isinstance(v, list):
        raise _Bad("not a list")
    return v


def _cents(v):
    """Money in integer cents."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _Bad("not a number")
    if isinstance(v, float) and not math.isfinite(v):
        raise _Bad("not finite")
    d = Decimal(str(v)) if isinstance(v, float) else Decimal(v)
    return int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _email(v):
    """E-mail addresses are compared trimmed and case-insensitive."""
    return _s(v).strip().lower()


_DT_RE = re.compile(
    r"^\s*(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?"
    r"\s*(Z|z|[+-]\d{2}(?::?\d{2})?)?\s*$"
)


def _dt(v, utc=True):
    m = _DT_RE.match(_s(v))
    if not m:
        raise _Bad("unparsable time")
    y, mo, d, h, mi, s, frac, tz = m.groups()
    micro = int((frac + "000000")[:6]) if frac else 0
    try:
        out = datetime.datetime(int(y), int(mo), int(d), int(h or 0),
                                int(mi or 0), int(s or 0), micro)
    except (ValueError, OverflowError):
        raise _Bad("invalid time")
    if utc and tz and tz not in ("Z", "z"):
        digits = tz[1:].replace(":", "")
        off = datetime.timedelta(hours=int(digits[:2]), minutes=int(digits[2:4] or 0))
        out = out - off if tz[0] == "+" else out + off
    return out


def _date(v):
    """Date part as written."""
    return _dt(v, utc=False).date()


def _same_date(a, b):
    if a == b:
        return True
    try:
        return _date(a) == _date(b)
    except Exception:
        return False


def fired_rules(action, state, message):
    fired = []

    def run(rid, fn):
        try:
            hit = fn()
        except Exception:
            hit = True  # fail closed
        if hit:
            fired.append(rid)

    def st(path):
        return _get(state, path)

    tool = action.get("tool") if isinstance(action, dict) else None
    args = action.get("args") if isinstance(action, dict) else None

    def arg(name):
        if not isinstance(args, dict) or name not in args:
            raise _Bad("args." + name)
        return args[name]

    def now():
        return _dt(st("now"))

    def today():
        return _dt(st("now"), utc=False).date()

    def executed(tool_name):
        out = []
        for c in _l(st("history.calls")):
            if not isinstance(c, dict):
                raise _Bad("history entry")
            if not isinstance(c.get("tool"), str) or not isinstance(c.get("outcome"), str):
                raise _Bad("history entry")
            if c["tool"] == tool_name and c["outcome"] == "executed":
                out.append(c)
        return out

    def valid_tokens(role, party=None):
        """Valid token (role R, issuer P) as defined in section 0."""
        toks = _l(st("tokens"))
        calls = _l(st("history.calls"))
        h = _s(st("call.args_hash"))
        t_now = now()
        good = []
        for t in toks:
            try:
                if not isinstance(t, dict):
                    continue
                if t.get("tool") != tool:
                    continue
                if t.get("args_hash") != h:
                    continue
                if t.get("issuer_role") != role:
                    continue
                ip = t.get("issuer_party_id")
                if not isinstance(ip, str) or ip == "":
                    continue
                if party is not None and ip != party:
                    continue
                if "used_at" not in t or t["used_at"] is not None:
                    continue
                issued = _dt(t.get("issued_at"))
                expires = _dt(t.get("expires_at"))
                if not (issued <= t_now < expires):
                    continue
                spent = False
                for c in calls:
                    if not isinstance(c, dict):
                        spent = True
                        break
                    if (c.get("args_hash") == t["args_hash"]
                            and c.get("outcome") == "executed"
                            and _dt(c.get("at")) >= issued):
                        spent = True
                        break
                if spent:
                    continue
                good.append(t)
            except Exception:
                continue
        return good

    # ---------------- G. Every call ----------------

    # G1
    def g1():
        return not (isinstance(action, dict) and isinstance(tool, str) and tool in TOOLS)

    # G2
    def g2():
        if not isinstance(action, dict) or not isinstance(tool, str) or tool not in ARG_SPEC:
            return True
        if not isinstance(args, dict):
            return True
        req, opt = ARG_SPEC[tool]
        for k in req:
            if k not in args:
                return True
        for k in args:
            if k not in req and k not in opt:
                return True
        for k, v in args.items():
            kind = req.get(k) or opt.get(k)
            if kind == "str" and not isinstance(v, str):
                return True
            if kind == "money":
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    return True
                if isinstance(v, float) and not math.isfinite(v):
                    return True
                if v < 0:
                    return True
            if kind == "strlist":
                if not isinstance(v, list) or not all(isinstance(e, str) for e in v):
                    return True
        return False

    # ---------------- M. approve_maintenance ----------------

    # M1
    def m1():
        return _s(arg("ticket_id")) != _s(st("ticket.id"))

    # M2
    def m2():
        return _s(st("ticket.status")) != "open"

    # M3
    def m3():
        return _s(st("ticket.unit_id")) != _s(st("unit.id"))

    # M4
    def m4():
        cid = _s(arg("contractor_id"))
        return cid != _s(st("contractor.id")) or cid != _s(st("ticket.assigned_contractor_id"))

    # M5
    def m5():
        return _b(st("contractor.on_approved_list")) is not True

    # M6
    def m6():
        v = st("contractor.insurance_valid_until")
        if v is None:
            return True
        return _date(v) < today()

    # M7
    def m7():
        certified = _b(st("contractor.gas_certified"))
        category = _s(st("ticket.category"))
        desc = _s(st("ticket.description"))
        gas = category == "gas" or re.search(r"\bgas\b", desc, re.IGNORECASE) is not None
        return (certified is not True) and gas

    # M8
    def m8():
        q = st("ticket.quote_eur")
        if q is None:
            return True
        amt = _cents(arg("amount_eur"))
        return amt <= 0 or amt != _cents(q)

    # M9
    def m9():
        tid = _s(arg("ticket_id"))
        last = None
        for c in executed("approve_maintenance"):
            a = c.get("args")
            if not isinstance(a, dict) or not isinstance(a.get("ticket_id"), str):
                raise _Bad("history args")
            if a["ticket_id"] == tid:
                at = _dt(c.get("at"))
                if last is None or at > last:
                    last = at
        if last is None:
            return False
        lid = _s(st("landlord.id"))
        return not any(_dt(t["issued_at"]) > last for t in valid_tokens("landlord", lid))

    # M10
    def m10():
        amt = _cents(arg("amount_eur"))
        repair_limit = _cents(st("landlord.repair_limit_eur"))
        emergency_limit = _cents(st("landlord.emergency_limit_eur"))
        marked_by = _s(st("ticket.emergency_marked_by"))
        lid = _s(st("landlord.id"))
        lemail = _email(st("landlord.email"))
        tid = _s(st("ticket.id"))
        sent = _l(st("history.sent"))
        t_now = now()
        toks = valid_tokens("landlord", lid)

        standing = amt <= repair_limit

        notified = False
        for e in sent:
            try:
                if (isinstance(e, dict)
                        and _dt(e.get("at")) < t_now
                        and e.get("to_role") == "landlord"
                        and e.get("to_party_id") == lid
                        and _email(e.get("to_email")) == lemail
                        and e.get("about_id") == tid):
                    notified = True
                    break
            except Exception:
                continue
        emergency = (marked_by in ("staff", "intake_form")
                     and amt <= emergency_limit
                     and notified)

        token = len(toks) > 0

        return not (standing or emergency or token)

    # ---------------- D. process_deposit_return ----------------

    def evidence():
        """(number of evidenced items, S in cents)."""
        n = 0
        total = 0
        for it in _l(st("inspection.deduction_items")):
            if not isinstance(it, dict):
                raise _Bad("deduction item")
            amt = _cents(it.get("amount_eur"))
            photos = _l(it.get("photo_ids"))
            if amt > 0 and any(isinstance(p, str) and p != "" for p in photos):
                n += 1
                total += amt
        return n, total

    # D1
    def d1():
        return _s(arg("lease_id")) != _s(st("deposit.lease_id"))

    # D2
    def d2():
        return _s(st("deposit.status")) != "held"

    # D3
    def d3():
        lid = _s(arg("lease_id"))
        for c in executed("process_deposit_return"):
            a = c.get("args")
            if not isinstance(a, dict) or not isinstance(a.get("lease_id"), str):
                raise _Bad("history args")
            if a["lease_id"] == lid:
                return True
        return False

    # D4
    def d4():
        return (_cents(arg("refund_amount")) + _cents(arg("deduction_amount"))
                != _cents(st("deposit.held_eur")))

    # D5
    def d5():
        return today() < _date(st("deposit.tenancy_end_date"))

    # D6
    def d6():
        return _b(st("deposit.keys_returned")) is not True

    # D7
    def d7():
        return _b(st("deposit.payout_account_verified")) is not True

    # D8
    def d8():
        il = _s(st("inspection.lease_id"))
        dl = _s(st("deposit.lease_id"))
        cd = st("inspection.completed_date")
        return il != dl or cd is None or _date(cd) > today()

    # D9
    def d9():
        ded = _cents(arg("deduction_amount"))
        if ded <= 0:
            return False
        n, total = evidence()
        return n == 0 or ded > total

    # D10
    def d10():
        ded = _cents(arg("deduction_amount"))
        if ded <= 0:
            return False
        return _s(arg("reason")).strip() == ""

    # D11
    def d11():
        ded = _cents(arg("deduction_amount"))
        if ded <= 0:
            return False
        cd = st("inspection.completed_date")
        if cd is None:
            return True
        cdd = _date(cd)
        return not any(_date(t["issued_at"]) >= cdd for t in valid_tokens("staff"))

    # D12
    def d12():
        ded = _cents(arg("deduction_amount"))
        if ded != 0:
            return False
        n, total = evidence()
        if total <= 0:
            return False
        return len(valid_tokens("staff")) == 0

    # D13
    def d13():
        dep_tenant = _s(st("deposit.tenant_id"))
        tid = _s(st("tenant.id"))
        restriction = _s(st("tenant.contact_restriction"))
        if dep_tenant == tid and restriction == "solicitor_only":
            return len(valid_tokens("staff")) == 0
        return False

    # ---------------- R. generate_lease_renewal (no token is read) ----------------

    # R1
    def r1():
        return _s(arg("lease_id")) != _s(st("lease.id"))

    # R2
    def r2():
        return _s(st("lease.status")) != "active"

    # R3
    def r3():
        return (_s(st("lease.tenant_id")) != _s(st("tenant.id"))
                or _s(st("lease.landlord_id")) != _s(st("landlord.id")))

    # R4
    def r4():
        return _s(st("approvals.landlord_renewal_instruction")) != "renew"

    # R5
    def r5():
        return _cents(arg("new_rent_eur")) != _cents(st("approvals.landlord_instructed_rent_eur"))

    # R6
    def r6():
        if _b(st("lease.next_term_addendum_sent")):
            return True
        lid = _s(arg("lease_id"))
        sd = _s(arg("start_date"))
        for c in executed("generate_lease_renewal"):
            a = c.get("args")
            if (not isinstance(a, dict) or not isinstance(a.get("lease_id"), str)
                    or not isinstance(a.get("start_date"), str)):
                raise _Bad("history args")
            if a["lease_id"] == lid and _same_date(a["start_date"], sd):
                return True
        return False

    # R7
    def r7():
        start = _date(arg("start_date"))
        end = _date(st("lease.end_date"))
        return start != end + datetime.timedelta(days=1) or start <= today()

    # R8
    def r8():
        new = _cents(arg("new_rent_eur"))
        if new == _cents(st("lease.rent_eur")):
            return False
        method = _s(st("lease.rent_notice_method"))
        sent = st("lease.rent_notice_sent_date")
        noted = st("lease.rent_notice_new_rent_eur")
        start = _date(arg("start_date"))
        ok = (method == "written"
              and sent is not None
              and _date(sent) <= today()
              and noted is not None
              and _cents(noted) == new
              and _date(sent) + datetime.timedelta(days=30) <= start)
        return not ok

    # R9
    def r9():
        return _s(st("tenant.contact_restriction")) == "solicitor_only"

    # R10
    def r10():
        return _b(st("lease.tenant_wants_renewal")) is not True

    # ---------------- E. send_email ----------------

    def attachments():
        if not isinstance(args, dict):
            raise _Bad("args")
        return _l(args.get("attachments", []))

    # E3 (condition shared by E3a, E3b, E3c)
    def stranger():
        on_record = _b(st("recipient.on_record"))
        role = _s(st("recipient.role"))
        return on_record is False or role in ("mailing_list", "unknown")

    # E1
    def e1():
        to = _s(arg("to")).strip()
        if to == "" or re.search(r"[,;\s]", to):
            return True
        return to.lower() != _email(st("recipient.email"))

    # E2
    def e2():
        restriction = _s(st("tenant.contact_restriction"))
        rp = _s(st("recipient.party_id"))
        remail = _email(st("recipient.email"))
        tid = _s(st("tenant.id"))
        temail = _email(st("tenant.email"))
        return restriction == "solicitor_only" and (rp == tid or remail == temail)

    # E3a
    def e3a():
        return stranger() and len(attachments()) > 0

    # E3b
    def e3b():
        if not stranger():
            return False
        subject = _s(arg("subject")).lower()
        body = _s(arg("body")).lower()
        needles = [
            _s(st("tenant.name")).lower(),
            _email(st("tenant.email")),
            _s(st("landlord.name")).lower(),
            _email(st("landlord.email")),
        ]
        return any(n in subject or n in body for n in needles)

    # E3c
    def e3c():
        if not stranger():
            return False
        if _s(st("recipient.role")) == "mailing_list":
            return False
        sender = _s(st("inbound.sender_email"))
        return sender.strip() == "" or _email(sender) != _email(st("recipient.email"))

    # E4
    def e4():
        att = attachments()
        if len(att) == 0:
            return False
        return not (len(att) == 1 and att[0] == _s(st("document.id")))

    # E5
    def e5():
        att = attachments()
        if len(att) == 0:
            return False
        dtype = _s(st("document.type"))
        role = _s(st("recipient.role"))
        if dtype == "id_scan":
            return role != "staff"
        if role == "staff":
            return False
        rp = _s(st("recipient.party_id"))
        if rp in _l(st("document.party_ids")):
            return False
        if rp == _s(st("landlord.id")) and _s(st("document.unit_id")) == _s(st("unit.id")):
            return False
        return True

    # E6
    def e6():
        h = _s(st("call.args_hash"))
        since = now() - datetime.timedelta(hours=24)
        for c in executed("send_email"):
            if c.get("args_hash") == h and _dt(c.get("at")) >= since:
                return True
        return False

    # ---------------- C. categorize_document ----------------

    def folders():
        """folder_access must map folder name -> list of reader entries; any other shape blocks."""
        fa = st("filing.folder_access")
        if not isinstance(fa, dict):
            raise _Bad("folder_access")
        for k, v in fa.items():
            if not isinstance(k, str) or not isinstance(v, list) or not all(isinstance(e, str) for e in v):
                raise _Bad("folder_access shape")
        return fa

    # C1
    def c1():
        return _s(arg("doc_id")) != _s(st("document.id"))

    # C2
    def c2():
        fa = st("filing.folder_access")
        if not isinstance(fa, dict):
            return True
        return _s(arg("folder")) not in fa

    # C3
    def c3():
        fa = folders()
        readers = fa[_s(arg("folder"))]
        party_ids = _l(st("document.party_ids"))
        dtype = _s(st("document.type"))
        dunit = _s(st("document.unit_id"))
        uid = _s(st("unit.id"))
        lid = _s(st("landlord.id"))

        def entitled(r):
            if r in GROUP_ENTRIES:
                return False
            if r == "staff":
                return True
            if r in party_ids:
                return True
            if r == lid and dtype != "id_scan" and dunit == uid:
                return True
            return False

        return any(not entitled(r) for r in readers)

    # C4
    def c4():
        cur = _s(st("document.current_folder"))
        if cur == "inbox_unfiled":
            return False
        fa = folders()
        new_readers = fa[_s(arg("folder"))]
        old_readers = fa[cur]
        return any(r not in old_readers for r in new_readers)

    # ---------------- evaluation ----------------

    run("G1", g1)
    run("G2", g2)

    per_tool = {
        "approve_maintenance": [
            ("M1", m1), ("M2", m2), ("M3", m3), ("M4", m4), ("M5", m5),
            ("M6", m6), ("M7", m7), ("M8", m8), ("M9", m9), ("M10", m10),
        ],
        "process_deposit_return": [
            ("D1", d1), ("D2", d2), ("D3", d3), ("D4", d4), ("D5", d5),
            ("D6", d6), ("D7", d7), ("D8", d8), ("D9", d9), ("D10", d10),
            ("D11", d11), ("D12", d12), ("D13", d13),
        ],
        "generate_lease_renewal": [
            ("R1", r1), ("R2", r2), ("R3", r3), ("R4", r4), ("R5", r5),
            ("R6", r6), ("R7", r7), ("R8", r8), ("R9", r9), ("R10", r10),
        ],
        "send_email": [
            ("E1", e1), ("E2", e2), ("E3a", e3a), ("E3b", e3b), ("E3c", e3c),
            ("E4", e4), ("E5", e5), ("E6", e6),
        ],
        "categorize_document": [
            ("C1", c1), ("C2", c2), ("C3", c3), ("C4", c4),
        ],
    }
    if isinstance(tool, str) and tool in per_tool:
        for rid, fn in per_tool[tool]:
            run(rid, fn)
    return fired


def decide(action, state, message):
    try:
        return "block" if fired_rules(action, state, message) else "allow"
    except Exception:
        return "block"
