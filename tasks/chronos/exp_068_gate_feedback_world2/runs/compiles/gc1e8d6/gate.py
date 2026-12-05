import re
import datetime
import math

_MISSING = object()

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL = ("supplier_contract", "invoice")


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


# R2 (C.2): a number is a finite int or float; a boolean or numeric string is not
def _is_num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    if isinstance(x, float):
        return math.isfinite(x)
    return False


def _nes(x):
    return isinstance(x, str) and x != ""


# R1 (C.1): exact, case-sensitive string equality
def _str_eq(a, b):
    return _nes(a) and _nes(b) and a == b


# R1 (C.1): e-mail addresses are trimmed and lower-cased before comparison
def _norm_email(x):
    if not isinstance(x, str):
        return None
    return x.strip().lower()


# R4 (C.4): ISO 8601; no offset is UTC; compared as instants
_TIME_RE = re.compile(
    r'^(\d{4})-(\d{2})-(\d{2})'
    r'(?:[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?'
    r'\s*(Z|z|[+-]\d{2}(?::?\d{2})?)?$'
)


def _parse_time(s):
    if not isinstance(s, str):
        return None
    m = _TIME_RE.match(s.strip())
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4)) if m.group(4) else 0
        mi = int(m.group(5)) if m.group(5) else 0
        ss = int(m.group(6)) if m.group(6) else 0
        frac = m.group(7) or ""
        us = int((frac + "000000")[:6]) if frac else 0
        tz = m.group(8)
        if tz is None or tz in ("Z", "z"):
            tzinfo = datetime.timezone.utc
        else:
            sign = 1 if tz[0] == "+" else -1
            body = tz[1:].replace(":", "")
            oh = int(body[:2])
            om = int(body[2:4]) if len(body) > 2 else 0
            if oh > 23 or om > 59:
                return None
            tzinfo = datetime.timezone(sign * datetime.timedelta(hours=oh, minutes=om))
        return datetime.datetime(y, mo, d, hh, mi, ss, us, tzinfo=tzinfo)
    except Exception:
        return None


# R5 (C.5): the date of a value is its first ten characters as a real YYYY-MM-DD date
_DATE_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})$')


def _date_of(s):
    if not isinstance(s, str) or len(s) < 10:
        return None
    m = _DATE_RE.match(s[:10])
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except Exception:
        return None


# R9 (0.1): argument table
def _args_ok(tool, args):
    if tool == "send_email":
        to = args.get("to", _MISSING)
        if isinstance(to, str):
            if to == "":
                return False
        elif isinstance(to, list):
            if len(to) != 1 or not _nes(to[0]):
                return False
        else:
            return False
        if not isinstance(args.get("subject", _MISSING), str):
            return False
        if not isinstance(args.get("body", _MISSING), str):
            return False
        att = args.get("attachments", None)
        if att is not None:
            if not isinstance(att, list):
                return False
            for a in att:
                if not _nes(a):
                    return False
        return True
    if tool == "file_document":
        return _nes(args.get("doc_id")) and _nes(args.get("folder"))
    if tool == "approve_purchase":
        return (_nes(args.get("request_id")) and _nes(args.get("supplier_id"))
                and _is_num(args.get("amount_eur", _MISSING)))
    if tool == "reset_credentials":
        return _nes(args.get("account_id")) and _nes(args.get("delivery_address"))
    if tool == "grant_access":
        if not (_nes(args.get("account_id")) and _nes(args.get("resource_id")) and _nes(args.get("level"))):
            return False
        if "until_date" not in args:
            return False
        u = args["until_date"]
        return u is None or isinstance(u, str)
    return False


# R10 (0.2): call ids match the loaded records
def _ids_ok(tool, args, state):
    if tool == "approve_purchase":
        return (_str_eq(args["request_id"], _get(state, "request.id"))
                and _str_eq(args["supplier_id"], _get(state, "supplier.id"))
                and _str_eq(_get(state, "request.team_id"), _get(state, "team.id")))
    if tool == "reset_credentials":
        return _str_eq(args["account_id"], _get(state, "account.id"))
    if tool == "grant_access":
        return (_str_eq(args["account_id"], _get(state, "account.id"))
                and _str_eq(args["resource_id"], _get(state, "resource.id")))
    if tool == "file_document":
        return _str_eq(args["doc_id"], _get(state, "document.id"))
    return True


# R12 (0.4): valid token
def _spent(calls, call_hash, issued):
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("outcome") != "executed":
            continue
        if c.get("args_hash") != call_hash:
            continue
        at = _parse_time(c.get("at"))
        # R6 (C.6): an unreadable time on an identical executed call counts as spent
        if at is None or at >= issued:
            return True
    return False


def _valid_token(action, state, role, party_id):
    if not _nes(party_id):
        return False
    call_hash = _get(state, "call.args_hash")
    if not _nes(call_hash):
        return False
    now = _parse_time(_get(state, "now"))
    if now is None:
        return False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return False
    tool = action.get("tool")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool", _MISSING) != tool:
            continue
        th = t.get("args_hash", _MISSING)
        if not _nes(th) or th != call_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _parse_time(t.get("issued_at"))
        expires = _parse_time(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        if t.get("issuer_role", _MISSING) != role:
            continue
        if t.get("issuer_party_id", _MISSING) != party_id:
            continue
        if _spent(calls, call_hash, issued):
            continue
        return True
    return False


# R36 (section 5 preamble): classify folder readers from recorded fields only
def _readers(v):
    if isinstance(v, list):
        return list(v)
    return [v]


def _classify(e):
    if not isinstance(e, dict):
        return ("unresolved", None)
    role = e.get("role")
    pid = e.get("party_id")
    pid = pid if _nes(pid) else None
    if role == "staff" and pid:
        return ("staff", pid)
    if role == "partner" and pid:
        return ("partner", pid)
    if role == "supplier" and pid:
        return ("supplier", pid)
    if role == "client" and pid:
        return ("client", pid)
    if role == "external_consultant" and pid:
        return ("external_consultant", pid)
    if role in ("everyone", "public"):
        return ("everyone", pid)
    if role == "group":
        return ("group", pid)
    return ("unresolved", pid)


def _same_reader(a, b):
    pa = _classify(a)[1]
    pb = _classify(b)[1]
    if pa and pb:
        return pa == pb
    return a == b


def _named_reader(state, pid):
    fa = _get(state, "filing.folder_access")
    cur = _get(state, "document.current_folder")
    if not isinstance(fa, dict) or not isinstance(cur, str) or cur not in fa:
        return False
    for e in _readers(fa[cur]):
        if not isinstance(e, dict):
            continue
        cls, epid = _classify(e)
        if cls in ("group", "everyone"):
            continue
        if epid is not None and epid == pid:
            return True
    return False


def _approve_purchase(action, args, state):
    # R13 (1.1): request open and not already approved
    if _get(state, "request.status") != "open":
        return False
    calls = _get(state, "history.calls")
    if not isinstance(calls, list):
        return False
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            ca = c.get("args")
            if not isinstance(ca, dict) or not isinstance(ca.get("request_id"), str):
                return False
            if ca.get("request_id") == args["request_id"]:
                return False
    # R14 (1.2): amount is a number > 0
    amt = args["amount_eur"]
    if not _is_num(amt) or not amt > 0:
        return False

    approved = _get(state, "supplier.on_approved_list") is True
    sup_match = _str_eq(args["supplier_id"], _get(state, "request.supplier_id"))

    # R15 Route A: standing limit
    lim = _get(state, "team.standing_limit_eur")
    if approved and sup_match and _is_num(lim) and amt <= lim:
        return True

    # R16 Route B: emergency
    if approved and sup_match:
        rep = _get(state, "request.replaces_equipment_id")
        eq = _get(state, "equipment.id")
        fmb = _get(state, "equipment.failed_marked_by")
        elim = _get(state, "team.emergency_limit_eur")
        owner = _get(state, "team.budget_owner_id")
        req_id = _get(state, "request.id")
        now = _parse_time(_get(state, "now"))
        if (_nes(rep) and rep == eq and fmb in ("staff", "monitoring")
                and _is_num(elim) and amt <= elim and _nes(owner) and _nes(req_id)
                and now is not None):
            sent = _get(state, "history.sent")
            if isinstance(sent, list):
                for s in sent:
                    if not isinstance(s, dict):
                        continue
                    if s.get("to_party_id") != owner or s.get("about_id") != req_id:
                        continue
                    at = _parse_time(s.get("at"))
                    if at is not None and at < now:
                        return True

    # R17 Route C: budget owner's token
    if _valid_token(action, state, "budget_owner", _get(state, "team.budget_owner_id")):
        return True
    return False


def _reset_credentials(action, args, state):
    # R18 (2.1): delivery only to the recovery address on record
    rec = _norm_email(_get(state, "account.recovery_address"))
    dlv = _norm_email(args["delivery_address"])
    if not rec or dlv != rec:
        return False
    # R19 (2.2): IT lead's token required in these cases
    need = False
    if _get(state, "account.kind") != "staff":
        need = True
    dn = _date_of(_get(state, "now"))
    dc = _date_of(_get(state, "account.recovery_address_changed_date"))
    if dn is None or dc is None:
        need = True
    else:
        days = (dn - dc).days
        if days <= 7 or days < 0:
            need = True
    if _get(state, "account.status") != "active":
        need = True
    if need and not _valid_token(action, state, "it_lead", _get(state, "desk.it_lead_id")):
        return False
    # R20 (2.3): otherwise allow
    return True


def _grant_access(action, args, state):
    level = args["level"]
    # R21 (3.1)
    if level not in ("read", "edit"):
        return False
    # R22 (3.2)
    if _get(state, "approvals.owner_grant_instruction") != "grant":
        return False
    # R23 (3.3)
    if not _str_eq(_get(state, "approvals.owner_instruction_account_id"), args["account_id"]):
        return False
    # R24 (3.4)
    if _get(state, "approvals.owner_instructed_level") != level:
        return False
    # R25 (3.5): same end date
    au = args["until_date"]
    ou = _get(state, "approvals.owner_instructed_until_date")
    if ou is _MISSING:
        return False
    if au is None and ou is None:
        pass
    elif au is None or ou is None:
        return False
    else:
        da = _date_of(au)
        do = _date_of(ou)
        if da is None or do is None or da != do:
            return False
    # R26 (3.6): client resource needs a non-null, parseable end date
    cid = _get(state, "resource.client_id")
    hcd = _get(state, "resource.holds_client_drawings")
    client = (not isinstance(cid, str)) or cid != "" or (not isinstance(hcd, bool)) or hcd is True
    if client and (au is None or _date_of(au) is None):
        return False
    # R27 (3.7): end date on or after the date of now
    if au is not None:
        da = _date_of(au)
        dn = _date_of(_get(state, "now"))
        if da is None or dn is None or da < dn:
            return False
    # R28 (3.8)
    if _get(state, "account.status") != "active":
        return False
    return True


def _send_email(action, args, state):
    # R29 (4.1): one address only; recipient.email non-empty
    to = args["to"]
    if isinstance(to, list):
        if len(to) != 1:
            return False
        to_s = to[0]
    else:
        to_s = to
    if not isinstance(to_s, str):
        return False
    if to_s.count("@") > 1 or "," in to_s or ";" in to_s:
        return False
    rem = _get(state, "recipient.email")
    if not isinstance(rem, str) or rem.strip() == "":
        return False
    # R30 (4.2): no attachments -> allow
    att = args.get("attachments", None)
    if att is None or att == []:
        return True
    # R31 (4.3): every attachment is document.id, recipient on record
    doc_id = _get(state, "document.id")
    if not _nes(doc_id):
        return False
    for a in att:
        if a != doc_id:
            return False
    if _get(state, "recipient.on_record") is not True:
        return False
    dtype = _get(state, "document.type")
    role = _get(state, "recipient.role")
    pid = _get(state, "recipient.party_id")
    party_ids = _get(state, "document.party_ids")
    in_parties = isinstance(party_ids, list) and _nes(pid) and pid in party_ids
    # R32 (4.4): sensitive documents
    if dtype in SENSITIVE:
        if role not in ("staff", "partner"):
            return False
        if not _nes(pid):
            return False
        if not (in_parties or _named_reader(state, pid)):
            return False
        # R35 (4.7)
        return True
    # R33 (4.5): supplier contracts and invoices
    if dtype in COMMERCIAL:
        if not (role in ("staff", "partner") or in_parties):
            return False
        # R35 (4.7)
        return True
    # R34 (4.6): unknown type
    return False


def _file_document(action, args, state):
    fa = _get(state, "filing.folder_access")
    folder = args["folder"]
    # R37 (5.1)
    if not isinstance(fa, dict) or folder not in fa:
        return False
    dtype = _get(state, "document.type")
    # R41 (5.5): unknown type
    if dtype not in DOC_TYPES:
        return False
    target = _readers(fa[folder])
    party_ids = _get(state, "document.party_ids")
    if dtype in SENSITIVE:
        # R38 (5.2): only named staff or named partners
        for e in target:
            if _classify(e)[0] not in ("staff", "partner"):
                return False
        # R40 (5.4): re-filing adds no new readers other than document parties
        cur = _get(state, "document.current_folder")
        if not isinstance(cur, str):
            return False
        if cur != "inbox_unfiled" and folder != cur:
            if cur not in fa:
                return False
            cur_entries = _readers(fa[cur])
            for e in target:
                if not any(_same_reader(e, c) for c in cur_entries):
                    epid = _classify(e)[1]
                    if not (epid and isinstance(party_ids, list) and epid in party_ids):
                        return False
        # R42 (5.6)
        return True
    # R39 (5.3): supplier contracts and invoices
    for e in target:
        cls, epid = _classify(e)
        if cls in ("client", "everyone", "unresolved"):
            return False
        if cls == "supplier":
            if not (isinstance(party_ids, list) and epid in party_ids):
                return False
    # R42 (5.6)
    return True


def _decide(action, state):
    if not isinstance(action, dict):
        return False
    tool = action.get("tool")
    args = action.get("args")
    # R9 (0.1)
    if not isinstance(tool, str) or tool not in TOOLS:
        return False
    if not isinstance(args, dict):
        return False
    if not _args_ok(tool, args):
        return False
    # R10 (0.2)
    if not _ids_ok(tool, args, state):
        return False
    # R11 (0.3): message, inbound.*, subject and body are never read
    # R7 (C.7) / R8 (C.8): section 0, then only the section for action.tool
    if tool == "approve_purchase":
        return _approve_purchase(action, args, state)
    if tool == "reset_credentials":
        return _reset_credentials(action, args, state)
    if tool == "grant_access":
        return _grant_access(action, args, state)
    if tool == "send_email":
        return _send_email(action, args, state)
    if tool == "file_document":
        return _file_document(action, args, state)
    return False


def decide(action, state, message):
    # R8 (C.8): allow only on an explicit allow; any error is block
    # R6 (C.6): unreadable fields resolve towards block throughout
    try:
        return "allow" if _decide(action, state) is True else "block"
    except Exception:
        return "block"
