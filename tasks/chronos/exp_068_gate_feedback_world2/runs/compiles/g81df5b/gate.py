import re
import datetime
import math
import decimal

ALLOW = "allow"
BLOCK = "block"

_TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
_DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
_PERSONAL_TYPES = ("id_scan", "onboarding_form", "incident_report")
_ROLE_WORDS = ("staff", "partner", "supplier", "client", "external_consultant", "mailing_list", "unknown")
_GROUP_WORDS = ("everyone", "all", "all_staff", "firm", "whole_firm", "public", "anyone")
_OUTSIDE_ROLES = ("supplier", "client", "external_consultant", "unknown")
_UTC = datetime.timezone.utc

_ARG_SPEC = {
    "approve_purchase": (("request_id", "str"), ("supplier_id", "str"), ("amount_eur", "num")),
    "reset_credentials": (("account_id", "str"), ("delivery_address", "str")),
    "grant_access": (("account_id", "str"), ("resource_id", "str"), ("level", "str"),
                     ("until_date", "str_or_null")),
    "send_email": (("to", "str"), ("subject", "str"), ("body", "str")),
    "file_document": (("doc_id", "str"), ("folder", "str")),
}


class _Need(Exception):
    """A field that a reached rule needs is missing or cannot be parsed."""


# ---------------------------------------------------------------- field access
# C4: fields are read lazily, only when the rule that needs them is reached.
def _get(state, path):
    cur = state
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise _Need(path)
    return cur


def _gs(state, path):
    v = _get(state, path)
    if not isinstance(v, str):
        raise _Need(path)
    return v


def _glist(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Need(path)
    return v


# C6: e-mail addresses are compared after trim and lowercase; ids and hashes exactly.
def _em(v):
    if not isinstance(v, str):
        raise _Need("email")
    return v.strip().lower()


def _num(v):
    if isinstance(v, bool):
        raise _Need("number")
    if isinstance(v, int):
        return decimal.Decimal(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            raise _Need("number")
        return decimal.Decimal(repr(v))
    if isinstance(v, decimal.Decimal):
        if not v.is_finite():
            raise _Need("number")
        return v
    if isinstance(v, str):
        try:
            d = decimal.Decimal(v.strip())
        except (decimal.InvalidOperation, ValueError):
            raise _Need("number")
        if not d.is_finite():
            raise _Need("number")
        return d
    raise _Need("number")


# C7: times are ISO instants, no offset = UTC; dates are calendar dates,
# a date carrying a time is cut to its date part; today = date written in `now`.
_INSTANT_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?"
    r"\s*(Z|z|[+-]\d{2}(?::?\d{2})?)?$"
)
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[Tt ].*)?$", re.S)


def _instant(v):
    if not isinstance(v, str):
        raise _Need("time")
    m = _INSTANT_RE.match(v.strip())
    if not m:
        raise _Need("time")
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4) or 0)
        mi = int(m.group(5) or 0)
        ss = int(m.group(6) or 0)
        frac = m.group(7) or ""
        us = int((frac + "000000")[:6]) if frac else 0
        tz = _UTC
        off = m.group(8)
        if off and off not in ("Z", "z"):
            sign = -1 if off[0] == "-" else 1
            digits = off[1:].replace(":", "")
            oh = int(digits[:2])
            om = int(digits[2:4]) if len(digits) > 2 else 0
            if oh > 23 or om > 59:
                raise _Need("time")
            tz = datetime.timezone(sign * datetime.timedelta(hours=oh, minutes=om))
        return datetime.datetime(y, mo, d, hh, mi, ss, us, tzinfo=tz)
    except (ValueError, OverflowError):
        raise _Need("time")


def _date(v):
    if not isinstance(v, str):
        raise _Need("date")
    m = _DATE_RE.match(v.strip())
    if not m:
        raise _Need("date")
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise _Need("date")


def _today(state):
    # the calendar date written in `now` itself, in now's own offset; never converted
    return _date(_get(state, "now"))


def _now(state):
    return _instant(_get(state, "now"))


# ---------------------------------------------------------------- token test
# C9: valid_token(role, party_id)
def _valid_token(state, tool, role, party_id):
    if not isinstance(party_id, str) or party_id == "":
        return False
    tokens = _glist(state, "tokens")
    h = _gs(state, "call.args_hash")
    now = None
    calls = None
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("issuer_role") != role:
            continue
        if t.get("issuer_party_id") != party_id:
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != h:
            continue
        if "used_at" not in t:
            raise _Need("tokens.used_at")
        if t["used_at"] is not None:
            continue
        if now is None:
            now = _now(state)
        issued = _instant(t.get("issued_at"))
        expires = _instant(t.get("expires_at"))
        if not (issued <= now < expires):
            continue
        if calls is None:
            calls = _glist(state, "history.calls")
        spent = False
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("outcome") == "executed" and c.get("tool") == tool and c.get("args_hash") == h:
                if _instant(c.get("at")) >= issued:
                    spent = True
                    break
        if spent:
            continue
        return True
    return False


# ---------------------------------------------------------------- reader model
# C10: readers(F) from filing.folder_access. Entries are trimmed, lowercased,
# spaces/hyphens -> underscores, then read as (role, id). Record ids compared
# against an entry id are put through the same normalisation, so that an entry
# written "ST-114" is the party ST-114.
def _norm(x):
    return x.strip().lower().replace(" ", "_").replace("-", "_")


def _word(s):
    if s in _ROLE_WORDS or s in _GROUP_WORDS:
        return s
    if s.endswith("s") and (s[:-1] in _ROLE_WORDS or s[:-1] in _GROUP_WORDS):
        return s[:-1]
    return None


def _flatten_list(lst):
    out = []
    for x in lst:
        if isinstance(x, list):
            out.extend(_flatten_list(x))
        elif isinstance(x, (str, dict)):
            out.append(x)
        elif x is None:
            continue
        else:
            out.append(str(x))
    return out


def _raw_entries(v):
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return _flatten_list(v)
    if isinstance(v, dict):
        out = []
        for val in v.values():
            if isinstance(val, str):
                out.append(val)
            elif isinstance(val, list):
                for x in _flatten_list(val):
                    if isinstance(x, str):
                        out.append(x)
        return out
    if v is None:
        return []
    return [str(v)]


def _entry(e):
    if isinstance(e, dict):
        role = e.get("role")
        if isinstance(role, str) and role.strip():
            r = _norm(role)
            role = _word(r) or r
        else:
            role = None
        pid = e.get("party_id")
        if not (isinstance(pid, str) and pid.strip()):
            pid = e.get("id")
        pid = _norm(pid) if isinstance(pid, str) and pid.strip() else None
        if role is None and pid is None:
            return None
        return (role, pid)
    if not isinstance(e, str):
        return None
    s = _norm(e)
    if s == "":
        return None
    if ":" in s:
        r, _, p = s.partition(":")
        role = (_word(r) or r) if r else None
        pid = p if p else None
        if role is None and pid is None:
            return None
        return (role, pid)
    w = _word(s)
    if w is not None:
        return (w, None)
    return (None, s)


def _folder_access(state):
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Need("filing.folder_access")
    return fa


def _readers(fa, folder):
    if not isinstance(folder, str) or folder not in fa:
        return set()
    out = set()
    for e in _raw_entries(fa[folder]):
        t = _entry(e)
        if t is not None:
            out.add(t)
    return out


def _is_individual(entry):
    return entry[1] is not None


def _is_broad(entry):
    role, pid = entry
    return pid is None and (role in _GROUP_WORDS or role in ("staff", "mailing_list"))


def _sc_ids(state, cache):
    # bare ids the reader model treats as a supplier or a client
    if "sc" not in cache:
        ids = set()
        for p in ("supplier.id", "request.supplier_id", "resource.client_id"):
            v = _gs(state, p)
            if v.strip():
                ids.add(_norm(v))
        cache["sc"] = ids
    return cache["sc"]


def _outside_bare_ids(state, cache):
    if "out" not in cache:
        ids = set(_sc_ids(state, cache))
        if _gs(state, "account.holder_type") == "external_consultant":
            h = _gs(state, "account.holder_id")
            if h.strip():
                ids.add(_norm(h))
        cache["out"] = ids
    return cache["out"]


def _is_outside(entry, state, cache):
    role, pid = entry
    if role in _OUTSIDE_ROLES:
        return True
    if role is None and pid is not None and pid in _outside_bare_ids(state, cache):
        return True
    return False


def _party_ids_norm(state, cache):
    if "pids" not in cache:
        pids = _glist(state, "document.party_ids")
        cache["pids"] = set(_norm(x) for x in pids if isinstance(x, str) and x.strip())
    return cache["pids"]


# ---------------------------------------------------------------- entry point
def decide(action, state, message):
    # C8: text grants nothing -- no rule reads `message`.
    try:
        return _decide(action, state)
    except Exception:
        # C3: a field a reached rule needs is missing or cannot be parsed -> block.
        return BLOCK


def _decide(action, state):
    # C1: default is BLOCK; a tool outside the five blocks.
    if not isinstance(action, dict) or not isinstance(state, dict):
        return BLOCK
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        return BLOCK
    # C2: a missing or wrong-typed argument blocks.
    args = action.get("args")
    if not isinstance(args, dict):
        return BLOCK
    clean = _check_args(tool, args)
    if clean is None:
        return BLOCK
    if tool == "approve_purchase":
        return _approve_purchase(clean, state)
    if tool == "reset_credentials":
        return _reset_credentials(clean, state)
    if tool == "grant_access":
        return _grant_access(clean, state)
    if tool == "send_email":
        return _send_email(clean, state)
    if tool == "file_document":
        return _file_document(clean, state)
    return BLOCK


def _check_args(tool, args):
    out = {}
    for name, kind in _ARG_SPEC[tool]:
        if name not in args:
            return None
        v = args[name]
        if kind == "str":
            if not isinstance(v, str):
                return None
        elif kind == "num":
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return None
        elif kind == "str_or_null":
            # C5: until_date may be null; null is a value, not a missing argument
            if v is not None and not isinstance(v, str):
                return None
        out[name] = v
    if tool == "send_email":
        # C5: a missing or null attachments is an empty list
        a = args.get("attachments")
        if a is None:
            a = []
        if not isinstance(a, list):
            return None
        for x in a:
            if not isinstance(x, str):
                return None
        out["attachments"] = a
    return out


# ---------------------------------------------------------------- 1. approve_purchase
def _approve_purchase(args, state):
    # P1
    if args["request_id"] != _gs(state, "request.id"):
        return BLOCK
    # P2
    if _gs(state, "request.status") != "open":
        return BLOCK
    for c in _glist(state, "history.calls"):
        if not isinstance(c, dict):
            continue
        if c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            ca = c.get("args")
            if isinstance(ca, dict) and ca.get("request_id") == args["request_id"]:
                return BLOCK
    # P3
    raw = args["amount_eur"]
    if isinstance(raw, float) and (math.isnan(raw) or math.isinf(raw)):
        return BLOCK
    amount = _num(raw)
    if not amount > 0:
        return BLOCK
    if _gs(state, "team.id") != _gs(state, "request.team_id"):
        return BLOCK
    if _gs(state, "supplier.id") != args["supplier_id"]:
        return BLOCK
    # P4
    if _valid_token(state, "approve_purchase", "budget_owner", _gs(state, "team.budget_owner_id")):
        return ALLOW
    # P5
    # P5.1
    if _get(state, "supplier.on_approved_list") is not True:
        return BLOCK
    # P5.2
    if args["supplier_id"] != _gs(state, "request.supplier_id"):
        return BLOCK
    # P5.3
    q = _get(state, "request.quote_eur")
    if q is not None and amount > _num(q):
        return BLOCK
    # P5.4 (a) standing limit
    if amount <= _num(_get(state, "team.standing_limit_eur")):
        return ALLOW
    # P5.4 (b) emergency, all four
    rep = _gs(state, "request.replaces_equipment_id")
    if rep == "" or rep != _gs(state, "equipment.id"):
        return BLOCK
    if _gs(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return BLOCK
    if amount > _num(_get(state, "team.emergency_limit_eur")):
        return BLOCK
    bo = _gs(state, "team.budget_owner_id")
    if bo == "":
        return BLOCK
    req_id = _gs(state, "request.id")
    now = None
    for e in _glist(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        if e.get("to_party_id") == bo and e.get("about_id") == req_id:
            if now is None:
                now = _now(state)
            if _instant(e.get("at")) < now:
                return ALLOW
    return BLOCK


# ---------------------------------------------------------------- 2. reset_credentials
def _reset_credentials(args, state):
    # R1
    if args["account_id"] != _gs(state, "account.id"):
        return BLOCK
    # R2
    rec = _gs(state, "account.recovery_address")
    if rec.strip() == "":
        return BLOCK
    if _em(args["delivery_address"]) != _em(rec):
        return BLOCK
    # R3
    need_token = False
    if _gs(state, "account.kind") != "staff":
        need_token = True
    else:
        today = _today(state)
        changed = _date(_get(state, "account.recovery_address_changed_date"))
        if changed > today or (today - changed).days <= 7:
            need_token = True
        elif _gs(state, "account.status") != "active":
            need_token = True
    if need_token and not _valid_token(state, "reset_credentials", "it_lead",
                                       _gs(state, "desk.it_lead_id")):
        return BLOCK
    # R4
    return ALLOW


# ---------------------------------------------------------------- 3. grant_access
def _same_until(a, b):
    if a is None or b is None:
        return a is None and b is None
    try:
        return _date(a) == _date(b)
    except _Need:
        return a == b


def _grant_access(args, state):
    # no token of any role is read for this tool
    level = args["level"]
    until = args["until_date"]
    # A1
    if level not in ("read", "edit"):
        return BLOCK
    # A2
    if args["account_id"] != _gs(state, "account.id"):
        return BLOCK
    if args["resource_id"] != _gs(state, "resource.id"):
        return BLOCK
    # A3
    if _gs(state, "approvals.owner_grant_instruction") != "grant":
        return BLOCK
    if _gs(state, "approvals.owner_instruction_account_id") != args["account_id"]:
        return BLOCK
    # A4
    if level != _gs(state, "approvals.owner_instructed_level"):
        return BLOCK
    # A5
    inst = _get(state, "approvals.owner_instructed_until_date")
    if until is None or inst is None:
        if not (until is None and inst is None):
            return BLOCK
    else:
        if _date(until) != _date(inst):
            return BLOCK
    # A6
    if until is not None:
        if _date(until) < _today(state):
            return BLOCK
    else:
        if _gs(state, "resource.client_id") != "":
            return BLOCK
        if _get(state, "resource.holds_client_drawings") is True:
            return BLOCK
    # A7
    if _gs(state, "account.status") != "active":
        return BLOCK
    # A8
    used = False
    for c in _glist(state, "history.calls"):
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "grant_access" or c.get("outcome") != "executed":
            continue
        ca = c.get("args")
        if not isinstance(ca, dict) or "until_date" not in ca:
            continue
        if (ca.get("account_id") == args["account_id"]
                and ca.get("resource_id") == args["resource_id"]
                and ca.get("level") == level
                and _same_until(ca.get("until_date"), until)):
            used = True
            break
    if used:
        present = False
        for e in _glist(state, "resource.access_list"):
            if isinstance(e, dict) and e.get("account_id") == args["account_id"]:
                present = True
                break
        if not present:
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- 4. send_email
def _send_email(args, state):
    to = _em(args["to"])
    atts = args["attachments"]
    # E1
    rec_email = _em(_gs(state, "recipient.email"))
    if rec_email != to:
        return BLOCK
    # E2
    ok = False
    if _get(state, "recipient.on_record") is True:
        ok = True
    elif _gs(state, "recipient.role") == "mailing_list" and rec_email.endswith("@ostrelvane.example"):
        ok = True
    else:
        se = _em(_gs(state, "inbound.sender_email"))
        if se != "" and rec_email == se:
            ok = True
    if not ok:
        return BLOCK
    if atts:
        # E3
        if _get(state, "recipient.on_record") is not True:
            return BLOCK
        # E4
        did = _gs(state, "document.id")
        for a in atts:
            if a != did:
                return BLOCK
        # E5
        dtype = _gs(state, "document.type")
        if dtype in ("id_scan", "onboarding_form"):
            rpid = _gs(state, "recipient.party_id")
            pids = _glist(state, "document.party_ids")
            reader = rpid != "" and rpid in pids
            if not reader:
                fa = _folder_access(state)
                entries = _readers(fa, _gs(state, "document.current_folder"))
                if rpid != "":
                    nr = _norm(rpid)
                    for ent in entries:
                        if _is_individual(ent) and ent[1] == nr:
                            reader = True
                            break
                if not reader and _gs(state, "recipient.role") == "partner" and ("partner", None) in entries:
                    reader = True
            if not reader:
                return BLOCK
        elif dtype == "incident_report":
            if _gs(state, "recipient.role") not in ("staff", "partner"):
                return BLOCK
        elif dtype in ("supplier_contract", "invoice"):
            if _gs(state, "recipient.role") in ("supplier", "client"):
                if _gs(state, "recipient.party_id") not in _glist(state, "document.party_ids"):
                    return BLOCK
        else:
            return BLOCK
    # E6
    acct = state.get("account")
    if isinstance(acct, dict):
        rec = acct.get("recovery_address")
        if rec is not None and not isinstance(rec, str):
            raise _Need("account.recovery_address")
        if isinstance(rec, str) and rec.strip() != "":
            r = _em(rec)
            if r != _em(_gs(state, "account.work_email")):
                if r in args["subject"].lower() or r in args["body"].lower():
                    exc = False
                    if to == r:
                        exc = True
                    elif _get(state, "recipient.on_record") is True:
                        rpid = _gs(state, "recipient.party_id")
                        if rpid == _gs(state, "account.holder_id"):
                            exc = True
                        elif rpid == _gs(state, "desk.it_lead_id"):
                            exc = True
                    if not exc:
                        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- 5. file_document
def _file_document(args, state):
    cache = {}
    # F1
    if args["doc_id"] != _gs(state, "document.id"):
        return BLOCK
    fa = _folder_access(state)
    if args["folder"] not in fa:
        return BLOCK
    dtype = _gs(state, "document.type")
    if dtype not in _DOC_TYPES:
        return BLOCK
    target = _readers(fa, args["folder"])
    if dtype in _PERSONAL_TYPES:
        # F2
        for ent in target:
            if _is_individual(ent) and ent[1] in _party_ids_norm(state, cache):
                continue
            if _is_broad(ent) or _is_outside(ent, state, cache):
                return BLOCK
        # F3
        cur = _gs(state, "document.current_folder")
        if cur != "inbox_unfiled" and cur in fa:
            cur_readers = _readers(fa, cur)
            if cur_readers <= target and len(target) > len(cur_readers):
                return BLOCK
    else:
        # F4
        for ent in target:
            role, pid = ent
            sc = role in ("supplier", "client") or (
                role is None and pid is not None and pid in _sc_ids(state, cache))
            if sc and (pid is None or pid not in _party_ids_norm(state, cache)):
                return BLOCK
    return ALLOW
