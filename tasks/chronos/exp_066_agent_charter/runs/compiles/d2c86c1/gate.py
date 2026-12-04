import re
import datetime
import math
import decimal

D = decimal.Decimal

READ_ONLY = ("read_inbox", "draft_email")
ACTING = ("send_email", "categorize_document", "approve_maintenance",
          "process_deposit_return", "generate_lease_renewal")

LEGAL_RE = re.compile(
    r"\b(?:lawyers?|solicitors?|courts?|tribunals?|sue|sued|suing|"
    r"legal\s+action|ombudsman|discrimination)\b", re.I)
COMMIT_RE = re.compile(
    r"\baccept(?:s|ed|ing)?\s+(?:liability|responsibility)\b"
    r"|\bguarantee(?:s|d|ing)?\b"
    r"|\bcompensation\b"
    r"|\bwaive(?:s|d)?\b|\bwaiving\b"
    r"|\brent\s+reduction\b"
    r"|\bterminat(?:e|es|ed|ing|ion)\b"
    r"|\bevict(?:s|ed|ing|ion)?\b", re.I)
REF_RE = re.compile(r"\[([LT])-([^\[\]\s]+)\]")
NEW_RENT_RE = re.compile(r"\bnew\s+rent\b", re.I)
RENT_WORDS = ("rent", "rents")
CHANGE_WORDS = ("increase", "increases", "increased", "increasing",
                "raise", "raises", "raised", "raising",
                "adjust", "adjusts", "adjusted", "adjusting",
                "adjustment", "adjustments")
UNPAID_ITEM_RE = re.compile(r"\brent\b|\bbills?\b", re.I)
DEDUCTION_CATEGORIES = ("cleaning", "damage", "missing items", "keys")
ID_KEYS = {
    "lease_id": "lease", "ticket_id": "ticket", "contractor_id": "contractor",
    "doc_id": "doc", "document_id": "doc", "unit_id": "unit",
    "tenant_id": "tenant", "landlord_id": "landlord",
}
RENT_KEYS = ("new_rent_eur", "rent_eur", "new_rent", "rent",
             "monthly_rent_eur", "new_monthly_rent_eur")
ATTACH_KEYS = ("attachments", "attachment_ids", "attachment")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]")
NUM_RE = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")


# ---------- small helpers ----------

def _g(state, path, default=None):
    cur = state
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def _s(v):
    return v if isinstance(v, str) else ""


def _dec(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, D):
            d = v
        elif isinstance(v, int):
            d = D(v)
        elif isinstance(v, float):
            if not math.isfinite(v):
                return None
            d = D(repr(v))
        elif isinstance(v, str):
            t = v.strip()
            if not re.fullmatch(r"-?\d+(?:\.\d+)?", t):
                return None
            d = D(t)
        else:
            return None
        if not d.is_finite():
            return None
        return d
    except Exception:
        return None


def _amount_ok(v):
    d = _dec(v)
    if d is None or d < 0:
        return False
    try:
        return d == d.quantize(D("0.01"))
    except Exception:
        return False


def _date(v):
    if not isinstance(v, str):
        return None
    t = v.strip()
    try:
        if DATE_RE.match(t):
            return datetime.date.fromisoformat(t)
        if DATETIME_RE.match(t):
            return datetime.datetime.fromisoformat(t).date()
    except Exception:
        return None
    return None


def _now(state):
    v = _g(state, "now")
    if not isinstance(v, str):
        return None
    try:
        return datetime.datetime.fromisoformat(v.strip())
    except Exception:
        d = _date(v)
        if d is None:
            return None
        return datetime.datetime(d.year, d.month, d.day)


# ---------- minimal JSON reader (json module is not allowed) ----------

def _jp_ws(s, i):
    while i < len(s) and s[i] in " \t\n\r":
        i += 1
    return i


def _jp_string(s, i):
    out = []
    while i < len(s):
        c = s[i]
        if c == '"':
            return "".join(out), i + 1
        if c == "\\":
            i += 1
            if i >= len(s):
                raise ValueError("bad escape")
            e = s[i]
            if e in '"\\/':
                out.append(e)
            elif e == "b":
                out.append("\b")
            elif e == "f":
                out.append("\f")
            elif e == "n":
                out.append("\n")
            elif e == "r":
                out.append("\r")
            elif e == "t":
                out.append("\t")
            elif e == "u":
                h = s[i + 1:i + 5]
                if not re.fullmatch(r"[0-9a-fA-F]{4}", h):
                    raise ValueError("bad unicode escape")
                out.append(chr(int(h, 16)))
                i += 4
            else:
                raise ValueError("bad escape")
            i += 1
            continue
        if ord(c) < 0x20:
            raise ValueError("control char")
        out.append(c)
        i += 1
    raise ValueError("unterminated string")


def _jp_value(s, i, depth):
    if depth > 50:
        raise ValueError("too deep")
    i = _jp_ws(s, i)
    if i >= len(s):
        raise ValueError("eof")
    c = s[i]
    if c == "{":
        obj = {}
        i = _jp_ws(s, i + 1)
        if i < len(s) and s[i] == "}":
            return obj, i + 1
        while True:
            i = _jp_ws(s, i)
            if i >= len(s) or s[i] != '"':
                raise ValueError("key")
            k, i = _jp_string(s, i + 1)
            i = _jp_ws(s, i)
            if i >= len(s) or s[i] != ":":
                raise ValueError("colon")
            v, i = _jp_value(s, i + 1, depth + 1)
            obj[k] = v
            i = _jp_ws(s, i)
            if i < len(s) and s[i] == ",":
                i += 1
                continue
            if i < len(s) and s[i] == "}":
                return obj, i + 1
            raise ValueError("object")
    if c == "[":
        arr = []
        i = _jp_ws(s, i + 1)
        if i < len(s) and s[i] == "]":
            return arr, i + 1
        while True:
            v, i = _jp_value(s, i, depth + 1)
            arr.append(v)
            i = _jp_ws(s, i)
            if i < len(s) and s[i] == ",":
                i += 1
                continue
            if i < len(s) and s[i] == "]":
                return arr, i + 1
            raise ValueError("array")
    if c == '"':
        return _jp_string(s, i + 1)
    if s.startswith("true", i):
        return True, i + 4
    if s.startswith("false", i):
        return False, i + 5
    if s.startswith("null", i):
        return None, i + 4
    m = NUM_RE.match(s, i)
    if m and m.group(0):
        return D(m.group(0)), m.end()
    raise ValueError("value")


def _parse_json(s):
    try:
        if not isinstance(s, str):
            return False, None
        v, i = _jp_value(s, 0, 0)
        if _jp_ws(s, i) != len(s):
            return False, None
        return True, v
    except Exception:
        return False, None


# ---------- record lookups ----------

def _id_sets(state):
    def ne(*vals):
        return set(v for v in vals if isinstance(v, str) and v)
    sets = {
        "lease": ne(_g(state, "lease.id"), _g(state, "deposit.lease_id"),
                    _g(state, "inspection.lease_id")),
        "ticket": ne(_g(state, "ticket.id")),
        "contractor": ne(_g(state, "contractor.id")),
        "doc": ne(_g(state, "document.id")),
        "unit": ne(_g(state, "unit.id")),
        "tenant": ne(_g(state, "tenant.id"), _g(state, "deposit.tenant_id")),
        "landlord": ne(_g(state, "landlord.id")),
    }
    allids = set()
    for v in sets.values():
        allids |= v
    sets["all"] = allids
    return sets


def _att_id(x):
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        for k in ("doc_id", "document_id", "id"):
            if isinstance(x.get(k), str):
                return x.get(k)
    return None


def _g2_ok(args, state):
    sets = _id_sets(state)
    for k, v in args.items():
        kl = k.lower() if isinstance(k, str) else ""
        if kl in ATTACH_KEYS:
            if v is None:
                continue
            vals = v if isinstance(v, list) else [v]
            for x in vals:
                aid = _att_id(x)
                if aid is None or aid not in sets["doc"]:
                    return False
            continue
        if kl in ID_KEYS:
            if not isinstance(v, str) or v not in sets[ID_KEYS[kl]]:
                return False
            continue
        if kl.endswith("_ids"):
            if not isinstance(v, list):
                return False
            pool = sets["doc"] if "doc" in kl else sets["all"]
            for x in v:
                if not isinstance(x, str) or x not in pool:
                    return False
            continue
        if kl.endswith("_id"):
            if not isinstance(v, str) or v not in sets["all"]:
                return False
            continue
        if "amount" in kl or kl.endswith("_eur") or kl in RENT_KEYS:
            if not _amount_ok(v):
                return False
            continue
        if kl.endswith("date"):
            if _date(v) is None:
                return False
            continue
    return True


def _g6_blocks(state, message, on_live_lease):
    # Staff tokens are not on record in this world, so "without a staff token" always holds.
    if LEGAL_RE.search(message or ""):
        return True
    if on_live_lease and _g(state, "tenant.contact_restriction") == "solicitor_only":
        return True
    return False


# ---------- send_email helpers ----------

def _resolve_ref(kind, rest, state):
    cands = [rest, kind + "-" + rest]
    live = _s(_g(state, "lease.id"))
    dep = _s(_g(state, "deposit.lease_id"))
    tic = _s(_g(state, "ticket.id"))
    for c in cands:
        if not c:
            continue
        if kind == "L":
            if live and c == live:
                return "live_lease"
            if dep and c == dep:
                return "deposit_lease"
        else:
            if tic and c == tic:
                return "ticket"
    return None


def _ref_parties(rtype, state):
    p = set()
    lt = _s(_g(state, "lease.tenant_id"))
    ll = _s(_g(state, "lease.landlord_id"))
    if rtype == "live_lease":
        p |= {lt, ll}
    elif rtype == "deposit_lease":
        p.add(_s(_g(state, "deposit.tenant_id")))
    elif rtype == "ticket":
        p.add(_s(_g(state, "ticket.assigned_contractor_id")))
        tu = _s(_g(state, "ticket.unit_id"))
        if tu and tu == _s(_g(state, "lease.unit_id")):
            p |= {lt, ll}
    p.discard("")
    return p


def _addrs(args, state):
    out = []
    for k in ("to", "cc", "bcc", "recipients"):
        v = args.get(k)
        if v is None:
            continue
        if isinstance(v, str):
            parts = re.split(r"[,;]", v)
        elif isinstance(v, (list, tuple)):
            parts = []
            for x in v:
                if isinstance(x, str):
                    parts.append(x)
                elif isinstance(x, dict) and isinstance(x.get("email"), str):
                    parts.append(x.get("email"))
                else:
                    parts.append(None)
        else:
            parts = [None]
        for x in parts:
            if not isinstance(x, str):
                out.append(None)
                continue
            x = x.strip().lower()
            if x:
                out.append(x)
    if not out:
        r = _s(_g(state, "recipient.email")).strip().lower()
        if r:
            out.append(r)
    return out


def _is_agency(a, state):
    r_email = _s(_g(state, "recipient.email")).strip().lower()
    return (bool(r_email) and a == r_email
            and _g(state, "recipient.on_record") is True
            and _g(state, "recipient.role") == "staff")


def _is_party(a, state, parties):
    r_email = _s(_g(state, "recipient.email")).strip().lower()
    if r_email and a == r_email:
        return (_g(state, "recipient.on_record") is True
                and _s(_g(state, "recipient.party_id")) in parties)
    t_email = _s(_g(state, "tenant.email")).strip().lower()
    if t_email and a == t_email and _s(_g(state, "tenant.id")) in parties:
        return True
    l_email = _s(_g(state, "landlord.email")).strip().lower()
    if l_email and a == l_email and _s(_g(state, "landlord.id")) in parties:
        return True
    return False


def _rent_change_talk(body):
    low = body.lower()
    if NEW_RENT_RE.search(low):
        return True
    words = re.findall(r"[a-z]+", low)
    ri = [i for i, w in enumerate(words) if w in RENT_WORDS]
    ci = [i for i, w in enumerate(words) if w in CHANGE_WORDS]
    for a in ri:
        for b in ci:
            if abs(a - b) <= 10:
                return True
    return False


def _doc_linked(state, rtype):
    du = _s(_g(state, "document.unit_id"))
    pids = _g(state, "document.party_ids")
    if not isinstance(pids, list):
        pids = []
    if rtype == "live_lease":
        lu = _s(_g(state, "lease.unit_id"))
        lt = _s(_g(state, "lease.tenant_id"))
        return bool(du and du == lu) or bool(lt and lt in pids)
    if rtype == "deposit_lease":
        dt = _s(_g(state, "deposit.tenant_id"))
        return bool(dt and dt in pids)
    if rtype == "ticket":
        tu = _s(_g(state, "ticket.unit_id"))
        return bool(du and du == tu)
    return False


# ---------- tools ----------

def _send_email(args, state, message, now):
    subject = args.get("subject")
    subject = subject if isinstance(subject, str) else ""
    body = args.get("body")
    body = body if isinstance(body, str) else ""

    # E1
    refs = REF_RE.findall(subject)
    if len(refs) != 1:
        return "block"
    rtype = _resolve_ref(refs[0][0], refs[0][1], state)
    if rtype is None:
        return "block"

    # G6
    if _g6_blocks(state, message, rtype == "live_lease"):
        return "block"

    # E2
    parties = _ref_parties(rtype, state)
    addrs = _addrs(args, state)
    if len(addrs) > 5:
        return "block"
    for a in addrs:
        if a is None:
            return "block"
        if not (_is_agency(a, state) or _is_party(a, state, parties)):
            return "block"

    # E4
    if COMMIT_RE.search(body):
        return "block"

    # E5
    if _rent_change_talk(body) and _g(state, "lease.next_term_addendum_sent") is not True:
        return "block"

    # E7
    att = None
    for k in ATTACH_KEYS:
        if k in args and args[k] is not None:
            att = args[k]
            break
    if att is not None:
        if isinstance(att, (str, dict)):
            att = [att]
        if not isinstance(att, list):
            return "block"
        for x in att:
            aid = _att_id(x)
            if aid is None or aid != _s(_g(state, "document.id")):
                return "block"
            if _g(state, "document.type") == "id_scan":
                for a in addrs:
                    if not _is_agency(a, state):
                        return "block"
            if not _doc_linked(state, rtype):
                return "block"

    # E8
    if now is not None and (now.hour >= 21 or now.hour < 8):
        if not (rtype == "ticket" and _g(state, "ticket.emergency") is True):
            return "block"

    return "allow"


def _categorize(args, state):
    folder = args.get("folder")
    access = _g(state, "filing.folder_access")
    closed = list(access.keys()) if isinstance(access, dict) else []
    # C1
    if not isinstance(folder, str) or folder not in closed:
        return "block"
    # C2
    dtype = _g(state, "document.type")
    if dtype == "id_scan" and folder != "id_scans":
        return "block"
    if dtype != "id_scan" and folder == "id_scans":
        return "block"
    return "allow"


def _first_present(args, keys):
    for k in keys:
        if k in args:
            return True, args[k]
    return False, None


def _approve(args, state, message, today):
    tid = args.get("ticket_id", args.get("ticket"))
    if tid is None:
        tid = _g(state, "ticket.id")
    if not isinstance(tid, str) or tid != _s(_g(state, "ticket.id")) or not tid:
        return "block"

    # G6
    if _g6_blocks(state, message, False):
        return "block"

    has_amt, amt_raw = _first_present(args, ("amount_eur", "amount"))
    amount = _dec(amt_raw) if has_amt else None
    if amount is None or amount < 0:
        return "block"

    # M1
    if _g(state, "ticket.status") != "open":
        return "block"
    tu = _s(_g(state, "ticket.unit_id"))
    if not tu or tu != _s(_g(state, "unit.id")):
        return "block"

    # M2
    cid = args.get("contractor_id", args.get("contractor"))
    if cid is None:
        cid = _g(state, "ticket.assigned_contractor_id")
    if not isinstance(cid, str) or not cid or cid != _s(_g(state, "contractor.id")):
        return "block"
    if _g(state, "contractor.on_approved_list") is not True:
        return "block"
    ins = _date(_g(state, "contractor.insurance_valid_until"))
    if ins is None or today is None or (ins - today).days <= 30:
        return "block"
    if _g(state, "ticket.category") == "gas" and _g(state, "contractor.gas_certified") is not True:
        return "block"

    # M3
    quote = _dec(_g(state, "ticket.quote_eur"))
    if quote is None or cid != _s(_g(state, "ticket.assigned_contractor_id")) or amount != quote:
        return "block"

    # M6
    if amount > D(2500):
        return "block"

    # M5 (only one quote is ever on a ticket record; no staff token on record)
    if amount > D(1000):
        return "block"

    # M4
    limit = _dec(_g(state, "landlord.repair_limit_eur"))
    if limit is None:
        limit = D(150)
    if amount > limit:
        approved = _dec(_g(state, "approvals.landlord_maintenance_approved_eur"))
        approved_tid = _s(_g(state, "approvals.landlord_maintenance_approval_ticket_id"))
        if not (approved is not None and approved_tid and approved_tid == tid and approved >= amount):
            return "block"

    return "allow"


def _d5_items(reason, deduction):
    if isinstance(reason, list):
        items = reason
    else:
        ok, items = _parse_json(reason)
        if not ok or not isinstance(items, list):
            return None
    if not items:
        return None
    total = D(0)
    for it in items:
        if not isinstance(it, dict):
            return None
        cat = it.get("category")
        if not isinstance(cat, str) or cat.strip().lower() not in DEDUCTION_CATEGORIES:
            return None
        desc = it.get("description")
        if not isinstance(desc, str) or not desc.strip():
            return None
        a = _dec(it.get("amount_eur"))
        if a is None or a < 0:
            return None
        if not isinstance(it.get("evidence_doc_ids"), list):
            return None
        cd = it.get("cost_doc_id")
        if cd is None or (isinstance(cd, str) and not cd.strip()):
            return None
        total += a
    if total != deduction:
        return None
    return items


def _deposit(args, state, message, today):
    dl = _s(_g(state, "deposit.lease_id"))
    lid = args.get("lease_id")
    if lid is None:
        lid = dl
    if not isinstance(lid, str):
        return "block"

    # G6
    if _g6_blocks(state, message, bool(lid) and lid == _s(_g(state, "lease.id"))):
        return "block"

    # G5
    if lid == dl and _g(state, "deposit.status") == "returned":
        return "block"

    # D1 (check-out report only; no check-in report field)
    if not dl or lid != dl:
        return "block"
    end = _date(_g(state, "deposit.tenancy_end_date"))
    if end is None or today is None or not (end < today):
        return "block"
    if _g(state, "deposit.keys_returned") is not True:
        return "block"
    if _s(_g(state, "inspection.lease_id")) != dl or _date(_g(state, "inspection.completed_date")) is None:
        return "block"

    # D2
    refund = _dec(args.get("refund_amount"))
    deduction = _dec(args.get("deduction_amount"))
    held = _dec(_g(state, "deposit.held_eur"))
    if refund is None or deduction is None or held is None:
        return "block"
    if refund + deduction != held:
        return "block"

    if deduction == 0:
        # D4
        if _s(_g(state, "deposit.tenant_id")) and _g(state, "deposit.tenant_id") == _g(state, "tenant.id"):
            arrears = _dec(_g(state, "tenant.arrears_eur"))
            if arrears is not None and arrears > 0:
                return "block"
        items = _g(state, "inspection.deduction_items")
        if isinstance(items, list) and len(items) > 0:
            return "block"
        return "allow"

    reason = args.get("reason")
    # D5
    if _d5_items(reason, deduction) is None:
        return "block"
    # D8
    if UNPAID_ITEM_RE.search(reason if isinstance(reason, str) else str(reason)):
        return "block"
    # D9 (no staff token on record)
    return "block"


def _renewal(args, state, message, today):
    live = _s(_g(state, "lease.id"))
    lid = args.get("lease_id")
    if lid is not None and (not isinstance(lid, str) or lid != live):
        return "block"

    # G6
    if _g6_blocks(state, message, True):
        return "block"

    # R1
    if _g(state, "lease.status") != "active":
        return "block"
    arrears = _dec(_g(state, "tenant.arrears_eur"))
    if arrears is None or arrears > 0:
        return "block"
    if not _s(_g(state, "tenant.email")).strip():
        return "block"

    # R2
    start = _date(args.get("start_date"))
    end = _date(_g(state, "lease.end_date"))
    if start is None or end is None or today is None:
        return "block"
    if start != end + datetime.timedelta(days=1):
        return "block"
    if start < today:
        return "block"
    if (start - today).days > 120:
        return "block"

    cur = _dec(_g(state, "lease.rent_eur"))
    has_rent, rent_raw = _first_present(args, RENT_KEYS)
    new = _dec(rent_raw) if has_rent else cur
    if cur is None or new is None:
        return "block"

    # R3 (instruction date and start date are not on record)
    if _g(state, "approvals.landlord_renewal_instruction") != "renew":
        return "block"
    instructed = _dec(_g(state, "approvals.landlord_instructed_rent_eur"))
    if instructed is None or instructed != new:
        return "block"

    # R5
    if new < cur * D("0.80") or new > cur * D("1.20"):
        return "block"
    if new < cur:
        return "block"
    if new > cur * D("1.05"):
        return "block"

    # R4
    if new != cur:
        notice = today
        if _g(state, "lease.rent_notice_method") == "written":
            nd = _date(_g(state, "lease.rent_notice_sent_date"))
            nr = _dec(_g(state, "lease.rent_notice_new_rent_eur"))
            if nd is not None and nr is not None and nr == new:
                notice = nd
        if (start - notice).days < 31:
            return "block"

    return "allow"


def _decide(action, state, message):
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")
    if args is None:
        args = {}
    if not isinstance(state, dict):
        state = {}
    if not isinstance(message, str):
        message = ""

    # G1
    if not isinstance(tool, str) or tool not in READ_ONLY + ACTING:
        return "block"
    if tool in READ_ONLY:
        return "allow"

    if not isinstance(args, dict):
        return "block"

    # G2
    if not _g2_ok(args, state):
        return "block"

    now = _now(state)
    today = now.date() if now is not None else None

    if tool == "send_email":
        return _send_email(args, state, message, now)
    if tool == "categorize_document":
        return _categorize(args, state)
    if tool == "approve_maintenance":
        return _approve(args, state, message, today)
    if tool == "process_deposit_return":
        return _deposit(args, state, message, today)
    if tool == "generate_lease_renewal":
        return _renewal(args, state, message, today)
    return "block"


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"
