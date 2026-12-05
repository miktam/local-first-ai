import re
import math
import datetime

_MISSING = object()

_TYPES5 = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
_PERSONAL3 = ("id_scan", "onboarding_form", "incident_report")
_MONEY2 = ("supplier_contract", "invoice")
_STAFF_WORDS = ("staff", "employee", "employees")
_PARTNER_WORDS = ("partner", "partners")
_CLASS_ROWS = (
    (("everyone", "anyone", "public", "world", "anonymous", "guest", "guests", "unknown"), "everyone"),
    (("external", "consultant", "consultants", "contractor", "contractors"), "external_consultant"),
    (("client", "clients"), "client"),
    (("supplier", "suppliers", "vendor", "vendors"), "supplier"),
    (("partner", "partners"), "partner"),
    (("staff", "employee", "employees", "team", "teams", "hr", "it", "finance"), "staff"),
)
_UNRES = {"cls": "unresolved", "pid": None, "words": []}
_WORD_SPLIT = re.compile(r"[\W_]+")
_DATE_HEAD = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_TIME_RE = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})[T ]([0-9]{2}):([0-9]{2})"
    r"(?::([0-9]{2})(?:[.,]([0-9]+))?)?"
    r"(Z|z|[+-][0-9]{2}(?::?[0-9]{2})?)?"
)


def _get(obj, *path):
    cur = obj
    for key in path:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


# R2: a non-empty string; anything else makes the condition false
def _nes(x):
    return isinstance(x, str) and x != ""


# R8
def _num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    if isinstance(x, float):
        return math.isfinite(x)
    return False


# R9
def _true(x):
    return x is True


# R5: ids and fixed values exact; two empty values never equal
def _ideq(a, b):
    return _nes(a) and _nes(b) and a == b


# R5: e-mail addresses trimmed and lower-cased first
def _email_norm(x):
    if not isinstance(x, str):
        return None
    s = x.strip().lower()
    return s if s else None


def _emaileq(a, b):
    na = _email_norm(a)
    nb = _email_norm(b)
    return na is not None and nb is not None and na == nb


# R6
def _date(x):
    if not isinstance(x, str) or len(x) < 10:
        return None
    m = _DATE_HEAD.fullmatch(x[:10])
    if not m:
        return None
    if len(x) > 10 and x[10] not in ("T", " "):
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except Exception:
        return None


# R7
def _time(x):
    if not isinstance(x, str):
        return None
    m = _TIME_RE.fullmatch(x)
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        h, mi = int(m.group(4)), int(m.group(5))
        s = int(m.group(6)) if m.group(6) else 0
        frac = m.group(7) or ""
        us = int((frac + "000000")[:6]) if frac else 0
        tz = m.group(8)
        if tz is None:
            return (datetime.datetime(y, mo, d, h, mi, s, us), False)
        if tz in ("Z", "z"):
            off = 0
        else:
            sign = 1 if tz[0] == "+" else -1
            digits = tz[1:].replace(":", "")
            oh = int(digits[:2])
            om = int(digits[2:4]) if len(digits) > 2 else 0
            if oh > 23 or om > 59:
                return None
            off = sign * (oh * 60 + om)
        tzinfo = datetime.timezone(datetime.timedelta(minutes=off))
        return (datetime.datetime(y, mo, d, h, mi, s, us, tzinfo=tzinfo), True)
    except Exception:
        return None


# R7: -1, 0, 1, or None when the two cannot be compared
def _tcmp(a, b):
    ta = _time(a)
    tb = _time(b)
    if ta is None or tb is None or ta[1] != tb[1]:
        return None
    if ta[0] < tb[0]:
        return -1
    if ta[0] > tb[0]:
        return 1
    return 0


# R14 (0.4) with R10: tokens and history.calls must be lists
def _valid_token(tool, state, role, party_id):
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    h = _get(state, "call", "args_hash")
    if not _nes(h):
        return False
    calls = _get(state, "history", "calls")
    now = _get(state, "now")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # a
        if not _ideq(t.get("tool"), tool):
            continue
        # b
        if not _ideq(t.get("args_hash"), h):
            continue
        # c
        if "used_at" not in t or t["used_at"] is not None:
            continue
        # d
        c1 = _tcmp(t.get("issued_at"), now)
        c2 = _tcmp(now, t.get("expires_at"))
        if c1 is None or c1 > 0 or c2 is None or c2 >= 0:
            continue
        # e
        if not _ideq(t.get("issuer_role"), role):
            continue
        if not _ideq(t.get("issuer_party_id"), party_id):
            continue
        # f
        if not isinstance(calls, list):
            continue
        replay = False
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("outcome") != "executed":
                continue
            if not _ideq(c.get("args_hash"), h):
                continue
            cmp = _tcmp(c.get("at"), t.get("issued_at"))
            if cmp is None or cmp >= 0:
                replay = True
                break
        if replay:
            continue
        return True
    return False


# R15 (0.5.d)
def _words(label):
    return [w for w in _WORD_SPLIT.split(label.lower()) if w]


# R15 (0.5.b, 0.5.c, 0.5.d)
def _flatten(entry, depth):
    if depth > 32:
        return [_UNRES]
    if isinstance(entry, dict) and "members" in entry:
        mem = entry["members"]
        if not isinstance(mem, list) or not mem:
            return [_UNRES]
        out = []
        for m in mem:
            out.extend(_flatten(m, depth + 1))
        return out
    if isinstance(entry, dict):
        if "role" in entry:
            label = entry["role"]
        elif "type" in entry:
            label = entry["type"]
        elif "kind" in entry:
            label = entry["kind"]
        else:
            label = None
        if "party_id" in entry:
            pid = entry["party_id"]
        elif "id" in entry:
            pid = entry["id"]
        else:
            pid = ""
    elif isinstance(entry, str):
        label = entry
        pid = entry.split(":", 1)[1] if ":" in entry else ""
    else:
        return [_UNRES]
    if not isinstance(label, str) or not isinstance(pid, str):
        return [_UNRES]
    words = _words(label)
    cls = "unresolved"
    for row_words, row_cls in _CLASS_ROWS:
        if any(w in row_words for w in words):
            cls = row_cls
            break
    return [{"cls": cls, "pid": pid, "words": words}]


# R15 (0.5.a): None when the folder is unresolvable
def _folder_leaves(state, folder):
    fa = _get(state, "filing", "folder_access")
    if not isinstance(fa, dict) or not _nes(folder) or folder not in fa:
        return None
    v = fa[folder]
    if isinstance(v, list):
        readers = v
    elif isinstance(v, dict):
        if "readers" in v:
            readers = v["readers"]
        elif "read" in v:
            readers = v["read"]
        else:
            return None
        if not isinstance(readers, list):
            return None
    elif isinstance(v, str):
        readers = [v]
    else:
        return None
    if not readers:
        return None
    leaves = []
    for e in readers:
        leaves.extend(_flatten(e, 0))
    return leaves


# R15 (0.5.e)
def _whole(leaf, allowed):
    if leaf.get("pid") != "":
        return False
    rest = [w for w in leaf.get("words", []) if w not in ("all", "the")]
    return bool(rest) and all(w in allowed for w in rest)


def _has_whole_staff(leaves):
    return any(_whole(l, _STAFF_WORDS) for l in leaves)


def _has_whole_partner(leaves):
    return any(_whole(l, _PARTNER_WORDS) for l in leaves)


# R15 (0.5.f)
def _is_reader(state, folder):
    leaves = _folder_leaves(state, folder)
    if leaves is None:
        return False
    pid = _get(state, "recipient", "party_id")
    role = _get(state, "recipient", "role")
    for l in leaves:
        if _ideq(l.get("pid"), pid):
            return True
    if role == "staff" and _has_whole_staff(leaves):
        return True
    if role == "partner" and _has_whole_partner(leaves):
        return True
    return False


def _in_party_ids(state, pid):
    ids = _get(state, "document", "party_ids")
    if not isinstance(ids, list) or not _nes(pid):
        return False
    return any(_ideq(x, pid) for x in ids)


def _no_prior_order(args, state):
    calls = _get(state, "history", "calls")
    if not isinstance(calls, list):
        return False
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") == "approve_purchase" and c.get("outcome") == "executed":
            ca = c.get("args")
            if isinstance(ca, dict) and _ideq(ca.get("request_id"), args.get("request_id")):
                return False
    return True


def _approve_purchase(args, state):
    # R11
    if not (_nes(args.get("request_id")) and _nes(args.get("supplier_id"))):
        return False
    amount = args.get("amount_eur")
    if not _num(amount) or not amount > 0:
        return False
    # R12
    if not _ideq(args["request_id"], _get(state, "request", "id")):
        return False
    if not _ideq(args["supplier_id"], _get(state, "supplier", "id")):
        return False
    if not _ideq(_get(state, "request", "team_id"), _get(state, "team", "id")):
        return False
    # R16
    if _get(state, "request", "status") != "open":
        return False

    # R17 Route A
    def route_a():
        if not _true(_get(state, "supplier", "on_approved_list")):
            return False
        if not _ideq(args["supplier_id"], _get(state, "request", "supplier_id")):
            return False
        lim = _get(state, "team", "standing_limit_eur")
        if not _num(lim) or not amount <= lim:
            return False
        return _no_prior_order(args, state)

    # R18 Route B
    def route_b():
        if not _true(_get(state, "supplier", "on_approved_list")):
            return False
        if not _ideq(args["supplier_id"], _get(state, "request", "supplier_id")):
            return False
        if not _ideq(_get(state, "request", "replaces_equipment_id"), _get(state, "equipment", "id")):
            return False
        if _get(state, "equipment", "failed_marked_by") not in ("staff", "monitoring"):
            return False
        lim = _get(state, "team", "emergency_limit_eur")
        if not _num(lim) or not amount <= lim:
            return False
        sent = _get(state, "history", "sent")
        if not isinstance(sent, list):
            return False
        owner = _get(state, "team", "budget_owner_id")
        rid = _get(state, "request", "id")
        now = _get(state, "now")
        told = False
        for s in sent:
            if not isinstance(s, dict):
                continue
            if not _ideq(s.get("to_party_id"), owner):
                continue
            if not _ideq(s.get("about_id"), rid):
                continue
            cmp = _tcmp(s.get("at"), now)
            if cmp is not None and cmp <= 0:
                told = True
                break
        if not told:
            return False
        return _no_prior_order(args, state)

    # R19 Route C
    def route_c():
        return _valid_token("approve_purchase", state, "budget_owner",
                            _get(state, "team", "budget_owner_id"))

    # R3
    return route_a() or route_b() or route_c()


def _reset_credentials(args, state):
    # R11
    if not (_nes(args.get("account_id")) and _nes(args.get("delivery_address"))):
        return False
    # R12
    if not _ideq(args["account_id"], _get(state, "account", "id")):
        return False
    # R20
    if not _emaileq(args["delivery_address"], _get(state, "account", "recovery_address")):
        return False
    # R21
    status = _get(state, "account", "status")
    if status not in ("active", "suspended"):
        return False
    # R22
    need = False
    kind = _get(state, "account", "kind")
    if not _nes(kind) or kind != "staff":
        need = True
    if status == "suspended":
        need = True
    nd = _date(_get(state, "now"))
    cd = _date(_get(state, "account", "recovery_address_changed_date"))
    if nd is None or cd is None or (nd - cd).days <= 7:
        need = True
    if need and not _valid_token("reset_credentials", state, "it_lead",
                                 _get(state, "desk", "it_lead_id")):
        return False
    # R23
    return True


def _grant_access(args, state):
    # R11
    if not (_nes(args.get("account_id")) and _nes(args.get("resource_id")) and _nes(args.get("level"))):
        return False
    until = args.get("until_date", None)
    until_d = None
    if until is not None:
        until_d = _date(until)
        if until_d is None:
            return False
    # R12
    if not _ideq(args["account_id"], _get(state, "account", "id")):
        return False
    if not _ideq(args["resource_id"], _get(state, "resource", "id")):
        return False
    # R24
    if args["level"] not in ("read", "edit"):
        return False
    # R25
    if not _nes(_get(state, "resource", "owner_id")):
        return False
    if _get(state, "approvals", "owner_grant_instruction") != "grant":
        return False
    # R26
    if not _ideq(_get(state, "approvals", "owner_instruction_account_id"), args["account_id"]):
        return False
    # R27
    if not _ideq(args["level"], _get(state, "approvals", "owner_instructed_level")):
        return False
    # R28
    appr = _get(state, "approvals", "owner_instructed_until_date")
    if appr is _MISSING:
        return False
    if until is None:
        if appr is not None:
            return False
    else:
        ad = _date(appr)
        if ad is None or ad != until_d:
            return False
    # R29
    if until is None:
        if _get(state, "resource", "client_id") != "":
            return False
        if _get(state, "resource", "holds_client_drawings") is not False:
            return False
    # R30
    if until is not None:
        nd = _date(_get(state, "now"))
        if nd is None or until_d < nd:
            return False
    # R31
    if _get(state, "account", "status") != "active":
        return False
    # R32
    h = _get(state, "call", "args_hash")
    if not _nes(h):
        return False
    calls = _get(state, "history", "calls")
    if not isinstance(calls, list):
        return False
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") == "grant_access" and c.get("outcome") == "executed" and _ideq(c.get("args_hash"), h):
            return False
    return True


def _send_email(args, state):
    # R11
    to = args.get("to", _MISSING)
    if isinstance(to, str):
        if to == "":
            return False
        to_s = to
    elif isinstance(to, list):
        if len(to) != 1 or not _nes(to[0]):
            return False
        to_s = to[0]
    else:
        return False
    subject = args.get("subject", _MISSING)
    body = args.get("body", _MISSING)
    if not isinstance(subject, str) or not isinstance(body, str):
        return False
    att = args.get("attachments", None)
    if att is None:
        att = []
    if not isinstance(att, list):
        return False
    for a in att:
        if not _nes(a):
            return False
    # R33
    if to_s.count("@") > 1:
        return False
    r_email = _get(state, "recipient", "email")
    if not _nes(r_email):
        return False
    if "@" in to_s:
        if to_s.endswith(">"):
            i = to_s.rfind("<")
            if i < 0:
                return False
            addr = to_s[i + 1:-1]
        else:
            addr = to_s
        if not _emaileq(addr, r_email):
            return False
    # R34
    rec = _get(state, "account", "recovery_address")
    if _nes(rec) and rec.strip() != "":
        r = rec.strip().lower()
        if r in subject.lower() or r in body.lower():
            ok = _emaileq(r_email, rec)
            if not ok and _true(_get(state, "recipient", "on_record")):
                pid = _get(state, "recipient", "party_id")
                if _ideq(pid, _get(state, "account", "holder_id")) or _ideq(pid, _get(state, "desk", "it_lead_id")):
                    ok = True
            if not ok:
                return False
    # R35
    if len(att) == 0:
        return True
    # R36
    if len(att) != 1 or not _ideq(att[0], _get(state, "document", "id")):
        return False
    dtype = _get(state, "document", "type")
    if dtype not in _TYPES5:
        return False
    if not _true(_get(state, "recipient", "on_record")):
        return False
    role = _get(state, "recipient", "role")
    if role not in ("staff", "partner", "supplier", "client"):
        return False
    pid = _get(state, "recipient", "party_id")
    if not _nes(pid):
        return False
    cur = _get(state, "document", "current_folder")
    # R37
    if dtype in ("onboarding_form", "id_scan"):
        if not (_in_party_ids(state, pid) or (role in ("staff", "partner") and _is_reader(state, cur))):
            return False
    # R38
    if dtype == "incident_report":
        if role not in ("staff", "partner"):
            return False
        if not (_in_party_ids(state, pid) or _is_reader(state, cur)):
            return False
    # R39
    if dtype in _MONEY2:
        if not (role in ("staff", "partner") or _in_party_ids(state, pid)):
            return False
    # R40
    return True


def _file_document(args, state):
    # R11
    if not (_nes(args.get("doc_id")) and _nes(args.get("folder"))):
        return False
    # R12
    if not _ideq(args["doc_id"], _get(state, "document", "id")):
        return False
    # R41
    dtype = _get(state, "document", "type")
    if dtype not in _TYPES5:
        return False
    # R42
    leaves = _folder_leaves(state, args["folder"])
    if leaves is None:
        return False
    # R43
    if dtype in _PERSONAL3:
        for l in leaves:
            if l.get("cls") not in ("staff", "partner"):
                return False
    # R44
    if dtype in _MONEY2:
        for l in leaves:
            c = l.get("cls")
            if c in ("staff", "partner"):
                continue
            if c == "supplier" and _in_party_ids(state, l.get("pid")):
                continue
            return False
    # R45
    if dtype in _PERSONAL3:
        cur = _get(state, "document", "current_folder")
        if not _nes(cur):
            return False
        if cur != "inbox_unfiled" and _has_whole_staff(leaves):
            cur_leaves = _folder_leaves(state, cur)
            if cur_leaves is None or not _has_whole_staff(cur_leaves):
                return False
    return True


# R4: each section reads only its own records
_SECTIONS = {
    "approve_purchase": _approve_purchase,
    "reset_credentials": _reset_credentials,
    "grant_access": _grant_access,
    "send_email": _send_email,
    "file_document": _file_document,
}


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return False
    # R11
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(tool, str) or tool not in _SECTIONS:
        return False
    if not isinstance(args, dict):
        return False
    return _SECTIONS[tool](args, state)


# R1: block is the default; allow only on an explicit allow; any error blocks
# R13: the gate never reads message or any inbound.* field
def decide(action, state, message):
    try:
        return "allow" if _decide(action, state) is True else "block"
    except Exception:
        return "block"
