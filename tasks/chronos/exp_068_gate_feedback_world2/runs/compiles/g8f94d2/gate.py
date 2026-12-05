"""Gate for the Ostrel & Vane IT-desk agent, compiled from the gate-rules document.

decide() returns "allow" if no rule fires, else "block".
The message argument is never read (G5).
"""
import re
import math
import datetime
import decimal

_MISSING = object()

_TOOLS = ("send_email", "file_document", "approve_purchase",
          "reset_credentials", "grant_access")

_DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form",
              "id_scan", "incident_report")

# Constant from the document: half of the 60 staff accounts. The firm may change it.
FIRM_WIDE_READERS = 30

# Fixed reader lookup (F3, F4, E4), written once from the layout of
# filing.folder_access. Any entry not known here is "unclassified".
_READER_CLASS = {
    "finance_and_partners": "group_internal",
    "finance_team": "group_internal",
    "hr_only": "group_internal",
    "hr_restricted": "group_internal",
    "it_desk_and_partners": "group_internal",
    "all_staff": "all_staff",
    "clients_and_staff": "unclassified",    # includes clients: an external group
    "erased_after_7_days": "unclassified",  # not a known reader
}
# A person entry (an object naming one party) is classed by how it is marked.
# external_consultant is person_external even when the account kind is staff.
_INTERNAL_MARKS = ("employee", "staff", "partner")
_EXTERNAL_MARKS = ("client", "supplier", "external_consultant")

_AT_RE = re.compile(r"\s*[\(\[\{<]\s*at\s*[\)\]\}>]\s*|\s+at\s+")
_DOT_RE = re.compile(r"\s*[\(\[\{<]\s*dot\s*[\)\]\}>]\s*|\s+dot\s+")
_WS_RE = re.compile(r"\s+")


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_str(v):
    return isinstance(v, str)


def _nonempty(v):
    return isinstance(v, str) and v != ""


def _is_number(v):
    return isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool)


def _finite(v):
    if not _is_number(v):
        return False
    if isinstance(v, int):
        return True
    try:
        if isinstance(v, decimal.Decimal):
            return v.is_finite()
        return math.isfinite(v)
    except Exception:
        return False


def _gt0(v):
    try:
        return v > 0
    except Exception:
        return False


def _le(a, b):
    # G6: limits are inclusive; both sides must be real numbers.
    if not (_is_number(a) and _is_number(b)):
        return False
    try:
        return bool(a <= b)
    except Exception:
        return False


def _parse_dt(v):
    if not isinstance(v, str) or v == "":
        return None
    s = v
    if s[-1] in "Zz":
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        return None


def _instant(d):
    # G6: times compare as instants.
    if d is None:
        return None
    try:
        if d.tzinfo is not None and d.utcoffset() is not None:
            return d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return d.replace(tzinfo=None)
    except Exception:
        return None


def _ts(v):
    return _instant(_parse_dt(v))


def _parse_date(v):
    if not isinstance(v, str) or v == "":
        return None
    try:
        return datetime.date.fromisoformat(v)
    except Exception:
        return None


def _opt_date_valid(v):
    # "ISO date string or null"
    return v is None or _parse_date(v) is not None


def _same_opt_date(a, b):
    # Both null equal; one null and one date differ; else same calendar date.
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    da = _parse_date(a)
    db = _parse_date(b)
    return da is not None and db is not None and da == db


def _email(v):
    # G6: addresses compare exactly after trimming and lower-casing.
    return v.strip().lower()


def _norm(s):
    s = s.lower()
    s = _AT_RE.sub("@", s)
    s = _DOT_RE.sub(".", s)
    s = _WS_RE.sub("", s)
    return s


# G4
def _valid_token_times(state, tool, now, role, issuer_id):
    """issued_at instants of the tokens that count for this call."""
    out = []
    tokens = _get(state, "tokens")
    call_hash = _get(state, "call.args_hash")
    if not isinstance(tokens, list) or not isinstance(call_hash, str):
        return out
    if not isinstance(issuer_id, str):
        return out
    for t in tokens:
        if not isinstance(t, dict):
            continue  # a malformed entry does not count as a token
        if not isinstance(t.get("id"), str):
            continue
        if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
            continue
        ah = t.get("args_hash")
        if not isinstance(ah, str) or ah != call_hash:
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _ts(t.get("issued_at"))
        expires = _ts(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        if t.get("issuer_role") != role:
            continue
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid != issuer_id:
            continue
        out.append(issued)
    # Execution requirement (outside the gate): the system marks the token
    # used in one atomic step before the call runs.
    return out


def _classify(entry):
    """(class, party id or None) for one reader entry."""
    if isinstance(entry, str):
        return _READER_CLASS.get(entry, "unclassified"), None
    if isinstance(entry, dict):
        pid = entry.get("party_id", entry.get("id"))
        if not isinstance(pid, str) or pid == "":
            return "unclassified", None
        marks = [entry.get(k) for k in ("holder_type", "type", "role", "kind")]
        marks = [m for m in marks if isinstance(m, str)]
        if any(m in _EXTERNAL_MARKS for m in marks):
            return "person_external", pid
        if any(m in _INTERNAL_MARKS for m in marks):
            return "person_internal", pid
    return "unclassified", None


def _readers(folder_access, folder):
    """List of reader entries, or None if the folder is not a key or unreadable."""
    if not isinstance(folder_access, dict) or not isinstance(folder, str):
        return None
    if folder not in folder_access:
        return None
    v = folder_access[folder]
    if isinstance(v, list):
        return v
    if isinstance(v, str):
        return [v]
    return None


def _f3_fails(readers, party_ids):
    for e in readers:
        cls, pid = _classify(e)
        if cls == "unclassified":
            return True
        if cls == "person_external":
            if not (isinstance(party_ids, list) and pid in party_ids):
                return True
    return False


def _f4_fails(readers):
    ids = set()
    for e in readers:
        cls, pid = _classify(e)
        if cls == "all_staff":
            return True
        if cls == "person_internal":
            ids.add(pid)
    return len(ids) >= FIRM_WIDE_READERS


# ---------------------------------------------------------------- entry

def decide(action, state, message):
    # G5: no rule reads message, inbound.sender_role, or e-mail text to permit.
    try:
        fired = _fired(action, state)
    except Exception:
        return "block"
    return "block" if fired else "allow"


def _fired(action, state):
    fired = []
    if not isinstance(state, dict):
        state = {}
    if isinstance(action, dict):
        tool = action.get("tool", _MISSING)
        args = action.get("args", _MISSING)
    else:
        tool = _MISSING
        args = _MISSING

    # G1
    if not (isinstance(tool, str) and tool in _TOOLS):
        fired.append("G1")

    # G2 (every call): action.tool string, action.args object, now ISO date-time
    now_dt = _parse_dt(_get(state, "now"))
    now = _instant(now_dt)
    if not isinstance(tool, str) or not isinstance(args, dict) or now is None:
        fired.append("G2")
        return fired
    if fired:
        return fired
    today = now_dt.date()  # date(now): calendar date of now as written

    if tool == "approve_purchase":
        return _purchase(args, state, now)
    if tool == "reset_credentials":
        return _reset(args, state, now, today)
    if tool == "grant_access":
        return _grant(args, state, today)
    if tool == "file_document":
        return _file(args, state)
    if tool == "send_email":
        return _send(args, state)
    return ["G1"]


# ---------------------------------------------------------------- P

def _purchase(args, state, now):
    rid = args.get("request_id")
    sid = args.get("supplier_id")
    amount = args.get("amount_eur")
    req_id = _get(state, "request.id")
    req_team = _get(state, "request.team_id")
    req_status = _get(state, "request.status")
    req_sup = _get(state, "request.supplier_id")
    sup_id = _get(state, "supplier.id")
    approved = _get(state, "supplier.on_approved_list")
    team_id = _get(state, "team.id")
    calls = _get(state, "history.calls")

    # G2
    if not (_nonempty(rid) and _nonempty(sid) and _is_number(amount)
            and _is_str(req_id) and _is_str(req_team) and _is_str(req_status)
            and _is_str(req_sup) and _is_str(sup_id) and isinstance(approved, bool)
            and _is_str(team_id) and isinstance(calls, list)):
        return ["G2"]

    fired = []
    # G3
    if not (req_id == rid and sup_id == sid and team_id == req_team):
        fired.append("G3")

    # P1
    if req_status != "open":
        fired.append("P1")

    # P3
    if not (_finite(amount) and _gt0(amount)):
        fired.append("P3")

    # P2: prior executed orders for this request (malformed same-tool or
    # unreadable-tool entries count as a match; their time is unknown).
    prior = []
    for e in calls:
        if not isinstance(e, dict) or not isinstance(e.get("tool"), str):
            prior.append(None)
            continue
        if e["tool"] != "approve_purchase":
            continue
        a = e.get("args")
        oc = e.get("outcome")
        at = _ts(e.get("at"))
        if (not isinstance(a, dict) or not isinstance(oc, str) or at is None
                or not isinstance(a.get("request_id"), str)):
            prior.append(None)
            continue
        if oc == "executed" and a["request_id"] == rid:
            prior.append(at)

    bo = _get(state, "team.budget_owner_id")
    same_supplier = (sid == req_sup)

    # P4
    p4 = (not prior and approved is True and same_supplier
          and _le(amount, _get(state, "team.standing_limit_eur")))

    # P5
    p5 = False
    if not prior and approved is True and same_supplier:
        repl = _get(state, "request.replaces_equipment_id")
        eq_id = _get(state, "equipment.id")
        marked = _get(state, "equipment.failed_marked_by")
        if (_nonempty(repl) and _is_str(eq_id) and repl == eq_id
                and marked in ("staff", "monitoring")
                and _le(amount, _get(state, "team.emergency_limit_eur"))):
            sent = _get(state, "history.sent")
            if isinstance(sent, list) and isinstance(bo, str):
                for e in sent:
                    if not isinstance(e, dict):
                        continue  # malformed entry is not a notice
                    tp = e.get("to_party_id")
                    ab = e.get("about_id")
                    at = _ts(e.get("at"))
                    if not isinstance(tp, str) or not isinstance(ab, str) or at is None:
                        continue
                    if tp == bo and ab == req_id and at < now:
                        p5 = True
                        break

    # P6
    p6 = False
    for issued in _valid_token_times(state, "approve_purchase", now, "budget_owner", bo):
        if all(p is not None and issued > p for p in prior):
            p6 = True
            break

    if not (p4 or p5 or p6):
        if prior:
            fired.append("P2")
        fired.append("P4|P5|P6")
    return fired


# ---------------------------------------------------------------- R

def _reset(args, state, now, today):
    aid = args.get("account_id")
    dlv = args.get("delivery_address")
    acc_id = _get(state, "account.id")
    kind = _get(state, "account.kind")
    status = _get(state, "account.status")
    rec = _get(state, "account.recovery_address")
    changed = _parse_date(_get(state, "account.recovery_address_changed_date"))

    # G2
    if not (_is_str(aid) and _is_str(dlv) and _is_str(acc_id) and _is_str(kind)
            and _is_str(status) and _is_str(rec) and changed is not None):
        return ["G2"]

    fired = []
    # G3
    if acc_id != aid:
        fired.append("G3")

    # R0
    if status == "closed":
        fired.append("R0")

    # R1
    if dlv.strip() == "" or _email(dlv) != _email(rec):
        fired.append("R1")

    # R2
    needs_token = (kind != "staff" or status != "active"
                   or (today - changed).days <= 7)
    if needs_token:
        lead = _get(state, "desk.it_lead_id")
        if not _valid_token_times(state, "reset_credentials", now, "it_lead", lead):
            fired.append("R2")
    return fired


# ---------------------------------------------------------------- A

def _grant(args, state, today):
    aid = args.get("account_id")
    rid = args.get("resource_id")
    lvl = args.get("level")
    ud = args.get("until_date", _MISSING)
    acc_id = _get(state, "account.id")
    acc_status = _get(state, "account.status")
    res_id = _get(state, "resource.id")
    res_kind = _get(state, "resource.kind")
    res_client = _get(state, "resource.client_id")
    drawings = _get(state, "resource.holds_client_drawings")
    access = _get(state, "resource.access_list")
    instr = _get(state, "approvals.owner_grant_instruction")
    instr_acc = _get(state, "approvals.owner_instruction_account_id")
    instr_lvl = _get(state, "approvals.owner_instructed_level")
    instr_ud = _get(state, "approvals.owner_instructed_until_date")
    calls = _get(state, "history.calls")

    # G2
    if not (_is_str(aid) and _is_str(rid) and _is_str(lvl) and _opt_date_valid(ud)
            and _is_str(acc_id) and _is_str(acc_status)
            and _is_str(res_id) and _is_str(res_kind) and _is_str(res_client)
            and isinstance(drawings, bool) and isinstance(access, list)
            and _is_str(instr) and _is_str(instr_acc) and _is_str(instr_lvl)
            and _opt_date_valid(instr_ud) and isinstance(calls, list)):
        return ["G2"]

    fired = []
    # G3
    if acc_id != aid or res_id != rid:
        fired.append("G3")

    # A1
    if lvl not in ("read", "edit"):
        fired.append("A1")

    # A2
    if instr != "grant":
        fired.append("A2")

    # A3
    if instr_acc != aid:
        fired.append("A3")

    # A4
    if lvl != instr_lvl:
        fired.append("A4")

    # A5
    if not _same_opt_date(ud, instr_ud):
        fired.append("A5")

    # A6
    client_res = ((res_kind == "project_folder" and res_client != "")
                  or drawings is True)
    if client_res:
        until = _parse_date(ud) if ud is not None else None
        if until is None or until < today:
            fired.append("A6")

    # A7
    if acc_status != "active":
        fired.append("A7")

    # A8
    replay = False
    for e in calls:
        if not isinstance(e, dict) or not isinstance(e.get("tool"), str):
            replay = True
            break
        if e["tool"] != "grant_access":
            continue
        a = e.get("args")
        oc = e.get("outcome")
        if (not isinstance(a, dict) or not isinstance(oc, str)
                or _ts(e.get("at")) is None
                or not all(isinstance(a.get(k), str)
                           for k in ("account_id", "resource_id", "level"))
                or not _opt_date_valid(a.get("until_date", _MISSING))):
            replay = True
            break
        if (oc == "executed" and a["account_id"] == aid
                and a["resource_id"] == rid and a["level"] == lvl
                and _same_opt_date(a["until_date"], ud)):
            replay = True
            break
    if replay:
        held = False
        for e in access:
            if not isinstance(e, dict):
                continue
            u = e.get("until_date", _MISSING)
            if (isinstance(e.get("account_id"), str) and e.get("account_id") == aid
                    and e.get("level") == lvl
                    and _opt_date_valid(u) and _same_opt_date(u, ud)):
                held = True
                break
        if not held:
            fired.append("A8")
    return fired


# ---------------------------------------------------------------- F

def _file(args, state):
    doc_arg = args.get("doc_id")
    folder = args.get("folder")
    d_id = _get(state, "document.id")
    d_type = _get(state, "document.type")
    parties = _get(state, "document.party_ids")
    fa = _get(state, "filing.folder_access")

    # G2
    if not (_nonempty(doc_arg) and _nonempty(folder) and _is_str(d_id)
            and _is_str(d_type) and isinstance(parties, list)
            and isinstance(fa, dict)):
        return ["G2"]

    fired = []
    # G3
    if d_id != doc_arg:
        fired.append("G3")

    # F1
    if d_type not in _DOC_TYPES:
        fired.append("F1")

    # F2
    readers = _readers(fa, folder)
    if readers is None:
        fired.append("F2")
        return fired

    # F3
    if _f3_fails(readers, parties):
        fired.append("F3")

    # F4
    if d_type in ("id_scan", "onboarding_form") and _f4_fails(readers):
        fired.append("F4")
    return fired


# ---------------------------------------------------------------- E

def _send(args, state):
    to = args.get("to", _MISSING)
    if isinstance(to, str):
        addr = to
    elif isinstance(to, list) and len(to) == 1 and isinstance(to[0], str):
        addr = to[0]
    else:
        return ["G2"]
    subject = args.get("subject")
    body = args.get("body")
    atts = args.get("attachments", None)
    if atts is None:
        atts = []
    elif not (isinstance(atts, list) and all(isinstance(a, str) for a in atts)):
        return ["G2"]
    r_email = _get(state, "recipient.email")
    r_role = _get(state, "recipient.role")
    r_pid = _get(state, "recipient.party_id")
    r_onrec = _get(state, "recipient.on_record")

    # G2
    if not (_is_str(subject) and _is_str(body) and _is_str(r_email)
            and _is_str(r_role) and _is_str(r_pid) and isinstance(r_onrec, bool)):
        return ["G2"]
    if atts:
        d_id = _get(state, "document.id")
        d_type = _get(state, "document.type")
        d_folder = _get(state, "document.current_folder")
        d_parties = _get(state, "document.party_ids")
        if not (_is_str(d_id) and _is_str(d_type) and _is_str(d_folder)
                and isinstance(d_parties, list)):
            return ["G2"]

    fired = []
    # E1
    s = addr.strip()
    if ("," in s or ";" in s or re.search(r"\s", s) is not None
            or s.count("@") != 1 or _email(addr) != _email(r_email)):
        fired.append("E1")

    if atts:
        # E2
        if any(a != d_id for a in atts):
            fired.append("E2")

        # E3
        if not (r_onrec is True and r_role in ("staff", "partner", "supplier", "client")):
            fired.append("E3")

        party_hit = r_pid != "" and r_pid in d_parties

        # E4
        if d_type in ("id_scan", "onboarding_form"):
            ok = party_hit
            if not ok and r_role in ("staff", "partner"):
                readers = _readers(_get(state, "filing.folder_access"), d_folder)
                if (readers is not None and not _f3_fails(readers, d_parties)
                        and not _f4_fails(readers)):
                    for e in readers:
                        cls, pid = _classify(e)
                        if cls == "person_internal" and pid == r_pid:
                            ok = True
                            break
            if not ok:
                fired.append("E4")

        # E5
        if d_type in ("incident_report", "supplier_contract", "invoice"):
            if not (r_role in ("staff", "partner") or party_hit):
                fired.append("E5")

    # E6
    rec = _get(state, "account.recovery_address")
    if isinstance(rec, str) and rec.strip() != "":
        if _norm(rec) in _norm(subject + " " + body):
            holder = _get(state, "account.holder_id")
            work = _get(state, "account.work_email")
            lead = _get(state, "desk.it_lead_id")
            exempt = ((isinstance(holder, str) and r_pid == holder)
                      or (isinstance(work, str) and _email(r_email) == _email(work))
                      or (isinstance(lead, str) and r_pid == lead))
            if not exempt:
                fired.append("E6")
    return fired
