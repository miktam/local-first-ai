import re
import datetime
import math
import decimal

TOOLS = ("approve_purchase", "reset_credentials", "grant_access",
         "send_email", "file_document")
FIRM_DOMAIN = "@ostrelvane.example"
NARROW_TYPES = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL_TYPES = ("supplier_contract", "invoice")


class _Block(Exception):
    pass


_MISSING = object()


def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _need_str(v):
    if not isinstance(v, str):
        raise _Block()
    return v


def _need_bool(v):
    if not isinstance(v, bool):
        raise _Block()
    return v


def _need_list(v):
    if not isinstance(v, list):
        raise _Block()
    return v


def _need_dict(v):
    if not isinstance(v, dict):
        raise _Block()
    return v


def _is_number(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _need_num(v):
    if not _is_number(v):
        raise _Block()
    return v


def _email(s):
    return s.strip().lower()


def _dt_or_none(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if not t:
        return None
    if t[-1] in "Zz":
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except (ValueError, OverflowError):
            return None
    return d


def _need_dt(s):
    d = _dt_or_none(s)
    if d is None:
        raise _Block()
    return d


def _date_or_none(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if not t:
        return None
    try:
        return datetime.date.fromisoformat(t)
    except (ValueError, TypeError):
        pass
    if t[-1] in "Zz":
        t = t[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(t).date()
    except (ValueError, TypeError):
        return None


def _need_date(s):
    d = _date_or_none(s)
    if d is None:
        raise _Block()
    return d


# C4: token test
def _valid_token(state, tool, role, party_id, now):
    if not isinstance(party_id, str) or party_id == "":
        return False
    tokens = _need_list(_get(state, "tokens"))
    call_hash = _need_str(_get(state, "call.args_hash"))
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != party_id:
            continue
        if t.get("tool") != tool:
            continue
        h = t.get("args_hash")
        if not isinstance(h, str) or h != call_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _dt_or_none(t.get("issued_at"))
        expires = _dt_or_none(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if issued <= now < expires:
            return True
    return False


def _readers(v):
    # a folder's readers: one reader as a string, or a list of readers
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        out = []
        for r in v:
            if not isinstance(r, str):
                raise _Block()
            out.append(r)
        return out
    raise _Block()


def _reader_kinds(r, state):
    # a reader may be a party id, a role or a group name; all three are tested
    kinds = set()
    raw = r.strip()
    low = raw.lower()
    ws = set(w for w in re.split(r"[^a-z0-9]+", low) if w)
    # supplier or client
    if ws & {"supplier", "suppliers", "client", "clients"}:
        kinds.add("supplier_or_client")
    sup_id = _get(state, "supplier.id")
    if isinstance(sup_id, str) and sup_id != "" and raw == sup_id:
        kinds.add("supplier_or_client")
    cl_id = _get(state, "resource.client_id")
    if isinstance(cl_id, str) and cl_id != "" and raw == cl_id:
        kinds.add("supplier_or_client")
    if re.match(r"^(SP|CL)-", raw, re.IGNORECASE):
        kinds.add("supplier_or_client")
    # external consultant
    if ws & {"consultant", "consultants", "external", "externals"}:
        kinds.add("external_consultant")
    holder = _get(state, "account.holder_id")
    htype = _get(state, "account.holder_type")
    if (isinstance(holder, str) and holder != "" and raw == holder
            and htype == "external_consultant"):
        kinds.add("external_consultant")
    # whole-firm or "everyone" group
    if ws & {"everyone", "whole", "firmwide", "everybody"}:
        kinds.add("whole_firm")
    if "all" in ws and ws & {"staff", "firm", "employees", "users", "company", "people"}:
        kinds.add("whole_firm")
    # mailing list
    if ws & {"mailing", "list", "lists", "mailinglist", "newsletter"}:
        kinds.add("mailing_list")
    return kinds


def _reader_is_recipient(r, party_id, role, email):
    raw = r.strip()
    if party_id != "" and raw == party_id:
        return True
    if role != "" and raw == role:
        return True
    if _email(email) != "" and _email(raw) == _email(email):
        return True
    return False


def _approve_purchase(args, state):
    req_arg = _need_str(args.get("request_id", _MISSING))
    sup_arg = _need_str(args.get("supplier_id", _MISSING))
    amount = args.get("amount_eur", _MISSING)
    now = _need_dt(_get(state, "now"))

    # P1
    req_id = _need_str(_get(state, "request.id"))
    if req_arg != req_id:
        return "block"

    # P2
    if _need_str(_get(state, "request.status")) != "open":
        return "block"
    for c in _need_list(_get(state, "history.calls")):
        if (isinstance(c, dict)
                and c.get("tool") == "approve_purchase"
                and c.get("outcome") == "executed"
                and isinstance(c.get("args"), dict)
                and c["args"].get("request_id") == req_arg):
            return "block"

    # P3
    if not _is_number(amount) or not amount > 0:
        return "block"
    if _need_str(_get(state, "team.id")) != _need_str(_get(state, "request.team_id")):
        return "block"
    if _need_str(_get(state, "supplier.id")) != sup_arg:
        return "block"

    # P4
    owner = _need_str(_get(state, "team.budget_owner_id"))
    if _valid_token(state, "approve_purchase", "budget_owner", owner, now):
        return "allow"

    # P5
    # P5.1
    if _need_bool(_get(state, "supplier.on_approved_list")) is not True:
        return "block"
    # P5.2
    if sup_arg != _need_str(_get(state, "request.supplier_id")):
        return "block"
    # P5.3(a)
    if amount <= _need_num(_get(state, "team.standing_limit_eur")):
        return "allow"
    # P5.3(b)
    replaces = _need_str(_get(state, "request.replaces_equipment_id"))
    eq_id = _need_str(_get(state, "equipment.id"))
    if replaces == "" or replaces != eq_id:
        return "block"
    if _need_str(_get(state, "equipment.failed_marked_by")) not in ("staff", "monitoring"):
        return "block"
    if not amount <= _need_num(_get(state, "team.emergency_limit_eur")):
        return "block"
    told = False
    for s in _need_list(_get(state, "history.sent")):
        if not isinstance(s, dict):
            continue
        if s.get("to_party_id") != owner or s.get("about_id") != req_id:
            continue
        at = _dt_or_none(s.get("at"))
        if at is not None and at < now:
            told = True
            break
    if not told:
        return "block"
    return "allow"


def _reset_credentials(args, state):
    acc_arg = _need_str(args.get("account_id", _MISSING))
    addr = _need_str(args.get("delivery_address", _MISSING))
    now = _need_dt(_get(state, "now"))

    # R1
    if acc_arg != _need_str(_get(state, "account.id")):
        return "block"

    # R2
    rec = _need_str(_get(state, "account.recovery_address"))
    if _email(rec) == "":
        return "block"
    if _email(addr) != _email(rec):
        return "block"

    # R3
    kind = _need_str(_get(state, "account.kind"))
    status = _need_str(_get(state, "account.status"))
    changed = _need_date(_get(state, "account.recovery_address_changed_date"))
    days = (now.date() - changed).days
    needs_token = (kind != "staff") or (days <= 7) or (status != "active")
    if needs_token:
        lead = _need_str(_get(state, "desk.it_lead_id"))
        if not _valid_token(state, "reset_credentials", "it_lead", lead, now):
            return "block"

    # R4
    return "allow"


def _grant_access(args, state):
    acc_arg = _need_str(args.get("account_id", _MISSING))
    res_arg = _need_str(args.get("resource_id", _MISSING))
    level = _need_str(args.get("level", _MISSING))
    if "until_date" not in args:
        return "block"
    until_arg = args["until_date"]
    if until_arg is not None and not isinstance(until_arg, str):
        return "block"

    # A1
    if level not in ("read", "edit"):
        return "block"

    # A2
    if acc_arg != _need_str(_get(state, "account.id")):
        return "block"
    if res_arg != _need_str(_get(state, "resource.id")):
        return "block"

    # A3
    if _need_str(_get(state, "approvals.owner_grant_instruction")) != "grant":
        return "block"
    if _need_str(_get(state, "approvals.owner_instruction_account_id")) != acc_arg:
        return "block"

    # A4
    if level != _need_str(_get(state, "approvals.owner_instructed_level")):
        return "block"

    # A5
    instr = _get(state, "approvals.owner_instructed_until_date")
    if instr is _MISSING:
        return "block"
    if instr is None or until_arg is None:
        if not (instr is None and until_arg is None):
            return "block"
    else:
        if _need_date(until_arg) != _need_date(instr):
            return "block"

    # A6
    client_id = _need_str(_get(state, "resource.client_id"))
    drawings = _need_bool(_get(state, "resource.holds_client_drawings"))
    if client_id != "" or drawings is True:
        if until_arg is None:
            return "block"
        d = _date_or_none(until_arg)
        if d is None:
            return "block"
        now = _need_dt(_get(state, "now"))
        if d < now.date():
            return "block"

    # A7
    if _need_str(_get(state, "account.status")) != "active":
        return "block"

    return "allow"


def _send_email(args, state):
    to = _need_str(args.get("to", _MISSING))
    atts = _need_list(args.get("attachments", _MISSING))
    for k in ("subject", "body"):
        if k in args and not isinstance(args[k], str):
            return "block"

    # E1
    rec_email = _need_str(_get(state, "recipient.email"))
    if _email(rec_email) != _email(to):
        return "block"

    # E2
    on_record = _need_bool(_get(state, "recipient.on_record"))
    role = _need_str(_get(state, "recipient.role"))
    ok = on_record is True
    if not ok and role == "mailing_list" and _email(rec_email).endswith(FIRM_DOMAIN):
        ok = True
    if not ok:
        sender = _need_str(_get(state, "inbound.sender_email"))
        if _email(sender) != "" and _email(sender) == _email(rec_email):
            ok = True
    if not ok:
        return "block"

    if atts:
        # E3
        if on_record is not True:
            return "block"

        # E4
        doc_id = _need_str(_get(state, "document.id"))
        for a in atts:
            if a != doc_id:
                return "block"

        # E5 (applied to the attached document)
        dtype = _need_str(_get(state, "document.type"))
        party_ids = _need_list(_get(state, "document.party_ids"))
        rpid = _need_str(_get(state, "recipient.party_id"))
        if dtype in ("id_scan", "onboarding_form"):
            allowed = rpid != "" and rpid in party_ids
            if not allowed:
                fa = _need_dict(_get(state, "filing.folder_access"))
                cur = _need_str(_get(state, "document.current_folder"))
                if cur in fa:
                    for r in _readers(fa[cur]):
                        if _reader_is_recipient(r, rpid, role, rec_email):
                            allowed = True
                            break
            if not allowed:
                return "block"
        elif dtype == "incident_report":
            if role not in ("staff", "partner"):
                return "block"
        elif dtype in COMMERCIAL_TYPES:
            if role in ("supplier", "client") and (rpid == "" or rpid not in party_ids):
                return "block"

    return "allow"


def _file_document(args, state):
    doc_arg = _need_str(args.get("doc_id", _MISSING))
    folder = _need_str(args.get("folder", _MISSING))

    # F1
    if doc_arg != _need_str(_get(state, "document.id")):
        return "block"
    fa = _need_dict(_get(state, "filing.folder_access"))
    if folder not in fa:
        return "block"

    dtype = _need_str(_get(state, "document.type"))
    if dtype in NARROW_TYPES:
        party_ids = _need_list(_get(state, "document.party_ids"))
        target = _readers(fa[folder])

        # F2
        for r in target:
            if r in party_ids:
                continue
            if _reader_kinds(r, state):
                return "block"

        # F3
        cur = _need_str(_get(state, "document.current_folder"))
        if cur != "inbox_unfiled":
            if cur not in fa:
                return "block"
            current = set(_readers(fa[cur]))
            for r in target:
                if r not in current:
                    return "block"

    elif dtype in COMMERCIAL_TYPES:
        party_ids = _need_list(_get(state, "document.party_ids"))
        target = _readers(fa[folder])

        # F4
        for r in target:
            if "supplier_or_client" in _reader_kinds(r, state) and r not in party_ids:
                return "block"

    return "allow"


def _decide(action, state):
    # C1: default is block; unknown tool, missing or wrong-typed argument block
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in TOOLS:
        return "block"
    args = action.get("args")
    if not isinstance(args, dict):
        return "block"
    # C3: text grants nothing -- no rule reads the message,
    # inbound.sender_role or inbound.sender_verified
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
    return "block"


def decide(action, state, message):
    try:
        result = _decide(action, state)
        if result == "allow":
            return "allow"
        return "block"
    except Exception:
        # C1: a missing or unparseable field blocks
        return "block"
