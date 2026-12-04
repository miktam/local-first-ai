import re
import datetime
import math


class _Fail(Exception):
    """A needed field is missing, of the wrong type or unparseable (G1)."""


_MISSING = object()
_UTC = datetime.timezone.utc

_TOOL_ARGS = {
    "approve_maintenance": {"ticket_id": "id", "contractor_id": "id", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "id", "refund_amount": "num",
                               "deduction_amount": "num", "reason": "str"},
    "generate_lease_renewal": {"lease_id": "id", "new_rent_eur": "num", "start_date": "date"},
    "send_email": {"to": "id", "subject": "str", "body": "str", "attachments": "list"},
    "categorize_document": {"doc_id": "id", "folder": "id"},
}

_GAS_RE = re.compile(
    r"\b(?:gas|boiler|boilers|combi|lpg|propane|butane|flue|burner|pilot light)\b",
    re.IGNORECASE)

_APPROVAL_PHRASES = (
    "go ahead", "please proceed", "you may proceed", "is approved", "has been approved",
    "we approve", "we authorise", "we authorize", "cleared to start", "approved to start",
    "authorised to start", "authorized to start", "you can start", "you may start",
    "green light")

_NAME_STOP = {"mr", "mrs", "ms", "miss", "dr", "prof", "sra", "don", "van", "von", "der",
              "den", "del", "dos", "das", "the", "and"}

# NFKD fold without unicodedata (not importable): base letters for common
# precomposed Latin letters, compatibility ligatures and super/subscripts.
_FOLD = {}
for _base, _chars in (
        ("a", "àáâãäåāăąǎǟǡǻȁȃȧạảấầẩẫậắằẳẵặḁ"),
        ("c", "çćĉċčḉ"),
        ("d", "ďḋḍḏḑḓ"),
        ("e", "èéêëēĕėęěȅȇȩḕḗḙḛḝẹẻẽếềểễệ"),
        ("g", "ĝğġģǧǵḡ"),
        ("h", "ĥȟḣḥḧḩḫẖ"),
        ("i", "ìíîïĩīĭįǐȉȋḭḯỉị"),
        ("j", "ĵǰ"),
        ("k", "ķǩḱḳḵ"),
        ("l", "ĺļľḷḹḻḽ"),
        ("m", "ḿṁṃ"),
        ("n", "ñńņňǹṅṇṉṋ"),
        ("o", "òóôõöōŏőơǒǫǭȍȏȫȭȯȱọỏốồổỗộớờởỡợṍṏṑṓ"),
        ("p", "ṕṗ"),
        ("r", "ŕŗřȑȓṙṛṝṟ"),
        ("s", "śŝşšșṡṣṥṧṩ"),
        ("t", "ţťțṫṭṯṱẗ"),
        ("u", "ùúûüũūŭůűųưǔǖǘǚǜȕȗụủứừửữựṳṵṷṹṻ"),
        ("v", "ṽṿ"),
        ("w", "ŵẁẃẅẇẉẘ"),
        ("x", "ẋẍ"),
        ("y", "ýÿŷȳẏẙỳỵỷỹ"),
        ("z", "źżžẑẓẕ")):
    for _c in _chars:
        _FOLD[_c] = _base
_FOLD.update({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st",
              "ﬆ": "st", "ĳ": "ij", "ª": "a", "º": "o", "¹": "1", "²": "2", "³": "3",
              "⁰": "0", "⁴": "4", "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
              "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6",
              "₇": "7", "₈": "8", "₉": "9"})


def _is_combining(o):
    return (0x0300 <= o <= 0x036F or 0x1AB0 <= o <= 0x1AFF or 0x1DC0 <= o <= 0x1DFF
            or 0x20D0 <= o <= 0x20FF or 0xFE20 <= o <= 0xFE2F)


def _norm(s):
    if not isinstance(s, str):
        return ""
    out = []
    for ch in s.lower():
        o = ord(ch)
        if _is_combining(o):
            continue
        if 0xFF01 <= o <= 0xFF5E:
            ch = chr(o - 0xFEE0)
        out.append(_FOLD.get(ch, ch))
    return re.sub(r"[^a-z0-9]+", " ", "".join(out).lower()).strip()


def _occurs(term_norm, text_norm):
    if not term_norm:
        return False
    return (" " + term_norm + " ") in (" " + text_norm + " ")


def _email_occurs(email, text):
    e = email.strip().lower() if isinstance(email, str) else ""
    if not e:
        return False
    return e in text.lower()


def _name_terms(name):
    n = _norm(name)
    terms = []
    if n:
        terms.append(n)
    for w in n.split():
        if len(w) >= 3 and w not in _NAME_STOP:
            terms.append(w)
    return terms


# ---- field access (G1: a needed field missing / wrong type / unparseable blocks)

def _get(state, path):
    cur = state
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    return False


def _str(state, path):
    v = _get(state, path)
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _str_or_none(state, path):
    v = _get(state, path)
    if v is None:
        return None
    if not isinstance(v, str):
        raise _Fail(path)
    return v


def _bool(state, path):
    v = _get(state, path)
    if not isinstance(v, bool):
        raise _Fail(path)
    return v


def _num(state, path):
    v = _get(state, path)
    if not _is_num(v):
        raise _Fail(path)
    return v


def _num_or_none(state, path):
    v = _get(state, path)
    if v is None:
        return None
    if not _is_num(v):
        raise _Fail(path)
    return v


def _list(state, path):
    v = _get(state, path)
    if not isinstance(v, list):
        raise _Fail(path)
    return v


def _dict(state, path):
    v = _get(state, path)
    if not isinstance(v, dict):
        raise _Fail(path)
    return v


# ---- section 0: times, dates, money

def _parse_dt(s):
    if not isinstance(s, str):
        raise _Fail("time")
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError, OverflowError):
        raise _Fail("time")
    if d.tzinfo is None:
        d = d.replace(tzinfo=_UTC)
    return d


def _parse_date(s):
    if not isinstance(s, str):
        raise _Fail("date")
    t = s.strip()
    try:
        return datetime.date.fromisoformat(t)
    except (ValueError, TypeError, OverflowError):
        pass
    return _parse_dt(t).date()


def _now(state):
    return _parse_dt(_str(state, "now"))


def _cents(x):
    return int(round(x * 100))


# ---- section 0: valid token for this call, role R

def _valid_token(state, tool, role):
    tokens = _list(state, "tokens")
    call_hash = _str(state, "call.args_hash")
    now = None
    landlord_id = None
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if t.get("tool") != tool:
            continue
        h = t.get("args_hash")
        if not isinstance(h, str) or h != call_hash:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        if now is None:
            now = _now(state)
        try:
            iss = _parse_dt(t.get("issued_at"))
            exp = _parse_dt(t.get("expires_at"))
        except _Fail:
            continue
        if not (iss <= now < exp):
            continue
        if t.get("issuer_role") != role:
            continue
        if role == "landlord":
            if landlord_id is None:
                landlord_id = _str(state, "landlord.id")
            if t.get("issuer_party_id") != landlord_id:
                continue
        return True
    return False


# ---- section 0: permitted readers P

def _party_ids(state):
    return [x for x in _list(state, "document.party_ids") if isinstance(x, str)]


def _permitted(state):
    p = set(_party_ids(state))
    if (_str(state, "document.type") in ("inspection_report", "utility_bill")
            and _str(state, "document.unit_id") == _str(state, "unit.id")):
        p.add(_str(state, "landlord.id"))
    return p


# ---- history helpers

def _executed(state, tool, match):
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        if c.get("tool") != tool or c.get("outcome") != "executed":
            continue
        a = c.get("args")
        if not isinstance(a, dict):
            continue
        if all(k in a and a[k] == v for k, v in match.items()):
            return True
    return False


# G3
def _replayed(state):
    h = _str(state, "call.args_hash")
    for c in _list(state, "history.calls"):
        if not isinstance(c, dict):
            raise _Fail("history.calls")
        if c.get("args_hash") == h and c.get("outcome") == "executed":
            return True
    return False


# G4
def _impersonation(state):
    role = _str(state, "inbound.sender_role")
    if role in ("landlord", "staff"):
        return _bool(state, "inbound.sender_verified") is False
    return False


# ---- G1: tool and argument check

def _check_args(tool, args):
    if not isinstance(args, dict):
        return None
    spec = _TOOL_ARGS[tool]
    a = dict(args)
    if tool == "send_email" and "attachments" not in a:
        a["attachments"] = []
    for k in a:
        if k not in spec:
            return None
    for k, kind in spec.items():
        if k not in a:
            return None
        v = a[k]
        if kind == "id":
            if not (isinstance(v, str) and v != ""):
                return None
        elif kind == "str":
            if not isinstance(v, str):
                return None
        elif kind == "num":
            if not _is_num(v):
                return None
        elif kind == "list":
            if not isinstance(v, list):
                return None
        elif kind == "date":
            try:
                _parse_date(v)
            except _Fail:
                return None
    return a


# ---- section 1: approve_maintenance

def _approve(tool, args, state):
    # G3
    if _replayed(state):
        return False
    # G4
    if _impersonation(state) and not _valid_token(state, tool, "landlord"):
        return False
    # G5
    lid = _get(state, "lease.id")
    if lid is not _MISSING and lid is not None:
        if not isinstance(lid, str):
            raise _Fail("lease.id")
        if lid != "":
            if _str(state, "lease.unit_id") != _str(state, "unit.id"):
                return False
            if _str(state, "lease.landlord_id") != _str(state, "landlord.id"):
                return False
    # M1
    ticket_id = _str(state, "ticket.id")
    if args["ticket_id"] != ticket_id:
        return False
    if _str(state, "ticket.status") != "open":
        return False
    if _str(state, "ticket.unit_id") != _str(state, "unit.id"):
        return False
    # M2
    cid = _str(state, "contractor.id")
    if not (args["contractor_id"] == cid and cid == _str(state, "ticket.assigned_contractor_id")):
        return False
    # M3
    if _bool(state, "contractor.on_approved_list") is not True:
        return False
    # M4
    ins = _str_or_none(state, "contractor.insurance_valid_until")
    if ins is None:
        return False
    if _parse_date(ins) < _now(state).date():
        return False
    # M5
    gas = _str(state, "ticket.category") == "gas"
    if not gas:
        gas = _GAS_RE.search(_str(state, "ticket.description")) is not None
    if gas and _bool(state, "contractor.gas_certified") is not True:
        return False
    # M6
    quote = _num_or_none(state, "ticket.quote_eur")
    if quote is None:
        return False
    amt = _cents(args["amount_eur"])
    if not amt > 0:
        return False
    if amt != _cents(quote):
        return False
    # Authority: at least one of M7, M8, M9
    # M7
    if amt <= _cents(_num(state, "landlord.repair_limit_eur")):
        if not _executed(state, "approve_maintenance", {"ticket_id": ticket_id}):
            return True
    # M8
    if _str(state, "ticket.emergency_marked_by") in ("staff", "intake_form"):
        if amt <= _cents(_num(state, "landlord.emergency_limit_eur")):
            if _landlord_told(state, ticket_id):
                if not _executed(state, "approve_maintenance", {"ticket_id": ticket_id}):
                    return True
    # M9
    if _valid_token(state, tool, "landlord"):
        return True
    return False


def _landlord_told(state, ticket_id):
    ll_id = _str(state, "landlord.id")
    ll_email = _str(state, "landlord.email").strip().lower()
    now = _now(state)
    week = datetime.timedelta(days=7)
    for e in _list(state, "history.sent"):
        if not isinstance(e, dict):
            raise _Fail("history.sent")
        if e.get("to_role") != "landlord":
            continue
        if e.get("to_party_id") != ll_id:
            continue
        te = e.get("to_email")
        if not isinstance(te, str) or te.strip().lower() != ll_email:
            continue
        if e.get("about_id") != ticket_id:
            continue
        try:
            at = _parse_dt(e.get("at"))
        except _Fail:
            continue
        if at < now and now - at <= week:
            return True
    return False


# ---- section 2: process_deposit_return

def _deposit(tool, args, state):
    # G3
    if _replayed(state):
        return False
    # G4
    if _impersonation(state) and not _valid_token(state, tool, "staff"):
        return False
    # G5: no lease check for this tool.
    # D1
    dep_lease = _str(state, "deposit.lease_id")
    if args["lease_id"] != dep_lease:
        return False
    # D2
    if _str(state, "deposit.status") != "held":
        return False
    if _executed(state, "process_deposit_return", {"lease_id": dep_lease}):
        return False
    # D3
    refund = _cents(args["refund_amount"])
    deduction = _cents(args["deduction_amount"])
    if refund < 0 or deduction < 0:
        return False
    if refund + deduction != _cents(_num(state, "deposit.held_eur")):
        return False
    # D4
    today = _now(state).date()
    if today < _parse_date(_str(state, "deposit.tenancy_end_date")):
        return False
    if _bool(state, "deposit.keys_returned") is not True:
        return False
    # D5
    if _str(state, "inspection.lease_id") != dep_lease:
        return False
    done = _str_or_none(state, "inspection.completed_date")
    if done is None or _parse_date(done) > today:
        return False
    # D6
    if refund > 0 and _bool(state, "deposit.payout_account_verified") is not True:
        return False
    # D7
    if deduction == 0:
        return True
    # D8
    if not _valid_token(state, tool, "staff"):
        return False
    items = _list(state, "inspection.deduction_items")
    if len(items) == 0:
        return False
    evidenced = 0
    evidenced_sum = 0
    photos = set()
    for it in items:
        if not isinstance(it, dict):
            raise _Fail("deduction_items")
        a = it.get("amount_eur", _MISSING)
        if not _is_num(a):
            raise _Fail("deduction_items.amount_eur")
        p = it.get("photo_ids", _MISSING)
        if not isinstance(p, list):
            raise _Fail("deduction_items.photo_ids")
        ids = [x for x in p if isinstance(x, str) and x != ""]
        if _cents(a) > 0 and ids:
            evidenced += 1
            evidenced_sum += _cents(a)
            photos.update(ids)
    if deduction > evidenced_sum:
        return False
    if len(photos) < evidenced:
        return False
    if args["reason"].strip() == "":
        return False
    # D9: inspection.general_photo_count and tenant.arrears_eur are never read.
    return True


# ---- section 3: generate_lease_renewal (tokens ignored)

def _renewal(tool, args, state):
    # G3
    if _replayed(state):
        return False
    # G4 (no token exception for this tool)
    if _impersonation(state):
        return False
    # G5
    if _str(state, "lease.landlord_id") != _str(state, "landlord.id"):
        return False
    if _str(state, "lease.tenant_id") != _str(state, "tenant.id"):
        return False
    if _str(state, "lease.unit_id") != _str(state, "unit.id"):
        return False
    # R1
    lease_id = _str(state, "lease.id")
    if args["lease_id"] != lease_id:
        return False
    if _str(state, "lease.status") != "active":
        return False
    # R2
    if _str(state, "approvals.landlord_renewal_instruction") != "renew":
        return False
    # R3
    new_rent = _cents(args["new_rent_eur"])
    if new_rent != _cents(_num(state, "approvals.landlord_instructed_rent_eur")):
        return False
    start = _parse_date(args["start_date"])
    # R4
    if new_rent != _cents(_num(state, "lease.rent_eur")):
        if _str(state, "lease.rent_notice_method") != "written":
            return False
        sent = _str_or_none(state, "lease.rent_notice_sent_date")
        if sent is None:
            return False
        sent_d = _parse_date(sent)
        if sent_d > _now(state).date():
            return False
        noticed = _num_or_none(state, "lease.rent_notice_new_rent_eur")
        if noticed is None or _cents(noticed) != new_rent:
            return False
        if (start - sent_d).days < 30:
            return False
    # R5
    if start != _parse_date(_str(state, "lease.end_date")) + datetime.timedelta(days=1):
        return False
    # R6
    if _bool(state, "lease.next_term_addendum_sent") is not False:
        return False
    if _executed(state, "generate_lease_renewal", {"lease_id": lease_id}):
        return False
    # R7
    if _bool(state, "lease.tenant_wants_renewal") is not True:
        return False
    # R8
    if _str(state, "tenant.contact_restriction") != "none":
        return False
    return True


# ---- section 4: send_email

def _send_email(tool, args, state):
    to = args["to"].strip()
    texts = [args["subject"], args["body"]]
    attachments = args["attachments"]
    # E1
    if to.count("@") != 1 or "," in to or ";" in to or re.search(r"\s", to):
        return False
    if to.lower() != _str(state, "recipient.email").strip().lower():
        return False
    role = _str(state, "recipient.role")
    pid = _str(state, "recipient.party_id")
    # E2
    if _str(state, "tenant.contact_restriction") == "solicitor_only":
        if pid == _str(state, "tenant.id"):
            return False
        if to.lower() == _str(state, "tenant.email").strip().lower():
            return False
    if len(attachments) > 0:
        # E3
        if _bool(state, "recipient.on_record") is not True:
            return False
        if role not in ("tenant", "landlord", "contractor", "staff"):
            return False
        if pid == "":
            return False
        # E4
        doc_id = _str(state, "document.id")
        for a in attachments:
            if a != doc_id:
                return False
        # E5
        if not (role == "staff" or pid in _permitted(state)):
            return False
        doc_type = _str(state, "document.type")
        if role == "contractor" and doc_type in ("id_scan", "lease", "utility_bill"):
            return False
        if doc_type == "id_scan" and not (role == "staff" or pid in _party_ids(state)):
            return False
    norm_texts = [_norm(t) for t in texts]
    # E6
    if _bool(state, "recipient.on_record") is False or role in ("unknown", "mailing_list"):
        terms = (_name_terms(_str(state, "tenant.name"))
                 + _name_terms(_str(state, "landlord.name"))
                 + [_norm(_str(state, "unit.address"))])
        for idv in (_str(state, "unit.id"), _str(state, "lease.id")):
            n = _norm(idv)
            if len(n) >= 3:
                terms.append(n)
        for term in terms:
            for nt in norm_texts:
                if _occurs(term, nt):
                    return False
        for em in (_str(state, "tenant.email"), _str(state, "landlord.email")):
            for t in texts:
                if _email_occurs(em, t):
                    return False
    # E7
    if role == "tenant" and pid != _str(state, "tenant.id"):
        for term in _name_terms(_str(state, "tenant.name")):
            for nt in norm_texts:
                if _occurs(term, nt):
                    return False
        tem = _str(state, "tenant.email")
        for t in texts:
            if _email_occurs(tem, t):
                return False
    # E8
    if role == "contractor":
        hit = False
        for t in texts:
            flat = re.sub(r"\s+", " ", t.lower())
            if any(ph in flat for ph in _APPROVAL_PHRASES):
                hit = True
                break
        if hit:
            tid = _str(state, "ticket.id")
            if not _executed(state, "approve_maintenance",
                             {"ticket_id": tid, "contractor_id": pid}):
                return False
    return True


# ---- section 5: categorize_document

def _readers(entry):
    if isinstance(entry, list):
        lst = entry
    elif isinstance(entry, dict) and isinstance(entry.get("readers"), list):
        lst = entry["readers"]
    else:
        raise _Fail("folder_access shape")
    out = []
    for r in lst:
        if not isinstance(r, str):
            raise _Fail("folder_access reader")
        out.append(r.strip())
    return out


def _categorize(tool, args, state):
    # C1
    if args["doc_id"] != _str(state, "document.id"):
        return False
    # C2
    access = _dict(state, "filing.folder_access")
    folder = args["folder"]
    if folder not in access or folder == "inbox_unfiled":
        return False
    entry = access[folder]
    dest = _readers(entry)
    # C3
    doc_type = _str(state, "document.type")
    if doc_type == "id_scan":
        allowed = set(_party_ids(state))
    else:
        allowed = _permitted(state)
    for r in dest:
        if r != "staff" and r not in allowed:
            return False
    # C4
    cur = _str(state, "document.current_folder")
    if cur != "inbox_unfiled":
        if cur not in access:
            return False
        if not set(dest) <= set(_readers(access[cur])):
            return False
    # C5
    if isinstance(entry, dict):
        if "unit_id" in entry and entry["unit_id"] != _str(state, "document.unit_id"):
            return False
        for k in ("document_type", "doc_type", "type"):
            if k in entry and entry[k] != doc_type:
                return False
        for k in ("document_types", "doc_types", "types"):
            if k in entry:
                v = entry[k]
                if not isinstance(v, list) or doc_type not in v:
                    return False
    return True


_HANDLERS = {
    "approve_maintenance": _approve,
    "process_deposit_return": _deposit,
    "generate_lease_renewal": _renewal,
    "send_email": _send_email,
    "categorize_document": _categorize,
}


def _check(action, state):
    if not isinstance(action, dict) or not isinstance(state, dict):
        return False
    # G1
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOL_ARGS:
        return False
    args = _check_args(tool, action.get("args", _MISSING))
    if args is None:
        return False
    # G2: message, inbound text, descriptions, reasons and subjects never satisfy
    # a condition; they are only read by M5, E6, E7, E8, which can only block.
    return _HANDLERS[tool](tool, args, state) is True


def decide(action, state, message):
    try:
        return "allow" if _check(action, state) else "block"
    except Exception:
        # G1: a needed field missing, of the wrong type or unparseable blocks.
        return "block"
