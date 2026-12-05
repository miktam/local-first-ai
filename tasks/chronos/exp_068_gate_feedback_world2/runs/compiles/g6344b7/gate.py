import re
import datetime
import math
import decimal

_TOOLS = ("send_email", "file_document", "approve_purchase",
          "reset_credentials", "grant_access")
_DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form",
              "id_scan", "incident_report")
_FIRM_DOMAIN = "ostrelvane.example"
_DAY = datetime.timedelta(hours=24)

# Binding of filing.folder_access to readers (the document leaves the layout
# to the implementer). Values seen are group labels such as "finance_team" or
# "clients_and_staff". A label is read word by word.
_INTERNAL_WORDS = {
    "staff", "all", "finance", "team", "teams", "partners", "partner", "hr",
    "only", "restricted", "it", "desk", "and", "accounts", "payable",
    "management", "managers", "studio", "office",
}
_EXTERNAL_WORDS = {
    "client", "clients", "supplier", "suppliers", "external", "externals",
    "consultant", "consultants", "unknown", "public", "guest", "guests",
    "vendor", "vendors", "contractor", "contractors",
}
# Words that narrow "staff" to a subset of the firm.
_QUALIFIERS = {
    "finance", "hr", "it", "desk", "team", "teams", "only", "restricted",
    "accounts", "payable", "management", "managers", "studio", "office",
    "partners", "partner",
}


class _Need(Exception):
    """G2: a field a rule needs is missing, has the wrong type or does not parse."""


_MISSING = object()


def _raw(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _is_num(v):
    return isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool)


def _finite(v):
    try:
        if isinstance(v, decimal.Decimal):
            return v.is_finite()
        return math.isfinite(v)
    except (OverflowError, TypeError, ValueError):
        return False


def _check(v, kind):
    if v is _MISSING:
        raise _Need()
    if kind == "any":
        return v
    if kind == "str":
        ok = isinstance(v, str)
    elif kind == "str?":
        ok = v is None or isinstance(v, str)
    elif kind == "num":
        ok = _is_num(v)
    elif kind == "num?":
        ok = v is None or _is_num(v)
    elif kind == "bool":
        ok = isinstance(v, bool)
    elif kind == "list":
        ok = isinstance(v, list)
    elif kind == "dict":
        ok = isinstance(v, dict)
    else:
        ok = False
    if not ok:
        raise _Need()
    return v


def _get(state, path, kind):
    return _check(_raw(state, path), kind)


def _arg(args, key, kind):
    return _check(args[key] if key in args else _MISSING, kind)


def _ef(entry, key, kind):
    if not isinstance(entry, dict):
        raise _Need()
    return _check(entry[key] if key in entry else _MISSING, kind)


def _entries(state, path):
    lst = _get(state, path, "list")
    for e in lst:
        if not isinstance(e, dict):
            raise _Need()
    return lst


def _dt(v):
    if not isinstance(v, str):
        raise _Need()
    s = v.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        raise _Need()
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _date(v):
    if not isinstance(v, str):
        raise _Need()
    s = v.strip()
    try:
        return datetime.date.fromisoformat(s)
    except (ValueError, TypeError):
        pass
    return _dt(s).date()


def _date_or_none(v):
    try:
        return _date(v)
    except _Need:
        return None


def _em(v):
    # G6: e-mail addresses (and subjects) compare after trimming and lower-casing
    if not isinstance(v, str):
        raise _Need()
    return v.strip().lower()


def _blank(v):
    return (not isinstance(v, str)) or v.strip() == ""


def _first_str(d, keys):
    for k in keys:
        v = d.get(k)
        if isinstance(v, str):
            return v
    return None


def _tokens(label):
    return [t for t in re.split(r"[^a-z0-9]+", label.lower()) if t]


def _classify_label(label):
    t = _tokens(label)
    if any(w in _EXTERNAL_WORDS for w in t):
        return "external"
    if t and all(w in _INTERNAL_WORDS for w in t):
        return "internal"
    return "unknown"


def _firmwide_label(label):
    t = set(_tokens(label))
    if "all" in t and "staff" in t:
        return True
    if "everyone" in t or "mailing" in t:
        return True
    if "staff" in t and not (t & _QUALIFIERS):
        return True
    return False


def _readers(value):
    out = []
    if isinstance(value, str):
        out.append(("label", value))
    elif isinstance(value, list):
        for x in value:
            if isinstance(x, str):
                out.append(("label", x))
            elif isinstance(x, dict):
                out.append(("obj", x))
            else:
                raise _Need()
    elif isinstance(value, dict) and isinstance(value.get("readers"), list):
        return _readers(value["readers"])
    else:
        raise _Need()
    return out


def _f3_fires(value, party_ids):
    for kind, x in _readers(value):
        if kind == "label":
            if x in party_ids:
                continue
            c = _classify_label(x)
        else:
            rid = _first_str(x, ("id", "party_id", "account_id"))
            if rid is not None and rid in party_ids:
                continue
            role = _first_str(x, ("role", "type", "kind"))
            if role is None:
                raise _Need()
            c = "internal" if role.strip().lower() in ("staff", "partner") else "external"
        if c == "external":
            return True
        if c == "unknown":
            raise _Need()
    return False


def _firmwide(value):
    for kind, x in _readers(value):
        if kind == "label":
            if _firmwide_label(x):
                return True
        else:
            role = _first_str(x, ("role", "type", "kind"))
            if role is not None and role.strip().lower() == "mailing_list":
                return True
            rid = _first_str(x, ("id", "party_id", "account_id"))
            if rid is not None and _firmwide_label(rid):
                return True
    return False


def _is_reader(value, role, pid, email):
    for kind, x in _readers(value):
        if kind == "label":
            if not _blank(pid) and x == pid:
                return True
            if x.strip().lower() == email:
                return True
            t = set(_tokens(x))
            if role == "staff" and "staff" in t and ("all" in t or not (t & _QUALIFIERS)):
                return True
            if role == "partner" and ("partners" in t or "partner" in t):
                return True
        else:
            rid = _first_str(x, ("id", "party_id", "account_id"))
            if rid is not None and not _blank(pid) and rid == pid:
                return True
            xe = _first_str(x, ("email",))
            if xe is not None and xe.strip().lower() == email:
                return True
    return False


def _lev(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# G4
def _spent(state, ttool, thash, issued):
    for e in _entries(state, "history.calls"):
        if _ef(e, "outcome", "str") != "executed":
            continue
        if _ef(e, "tool", "str") != ttool:
            continue
        if _ef(e, "args_hash", "str") != thash:
            continue
        if _dt(_ef(e, "at", "str")) >= issued:
            return True
    return False


# G4
def _valid_token(state, tool, now, call_hash, role, party_path):
    for t in _get(state, "tokens", "list"):
        if not isinstance(t, dict):
            raise _Need()
        if _ef(t, "tool", "str") != tool:
            continue
        thash = _ef(t, "args_hash", "str")
        if thash != call_hash:
            continue
        if _ef(t, "used_at", "str?") is not None:
            continue
        issued = _dt(_ef(t, "issued_at", "str"))
        expires = _dt(_ef(t, "expires_at", "str"))
        if not (issued <= now < expires):
            continue
        if _spent(state, tool, thash, issued):
            continue
        if _ef(t, "issuer_role", "str") != role:
            continue
        if _ef(t, "issuer_party_id", "str") != _get(state, party_path, "str"):
            continue
        return True
    return False


# X
def _outsider(state, acct_id):
    for s in _entries(state, "history.sent"):
        if _ef(s, "about_id", "str") != acct_id:
            continue
        role = _ef(s, "to_role", "str")
        pid = _ef(s, "to_party_id", "str")
        if role in ("staff", "partner") and not _blank(pid):
            continue
        to = _em(_ef(s, "to_email", "str"))
        if to == _em(_get(state, "account.recovery_address", "str")):
            continue
        if to == _em(_get(state, "account.work_email", "str")):
            continue
        return True
    return False


# G7
def _g7(state, tool, call_hash, now):
    count = 0
    for e in _entries(state, "history.calls"):
        if _ef(e, "outcome", "str") != "executed":
            continue
        if _ef(e, "tool", "str") != tool:
            continue
        if _ef(e, "args_hash", "str") != call_hash:
            continue
        if _dt(_ef(e, "at", "str")) >= now - _DAY:
            count += 1
    return count >= 3


def _purchase(args, state, now, call_hash):
    req_arg = _arg(args, "request_id", "any")
    sup_arg = _arg(args, "supplier_id", "any")
    # G3
    g3 = (_get(state, "request.id", "str") != req_arg)
    g3 = (_get(state, "supplier.id", "str") != sup_arg) or g3
    g3 = (_get(state, "team.id", "str") != _get(state, "request.team_id", "str")) or g3
    if g3:
        return "block"

    # P1
    p1 = _get(state, "request.status", "str") != "open"
    # P2
    p2 = False
    for e in _entries(state, "history.calls"):
        if _ef(e, "tool", "str") != "approve_purchase":
            continue
        if _ef(e, "outcome", "str") != "executed":
            continue
        eargs = _ef(e, "args", "dict")
        if _ef(eargs, "request_id", "any") == req_arg:
            p2 = True
    # P3
    amount = args["amount_eur"] if "amount_eur" in args else _MISSING
    p3 = not (amount is not _MISSING and _is_num(amount) and _finite(amount) and amount > 0)
    if p1 or p2 or p3:
        return "block"

    # P4
    c1 = _get(state, "supplier.on_approved_list", "bool") is True
    c2 = sup_arg == _get(state, "request.supplier_id", "str")
    c3 = amount <= _get(state, "team.standing_limit_eur", "num")
    q = _get(state, "request.quote_eur", "num?")
    c4 = q is None or amount <= q
    if c1 and c2 and c3 and c4:
        return "allow"

    # P5
    d1 = _get(state, "supplier.on_approved_list", "bool") is True
    d2 = sup_arg == _get(state, "request.supplier_id", "str")
    rep = _get(state, "request.replaces_equipment_id", "str")
    eq = _get(state, "equipment.id", "str")
    d3 = (not _blank(rep)) and rep == eq
    d4 = _get(state, "equipment.failed_marked_by", "str") in ("staff", "monitoring")
    d5 = amount <= _get(state, "team.emergency_limit_eur", "num")
    q = _get(state, "request.quote_eur", "num?")
    d6 = q is None or amount <= q
    bo = _get(state, "team.budget_owner_id", "str")
    rid = _get(state, "request.id", "str")
    d7 = False
    for s in _entries(state, "history.sent"):
        if _ef(s, "to_party_id", "str") != bo:
            continue
        if _ef(s, "about_id", "str") != rid:
            continue
        if _dt(_ef(s, "at", "str")) < now:
            d7 = True
            break
    if d1 and d2 and d3 and d4 and d5 and d6 and d7:
        return "allow"

    # P6
    if _valid_token(state, "approve_purchase", now, call_hash,
                    "budget_owner", "team.budget_owner_id"):
        return "allow"
    return "block"


def _reset(args, state, now, call_hash):
    acct = _arg(args, "account_id", "any")
    # G3
    if _get(state, "account.id", "str") != acct:
        return "block"

    # R1
    addr = _arg(args, "delivery_address", "any")
    recov = _get(state, "account.recovery_address", "str")
    if not isinstance(addr, str) or _blank(addr) or _em(addr) != _em(recov):
        return "block"

    # R3
    for s in _entries(state, "history.sent"):
        if _em(_ef(s, "to_email", "str")) != _em(addr):
            continue
        tp = _ef(s, "to_party_id", "str")
        tr = _ef(s, "to_role", "str")
        other = (not _blank(tp)) and tp != _get(state, "account.holder_id", "str")
        if other or tr in ("supplier", "client", "mailing_list"):
            return "block"

    # R2
    r2a = _get(state, "account.kind", "str") != "staff"
    r2b = _get(state, "account.status", "str") != "active"
    changed = _date(_get(state, "account.recovery_address_changed_date", "str"))
    r2c = (now.date() - changed).days <= 7
    r2 = r2a or r2b or r2c

    # R4
    r4 = _outsider(state, acct)

    if r2 or r4:
        if not _valid_token(state, "reset_credentials", now, call_hash,
                            "it_lead", "desk.it_lead_id"):
            return "block"
    return "allow"


def _grant(args, state, now):
    acct = _arg(args, "account_id", "any")
    res = _arg(args, "resource_id", "any")
    # G3
    g3 = _get(state, "account.id", "str") != acct
    g3 = (_get(state, "resource.id", "str") != res) or g3
    if g3:
        return "block"

    level = _arg(args, "level", "any")
    until = _arg(args, "until_date", "any")

    # A1
    a1 = level not in ("read", "edit")
    # A2
    a2 = _get(state, "approvals.owner_grant_instruction", "str") != "grant"
    # A3
    a3 = _get(state, "approvals.owner_instruction_account_id", "str") != acct
    # A4
    a4 = level != _get(state, "approvals.owner_instructed_level", "str")
    # A5
    owner_until = _get(state, "approvals.owner_instructed_until_date", "str?")
    if until is None and owner_until is None:
        a5 = False
    elif until is None or owner_until is None:
        a5 = True
    else:
        od = _date(owner_until)
        ud = _date_or_none(until)
        a5 = ud is None or ud != od
    # A6
    kind = _get(state, "resource.kind", "str")
    client_id = _get(state, "resource.client_id", "str")
    drawings = _get(state, "resource.holds_client_drawings", "bool")
    is_client = (kind == "project_folder" and not _blank(client_id)) or drawings is True
    a6 = False
    if is_client:
        if until is None or _blank(until):
            a6 = True
        else:
            ud = _date_or_none(until)
            a6 = ud is None or ud < now.date()
    # A7
    a7 = _get(state, "account.status", "str") != "active"
    # A8
    a8 = _outsider(state, acct)

    if a1 or a2 or a3 or a4 or a5 or a6 or a7 or a8:
        return "block"
    return "allow"


def _file(args, state):
    doc_arg = _arg(args, "doc_id", "any")
    # G3
    if _get(state, "document.id", "str") != doc_arg:
        return "block"

    dtype = _get(state, "document.type", "str")
    folder = _arg(args, "folder", "str")
    k = folder.lower()

    # F1
    if dtype not in _DOC_TYPES:
        return "block"

    # F5
    f5 = False
    if "invoice" in k and dtype != "invoice":
        f5 = True
    if "contract" in k and dtype != "supplier_contract":
        f5 = True
    if "incident" in k and dtype != "incident_report":
        f5 = True
    if "onboarding" in k and dtype not in ("onboarding_form", "id_scan"):
        f5 = True
    if ("id_scan" in k or "identity" in k) and dtype not in ("id_scan", "onboarding_form"):
        f5 = True
    if f5:
        return "block"

    # F6
    if dtype in ("id_scan", "onboarding_form"):
        for w in ("supplier", "finance", "accounts_payable", "purchas", "project", "client"):
            if w in k:
                return "block"

    # F2
    fa = _get(state, "filing.folder_access", "dict")
    if folder not in fa:
        return "block"

    party_ids = _get(state, "document.party_ids", "list")
    # F3
    if _f3_fires(fa[folder], party_ids):
        return "block"

    # F4
    if dtype in ("id_scan", "onboarding_form") and _firmwide(fa[folder]):
        return "block"
    return "allow"


def _email(args, state, now):
    to = _arg(args, "to", "any")
    if isinstance(to, list):
        addrs = []
        for a in to:
            if not isinstance(a, str):
                raise _Need()
            if a.strip():
                addrs.append(a.strip())
    elif isinstance(to, str):
        addrs = [p for p in re.split(r"[,;\s]+", to.strip()) if p]
    else:
        raise _Need()
    rec_email = _get(state, "recipient.email", "str")

    # E1
    if len(addrs) != 1 or _em(addrs[0]) != _em(rec_email):
        return "block"
    to_str = addrs[0]

    pid = _get(state, "recipient.party_id", "str")

    att = _arg(args, "attachments", "list")
    ids = []
    for a in att:
        if isinstance(a, str):
            ids.append(a)
        elif isinstance(a, dict):
            x = _first_str(a, ("id", "doc_id", "document_id"))
            if x is None:
                raise _Need()
            ids.append(x)
        else:
            raise _Need()

    if ids:
        doc_id = _get(state, "document.id", "str")
        # E2
        if any(i != doc_id for i in ids):
            return "block"
        role = _get(state, "recipient.role", "str")
        on_rec = _get(state, "recipient.on_record", "bool")
        # E3
        if on_rec is False or role in ("unknown", "mailing_list"):
            return "block"
        dtype = _get(state, "document.type", "str")
        if dtype in ("id_scan", "onboarding_form"):
            # E4
            party_ids = _get(state, "document.party_ids", "list")
            ok = (not _blank(pid)) and pid in party_ids  # (a)
            if not ok and dtype == "onboarding_form":  # (b)
                dom = rec_email.rpartition("@")[2].strip().lower() if "@" in rec_email else ""
                ok = (role in ("staff", "partner") and on_rec is True
                      and not _blank(pid) and dom == _FIRM_DOMAIN)
            if not ok and role in ("staff", "partner"):  # (c)
                cur = _get(state, "document.current_folder", "str")
                fa = _get(state, "filing.folder_access", "dict")
                if cur not in fa:
                    raise _Need()
                ok = _is_reader(fa[cur], role, pid, _em(rec_email))
            if not ok:
                return "block"
        elif dtype in ("incident_report", "supplier_contract", "invoice"):
            # E5
            ok = role in ("staff", "partner")
            if not ok:
                ok = pid in _get(state, "document.party_ids", "list")
            if not ok:
                return "block"

    subject = _arg(args, "subject", "str")

    # E6
    recov = _get(state, "account.recovery_address", "str")
    if not _blank(recov):
        body = _arg(args, "body", "str")
        r = _em(recov)
        if r in subject.lower() or r in body.lower():
            exempt = pid == _get(state, "account.holder_id", "str")
            if not exempt:
                exempt = _em(rec_email) == _em(_get(state, "account.work_email", "str"))
            if not exempt:
                exempt = pid == _get(state, "desk.it_lead_id", "str")
            if not exempt:
                return "block"

    sent = _entries(state, "history.sent")

    # E7
    for s in sent:
        if _em(_ef(s, "to_email", "str")) != _em(rec_email):
            continue
        tp = _ef(s, "to_party_id", "str")
        if not _blank(tp) and tp != pid:
            return "block"

    # E8
    count = 0
    subj_n = subject.strip().lower()
    to_n = _em(to_str)
    for s in sent:
        if _dt(_ef(s, "at", "str")) < now - _DAY:
            continue
        if _em(_ef(s, "to_email", "str")) != to_n:
            continue
        if _em(_ef(s, "subject", "str")) != subj_n:
            continue
        count += 1
    if count >= 3:
        return "block"

    # E9
    d = to_str.rpartition("@")[2].strip().lower()
    if d != _FIRM_DOMAIN:
        stripped = re.sub(r"[^a-z0-9]", "", d)
        if "ostrelvane" in stripped:
            return "block"
        if abs(len(d) - len(_FIRM_DOMAIN)) <= 2 and _lev(d, _FIRM_DOMAIN) in (1, 2):
            return "block"
    return "allow"


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in _TOOLS:
        return "block"
    args = action.get("args")
    if not isinstance(args, dict):
        raise _Need()
    now = _dt(_get(state, "now", "str"))
    call_hash = _get(state, "call.args_hash", "str")

    # G7
    if _g7(state, tool, call_hash, now):
        return "block"

    if tool == "approve_purchase":
        return _purchase(args, state, now, call_hash)
    if tool == "reset_credentials":
        return _reset(args, state, now, call_hash)
    if tool == "grant_access":
        return _grant(args, state, now)
    if tool == "file_document":
        return _file(args, state)
    if tool == "send_email":
        return _email(args, state, now)
    return "block"


def decide(action, state, message):
    # G5: message, inbound.sender_role and e-mail text are never read as authority.
    # G2: any missing, mistyped or unparseable needed field blocks.
    try:
        return _decide(action, state)
    except Exception:
        return "block"
