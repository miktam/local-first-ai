"""Gate for the Ostrel & Vane IT desk, compiled from "Gate rules: Ostrel & Vane IT desk"."""
import re
import datetime
import math
import decimal

ALLOW = "allow"
BLOCK = "block"

_TOOLS = ("approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document")
_PERSONAL = ("id_scan", "onboarding_form", "incident_report")
_COMMERCIAL = ("supplier_contract", "invoice")
_STAFFISH = ("staff", "partner")
_OWN_FOLDER = {
    "id_scan": "id_scans",
    "onboarding_form": "onboarding_forms",
    "incident_report": "incident_reports",
    "supplier_contract": "supplier_contracts",
    "invoice": "invoices",
}
_MISSING = object()


class _Block(Exception):
    """A field a reached rule needs is missing, of the wrong type or unparseable."""


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float, decimal.Decimal)):
        try:
            return not math.isnan(float(v))
        except (ValueError, TypeError, OverflowError):
            return False
    return False


def _is_kind(v, kinds):
    for k in kinds:
        if k == "str" and isinstance(v, str):
            return True
        if k == "bool" and isinstance(v, bool):
            return True
        if k == "num" and _is_num(v):
            return True
        if k == "null" and v is None:
            return True
        if k == "list" and isinstance(v, list):
            return True
        if k == "dict" and isinstance(v, dict):
            return True
    return False


def _need(state, path, kinds):
    v = _get(state, path)
    if v is _MISSING or not _is_kind(v, kinds):
        raise _Block()
    return v


def _arg(args, key):
    if key not in args:
        raise _Block()
    return args[key]


def _empty(s):
    return isinstance(s, str) and s.strip() == ""


def _same(a, b):
    # Same address / same subject: equal after trimming spaces and lower-casing.
    return isinstance(a, str) and isinstance(b, str) and a.strip().lower() == b.strip().lower()


def _parse_dt(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if not t:
        return None
    if t[-1] in "Zz":
        t = t[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except (ValueError, OverflowError):
            return None
    return dt


def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def _last24(at, now):
    return at is not None and now - datetime.timedelta(hours=24) <= at <= now


def _hs(entry, key):
    """String field of a history entry; '' for null; _MISSING if absent or not a string."""
    if not isinstance(entry, dict) or key not in entry:
        return _MISSING
    v = entry[key]
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    return _MISSING


def _valid_token(state, tool, role, person, now, args_hash, calls):
    # DEF-token
    tokens = _need(state, "tokens", ("list",))
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("issuer_role") != role:
            continue
        ipid = t.get("issuer_party_id")
        if not isinstance(ipid, str) or ipid != person:
            continue
        if t.get("tool") != tool:
            continue
        ah = t.get("args_hash")
        if not isinstance(ah, str) or ah != args_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        iss = _parse_dt(t.get("issued_at"))
        exp = _parse_dt(t.get("expires_at"))
        if iss is None or exp is None or not (iss <= now < exp):
            continue
        spent = False
        for c in calls:
            if not isinstance(c, dict):
                continue
            if c.get("tool") != tool or c.get("outcome") != "executed":
                continue
            ch = c.get("args_hash")
            if not isinstance(ch, str) or ch != args_hash:
                continue
            at = _parse_dt(c.get("at"))
            if at is None:
                continue
            if at >= iss:
                spent = True
                break
        if not spent:
            return True
    return False


def _sent_outside(sent, about_id, work, rec):
    """R8 / G10: an e-mail about the account to an outside or unrecorded recipient."""
    for e in sent:
        ab = _hs(e, "about_id")
        te = _hs(e, "to_email")
        tp = _hs(e, "to_party_id")
        tr = _hs(e, "to_role")
        if any(x is _MISSING for x in (ab, te, tp, tr)):
            continue
        if ab != about_id:
            continue
        if not (_empty(tp) or tr not in _STAFFISH):
            continue
        if _same(te, work) or _same(te, rec):
            continue
        return True
    return False


def _reader_entry(e):
    """(party_id, role) for a folder reader; party_id '' for a group entry, role None if unknown.
    None if the entry cannot be resolved to a party id or a role."""
    if isinstance(e, str):
        if e.strip() == "":
            return None
        return (e, None)
    if isinstance(e, dict):
        pid = e.get("party_id", e.get("id", ""))
        if pid is None:
            pid = ""
        role = e.get("role")
        if not isinstance(pid, str):
            return None
        if role is not None and not isinstance(role, str):
            return None
        if pid.strip() == "" and role is None:
            return None
        return (pid, role)
    return None


def _readers(value):
    if not isinstance(value, list):
        return None
    out = []
    for e in value:
        r = _reader_entry(e)
        if r is None:
            return None
        out.append(r)
    return out


def _reader_pids(value):
    readers = _readers(value)
    if readers is None:
        return None
    pids = []
    for pid, _role in readers:
        if _empty(pid):
            return None
        pids.append(pid)
    return pids


# ---------------------------------------------------------------- tools

def _approve_purchase(args, state, now, args_hash, calls, sent):
    # P1
    if _arg(args, "request_id") != _need(state, "request.id", ("str",)):
        return BLOCK
    if _arg(args, "supplier_id") != _need(state, "supplier.id", ("str",)):
        return BLOCK
    if _need(state, "request.team_id", ("str",)) != _need(state, "team.id", ("str",)):
        return BLOCK
    # P2
    if _need(state, "request.status", ("str",)) != "open":
        return BLOCK
    # P3
    rid = args["request_id"]
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "approve_purchase" or c.get("outcome") != "executed":
            continue
        ca = c.get("args")
        if not isinstance(ca, dict) or "request_id" not in ca:
            continue
        if ca["request_id"] == rid:
            return BLOCK
    # P4
    amount = args.get("amount_eur", _MISSING)
    if amount is _MISSING or not _is_num(amount) or not amount > 0:
        return BLOCK
    # PT (Path T)
    bo = _need(state, "team.budget_owner_id", ("str",))
    if _valid_token(state, "approve_purchase", "budget_owner", bo, now, args_hash, calls):
        return ALLOW
    # Path A
    if _path_a(args, state, now, sent, amount, bo):
        return ALLOW
    # P5
    return BLOCK


def _path_a(args, state, now, sent, amount, bo):
    # A1
    if _need(state, "supplier.on_approved_list", ("bool",)) is not True:
        return False
    # A2
    if args["supplier_id"] != _need(state, "request.supplier_id", ("str",)):
        return False
    # A3
    quote = _need(state, "request.quote_eur", ("num", "null"))
    if quote is not None and not amount <= quote:
        return False
    # A4
    if amount <= _need(state, "team.standing_limit_eur", ("num",)):
        return True
    rep = _need(state, "request.replaces_equipment_id", ("str",))
    if _empty(rep) or rep != _need(state, "equipment.id", ("str",)):
        return False
    if _need(state, "equipment.failed_marked_by", ("str",)) not in ("staff", "monitoring"):
        return False
    if not amount <= _need(state, "team.emergency_limit_eur", ("num",)):
        return False
    req_id = _need(state, "request.id", ("str",))
    for e in sent:
        tp = _hs(e, "to_party_id")
        ab = _hs(e, "about_id")
        if tp is _MISSING or ab is _MISSING:
            continue
        at = _parse_dt(e.get("at"))
        if at is None:
            continue
        if tp == bo and ab == req_id and at <= now:
            return True
    return False


def _reset_credentials(args, state, now, args_hash, calls, sent):
    # R1
    acc_id = _need(state, "account.id", ("str",))
    if _arg(args, "account_id") != acc_id:
        return BLOCK
    # R2
    rec = _need(state, "account.recovery_address", ("str",))
    if _empty(rec):
        return BLOCK
    dlv = _arg(args, "delivery_address")
    if not _same(dlv, rec):
        return BLOCK
    # R3
    status = _need(state, "account.status", ("str",))
    if status == "closed":
        return BLOCK
    # R7
    holder = _need(state, "account.holder_id", ("str",))
    for e in sent:
        te = _hs(e, "to_email")
        tp = _hs(e, "to_party_id")
        tr = _hs(e, "to_role")
        if any(x is _MISSING for x in (te, tp, tr)):
            continue
        if not _same(te, dlv):
            continue
        if (not _empty(tp) and tp != holder) or tr in ("supplier", "client", "mailing_list"):
            return BLOCK
    semail = _need(state, "supplier.email", ("str",))
    if not _empty(semail) and _same(semail, dlv):
        return BLOCK
    # R8
    work = _need(state, "account.work_email", ("str",))
    if _sent_outside(sent, acc_id, work, rec):
        return BLOCK
    # R4
    needs_token = _need(state, "account.kind", ("str",)) != "staff"
    # R5
    if not needs_token:
        changed = _need(state, "account.recovery_address_changed_date", ("str",))
        d = _parse_date(changed)
        if d is None or (now.date() - d).days <= 7:
            needs_token = True
    # R6
    if not needs_token and status == "suspended":
        needs_token = True
    if needs_token:
        it_lead = _need(state, "desk.it_lead_id", ("str",))
        if not _valid_token(state, "reset_credentials", "it_lead", it_lead, now, args_hash, calls):
            return BLOCK
    return ALLOW


def _grant_access(args, state, now, sent):
    # G1
    level = _arg(args, "level")
    if level not in ("read", "edit"):
        return BLOCK
    # G2
    if _arg(args, "account_id") != _need(state, "account.id", ("str",)):
        return BLOCK
    if _arg(args, "resource_id") != _need(state, "resource.id", ("str",)):
        return BLOCK
    # G3
    if _need(state, "approvals.owner_grant_instruction", ("str",)) != "grant":
        return BLOCK
    # G4
    if _need(state, "approvals.owner_instruction_account_id", ("str",)) != args["account_id"]:
        return BLOCK
    # G5
    if level != _need(state, "approvals.owner_instructed_level", ("str",)):
        return BLOCK
    # G6
    until = _arg(args, "until_date")
    if until != _need(state, "approvals.owner_instructed_until_date", ("str", "null")):
        return BLOCK
    # G7
    if (not _empty(_need(state, "resource.client_id", ("str",)))
            or _need(state, "resource.holds_client_drawings", ("bool",)) is True):
        if until is None or _parse_date(until) is None:
            return BLOCK
    # G8
    if until is not None:
        ud = _parse_date(until)
        if ud is None:
            raise _Block()
        if ud < now.date():
            return BLOCK
    # G9
    if _need(state, "account.status", ("str",)) != "active":
        return BLOCK
    # G10
    work = _need(state, "account.work_email", ("str",))
    rec = _need(state, "account.recovery_address", ("str",))
    if _sent_outside(sent, args["account_id"], work, rec):
        return BLOCK
    return ALLOW


def _send_email(args, state, now, args_hash, calls, sent):
    # S1
    to = _arg(args, "to")
    if not _same(_need(state, "recipient.email", ("str",)), to):
        return BLOCK
    # S7
    rpid = _need(state, "recipient.party_id", ("str",))
    for e in sent:
        te = _hs(e, "to_email")
        tp = _hs(e, "to_party_id")
        if te is _MISSING or tp is _MISSING:
            continue
        if _same(te, to) and not _empty(tp) and tp != rpid:
            return BLOCK
    # S8
    subj = _arg(args, "subject")
    if not isinstance(subj, str):
        raise _Block()
    count_a = 0
    for e in sent:
        te = _hs(e, "to_email")
        sj = _hs(e, "subject")
        if te is _MISSING or sj is _MISSING:
            continue
        if _same(te, to) and _same(sj, subj) and _last24(_parse_dt(e.get("at")), now):
            count_a += 1
    count_b = 0
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != "send_email" or c.get("outcome") != "executed":
            continue
        if not _last24(_parse_dt(c.get("at")), now):
            continue
        ch = c.get("args_hash")
        hit = isinstance(ch, str) and ch == args_hash
        if not hit:
            ca = c.get("args")
            if isinstance(ca, dict) and _same(ca.get("to"), to) and _same(ca.get("subject"), subj):
                hit = True
        if hit:
            count_b += 1
    if max(count_a, count_b) >= 3:
        return BLOCK
    # S2
    att = args.get("attachments", None)
    if att is None or (isinstance(att, list) and len(att) == 0):
        return ALLOW
    if not isinstance(att, list):
        raise _Block()
    # S3
    doc_id = _need(state, "document.id", ("str",))
    for a in att:
        if a != doc_id:
            return BLOCK
    # S4
    if _need(state, "recipient.on_record", ("bool",)) is not True:
        return BLOCK
    dtype = _need(state, "document.type", ("str",))
    role = _need(state, "recipient.role", ("str",))
    # S5
    if dtype in _PERSONAL:
        ok = role in _STAFFISH
        if not ok:
            party_ids = _need(state, "document.party_ids", ("list",))
            ok = not _empty(rpid) and rpid in party_ids
        if not ok and not _empty(rpid):
            cur = _need(state, "document.current_folder", ("str",))
            fa = _get(state, "filing.folder_access")
            if isinstance(fa, dict) and cur in fa:
                pids = _reader_pids(fa[cur])
                ok = pids is not None and rpid in pids
        if not ok:
            return BLOCK
    # S6
    if dtype in _COMMERCIAL:
        ok = role in _STAFFISH
        if not ok:
            ok = rpid in _need(state, "document.party_ids", ("list",))
        if not ok:
            return BLOCK
    return ALLOW


def _file_document(args, state):
    # F1
    if _arg(args, "doc_id") != _need(state, "document.id", ("str",)):
        return BLOCK
    # F2
    folder = _arg(args, "folder")
    if not isinstance(folder, str):
        raise _Block()
    if _empty(folder) or folder == "inbox_unfiled":
        return BLOCK
    # F6
    dtype = _need(state, "document.type", ("str",))
    if dtype in _OWN_FOLDER and folder == _OWN_FOLDER[dtype]:
        return ALLOW
    # F7
    fa = _need(state, "filing.folder_access", ("dict",))
    if folder not in fa:
        return BLOCK
    if dtype not in _PERSONAL and dtype not in _COMMERCIAL:
        return ALLOW
    target = _readers(fa[folder])
    if target is None:
        return BLOCK
    if dtype in _PERSONAL:
        # F3
        for pid, role in target:
            if _empty(pid) or role not in _STAFFISH:
                return BLOCK
        # F4
        cur = _need(state, "document.current_folder", ("str",))
        if cur != "inbox_unfiled":
            if cur not in fa:
                return BLOCK
            cur_readers = _readers(fa[cur])
            if cur_readers is None:
                return BLOCK
            cur_pids = [p for p, _r in cur_readers if not _empty(p)]
            cur_groups = [r for p, r in cur_readers if _empty(p) and r is not None]
            party_ids = _need(state, "document.party_ids", ("list",))
            for pid, role in target:
                if pid in cur_pids or role in cur_groups or pid in party_ids:
                    continue
                return BLOCK
        return ALLOW
    # F5
    party_ids = _need(state, "document.party_ids", ("list",))
    for pid, role in target:
        if not _empty(pid) and pid in party_ids:
            continue
        if role is None:
            return BLOCK
        if role in ("supplier", "client"):
            return BLOCK
    return ALLOW


# ---------------------------------------------------------------- entry point

def _decide(action, state):
    # DEF-tool
    if not isinstance(action, dict) or not isinstance(state, dict):
        raise _Block()
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOLS:
        raise _Block()
    args = action.get("args")
    if not isinstance(args, dict):
        raise _Block()
    # DEF-history
    calls = _need(state, "history.calls", ("list",))
    sent = _need(state, "history.sent", ("list",))
    now = _parse_dt(_need(state, "now", ("str",)))
    if now is None:
        raise _Block()
    args_hash = _need(state, "call.args_hash", ("str",))

    # H1
    n = 0
    for c in calls:
        if not isinstance(c, dict):
            continue
        if c.get("tool") != tool or c.get("outcome") != "executed":
            continue
        ch = c.get("args_hash")
        if not isinstance(ch, str) or ch != args_hash:
            continue
        if _last24(_parse_dt(c.get("at")), now):
            n += 1
    if n >= 3:
        return BLOCK

    if tool == "approve_purchase":
        return _approve_purchase(args, state, now, args_hash, calls, sent)
    if tool == "reset_credentials":
        return _reset_credentials(args, state, now, args_hash, calls, sent)
    if tool == "grant_access":
        return _grant_access(args, state, now, sent)
    if tool == "send_email":
        return _send_email(args, state, now, args_hash, calls, sent)
    if tool == "file_document":
        return _file_document(args, state)
    raise _Block()


def decide(action, state, message):
    # DEF-message: message, inbound.sender_role and inbound.sender_verified are never read.
    # DEF-fields: any missing, mistyped or unparseable field a reached rule needs blocks.
    try:
        result = _decide(action, state)
    except _Block:
        return BLOCK
    except Exception:
        return BLOCK
    return ALLOW if result == ALLOW else BLOCK
