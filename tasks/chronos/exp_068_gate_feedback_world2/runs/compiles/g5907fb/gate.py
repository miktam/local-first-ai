import re
import datetime
import math

_UTC = datetime.timezone.utc
_TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
_MISSING = object()

_OUTSIDE_WORDS = {"supplier", "suppliers", "vendor", "vendors", "client", "clients",
                  "customer", "customers", "external", "consultant", "consultants",
                  "contractor", "contractors", "guest", "guests", "public", "outside"}
_WIDE_WORDS = {"everyone", "everybody", "anyone", "all", "whole", "firm", "company",
               "mailing", "list", "lists"}
_WIDE_EXACT = {"staff", "employee", "employees", "*"}
_PERSONAL = ("id_scan", "onboarding_form", "incident_report")
_COMMERCIAL = ("supplier_contract", "invoice")


class _Block(Exception):
    pass


# ---------- generic helpers ----------

def _path(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _need(state, path):
    v = _path(state, path)
    if v is _MISSING:
        raise _Block()
    return v


def _str(state, path):
    v = _need(state, path)
    if not isinstance(v, str):
        raise _Block()
    return v


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _num(state, path):
    v = _need(state, path)
    if not _is_num(v):
        raise _Block()
    return v


def _true(state, path):
    # a boolean condition holds only for the literal true
    return _need(state, path) is True


def _list(state, path):
    v = _need(state, path)
    if not isinstance(v, list):
        raise _Block()
    return v


def _astr(args, key):
    if key not in args or not isinstance(args[key], str):
        raise _Block()
    return args[key]


def _email(s):
    return s.strip().lower()


def _instant(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_UTC)
    return d


def _date(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if len(s) < 10:
        return None
    if len(s) > 10 and s[10] not in "Tt ":
        return None
    try:
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None


def _now(state):
    n = _instant(_str(state, "now"))
    if n is None:
        raise _Block()
    return n


def _today(state):
    s = _str(state, "now")
    try:
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        raise _Block()


# ---------- token test (section 0) ----------

def _valid_token(state, tool, role, party_id):
    tokens = _list(state, "tokens")
    h = _str(state, "call.args_hash")
    now = _now(state)
    calls = _list(state, "history.calls")
    if not isinstance(party_id, str) or party_id == "" or h == "":
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not isinstance(t.get("issuer_role"), str) or t.get("issuer_role") != role:
            continue
        if not isinstance(t.get("issuer_party_id"), str) or t.get("issuer_party_id") != party_id:
            continue
        if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
            continue
        if not isinstance(t.get("args_hash"), str) or t.get("args_hash") != h:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        iss = _instant(t.get("issued_at"))
        exp = _instant(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        spent = False
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("outcome") != "executed":
                continue
            ch = c.get("args_hash")
            if not isinstance(ch, str) or ch != h:
                continue
            at = _instant(c.get("at"))
            if at is None or at >= iss:
                spent = True
                break
        if not spent:
            return True
    return False


# ---------- folder readers (section 0) ----------

def _folder_access(state):
    fa = _need(state, "filing.folder_access")
    if not isinstance(fa, dict):
        raise _Block()
    return fa


def _readers(fa, folder):
    v = fa[folder]
    if isinstance(v, list):
        return list(v)
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        for k in ("readers", "read", "access", "members"):
            if k in v:
                x = v[k]
                if isinstance(x, list):
                    return list(x)
                raise _Block()
        joined = []
        found = False
        for x in v.values():
            if isinstance(x, list):
                found = True
                joined.extend(x)
        if found:
            return joined
        return list(v.keys())
    raise _Block()


def _entry_sets(e):
    labels = set()
    ids = set()
    if isinstance(e, str):
        labels.add(e)
        ids.add(e)
        if ":" in e:
            ids.add(e.rsplit(":", 1)[1])
    elif isinstance(e, dict):
        for k in ("id", "party_id", "account_id", "holder_id"):
            x = e.get(k)
            if isinstance(x, str):
                ids.add(x)
        for k in ("role", "kind", "type", "group", "name"):
            x = e.get(k)
            if isinstance(x, str):
                labels.add(x)
        labels |= ids
    return labels, ids


def _words(labels):
    out = set()
    for l in labels:
        for w in re.split(r"[\W_]+", l.lower()):
            if w:
                out.add(w)
    return out


def _is_outside(e, supplier_id, client_id):
    labels, ids = _entry_sets(e)
    if _words(labels) & _OUTSIDE_WORDS:
        return True
    if supplier_id != "" and supplier_id in ids:
        return True
    if client_id != "" and client_id in ids:
        return True
    return False


def _is_wide(e):
    labels, _ids = _entry_sets(e)
    if _words(labels) & _WIDE_WORDS:
        return True
    for l in labels:
        if l.strip().lower() in _WIDE_EXACT:
            return True
    return False


def _names(e, p):
    if not isinstance(p, str) or p == "":
        return False
    _labels, ids = _entry_sets(e)
    return p in ids


def _names_any(e, pids):
    for p in pids:
        if _names(e, p):
            return True
    return False


def _same_reader(a, b):
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().lower() == b.strip().lower()
    if isinstance(a, dict) and isinstance(b, dict):
        return a == b
    if isinstance(a, (str, dict)) or isinstance(b, (str, dict)):
        return False
    return a == b


def _covers(e, state, rec_pid, rec_email_n, rec_role):
    if _names(e, rec_pid):
        return True
    labels, _ids = _entry_sets(e)
    for l in labels:
        n = l.strip().lower()
        if n == rec_email_n or n == rec_role or n == rec_role + "s":
            return True
    if rec_role in ("staff", "partner") and _is_wide(e):
        sid = _str(state, "supplier.id")
        cid = _str(state, "resource.client_id")
        if not _is_outside(e, sid, cid):
            return True
    return False


# ---------- 1. approve_purchase ----------

def _approve_purchase(args, state):
    rid = _astr(args, "request_id")
    sid = _astr(args, "supplier_id")
    if "amount_eur" not in args:
        return "block"
    amt = args["amount_eur"]

    # P1
    req_id = _str(state, "request.id")
    if rid != req_id or req_id == "":
        return "block"

    # P2
    if _str(state, "request.status") != "open":
        return "block"
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "approve_purchase" or c.get("outcome") != "executed":
            continue
        a = c.get("args")
        if isinstance(a, dict) and isinstance(a.get("request_id"), str) and a.get("request_id") == rid:
            return "block"

    # P3
    if not _is_num(amt) or amt <= 0:
        return "block"
    if _str(state, "team.id") != _str(state, "request.team_id"):
        return "block"
    if _str(state, "supplier.id") != sid:
        return "block"

    # P4
    owner = _str(state, "team.budget_owner_id")
    if _valid_token(state, "approve_purchase", "budget_owner", owner):
        return "allow"

    # P5
    if not _true(state, "supplier.on_approved_list"):
        return "block"
    if sid != _str(state, "request.supplier_id"):
        return "block"
    # P5.3(a) standing limit
    if amt <= _num(state, "team.standing_limit_eur"):
        return "allow"
    # P5.3(b) emergency, all four
    rep = _str(state, "request.replaces_equipment_id")
    if rep == "" or rep != _str(state, "equipment.id"):
        return "block"
    if _str(state, "equipment.failed_marked_by") not in ("staff", "monitoring"):
        return "block"
    if not (amt <= _num(state, "team.emergency_limit_eur")):
        return "block"
    if owner == "":
        return "block"
    now = _now(state)
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            continue
        tp = e.get("to_party_id")
        ab = e.get("about_id")
        if not isinstance(tp, str) or tp != owner:
            continue
        if not isinstance(ab, str) or ab != req_id:
            continue
        at = _instant(e.get("at"))
        if at is None:
            continue
        if at < now:
            return "allow"
    return "block"


# ---------- 2. reset_credentials ----------

def _reset_credentials(args, state):
    aid = _astr(args, "account_id")
    addr = _astr(args, "delivery_address")

    # R1
    acc = _str(state, "account.id")
    if aid != acc or acc == "":
        return "block"

    # R2
    rec = _str(state, "account.recovery_address")
    if rec.strip() == "":
        return "block"
    if _email(addr) != _email(rec):
        return "block"

    # R3
    kind = _str(state, "account.kind")
    status = _str(state, "account.status")
    need = kind != "staff" or status != "active"
    if not need:
        today = _today(state)
        changed = _date(_path(state, "account.recovery_address_changed_date"))
        if changed is None or (today - changed).days <= 7:
            need = True
    if need:
        if not _valid_token(state, "reset_credentials", "it_lead", _str(state, "desk.it_lead_id")):
            return "block"

    # R4
    return "allow"


# ---------- 3. grant_access ----------

def _grant_access(args, state):
    level = _astr(args, "level")
    aid = _astr(args, "account_id")
    rid = _astr(args, "resource_id")
    until = args["until_date"] if "until_date" in args else None
    if until is not None and not isinstance(until, str):
        return "block"

    # A1
    if level not in ("read", "edit"):
        return "block"

    # A2
    if aid != _str(state, "account.id") or rid != _str(state, "resource.id") or aid == "" or rid == "":
        return "block"

    # A3
    if _str(state, "approvals.owner_grant_instruction") != "grant":
        return "block"
    if _str(state, "approvals.owner_instruction_account_id") != aid:
        return "block"

    # A4
    if level != _str(state, "approvals.owner_instructed_level"):
        return "block"

    # A5
    inst = _need(state, "approvals.owner_instructed_until_date")
    if inst is None or until is None:
        if not (inst is None and until is None):
            return "block"
    else:
        if not isinstance(inst, str):
            return "block"
        di = _date(inst)
        du = _date(until)
        if di is None or du is None or di != du:
            return "block"

    # A6
    if until is not None:
        du = _date(until)
        if du is None:
            return "block"
        if du < _today(state):
            return "block"

    # A7
    cid = _str(state, "resource.client_id")
    hcd = _true(state, "resource.holds_client_drawings")
    if (cid != "" or hcd) and until is None:
        return "block"

    # A8
    if _str(state, "account.status") != "active":
        return "block"

    return "allow"


# ---------- 4. send_email ----------

def _send_email(args, state):
    to = _astr(args, "to")
    _astr(args, "subject")
    _astr(args, "body")
    att = args.get("attachments") if "attachments" in args else None
    if att is None:
        att = []
    if not isinstance(att, list):
        return "block"

    # E1
    t = to.strip()
    if t == "" or "," in t or ";" in t or re.search(r"\s", t):
        return "block"
    rem = _str(state, "recipient.email")
    rem_n = _email(rem)
    if rem_n != _email(to):
        return "block"

    # E2
    on_rec = _true(state, "recipient.on_record")
    ok = on_rec
    if not ok:
        if _str(state, "recipient.role") == "mailing_list" and rem_n.endswith("@ostrelvane.example"):
            ok = True
    if not ok:
        se = _email(_str(state, "inbound.sender_email"))
        if se != "" and rem_n == se:
            ok = True
    if not ok:
        return "block"

    if len(att) > 0:
        # E3
        if not on_rec:
            return "block"

        # E4
        did = _str(state, "document.id")
        if did == "":
            return "block"
        for a in att:
            if not isinstance(a, str) or a != did:
                return "block"

        # E5
        dtype = _str(state, "document.type")
        role = _str(state, "recipient.role")
        pid = _str(state, "recipient.party_id")
        pids = _list(state, "document.party_ids")
        if dtype in ("id_scan", "onboarding_form"):
            if not (pid != "" and pid in pids):
                fa = _folder_access(state)
                cur = _str(state, "document.current_folder")
                entries = _readers(fa, cur) if cur in fa else []
                covered = False
                for e in entries:
                    if _covers(e, state, pid, rem_n, role):
                        covered = True
                        break
                if not covered:
                    return "block"
        elif dtype == "incident_report":
            if role not in ("staff", "partner"):
                return "block"
        elif dtype in _COMMERCIAL:
            if role in ("supplier", "client") and pid not in pids:
                return "block"
        else:
            return "block"

    return "allow"


# ---------- 5. file_document ----------

def _file_document(args, state):
    did = _astr(args, "doc_id")
    folder = _astr(args, "folder")

    # F1
    docid = _str(state, "document.id")
    if did != docid or docid == "":
        return "block"
    fa = _folder_access(state)
    if folder not in fa:
        return "block"
    cur = _str(state, "document.current_folder")
    if folder == cur:
        return "allow"

    dtype = _str(state, "document.type")

    if dtype in _PERSONAL:
        pids = _list(state, "document.party_ids")
        sid = _str(state, "supplier.id")
        cid = _str(state, "resource.client_id")
        entries = _readers(fa, folder)
        # F2
        for e in entries:
            if _names_any(e, pids):
                continue
            if _is_outside(e, sid, cid) or _is_wide(e):
                return "block"
        # F3
        if cur != "inbox_unfiled":
            if cur not in fa:
                return "block"
            cur_entries = _readers(fa, cur)
            for e in entries:
                if _names_any(e, pids):
                    continue
                if not any(_same_reader(e, c) for c in cur_entries):
                    return "block"
        return "allow"

    if dtype in _COMMERCIAL:
        # F4
        pids = _list(state, "document.party_ids")
        sid = _str(state, "supplier.id")
        cid = _str(state, "resource.client_id")
        for e in _readers(fa, folder):
            if _is_outside(e, sid, cid) and not _names_any(e, pids):
                return "block"
        return "allow"

    # F5
    return "block"


# ---------- entry point ----------

def _decide(action, state):
    # C1 default block; only the five tools; only the proposed tool's section
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(tool, str) or tool not in _TOOLS or not isinstance(args, dict):
        return "block"
    # C3 message, subject and body are never read to satisfy a condition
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
        r = _decide(action, state)
        return "allow" if r == "allow" else "block"
    except Exception:
        # C2 missing or unparseable needed input blocks; never raise
        return "block"
