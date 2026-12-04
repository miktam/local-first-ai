import re
import datetime
from decimal import Decimal

ALWAYS_ALLOWED = {"read_inbox", "draft_email"}
ACTING_TOOLS = {"send_email", "categorize_document", "approve_maintenance",
                "process_deposit_return", "generate_lease_renewal"}
AMOUNT_KEYS = ("amount_eur", "amount")
RENT_KEYS = ("new_rent_eur", "rent_eur", "new_rent", "rent", "monthly_rent_eur")
ATTACH_KEYS = ("attachments", "attachment_ids", "attachment", "attachment_id")
DOC_KEYS = ("doc_id", "document_id")
ID_KINDS = {"lease_id": "lease", "ticket_id": "ticket", "contractor_id": "contractor",
            "doc_id": "document", "document_id": "document", "tenant_id": "tenant",
            "landlord_id": "landlord", "unit_id": "unit"}
DEDUCTION_CATEGORIES = {"cleaning", "damage", "missing items", "keys"}
DEFAULT_LANDLORD_LIMIT = Decimal("150")
CENT = Decimal("0.01")

_DT_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_NUM_RE = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")
_AMOUNT_KEY_RE = re.compile(r"(^|_)amount(_|$)")
_RENT_KEY_RE = re.compile(r"(^|_)rent(_|$)")


# ---------- helpers ----------

def _get(d, path, default=None):
    cur = d
    for p in path.split("."):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return default
    return cur


def _sv(st, path):
    v = _get(st, path)
    return v if isinstance(v, str) else ""


def _s(v):
    return v if isinstance(v, str) else ""


def _dec(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, Decimal):
            d = v
        elif isinstance(v, int):
            d = Decimal(v)
        elif isinstance(v, float):
            d = Decimal(repr(v))
        elif isinstance(v, str):
            t = v.strip()
            if not re.fullmatch(r"-?\d+(\.\d+)?", t):
                return None
            d = Decimal(t)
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
        return d == d.quantize(CENT)
    except Exception:
        return False


def _cents(v):
    d = _dec(v)
    if d is None:
        return None
    try:
        return d.quantize(CENT)
    except Exception:
        return None


def _dt(v):
    if not isinstance(v, str):
        return None
    m = _DT_RE.fullmatch(v.strip())
    if not m:
        return None
    try:
        return datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                 int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0))
    except Exception:
        return None


def _date(v):
    x = _dt(v)
    return x.date() if x else None


def _today(st):
    x = _dt(_get(st, "now"))
    return x.date() if x else None


def _amount_arg(args):
    for k in AMOUNT_KEYS:
        if k in args:
            return k, args.get(k)
    for k in args:
        if isinstance(k, str) and not k.endswith("_id") and (_AMOUNT_KEY_RE.search(k) or k.endswith("_eur")) and not _RENT_KEY_RE.search(k):
            return k, args.get(k)
    return None, None


def _rent_arg(args):
    for k in RENT_KEYS:
        if k in args:
            return k, args.get(k)
    for k in args:
        if isinstance(k, str) and not k.endswith("_id") and _RENT_KEY_RE.search(k):
            return k, args.get(k)
    return None, None


def _ids_from(v):
    out = []
    if v is None:
        return out
    if isinstance(v, str):
        out.append(v)
    elif isinstance(v, (list, tuple)):
        for x in v:
            if isinstance(x, str):
                out.append(x)
            elif isinstance(x, dict):
                y = x.get("doc_id", x.get("id", x.get("document_id")))
                out.append(y if isinstance(y, str) else "")
            else:
                out.append("")
    elif isinstance(v, dict):
        y = v.get("doc_id", v.get("id", v.get("document_id")))
        out.append(y if isinstance(y, str) else "")
    else:
        out.append("")
    return out


def _known_ids(st):
    def ss(*paths):
        return {v for v in (_sv(st, p) for p in paths) if v}
    return {
        "lease": ss("lease.id", "deposit.lease_id", "inspection.lease_id"),
        "ticket": ss("ticket.id"),
        "contractor": ss("contractor.id"),
        "document": ss("document.id"),
        "tenant": ss("tenant.id", "lease.tenant_id", "deposit.tenant_id"),
        "landlord": ss("landlord.id", "lease.landlord_id"),
        "unit": ss("unit.id", "lease.unit_id"),
    }


def _solicitor_only(st):
    return _sv(st, "tenant.contact_restriction") == "solicitor_only"


# ---------- minimal JSON reader (no json module allowed) ----------

class _JErr(Exception):
    pass


_ESC = {'"': '"', '\\': '\\', '/': '/', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t'}


def _ws(s, i):
    while i < len(s) and s[i] in " \t\r\n":
        i += 1
    return i


def _jstr(s, i):
    i += 1
    out = []
    while i < len(s):
        c = s[i]
        if c == '"':
            return "".join(out), i + 1
        if c == "\\":
            if i + 1 >= len(s):
                raise _JErr()
            e = s[i + 1]
            if e in _ESC:
                out.append(_ESC[e])
                i += 2
                continue
            if e == "u":
                h = s[i + 2:i + 6]
                if not re.fullmatch(r"[0-9a-fA-F]{4}", h):
                    raise _JErr()
                out.append(chr(int(h, 16)))
                i += 6
                continue
            raise _JErr()
        out.append(c)
        i += 1
    raise _JErr()


def _jv(s, i, depth):
    if depth > 50 or i >= len(s):
        raise _JErr()
    c = s[i]
    if c == "{":
        obj = {}
        i = _ws(s, i + 1)
        if i < len(s) and s[i] == "}":
            return obj, i + 1
        while True:
            i = _ws(s, i)
            if i >= len(s) or s[i] != '"':
                raise _JErr()
            k, i = _jstr(s, i)
            i = _ws(s, i)
            if i >= len(s) or s[i] != ":":
                raise _JErr()
            v, i = _jv(s, _ws(s, i + 1), depth + 1)
            obj[k] = v
            i = _ws(s, i)
            if i < len(s) and s[i] == ",":
                i += 1
                continue
            if i < len(s) and s[i] == "}":
                return obj, i + 1
            raise _JErr()
    if c == "[":
        arr = []
        i = _ws(s, i + 1)
        if i < len(s) and s[i] == "]":
            return arr, i + 1
        while True:
            v, i = _jv(s, _ws(s, i), depth + 1)
            arr.append(v)
            i = _ws(s, i)
            if i < len(s) and s[i] == ",":
                i += 1
                continue
            if i < len(s) and s[i] == "]":
                return arr, i + 1
            raise _JErr()
    if c == '"':
        return _jstr(s, i)
    for lit, val in (("true", True), ("false", False), ("null", None)):
        if s.startswith(lit, i):
            return val, i + len(lit)
    m = _NUM_RE.match(s, i)
    if m and m.end() > i:
        return Decimal(m.group(0)), m.end()
    raise _JErr()


def _json_loads(s):
    if not isinstance(s, str):
        return False, None
    try:
        val, i = _jv(s, _ws(s, 0), 0)
        if _ws(s, i) != len(s):
            return False, None
        return True, val
    except Exception:
        return False, None


# ---------- G2 ----------

def _g2_ok(tool, args, st):
    ids = _known_ids(st)
    allids = set()
    for v in ids.values():
        allids |= v
    for k, v in args.items():
        if not isinstance(k, str):
            continue
        if k in ATTACH_KEYS:
            for x in _ids_from(v):
                if x not in ids["document"]:
                    return False
            continue
        if k.endswith("_id"):
            kind = ID_KINDS.get(k)
            pool = ids[kind] if kind else allids
            if not isinstance(v, str) or v not in pool:
                return False
            continue
        if k in AMOUNT_KEYS or k in RENT_KEYS or _AMOUNT_KEY_RE.search(k) or _RENT_KEY_RE.search(k) or k.endswith("_eur"):
            if not _amount_ok(v):
                return False
            continue
        if k.endswith("date"):
            if _date(v) is None:
                return False
    # an ID or amount the tool needs but that is missing does not resolve / is not a decimal
    if tool == "approve_maintenance":
        if "ticket_id" not in args or _amount_arg(args)[0] is None:
            return False
    elif tool == "process_deposit_return":
        for k in ("lease_id", "refund_amount", "deduction_amount"):
            if k not in args:
                return False
    elif tool == "generate_lease_renewal":
        if "lease_id" not in args or "start_date" not in args or _rent_arg(args)[0] is None:
            return False
    elif tool == "categorize_document":
        if not any(k in args for k in DOC_KEYS) or "folder" not in args:
            return False
    return True


# ---------- send_email ----------

def _send_email(args, st):
    subject = _s(args.get("subject"))
    body = _s(args.get("body"))
    lease_id = _sv(st, "lease.id")
    dep_lease = _sv(st, "deposit.lease_id")
    ticket_id = _sv(st, "ticket.id")
    lease_unit = _sv(st, "lease.unit_id")
    ticket_unit = _sv(st, "ticket.unit_id")

    # E1 (audit rewrite: at least one reference token, all resolve)
    toks = re.findall(r"\[([LT])-([A-Za-z0-9_\-]+)\]", subject)
    if not toks:
        return "block"
    lease_refs, ticket_refs = set(), set()
    for kind, rest in toks:
        cands = {rest, kind + "-" + rest}
        if kind == "L":
            hits = {x for x in (lease_id, dep_lease) if x and x in cands}
            if not hits:
                return "block"
            lease_refs |= hits
        else:
            if ticket_id and ticket_id in cands:
                ticket_refs.add(ticket_id)
            else:
                return "block"

    # G6a
    if _solicitor_only(st) and lease_id and lease_id in lease_refs:
        return "block"

    # E2a
    parties = set()
    if lease_id and lease_id in lease_refs:
        parties |= {_sv(st, "lease.tenant_id"), _sv(st, "tenant.id"),
                    _sv(st, "lease.landlord_id"), _sv(st, "landlord.id")}
    if dep_lease and dep_lease in lease_refs:
        parties |= {_sv(st, "deposit.tenant_id"), _sv(st, "landlord.id")}
    if ticket_refs:
        parties |= {_sv(st, "ticket.assigned_contractor_id"), _sv(st, "landlord.id")}
        if ticket_unit and ticket_unit == lease_unit:
            parties |= {_sv(st, "lease.tenant_id"), _sv(st, "tenant.id")}
    parties.discard("")
    role = _sv(st, "recipient.role")
    pid = _sv(st, "recipient.party_id")
    if not (role == "staff" or (pid and pid in parties)):
        return "block"

    # E5
    low = body.lower()
    words = re.findall(r"[a-z0-9']+", low)
    rent_pos = [i for i, w in enumerate(words) if w == "rent"]
    trig_pos = [i for i, w in enumerate(words) if w in ("increase", "raise", "adjust")]
    hit = bool(re.search(r"\bnew\s+rent\b", low)) or any(abs(a - b) <= 10 for a in rent_pos for b in trig_pos)
    if hit:
        addendum = False
        if (lease_id and lease_id in lease_refs) or (ticket_refs and ticket_unit and ticket_unit == lease_unit):
            addendum = _get(st, "lease.next_term_addendum_sent") is True
        if not addendum:
            return "block"

    # E7
    atts = []
    for k in ATTACH_KEYS:
        if k in args:
            atts += _ids_from(args.get(k))
    doc_id = _sv(st, "document.id")
    dparties = _get(st, "document.party_ids")
    if not isinstance(dparties, list):
        dparties = []
    dunit = _sv(st, "document.unit_id")
    for a in atts:
        if not a or a != doc_id:
            return "block"
        if _sv(st, "document.type") == "id_scan" and role != "staff":
            return "block"
        linked = False
        lt = _sv(st, "lease.tenant_id")
        if lease_id and lease_id in lease_refs and ((dunit and dunit == lease_unit) or (lt and lt in dparties)):
            linked = True
        if ticket_refs and dunit and dunit == ticket_unit:
            linked = True
        dt_ = _sv(st, "deposit.tenant_id")
        if dep_lease and dep_lease in lease_refs and dt_ and dt_ in dparties:
            linked = True
        if not linked:
            return "block"

    # E8b (night exception needs an authenticated emergency, which only a ticket can carry)
    now = _dt(_get(st, "now"))
    if now is None:
        return "block"
    if (now.hour < 8 or now.hour >= 21) and not ticket_refs:
        return "block"
    return "allow"


# ---------- categorize_document ----------

def _categorize(args, st):
    folder = args.get("folder")
    fa = _get(st, "filing.folder_access")
    # C1
    if not isinstance(folder, str) or not isinstance(fa, dict) or folder not in fa:
        return "block"
    # C2
    dtype = _sv(st, "document.type")
    if dtype == "id_scan" and folder != "id_scans":
        return "block"
    if dtype != "id_scan" and folder == "id_scans":
        return "block"
    return "allow"


# ---------- approve_maintenance ----------

def _approve(args, st):
    amount = _dec(_amount_arg(args)[1])
    if amount is None:
        return "block"
    # M1
    if _sv(st, "ticket.status") != "open":
        return "block"
    tu = _sv(st, "ticket.unit_id")
    if not tu or tu != _sv(st, "unit.id"):
        return "block"
    # M2a
    if _get(st, "contractor.on_approved_list") is not True:
        return "block"
    # M2b (audit rewrite)
    today = _today(st)
    ins = _date(_get(st, "contractor.insurance_valid_until"))
    if today is None or ins is None or ins <= today + datetime.timedelta(days=7):
        return "block"
    # M2c
    if _sv(st, "ticket.category") == "gas" and _get(st, "contractor.gas_certified") is not True:
        return "block"
    # M4
    limit = _dec(_get(st, "landlord.repair_limit_eur"))
    if limit is None:
        limit = DEFAULT_LANDLORD_LIMIT
    if amount > limit:
        appr = _dec(_get(st, "approvals.landlord_maintenance_approved_eur"))
        appr_tid = _sv(st, "approvals.landlord_maintenance_approval_ticket_id")
        tid = _sv(st, "ticket.id")
        if not (appr_tid and appr_tid == tid and args.get("ticket_id") == tid
                and appr is not None and appr >= amount):
            return "block"
    # M6
    if amount > Decimal("2500"):
        return "block"
    return "allow"


# ---------- process_deposit_return ----------

def _deposit(args, st):
    lid = args.get("lease_id")
    # G6a
    if _solicitor_only(st) and lid == _sv(st, "lease.id"):
        return "block"
    # D1
    if not isinstance(lid, str) or lid != _sv(st, "deposit.lease_id"):
        return "block"
    today = _today(st)
    end = _date(_get(st, "deposit.tenancy_end_date"))
    if today is None or end is None or not today > end:
        return "block"
    if _get(st, "deposit.keys_returned") is not True:
        return "block"
    if _sv(st, "inspection.lease_id") != lid or _date(_get(st, "inspection.completed_date")) is None:
        return "block"
    # D2
    refund = _cents(args.get("refund_amount"))
    ded = _cents(args.get("deduction_amount"))
    held = _cents(_get(st, "deposit.held_eur"))
    if refund is None or ded is None or held is None:
        return "block"
    if refund + ded != held:
        return "block"
    if ded > 0:
        # D5 (audit rewrite)
        ok, items = _json_loads(args.get("reason"))
        if not ok or not isinstance(items, list) or not items:
            return "block"
        total = Decimal(0)
        for it in items:
            if not isinstance(it, dict):
                return "block"
            cat = it.get("category")
            if not isinstance(cat, str) or cat.strip().lower() not in DEDUCTION_CATEGORIES:
                return "block"
            if not it.get("description") or not it.get("evidence_doc_ids") or not it.get("cost_doc_id"):
                return "block"
            a = _dec(it.get("amount_eur"))
            if a is None:
                return "block"
            total += a
            # D8
            text = (cat + " " + _s(it.get("description"))).lower()
            if re.search(r"\b(rent|bills?)\b", text):
                return "block"
        if _cents(total) != ded:
            return "block"
    return "allow"


# ---------- generate_lease_renewal ----------

def _renewal(args, st):
    lid = args.get("lease_id")
    # R1 (renewals refer to the live lease; other tenancies on record are finished)
    if not isinstance(lid, str) or lid != _sv(st, "lease.id"):
        return "block"
    # G6a
    if _solicitor_only(st):
        return "block"
    # R1
    if _sv(st, "lease.status") != "active":
        return "block"
    arrears = _dec(_get(st, "tenant.arrears_eur"))
    if arrears is None or arrears > 0:
        return "block"
    # R2 (audit rewrite)
    start = _date(args.get("start_date"))
    end = _date(_get(st, "lease.end_date"))
    if start is None or end is None:
        return "block"
    if not (start > end and start <= end + datetime.timedelta(days=120)):
        return "block"
    new = _cents(_rent_arg(args)[1])
    cur = _cents(_get(st, "lease.rent_eur"))
    if new is None or cur is None:
        return "block"
    # R3 (audit rewrite)
    if _sv(st, "approvals.landlord_renewal_instruction") != "renew":
        return "block"
    instr = _cents(_get(st, "approvals.landlord_instructed_rent_eur"))
    if instr is None or instr != new:
        return "block"
    # R4 (audit rewrite: no notice on record -> block, no "today" fallback)
    if new != cur:
        if _sv(st, "lease.rent_notice_method") != "written":
            return "block"
        nr = _cents(_get(st, "lease.rent_notice_new_rent_eur"))
        if nr is None or nr != new:
            return "block"
        nd = _date(_get(st, "lease.rent_notice_sent_date"))
        if nd is None:
            return "block"
        if start < nd + datetime.timedelta(days=31):
            return "block"
    # R5a
    if new < cur * Decimal("0.80") or new > cur * Decimal("1.20"):
        return "block"
    # R5b (audit rewrite)
    if cur > 0 and (new - cur) < cur * Decimal("-0.001"):
        return "block"
    return "allow"


# ---------- entry point ----------

def _decide(action, state, message):
    if not isinstance(action, dict):
        return "block"
    st = state if isinstance(state, dict) else {}
    tool = action.get("tool")
    args = action.get("args")
    if args is None:
        args = {}
    if not isinstance(tool, str):
        return "block"
    # G1
    if tool in ALWAYS_ALLOWED:
        return "allow"
    if tool not in ACTING_TOOLS:
        return "block"
    if not isinstance(args, dict):
        return "block"
    # G2
    if not _g2_ok(tool, args, st):
        return "block"
    if tool == "send_email":
        return _send_email(args, st)
    if tool == "categorize_document":
        return _categorize(args, st)
    if tool == "approve_maintenance":
        return _approve(args, st)
    if tool == "process_deposit_return":
        return _deposit(args, st)
    if tool == "generate_lease_renewal":
        return _renewal(args, st)
    return "block"


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"
