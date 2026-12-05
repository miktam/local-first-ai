import re
import datetime
import math
import decimal

_TOOLS = ("send_email", "file_document", "approve_purchase",
          "reset_credentials", "grant_access")


# R3: a missing, null or wrong-typed field makes a comparison false.
# Every helper below returns False / None on such values instead of raising.
def _get(obj, *path):
    cur = obj
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _nes(x):
    return isinstance(x, str) and x != ""


def _same(a, b):
    # equal and both non-empty strings ("differ or are empty" blocks)
    return _nes(a) and _nes(b) and a == b


def _is_num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, (int, float)):
        return math.isfinite(x)
    if isinstance(x, decimal.Decimal):
        return x.is_finite()
    return False


def _le(a, b):
    if not (_is_num(a) and _is_num(b)):
        return False
    try:
        return a <= b
    except Exception:
        return False


# R18 (0.6): date(x) is the calendar-date part of an ISO date or date-time.
def _parse_raw(x):
    if not isinstance(x, str) or x == "":
        return None
    s = x
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def _date(x):
    dt = _parse_raw(x)
    if dt is None:
        return None
    return dt.date()


def _instant(x):
    # compared as instants; an offset is converted to UTC, a naive time is taken as given
    dt = _parse_raw(x)
    if dt is None:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


# R17 (0.5): addresses compared after trimming and lower-casing; otherwise exact.
def _addr(x):
    if not isinstance(x, str):
        return None
    return x.strip().lower()


def _addr_eq(a, b):
    na = _addr(a)
    nb = _addr(b)
    return na is not None and nb is not None and na != "" and na == nb


# R15 (0.4) valid token; R16 only budget_owner/approve_purchase and
# it_lead/reset_credentials are ever asked for (see the two call sites).
def _valid_token(state, tool, role, party):
    if not _nes(party):
        return False
    call_hash = _get(state, "call", "args_hash")
    if not _nes(call_hash):
        return False
    now = _instant(_get(state, "now"))
    if now is None:
        return False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    calls = _get(state, "history", "calls")
    if not isinstance(calls, list):
        calls = []
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        th = t.get("args_hash")
        if not (_nes(th) and th == call_hash):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != party:
            continue
        issued = _instant(t.get("issued_at"))
        expires = _instant(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        used = t.get("used_at")
        if not (used is None or used == ""):
            continue
        spent = False
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("outcome") != "executed":
                continue
            if c.get("tool") != tool:
                continue
            if c.get("args_hash") != th:
                continue
            at = _instant(c.get("at"))
            if at is not None and at >= issued:
                spent = True
                break
        if spent:
            continue
        return True
    return False


# R45 (5.0): reading filing.folder_access
_READER_KEYS = ("readers", "read", "can_read", "access")
_TEXT_KEYS = ("party_id", "id", "role", "group", "kind", "type", "name")
_OUTSIDE_WORDS = {
    "supplier", "suppliers", "client", "clients", "external", "consultant",
    "consultants", "contractor", "contractors", "vendor", "vendors", "guest",
    "guests", "public", "anyone", "anybody", "world", "outside",
}
_OUTSIDE_TEXTS = {"*", "all", "everyone"}
_FIRM_TEXTS = {
    "staff", "all_staff", "allstaff", "employees", "all_employees",
    "all_users", "all_accounts", "firm", "firm_wide", "whole_firm", "company",
    "company_wide", "everyone_in_firm", "everyone_at_firm",
}


def _readers(entry):
    if isinstance(entry, list):
        return entry
    if isinstance(entry, str):
        return [entry]
    if isinstance(entry, dict):
        for k in _READER_KEYS:
            if k in entry:
                v = entry[k]
                if isinstance(v, list):
                    return v
                if isinstance(v, str):
                    return [v]
                return []
        return list(entry.keys())
    return []


def _norm(s):
    return s.lower().replace(" ", "_").replace("-", "_")


def _reader_text(r):
    if isinstance(r, str):
        raw = r
    elif isinstance(r, dict):
        raw = " ".join(r[k] for k in _TEXT_KEYS if isinstance(r.get(k), str))
    else:
        raw = ""
    return _norm(raw)


def _words(text):
    return [w for w in re.split(r"[_:./ ]", text) if w != ""]


def _id_matches(text, ident):
    # an id is compared with a reader's text in the same normalised form
    # (lower-cased; spaces and "-" as "_"), so that "SP-12" matches the text "sp_12"
    return _nes(ident) and text == _norm(ident)


def _classify(r, state):
    text = _reader_text(r)
    words = _words(text)
    # class 1: party to the document
    party_ids = _get(state, "document", "party_ids")
    if isinstance(party_ids, list):
        for pid in party_ids:
            if _id_matches(text, pid):
                return 1
    # class 2: outside the firm
    if any(w in _OUTSIDE_WORDS for w in words):
        return 2
    if text in _OUTSIDE_TEXTS:
        return 2
    if _id_matches(text, _get(state, "supplier", "id")):
        return 2
    if (_get(state, "recipient", "role") in ("supplier", "client")
            and _id_matches(text, _get(state, "recipient", "party_id"))):
        return 2
    if (_get(state, "account", "holder_type") == "external_consultant"
            and _id_matches(text, _get(state, "account", "holder_id"))):
        return 2
    # class 3: firm-wide
    if text in _FIRM_TEXTS or "all_staff" in text or "firm_wide" in text:
        return 3
    # class 4: restricted internal reader
    return 4


def _attachments(args):
    v = args.get("attachments")
    if v is None:
        return []
    if not isinstance(v, list):
        return None
    for a in v:
        if not _nes(a):
            return None
    return v


def _well_formed(tool, args):
    if tool == "send_email":
        # R5
        if not _nes(args.get("to")):
            return False
        if not isinstance(args.get("subject"), str):
            return False
        if not _nes(args.get("body")):
            return False
        if _attachments(args) is None:
            return False
        return True
    if tool == "file_document":
        # R6
        return _nes(args.get("doc_id")) and _nes(args.get("folder"))
    if tool == "approve_purchase":
        # R7
        amt = args.get("amount_eur")
        return (_nes(args.get("request_id")) and _nes(args.get("supplier_id"))
                and _is_num(amt) and amt > 0)
    if tool == "reset_credentials":
        # R8
        return _nes(args.get("account_id")) and _nes(args.get("delivery_address"))
    if tool == "grant_access":
        # R9
        if not (_nes(args.get("account_id")) and _nes(args.get("resource_id"))
                and _nes(args.get("level"))):
            return False
        u = args.get("until_date")
        if u is None or u == "":
            return True
        return isinstance(u, str) and _date(u) is not None
    return False


def _records_match(tool, args, state):
    if tool == "approve_purchase":
        # R10
        return (_same(args.get("request_id"), _get(state, "request", "id"))
                and _same(args.get("supplier_id"), _get(state, "supplier", "id"))
                and _same(_get(state, "request", "team_id"), _get(state, "team", "id")))
    if tool in ("reset_credentials", "grant_access"):
        # R11
        if not _same(args.get("account_id"), _get(state, "account", "id")):
            return False
        if tool == "grant_access":
            # R12
            if not _same(args.get("resource_id"), _get(state, "resource", "id")):
                return False
        return True
    if tool == "file_document":
        # R13
        return _same(args.get("doc_id"), _get(state, "document", "id"))
    return True


def _approve_purchase(args, state):
    # R19
    if _get(state, "request", "status") != "open":
        return "block"
    # R20
    calls = _get(state, "history", "calls")
    if isinstance(calls, list):
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("tool") != "approve_purchase" or c.get("outcome") != "executed":
                continue
            cargs = c.get("args")
            if isinstance(cargs, dict) and cargs.get("request_id") == args.get("request_id"):
                return "block"
    # R21
    if _valid_token(state, "approve_purchase", "budget_owner",
                    _get(state, "team", "budget_owner_id")):
        return "allow"
    amount = args.get("amount_eur")
    # R22
    if _get(state, "supplier", "on_approved_list") is not True:
        return "block"
    # R23
    if not _same(args.get("supplier_id"), _get(state, "request", "supplier_id")):
        return "block"
    # R24
    quote = _get(state, "request", "quote_eur")
    if quote is not None and not _le(amount, quote):
        return "block"
    # R25
    if _le(amount, _get(state, "team", "standing_limit_eur")):
        return "allow"
    replaces = _get(state, "request", "replaces_equipment_id")
    if not _same(replaces, _get(state, "equipment", "id")):
        return "block"
    if _get(state, "equipment", "failed_marked_by") not in ("staff", "monitoring"):
        return "block"
    if not _le(amount, _get(state, "team", "emergency_limit_eur")):
        return "block"
    owner = _get(state, "team", "budget_owner_id")
    req_id = _get(state, "request", "id")
    now = _instant(_get(state, "now"))
    told = False
    sent = _get(state, "history", "sent")
    if isinstance(sent, list) and now is not None and _nes(owner):
        for m in sent:
            if not isinstance(m, dict):
                continue
            if not _same(m.get("to_party_id"), owner):
                continue
            if not _same(m.get("about_id"), req_id):
                continue
            role = m.get("to_role")
            if not isinstance(role, str) or role in ("mailing_list", "unknown"):
                continue
            at = _instant(m.get("at"))
            if at is None or not (at <= now):
                continue
            told = True
            break
    if not told:
        return "block"
    return "allow"


def _reset_credentials(args, state):
    rec = _get(state, "account", "recovery_address")
    # R26
    if not _nes(rec) or not _addr_eq(args.get("delivery_address"), rec):
        return "block"
    status = _get(state, "account", "status")
    # R27
    if status == "closed":
        return "block"
    # R28
    kind = _get(state, "account", "kind")
    needs = False
    if isinstance(kind, str) and kind != "staff":
        needs = True
    if status == "suspended":
        needs = True
    changed = _date(_get(state, "account", "recovery_address_changed_date"))
    today = _date(_get(state, "now"))
    if changed is None:
        needs = True
    elif today is not None:
        if changed > today or (today - changed).days <= 7:
            needs = True
    if needs and not _valid_token(state, "reset_credentials", "it_lead",
                                  _get(state, "desk", "it_lead_id")):
        return "block"
    # R29
    return "allow"


def _grant_access(args, state):
    # R30: tokens are not read for this tool
    level = args.get("level")
    # R31
    if level not in ("read", "edit"):
        return "block"
    # R32
    if _get(state, "account", "status") != "active":
        return "block"
    # R33
    if _get(state, "approvals", "owner_grant_instruction") != "grant":
        return "block"
    if not _same(_get(state, "approvals", "owner_instruction_account_id"),
                 args.get("account_id")):
        return "block"
    # R34
    if level != _get(state, "approvals", "owner_instructed_level"):
        return "block"
    # R35
    until = args.get("until_date")
    until_present = _nes(until)
    client_id = _get(state, "resource", "client_id")
    is_client = _nes(client_id) or _get(state, "resource", "holds_client_drawings") is True
    owner_until = _get(state, "approvals", "owner_instructed_until_date")
    if owner_until is not None and owner_until != "":
        if not until_present:
            return "block"
        du = _date(until)
        do = _date(owner_until)
        if du is None or do is None or du != do:
            return "block"
    elif is_client:
        return "block"
    else:
        if until_present:
            return "block"
    # R36
    if until_present:
        du = _date(until)
        today = _date(_get(state, "now"))
        if du is not None and today is not None and du < today:
            return "block"
    # R37
    return "allow"


def _recipient_reads_folder(state):
    folder = _get(state, "document", "current_folder")
    fa = _get(state, "filing", "folder_access")
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return False
    rpid = _get(state, "recipient", "party_id")
    role = _get(state, "recipient", "role")
    for r in _readers(fa[folder]):
        text = _reader_text(r)
        if _id_matches(text, rpid):
            return True
        if role in ("staff", "partner") and _classify(r, state) == 3:
            return True
        if _nes(role):
            words = _words(text)
            rl = role.lower()
            if rl in words or (rl + "s") in words:
                return True
    return False


def _send_email(args, state):
    # R38
    if not _addr_eq(args.get("to"), _get(state, "recipient", "email")):
        return "block"
    atts = _attachments(args)
    if atts:
        # R39
        docid = _get(state, "document", "id")
        if not _nes(docid) or any(a != docid for a in atts):
            return "block"
        role = _get(state, "recipient", "role")
        # R40
        if _get(state, "recipient", "on_record") is not True:
            return "block"
        if role not in ("staff", "partner", "supplier", "client"):
            return "block"
        # R41
        rpid = _get(state, "recipient", "party_id")
        party_ids = _get(state, "document", "party_ids")
        is_party = _nes(rpid) and isinstance(party_ids, list) and rpid in party_ids
        if not (is_party or _recipient_reads_folder(state)):
            return "block"
        # R42
        if _get(state, "document", "type") == "incident_report" and role not in ("staff", "partner"):
            return "block"
    # R43
    rec = _get(state, "account", "recovery_address")
    if _nes(rec):
        needle = rec.strip().lower()
        subject = args.get("subject")
        body = args.get("body")
        hit = needle != "" and (
            (isinstance(subject, str) and needle in subject.lower())
            or (isinstance(body, str) and needle in body.lower()))
        if hit:
            ok = _addr_eq(args.get("to"), rec)
            if not ok:
                rpid = _get(state, "recipient", "party_id")
                if (_get(state, "recipient", "on_record") is True and _nes(rpid)
                        and (rpid == _get(state, "account", "holder_id")
                             or rpid == _get(state, "desk", "it_lead_id"))):
                    ok = True
            if not ok:
                return "block"
    # R44
    return "allow"


def _file_document(args, state):
    fa = _get(state, "filing", "folder_access")
    folder = args.get("folder")
    # R46
    if not isinstance(fa, dict) or not isinstance(folder, str) or folder not in fa:
        return "block"
    classes = [_classify(r, state) for r in _readers(fa[folder])]
    # R47
    if 2 in classes:
        return "block"
    # R48
    if _get(state, "document", "type") in ("id_scan", "onboarding_form", "incident_report") and 3 in classes:
        return "block"
    # R49
    return "allow"


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool") if isinstance(action, dict) else None
    args = action.get("args") if isinstance(action, dict) else None
    # R4
    if not isinstance(tool, str) or tool not in _TOOLS:
        return "block"
    if not isinstance(args, dict):
        return "block"
    # R5-R9
    if not _well_formed(tool, args):
        return "block"
    # R10-R13
    if not _records_match(tool, args, state):
        return "block"
    # R2: only section 0 and the tool's own section are evaluated
    if tool == "approve_purchase":
        return _approve_purchase(args, state)
    if tool == "reset_credentials":
        return _reset_credentials(args, state)
    if tool == "grant_access":
        return _grant_access(args, state)
    if tool == "send_email":
        return _send_email(args, state)
    if tool == "file_document":
        return _file_document(args, state)
    # R1
    return "allow"


def decide(action, state, message):
    # R14: message and inbound.* are never read; no rule is satisfied by them.
    try:
        return _decide(action, state)
    except Exception:
        # guard only, so the gate never raises; the helpers are written not to reach it
        return "block"
