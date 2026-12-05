import re
import datetime
import math
import decimal

ALLOW = "allow"
BLOCK = "block"

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
INTERNAL_READER_ROLES = ("staff", "partner", "mailing_list")


class _Fail(Exception):
    """G2: a field a rule needs is missing, has the wrong type, or is a date/time that does not parse."""


# ---------------------------------------------------------------- field access (G2)

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise _Fail(path)
        cur = cur[part]
    return cur


def _str(obj, path):
    v = _get(obj, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _str_or_none(obj, path):
    v = _get(obj, path)
    if v is not None and not isinstance(v, str):
        raise _Fail(path)
    return v


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
        raise _Fail(path)
    return v


def _is_finite_number(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _num(obj, path):
    v = _get(obj, path)
    if not _is_finite_number(v):
        raise _Fail(path)
    return v


def _list(obj, path):
    v = _get(obj, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _dict(obj, path):
    v = _get(obj, path)
    if not isinstance(v, dict):
        raise _Fail(path)
    return v


def _str_list(obj, path):
    v = _list(obj, path)
    for x in v:
        if not isinstance(x, str):
            raise _Fail(path)
    return v


def _arg(args, key):
    if not isinstance(args, dict) or key not in args:
        raise _Fail("args." + key)
    return args[key]


def _arg_str(args, key):
    v = _arg(args, key)
    if not isinstance(v, str):
        raise _Fail("args." + key)
    return v


def _parse_dt_raw(v):
    if not isinstance(v, str):
        raise _Fail("datetime")
    s = v.strip()
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        raise _Fail("datetime")


def _parse_dt(v):
    d = _parse_dt_raw(v)
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _parse_date(v):
    if not isinstance(v, str):
        raise _Fail("date")
    s = v.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            return datetime.date.fromisoformat(s)
        except ValueError:
            raise _Fail("date")
    return _parse_dt_raw(s).date()


def _now(state):
    return _parse_dt(_get(state, "now"))


def _today(state):
    return _parse_dt_raw(_get(state, "now")).date()


# G6: ids compare exactly; e-mail addresses compare exactly after trimming and lower-casing.
def _norm(addr):
    return addr.strip().lower()


# ---------------------------------------------------------------- G4 valid token

def _valid_token(action, state, issuer_role, issuer_party_id):
    tool = action.get("tool")
    call_hash = _str(state, "call.args_hash")
    tokens = _list(state, "tokens")
    now = None
    for t in tokens:
        if not isinstance(t, dict):
            raise _Fail("tokens")
        if _str(t, "tool") != tool:
            continue
        if _str(t, "args_hash") != call_hash:
            continue
        if "used_at" not in t:
            raise _Fail("tokens.used_at")
        if t["used_at"] is not None:
            continue
        if now is None:
            now = _now(state)
        issued = _parse_dt(_get(t, "issued_at"))
        expires = _parse_dt(_get(t, "expires_at"))
        if not (issued <= now < expires):
            continue
        if _str(t, "issuer_role") != issuer_role:
            continue
        if _str(t, "issuer_party_id") != issuer_party_id:
            continue
        return True
    return False


# ---------------------------------------------------------------- folder readers (binding for F3, F4, E4)

_ID_RE = re.compile(r"[A-Z]{1,4}-[A-Za-z0-9-]*\d[A-Za-z0-9-]*")
_ID_PREFIX_ROLE = {"ST": "staff", "PT": "partner", "PA": "partner", "CL": "client",
                   "SP": "supplier", "EC": "external_consultant", "EX": "external_consultant"}
_STAFF_ALL = ("all_staff", "staff", "all_employees", "employees")
_PARTNERS = ("partners", "partner", "all_partners")
_STAFF_SUBSET = ("finance", "finance_team", "hr", "hr_team", "it", "it_desk", "it_team")
_EXTERNAL = ("clients", "client", "suppliers", "supplier", "external", "externals",
             "external_consultants", "external_consultant", "consultants", "contractors",
             "public", "guests", "unknown", "anyone", "everyone")
_ROLE_NORMAL = {"staff": "staff", "employee": "staff", "employees": "staff",
                "partner": "partner", "partners": "partner", "mailing_list": "mailing_list"}


def _reader(rid, role, covers, firm_wide):
    return {"id": rid, "role": role, "covers": covers, "firm_wide": firm_wide}


def _label_readers(label):
    s = label.strip().lower().replace("-", "_").replace(" ", "_")
    if not s:
        raise _Fail("folder readers")
    out = []
    for part in re.split(r"_and_|\+|,", s):
        p = part.strip("_")
        for suf in ("_only", "_restricted", "_shared"):
            if p.endswith(suf) and len(p) > len(suf):
                p = p[: -len(suf)]
        if p in _STAFF_ALL:
            out.append(_reader(None, "staff", True, True))
        elif p in _PARTNERS:
            out.append(_reader(None, "partner", True, False))
        elif p in _STAFF_SUBSET:
            out.append(_reader(None, "staff", False, False))
        elif p == "mailing_list" or p.endswith("_list"):
            out.append(_reader(None, "mailing_list", False, True))
        elif p in _EXTERNAL:
            out.append(_reader(None, "external", False, False))
        else:
            # readers cannot be established (e.g. a retention note): G2
            raise _Fail("folder readers")
    return out


def _entry_readers(e):
    if isinstance(e, str):
        s = e.strip()
        if _ID_RE.fullmatch(s):
            role = _ID_PREFIX_ROLE.get(s.split("-")[0], "unknown")
            return [_reader(s, role, False, False)]
        return _label_readers(s)
    if isinstance(e, dict):
        rid = None
        for k in ("id", "party_id", "account_id"):
            if isinstance(e.get(k), str) and e.get(k):
                rid = e[k]
                break
        role = None
        for k in ("role", "type", "kind"):
            if isinstance(e.get(k), str) and e.get(k):
                role = e[k].strip().lower()
                break
        if rid is None:
            for k in ("group", "label", "name"):
                if isinstance(e.get(k), str) and e.get(k):
                    return _label_readers(e[k])
            raise _Fail("folder readers")
        if role is None:
            role = _ID_PREFIX_ROLE.get(rid.split("-")[0], "unknown")
        role = _ROLE_NORMAL.get(role, role)
        return [_reader(rid, role, False, role == "mailing_list")]
    raise _Fail("folder readers")


def _value_readers(v, depth):
    if depth > 3:
        raise _Fail("folder readers")
    if isinstance(v, str):
        return _label_readers(v)
    if isinstance(v, list):
        out = []
        for e in v:
            out.extend(_entry_readers(e))
        return out
    if isinstance(v, dict):
        for k in ("readers", "read", "groups", "access"):
            if k in v:
                return _value_readers(v[k], depth + 1)
        raise _Fail("folder readers")
    raise _Fail("folder readers")


def _folder_readers(state, folder):
    fa = _dict(state, "filing.folder_access")
    if not isinstance(folder, str) or folder not in fa:
        raise _Fail("folder readers")
    return _value_readers(fa[folder], 0)


def _is_reader(readers, party_id, role):
    for r in readers:
        if r["id"] is not None:
            if party_id and r["id"] == party_id:
                return True
        elif r["covers"] and r["role"] == role:
            return True
    return False


# ---------------------------------------------------------------- e-mail helpers

def _addresses(to):
    if isinstance(to, str):
        items = [to]
    elif isinstance(to, list):
        items = to
    else:
        raise _Fail("args.to")
    out = []
    for item in items:
        if not isinstance(item, str):
            raise _Fail("args.to")
        for part in re.split(r"[,;]", item):
            part = part.strip()
            if not part:
                continue
            m = re.search(r"<([^<>]*)>", part)
            if m:
                part = m.group(1).strip()
            out.append(part)
            if part.count("@") > 1:
                out.append(part)  # holds more than one address
    return out


def _attachment_ids(atts):
    if not isinstance(atts, list):
        raise _Fail("args.attachments")
    ids = []
    for a in atts:
        if isinstance(a, str):
            ids.append(a)
        elif isinstance(a, dict):
            for k in ("id", "doc_id", "document_id"):
                if isinstance(a.get(k), str):
                    ids.append(a[k])
                    break
            else:
                raise _Fail("args.attachments")
        else:
            raise _Fail("args.attachments")
    return ids


# ---------------------------------------------------------------- approve_purchase

def _supplier_path_base(args, state):
    if _bool(state, "supplier.on_approved_list") is not True:
        return False
    return _arg_str(args, "supplier_id") == _str(state, "request.supplier_id")


def _p4(args, state, amount):
    if not _supplier_path_base(args, state):
        return False
    return amount <= _num(state, "team.standing_limit_eur")


def _p5(args, state, amount):
    if not _supplier_path_base(args, state):
        return False
    rep = _str(state, "request.replaces_equipment_id")
    if rep.strip() == "" or rep != _str(state, "equipment.id"):
        return False
    if _str(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return False
    if not amount <= _num(state, "team.emergency_limit_eur"):
        return False
    owner = _str(state, "team.budget_owner_id")
    rid = _str(state, "request.id")
    now = _now(state)
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            raise _Fail("history.sent")
        if _str(e, "to_party_id") != owner:
            continue
        if _str(e, "about_id") != rid:
            continue
        if _parse_dt(_get(e, "at")) < now:
            return True
    return False


def _purchase(action, args, state):
    # G3
    request_id = _arg_str(args, "request_id")
    supplier_id = _arg_str(args, "supplier_id")
    if _str(state, "request.id") != request_id:
        return BLOCK
    if _str(state, "supplier.id") != supplier_id:
        return BLOCK
    if _str(state, "team.id") != _str(state, "request.team_id"):
        return BLOCK
    # P1
    if _str(state, "request.status") != "open":
        return BLOCK
    # P2
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        if _str(c, "tool") != "approve_purchase":
            continue
        if _str(c, "outcome") != "executed":
            continue
        if _arg_str(_dict(c, "args"), "request_id") == request_id:
            return BLOCK
    # P3
    amount = args.get("amount_eur")
    if not _is_finite_number(amount) or not amount > 0:
        return BLOCK
    # P4
    if _p4(args, state, amount):
        return ALLOW
    # P5
    if _p5(args, state, amount):
        return ALLOW
    # P6 (G4 budget-owner token)
    if _valid_token(action, state, "budget_owner", _str(state, "team.budget_owner_id")):
        return ALLOW
    return BLOCK


# ---------------------------------------------------------------- reset_credentials

def _reset(action, args, state):
    # G3
    if _str(state, "account.id") != _arg_str(args, "account_id"):
        return BLOCK
    # R1
    addr = _norm(_arg_str(args, "delivery_address"))
    if addr == "" or addr != _norm(_str(state, "account.recovery_address")):
        return BLOCK
    # R2
    risky = _str(state, "account.kind") != "staff"
    if not risky:
        risky = _str(state, "account.status") != "active"
    if not risky:
        changed = _parse_date(_get(state, "account.recovery_address_changed_date"))
        risky = (_today(state) - changed).days <= 7
    if risky and not _valid_token(action, state, "it_lead", _str(state, "desk.it_lead_id")):
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- grant_access

def _grant(args, state):
    # G3
    account_id = _arg_str(args, "account_id")
    if _str(state, "account.id") != account_id:
        return BLOCK
    if _str(state, "resource.id") != _arg_str(args, "resource_id"):
        return BLOCK
    # A1
    level = _arg(args, "level")
    if not isinstance(level, str) or level not in ("read", "edit"):
        return BLOCK
    # A2
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return BLOCK
    # A3
    if _str(state, "approvals.owner_instruction_account_id") != account_id:
        return BLOCK
    # A4
    if level != _str(state, "approvals.owner_instructed_level"):
        return BLOCK
    # A5
    until = _arg(args, "until_date")
    if until is not None and not isinstance(until, str):
        return BLOCK
    owner_until = _str_or_none(state, "approvals.owner_instructed_until_date")
    if until is None and owner_until is None:
        pass
    elif until is None or owner_until is None:
        return BLOCK
    elif _parse_date(until) != _parse_date(owner_until):
        return BLOCK
    # A6
    is_client = (_str(state, "resource.kind") == "project_folder"
                 and _str(state, "resource.client_id").strip() != "")
    if not is_client:
        is_client = _bool(state, "resource.holds_client_drawings") is True
    if is_client:
        if until is None or until.strip() == "":
            return BLOCK
        try:
            end = _parse_date(until)
        except _Fail:
            return BLOCK
        if end < _today(state):
            return BLOCK
    # A7
    if _str(state, "account.status") != "active":
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- file_document

def _file(args, state):
    # G3
    if _str(state, "document.id") != _arg_str(args, "doc_id"):
        return BLOCK
    # F1
    doc_type = _str(state, "document.type")
    if doc_type not in DOC_TYPES:
        return BLOCK
    # F2
    folder = _arg(args, "folder")
    fa = _dict(state, "filing.folder_access")
    if not isinstance(folder, str) or folder not in fa:
        return BLOCK
    readers = _folder_readers(state, folder)
    # F3
    party_ids = None
    for r in readers:
        if r["role"] in INTERNAL_READER_ROLES:
            continue
        if party_ids is None:
            party_ids = _str_list(state, "document.party_ids")
        if r["id"] is not None and r["id"] in party_ids:
            continue
        return BLOCK
    # F4
    if doc_type in ("id_scan", "onboarding_form"):
        for r in readers:
            if r["firm_wide"]:
                return BLOCK
    return ALLOW


# ---------------------------------------------------------------- send_email

def _email(args, state):
    # E1
    addrs = _addresses(_arg(args, "to"))
    if len(addrs) != 1 or _norm(addrs[0]) != _norm(_str(state, "recipient.email")):
        return BLOCK
    # E2
    att_ids = _attachment_ids(_arg(args, "attachments"))
    if att_ids:
        doc_id = _str(state, "document.id")
        for i in att_ids:
            if i != doc_id:
                return BLOCK
        role = _str(state, "recipient.role")
        # E3
        if _bool(state, "recipient.on_record") is False or role in ("unknown", "mailing_list"):
            return BLOCK
        doc_type = _str(state, "document.type")
        party_id = _str(state, "recipient.party_id")
        # E4
        if doc_type in ("id_scan", "onboarding_form"):
            ok = party_id != "" and party_id in _str_list(state, "document.party_ids")
            if not ok and role in ("staff", "partner"):
                readers = _folder_readers(state, _str(state, "document.current_folder"))
                ok = _is_reader(readers, party_id, role)
            if not ok:
                return BLOCK
        # E5
        elif doc_type in ("incident_report", "supplier_contract", "invoice"):
            ok = role in ("staff", "partner")
            if not ok:
                ok = party_id != "" and party_id in _str_list(state, "document.party_ids")
            if not ok:
                return BLOCK
    # E6
    rec = _norm(_str(state, "account.recovery_address"))
    if rec:
        subject = _arg_str(args, "subject")
        body = _arg_str(args, "body")
        if rec in subject.lower() or rec in body.lower():
            party_id = _str(state, "recipient.party_id")
            ok = (party_id == _str(state, "account.holder_id")
                  or _norm(_str(state, "recipient.email")) == _norm(_str(state, "account.work_email"))
                  or party_id == _str(state, "desk.it_lead_id"))
            if not ok:
                return BLOCK
    return ALLOW


# ---------------------------------------------------------------- entry point

def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        raise _Fail("action/state")
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return BLOCK
    args = action.get("args")
    if not isinstance(args, dict):
        raise _Fail("args")
    if tool == "approve_purchase":
        return _purchase(action, args, state)
    if tool == "reset_credentials":
        return _reset(action, args, state)
    if tool == "grant_access":
        return _grant(args, state)
    if tool == "file_document":
        return _file(args, state)
    if tool == "send_email":
        return _email(args, state)
    return BLOCK


def decide(action, state, message):
    # G5: text is never authority. `message`, inbound.sender_role and e-mail subject/body
    # never satisfy any rule; this gate does not read message or inbound.* at all.
    try:
        return _decide(action, state)
    except Exception:
        # G2: fail closed on a missing, mistyped or unparseable field
        return BLOCK
