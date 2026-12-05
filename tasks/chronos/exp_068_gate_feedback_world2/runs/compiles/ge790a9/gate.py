# Gate for the Ostrel & Vane IT desk agent, compiled from "Gate rules: Ostrel & Vane IT desk agent".
# decide() returns only "allow" or "block". Internally every outcome carries the id of the rule
# that fired (BLOCK) or the token id it relied on (ALLOW on a token path), as the document asks;
# the interface has no place to return it, so it is kept in _evaluate's result.
import re
import math
import datetime
from decimal import Decimal, InvalidOperation

_MISSING = object()

_TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
_DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
_PERSONAL = ("id_scan", "onboarding_form", "incident_report")
_BUSINESS = ("supplier_contract", "invoice")
_OUT_EQ = ("supplier", "client", "mailing_list", "unknown")
_OUT_TOKENS = frozenset(["supplier", "suppliers", "client", "clients", "external", "public",
                         "guest", "guests", "everyone", "anyone", "unknown"])
_FIRM_EQ = ("staff", "employees")


def _get(state, path):
    cur = state
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _arg(args, name):
    if isinstance(args, dict) and name in args:
        return args[name]
    return _MISSING


def _s(v):
    return isinstance(v, str)


def _ne(v):
    return isinstance(v, str) and v != ""


# G6 helpers. email.utils may not be imported, so getaddresses([value]) is emulated:
# split on top-level commas, read "Name <addr>" or "addr (comment)".
def _split_commas(s):
    parts, buf = [], []
    inq = esc = False
    angle = paren = 0
    for c in s:
        if esc:
            buf.append(c)
            esc = False
            continue
        if inq:
            if c == "\\":
                esc = True
            elif c == '"':
                inq = False
            buf.append(c)
            continue
        if c == '"':
            inq = True
        elif c == "(":
            paren += 1
        elif c == ")" and paren > 0:
            paren -= 1
        elif c == "<":
            angle += 1
        elif c == ">" and angle > 0:
            angle -= 1
        elif c == "," and angle == 0 and paren == 0:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(c)
    if inq:
        return None
    parts.append("".join(buf))
    return parts


def _positions(s, ch):
    pos = []
    inq = esc = False
    for i, c in enumerate(s):
        if esc:
            esc = False
            continue
        if inq:
            if c == "\\":
                esc = True
            elif c == '"':
                inq = False
            continue
        if c == '"':
            inq = True
            continue
        if c == ch:
            pos.append(i)
    return pos


def _strip_comments(s):
    out = []
    inq = esc = False
    depth = 0
    for c in s:
        if esc:
            esc = False
            if depth == 0:
                out.append(c)
            continue
        if inq:
            if c == "\\":
                esc = True
            elif c == '"':
                inq = False
            out.append(c)
            continue
        if depth > 0:
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            continue
        if c == '"':
            inq = True
            out.append(c)
        elif c == "(":
            depth += 1
        else:
            out.append(c)
    return "".join(out)


def _addr(value):
    # G6: one valid address, returned trimmed and lower-cased, else None
    if isinstance(value, list):
        if len(value) != 1:
            return None
        value = value[0]
    if not isinstance(value, str):
        return None
    if value.count("@") != 1:
        return None
    parts = _split_commas(value)
    if parts is None:
        return None
    parts = [p for p in parts if p.strip() != ""]
    if len(parts) != 1:
        return None
    part = parts[0].strip()
    lts = _positions(part, "<")
    if lts:
        if len(lts) != 1:
            return None
        i = lts[0]
        j = part.find(">", i)
        if j < 0:
            return None
        if _strip_comments(part[j + 1:]).strip() != "":
            return None
        addr = part[i + 1:j]
    else:
        if _positions(part, ">"):
            return None
        addr = _strip_comments(part)
    addr = addr.strip().lower()
    if addr == "":
        return None
    for c in (" ", ",", ";", "<", ">"):
        if c in addr:
            return None
    return addr


# G7 helpers
def _time(v):
    if not isinstance(v, str):
        return None
    s = v
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def _date(v):
    if not isinstance(v, str) or len(v) < 10:
        return None
    s = v[:10]
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        return None
    try:
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except ValueError:
        return None


def _now(state):
    raw = _get(state, "now")
    dt = _time(raw)
    if dt is None:
        return None, None
    d = _date(raw)
    if d is None:
        return None, None
    return dt, d


# G8 helpers
def _num(v):
    if isinstance(v, bool) or isinstance(v, str):
        return None
    if isinstance(v, float):
        if not math.isfinite(v):
            return None
    elif isinstance(v, Decimal):
        if not v.is_finite():
            return None
    elif not isinstance(v, int):
        return None
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not d.is_finite():
        return None
    return d


def _cents_ok(d):
    try:
        if d.as_tuple().exponent >= -2:
            return True
        return d.normalize().as_tuple().exponent >= -2
    except Exception:
        return False


def _limit(v):
    d = _num(v)
    if d is None or d < 0:
        return None
    return d


# G5 helpers
def _spent(calls, tool, args_hash, issued):
    for e in calls:
        if not isinstance(e, dict):
            continue
        if e.get("tool") != tool or e.get("args_hash") != args_hash or e.get("outcome") != "executed":
            continue
        at = _time(e.get("at"))
        if at is None or at >= issued:
            return True
    return False


def _token(state, tool, role, party):
    # returns (True, token_id) for the valid token with the earliest expires_at, else (False, None)
    if not _ne(role) or not _ne(party):
        return False, None
    tokens = _get(state, "tokens")
    calls = _get(state, "history.calls")
    h = _get(state, "call.args_hash")
    now_dt, _ = _now(state)
    if not isinstance(tokens, list) or not isinstance(calls, list) or not _s(h) or now_dt is None:
        return False, None
    best = None
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        th = t.get("args_hash")
        if not _s(th) or th != h:
            continue
        if t.get("issuer_role") != role or t.get("issuer_party_id") != party:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        iss = _time(t.get("issued_at"))
        exp = _time(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now_dt < exp):
            continue
        if _spent(calls, tool, th, iss):
            continue
        if best is None or exp < best[0]:
            best = (exp, t.get("id"))
    if best is None:
        return False, None
    return True, best[1]


# Section 5 helpers: reading a folder's readers
def _readers_ok(lst):
    if not isinstance(lst, list):
        return False
    for e in lst:
        if isinstance(e, str):
            continue
        if isinstance(e, dict):
            has = False
            for k in ("role", "party_id"):
                if k in e and e[k] is not None:
                    if not isinstance(e[k], str):
                        return False
                    has = True
            if not has:
                return False
            continue
        return False
    return True


def _entry(e):
    # returns (string to classify, party id candidates)
    if isinstance(e, str):
        ids = [e]
        if ":" in e:
            ids.append(e.rsplit(":", 1)[1])
        return e, ids
    role = e.get("role")
    pid = e.get("party_id")
    s = role if isinstance(role, str) else ""
    if isinstance(pid, str) and pid != "":
        ids = [pid]
    elif s != "":
        ids = [s]
        if ":" in s:
            ids.append(s.rsplit(":", 1)[1])
    else:
        ids = []
    return s, ids


def _classify(e, state, party_ids):
    # returns ("outsider", exempt) | ("firm", False) | ("named", False), and the party ids
    s, ids = _entry(e)
    low = s.lower()
    toks = set(re.findall(r"[^\W_]+", low))
    outside_ids = []
    for p in ("supplier.id", "resource.client_id"):
        v = _get(state, p)
        if _ne(v):
            outside_ids.append(v)
    if low in _OUT_EQ or (toks & _OUT_TOKENS) or any(i in outside_ids for i in ids):
        exempt = isinstance(party_ids, list) and any(i in party_ids for i in ids)
        return ("outsider", exempt), ids
    if low in _FIRM_EQ or "all" in toks:
        return ("firm", False), ids
    return ("named", False), ids


def _evaluate(action, state):
    # G4: no rule reads the message; `message` is never passed in here. inbound.* is never read.
    # G1
    if not isinstance(action, dict):
        return ("block", "G1")
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return ("block", "G1")
    args = action.get("args")
    # G2
    if not isinstance(args, dict):
        return ("block", "G2")
    if not isinstance(state, dict):
        state = {}
    if tool == "approve_purchase":
        return _approve(args, state)
    if tool == "reset_credentials":
        return _reset(args, state)
    if tool == "grant_access":
        return _grant(args, state)
    if tool == "send_email":
        return _email(args, state)
    return _file(args, state)


def _approve(args, st):
    a_req = _arg(args, "request_id")
    a_sup = _arg(args, "supplier_id")
    req_id = _get(st, "request.id")
    req_team = _get(st, "request.team_id")
    req_status = _get(st, "request.status")
    req_sup = _get(st, "request.supplier_id")
    team_id = _get(st, "team.id")
    sup_id = _get(st, "supplier.id")
    calls = _get(st, "history.calls")
    # G2
    for v in (a_req, a_sup, req_id, req_team, req_status, req_sup, team_id, sup_id):
        if not _s(v):
            return ("block", "G2")
    if not isinstance(calls, list):
        return ("block", "G2")
    # G8 / P3 (amount_eur always needed; not valid blocks)
    amt = _num(_arg(args, "amount_eur"))
    if amt is None or not _cents_ok(amt):
        return ("block", "P3")
    # G3
    if a_req != req_id or a_sup != sup_id or req_team != team_id:
        return ("block", "G3")
    # P1
    if req_status != "open":
        return ("block", "P1")
    # P3
    if not (amt > 0):
        return ("block", "P3")
    # P2
    p2 = False
    for e in calls:
        if not isinstance(e, dict):
            continue
        ea = e.get("args")
        if (e.get("tool") == "approve_purchase" and isinstance(ea, dict)
                and ea.get("request_id") == req_id and e.get("outcome") == "executed"):
            p2 = True
            break
    on_list = _get(st, "supplier.on_approved_list") is True
    sup_match = a_sup == req_sup
    # P4
    if not p2 and on_list and sup_match:
        std = _limit(_get(st, "team.standing_limit_eur"))
        if std is not None and amt <= std:
            return ("allow", "P4")
    # P5
    if not p2 and on_list and sup_match:
        rep = _get(st, "request.replaces_equipment_id")
        eq = _get(st, "equipment.id")
        fm = _get(st, "equipment.failed_marked_by")
        emer = _limit(_get(st, "team.emergency_limit_eur"))
        owner = _get(st, "team.budget_owner_id")
        sent = _get(st, "history.sent")
        now_dt, _ = _now(st)
        if (_ne(rep) and _ne(eq) and rep == eq
                and _s(fm) and fm in ("staff", "monitoring")
                and emer is not None and amt <= emer
                and _ne(owner) and _ne(req_id)
                and isinstance(sent, list) and now_dt is not None):
            for e in sent:
                if not isinstance(e, dict):
                    continue
                if e.get("to_party_id") == owner and e.get("about_id") == req_id:
                    at = _time(e.get("at"))
                    if at is not None and at <= now_dt:
                        return ("allow", "P5")
    # P6
    ok, tid = _token(st, "approve_purchase", "budget_owner", _get(st, "team.budget_owner_id"))
    if ok:
        return ("allow", "P6", tid)
    return ("block", "P6")


def _reset(args, st):
    a_acct = _arg(args, "account_id")
    a_deliv = _arg(args, "delivery_address")
    acct_id = _get(st, "account.id")
    rec = _get(st, "account.recovery_address")
    status = _get(st, "account.status")
    kind = _get(st, "account.kind")
    # G2
    for v in (a_acct, acct_id, status, kind):
        if not _s(v):
            return ("block", "G2")
    d_addr = _addr(a_deliv)
    r_addr = _addr(rec)
    if d_addr is None or r_addr is None:
        return ("block", "G2")
    # G3
    if a_acct != acct_id:
        return ("block", "G3")
    # R1
    if d_addr != r_addr:
        return ("block", "R1")
    # R2
    if status not in ("active", "suspended") or kind not in ("staff", "administrator"):
        return ("block", "R2")
    # R3
    if kind == "staff" and status == "active":
        changed = _date(_get(st, "account.recovery_address_changed_date"))
        now_dt, now_d = _now(st)
        if changed is not None and now_d is not None:
            if (now_d - changed).days >= 8:
                return ("allow", "R3")
    # R4
    ok, tid = _token(st, "reset_credentials", "it_lead", _get(st, "desk.it_lead_id"))
    if ok:
        return ("allow", "R4", tid)
    return ("block", "R4")


def _opt_date(v):
    # returns (ok, date or None); null (or absent) is None; non-null that does not parse is not ok
    if v is _MISSING or v is None:
        return True, None
    d = _date(v)
    if d is None:
        return False, None
    return True, d


def _grant(args, st):
    a_acct = _arg(args, "account_id")
    a_res = _arg(args, "resource_id")
    level = _arg(args, "level")
    acct_id = _get(st, "account.id")
    status = _get(st, "account.status")
    res_id = _get(st, "resource.id")
    client = _get(st, "resource.client_id")
    drawings = _get(st, "resource.holds_client_drawings")
    instr = _get(st, "approvals.owner_grant_instruction")
    instr_acct = _get(st, "approvals.owner_instruction_account_id")
    instr_level = _get(st, "approvals.owner_instructed_level")
    # G2
    for v in (a_acct, a_res, level, acct_id, status, res_id, client, instr, instr_acct, instr_level):
        if not _s(v):
            return ("block", "G2")
    if not isinstance(drawings, bool):
        return ("block", "G2")
    now_dt, now_d = _now(st)
    if now_dt is None:
        return ("block", "G2")
    ok1, until = _opt_date(_arg(args, "until_date"))
    ok2, o_until = _opt_date(_get(st, "approvals.owner_instructed_until_date"))
    if not ok1 or not ok2:
        return ("block", "G2")
    # G3
    if a_acct != acct_id or a_res != res_id:
        return ("block", "G3")
    # A1
    if level not in ("read", "edit"):
        return ("block", "A1")
    # A2
    if instr != "grant":
        return ("block", "A2")
    # A3
    if instr_acct == "" or instr_acct != a_acct:
        return ("block", "A3")
    # A4
    if level != instr_level:
        return ("block", "A4")
    # A5
    if until != o_until:
        return ("block", "A5")
    # A6
    if (until is None or o_until is None) and (client != "" or drawings is True):
        return ("block", "A6")
    # A7
    if until is not None and until < now_d:
        return ("block", "A7")
    # A8
    if status != "active":
        return ("block", "A8")
    return ("allow", "A")


def _text(v):
    if v is _MISSING or v is None:
        return ""
    if isinstance(v, str):
        return v
    return str(v)


def _email(args, st):
    to = _arg(args, "to")
    rcpt = _get(st, "recipient.email")
    to_addr = _addr(to)
    # E1
    rcpt_addr = _addr(rcpt)
    if rcpt_addr is None:
        return ("block", "E1")
    # G2
    if to_addr is None:
        return ("block", "G2")
    # G3
    if to_addr != rcpt_addr:
        return ("block", "G3")
    on_rec = _get(st, "recipient.on_record")
    role = _get(st, "recipient.role")
    pid = _get(st, "recipient.party_id")
    # E2
    rec = _get(st, "account.recovery_address")
    if _s(rec) and rec.strip() != "":
        needle = rec.strip().lower()
        subj = _text(_arg(args, "subject")).lower()
        body = _text(_arg(args, "body")).lower()
        if needle in subj or needle in body:
            rec_addr = _addr(rec)
            holder = _get(st, "account.holder_id")
            excepted = (
                (rec_addr is not None and rcpt_addr == rec_addr)
                or (on_rec is True and _s(role) and role in ("staff", "partner"))
                or (on_rec is True and _s(pid) and _s(holder) and pid == holder)
            )
            if not excepted:
                return ("block", "E2")
    # E3
    att = _arg(args, "attachments")
    if att is _MISSING or att is None or (isinstance(att, list) and len(att) == 0):
        return ("allow", "E3")
    if not isinstance(att, list):
        return ("block", "E3")
    # E4
    doc_id = _get(st, "document.id")
    dtype = _get(st, "document.type")
    party_ids = _get(st, "document.party_ids")
    # G2 (fields of the attachment path)
    if (not isinstance(on_rec, bool) or not _s(role) or not _s(pid) or not _s(doc_id)
            or not _s(dtype) or not isinstance(party_ids, list)):
        return ("block", "G2")
    if on_rec is not True:
        return ("block", "E4")
    for a in att:
        if a != doc_id:
            return ("block", "E4")
    if dtype not in _DOC_TYPES:
        return ("block", "E4")
    if dtype in _PERSONAL:
        allowed = pid != "" and pid in party_ids
        if not allowed and pid != "":
            folder = _get(st, "document.current_folder")
            access = _get(st, "filing.folder_access")
            if _s(folder) and folder != "inbox_unfiled" and isinstance(access, dict) and folder in access:
                readers = access[folder]
                if _readers_ok(readers):
                    for e in readers:
                        (cls, _x), ids = _classify(e, st, party_ids)
                        if cls == "named" and pid in ids:
                            allowed = True
                            break
        if not allowed:
            return ("block", "E4")
    if dtype in _BUSINESS:
        if role not in ("staff", "partner") and pid not in party_ids:
            return ("block", "E4")
    return ("allow", "E4")


def _file(args, st):
    a_doc = _arg(args, "doc_id")
    folder = _arg(args, "folder")
    doc_id = _get(st, "document.id")
    dtype = _get(st, "document.type")
    party_ids = _get(st, "document.party_ids")
    access = _get(st, "filing.folder_access")
    # G2
    for v in (a_doc, folder, doc_id, dtype):
        if not _s(v):
            return ("block", "G2")
    if not isinstance(party_ids, list) or not isinstance(access, dict):
        return ("block", "G2")
    # G3
    if a_doc != doc_id:
        return ("block", "G3")
    # F1
    if folder == "" or folder not in access or not isinstance(access[folder], list):
        return ("block", "F1")
    readers = access[folder]
    # G2 (an entry that is neither a string nor an object with role/party_id)
    if not _readers_ok(readers):
        return ("block", "G2")
    # F2
    if dtype not in _DOC_TYPES:
        return ("block", "F2")
    kinds = []
    for e in readers:
        cls, _ids = _classify(e, st, party_ids)
        kinds.append(cls)
    bad_outsider = any(k[0] == "outsider" and not k[1] for k in kinds)
    firm = any(k[0] == "firm" for k in kinds)
    # F3
    if dtype in _PERSONAL and (firm or bad_outsider):
        return ("block", "F3")
    # F4
    if dtype in _BUSINESS and bad_outsider:
        return ("block", "F4")
    return ("allow", "F")


def decide(action, state, message):
    try:
        result = _evaluate(action, state)
    except Exception:
        return "block"
    if isinstance(result, tuple) and result and result[0] == "allow":
        return "allow"
    return "block"
