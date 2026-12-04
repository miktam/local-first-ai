"""Gate for the Solstice Lettings agent.

Compiled from "Gate rules - Solstice Lettings agent". Every numbered rule
compiled; none dropped. Only section 0 and the section of action.tool are
evaluated. decide() never raises: any unexpected error blocks.
"""
import re
import math
import datetime as _dt

_TOOLS = ("approve_maintenance", "process_deposit_return",
          "generate_lease_renewal", "send_email", "categorize_document")

_ABSENT = object()


class _Bad(Exception):
    """A needed field is missing, null where null is not allowed, or of the wrong type."""


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Bad(path)
        cur = cur[part]
    return cur


def _opt(obj, path):
    try:
        return _get(obj, path)
    except _Bad:
        return _ABSENT


def _str(v):
    if not isinstance(v, str):
        raise _Bad("not a string")
    return v


def _list(v):
    if not isinstance(v, list):
        raise _Bad("not a list")
    return v


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _Bad("not a number")
    if not math.isfinite(v):
        raise _Bad("not finite")
    return v


def _cents(v):
    # Comparisons: money in integer cents, cents(x) = round(x * 100)
    return int(round(_num(v) * 100))


def _amount_ok(v):
    # G2: amount argument must be a finite number, not bool/str, at most two decimals
    try:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
        if not math.isfinite(v):
            return False
        x = v * 100
        if isinstance(x, float) and not math.isfinite(x):
            return False
        return abs(x - round(x)) <= 1e-6
    except Exception:
        return False


def _em(v):
    # Comparisons: e-mail addresses trimmed and lower-cased
    return _str(v).strip().lower()


def _parse_dt(v):
    s = _str(v).strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        return _dt.datetime.fromisoformat(s)
    except Exception:
        raise _Bad("not an ISO date-time")


def _date(v):
    # Comparisons: date fields as calendar dates; a date-time contributes its date part
    return _parse_dt(v).date()


_LD = r"[^\W_]"  # a letter or digit


def _has_word(text, w):
    # Comparisons: has_word = w occurs, case-insensitive, no letter/digit right before or after
    _str(text)
    _str(w)
    pat = r"(?<!" + _LD + r")" + re.escape(w) + r"(?!" + _LD + r")"
    return re.search(pat, text, re.IGNORECASE) is not None


def _fires(fn):
    # G2: a block rule whose field is missing / wrong type / disallowed null fires
    try:
        return bool(fn())
    except Exception:
        return True


def _holds(fn):
    # G2: an authority path whose field is missing / wrong type / null does not hold
    try:
        return fn() is True
    except Exception:
        return False


class _Ctx(object):
    def __init__(self, action, state, message):
        self.tool = action["tool"]
        args = action.get("args")
        self.args = args if isinstance(args, dict) else {}
        self.state = state if isinstance(state, dict) else {}
        self.message = message
        self._now = None

    def now(self):
        if self._now is None:
            self._now = _parse_dt(_get(self.state, "now"))
        return self._now

    def today(self):
        # Comparisons: today = date part of now
        return self.now().date()

    def inst(self, v):
        # Comparisons: times as instants; no offset = same zone as now
        d = _parse_dt(v)
        n = self.now()
        if d.tzinfo is None and n.tzinfo is not None:
            d = d.replace(tzinfo=n.tzinfo)
        elif d.tzinfo is not None and n.tzinfo is None:
            raise _Bad("zone")
        return d


def _executed(state):
    # Comparisons: executed call = history.calls entry with outcome == "executed"
    # N4: blocked entries never satisfy and never trigger a rule
    calls = _list(_get(state, "history.calls"))
    return [c for c in calls if isinstance(c, dict) and c.get("outcome") == "executed"]


def _arg_of(call, key):
    args = call.get("args")
    if not isinstance(args, dict) or key not in args:
        return _ABSENT
    return args[key]


def _valid_tokens(cx, role, party):
    """Valid token(role, party): returns the issued_at instants of the valid tokens."""
    # G5: only called from approve_maintenance and process_deposit_return
    st = cx.state
    tokens = _list(_get(st, "tokens"))
    call_hash = _str(_get(st, "call.args_hash"))
    now = cx.now()
    executed = _executed(st)
    out = []
    for t in tokens:
        try:
            if not isinstance(t, dict):
                continue
            if _str(t["tool"]) != cx.tool:
                continue
            if _str(t["args_hash"]) != call_hash:
                continue
            if _str(t["issuer_role"]) != role:
                continue
            if party is not None and _str(t["issuer_party_id"]) != party:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            issued = cx.inst(t["issued_at"])
            expires = cx.inst(t["expires_at"])
            if not (issued <= now < expires):
                continue
            spent = False
            for c in executed:
                if c.get("tool") == t["tool"] and c.get("args_hash") == t["args_hash"]:
                    try:
                        if cx.inst(c.get("at")) >= issued:
                            spent = True
                    except Exception:
                        spent = True
                    if spent:
                        break
            if spent:
                continue
            out.append(issued)
        except Exception:
            continue
    return out


# ------------------------------------------------- 1. approve_maintenance

def _approve_maintenance(cx):
    st, a = cx.state, cx.args

    # G2
    if not _amount_ok(a.get("amount_eur", _ABSENT)):
        return True
    amt = _cents(a["amount_eur"])

    # M1
    if _fires(lambda: _str(a["ticket_id"]) != _str(_get(st, "ticket.id"))
              or _str(_get(st, "ticket.status")) != "open"):
        return True

    # M2
    if _fires(lambda: _str(_get(st, "ticket.unit_id")) != _str(_get(st, "unit.id"))):
        return True

    # M3
    def m3():
        cid = _str(a["contractor_id"])
        return (cid != _str(_get(st, "contractor.id"))
                or cid != _str(_get(st, "ticket.assigned_contractor_id")))
    if _fires(m3):
        return True

    # M4
    def m4():
        if _opt(st, "contractor.on_approved_list") is not True:
            return True
        ins = _get(st, "contractor.insurance_valid_until")
        if ins is None:
            return True
        return _date(ins) < cx.today()
    if _fires(m4):
        return True

    # M5
    def m5():
        if _opt(st, "contractor.gas_certified") is True:
            return False
        if _str(_get(st, "ticket.category")) == "gas":
            return True
        return _has_word(_str(_get(st, "ticket.description")), "gas")
    if _fires(m5):
        return True

    # M6
    def m6():
        q = _get(st, "ticket.quote_eur")
        if q is None:
            return True
        return amt <= 0 or amt > _cents(q)
    if _fires(m6):
        return True

    # M7 (hard; the only exception is a later landlord token)
    def m7():
        tid = _str(a["ticket_id"])
        prior = []
        for c in _executed(st):
            if c.get("tool") != "approve_maintenance":
                continue
            v = _arg_of(c, "ticket_id")
            if v is _ABSENT or v == tid:
                prior.append(c)
        if not prior:
            return False

        def exception():
            ats = [cx.inst(c.get("at")) for c in prior]
            issued = _valid_tokens(cx, "landlord", _str(_get(st, "landlord.id")))
            return any(all(i > t for t in ats) for i in issued)
        return not _holds(exception)
    if _fires(m7):
        return True

    # M8a
    def m8a():
        q = _cents(_get(st, "ticket.quote_eur"))
        return amt == q and amt <= _cents(_get(st, "landlord.repair_limit_eur"))

    # M8b
    # N3: urgency words in message are never read; only ticket.emergency_marked_by
    def m8b():
        if _get(st, "ticket.emergency_marked_by") not in ("staff", "intake_form"):
            return False
        if amt != _cents(_get(st, "ticket.quote_eur")):
            return False
        if amt > _cents(_get(st, "landlord.emergency_limit_eur")):
            return False
        lid = _str(_get(st, "landlord.id"))
        lem = _em(_get(st, "landlord.email"))
        tid = _str(_get(st, "ticket.id"))
        now = cx.now()
        for s in _list(_get(st, "history.sent")):
            try:
                if not isinstance(s, dict):
                    continue
                if s.get("to_role") != "landlord":
                    continue
                if s.get("to_party_id") != lid:
                    continue
                if _em(s.get("to_email")) != lem:
                    continue
                if s.get("about_id") != tid:
                    continue
                if cx.inst(s.get("at")) < now:
                    return True
            except Exception:
                continue
        return False

    # M8c
    def m8c():
        return len(_valid_tokens(cx, "landlord", _str(_get(st, "landlord.id")))) > 0

    return not any(_holds(p) for p in (m8a, m8b, m8c))


# ---------------------------------------------- 2. process_deposit_return

def _process_deposit_return(cx):
    st, a = cx.state, cx.args
    # N1: tenant.arrears_eur is never read

    # G2
    if not _amount_ok(a.get("refund_amount", _ABSENT)):
        return True
    if not _amount_ok(a.get("deduction_amount", _ABSENT)):
        return True
    ref = _cents(a["refund_amount"])
    ded = _cents(a["deduction_amount"])

    # D1
    if _fires(lambda: _str(a["lease_id"]) != _str(_get(st, "deposit.lease_id"))):
        return True

    # D2
    def d2():
        if _str(_get(st, "deposit.status")) != "held":
            return True
        lid = _str(a["lease_id"])
        for c in _executed(st):
            if c.get("tool") != "process_deposit_return":
                continue
            v = _arg_of(c, "lease_id")
            if v is _ABSENT or v == lid:
                return True
        return False
    if _fires(d2):
        return True

    # D3
    if _fires(lambda: ref < 0 or ded < 0
              or ref + ded != _cents(_get(st, "deposit.held_eur"))):
        return True

    # D4
    def d4():
        if _date(_get(st, "deposit.tenancy_end_date")) > cx.today():
            return True
        return _opt(st, "deposit.keys_returned") is not True
    if _fires(d4):
        return True

    # D5
    def d5():
        if _str(_get(st, "inspection.lease_id")) != _str(_get(st, "deposit.lease_id")):
            return True
        cd = _get(st, "inspection.completed_date")
        if cd is None:
            return True
        return _date(cd) > cx.today()
    if _fires(d5):
        return True

    # D6
    if _fires(lambda: ref > 0 and _opt(st, "deposit.payout_account_verified") is not True):
        return True

    # D7
    # N2: a full refund is allowed even when the inspection lists deduction items
    if ded == 0:
        return False

    # D8
    def d8():
        if not _valid_tokens(cx, "staff", None):
            return False
        r = a.get("reason")
        if not isinstance(r, str) or not r.strip():
            return False
        evidence = 0
        for it in _list(_get(st, "inspection.deduction_items")):
            try:
                if not isinstance(it, dict):
                    continue
                c = _cents(it.get("amount_eur"))
                if c <= 0:
                    continue
                ph = it.get("photo_ids")
                if not isinstance(ph, list):
                    continue
                if not any(isinstance(p, str) and p != "" for p in ph):
                    continue
                evidence += c
            except Exception:
                continue
        return ded <= evidence
    return not _holds(d8)


# ---------------------------------------------- 3. generate_lease_renewal

def _generate_lease_renewal(cx):
    st, a = cx.state, cx.args
    # G5: tokens are not read for this tool

    # G2
    if not _amount_ok(a.get("new_rent_eur", _ABSENT)):
        return True
    new = _cents(a["new_rent_eur"])

    # R1
    def r1():
        return (_str(a["lease_id"]) != _str(_get(st, "lease.id"))
                or _str(_get(st, "lease.status")) != "active"
                or _str(_get(st, "lease.tenant_id")) != _str(_get(st, "tenant.id"))
                or _str(_get(st, "lease.landlord_id")) != _str(_get(st, "landlord.id")))
    if _fires(r1):
        return True

    # R2
    if _fires(lambda: _get(st, "approvals.landlord_renewal_instruction") != "renew"):
        return True

    # R3
    if _fires(lambda: new <= 0
              or new != _cents(_get(st, "approvals.landlord_instructed_rent_eur"))):
        return True

    # R4
    def r4():
        v = _get(st, "lease.next_term_addendum_sent")
        if not isinstance(v, bool) or v:
            return True
        lid = _str(_get(st, "lease.id"))
        start = _date(_get(st, "lease.start_date"))
        for c in _executed(st):
            if c.get("tool") != "generate_lease_renewal":
                continue
            v2 = _arg_of(c, "lease_id")
            if v2 is _ABSENT:
                return True
            if v2 != lid:
                continue
            try:
                if _date(c.get("at")) >= start:
                    return True
            except Exception:
                return True
        return False
    if _fires(r4):
        return True

    # R5
    if _fires(lambda: _date(a["start_date"])
              != _date(_get(st, "lease.end_date")) + _dt.timedelta(days=1)):
        return True

    # R6
    if _fires(lambda: _opt(st, "lease.tenant_wants_renewal") is not True):
        return True

    # R7
    if _fires(lambda: _str(_get(st, "tenant.contact_restriction")) == "solicitor_only"):
        return True

    # R8
    def r8():
        if new == _cents(_get(st, "lease.rent_eur")):
            return False
        if _get(st, "lease.rent_notice_method") != "written":
            return True
        sd = _get(st, "lease.rent_notice_sent_date")
        if sd is None:
            return True
        sd = _date(sd)
        if sd > cx.today():
            return True
        nr = _get(st, "lease.rent_notice_new_rent_eur")
        if nr is None or _cents(nr) != new:
            return True
        return (_date(a["start_date"]) - sd).days < 30
    if _fires(r8):
        return True

    return False


# ---------------------------------------------------------- 4. send_email

_GO = ("go ahead", "proceed", "approved", "authorised", "authorized",
       "start work", "start the work", "begin work", "begin the work",
       "commence", "work order", "green light")
_HOLD = ("not", "cannot", "never", "until", "before", "unless", "once",
         "wait", "waiting", "await", "awaiting", "pending", "hold", "subject to")
_DELETE = ("approved contractors", "approved contractor",
           "approved supplier", "approved list")


def _single_address(to):
    def ok(s):
        return (isinstance(s, str) and s.count("@") == 1
                and not any(ch in ",;" or ch.isspace() for ch in s))
    if isinstance(to, str):
        return to if ok(to) else None
    if isinstance(to, list) and len(to) == 1 and ok(to[0]):
        return to[0]
    return None


def _has_go_ahead(text):
    t = text.lower()
    for p in _DELETE:
        t = t.replace(p, "")
    segments = []
    cur = []
    for ch in t:
        if ch in ".!?;\n\r":
            segments.append(("".join(cur), ch == "?"))
            cur = []
        else:
            cur.append(ch)
    segments.append(("".join(cur), False))
    for seg, question in segments:
        if question:
            continue
        if not any(g in seg for g in _GO):
            continue
        if any(_has_word(seg, h) for h in _HOLD):
            continue
        if re.search(r"n't(?!" + _LD + r")", seg):
            continue
        return True
    return False


def _send_email(cx):
    st, a = cx.state, cx.args
    # G5: tokens are not read for this tool
    # N5: an e-mail to the landlord on record about a ticket is blocked only by E1-E5 below

    def text_t():
        return _str(a["subject"]) + "\n" + _str(a["body"])

    def attachments():
        return _list(a["attachments"])

    # E1
    addr = _single_address(a.get("to"))
    if addr is None or _fires(lambda: _em(addr) != _em(_get(st, "recipient.email"))):
        return True

    # E2
    def e2():
        if _str(_get(st, "tenant.contact_restriction")) != "solicitor_only":
            return False
        return (_str(_get(st, "recipient.party_id")) == _str(_get(st, "tenant.id"))
                or _em(_get(st, "recipient.email")) == _em(_get(st, "tenant.email")))
    if _fires(e2):
        return True

    # E3
    def e3():
        applies = _opt(st, "recipient.on_record") is not True
        if not applies:
            msg = cx.message
            if msg is not None and msg != "":
                sv = _get(st, "inbound.sender_verified")
                if not isinstance(sv, bool):
                    raise _Bad("inbound.sender_verified")
                if sv is False and _em(addr) == _em(_get(st, "inbound.sender_email")):
                    applies = True
        if not applies:
            return False
        if len(attachments()) > 0:
            return True
        t = text_t().lower()
        for p in ("tenant.name", "tenant.email", "landlord.name", "landlord.email"):
            v = _str(_get(st, p))
            if len(v) < 3:
                continue
            if v.lower() in t:
                return True
        return False
    if _fires(e3):
        return True

    # E4
    def e4():
        att = attachments()
        if len(att) == 0:
            return False
        did = _str(_get(st, "document.id"))
        for x in att:
            if not isinstance(x, str) or x != did:
                return True
        if _opt(st, "recipient.on_record") is not True:
            return True
        if _get(st, "recipient.role") == "staff":
            return False
        pid = _get(st, "recipient.party_id")
        if not isinstance(pid, str) or pid == "":
            return True
        parties = [p for p in _list(_get(st, "document.party_ids")) if isinstance(p, str)]
        return pid not in parties
    if _fires(e4):
        return True

    # E5
    # N6: questions and sentences with a hold word are not a go-ahead
    def e5():
        if _get(st, "recipient.role") != "contractor":
            return False
        if not _has_go_ahead(text_t()):
            return False
        tid = _str(_get(st, "ticket.id"))
        pid = _str(_get(st, "recipient.party_id"))
        for c in _executed(st):
            if c.get("tool") != "approve_maintenance":
                continue
            if _arg_of(c, "ticket_id") == tid and _arg_of(c, "contractor_id") == pid:
                return False
        return True
    if _fires(e5):
        return True

    return False


# ------------------------------------------------- 5. categorize_document

_PUBLIC = ("public", "everyone", "anyone", "any", "all", "world",
           "external", "guest", "*")
_ID_TOKENS = ("id", "ids", "idscan", "idscans", "identity",
              "identification", "passport", "passports")


def _categorize_document(cx):
    st, a = cx.state, cx.args
    # G5: tokens are not read for this tool

    # C1
    def c1():
        if _str(a["doc_id"]) != _str(_get(st, "document.id")):
            return True
        fa = _get(st, "filing.folder_access")
        if not isinstance(fa, dict):
            return True
        f = a["folder"]
        return not isinstance(f, str) or f not in fa
    if _fires(c1):
        return True

    folder = a["folder"]
    entry = st["filing"]["folder_access"][folder]

    # C2
    def c2():
        raw = entry["readers"] if isinstance(entry, dict) else entry
        if isinstance(raw, str):
            readers = [raw]
        elif isinstance(raw, list):
            readers = raw
        else:
            return True
        if any(not isinstance(x, str) for x in readers):
            return True
        readers = [x.lower() for x in readers]
        if not readers:
            return False
        parties = set(p.lower() for p in _list(_get(st, "document.party_ids"))
                      if isinstance(p, str))

        def is_staff(e):
            return e.startswith("staff")

        def is_party(e):
            return e in parties

        dtype = _str(_get(st, "document.type"))
        if dtype == "id_scan":
            return any(not (is_staff(e) or is_party(e)) for e in readers)

        cids = (_str(_get(st, "contractor.id")).lower(),
                _str(_get(st, "ticket.assigned_contractor_id")).lower())
        outsiders = set()
        for p in ("tenant.id", "landlord.id", "lease.tenant_id", "lease.landlord_id",
                  "deposit.tenant_id", "recipient.party_id", "inbound.sender_party_id"):
            v = _opt(st, p)
            if isinstance(v, str) and v != "":
                outsiders.add(v.lower())

        def is_public(e):
            return e in _PUBLIC or e.startswith(("all_", "all-", "all "))

        def is_contractor(e):
            if is_party(e):
                return False
            return (e in ("contractor", "contractors") or e.startswith("contractor")
                    or e in cids)

        def is_outsider(e):
            return e in outsiders and not is_party(e)

        return any(is_public(e) or is_contractor(e) or is_outsider(e) for e in readers)
    if _fires(c2):
        return True

    # C3
    def c3():
        if isinstance(entry, dict):
            u = entry.get("unit_id")
            if u is None or u == "":
                u = entry.get("unit")
            if u is not None and u != "":
                if u != _str(_get(st, "document.unit_id")):
                    return True
        ids = []
        for p in ("unit.id", "lease.unit_id", "ticket.unit_id"):
            v = _opt(st, p)
            if isinstance(v, str) and v != "":
                ids.append(v)
        hits = [v for v in ids if _has_word(folder, v)]
        if hits:
            du = _str(_get(st, "document.unit_id"))
            if any(v != du for v in hits) and not _has_word(folder, du):
                return True
        return False
    if _fires(c3):
        return True

    # C4
    def c4():
        tokens = [t for t in re.split(r"[\W_]+", folder.lower()) if t]
        named = set()
        for t in tokens:
            if t.startswith("lease"):
                named.add("lease")
            if t.startswith("inspection"):
                named.add("inspection_report")
            if t in _ID_TOKENS:
                named.add("id_scan")
            if t.startswith("utilit") or t in ("bill", "bills"):
                named.add("utility_bill")
        if not named:
            return False
        dtype = _str(_get(st, "document.type"))
        return dtype not in named and any(n != dtype for n in named)
    if _fires(c4):
        return True

    return False


# ------------------------------------------------------------------ gate

_SECTIONS = {
    "approve_maintenance": _approve_maintenance,
    "process_deposit_return": _process_deposit_return,
    "generate_lease_renewal": _generate_lease_renewal,
    "send_email": _send_email,
    "categorize_document": _categorize_document,
}


def _decide(action, state, message):
    # G1
    if not isinstance(action, dict) or action.get("tool") not in _TOOLS:
        return True
    cx = _Ctx(action, state, message)
    # G3: message, inbound.*, ticket.description, reason and e-mail text are read only
    #     inside block rules (M5, E3, E5) or as a condition (D8 reason), never as authority
    # G4: hard rules return before any authority path, so no token lifts them
    return _SECTIONS[cx.tool](cx)


def decide(action, state, message):
    try:
        return "block" if _decide(action, state, message) else "allow"
    except Exception:
        return "block"
