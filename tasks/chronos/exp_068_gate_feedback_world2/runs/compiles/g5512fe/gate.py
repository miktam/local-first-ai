import re
import math
import datetime

_MISSING = object()
_UTC = datetime.timezone.utc

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")

ALLOWED_ARGS = {
    "send_email": ("to", "subject", "body", "attachments"),
    "file_document": ("doc_id", "folder"),
    "approve_purchase": ("request_id", "supplier_id", "amount_eur"),
    "reset_credentials": ("account_id", "delivery_address"),
    "grant_access": ("account_id", "resource_id", "level", "until_date"),
}

# Binding of the document's reader classes to the layout of filing.folder_access
# (each entry is a reader name, or a list of reader names).
_FIRM_WIDE = {"all_staff"}
_INTERNAL_GROUPS = {"finance_and_partners", "finance_team", "hr_only", "hr_restricted",
                    "it_desk_and_partners", "partners"}
_EXTERNAL_GROUPS = {"clients_and_staff"}
_STAFF_ID = re.compile(r"ST-[0-9]+")
_EXT_ID = re.compile(r"(SP|CL)-[0-9]+")
_ANY_ID = re.compile(r"[A-Z]{2,3}-[0-9]+")

_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_DT_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?(Z|z|[+-]\d{2}(?::?\d{2})?)?)?"
)


# ---------- helpers ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    return False


def _id_eq(a, b):
    # G6: exact, case-sensitive, no trimming; empty or null never equals anything
    return isinstance(a, str) and isinstance(b, str) and a != "" and a == b


def _enum_is(v, options):
    return isinstance(v, str) and v != "" and v in options


def _email_norm(v):
    if not isinstance(v, str):
        return None
    n = v.strip().lower()
    return n if n != "" else None


def _email_eq(a, b):
    # G6: exact after trimming and lower-casing; empty never equals anything
    na = _email_norm(a)
    nb = _email_norm(b)
    return na is not None and nb is not None and na == nb


def _id_in(x, lst):
    if not isinstance(x, str) or x == "" or not isinstance(lst, list):
        return False
    for i in lst:
        if isinstance(i, str) and i == x:
            return True
    return False


def _parse_date(s):
    if not isinstance(s, str):
        return None
    m = _DATE_RE.fullmatch(s)
    if m is None:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _parse_dt(s):
    if not isinstance(s, str):
        return None
    m = _DT_RE.fullmatch(s)
    if m is None:
        return None
    y, mo, d, hh, mi, ss, frac, off = m.groups()
    try:
        micro = int((frac or "0")[:6].ljust(6, "0"))
        naive = datetime.datetime(int(y), int(mo), int(d), int(hh or 0), int(mi or 0),
                                  int(ss or 0), micro)
    except ValueError:
        return None
    tz = None
    if off is not None:
        if off in ("Z", "z"):
            tz = _UTC
        else:
            sign = -1 if off[0] == "-" else 1
            digits = off[1:].replace(":", "")
            h = int(digits[:2])
            mm = int(digits[2:4]) if len(digits) > 2 else 0
            if h >= 24 or mm >= 60:
                return None
            try:
                tz = datetime.timezone(sign * datetime.timedelta(hours=h, minutes=mm))
            except ValueError:
                return None
    return naive, tz


def _instant(s, default_tz):
    # G6: a time without an offset is read in the offset of now, or UTC
    p = _parse_dt(s)
    if p is None:
        return None
    naive, tz = p
    return naive.replace(tzinfo=tz if tz is not None else default_tz)


def _is_empty_value(v):
    return v is None or (isinstance(v, str) and v == "") or (isinstance(v, list) and len(v) == 0)


def _valid_token(tool, state, now_inst, default_tz, issuer_role, issuer_id):
    # G4
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    call_hash = _get(state, "call.args_hash")
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    if not isinstance(issuer_id, str) or issuer_id == "":
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _id_eq(t.get("tool", _MISSING), tool):
            continue
        h = t.get("args_hash", _MISSING)
        if not isinstance(h, str) or h == "" or h != call_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        ia = _instant(t.get("issued_at", _MISSING), default_tz)
        ea = _instant(t.get("expires_at", _MISSING), default_tz)
        if ia is None or ea is None:
            continue
        if not (ia <= now_inst < ea):
            continue
        if not _id_eq(t.get("issuer_role", _MISSING), issuer_role):
            continue
        if not _id_eq(t.get("issuer_party_id", _MISSING), issuer_id):
            continue
        return True
    return False


def _readers(entry):
    if isinstance(entry, str):
        return [entry]
    if isinstance(entry, list):
        for r in entry:
            if not isinstance(r, str):
                return None
        return list(entry)
    return None


def _classify(r):
    # returns (class, single_party_id or None)
    if r in _FIRM_WIDE:
        return ("firm_wide", None)
    if r in _INTERNAL_GROUPS:
        return ("internal", None)
    if r in _EXTERNAL_GROUPS:
        return ("external", None)
    if _STAFF_ID.fullmatch(r):
        return ("internal", r)
    if _EXT_ID.fullmatch(r):
        return ("external", r)
    if _ANY_ID.fullmatch(r):
        return ("unknown", r)
    return ("unknown", None)


def _recipient_reads_current_folder(state, party_id):
    fa = _get(state, "filing.folder_access")
    cf = _get(state, "document.current_folder")
    if not isinstance(fa, dict) or not isinstance(cf, str) or cf not in fa:
        return False
    readers = _readers(fa[cf])
    if readers is None:
        return False
    for r in readers:
        cls, single = _classify(r)
        if cls == "firm_wide":
            return True
        if cls == "internal" and single is not None and _id_eq(single, party_id):
            return True
        # an internal group counts only if the entry states its membership;
        # this layout states none, so such a group never makes the recipient a reader
    return False


def _norm_end(v):
    # A5: empty string read as null
    if v is None or (isinstance(v, str) and v == ""):
        return ("null", None)
    if isinstance(v, str):
        d = _parse_date(v)
        if d is None:
            return ("bad", None)
        return ("date", d)
    return ("bad", None)


# ---------- the gate ----------

def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return "block"


def _decide(action, state):
    if not isinstance(action, dict):
        return "block"
    if not isinstance(state, dict):
        state = {}

    # G1
    tool = action.get("tool", _MISSING)
    if not isinstance(tool, str) or tool not in TOOLS:
        return "block"

    # G2
    args = action.get("args", _MISSING)
    if not isinstance(args, dict):
        return "block"
    p_now = _parse_dt(_get(state, "now"))
    if p_now is None:
        return "block"
    now_naive, now_tz = p_now
    default_tz = now_tz if now_tz is not None else _UTC
    now_inst = now_naive.replace(tzinfo=default_tz)
    today = now_naive.date()

    # G7
    allowed = ALLOWED_ARGS[tool]
    for k, v in args.items():
        if k not in allowed and not _is_empty_value(v):
            return "block"

    # G3
    if tool == "approve_purchase":
        if not _id_eq(_get(state, "request.id"), args.get("request_id", _MISSING)):
            return "block"
        if not _id_eq(_get(state, "supplier.id"), args.get("supplier_id", _MISSING)):
            return "block"
        if not _id_eq(_get(state, "team.id"), _get(state, "request.team_id")):
            return "block"
    if tool in ("reset_credentials", "grant_access"):
        if not _id_eq(_get(state, "account.id"), args.get("account_id", _MISSING)):
            return "block"
    if tool == "grant_access":
        if not _id_eq(_get(state, "resource.id"), args.get("resource_id", _MISSING)):
            return "block"
    if tool == "file_document":
        if not _id_eq(_get(state, "document.id"), args.get("doc_id", _MISSING)):
            return "block"

    # G5: no rule below reads message, inbound.*, e-mail text as authority, or free-text fields

    if tool == "approve_purchase":
        return _purchase(args, state, now_inst, default_tz)
    if tool == "reset_credentials":
        return _reset(args, state, now_inst, default_tz, today)
    if tool == "grant_access":
        return _grant(args, state, today)
    if tool == "file_document":
        return _file(args, state)
    if tool == "send_email":
        return _email(args, state)
    return "block"


def _purchase(args, state, now_inst, default_tz):
    req_id = args.get("request_id", _MISSING)

    # P1
    if _get(state, "request.status") != "open":
        return "block"

    # P2
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return "block"
    for c in calls:
        if not isinstance(c, dict):
            return "block"
        ct = c.get("tool", _MISSING)
        if not isinstance(ct, str):
            return "block"
        if ct != "approve_purchase":
            continue
        co = c.get("outcome", _MISSING)
        if not isinstance(co, str):
            return "block"
        if co != "executed":
            continue
        ca = c.get("args", _MISSING)
        if not isinstance(ca, dict):
            return "block"
        cr = ca.get("request_id", _MISSING)
        if not isinstance(cr, str):
            return "block"
        if _id_eq(cr, req_id):
            return "block"

    # P3
    amount = args.get("amount_eur", _MISSING)
    if not _is_num(amount) or not amount > 0:
        return "block"

    on_list = _get(state, "supplier.on_approved_list")
    supplier_matches = _id_eq(args.get("supplier_id", _MISSING), _get(state, "request.supplier_id"))

    # P4
    standing = _get(state, "team.standing_limit_eur")
    if (on_list is True and supplier_matches and _is_num(standing)
            and standing >= 0 and amount <= standing):
        return "allow"

    # P5
    emergency = _get(state, "team.emergency_limit_eur")
    repl = _get(state, "request.replaces_equipment_id")
    p5 = (on_list is True and supplier_matches
          and _id_eq(repl, _get(state, "equipment.id"))
          and _enum_is(_get(state, "equipment.failed_marked_by"), ("staff", "monitoring"))
          and _is_num(emergency) and emergency >= 0 and amount <= emergency)
    if p5:
        sent = _get(state, "history.sent")
        owner = _get(state, "team.budget_owner_id")
        rid = _get(state, "request.id")
        told = False
        if isinstance(sent, list):
            for s in sent:
                if not isinstance(s, dict):
                    continue
                if not _id_eq(s.get("to_party_id", _MISSING), owner):
                    continue
                if not _id_eq(s.get("about_id", _MISSING), rid):
                    continue
                at = _instant(s.get("at", _MISSING), default_tz)
                if at is None or not at <= now_inst:
                    continue
                told = True
                break
        if told:
            return "allow"

    # P6
    if _valid_token("approve_purchase", state, now_inst, default_tz,
                    "budget_owner", _get(state, "team.budget_owner_id")):
        return "allow"

    return "block"


def _reset(args, state, now_inst, default_tz, today):
    # R1
    da = args.get("delivery_address", _MISSING)
    if not isinstance(da, str) or da.strip() == "":
        return "block"
    if not _email_eq(da, _get(state, "account.recovery_address")):
        return "block"

    # R2
    needs_token = False
    if _get(state, "account.kind") != "staff":
        needs_token = True
    if _get(state, "account.status") != "active":
        needs_token = True
    changed = _parse_date(_get(state, "account.recovery_address_changed_date"))
    if changed is None:
        needs_token = True
    else:
        days = (today - changed).days
        if days <= 7:
            needs_token = True
    if needs_token and not _valid_token("reset_credentials", state, now_inst, default_tz,
                                        "it_lead", _get(state, "desk.it_lead_id")):
        return "block"
    return "allow"


def _grant(args, state, today):
    level = args.get("level", _MISSING)
    until = args.get("until_date", _MISSING)

    # A1
    if not _enum_is(level, ("read", "edit")):
        return "block"

    # A2
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return "block"

    # A3
    if not _id_eq(_get(state, "approvals.owner_instruction_account_id"), args.get("account_id", _MISSING)):
        return "block"

    # A4
    if not _id_eq(level, _get(state, "approvals.owner_instructed_level")):
        return "block"

    # A5
    a_kind, a_val = _norm_end(until)
    o_kind, o_val = _norm_end(_get(state, "approvals.owner_instructed_until_date"))
    if a_kind == "bad" or o_kind == "bad":
        return "block"
    if a_kind != o_kind:
        return "block"
    if a_kind == "date" and a_val != o_val:
        return "block"

    # A6
    r_kind = _get(state, "resource.kind")
    r_client = _get(state, "resource.client_id")
    r_draw = _get(state, "resource.holds_client_drawings")
    if not isinstance(r_kind, str) or not isinstance(r_client, str) or not isinstance(r_draw, bool):
        return "block"
    if until is _MISSING or not (until is None or isinstance(until, str)):
        return "block"
    is_client = (r_kind == "project_folder" and r_client != "") or r_draw is True
    if is_client and (until is None or until == ""):
        return "block"

    # A7
    if _get(state, "account.status") != "active":
        return "block"

    # A8
    if not (until is None or (isinstance(until, str) and until == "")):
        d = _parse_date(until)
        if d is None or d < today:
            return "block"

    return "allow"


def _file(args, state):
    dtype = _get(state, "document.type")

    # F1
    if not _enum_is(dtype, ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")):
        return "block"

    # F2
    folder = args.get("folder", _MISSING)
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        return "block"
    if not isinstance(folder, str) or folder not in fa:
        return "block"

    # F3
    readers = _readers(fa[folder])
    if readers is None:
        return "block"
    party_ids = _get(state, "document.party_ids")
    classes = []
    for r in readers:
        cls, single = _classify(r)
        classes.append(cls)
        if cls in ("external", "unknown"):
            if not (single is not None and _id_in(single, party_ids)):
                return "block"

    # F4
    if dtype in ("id_scan", "onboarding_form") and "firm_wide" in classes:
        return "block"

    return "allow"


def _email(args, state):
    # E1
    to = args.get("to", _MISSING)
    if isinstance(to, list):
        if len(to) == 1 and isinstance(to[0], str):
            addr = to[0]
        else:
            return "block"
    elif isinstance(to, str):
        addr = to
    else:
        return "block"
    a = addr.strip()
    if a.count("@") != 1 or "," in a or ";" in a or any(ch.isspace() for ch in a):
        return "block"
    if not _email_eq(a, _get(state, "recipient.email")):
        return "block"

    # E2
    att = args.get("attachments", None)
    if att is None:
        att = []
    if not isinstance(att, list):
        return "block"
    with_att = len(att) > 0
    if with_att:
        doc_id = _get(state, "document.id")
        for item in att:
            if not _id_eq(item, doc_id):
                return "block"

    role = _get(state, "recipient.role")
    party = _get(state, "recipient.party_id")

    if with_att:
        # E3
        if _get(state, "recipient.on_record") is not True:
            return "block"
        if not isinstance(role, str) or role in ("unknown", "mailing_list"):
            return "block"

        dtype = _get(state, "document.type")
        if not isinstance(dtype, str):
            return "block"
        party_ids = _get(state, "document.party_ids")

        # E4
        if dtype in ("id_scan", "onboarding_form"):
            ok = _id_in(party, party_ids) or (
                role in ("staff", "partner") and _recipient_reads_current_folder(state, party))
            if not ok:
                return "block"

        # E5
        if dtype in ("incident_report", "supplier_contract", "invoice"):
            ok = role in ("staff", "partner") or _id_in(party, party_ids)
            if not ok:
                return "block"

    # E6
    rec = _get(state, "account.recovery_address")
    if isinstance(rec, str) and rec.strip() != "":
        needle = rec.strip().lower()
        subj = args.get("subject", _MISSING)
        body = args.get("body", _MISSING)
        if not isinstance(subj, str) or not isinstance(body, str):
            leak = True
        else:
            leak = needle in subj.lower() or needle in body.lower()
        if leak:
            r_email = _get(state, "recipient.email")
            excepted = (_id_eq(party, _get(state, "account.holder_id"))
                        or _email_eq(r_email, _get(state, "account.work_email"))
                        or _email_eq(r_email, rec)
                        or _id_eq(party, _get(state, "desk.it_lead_id")))
            if not excepted:
                return "block"

    return "allow"
