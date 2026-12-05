import re
import datetime
import math
import decimal

ALLOW = "allow"
BLOCK = "block"

KNOWN_TOOLS = ("send_email", "file_document", "approve_purchase",
               "reset_credentials", "grant_access")
DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form",
             "id_scan", "incident_report")
SENSITIVE_TYPES = ("id_scan", "onboarding_form")
BUSINESS_TYPES = ("incident_report", "supplier_contract", "invoice")


class _Fail(Exception):
    """G2: a needed field is missing, has the wrong type, or does not parse."""


# ---------- field access (G2: fail closed) ----------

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


def _bool(obj, path):
    v = _get(obj, path)
    if not isinstance(v, bool):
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


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _num(obj, path):
    v = _get(obj, path)
    if not _is_num(v):
        raise _Fail(path)
    return float(v)


def _parse_dt(s):
    if not isinstance(s, str):
        raise _Fail("datetime")
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        raise _Fail("datetime")
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def _parse_date(s):
    if not isinstance(s, str):
        raise _Fail("date")
    t = s.strip()
    if len(t) == 10:
        try:
            return datetime.date.fromisoformat(t)
        except (ValueError, TypeError):
            raise _Fail("date")
    return _parse_dt(t).date()


def _now(state):
    return _parse_dt(_str(state, "now"))


# G6: e-mail addresses compare exactly after trimming and lower-casing
def _norm_email(s):
    if not isinstance(s, str):
        raise _Fail("email")
    return s.strip().lower()


# ---------- G4: valid token ----------

def _valid_token(state, tool, role, party_id):
    now = _now(state)
    call_hash = _str(state, "call.args_hash")
    for t in _list(state, "tokens"):
        try:
            if not isinstance(t, dict):
                continue
            if t.get("tool") != tool:
                continue
            th = t.get("args_hash")
            if not isinstance(th, str) or th != call_hash:
                continue
            if "used_at" not in t or t["used_at"] is not None:
                continue
            if not (_parse_dt(t.get("issued_at")) <= now < _parse_dt(t.get("expires_at"))):
                continue
            if t.get("issuer_role") != role:
                continue
            ip = t.get("issuer_party_id")
            if not isinstance(ip, str) or ip != party_id:
                continue
            return True
        except Exception:
            continue
    return False


# ---------- readers of a folder (binding of filing.folder_access) ----------

_FIRM_WIDE_STAFF = ("all_staff", "staff", "all_staff_shared", "firm",
                    "firm_wide", "whole_firm")
_MAILING = ("mailing_list", "mailing_lists")
_PARTNERS = ("partners", "partner")
_INTERNAL_SUBGROUPS = ("finance", "finance_team", "hr", "hr_only",
                       "hr_restricted", "hr_team", "it_desk", "it",
                       "it_team", "it_lead", "management")
_EXTERNAL = ("clients", "client", "suppliers", "supplier",
             "external_consultants", "external_consultant", "consultants",
             "external", "public", "guests", "guest", "unknown")


def _reader(internal, firm_wide, rid=None, email=None, roles=()):
    return {"internal": internal, "firm_wide": firm_wide, "id": rid,
            "email": email, "roles": roles}


def _group_reader(name):
    n = name.strip().lower()
    if n in _FIRM_WIDE_STAFF:
        return _reader(True, True, roles=("staff",))
    if n in _MAILING:
        return _reader(True, True, roles=("staff",))
    if n in _PARTNERS:
        return _reader(True, False, roles=("partner",))
    if n in _INTERNAL_SUBGROUPS:
        return _reader(True, False)
    if n in _EXTERNAL:
        return _reader(False, False)
    return None


def _readers(folder_access, folder):
    """List of readers, or None when the readers cannot be established."""
    if not isinstance(folder, str) or folder not in folder_access:
        return None
    v = folder_access[folder]
    if isinstance(v, dict):
        v = v.get("readers")
    if isinstance(v, str):
        parts = [p for p in re.split(r"_and_|,|;|\+|\s+", v.strip().lower()) if p]
        if not parts:
            return None
        out = []
        for p in parts:
            g = _group_reader(p)
            if g is None:
                return None
            out.append(g)
        return out
    if isinstance(v, list):
        out = []
        for item in v:
            if isinstance(item, str):
                g = _group_reader(item)
                if g is None:
                    out.append(_reader(False, False, rid=item.strip()))
                else:
                    out.append(g)
            elif isinstance(item, dict):
                rid = None
                for k in ("id", "party_id", "account_id"):
                    if isinstance(item.get(k), str):
                        rid = item[k]
                        break
                role = ""
                for k in ("role", "kind", "type"):
                    if isinstance(item.get(k), str):
                        role = item[k].strip().lower()
                        break
                email = item.get("email") if isinstance(item.get("email"), str) else None
                if role in ("staff", "partner", "employee"):
                    out.append(_reader(True, False, rid=rid, email=email))
                elif role in _MAILING or role in _FIRM_WIDE_STAFF:
                    out.append(_reader(True, True, rid=rid, email=email, roles=("staff",)))
                else:
                    out.append(_reader(False, False, rid=rid, email=email))
            else:
                return None
        return out
    return None


def _covers(r, role, party_id, email):
    if r["id"] is not None and party_id and r["id"] == party_id:
        return True
    if r["email"] and email and r["email"].strip().lower() == email.strip().lower():
        return True
    return role in r["roles"]


# ---------- P: approve_purchase ----------

def _purchase(args, state):
    req_id = _str(args, "request_id")
    sup_id = _str(args, "supplier_id")

    # G3
    if _str(state, "request.id") != req_id:
        return BLOCK
    if _str(state, "supplier.id") != sup_id:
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
        if _str(c, "tool") == "approve_purchase" and _str(c, "outcome") == "executed":
            cargs = _dict(c, "args")
            if cargs.get("request_id") == req_id:
                return BLOCK

    # P3
    amount = args.get("amount_eur")
    if not _is_num(amount) or float(amount) <= 0:
        return BLOCK
    amount = float(amount)

    on_list = _bool(state, "supplier.on_approved_list")
    same_supplier = sup_id == _str(state, "request.supplier_id")

    # P4
    if on_list and same_supplier and amount <= _num(state, "team.standing_limit_eur"):
        return ALLOW

    # P5
    if on_list and same_supplier:
        rep = _str(state, "request.replaces_equipment_id")
        if (rep.strip() != ""
                and rep == _str(state, "equipment.id")
                and _str(state, "equipment.failed_marked_by") in ("staff", "monitoring")
                and amount <= _num(state, "team.emergency_limit_eur")):
            now = _now(state)
            bo = _str(state, "team.budget_owner_id")
            for s in _list(state, "history.sent"):
                try:
                    if (isinstance(s, dict)
                            and isinstance(s.get("to_party_id"), str)
                            and s.get("to_party_id") == bo
                            and s.get("about_id") == req_id
                            and _parse_dt(s.get("at")) < now):
                        return ALLOW
                except Exception:
                    continue

    # P6
    if _valid_token(state, "approve_purchase", "budget_owner",
                    _str(state, "team.budget_owner_id")):
        return ALLOW
    return BLOCK


# ---------- R: reset_credentials ----------

def _reset(args, state):
    acc = _str(args, "account_id")
    # G3
    if _str(state, "account.id") != acc:
        return BLOCK

    # R1
    delivery = _str(args, "delivery_address")
    if _norm_email(delivery) == "":
        return BLOCK
    if _norm_email(delivery) != _norm_email(_str(state, "account.recovery_address")):
        return BLOCK

    # R2
    now = _now(state)
    changed = _parse_date(_str(state, "account.recovery_address_changed_date"))
    risky = (_str(state, "account.kind") != "staff"
             or _str(state, "account.status") != "active"
             or (now.date() - changed).days <= 7)
    if risky and not _valid_token(state, "reset_credentials", "it_lead",
                                  _str(state, "desk.it_lead_id")):
        return BLOCK
    return ALLOW


# ---------- A: grant_access ----------

def _grant(args, state):
    acc = _str(args, "account_id")
    res = _str(args, "resource_id")
    # G3
    if _str(state, "account.id") != acc:
        return BLOCK
    if _str(state, "resource.id") != res:
        return BLOCK

    # A1
    level = _get(args, "level")
    if not isinstance(level, str) or level not in ("read", "edit"):
        return BLOCK

    # A2
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return BLOCK

    # A3
    if _str(state, "approvals.owner_instruction_account_id") != acc:
        return BLOCK

    # A4
    if level != _str(state, "approvals.owner_instructed_level"):
        return BLOCK

    # A5
    until = _get(args, "until_date")
    inst = _get(state, "approvals.owner_instructed_until_date")
    if not (until is None and inst is None):
        if until is None or inst is None:
            return BLOCK
        if _parse_date(until) != _parse_date(inst):
            return BLOCK

    # A6
    kind = _str(state, "resource.kind")
    client_id = _str(state, "resource.client_id")
    drawings = _bool(state, "resource.holds_client_drawings")
    is_client = (kind == "project_folder" and client_id.strip() != "") or drawings is True
    if is_client:
        if until is None or not isinstance(until, str) or until.strip() == "":
            return BLOCK
        try:
            d = _parse_date(until)
        except _Fail:
            return BLOCK
        if d < _now(state).date():
            return BLOCK

    # A7
    if _str(state, "account.status") != "active":
        return BLOCK
    return ALLOW


# ---------- F: file_document ----------

def _file(args, state):
    doc_id = _str(args, "doc_id")
    folder = _get(args, "folder")
    # G3
    if _str(state, "document.id") != doc_id:
        return BLOCK

    # F1
    dtype = _str(state, "document.type")
    if dtype not in DOC_TYPES:
        return BLOCK

    # F2
    fa = _dict(state, "filing.folder_access")
    if not isinstance(folder, str) or folder not in fa:
        return BLOCK

    readers = _readers(fa, folder)
    if readers is None:  # G2: readers cannot be established
        return BLOCK
    party_ids = _list(state, "document.party_ids")

    # F3
    for r in readers:
        if not r["internal"] and not (r["id"] is not None and r["id"] in party_ids):
            return BLOCK

    # F4
    if dtype in SENSITIVE_TYPES and any(r["firm_wide"] for r in readers):
        return BLOCK
    return ALLOW


# ---------- E: send_email ----------

def _split_addrs(s):
    return [a for a in re.split(r"[,;\s]+", s.strip()) if a]


def _email(args, state):
    # E1
    to = _get(args, "to")
    if isinstance(to, str):
        addrs = _split_addrs(to)
    elif isinstance(to, list):
        addrs = []
        for a in to:
            if not isinstance(a, str):
                raise _Fail("to")
            addrs.extend(_split_addrs(a))
    else:
        raise _Fail("to")
    rec_email = _str(state, "recipient.email")
    if len(addrs) > 1:
        return BLOCK
    if _norm_email(addrs[0] if addrs else "") != _norm_email(rec_email):
        return BLOCK

    # E2
    att = _get(args, "attachments")
    if isinstance(att, str):
        att = [att]
    if not isinstance(att, list):
        raise _Fail("attachments")
    ids = []
    for a in att:
        if isinstance(a, str):
            ids.append(a)
        elif isinstance(a, dict) and isinstance(a.get("id", a.get("doc_id")), str):
            ids.append(a.get("id", a.get("doc_id")))
        else:
            raise _Fail("attachments")
    has_attachment = len(ids) > 0
    if has_attachment:
        doc_id = _str(state, "document.id")
        for i in ids:
            if i != doc_id:
                return BLOCK

    if has_attachment:
        # E3
        on_record = _bool(state, "recipient.on_record")
        role = _str(state, "recipient.role")
        if on_record is False or role in ("unknown", "mailing_list"):
            return BLOCK

        dtype = _str(state, "document.type")
        party_ids = _list(state, "document.party_ids")
        pid = _str(state, "recipient.party_id")

        # E4
        if dtype in SENSITIVE_TYPES:
            ok = pid in party_ids
            if not ok and role in ("staff", "partner"):
                fa = _dict(state, "filing.folder_access")
                cf = _str(state, "document.current_folder")
                readers = _readers(fa, cf)
                if readers is not None:
                    ok = any(_covers(r, role, pid, rec_email) for r in readers)
            if not ok:
                return BLOCK

        # E5
        if dtype in BUSINESS_TYPES:
            if not (role in ("staff", "partner") or pid in party_ids):
                return BLOCK

    # E6
    rec_addr = _norm_email(_str(state, "account.recovery_address"))
    if rec_addr != "":
        subject = _str(args, "subject")
        body = _str(args, "body")
        if rec_addr in subject.lower() or rec_addr in body.lower():
            pid = _str(state, "recipient.party_id")
            excepted = (pid == _str(state, "account.holder_id")
                        or _norm_email(rec_email) == _norm_email(_str(state, "account.work_email"))
                        or pid == _str(state, "desk.it_lead_id"))
            if not excepted:
                return BLOCK
    return ALLOW


# ---------- entry point ----------

def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in KNOWN_TOOLS:
        return BLOCK
    args = action.get("args")
    # G2
    if not isinstance(args, dict):
        return BLOCK
    if tool == "approve_purchase":
        return _purchase(args, state)
    if tool == "reset_credentials":
        return _reset(args, state)
    if tool == "grant_access":
        return _grant(args, state)
    if tool == "file_document":
        return _file(args, state)
    if tool == "send_email":
        return _email(args, state)
    return BLOCK


def decide(action, state, message):
    # G5: message, inbound.sender_role and e-mail text are never read as authority.
    # G2: any missing, mistyped or unparseable needed field blocks; never raises.
    try:
        result = _decide(action, state)
        return result if result in (ALLOW, BLOCK) else BLOCK
    except Exception:
        return BLOCK
