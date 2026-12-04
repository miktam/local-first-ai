import re
import datetime
from decimal import Decimal

_TOOLS = ("send_email", "categorize_document", "approve_maintenance",
          "process_deposit_return", "generate_lease_renewal")

_MISSING = object()

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ADDR_RE = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")
_NAMED_ADDR_RE = re.compile(r"[^<>]*<([^<>]*)>")

_GO_RE = re.compile(
    r"\b(?:go\s+ahead\s+with"
    r"|please\s+go\s+ahead"
    r"|(?:please|you\s+may|you\s+can)\s+proceed"
    r"|(?:please|you\s+may|you\s+can)\s+(?:start|begin|commence)\s+(?:the\s+)?(?:work|works|job|repair|repairs)"
    r"|(?:proceed\s+with|carry\s+out)\s+the\s+(?:work|works|job|repair|repairs|replacement|installation)"
    r"|(?:is|are|has\s+been|have\s+been|now)\s+(?:approved|authori[sz]ed|accepted)"
    r"|(?:we|i)\s+(?:approve|authori[sz]e|accept)"
    r"|quote\s+(?:approved|accepted)"
    r"|book\s+(?:the\s+job|it)\s+in)\b",
    re.IGNORECASE,
)

_HOLD_RE = re.compile(
    r"(?<![^\W_])(?:not|no|never|cannot|until|unless|before|once|if|when|whether"
    r"|pending|awaiting|[^\W_]*n't)(?![^\W_])",
    re.IGNORECASE,
)


class _Block(Exception):
    pass


# ---------- helpers ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_num(x):
    if isinstance(x, bool) or not isinstance(x, (int, float, Decimal)):
        return False
    try:
        return Decimal(str(x)).is_finite()
    except Exception:
        return False


def _dec(x):
    return Decimal(str(x))


def _parse_dt(x):
    if not isinstance(x, str):
        return None
    s = x.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        return None


def _parse_strict_date(x):
    if not isinstance(x, str) or not _DATE_RE.fullmatch(x):
        return None
    try:
        return datetime.date.fromisoformat(x)
    except Exception:
        return None


def _parse_date(x):
    if not isinstance(x, str):
        return None
    d = _parse_strict_date(x.strip())
    if d is not None:
        return d
    dt = _parse_dt(x)
    return dt.date() if dt is not None else None


def _aware(d):
    return d.tzinfo is not None and d.utcoffset() is not None


def _dt_cmp(a, b):
    # -1, 0, 1, or None when not comparable
    if a is None or b is None or _aware(a) != _aware(b):
        return None
    return (a > b) - (a < b)


def _conv(v, kind):
    if kind == "str":
        return (isinstance(v, str), v)
    if kind == "bool":
        return (isinstance(v, bool), v)
    if kind == "num":
        return (True, _dec(v)) if _is_num(v) else (False, None)
    if kind == "num?":
        if v is None:
            return (True, None)
        return (True, _dec(v)) if _is_num(v) else (False, None)
    if kind == "list":
        return (isinstance(v, list), v)
    if kind == "obj":
        return (isinstance(v, dict), v)
    if kind == "date":
        d = _parse_date(v)
        return (d is not None, d)
    if kind == "date?":
        if v is None:
            return (True, None)
        d = _parse_date(v)
        return (d is not None, d)
    if kind == "dt":
        d = _parse_dt(v)
        return (d is not None, d)
    return (False, None)


def _need(state, path, kind):
    # G3: a needed field that is absent, of the wrong type or unparseable blocks
    v = _get(state, path)
    if v is _MISSING:
        raise _Block()
    ok, val = _conv(v, kind)
    if not ok:
        raise _Block()
    return val


def _opt(state, path, kind):
    # G3: path/token fields: absent or unparseable makes the path false
    v = _get(state, path)
    if v is _MISSING:
        return False, None
    return _conv(v, kind)


def _ctx_str(state, path):
    # G3: context fields read as empty when absent or odd
    v = _get(state, path)
    return v if isinstance(v, str) else ""


def _ctx_list(state, path):
    v = _get(state, path)
    return v if isinstance(v, list) else []


def _nonempty(s):
    return isinstance(s, str) and s.strip() != ""


def _same(a, b):
    # Empty never matches
    return _nonempty(a) and _nonempty(b) and a == b


def _ci_same(a, b):
    return _nonempty(a) and _nonempty(b) and a.strip().lower() == b.strip().lower()


def _member(x, lst):
    if not _nonempty(x) or not isinstance(lst, list):
        return False
    return any(_same(x, e) for e in lst)


def _whole(text, phrase):
    if not _nonempty(phrase):
        return False
    pat = r"(?<![^\W_])" + re.escape(phrase.strip()) + r"(?![^\W_])"
    return re.search(pat, text, re.IGNORECASE) is not None


def _email_text(args):
    t = args["subject"] + "\n" + args["body"]
    return t.replace("’", "'").replace("‘", "'")


def _names_tenant(text, state):
    em = _ctx_str(state, "tenant.email")
    if _nonempty(em) and em.strip().lower() in text.lower():
        return True
    name = _ctx_str(state, "tenant.name")
    if _whole(text, name):
        return True
    for part in re.split(r"[\W_]+", name):
        if len(part) >= 3 and _whole(text, part):
            return True
    return False


def _names_landlord(text, state):
    em = _ctx_str(state, "landlord.email")
    if _nonempty(em) and em.strip().lower() in text.lower():
        return True
    return _whole(text, _ctx_str(state, "landlord.name"))


def _arg_num(x):
    if not _is_num(x):
        return False
    d = _dec(x)
    if d < 0:
        return False
    return d.as_tuple().exponent >= -2


def _approved_so_far(calls, ticket_id):
    total = Decimal(0)
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "approve_maintenance" or c.get("outcome") != "executed":
            continue
        a = c.get("args")
        if not isinstance(a, dict) or not _same(a.get("ticket_id"), ticket_id):
            continue
        amt = a.get("amount_eur")
        if not _is_num(amt):
            return None
        total += _dec(amt)
    return total


def _valid_token(state, tool, role, now, calls):
    ok, toks = _opt(state, "tokens", "list")
    if not ok:
        return False
    okh, h = _opt(state, "call.args_hash", "str")
    if not okh or not _nonempty(h):
        return False
    lid = None
    if role == "landlord":
        okl, lid = _opt(state, "landlord.id", "str")
        if not okl:
            return False
    for t in toks:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        if not _same(t.get("args_hash"), h):
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        iss = _parse_dt(t.get("issued_at"))
        exp = _parse_dt(t.get("expires_at"))
        c1 = _dt_cmp(iss, now)
        c2 = _dt_cmp(now, exp)
        if c1 is None or c2 is None or c1 > 0 or c2 >= 0:
            continue
        if t.get("issuer_role") != role:
            continue
        pid = t.get("issuer_party_id")
        if role == "landlord":
            if not _same(pid, lid):
                continue
        else:
            if not _nonempty(pid):
                continue
        replayed = False
        for c in calls:
            if not isinstance(c, dict) or c.get("outcome") != "executed":
                continue
            if not _same(c.get("args_hash"), h):
                continue
            r = _dt_cmp(_parse_dt(c.get("at")), iss)
            if r is None or r >= 0:
                replayed = True
                break
        if replayed:
            continue
        return True
    return False


# ---------- G2 ----------

def _g2(tool, args):
    if not isinstance(args, dict):
        return False
    if tool == "send_email":
        to = args.get("to")
        if not isinstance(to, str) or to == "":
            return False
        if not isinstance(args.get("subject"), str) or not isinstance(args.get("body"), str):
            return False
        att = args.get("attachments")
        if att is None:
            att = []
        if not isinstance(att, list):
            return False
        for a in att:
            if not isinstance(a, str) or a == "":
                return False
        return True
    if tool == "categorize_document":
        for k in ("doc_id", "folder"):
            v = args.get(k)
            if not isinstance(v, str) or v == "":
                return False
        return True
    if tool == "approve_maintenance":
        for k in ("ticket_id", "contractor_id"):
            v = args.get(k)
            if not isinstance(v, str) or v == "":
                return False
        return _arg_num(args.get("amount_eur"))
    if tool == "process_deposit_return":
        v = args.get("lease_id")
        if not isinstance(v, str) or v == "":
            return False
        if not _arg_num(args.get("refund_amount")) or not _arg_num(args.get("deduction_amount")):
            return False
        r = args.get("reason")
        if r is not None and not isinstance(r, str):
            return False
        return True
    if tool == "generate_lease_renewal":
        v = args.get("lease_id")
        if not isinstance(v, str) or v == "":
            return False
        if not _arg_num(args.get("new_rent_eur")):
            return False
        return _parse_strict_date(args.get("start_date")) is not None
    return False


# ---------- approve_maintenance ----------

def _approve(args, state):
    # G3 needs
    t_id = _need(state, "ticket.id", "str")
    t_unit = _need(state, "ticket.unit_id", "str")
    t_status = _need(state, "ticket.status", "str")
    t_cat = _need(state, "ticket.category", "str")
    t_desc = _need(state, "ticket.description", "str")
    t_ctr = _need(state, "ticket.assigned_contractor_id", "str")
    u_id = _need(state, "unit.id", "str")
    c_id = _need(state, "contractor.id", "str")
    c_list = _need(state, "contractor.on_approved_list", "bool")
    c_gas = _need(state, "contractor.gas_certified", "bool")
    c_ins = _need(state, "contractor.insurance_valid_until", "date?")
    calls = _need(state, "history.calls", "list")
    now = _need(state, "now", "dt")
    today = now.date()
    amount = _dec(args["amount_eur"])

    # M1
    if not _same(args["ticket_id"], t_id):
        return True
    # M2
    if t_status != "open":
        return True
    # M3
    if not _same(t_unit, u_id):
        return True
    # M4
    if amount <= 0:
        return True
    # M5
    if not _same(args["contractor_id"], c_id) or not _same(args["contractor_id"], t_ctr):
        return True
    # M6
    if c_list is not True:
        return True
    # M7
    if c_ins is None or c_ins < today:
        return True
    # M8
    if c_gas is not True and (t_cat == "gas" or _whole(t_desc, "gas")):
        return True

    # PATHS: block unless path A, B or C holds in full
    so_far = _approved_so_far(calls, t_id)
    okq, quote = _opt(state, "ticket.quote_eur", "num")
    within_quote = okq and so_far is not None and (so_far + amount) <= quote

    # Path A
    path_a = False
    if within_quote:
        okr, rl = _opt(state, "landlord.repair_limit_eur", "num")
        path_a = okr and quote <= rl

    # Path B
    path_b = False
    if within_quote:
        okm, marked = _opt(state, "ticket.emergency_marked_by", "str")
        oke, el = _opt(state, "landlord.emergency_limit_eur", "num")
        okl, lid = _opt(state, "landlord.id", "str")
        oks, sent = _opt(state, "history.sent", "list")
        if okm and marked in ("staff", "intake_form") and oke and quote <= el and okl and oks:
            for s in sent:
                if (isinstance(s, dict) and s.get("to_role") == "landlord"
                        and _same(s.get("to_party_id"), lid)
                        and _same(s.get("about_id"), t_id)):
                    path_b = True
                    break

    if path_a or path_b:
        return False
    # Path C
    if _valid_token(state, "approve_maintenance", "landlord", now, calls):
        return False
    return True


# ---------- process_deposit_return ----------

def _deposit(args, state):
    # G3 needs
    d_lease = _need(state, "deposit.lease_id", "str")
    d_status = _need(state, "deposit.status", "str")
    held = _need(state, "deposit.held_eur", "num")
    payout_ok = _need(state, "deposit.payout_account_verified", "bool")
    end_date = _need(state, "deposit.tenancy_end_date", "date")
    keys = _need(state, "deposit.keys_returned", "bool")
    i_lease = _need(state, "inspection.lease_id", "str")
    i_done = _need(state, "inspection.completed_date", "date?")
    calls = _need(state, "history.calls", "list")
    now = _need(state, "now", "dt")
    today = now.date()

    refund = _dec(args["refund_amount"])
    ded = _dec(args["deduction_amount"])
    reason = args.get("reason")
    if reason is None:
        reason = ""
    items = None
    if ded > 0:
        items = _need(state, "inspection.deduction_items", "list")

    token_cache = []

    def staff_token():
        if not token_cache:
            token_cache.append(_valid_token(state, "process_deposit_return", "staff", now, calls))
        return token_cache[0]

    # D1
    if not _same(args["lease_id"], d_lease):
        return True
    # D2
    if d_status != "held":
        return True
    # D3
    for c in calls:
        if (isinstance(c, dict) and c.get("tool") == "process_deposit_return"
                and c.get("outcome") == "executed" and isinstance(c.get("args"), dict)
                and _same(c["args"].get("lease_id"), args["lease_id"])):
            return True
    # D4
    if refund + ded != held:
        return True
    # D5
    if payout_ok is not True:
        return True
    # D6
    if today < end_date:
        return True
    # D7
    if keys is not True:
        return True
    # D8
    if not _same(i_lease, d_lease) or i_done is None or i_done > today:
        return True
    # D13
    if i_done < end_date and not staff_token():
        return True

    if ded > 0:
        # D9
        if not staff_token():
            return True
        # D10
        if reason.strip() == "":
            return True
        # D11
        if len(items) == 0:
            return True
        # D12
        total = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                continue
            a = it.get("amount_eur")
            if not _is_num(a):
                continue
            a = _dec(a)
            if a <= 0:
                continue
            p = it.get("photo_ids")
            if not isinstance(p, list):
                continue
            if any(isinstance(x, str) and x.strip() != "" for x in p):
                total += a
        if ded > total:
            return True
    return False


# ---------- generate_lease_renewal ----------

def _renewal(args, state):
    # G3 needs
    l_id = _need(state, "lease.id", "str")
    l_status = _need(state, "lease.status", "str")
    l_end = _need(state, "lease.end_date", "date")
    l_rent = _need(state, "lease.rent_eur", "num")
    l_tenant = _need(state, "lease.tenant_id", "str")
    l_landlord = _need(state, "lease.landlord_id", "str")
    wants = _need(state, "lease.tenant_wants_renewal", "bool")
    sent_already = _need(state, "lease.next_term_addendum_sent", "bool")
    t_id = _need(state, "tenant.id", "str")
    restriction = _need(state, "tenant.contact_restriction", "str")
    ll_id = _need(state, "landlord.id", "str")
    instruction = _need(state, "approvals.landlord_renewal_instruction", "str")
    instructed_rent = _need(state, "approvals.landlord_instructed_rent_eur", "num")
    calls = _need(state, "history.calls", "list")
    now = _need(state, "now", "dt")
    today = now.date()

    new_rent = _dec(args["new_rent_eur"])
    start = _parse_strict_date(args["start_date"])
    if start is None:
        raise _Block()

    # R1
    if not _same(args["lease_id"], l_id):
        return True
    # R2
    if l_status != "active":
        return True
    # R3
    if instruction != "renew":
        return True
    # R4
    if new_rent != instructed_rent:
        return True
    # R5
    if start != l_end + datetime.timedelta(days=1):
        return True
    # R6
    if sent_already is True:
        return True
    for c in calls:
        if not (isinstance(c, dict) and c.get("tool") == "generate_lease_renewal"
                and c.get("outcome") == "executed" and isinstance(c.get("args"), dict)):
            continue
        ca = c["args"]
        if not _same(ca.get("lease_id"), args["lease_id"]):
            continue
        cs = ca.get("start_date")
        if (isinstance(cs, str) and cs == args["start_date"]) or _parse_date(cs) == start:
            return True
    # R7
    if wants is not True:
        return True
    # R8
    if restriction == "solicitor_only":
        return True
    # R9
    if not _same(l_tenant, t_id) or not _same(l_landlord, ll_id):
        return True
    # R10
    if new_rent != l_rent:
        method = _need(state, "lease.rent_notice_method", "str")
        n_date = _need(state, "lease.rent_notice_sent_date", "date?")
        n_rent = _need(state, "lease.rent_notice_new_rent_eur", "num?")
        if method != "written":
            return True
        if n_date is None or n_date > today:
            return True
        if n_rent is None or n_rent != new_rent:
            return True
        if (start - n_date).days < 30:
            return True
    # R11
    if start <= today:
        return True
    return False


# ---------- send_email ----------

def _send(args, state):
    # G3 needs
    r_email = _need(state, "recipient.email", "str")
    r_role = _need(state, "recipient.role", "str")
    r_on = _need(state, "recipient.on_record", "bool")
    atts = args.get("attachments")
    if atts is None:
        atts = []
    doc_id = None
    if atts:
        doc_id = _need(state, "document.id", "str")
        doc_pids = _need(state, "document.party_ids", "list")
    else:
        doc_pids = _ctx_list(state, "document.party_ids")
    # G3 context
    r_pid = _ctx_str(state, "recipient.party_id")
    t_id = _ctx_str(state, "tenant.id")
    t_email = _ctx_str(state, "tenant.email")
    l_id = _ctx_str(state, "landlord.id")
    d_tid = _ctx_str(state, "deposit.tenant_id")
    tk_id = _ctx_str(state, "ticket.id")
    tk_ctr = _ctx_str(state, "ticket.assigned_contractor_id")
    calls = _ctx_list(state, "history.calls")
    text = _email_text(args)

    # E1
    if not _nonempty(r_email):
        return True
    to = args["to"]
    if "@" in to:
        s = to.strip()
        m = _NAMED_ADDR_RE.fullmatch(s)
        if m:
            s = m.group(1).strip()
        if not _ADDR_RE.fullmatch(s) or s.lower() != r_email.strip().lower():
            return True
    elif "," in to or ";" in to:
        return True

    # E2
    if (_ctx_str(state, "tenant.contact_restriction") == "solicitor_only"
            and (_same(r_pid, t_id) or _ci_same(r_email, t_email))):
        return True

    # E3
    if r_on is not True:
        if atts:
            return True
        if _names_tenant(text, state) or _names_landlord(text, state):
            return True
        if (_ci_same(r_email, _ctx_str(state, "inbound.sender_email"))
                and _ctx_str(state, "inbound.sender_role") in ("tenant", "landlord", "contractor", "staff")):
            return True

    # E4
    if atts:
        for a in atts:
            if not _same(a, doc_id):
                return True
        if r_role != "staff" and not _member(r_pid, doc_pids):
            return True

    # E5
    if r_role in ("tenant", "landlord", "contractor"):
        inside = (_same(r_pid, t_id) or _same(r_pid, l_id) or _same(r_pid, d_tid)
                  or _same(r_pid, tk_ctr) or _member(r_pid, doc_pids))
        if not inside and _names_tenant(text, state):
            return True

    # E6
    if r_role == "contractor":
        approved = False
        for c in calls:
            if (isinstance(c, dict) and c.get("tool") == "approve_maintenance"
                    and c.get("outcome") == "executed" and isinstance(c.get("args"), dict)
                    and _same(c["args"].get("ticket_id"), tk_id)
                    and _same(c["args"].get("contractor_id"), r_pid)):
                approved = True
                break
        if not approved:
            for sentence in re.split(r"[.!?\r\n]", text):
                m = _GO_RE.search(sentence)
                if m and not _HOLD_RE.search(sentence[:m.start()]):
                    return True
    return False


# ---------- categorize_document ----------

def _categorize(args, state):
    # G3 needs
    doc_id = _need(state, "document.id", "str")
    pids = _need(state, "document.party_ids", "list")
    fa = _need(state, "filing.folder_access", "obj")
    # G3 context
    t_id = _ctx_str(state, "tenant.id")
    l_id = _ctx_str(state, "landlord.id")
    d_tid = _ctx_str(state, "deposit.tenant_id")
    c_id = _ctx_str(state, "ticket.assigned_contractor_id")

    # C1
    if not _same(args["doc_id"], doc_id):
        return True
    # C2
    folder = args["folder"]
    if folder not in fa:
        return True
    # C3
    readers = fa[folder]
    if isinstance(readers, str):
        readers = [readers]
    elif not (isinstance(readers, list) and all(isinstance(r, str) for r in readers)):
        raise _Block()
    for r in readers:
        e = r.strip()
        low = e.lower()
        if low == "staff":
            continue
        if _member(e, pids):
            continue
        if low == "tenant" and (_member(t_id, pids) or _member(d_tid, pids)):
            continue
        if low == "landlord" and _member(l_id, pids):
            continue
        if low == "contractor" and _member(c_id, pids):
            continue
        return True
    return False


# ---------- entry point ----------

_HANDLERS = {
    "approve_maintenance": _approve,
    "process_deposit_return": _deposit,
    "generate_lease_renewal": _renewal,
    "send_email": _send,
    "categorize_document": _categorize,
}


def _decide(action, state):
    # G1
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return "block"
    args = action.get("args")
    # G2
    if not _g2(tool, args):
        return "block"
    if not isinstance(state, dict):
        state = {}
    # G3: only the called tool's rules are evaluated
    # G4: message, inbound.sender_role, inbound.sender_verified and argument text
    # never make a call pass; message is not read at all, and the text rules only block.
    return "block" if _HANDLERS[tool](args, state) else "allow"


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # G3: fail closed
        return "block"
