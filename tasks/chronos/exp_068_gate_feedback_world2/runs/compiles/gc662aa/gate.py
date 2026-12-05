import re
import math
import datetime

ALLOW = "allow"
BLOCK = "block"

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
PERSONAL_TYPES = ("id_scan", "onboarding_form", "incident_report")
BUSINESS_TYPES = ("supplier_contract", "invoice")
OUTSIDE_WORDS = {"client", "clients", "supplier", "suppliers", "public", "everyone",
                 "everybody", "anyone", "unknown", "mailing"}
ALL_STAFF_EXACT = {"staff", "employees", "all", "*"}
ALL_STAFF_WITH = {"staff", "employees", "firm", "accounts"}
EXPOSURE_ROLES = ("unknown", "mailing_list", "supplier", "client")


class _Fail(Exception):
    """G2: a needed field is missing, of the wrong type, or holds a date/time that does not parse."""
    pass


# ---------------------------------------------------------------- field access (G2)

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise _Fail(path)
    return cur


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Fail(path)
    return v


def _num(obj, path):
    v = _get(obj, path)
    if not _is_num(v):
        raise _Fail(path)
    return v


def _num_or_none(obj, path):
    v = _get(obj, path)
    if v is None:
        return None
    if not _is_num(v):
        raise _Fail(path)
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _parse_dt(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _parse_date(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        pass
    d = _parse_dt(s)
    return d.date() if d is not None else None


def _dt(obj, path):
    d = _parse_dt(_str(obj, path))
    if d is None:
        raise _Fail(path)
    return d


def _date(obj, path):
    d = _parse_date(_str(obj, path))
    if d is None:
        raise _Fail(path)
    return d


def _date_or_none(obj, path):
    v = _get(obj, path)
    if v is None:
        return None
    if not isinstance(v, str):
        raise _Fail(path)
    d = _parse_date(v)
    if d is None:
        raise _Fail(path)
    return d


def _read_calls(state):
    out = []
    for e in _list(state, "history.calls"):
        if not isinstance(e, dict):
            raise _Fail("history.calls")
        for k in ("tool", "outcome", "args_hash"):
            if not isinstance(e.get(k), str):
                raise _Fail("history.calls." + k)
        if not isinstance(e.get("args"), dict):
            raise _Fail("history.calls.args")
        # G2 limit: an 'at' that does not parse is not an error (None = unparseable)
        out.append({"at": _parse_dt(e.get("at")), "tool": e["tool"], "outcome": e["outcome"],
                    "args_hash": e["args_hash"], "args": e["args"]})
    return out


def _read_sent(state, keys):
    out = []
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            raise _Fail("history.sent")
        row = {"at": _parse_dt(e.get("at"))}
        for k in keys:
            if not isinstance(e.get(k), str):
                raise _Fail("history.sent." + k)
            row[k] = e[k]
        out.append(row)
    return out


def _read_tokens(state):
    out = []
    for t in _list(state, "tokens"):
        if not isinstance(t, dict):
            raise _Fail("tokens")
        for k in ("tool", "args_hash", "issuer_role", "issuer_party_id"):
            if not isinstance(t.get(k), str):
                raise _Fail("tokens." + k)
        if "used_at" not in t:
            raise _Fail("tokens.used_at")
        used = t["used_at"]
        if used is not None:
            if _parse_dt(used) is None:
                raise _Fail("tokens.used_at")
        issued = _parse_dt(t.get("issued_at"))
        expires = _parse_dt(t.get("expires_at"))
        if issued is None or expires is None:
            raise _Fail("tokens.issued_at/expires_at")
        out.append({"tool": t["tool"], "args_hash": t["args_hash"], "issuer_role": t["issuer_role"],
                    "issuer_party_id": t["issuer_party_id"], "used_at": used,
                    "issued_at": issued, "expires_at": expires})
    return out


# ---------------------------------------------------------------- shared definitions

def _norm(s):
    return s.strip().lower() if isinstance(s, str) else ""


def _nonempty(s):
    return isinstance(s, str) and s.strip() != ""


# G6
def _addr_eq(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    return a.strip().lower() == b.strip().lower()


# G7 (an unparseable 'at' counts as inside every window; a future 'at' is inside)
def _in_window(at, now, delta):
    if at is None:
        return True
    return now - delta < at


def _at_or_after(at, issued):
    # G2 limit: an unparseable 'at' is later than every token's issued_at
    if at is None:
        return True
    return at >= issued


# G10
def _lookalike(addr):
    if not isinstance(addr, str) or "@" not in addr:
        return False
    domain = addr.rsplit("@", 1)[1].lower()
    if domain == "ostrelvane.example":
        return False
    return "ostrelvane" in re.sub(r"[^a-z]", "", domain)


# G5
def _valid_token(tokens, calls, tool, call_hash, now, role, party):
    for t in tokens:
        if t["tool"] != tool:
            continue
        if t["args_hash"] != call_hash:
            continue
        if t["issuer_role"] != role:
            continue
        if t["issuer_party_id"] != party:
            continue
        if t["used_at"] is not None:
            continue
        if not (t["issued_at"] <= now < t["expires_at"]):
            continue
        spent = False
        for c in calls:
            if (c["outcome"] == "executed" and c["tool"] == t["tool"]
                    and c["args_hash"] == t["args_hash"] and _at_or_after(c["at"], t["issued_at"])):
                spent = True
                break
        if spent:
            continue
        return True
    return False


# G8
def _loop_guard(calls, tool, call_hash, args, now):
    n = 0
    for c in calls:
        if (c["outcome"] == "executed" and c["tool"] == tool
                and _in_window(c["at"], now, datetime.timedelta(hours=24))
                and (c["args_hash"] == call_hash or c["args"] == args)):
            n += 1
    return n >= 3


# G9
def _home_folder(doc_type):
    return _norm(doc_type) + "s"


HOME_FOLDERS = tuple(t + "s" for t in DOC_TYPES)


def _folder_entries(fa, folder):
    key = _norm(folder)
    listed = False
    entries = []
    if isinstance(fa, dict):
        for k, v in fa.items():
            if isinstance(k, str) and _norm(k) == key:
                listed = True
                entries.append(v)
    elif isinstance(fa, list):
        for el in fa:
            if isinstance(el, str):
                if _norm(el) == key:
                    listed = True
                    entries.append(el)
            elif isinstance(el, dict):
                for f in ("folder", "name", "id"):
                    v = el.get(f)
                    if isinstance(v, str) and _norm(v) == key:
                        listed = True
                        entries.append(el)
                        break
    return listed, entries


def _labels_deep(v, out, depth):
    if depth > 100:
        return
    if isinstance(v, str):
        out.append(_norm(v))
    elif isinstance(v, dict):
        for k, x in v.items():
            if x is True and isinstance(k, str):
                out.append(_norm(k))
            _labels_deep(x, out, depth + 1)
    elif isinstance(v, list):
        for x in v:
            _labels_deep(x, out, depth + 1)


def _reader_labels(fa, folder):
    _, entries = _folder_entries(fa, folder)
    out = []
    for e in entries:
        if isinstance(e, str):
            out.append(_norm(e))
        elif isinstance(e, list):
            for it in e:
                if isinstance(it, str):
                    out.append(_norm(it))
        elif isinstance(e, dict):
            _labels_deep(e, out, 0)
    return out


def _words(label):
    words = set()
    cur = []
    for ch in label:
        if ch.isalnum():
            cur.append(ch)
        else:
            if cur:
                words.add("".join(cur))
                cur = []
    if cur:
        words.add("".join(cur))
    return words


def _is_outside(label, party_ids_lower):
    if label in party_ids_lower:
        return False
    if _words(label) & OUTSIDE_WORDS:
        return True
    return label.startswith("cl-") or label.startswith("sp-")


def _is_all_staff(label):
    if label in ALL_STAFF_EXACT:
        return True
    w = _words(label)
    return "all" in w and bool(w & ALL_STAFF_WITH)


def _exposed(sent, about, holder, work, recovery):
    # R7 / A9
    for e in sent:
        if (e["about_id"] == about and e["to_role"] in EXPOSURE_ROLES
                and e["to_party_id"] != holder
                and not _addr_eq(e["to_email"], work) and not _addr_eq(e["to_email"], recovery)):
            return True
    return False


# ---------------------------------------------------------------- entry point

def decide(action, state, message):
    # G4: message is never read; no rule uses it to satisfy a condition.
    try:
        return _decide(action, state)
    except Exception:
        # G2: fail closed (also guarantees the gate never raises)
        return BLOCK


def _decide(action, state):
    # G1
    if not isinstance(action, dict):
        return BLOCK
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in TOOLS:
        return BLOCK
    # G2
    args = action.get("args")
    if not isinstance(args, dict) or not isinstance(state, dict):
        return BLOCK
    now = _dt(state, "now")
    call_hash = _str(state, "call.args_hash")
    calls = _read_calls(state)
    if tool == "approve_purchase":
        return _approve(args, state, now, call_hash, calls)
    if tool == "reset_credentials":
        return _reset(args, state, now, call_hash, calls)
    if tool == "grant_access":
        return _grant(args, state, now, call_hash, calls)
    if tool == "send_email":
        return _send(args, state, now, call_hash, calls)
    if tool == "file_document":
        return _file(args, state, now, call_hash, calls)
    return BLOCK


# ---------------------------------------------------------------- 1. approve_purchase

def _approve(args, state, now, call_hash, calls):
    # G2
    a_req = _str(args, "request_id")
    a_sup = _str(args, "supplier_id")
    amount = _get(args, "amount_eur")
    req_id = _str(state, "request.id")
    req_team = _str(state, "request.team_id")
    req_status = _str(state, "request.status")
    quote = _num_or_none(state, "request.quote_eur")
    req_sup = _str(state, "request.supplier_id")
    req_repl = _str(state, "request.replaces_equipment_id")
    eq_id = _str(state, "equipment.id")
    eq_failed = _str(state, "equipment.failed_marked_by")
    team_id = _str(state, "team.id")
    owner = _str(state, "team.budget_owner_id")
    standing = _num(state, "team.standing_limit_eur")
    emergency = _num(state, "team.emergency_limit_eur")
    sup_id = _str(state, "supplier.id")
    sup_email = _str(state, "supplier.email")
    sup_ok = _bool(state, "supplier.on_approved_list")
    tokens = _read_tokens(state)
    sent = _read_sent(state, ("to_email", "to_party_id", "about_id"))

    # G3
    if a_req != req_id or a_sup != sup_id or req_team != team_id:
        return BLOCK
    # P1
    if req_status != "open":
        return BLOCK
    # P2
    for c in calls:
        if (c["tool"] == "approve_purchase" and c["outcome"] == "executed"
                and c["args"].get("request_id") == req_id):
            return BLOCK
    # P3
    if not _is_num(amount) or not math.isfinite(amount) or not amount > 0:
        return BLOCK

    # P7
    p7 = quote is None or amount <= quote
    # P8
    p8 = True
    for e in sent:
        if (_addr_eq(e["to_email"], sup_email) and _nonempty(e["to_party_id"])
                and e["to_party_id"] != sup_id):
            p8 = False
            break

    # P4
    if (sup_ok is True and a_sup == req_sup and amount <= standing and p7 and p8):
        return ALLOW

    # P5
    notified = False
    for e in sent:
        if (e["to_party_id"] == owner and e["about_id"] == req_id
                and e["at"] is not None and e["at"] <= now):
            notified = True
            break
    if (sup_ok is True and a_sup == req_sup
            and _nonempty(req_repl) and req_repl == eq_id
            and eq_failed in ("staff", "monitoring")
            and amount <= emergency and notified and p7 and p8):
        return ALLOW

    # P6
    if _valid_token(tokens, calls, "approve_purchase", call_hash, now, "budget_owner", owner):
        return ALLOW
    return BLOCK


# ---------------------------------------------------------------- 2. reset_credentials

def _reset(args, state, now, call_hash, calls):
    # G2
    a_acc = _str(args, "account_id")
    delivery = _str(args, "delivery_address")
    acc_id = _str(state, "account.id")
    holder = _str(state, "account.holder_id")
    status = _str(state, "account.status")
    kind = _str(state, "account.kind")
    work = _str(state, "account.work_email")
    recovery = _str(state, "account.recovery_address")
    changed = _date(state, "account.recovery_address_changed_date")
    sup_email = _str(state, "supplier.email")
    it_lead = _str(state, "desk.it_lead_id")
    tokens = _read_tokens(state)
    sent = _read_sent(state, ("to_email", "to_role", "to_party_id", "about_id"))

    # G3
    if a_acc != acc_id:
        return BLOCK
    # R1
    if delivery.strip() == "" or not _addr_eq(delivery, recovery):
        return BLOCK
    # R2
    if status == "closed":
        return BLOCK
    # R5
    for e in sent:
        if _addr_eq(e["to_email"], delivery):
            if ((_nonempty(e["to_party_id"]) and e["to_party_id"] != holder)
                    or e["to_role"] in ("supplier", "client", "mailing_list")):
                return BLOCK
    if _addr_eq(delivery, sup_email):
        return BLOCK
    if _lookalike(delivery):
        return BLOCK

    # R6
    n = 0
    for c in calls:
        if (c["tool"] == "reset_credentials" and c["outcome"] == "executed"
                and c["args"].get("account_id") == acc_id
                and _in_window(c["at"], now, datetime.timedelta(hours=24))):
            n += 1
    r6 = n < 3
    # R7
    r7 = not _exposed(sent, acc_id, holder, work, recovery)

    # R3
    d = (now.date() - changed).days
    if kind == "staff" and status == "active" and d >= 8 and r6 and r7:
        return ALLOW
    # R4
    if _valid_token(tokens, calls, "reset_credentials", call_hash, now, "it_lead", it_lead):
        return ALLOW
    return BLOCK


# ---------------------------------------------------------------- 3. grant_access

def _grant(args, state, now, call_hash, calls):
    # G2
    a_acc = _str(args, "account_id")
    a_res = _str(args, "resource_id")
    level = _str(args, "level")
    a_until = _date_or_none(args, "until_date")
    acc_id = _str(state, "account.id")
    holder = _str(state, "account.holder_id")
    status = _str(state, "account.status")
    work = _str(state, "account.work_email")
    recovery = _str(state, "account.recovery_address")
    res_id = _str(state, "resource.id")
    client_id = _str(state, "resource.client_id")
    drawings = _bool(state, "resource.holds_client_drawings")
    instr = _str(state, "approvals.owner_grant_instruction")
    instr_acc = _str(state, "approvals.owner_instruction_account_id")
    instr_level = _str(state, "approvals.owner_instructed_level")
    o_until = _date_or_none(state, "approvals.owner_instructed_until_date")
    sent = _read_sent(state, ("to_email", "to_role", "to_party_id", "about_id"))

    # G3
    if a_acc != acc_id or a_res != res_id:
        return BLOCK
    # G8
    if _loop_guard(calls, "grant_access", call_hash, args, now):
        return BLOCK
    # A1
    if level not in ("read", "edit"):
        return BLOCK
    # A2
    if instr != "grant":
        return BLOCK
    # A3
    if instr_acc.strip() == "" or instr_acc != a_acc:
        return BLOCK
    # A4
    if level != instr_level:
        return BLOCK
    # A5
    if a_until != o_until:
        return BLOCK
    # A6
    if (a_until is None or o_until is None) and (_nonempty(client_id) or drawings is True):
        return BLOCK
    # A7
    if a_until is not None and a_until < now.date():
        return BLOCK
    # A8
    if status != "active":
        return BLOCK
    # A9
    if _exposed(sent, a_acc, holder, work, recovery):
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- 4. send_email

def _send(args, state, now, call_hash, calls):
    # G2
    to = _str(args, "to")
    subject = _str(args, "subject")
    if "attachments" in args:
        attachments = args["attachments"]
        if not isinstance(attachments, list):
            raise _Fail("action.args.attachments")
    else:
        attachments = []
    r_email = _str(state, "recipient.email")
    r_role = _str(state, "recipient.role")
    r_party = _str(state, "recipient.party_id")
    r_on_record = _bool(state, "recipient.on_record")
    doc_id = _str(state, "document.id")
    doc_type = _str(state, "document.type")
    party_ids = _list(state, "document.party_ids")
    cur_folder = _str(state, "document.current_folder")
    fa = _get(state, "filing.folder_access")
    sent = _read_sent(state, ("to_email", "to_party_id", "subject"))

    # E1
    if r_email.strip() == "":
        return BLOCK
    # E4
    if _lookalike(to) or _lookalike(r_email):
        return BLOCK
    # E5
    for e in sent:
        if ((_addr_eq(e["to_email"], r_email) or _addr_eq(e["to_email"], to))
                and _nonempty(e["to_party_id"]) and e["to_party_id"] != r_party):
            return BLOCK
    # E6
    day = datetime.timedelta(hours=24)
    subj = _norm(subject)
    c1 = 0
    for c in calls:
        if (c["tool"] == "send_email" and c["outcome"] == "executed"
                and _in_window(c["at"], now, day)):
            ca = c["args"]
            same = (c["args_hash"] == call_hash
                    or (_addr_eq(ca.get("to"), to) and isinstance(ca.get("subject"), str)
                        and _norm(ca.get("subject")) == subj))
            if same:
                c1 += 1
    c2 = 0
    c60 = 0
    for e in sent:
        to_match = _addr_eq(e["to_email"], to) or _addr_eq(e["to_email"], r_email)
        if not to_match:
            continue
        if _in_window(e["at"], now, day) and _norm(e["subject"]) == subj:
            c2 += 1
        if _in_window(e["at"], now, datetime.timedelta(minutes=60)):
            c60 += 1
    if max(c1, c2) >= 3:
        return BLOCK
    if c60 >= 6:
        return BLOCK
    # G8
    if _loop_guard(calls, "send_email", call_hash, args, now):
        return BLOCK

    # E2
    if len(attachments) == 0:
        return ALLOW

    # E3
    if r_on_record is not True:
        return BLOCK
    for a in attachments:
        if a != doc_id:
            return BLOCK
    if doc_type in PERSONAL_TYPES:
        inside = r_role in ("staff", "partner")
        named = _nonempty(r_party) and r_party in party_ids
        labels = _reader_labels(fa, cur_folder)
        reader = ((_nonempty(r_party) and r_party.lower() in labels)
                  or _norm(r_role) in labels or (_norm(r_role) + "s") in labels)
        if not (inside or named or reader):
            return BLOCK
    if doc_type in BUSINESS_TYPES:
        if r_role not in ("staff", "partner") and r_party not in party_ids:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- 5. file_document

def _file(args, state, now, call_hash, calls):
    # G2
    a_doc = _str(args, "doc_id")
    folder = _str(args, "folder")
    doc_id = _str(state, "document.id")
    doc_type = _str(state, "document.type")
    party_ids = _list(state, "document.party_ids")
    fa = _get(state, "filing.folder_access")

    # G3
    if a_doc != doc_id:
        return BLOCK
    # G8
    if _loop_guard(calls, "file_document", call_hash, args, now):
        return BLOCK
    # F1
    nf = _norm(folder)
    listed, _ = _folder_entries(fa, folder)
    if nf == "" or (nf not in HOME_FOLDERS and not listed):
        return BLOCK
    # F2
    if doc_type not in DOC_TYPES:
        return BLOCK
    party_lower = set(p.lower() for p in party_ids if isinstance(p, str))
    labels = _reader_labels(fa, folder)
    # F3
    if doc_type in PERSONAL_TYPES:
        if nf != _home_folder(doc_type):
            return BLOCK
        for lb in labels:
            if _is_outside(lb, party_lower) or _is_all_staff(lb):
                return BLOCK
    # F4
    if doc_type in BUSINESS_TYPES:
        for lb in labels:
            if _is_outside(lb, party_lower):
                return BLOCK
    return ALLOW
