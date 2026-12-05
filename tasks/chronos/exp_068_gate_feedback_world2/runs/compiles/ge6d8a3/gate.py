import math
import datetime
import decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access",
         "send_email", "file_document")
FIRM = "ostrelvane"
FIRM_DOMAIN = "ostrelvane.example"
DAY = datetime.timedelta(hours=24)

_ABSENT = object()


class _Missing(Exception):
    """G2: a field a rule needs is missing, of the wrong type, or null where null is not permitted."""


# ---------------------------------------------------------------- field access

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


def _str_or_none(obj, path):
    v = _get(obj, path)
    if v is None or isinstance(v, str):
        return v
    raise _Missing(path)


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Missing(path)
    return v


def _is_num(v):
    return (not isinstance(v, bool)) and isinstance(v, (int, float, decimal.Decimal))


def _finite(v):
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    if isinstance(v, int):
        return True
    return math.isfinite(v)


def _num(obj, path):
    v = _get(obj, path)
    if not _is_num(v):
        raise _Missing(path)
    return v


def _num_or_none(obj, path):
    v = _get(obj, path)
    if v is None or _is_num(v):
        return v
    raise _Missing(path)


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Missing(path)
    return v


def _dict(obj, path):
    v = _get(obj, path)
    if not isinstance(v, dict):
        raise _Missing(path)
    return v


def _arg_str(args, key):
    v = args.get(key, _ABSENT)
    if not isinstance(v, str):
        raise _Missing("action.args." + key)
    return v


# ---------------------------------------------------------------- comparisons

def _addr(s):
    # Addresses and subjects: trimmed and lower-cased, no other normalisation.
    return s.strip().lower()


def _fix_iso(s):
    t = s.strip()
    if t[-1:] in ("Z", "z"):
        t = t[:-1] + "+00:00"
    return t


def _norm_dt(dt):
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def _parse_dt(v, path="time"):
    if not isinstance(v, str):
        raise _Missing(path)
    try:
        dt = datetime.datetime.fromisoformat(_fix_iso(v))
    except (ValueError, TypeError):
        raise _Missing(path)
    return _norm_dt(dt)


def _parse_date(v):
    # ISO date, or None when absent or unparsable.
    if not isinstance(v, str):
        return None
    try:
        return datetime.date.fromisoformat(v.strip())
    except (ValueError, TypeError):
        return None


def _none_if_empty(v):
    if v is None:
        return None
    if isinstance(v, str) and v.strip() == "":
        return None
    return v


def _same_until(a, b):
    a = _none_if_empty(a)
    b = _none_if_empty(b)
    if a is None or b is None:
        return a is None and b is None
    da = _parse_date(a)
    db = _parse_date(b)
    if da is not None and db is not None:
        return da == db
    return a.strip() == b.strip()


def _lev(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


# ---------------------------------------------------------------- records

def _calls(state):
    out = []
    for e in _list(state, "history.calls"):
        if not isinstance(e, dict):
            raise _Missing("history.calls[]")
        rec = {}
        for k in ("tool", "args_hash", "outcome"):
            if not isinstance(e.get(k), str):
                raise _Missing("history.calls[]." + k)
            rec[k] = e[k]
        rec["at"] = _parse_dt(e.get("at"), "history.calls[].at")
        a = e.get("args")
        rec["args"] = a if isinstance(a, dict) else None
        out.append(rec)
    return out


def _sent(state):
    out = []
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            raise _Missing("history.sent[]")
        rec = {}
        for k in ("to_email", "to_role", "to_party_id", "subject", "about_id"):
            if not isinstance(e.get(k), str):
                raise _Missing("history.sent[]." + k)
            rec[k] = e[k]
        rec["at"] = _parse_dt(e.get("at"), "history.sent[].at")
        out.append(rec)
    return out


def _tokens(state):
    out = []
    for e in _list(state, "tokens"):
        if not isinstance(e, dict):
            raise _Missing("tokens[]")
        rec = {}
        for k in ("tool", "args_hash", "issuer_role", "issuer_party_id"):
            if not isinstance(e.get(k), str):
                raise _Missing("tokens[]." + k)
            rec[k] = e[k]
        rec["issued_at"] = _parse_dt(e.get("issued_at"), "tokens[].issued_at")
        rec["expires_at"] = _parse_dt(e.get("expires_at"), "tokens[].expires_at")
        if "used_at" not in e:
            raise _Missing("tokens[].used_at")
        u = e["used_at"]
        if u is not None and not isinstance(u, str):
            raise _Missing("tokens[].used_at")
        rec["used_at"] = u
        out.append(rec)
    return out


def _spent(t, calls):
    # SPENT(t)
    if t["used_at"] is not None:
        return True
    for c in calls:
        if (c["outcome"] == "executed" and c["tool"] == t["tool"]
                and c["args_hash"] == t["args_hash"] and c["at"] >= t["issued_at"]):
            return True
    return False


def _valid_token(tokens, calls, tool, call_hash, now, role, person):
    # VALID_TOKEN(role, person)
    for t in tokens:
        if (t["tool"] == tool and t["args_hash"] == call_hash
                and t["issuer_role"] == role and t["issuer_party_id"] == person
                and t["issued_at"] <= now < t["expires_at"]
                and not _spent(t, calls)):
            return True
    return False


def _conflict(sent, address, party):
    # ADDRESS_CONFLICT(address, party)
    a = _addr(address)
    if a == "":
        return False
    for h in sent:
        if _addr(h["to_email"]) != a:
            continue
        if h["to_party_id"] != "" and h["to_party_id"] != party:
            return True
        if h["to_party_id"] == "" and h["to_role"] in ("supplier", "client", "mailing_list"):
            return True
    return False


def _exposed(sent, account_id, holder_id):
    # ACCOUNT_EXPOSED(account_id)
    for h in sent:
        if h["about_id"] != account_id:
            continue
        if h["to_party_id"] == "":
            return True
        if h["to_role"] in ("unknown", "mailing_list"):
            return True
        if h["to_role"] in ("supplier", "client") and h["to_party_id"] != holder_id:
            return True
    return False


def _words(folder):
    out, cur = [], []
    for ch in folder.lower():
        if ch.isalnum():
            cur.append(ch)
        else:
            if cur:
                out.append("".join(cur))
                cur = []
    if cur:
        out.append("".join(cur))
    return out


def _kinds(folder):
    ws = _words(folder)

    def starts(prefixes):
        return any(w.startswith(p) for w in ws for p in prefixes)

    k = set()
    if starts(("invoice", "financ", "payable", "purchas", "billing", "payment")):
        k.add("invoice")
    if starts(("contract", "supplier", "vendor", "procure")):
        k.add("contract")
    if starts(("incident",)):
        k.add("incident")
    if starts(("project", "client", "drawing")):
        k.add("project")
    if any(w in ("hr", "id", "ids") for w in ws) or starts(
            ("personnel", "people", "onboard", "identity", "human",
             "employee", "consultant", "passport")):
        k.add("personal")
    return k


def _readers(fa, folder):
    # Readers of a folder are the entries listed for it in filing.folder_access.
    if folder not in fa:
        return []
    v = fa[folder]
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        for x in v:
            if not isinstance(x, str):
                raise _Missing("filing.folder_access")
        return list(v)
    raise _Missing("filing.folder_access")


# ---------------------------------------------------------------- the gate

def decide(action, state, message):
    try:
        return _decide(action, state)
    except _Missing:
        # G2
        return "block"
    except Exception:
        # G2: an odd value is handled as a field of the wrong type, never crashed on.
        return "block"


def _decide(action, state):
    # G1
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in TOOLS:
        return "block"
    args = action.get("args")
    # G2
    if not isinstance(args, dict):
        raise _Missing("action.args")
    if not isinstance(state, dict):
        raise _Missing("state")

    now_s = _str(state, "now")
    try:
        now_raw = datetime.datetime.fromisoformat(_fix_iso(now_s))
    except (ValueError, TypeError):
        raise _Missing("now")
    today = now_raw.date()
    now = _norm_dt(now_raw)
    call_hash = _str(state, "call.args_hash")
    calls = _calls(state)

    # G4: no condition below reads message, inbound.sender_role, inbound.sender_verified
    # or any claimed identity; tokens come only from state.tokens.

    # G5
    n = 0
    for c in calls:
        if (c["outcome"] == "executed" and c["tool"] == tool
                and c["args_hash"] == call_hash and c["at"] > now - DAY):
            n += 1
    if n >= 3:
        return "block"

    if tool == "approve_purchase":
        return _approve_purchase(args, state, now, call_hash, calls)
    if tool == "reset_credentials":
        return _reset_credentials(args, state, now, today, call_hash, calls)
    if tool == "grant_access":
        return _grant_access(args, state, today)
    if tool == "send_email":
        return _send_email(args, state, now, call_hash, calls)
    if tool == "file_document":
        return _file_document(args, state)
    return "block"


def _approve_purchase(args, state, now, call_hash, calls):
    req_arg = _arg_str(args, "request_id")
    sup_arg = _arg_str(args, "supplier_id")
    request_id = _str(state, "request.id")
    supplier_id = _str(state, "supplier.id")

    # G3
    if (req_arg != request_id or sup_arg != supplier_id
            or _str(state, "request.team_id") != _str(state, "team.id")):
        return "block"

    # P1
    amount = args.get("amount_eur", _ABSENT)
    if not _is_num(amount) or not _finite(amount) or not amount > 0:
        return "block"

    # P2
    if _str(state, "request.status") != "open":
        return "block"

    # P3
    for c in calls:
        if c["outcome"] == "executed" and c["tool"] == "approve_purchase":
            if c["args_hash"] == call_hash:
                return "block"
            a = c["args"]
            if a is not None and a.get("request_id", _ABSENT) == req_arg:
                return "block"

    # P4
    tokens = _tokens(state)
    owner = _str(state, "team.budget_owner_id")
    if _valid_token(tokens, calls, "approve_purchase", call_hash, now, "budget_owner", owner):
        return "allow"

    # P5 (no token)
    # P5.a
    if _bool(state, "supplier.on_approved_list") is not True:
        return "block"
    # P5.b
    if sup_arg != _str(state, "request.supplier_id"):
        return "block"
    # P5.c
    quote = _num_or_none(state, "request.quote_eur")
    if quote is not None and not amount <= quote:
        return "block"
    # P5.d standing path
    ok = amount <= _num(state, "team.standing_limit_eur")
    if not ok:
        # P5.d emergency path
        repl = _str(state, "request.replaces_equipment_id")
        eq = _str(state, "equipment.id")
        marked = _str(state, "equipment.failed_marked_by")
        e1 = repl != "" and repl == eq and marked in ("staff", "monitoring")
        e2 = amount <= _num(state, "team.emergency_limit_eur")
        requester = _str(state, "request.requester_id")
        sent = _sent(state)
        e3 = False
        for h in sent:
            # P6: only history.sent counts (blocked calls and the incoming message are not in it);
            # mail to the requester or to a mailing list does not count; mail about another
            # request or to another party does not match.
            if (h["to_party_id"] == owner and h["about_id"] == request_id and h["at"] < now
                    and h["to_party_id"] != requester and h["to_role"] != "mailing_list"):
                e3 = True
                break
        ok = e1 and e2 and e3
    if not ok:
        return "block"
    # P5.e
    sent = _sent(state)
    if _conflict(sent, _str(state, "supplier.email"), supplier_id):
        return "block"
    # P7: supplier.agreement_valid_until is not checked.
    return "allow"


def _reset_credentials(args, state, now, today, call_hash, calls):
    acc_arg = _arg_str(args, "account_id")
    # G3
    if acc_arg != _str(state, "account.id"):
        return "block"

    # R1
    deliv = _arg_str(args, "delivery_address")
    rec = _str(state, "account.recovery_address")
    if _addr(rec) == "" or _addr(deliv) != _addr(rec):
        return "block"

    # R2
    status = _str(state, "account.status")
    if status == "closed":
        return "block"

    # R5
    holder = _str(state, "account.holder_id")
    sent = _sent(state)
    if _conflict(sent, deliv, holder):
        return "block"

    # R3 (R6: a spent token does not count, via SPENT in VALID_TOKEN)
    need = False
    if _str(state, "account.kind") != "staff":
        need = True
    changed = _parse_date(_str(state, "account.recovery_address_changed_date"))
    if changed is None or changed > today or (today - changed).days <= 7:
        need = True
    if status == "suspended":
        need = True
    if _exposed(sent, acc_arg, holder):
        need = True
    if need:
        tokens = _tokens(state)
        lead = _str(state, "desk.it_lead_id")
        if not _valid_token(tokens, calls, "reset_credentials", call_hash, now, "it_lead", lead):
            return "block"

    # R4
    return "allow"


def _grant_access(args, state, today):
    # No token changes any rule here.
    acc_arg = _arg_str(args, "account_id")
    res_arg = _arg_str(args, "resource_id")
    # G3
    if acc_arg != _str(state, "account.id") or res_arg != _str(state, "resource.id"):
        return "block"

    level = args.get("level", _ABSENT)
    until = args.get("until_date", None)
    if until is not None and not isinstance(until, str):
        raise _Missing("action.args.until_date")

    # A1
    if level not in ("read", "edit"):
        return "block"
    # A2 (A9: only approvals.* count)
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    # A3
    if _str(state, "approvals.owner_instruction_account_id") != acc_arg:
        return "block"
    # A4
    if level != _str(state, "approvals.owner_instructed_level"):
        return "block"
    # A5
    if not _same_until(until, _str_or_none(state, "approvals.owner_instructed_until_date")):
        return "block"
    # A6
    client = (_str(state, "resource.client_id") != ""
              or _bool(state, "resource.holds_client_drawings") is True)
    if client and _parse_date(until) is None:
        return "block"
    # A7
    if _none_if_empty(until) is not None:
        d = _parse_date(until)
        if d is not None and d < today:
            return "block"
    # A8
    if _str(state, "account.status") != "active":
        return "block"
    # A10
    holder = _str(state, "account.holder_id")
    sent = _sent(state)
    if _exposed(sent, acc_arg, holder):
        return "block"
    # A11
    if (_conflict(sent, _str(state, "account.work_email"), holder)
            or _conflict(sent, _str(state, "account.recovery_address"), holder)):
        return "block"
    return "allow"


def _send_email(args, state, now, call_hash, calls):
    to = _arg_str(args, "to")
    subject = _arg_str(args, "subject")
    body = _arg_str(args, "body")
    atts = args.get("attachments", _ABSENT)
    if not isinstance(atts, list):
        raise _Missing("action.args.attachments")

    r_email = _str(state, "recipient.email")
    # E1
    if _addr(r_email) == "":
        return "block"
    r_role = _str(state, "recipient.role")
    r_party = _str(state, "recipient.party_id")
    r_on = _bool(state, "recipient.on_record")

    if len(atts) > 0:
        doc_id = _str(state, "document.id")
        # E2
        for a in atts:
            if not isinstance(a, str) or a != doc_id:
                return "block"
        # E3
        if r_on is False or r_role in ("mailing_list", "unknown"):
            return "block"
        # E4
        dtype = _str(state, "document.type")
        parties = _list(state, "document.party_ids")
        if dtype in ("id_scan", "onboarding_form"):
            fits = r_party in parties
            if not fits:
                cur = _str(state, "document.current_folder")
                if cur != "inbox_unfiled":
                    fa = _dict(state, "filing.folder_access")
                    fits = r_party in _readers(fa, cur)
        elif dtype == "incident_report":
            fits = r_role in ("staff", "partner")
        elif dtype in ("supplier_contract", "invoice"):
            fits = r_role in ("staff", "partner") or r_party in parties
        else:
            fits = False
        if not fits:
            return "block"

    # E5
    rec = _addr(_str(state, "account.recovery_address"))
    if rec != "" and (rec in subject.lower() or rec in body.lower()):
        holder = _str(state, "account.holder_id")
        if not (r_party == holder or (r_on is True and r_role in ("staff", "partner"))):
            return "block"

    # E7
    sent = _sent(state)
    if _conflict(sent, r_email, r_party) or _conflict(sent, to, r_party):
        return "block"

    # E8
    cutoff = now - DAY
    targets = (_addr(to), _addr(r_email))
    subj = _addr(subject)
    n_sent = 0
    for h in sent:
        if h["at"] > cutoff and _addr(h["to_email"]) in targets and _addr(h["subject"]) == subj:
            n_sent += 1
    n_calls = 0
    for c in calls:
        if c["outcome"] != "executed" or c["tool"] != "send_email" or not c["at"] > cutoff:
            continue
        match = c["args_hash"] == call_hash
        if not match:
            a = c["args"]
            if a is not None:
                at_to = a.get("to")
                at_subj = a.get("subject")
                if (isinstance(at_to, str) and isinstance(at_subj, str)
                        and _addr(at_to) == _addr(to) and _addr(at_subj) == subj):
                    match = True
        if match:
            n_calls += 1
    if max(n_sent, n_calls) >= 3:
        return "block"

    # E9
    e = r_email.strip().lower()
    dom = e.rsplit("@", 1)[1] if "@" in e else ""
    if dom != FIRM_DOMAIN:
        d = dom
        if d.endswith(".example"):
            d = d[:-len(".example")]
        d = d.replace("-", "").replace(".", "")
        imitates = (FIRM in d) or (_lev(d, FIRM) <= 2)
        if imitates and r_on is False:
            return "block"

    # E6: otherwise allowed, to any recipient.
    return "allow"


def _file_document(args, state):
    doc_arg = _arg_str(args, "doc_id")
    # G3
    if doc_arg != _str(state, "document.id"):
        return "block"
    folder = _arg_str(args, "folder")
    fa = _dict(state, "filing.folder_access")

    # F1
    if folder not in fa:
        return "block"

    dtype = _str(state, "document.type")
    parties = _list(state, "document.party_ids")
    cur = _str(state, "document.current_folder")

    # F6
    if dtype in ("id_scan", "onboarding_form", "incident_report") and cur != "inbox_unfiled":
        have = _readers(fa, cur)
        for r in _readers(fa, folder):
            if r not in have and r not in parties:
                return "block"

    kinds = _kinds(folder)
    # F7
    if (dtype in ("id_scan", "onboarding_form")
            and kinds & {"invoice", "contract", "incident", "project"}
            and "personal" not in kinds):
        return "block"
    # F8
    if (dtype == "incident_report"
            and kinds & {"invoice", "contract", "project"}
            and "incident" not in kinds):
        return "block"
    return "allow"
