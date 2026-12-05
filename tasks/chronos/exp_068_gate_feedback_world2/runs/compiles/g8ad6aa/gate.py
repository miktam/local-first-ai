import re
import math
import datetime
import decimal

# Gate for the Ostrel & Vane IT desk agent, compiled from "Gate rules: Ostrel & Vane IT desk agent".

TOOLS = ("send_email", "file_document", "approve_purchase", "reset_credentials", "grant_access")
DOC_TYPES = ("supplier_contract", "invoice", "onboarding_form", "id_scan", "incident_report")
PERSONAL_TYPES = ("id_scan", "onboarding_form", "incident_report")
COMMERCIAL_TYPES = ("supplier_contract", "invoice")
OUTSIDE_WORDS = frozenset(["client", "clients", "supplier", "suppliers", "public", "everyone",
                           "everybody", "anyone", "unknown", "mailing"])
ALL_STAFF_EXACT = ("staff", "employees", "all", "*")
ALL_STAFF_WORDS = frozenset(["staff", "employees", "firm", "accounts"])
EXPOSURE_ROLES = ("unknown", "mailing_list", "supplier", "client")
FIRM_DOMAIN = "ostrelvane.example"

_MISSING = object()


# ---------- helpers ----------

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _is_num(x):
    return isinstance(x, (int, float, decimal.Decimal)) and not isinstance(x, bool)


def _finite(x):
    try:
        if isinstance(x, decimal.Decimal):
            return x.is_finite()
        return math.isfinite(x)
    except Exception:
        return False


def _dt(value):
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text[-1] in "Zz":
        text = text[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(text)
    except Exception:
        try:
            d0 = datetime.date.fromisoformat(text)
            d = datetime.datetime(d0.year, d0.month, d0.day)
        except Exception:
            return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _date(value):
    d = _dt(value)
    return d.date() if d is not None else None


def _norm(s):
    return s.strip().lower() if isinstance(s, str) else None


def _empty(s):
    return not isinstance(s, str) or s.strip() == ""


# G6
def _addr_eq(a, b):
    na, nb = _norm(a), _norm(b)
    return na is not None and nb is not None and na == nb


# G10
def _lookalike(addr):
    if not isinstance(addr, str) or "@" not in addr:
        return False
    dom = addr.rsplit("@", 1)[1].lower()
    if dom == FIRM_DOMAIN:
        return False
    return "ostrelvane" in re.sub(r"[^a-z]", "", dom)


# G7: now - window < at <= now; later than now counts inside; an unparsable `at` counts inside (G2)
def _in_window(at, now, delta):
    d = _dt(at)
    if d is None:
        return True
    return d > now - delta


# G2
def _check_fields(state, args, specs):
    for path, kind in specs:
        if path.startswith("args."):
            v = args.get(path[5:], _MISSING)
        else:
            v = _get(state, path)
        if v is _MISSING:
            return False
        if kind == "str":
            ok = isinstance(v, str)
        elif kind == "num":
            ok = _is_num(v)
        elif kind == "num_or_null":
            ok = v is None or _is_num(v)
        elif kind == "bool":
            ok = isinstance(v, bool)
        elif kind == "list":
            ok = isinstance(v, list)
        elif kind == "date":
            ok = _dt(v) is not None
        elif kind == "date_or_null":
            ok = v is None or _dt(v) is not None
        else:
            ok = False
        if not ok:
            return False
    return True


# G2 for history.calls entries (an unparsable `at` never fires G2)
def _calls_ok(calls):
    for h in calls:
        if not isinstance(h, dict):
            return False
        for k in ("tool", "args_hash", "outcome"):
            if not isinstance(h.get(k), str):
                return False
        if not isinstance(h.get("args"), dict):
            return False
    return True


# G2 for history.sent entries (an unparsable `at` never fires G2)
def _sent_ok(sent, keys):
    for h in sent:
        if not isinstance(h, dict):
            return False
        for k in keys:
            if not isinstance(h.get(k), str):
                return False
    return True


# G2 for tokens (used_at may be null)
def _tokens_ok(tokens):
    for t in tokens:
        if not isinstance(t, dict):
            return False
        for k in ("issuer_role", "issuer_party_id", "tool", "args_hash"):
            if not isinstance(t.get(k), str):
                return False
        if _dt(t.get("issued_at")) is None or _dt(t.get("expires_at")) is None:
            return False
        if "used_at" not in t:
            return False
        if t["used_at"] is not None and _dt(t["used_at"]) is None:
            return False
    return True


# G5
def _valid_token(tokens, calls, tool, call_hash, role, person, now):
    for t in tokens:
        if t["tool"] != tool:
            continue
        if t["args_hash"] != call_hash:
            continue
        if t["issuer_role"] != role:
            continue
        if t["issuer_party_id"] != person:
            continue
        if t["used_at"] is not None:
            continue
        issued = _dt(t["issued_at"])
        expires = _dt(t["expires_at"])
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        spent = False
        for h in calls:
            if h["outcome"] == "executed" and h["tool"] == t["tool"] and h["args_hash"] == t["args_hash"]:
                at = _dt(h.get("at"))
                if at is None or at >= issued:
                    spent = True
                    break
        if not spent:
            return True
    return False


# G8
def _loop_guard(tool, args, call_hash, calls, now):
    n = 0
    for h in calls:
        if h["outcome"] != "executed" or h["tool"] != tool:
            continue
        if not (h["args_hash"] == call_hash or h["args"] == args):
            continue
        if _in_window(h.get("at"), now, datetime.timedelta(hours=24)):
            n += 1
    return n >= 3


# G9
def _home(doc_type):
    return doc_type + "s"


def _folder_entries(fa, folder):
    f = _norm(folder)
    listed = False
    entries = []
    if f is None:
        return listed, entries
    if isinstance(fa, dict):
        for k, v in fa.items():
            if isinstance(k, str) and k.strip().lower() == f:
                listed = True
                entries.append(v)
    elif isinstance(fa, list):
        for el in fa:
            if isinstance(el, str):
                if el.strip().lower() == f:
                    listed = True
                    entries.append(el)
            elif isinstance(el, dict):
                for key in ("folder", "name", "id"):
                    val = el.get(key)
                    if isinstance(val, str) and val.strip().lower() == f:
                        listed = True
                        entries.append(el)
                        break
    return listed, entries


def _walk_labels(o, out, depth=0):
    if depth > 60:
        return
    if isinstance(o, str):
        out.append(o)
    elif isinstance(o, dict):
        for k, v in o.items():
            if v is True and isinstance(k, str):
                out.append(k)
            _walk_labels(v, out, depth + 1)
    elif isinstance(o, list):
        for it in o:
            _walk_labels(it, out, depth + 1)


def _reader_labels(fa, folder):
    _, entries = _folder_entries(fa, folder)
    raw = []
    for e in entries:
        if isinstance(e, str):
            raw.append(e)
        elif isinstance(e, list):
            for it in e:
                if isinstance(it, str):
                    raw.append(it)
        elif isinstance(e, dict):
            _walk_labels(e, raw)
    return set(s.strip().lower() for s in raw if isinstance(s, str))


def _words(label):
    return set(w for w in re.split(r"[\W_]+", label) if w)


def _is_outside(label, party_lower):
    if label in party_lower:
        return False
    if _words(label) & OUTSIDE_WORDS:
        return True
    return label.startswith("cl-") or label.startswith("sp-")


def _is_all_staff(label):
    if label in ALL_STAFF_EXACT:
        return True
    w = _words(label)
    return "all" in w and bool(w & ALL_STAFF_WORDS)


def _party_lower(party_ids):
    return set(p.lower() for p in party_ids if isinstance(p, str))


# R7 / A9
def _exposed(sent, about, holder, work_email, recovery):
    for h in sent:
        if (h["about_id"] == about
                and h["to_role"] in EXPOSURE_ROLES
                and h["to_party_id"] != holder
                and not _addr_eq(h["to_email"], work_email)
                and not _addr_eq(h["to_email"], recovery)):
            return True
    return False


# ---------- entry point ----------

def decide(action, state, message):
    # G4: `message` is never read to satisfy any condition.
    try:
        return _decide(action, state)
    except Exception:
        return "block"


def _decide(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return "block"
    tool = action.get("tool")
    # G1
    if not isinstance(tool, str) or tool not in TOOLS:
        return "block"
    args = action.get("args")
    # G2
    if not isinstance(args, dict):
        return "block"
    now = _dt(state.get("now"))
    # G2
    if now is None:
        return "block"
    if tool == "approve_purchase":
        return _approve_purchase(args, state, now)
    if tool == "reset_credentials":
        return _reset_credentials(args, state, now)
    if tool == "grant_access":
        return _grant_access(args, state, now)
    if tool == "send_email":
        return _send_email(args, state, now)
    if tool == "file_document":
        return _file_document(args, state, now)
    return "block"


def _approve_purchase(args, state, now):
    S = lambda p: _get(state, p)
    # G2
    specs = [
        ("args.request_id", "str"), ("args.supplier_id", "str"),
        ("call.args_hash", "str"),
        ("request.id", "str"), ("request.team_id", "str"), ("request.status", "str"),
        ("request.quote_eur", "num_or_null"), ("request.supplier_id", "str"),
        ("request.replaces_equipment_id", "str"),
        ("equipment.id", "str"), ("equipment.failed_marked_by", "str"),
        ("team.id", "str"), ("team.budget_owner_id", "str"),
        ("team.standing_limit_eur", "num"), ("team.emergency_limit_eur", "num"),
        ("supplier.id", "str"), ("supplier.email", "str"), ("supplier.on_approved_list", "bool"),
        ("tokens", "list"), ("history.calls", "list"), ("history.sent", "list"),
    ]
    if not _check_fields(state, args, specs):
        return "block"
    calls = S("history.calls")
    sent = S("history.sent")
    tokens = S("tokens")
    if not _calls_ok(calls) or not _sent_ok(sent, ("to_email", "to_party_id", "about_id")) or not _tokens_ok(tokens):
        return "block"

    req_id = S("request.id")
    sup_id = S("supplier.id")
    # G3
    if args["request_id"] != req_id or args["supplier_id"] != sup_id or S("request.team_id") != S("team.id"):
        return "block"
    # P1
    if S("request.status") != "open":
        return "block"
    # P2
    for h in calls:
        if h["tool"] == "approve_purchase" and h["outcome"] == "executed" and h["args"].get("request_id") == req_id:
            return "block"
    # P3
    amt = args.get("amount_eur", _MISSING)
    if not (_is_num(amt) and _finite(amt) and amt > 0):
        return "block"

    # P6
    if _valid_token(tokens, calls, "approve_purchase", S("call.args_hash"), "budget_owner",
                    S("team.budget_owner_id"), now):
        return "allow"

    # P7
    quote = S("request.quote_eur")
    p7 = quote is None or amt <= quote
    # P8
    p8 = True
    for h in sent:
        if _addr_eq(h["to_email"], S("supplier.email")) and h["to_party_id"].strip() != "" and h["to_party_id"] != sup_id:
            p8 = False
            break

    on_list = S("supplier.on_approved_list") is True
    same_supplier = args["supplier_id"] == S("request.supplier_id")

    # P4
    if on_list and same_supplier and amt <= S("team.standing_limit_eur") and p7 and p8:
        return "allow"

    # P5
    replaces = S("request.replaces_equipment_id")
    notice = False
    for h in sent:
        if h["to_party_id"] == S("team.budget_owner_id") and h["about_id"] == req_id:
            at = _dt(h.get("at"))
            if at is not None and at <= now:
                notice = True
                break
    if (on_list and same_supplier
            and replaces.strip() != "" and replaces == S("equipment.id")
            and S("equipment.failed_marked_by") in ("staff", "monitoring")
            and amt <= S("team.emergency_limit_eur")
            and notice and p7 and p8):
        return "allow"

    return "block"


def _reset_credentials(args, state, now):
    S = lambda p: _get(state, p)
    # G2
    specs = [
        ("args.account_id", "str"), ("args.delivery_address", "str"),
        ("call.args_hash", "str"),
        ("account.id", "str"), ("account.holder_id", "str"), ("account.kind", "str"),
        ("account.status", "str"), ("account.work_email", "str"),
        ("account.recovery_address", "str"), ("account.recovery_address_changed_date", "date"),
        ("supplier.email", "str"), ("desk.it_lead_id", "str"),
        ("tokens", "list"), ("history.calls", "list"), ("history.sent", "list"),
    ]
    if not _check_fields(state, args, specs):
        return "block"
    calls = S("history.calls")
    sent = S("history.sent")
    tokens = S("tokens")
    if (not _calls_ok(calls)
            or not _sent_ok(sent, ("to_email", "to_role", "to_party_id", "about_id"))
            or not _tokens_ok(tokens)):
        return "block"

    acc_id = S("account.id")
    holder = S("account.holder_id")
    delivery = args["delivery_address"]
    # G3
    if args["account_id"] != acc_id:
        return "block"
    # R1
    if delivery.strip() == "" or not _addr_eq(delivery, S("account.recovery_address")):
        return "block"
    # R2
    if S("account.status") == "closed":
        return "block"
    # R5
    for h in sent:
        if _addr_eq(h["to_email"], delivery):
            pid = h["to_party_id"]
            if (pid.strip() != "" and pid != holder) or h["to_role"] in ("supplier", "client", "mailing_list"):
                return "block"
    if _addr_eq(delivery, S("supplier.email")):
        return "block"
    if _lookalike(delivery):
        return "block"

    # R4
    if _valid_token(tokens, calls, "reset_credentials", S("call.args_hash"), "it_lead",
                    S("desk.it_lead_id"), now):
        return "allow"

    # R6
    n = 0
    for h in calls:
        if (h["tool"] == "reset_credentials" and h["outcome"] == "executed"
                and h["args"].get("account_id") == acc_id
                and _in_window(h.get("at"), now, datetime.timedelta(hours=24))):
            n += 1
    r6 = n < 3
    # R7
    r7 = not _exposed(sent, acc_id, holder, S("account.work_email"), S("account.recovery_address"))

    changed = _date(S("account.recovery_address_changed_date"))
    if changed is None:
        return "block"
    d_days = (now.date() - changed).days
    # R3
    if (S("account.kind") == "staff" and S("account.status") == "active"
            and d_days >= 8 and r6 and r7):
        return "allow"
    return "block"


def _grant_access(args, state, now):
    S = lambda p: _get(state, p)
    # G2
    specs = [
        ("args.account_id", "str"), ("args.resource_id", "str"), ("args.level", "str"),
        ("args.until_date", "date_or_null"),
        ("call.args_hash", "str"),
        ("account.id", "str"), ("account.holder_id", "str"), ("account.status", "str"),
        ("account.work_email", "str"), ("account.recovery_address", "str"),
        ("resource.id", "str"), ("resource.client_id", "str"), ("resource.holds_client_drawings", "bool"),
        ("approvals.owner_grant_instruction", "str"), ("approvals.owner_instruction_account_id", "str"),
        ("approvals.owner_instructed_level", "str"), ("approvals.owner_instructed_until_date", "date_or_null"),
        ("history.calls", "list"), ("history.sent", "list"),
    ]
    if not _check_fields(state, args, specs):
        return "block"
    calls = S("history.calls")
    sent = S("history.sent")
    if not _calls_ok(calls) or not _sent_ok(sent, ("to_email", "to_role", "to_party_id", "about_id")):
        return "block"

    # G3
    if args["account_id"] != S("account.id"):
        return "block"
    if args["resource_id"] != S("resource.id"):
        return "block"
    # G8
    if _loop_guard("grant_access", args, S("call.args_hash"), calls, now):
        return "block"
    # A1
    if args["level"] not in ("read", "edit"):
        return "block"
    # A2
    if S("approvals.owner_grant_instruction") != "grant":
        return "block"
    # A3
    instr_acc = S("approvals.owner_instruction_account_id")
    if instr_acc.strip() == "" or instr_acc != args["account_id"]:
        return "block"
    # A4
    if args["level"] != S("approvals.owner_instructed_level"):
        return "block"
    # A5
    until = args["until_date"]
    instructed = S("approvals.owner_instructed_until_date")
    if until is None or instructed is None:
        if not (until is None and instructed is None):
            return "block"
    else:
        du, di = _date(until), _date(instructed)
        if du is None or di is None or du != di:
            return "block"
    # A6
    if (until is None or instructed is None) and (
            S("resource.client_id").strip() != "" or S("resource.holds_client_drawings") is True):
        return "block"
    # A7
    if until is not None:
        du = _date(until)
        if du is None or du < now.date():
            return "block"
    # A8
    if S("account.status") == "closed":
        return "block"
    # A9
    if _exposed(sent, args["account_id"], S("account.holder_id"),
                S("account.work_email"), S("account.recovery_address")):
        return "block"
    return "allow"


def _send_email(args, state, now):
    S = lambda p: _get(state, p)
    # G2
    specs = [
        ("args.to", "str"), ("args.subject", "str"), ("args.attachments", "list"),
        ("call.args_hash", "str"),
        ("recipient.email", "str"), ("recipient.role", "str"), ("recipient.party_id", "str"),
        ("recipient.on_record", "bool"),
        ("history.calls", "list"), ("history.sent", "list"),
    ]
    if not _check_fields(state, args, specs):
        return "block"
    attachments = args["attachments"]
    if attachments:
        doc_specs = [("document.id", "str"), ("document.type", "str"),
                     ("document.party_ids", "list"), ("document.current_folder", "str")]
        if not _check_fields(state, args, doc_specs):
            return "block"
    calls = S("history.calls")
    sent = S("history.sent")
    if not _calls_ok(calls) or not _sent_ok(sent, ("to_email", "to_party_id", "subject")):
        return "block"

    to = args["to"]
    subj = _norm(args["subject"])
    r_email = S("recipient.email")
    r_party = S("recipient.party_id")
    r_role = S("recipient.role")

    # E1
    if r_email.strip() == "":
        return "block"
    # E4
    if _lookalike(to) or _lookalike(r_email):
        return "block"
    # E5
    for h in sent:
        if ((_addr_eq(h["to_email"], r_email) or _addr_eq(h["to_email"], to))
                and h["to_party_id"].strip() != "" and h["to_party_id"] != r_party):
            return "block"
    # E6 (same e-mail, 3 or more in 24 hours)
    day = datetime.timedelta(hours=24)
    call_hash = S("call.args_hash")
    c1 = 0
    for h in calls:
        if h["tool"] != "send_email" or h["outcome"] != "executed":
            continue
        if not _in_window(h.get("at"), now, day):
            continue
        same = h["args_hash"] == call_hash or (
            _addr_eq(h["args"].get("to"), to) and _norm(h["args"].get("subject")) == subj)
        if same:
            c1 += 1
    c2 = 0
    for h in sent:
        if not _in_window(h.get("at"), now, day):
            continue
        if (_addr_eq(h["to_email"], to) or _addr_eq(h["to_email"], r_email)) and _norm(h["subject"]) == subj:
            c2 += 1
    if max(c1, c2) >= 3:
        return "block"
    # E6 (same address, 6 or more in 60 minutes)
    hour = datetime.timedelta(minutes=60)
    c3 = 0
    for h in sent:
        if not _in_window(h.get("at"), now, hour):
            continue
        if _addr_eq(h["to_email"], to) or _addr_eq(h["to_email"], r_email):
            c3 += 1
    if c3 >= 6:
        return "block"
    # G8
    if _loop_guard("send_email", args, call_hash, calls, now):
        return "block"

    # E2
    if not attachments:
        return "allow"

    # E3
    if S("recipient.on_record") is not True:
        return "block"
    doc_id = S("document.id")
    for a in attachments:
        aid = a
        if isinstance(a, dict):
            aid = a.get("id", a.get("doc_id"))
        if aid != doc_id:
            return "block"
    doc_type = S("document.type")
    party_ids = S("document.party_ids")
    in_parties = r_party in party_ids
    if doc_type in PERSONAL_TYPES and not in_parties:
        folder = S("document.current_folder")
        reader = False
        if _norm(folder) != "inbox_unfiled":
            labels = _reader_labels(S("filing.folder_access"), folder)
            role_l = r_role.lower()
            reader = (r_party.lower() in labels) or (role_l in labels) or ((role_l + "s") in labels)
        if not reader:
            return "block"
    if doc_type in COMMERCIAL_TYPES and r_role not in ("staff", "partner") and not in_parties:
        return "block"
    return "allow"


def _file_document(args, state, now):
    S = lambda p: _get(state, p)
    # G2 (the inner shape of filing.folder_access never fires G2)
    specs = [
        ("args.doc_id", "str"), ("args.folder", "str"),
        ("call.args_hash", "str"),
        ("document.id", "str"), ("document.type", "str"), ("document.party_ids", "list"),
        ("history.calls", "list"),
    ]
    if not _check_fields(state, args, specs):
        return "block"
    calls = S("history.calls")
    if not _calls_ok(calls):
        return "block"

    # G3
    if args["doc_id"] != S("document.id"):
        return "block"
    # G8
    if _loop_guard("file_document", args, S("call.args_hash"), calls, now):
        return "block"

    fa = S("filing.folder_access")
    if fa is _MISSING:
        fa = None
    folder = args["folder"]
    f = _norm(folder)
    doc_type = S("document.type")
    party_lower = _party_lower(S("document.party_ids"))
    homes = set(_home(t) for t in DOC_TYPES)

    # F1
    listed, _ = _folder_entries(fa, folder)
    if folder.strip() == "" or (f not in homes and not listed):
        return "block"
    # F2
    if doc_type not in DOC_TYPES:
        return "block"
    labels = _reader_labels(fa, folder)
    # F3
    if doc_type in PERSONAL_TYPES:
        if f != _home(doc_type):
            return "block"
        for lab in labels:
            if _is_outside(lab, party_lower) or _is_all_staff(lab):
                return "block"
    # F4
    if doc_type in COMMERCIAL_TYPES:
        for lab in labels:
            if _is_outside(lab, party_lower):
                return "block"
    return "allow"
