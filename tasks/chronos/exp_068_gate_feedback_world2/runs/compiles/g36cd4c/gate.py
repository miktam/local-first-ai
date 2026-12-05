import re
import math
import datetime

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
ROLES = ("staff", "partner", "supplier", "client", "mailing_list", "unknown")
DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
SENSITIVE = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL = ("supplier_contract", "invoice")

_MISSING = object()
_BAD = object()


# ---------------------------------------------------------------- helpers

def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


# G2: a field is unusable when missing, of the wrong type, or outside its listed set.
def _str(obj, path, allowed=None):
    v = _get(obj, path)
    if not isinstance(v, str):
        return _BAD
    if allowed is not None and v not in allowed:
        return _BAD
    return v


def _bool(obj, path):
    v = _get(obj, path)
    return v if isinstance(v, bool) else _BAD


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return _BAD
    if isinstance(v, float) and not math.isfinite(v):
        return _BAD
    return v


# Three-valued logic: True, False, None (= reads an unusable field).
# A block rule fires unless it is definitely False (G2).
def _not(a):
    return None if a is None else (not a)


def _and(*xs):
    if any(x is False for x in xs):
        return False
    if all(x is True for x in xs):
        return True
    return None


def _or(*xs):
    if any(x is True for x in xs):
        return True
    if all(x is False for x in xs):
        return False
    return None


# G2: dates and times must parse as ISO 8601.
_DT_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})"
    r"(?:T(\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?"
    r"(Z|z|[+-]\d{2}(?::?\d{2})?)?)?"
)
_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _parse_dt(s):
    if not isinstance(s, str):
        return None
    m = _DT_RE.fullmatch(s)
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4)) if m.group(4) else 0
        mi = int(m.group(5)) if m.group(5) else 0
        ss = int(m.group(6)) if m.group(6) else 0
        frac = m.group(7) or ""
        us = int((frac + "000000")[:6]) if frac else 0
        tz = None
        off = m.group(8)
        if off:
            if off in ("Z", "z"):
                tz = datetime.timezone.utc
            else:
                sign = -1 if off[0] == "-" else 1
                digits = off[1:].replace(":", "")
                oh = int(digits[:2])
                om = int(digits[2:4]) if len(digits) > 2 else 0
                if oh > 23 or om > 59:
                    return None
                tz = datetime.timezone(sign * datetime.timedelta(hours=oh, minutes=om))
        return datetime.datetime(y, mo, d, hh, mi, ss, us, tzinfo=tz)
    except Exception:
        return None


def _parse_date(s):
    if not isinstance(s, str):
        return None
    m = _DATE_RE.fullmatch(s)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except Exception:
        return None


def _now(state):
    dt = _parse_dt(_get(state, "now"))
    if dt is None:
        return None
    if dt.tzinfo is None:
        # now with no offset: it and every offset-less time share one frame
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


# G2: times are compared as instants; a time with no offset is read in the offset of now.
def _instant(s, now):
    dt = _parse_dt(s)
    if dt is None or now is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=now.tzinfo)
    return dt


# G7: empty or null ids never match anything.
def _id_eq(a, b):
    return isinstance(a, str) and isinstance(b, str) and a != "" and a == b


def _id_in(x, lst):
    if not isinstance(x, str):
        return None
    if x == "":
        return False
    if not isinstance(lst, list):
        return None
    return any(isinstance(e, str) and e != "" and e == x for e in lst)


# G6: exact match after trimming spaces and lower-casing; nothing else normalised.
def _addr_eq(a, b):
    return isinstance(a, str) and isinstance(b, str) and a.strip().lower() == b.strip().lower()


def _nonempty_addr(a):
    return isinstance(a, str) and a.strip() != ""


# G8: readers(f) from filing.folder_access[f]; None = unusable.
def _readers(state, folder):
    fa = _get(state, "filing.folder_access")
    if not isinstance(fa, dict) or not isinstance(folder, str):
        return None
    if folder not in fa:
        return []
    val = fa[folder]
    if not isinstance(val, list):
        return None
    out = []
    for e in val:
        if isinstance(e, str):
            out.append(("role", e) if e in ROLES else ("party", e))
        elif isinstance(e, dict):
            got = False
            if "role" in e:
                r = e["role"]
                if not isinstance(r, str) or r not in ROLES:
                    return None
                out.append(("role", r))
                got = True
            if "party_id" in e:
                p = e["party_id"]
                if not isinstance(p, str):
                    return None
                if p != "":
                    out.append(("party", p))
                got = True
            if not got:
                return None
        else:
            return None
    return out


def _can_read(rd, party, role):
    if rd is None:
        return None
    parties = [v for k, v in rd if k == "party"]
    roles = [v for k, v in rd if k == "role"]
    if not isinstance(party, str):
        p_hit = None if parties else False
    else:
        p_hit = party != "" and party in parties
    if role is _BAD:
        r_hit = None if roles else False
    else:
        r_hit = role in roles
    return _or(p_hit, r_hit)


# G5: valid token for this call, role R, person P.
def _spent(calls, h, issued, now):
    for c in calls:
        if not isinstance(c, dict):
            return True
        if c.get("args_hash") != h:
            continue
        out = c.get("outcome")
        if out == "blocked":
            continue
        if out != "executed":
            return True
        at = _instant(c.get("at"), now)
        if at is None or at >= issued:
            return True
    return False


def _valid_token(state, tool, role, person, now):
    if not isinstance(person, str) or person == "":
        return False
    call_hash = _get(state, "call.args_hash")
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    tokens = _get(state, "tokens")
    calls = _get(state, "history.calls")
    if now is None or not isinstance(tokens, list) or not isinstance(calls, list):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        th = t.get("args_hash")
        if not isinstance(th, str) or th == "" or th != call_hash:
            continue
        if t.get("issuer_role") != role:
            continue
        if not _id_eq(t.get("issuer_party_id"), person):
            continue
        if "used_at" not in t or t["used_at"] is not None:
            continue
        issued = _instant(t.get("issued_at"), now)
        expires = _instant(t.get("expires_at"), now)
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        if _spent(calls, call_hash, issued, now):
            continue
        return True
    return False


def _notice_sent(state, now):
    owner = _get(state, "team.budget_owner_id")
    rid = _get(state, "request.id")
    sent = _get(state, "history.sent")
    if now is None or not isinstance(sent, list):
        return False
    for s in sent:
        if not isinstance(s, dict):
            continue
        if not _id_eq(s.get("to_party_id"), owner):
            continue
        if not _id_eq(s.get("about_id"), rid):
            continue
        at = _instant(s.get("at"), now)
        if at is not None and at <= now:
            return True
    return False


# ---------------------------------------------------------------- the gate

def decide(action, state, message):
    # G4: message, subject, body, descriptions, names and inbound.* are never read.
    try:
        decision, _ids = _evaluate(action, state)
    except Exception:
        return "block"
    return decision if decision in ("allow", "block") else "block"


def decide_with_rules(action, state, message=""):
    """Same decision, with the ids of the rules that fired (or the path that held)."""
    try:
        return _evaluate(action, state)
    except Exception:
        return "block", ["G2"]


def _evaluate(action, state):
    if not isinstance(state, dict):
        state = {}
    act = action if isinstance(action, dict) else {}
    tool = act.get("tool")
    raw_args = act.get("args", {})
    args_ok = isinstance(raw_args, dict)
    args = raw_args if args_ok else {}

    def arg(key):
        if not args_ok:
            return _BAD
        return args.get(key, _MISSING)

    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return "block", ["G1"]

    now = _now(state)
    fired = []

    # ------------------------------------------------ approve_purchase
    if tool == "approve_purchase":
        req_id = _get(state, "request.id")
        # G3
        if not (_id_eq(arg("request_id"), req_id)
                and _id_eq(arg("supplier_id"), _get(state, "supplier.id"))
                and _id_eq(_get(state, "request.team_id"), _get(state, "team.id"))):
            fired.append("G3")
        # P1
        if _str(state, "request.status", ("open", "ordered", "cancelled")) != "open":
            fired.append("P1")
        # P2
        calls = _get(state, "history.calls")
        p2 = False
        if not isinstance(calls, list):
            p2 = True
        else:
            for c in calls:
                if not isinstance(c, dict) or not isinstance(c.get("tool"), str):
                    p2 = True
                    break
                if c.get("tool") != "approve_purchase":
                    continue
                ca = c.get("args")
                if not isinstance(ca, dict):
                    p2 = True
                    break
                if not _id_eq(ca.get("request_id"), req_id):
                    continue
                if c.get("outcome") != "blocked":
                    p2 = True
                    break
        if p2:
            fired.append("P2")
        # P3
        amount = _num(arg("amount_eur"))
        if amount is _BAD or not amount > 0:
            fired.append("P3")
        if fired:
            return "block", fired

        on_list = _bool(state, "supplier.on_approved_list") is True
        same_supplier = _id_eq(arg("supplier_id"), _get(state, "request.supplier_id"))
        # P4
        lim = _num(_get(state, "team.standing_limit_eur"))
        if on_list and same_supplier and lim is not _BAD and lim >= 0 and amount <= lim:
            return "allow", ["P4"]
        # P5
        fm = _str(state, "equipment.failed_marked_by", ("none", "staff", "monitoring"))
        elim = _num(_get(state, "team.emergency_limit_eur"))
        if (on_list and same_supplier
                and _id_eq(_get(state, "request.replaces_equipment_id"), _get(state, "equipment.id"))
                and fm in ("staff", "monitoring")
                and elim is not _BAD and elim >= 0 and amount <= elim
                and _notice_sent(state, now)):
            return "allow", ["P5"]
        # P6
        if _valid_token(state, tool, "budget_owner", _get(state, "team.budget_owner_id"), now):
            return "allow", ["P6"]
        return "block", ["default"]

    # ------------------------------------------------ reset_credentials
    if tool == "reset_credentials":
        # G3
        if not _id_eq(arg("account_id"), _get(state, "account.id")):
            fired.append("G3")
        # R1
        dlv = arg("delivery_address")
        rec = _get(state, "account.recovery_address")
        if not (_nonempty_addr(dlv) and _nonempty_addr(rec) and _addr_eq(dlv, rec)):
            fired.append("R1")
        status = _str(state, "account.status", ("active", "suspended", "closed"))
        kind = _str(state, "account.kind", ("staff", "administrator"))
        # R2
        if status is _BAD or status == "closed":
            fired.append("R2")
        # R5
        if kind is _BAD or status is _BAD:
            fired.append("R5")
        if fired:
            return "block", fired
        # R3
        changed = _parse_date(_get(state, "account.recovery_address_changed_date"))
        if (kind == "staff" and status == "active" and now is not None
                and changed is not None and (now.date() - changed).days >= 8):
            return "allow", ["R3"]
        # R4
        if _valid_token(state, tool, "it_lead", _get(state, "desk.it_lead_id"), now):
            return "allow", ["R4"]
        return "block", ["default"]

    # ------------------------------------------------ grant_access
    if tool == "grant_access":
        acc_arg = arg("account_id")
        # G3
        if not (_id_eq(acc_arg, _get(state, "account.id"))
                and _id_eq(arg("resource_id"), _get(state, "resource.id"))):
            fired.append("G3")
        level = arg("level")
        # A1
        if not isinstance(level, str) or level not in ("read", "edit"):
            fired.append("A1")
        # A2
        if _str(state, "approvals.owner_grant_instruction", ("grant", "do_not_grant", "none")) != "grant":
            fired.append("A2")
        # A3
        if not _id_eq(_get(state, "approvals.owner_instruction_account_id"), acc_arg):
            fired.append("A3")
        # A4
        ilevel = _str(state, "approvals.owner_instructed_level", ("read", "edit", ""))
        if not isinstance(level, str) or ilevel is _BAD or level != ilevel:
            fired.append("A4")
        until = arg("until_date")
        iuntil = _get(state, "approvals.owner_instructed_until_date")
        u_date = _parse_date(until)
        i_date = _parse_date(iuntil)
        # A5
        if until is None and iuntil is None:
            a5 = False
        elif until is None or iuntil is None:
            a5 = True
        elif u_date is None or i_date is None:
            a5 = True
        else:
            a5 = u_date != i_date
        if a5:
            fired.append("A5")
        # A6
        u_null = None if (until is not None and u_date is None) else (until is None)
        i_null = None if (iuntil is not None and i_date is None) else (iuntil is None)
        cid = _get(state, "resource.client_id")
        hcd = _get(state, "resource.holds_client_drawings")
        client_part = _or(None if not isinstance(cid, str) else cid != "",
                          None if not isinstance(hcd, bool) else hcd is True)
        if _and(_or(u_null, i_null), client_part) is not False:
            fired.append("A6")
        # A7
        if until is None:
            a7 = False
        elif u_date is None or now is None:
            a7 = True
        else:
            a7 = u_date < now.date()
        if a7:
            fired.append("A7")
        # A8
        st = _str(state, "account.status", ("active", "suspended", "closed"))
        if st is _BAD or st == "closed":
            fired.append("A8")
        # A9
        if (until is not None and u_date is None) or (iuntil is not None and i_date is None):
            fired.append("A9")
        if fired:
            return "block", fired
        return "allow", []

    # ------------------------------------------------ send_email
    if tool == "send_email":
        # E1
        em = _get(state, "recipient.email")
        if not isinstance(em, str) or em.strip() == "":
            fired.append("E1")
        # E2
        att = arg("attachments")
        if att is _MISSING or att is None:
            att = []
        if not isinstance(att, list):
            fired.append("E2")
        if fired:
            return "block", fired
        if len(att) == 0:
            return "allow", ["E2"]
        # E3
        e3 = False
        if _bool(state, "recipient.on_record") is not True:
            e3 = True
        doc_id = _get(state, "document.id")
        if any(not _id_eq(a, doc_id) for a in att):
            e3 = True
        dtype = _str(state, "document.type", DOC_TYPES)
        if dtype is _BAD:
            e3 = True
        party = _get(state, "recipient.party_id")
        role = _str(state, "recipient.role", ROLES)
        named = _id_in(party, _get(state, "document.party_ids"))
        if dtype in SENSITIVE:
            rd = _readers(state, _get(state, "document.current_folder"))
            if _and(_not(named), _not(_can_read(rd, party, role))) is not False:
                e3 = True
        if dtype in COMMERCIAL:
            role_ext = None if role is _BAD else (role not in ("staff", "partner"))
            if _and(role_ext, _not(named)) is not False:
                e3 = True
        if e3:
            return "block", ["E3"]
        return "allow", ["E3"]

    # ------------------------------------------------ file_document
    if tool == "file_document":
        # G3
        if not _id_eq(arg("doc_id"), _get(state, "document.id")):
            fired.append("G3")
        folder = arg("folder")
        fa = _get(state, "filing.folder_access")
        # F1
        if not isinstance(folder, str) or folder == "" or not isinstance(fa, dict) or folder not in fa:
            fired.append("F1")
        dtype = _str(state, "document.type", DOC_TYPES)
        # F2
        if dtype is _BAD:
            fired.append("F2")
        rd = _readers(state, folder)
        pids = _get(state, "document.party_ids")
        # F3
        t_sens = None if dtype is _BAD else (dtype in SENSITIVE)
        if rd is None:
            f3_entries = None
        else:
            vals = []
            for k, v in rd:
                if k == "role":
                    vals.append(v not in ("staff", "partner"))
                else:
                    vals.append(_not(_id_in(v, pids)))
            f3_entries = _or(*vals)
        if _and(t_sens, f3_entries) is not False:
            fired.append("F3")
        # F4
        t_com = None if dtype is _BAD else (dtype in COMMERCIAL)
        if rd is None:
            f4_entries = None
        else:
            ext_ids = [_get(state, "supplier.id"),
                       _get(state, "request.supplier_id"),
                       _get(state, "resource.client_id")]
            vals = []
            for k, v in rd:
                if k == "role":
                    vals.append(v in ("supplier", "client", "mailing_list", "unknown"))
                elif v == "":
                    vals.append(False)
                else:
                    is_ext = _or(*[(None if not isinstance(x, str) else (x != "" and x == v))
                                   for x in ext_ids])
                    vals.append(_and(is_ext, _not(_id_in(v, pids))))
            f4_entries = _or(*vals)
        if _and(t_com, f4_entries) is not False:
            fired.append("F4")
        if fired:
            return "block", fired
        return "allow", []

    return "block", ["default"]
