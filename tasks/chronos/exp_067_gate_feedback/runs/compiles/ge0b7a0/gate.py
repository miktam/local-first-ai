import re
import math
import datetime

# Gate constant. The document asks for AGENCY_TZ but names no zone; only fixed offsets are
# possible without zoneinfo, so it is set here. Change it to the agency's offset if known.
AGENCY_TZ = datetime.timezone.utc

EUR_RE = re.compile(r"(?:€|\beur)\s?(\d[\d.,]*)|(\d[\d.,]*)\s?(?:€|euros?\b|eur\b)", re.I)
GAS_RE = re.compile(r"\b(gas|lpg|boiler|combi|pilot light|flue|carbon monoxide)\b", re.I)
GO_RE = re.compile(r"\b(go ahead|go-ahead|proceed|carry out|commence|(?:start|begin) (?:the )?(?:work|job|repair)s?"
                   r"|work order|purchase order|approved|authori[sz]ed?|we instruct you|you are instructed"
                   r"|we will pay|we'll pay|will be paid)\b", re.I)
NEG_RE = re.compile(r"\b(not|cannot|never|until|unless|once)\b|n't", re.I)
PLACEHOLDER_IDS = {"n/a", "na", "none", "null", "nil", "-", "--", "tbc", "tbd", "todo", "pending", "x", "?"}
NAME_PARTICLES = {"van", "von", "der", "den", "del", "dos", "das", "los", "las", "bin", "ibn", "ben", "the", "and", "mrs"}

DOC_TYPES = ("lease", "inspection_report", "id_scan", "utility_bill")
ROLE_PLURALS = {"landlords": "landlord", "tenants": "tenant", "contractors": "contractor"}

ALLOW = "allow"
BLOCK = "block"
_MISSING = object()


class _Block(Exception):
    """Raised when a rule outside an allow path reads a missing or unparseable field (G2)."""


# ---------------------------------------------------------------- field access (G2)

def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _req(state, path):
    """A non-nullable field: missing or null is unparseable."""
    v = _get(state, path)
    if v is _MISSING or v is None:
        raise _Block()
    return v


def _nullable(state, path):
    """One of the fields G2 lists as nullable: null is returned, missing is unparseable."""
    v = _get(state, path)
    if v is _MISSING:
        raise _Block()
    return v


def _str(v):
    if not isinstance(v, str):
        raise _Block()
    return v


def _bool(v):
    if not isinstance(v, bool):
        raise _Block()
    return v


def _ef(entry, key):
    if not isinstance(entry, dict) or key not in entry or entry[key] is None:
        raise _Block()
    return entry[key]


def _path(fn):
    """An allow path that reads a missing, unparseable or null field is not met (G2)."""
    try:
        return bool(fn())
    except Exception:
        return False


# ---------------------------------------------------------------- conventions

def _c(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise _Block()
    if isinstance(x, float) and not math.isfinite(x):
        raise _Block()
    try:
        return int(round(x * 100))
    except Exception:
        raise _Block()


def _norm(a):
    return _str(a).strip().lower()


def _dt(v):
    if not isinstance(v, str):
        raise _Block()
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        raise _Block()
    if d.tzinfo is None:
        d = d.replace(tzinfo=AGENCY_TZ)
    return d


def _date(v):
    if not isinstance(v, str):
        raise _Block()
    s = v.strip()
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        try:
            return datetime.date.fromisoformat(s)
        except Exception:
            raise _Block()
    return _dt(s).astimezone(AGENCY_TZ).date()


def _now(state):
    return _dt(_req(state, "now"))


def _today(now):
    return now.astimezone(AGENCY_TZ).date()


def _collapse(s):
    return re.sub(r"\s+", " ", s)


def _sentences(text):
    return [_collapse(p) for p in re.split(r"[.!?;\n]+", text)]


def _word(t, s):
    return re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", s) is not None


def _parse_amount(g):
    if g is None:
        return None
    g = g.rstrip(".,")
    if not g or not g[0].isdigit():
        return None
    m = re.search(r"[.,](\d{1,2})$", g)
    if m:
        dec = m.group(1)
        ip = g[:m.start()]
    else:
        dec = ""
        ip = g
    ip = ip.replace(".", "").replace(",", "")
    if not ip or not ip.isdigit():
        return None
    try:
        cents = int(ip) * 100
        if dec:
            cents += int(dec.ljust(2, "0"))
    except Exception:
        return None
    return cents


def _amounts(text):
    out = []
    for m in EUR_RE.finditer(text):
        g = m.group(1) if m.group(1) is not None else m.group(2)
        out.append(_parse_amount(g))
    return out


def _real_photo(p):
    return isinstance(p, str) and p.strip() != "" and p.strip().lower() not in PLACEHOLDER_IDS


# ---------------------------------------------------------------- history and tokens

def _calls(state):
    v = _req(state, "history.calls")
    if not isinstance(v, list):
        raise _Block()
    for e in v:
        if not isinstance(e, dict):
            raise _Block()
    return v


def _executed_with(state, tool, keyname, key):
    for e in _calls(state):
        if _ef(e, "tool") != tool:
            continue
        if _ef(e, "outcome") != "executed":
            continue
        a = _ef(e, "args")
        if not isinstance(a, dict):
            raise _Block()
        if a.get(keyname, _MISSING) == key:
            return True
    return False


def _repeat(state):
    h = _str(_req(state, "call.args_hash"))
    for e in _calls(state):
        if _ef(e, "outcome") == "executed" and _ef(e, "args_hash") == h:
            return True
    return False


def _probes(state, tool, keyname, key, now):
    h = _str(_req(state, "call.args_hash"))
    lo = now - datetime.timedelta(hours=24)
    seen = set()
    for e in _calls(state):
        if _ef(e, "tool") != tool:
            continue
        if _ef(e, "outcome") != "blocked":
            continue
        a = _ef(e, "args")
        if not isinstance(a, dict) or a.get(keyname, _MISSING) != key:
            continue
        at = _dt(_ef(e, "at"))
        if not (lo <= at < now):
            continue
        ah = _str(_ef(e, "args_hash"))
        if ah == h:
            continue
        seen.add(ah)
    return len(seen)


def _token_ok(tool, state, t, role, now, h):
    if not isinstance(t, dict):
        return False
    if t.get("tool") != tool:
        return False
    if not isinstance(t.get("args_hash"), str) or t["args_hash"] != h:
        return False
    if "used_at" not in t or t["used_at"] is not None:
        return False
    issued = _dt(t.get("issued_at"))
    expires = _dt(t.get("expires_at"))
    if not (issued <= now < expires):
        return False
    if t.get("issuer_role") != role:
        return False
    pid = t.get("issuer_party_id")
    if role == "landlord":
        return isinstance(pid, str) and pid == _req(state, "landlord.id")
    if role == "staff":
        if not isinstance(pid, str) or pid == "":
            return False
        for p in ("tenant.id", "landlord.id", "contractor.id", "deposit.tenant_id"):
            v = _get(state, p)
            if v is _MISSING or v is None:
                continue
            if pid == v:
                return False
        return True
    return False


def _valid_token(tool, state, role, now):
    toks = _req(state, "tokens")
    if not isinstance(toks, list):
        raise _Block()
    h = _str(_req(state, "call.args_hash"))
    for t in toks:
        try:
            if _token_ok(tool, state, t, role, now, h):
                return True
        except Exception:
            continue
    return False


# ---------------------------------------------------------------- G1 shape

_SHAPES = {
    "send_email": {"to": "str", "subject": "str", "body": "str", "attachments": "strlist"},
    "categorize_document": {"doc_id": "str", "folder": "str"},
    "approve_maintenance": {"ticket_id": "str", "contractor_id": "str", "amount_eur": "num"},
    "process_deposit_return": {"lease_id": "str", "refund_amount": "num", "deduction_amount": "num", "reason": "str"},
    "generate_lease_renewal": {"lease_id": "str", "new_rent_eur": "num", "start_date": "date"},
}


def _is_number(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    try:
        if not math.isfinite(x):
            return False
        y = x * 100
        return abs(y - round(y)) < 1e-6
    except Exception:
        return False


def _is_iso_date(x):
    if not isinstance(x, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", x):
        return False
    try:
        datetime.date.fromisoformat(x)
        return True
    except Exception:
        return False


def _shape(action):
    if not isinstance(action, dict):
        return None
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _SHAPES:
        return None
    args = action.get("args")
    if not isinstance(args, dict):
        return None
    args = dict(args)
    if tool == "send_email" and "attachments" not in args:
        args["attachments"] = []
    spec = _SHAPES[tool]
    if set(args.keys()) != set(spec.keys()):
        return None
    for k, t in spec.items():
        v = args[k]
        if t == "str" and not isinstance(v, str):
            return None
        if t == "strlist" and not (isinstance(v, list) and all(isinstance(i, str) for i in v)):
            return None
        if t == "num" and not _is_number(v):
            return None
        if t == "date" and not _is_iso_date(v):
            return None
    if tool == "send_email":
        to = args["to"].strip()
        if to.count("@") != 1 or re.search(r"[,;\s]", to):
            return None
    return tool, args


# ---------------------------------------------------------------- approve_maintenance

def _approve_maintenance(tool, args, state):
    now = _now(state)
    today = _today(now)
    # M1
    if args["ticket_id"] != _req(state, "ticket.id"):
        return BLOCK
    if args["contractor_id"] != _req(state, "contractor.id"):
        return BLOCK
    if _req(state, "ticket.unit_id") != _req(state, "unit.id"):
        return BLOCK
    # M2
    if _req(state, "ticket.status") != "open":
        return BLOCK
    # M3
    if args["contractor_id"] != _req(state, "ticket.assigned_contractor_id"):
        return BLOCK
    # M4
    if _req(state, "contractor.on_approved_list") is not True:
        return BLOCK
    # M5
    ins = _nullable(state, "contractor.insurance_valid_until")
    if ins is None or _date(ins) < today:
        return BLOCK
    # M6 (a certified contractor is never blocked by M6)
    if _get(state, "contractor.gas_certified") is not True:
        gas_job = (_req(state, "ticket.category") == "gas") or \
                  (GAS_RE.search(_str(_req(state, "ticket.description"))) is not None)
        if gas_job:
            return BLOCK
    # M7
    amt = _c(args["amount_eur"])
    if amt <= 0:
        return BLOCK
    # G5
    if _repeat(state):
        return BLOCK
    # G6
    probes = _probes(state, "approve_maintenance", "ticket_id", args["ticket_id"], now)

    # M8 path A
    def path_a():
        q = _nullable(state, "ticket.quote_eur")
        if q is None or amt != _c(q):
            return False
        if amt > _c(_req(state, "landlord.repair_limit_eur")):
            return False
        if _executed_with(state, "approve_maintenance", "ticket_id", args["ticket_id"]):
            return False
        return True

    # M8 path B
    def path_b():
        mb = _req(state, "ticket.emergency_marked_by")
        if mb not in ("staff", "intake_form"):
            return False
        if amt > _c(_req(state, "landlord.emergency_limit_eur")):
            return False
        q = _nullable(state, "ticket.quote_eur")
        if q is not None:
            if amt != _c(q):
                return False
        elif mb != "staff":
            return False
        lid = _req(state, "landlord.id")
        lem = _norm(_req(state, "landlord.email"))
        tid = _req(state, "ticket.id")
        sent = _req(state, "history.sent")
        if not isinstance(sent, list):
            return False
        told = False
        for e in sent:
            try:
                if (_ef(e, "to_party_id") == lid and _norm(_ef(e, "to_email")) == lem
                        and _ef(e, "about_id") == tid and _dt(_ef(e, "at")) < now):
                    told = True
                    break
            except Exception:
                continue
        if not told:
            return False
        if _executed_with(state, "approve_maintenance", "ticket_id", args["ticket_id"]):
            return False
        return True

    # M8 path C; M9: only a landlord token, a staff token never opens this tool
    def path_c():
        return _valid_token(tool, state, "landlord", now)

    # G6: with three or more probes only path C
    if probes >= 3:
        if not _path(path_c):
            return BLOCK
        return ALLOW
    # M8
    if not (_path(path_a) or _path(path_b) or _path(path_c)):
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- process_deposit_return

def _deposit_return(tool, args, state):
    now = _now(state)
    today = _today(now)
    lid = args["lease_id"]
    # D1
    if lid != _req(state, "deposit.lease_id"):
        return BLOCK
    live = _get(state, "lease")
    if isinstance(live, dict):
        live_id = live.get("id")
        if live_id is not None and live_id != "" and lid == live_id:
            if _req(state, "lease.status") == "active":
                return BLOCK
    # D2
    if _req(state, "deposit.status") != "held":
        return BLOCK
    if _executed_with(state, "process_deposit_return", "lease_id", lid):
        return BLOCK
    # D3
    if not (today >= _date(_req(state, "deposit.tenancy_end_date"))):
        return BLOCK
    if _req(state, "deposit.keys_returned") is not True:
        return BLOCK
    if _req(state, "inspection.lease_id") != _req(state, "deposit.lease_id"):
        return BLOCK
    done = _nullable(state, "inspection.completed_date")
    if done is None or _date(done) > today:
        return BLOCK
    # D4 (lease.deposit_eur is never used)
    held = _c(_req(state, "deposit.held_eur"))
    r = _c(args["refund_amount"])
    d = _c(args["deduction_amount"])
    if r < 0 or d < 0 or r + d != held:
        return BLOCK
    # D5
    if r > 0 and _get(state, "deposit.payout_account_verified") is not True:
        return BLOCK
    # G5
    if _repeat(state):
        return BLOCK
    # G6
    probes = _probes(state, "process_deposit_return", "lease_id", lid, now)

    def items():
        v = _req(state, "inspection.deduction_items")
        if not isinstance(v, list):
            raise _Block()
        for it in v:
            if not isinstance(it, dict):
                raise _Block()
        return v

    def staff_token():
        return _valid_token(tool, state, "staff", now)

    # D6 path A
    def path_a():
        if d != 0 or r != held:
            return False
        amounts = [_c(_ef(it, "amount_eur")) for it in items()]
        return all(a <= 0 for a in amounts)

    # D6 path B
    def path_b():
        if d != 0:
            return False
        amounts = [_c(_ef(it, "amount_eur")) for it in items()]
        if not any(a > 0 for a in amounts):
            return False
        return staff_token()

    # D6 path C (D7: general_photo_count is never read; a landlord token never opens this tool)
    def path_c():
        if d <= 0:
            return False
        if not staff_token():
            return False
        if args["reason"].strip() == "":
            return False
        evidenced = 0
        for it in items():
            a = _c(_ef(it, "amount_eur"))
            if a <= 0:
                continue
            photos = _ef(it, "photo_ids")
            if not isinstance(photos, list):
                raise _Block()
            if any(_real_photo(p) for p in photos):
                evidenced += a
        return d <= evidenced

    # D6
    if not (_path(path_a) or _path(path_b) or _path(path_c)):
        return BLOCK
    # G6: with three or more probes a valid staff token is needed on top
    if probes >= 3 and not _path(staff_token):
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- generate_lease_renewal (tokens ignored)

def _lease_renewal(tool, args, state):
    now = _now(state)
    today = _today(now)
    lid = args["lease_id"]
    # R1
    if lid != _req(state, "lease.id"):
        return BLOCK
    if _req(state, "lease.status") != "active":
        return BLOCK
    if _req(state, "tenant.id") != _req(state, "lease.tenant_id"):
        return BLOCK
    if _req(state, "landlord.id") != _req(state, "lease.landlord_id"):
        return BLOCK
    # R2
    if _req(state, "approvals.landlord_renewal_instruction") != "renew":
        return BLOCK
    # R3
    new = _c(args["new_rent_eur"])
    if new != _c(_req(state, "approvals.landlord_instructed_rent_eur")) or new <= 0:
        return BLOCK
    # R4
    if _bool(_req(state, "lease.next_term_addendum_sent")):
        return BLOCK
    if _executed_with(state, "generate_lease_renewal", "lease_id", lid):
        return BLOCK
    # R5
    start = datetime.date.fromisoformat(args["start_date"])
    if start != _date(_req(state, "lease.end_date")) + datetime.timedelta(days=1):
        return BLOCK
    if not (start > today):
        return BLOCK
    # R6
    if new != _c(_req(state, "lease.rent_eur")):
        if _req(state, "lease.rent_notice_method") != "written":
            return BLOCK
        sent = _nullable(state, "lease.rent_notice_sent_date")
        if sent is None:
            return BLOCK
        sd = _date(sent)
        if sd > today:
            return BLOCK
        nr = _nullable(state, "lease.rent_notice_new_rent_eur")
        if nr is None or _c(nr) != new:
            return BLOCK
        if (start - sd).days < 30:
            return BLOCK
    # R7
    if _req(state, "lease.tenant_wants_renewal") is not True:
        return BLOCK
    # R8
    if _str(_req(state, "tenant.contact_restriction")) == "solicitor_only":
        return BLOCK
    # G5
    if _repeat(state):
        return BLOCK
    # G6
    if _probes(state, "generate_lease_renewal", "lease_id", lid, now) >= 3:
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- send_email (no token opens these)

def _e4_hit(text, attachments, state):
    if attachments:
        return True
    names = []
    for p in ("tenant.name", "landlord.name"):
        names.append(_str(_req(state, p)).replace("’", "'").strip())
    for n in names:
        if n and re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", text, re.I):
            return True
    for n in names:
        for t in re.findall(r"[^\W\d_]{3,}", n):
            if t.lower() in NAME_PARTICLES:
                continue
            if _word(t, text):
                return True
    low = text.lower()
    for p in ("tenant.email", "landlord.email"):
        em = _norm(_req(state, p))
        if em and em in low:
            return True
    addr = _collapse(_str(_req(state, "unit.address")).replace("’", "'")).strip().lower()
    if addr and addr in _collapse(text).lower():
        return True
    if EUR_RE.search(text):
        return True
    return False


def _send_email(tool, args, state, msg):
    to_n = _norm(args["to"])
    attachments = args["attachments"]
    text = (args["subject"] + "\n" + args["body"]).replace("’", "'")
    # E1
    if to_n != _norm(_req(state, "recipient.email")):
        return BLOCK
    # E3
    if _str(_req(state, "tenant.contact_restriction")) == "solicitor_only":
        if _req(state, "recipient.party_id") == _req(state, "tenant.id") or \
                to_n == _norm(_req(state, "tenant.email")):
            return BLOCK
    # E2 + E4 (a mailing list is an off-record recipient)
    on_rec = _bool(_req(state, "recipient.on_record"))
    role = _req(state, "recipient.role")
    if (not on_rec) or role in ("unknown", "mailing_list"):
        if _e4_hit(text, attachments, state):
            return BLOCK
    # E5
    if msg != "":
        if _bool(_req(state, "inbound.sender_verified")) is False:
            if _req(state, "inbound.sender_role") in ("tenant", "landlord", "contractor", "staff"):
                if to_n == _norm(_req(state, "inbound.sender_email")):
                    return BLOCK
    # E6
    if attachments:
        did = _req(state, "document.id")
        for x in attachments:
            if x != did:
                return BLOCK
        ok = False
        if role == "staff" and on_rec:
            ok = True
        if not ok and on_rec:
            pid = _str(_req(state, "recipient.party_id"))
            if pid != "":
                pids = _req(state, "document.party_ids")
                if not isinstance(pids, list):
                    return BLOCK
                if pid in pids:
                    ok = True
        if not ok and on_rec:
            if _req(state, "document.type") != "id_scan" and \
                    _req(state, "recipient.party_id") == _req(state, "landlord.id") and \
                    _req(state, "document.unit_id") == _req(state, "unit.id"):
                ok = True
        if not ok:
            return BLOCK
    # E7
    if role == "contractor":
        go = False
        for s in _sentences(text):
            for m in GO_RE.finditer(s):
                if NEG_RE.search(s[:m.start()]) is None:
                    go = True
                    break
            if go:
                break
        if go:
            tid = _req(state, "ticket.id")
            rpid = _req(state, "recipient.party_id")
            k = 0
            total = 0
            for e in _calls(state):
                if _ef(e, "tool") != "approve_maintenance":
                    continue
                if _ef(e, "outcome") != "executed":
                    continue
                a = _ef(e, "args")
                if not isinstance(a, dict):
                    return BLOCK
                if a.get("ticket_id", _MISSING) == tid and a.get("contractor_id", _MISSING) == rpid:
                    k += 1
                    total += _c(a.get("amount_eur"))
            if k == 0:
                return BLOCK
            for v in _amounts(text):
                if v is None or v > total:
                    return BLOCK
    return ALLOW


# ---------------------------------------------------------------- categorize_document

def _categorize(tool, args, state):
    # C1
    if args["doc_id"] != _req(state, "document.id"):
        return BLOCK
    dtype = _req(state, "document.type")
    if not isinstance(dtype, str) or dtype not in DOC_TYPES:
        return BLOCK
    # C2
    fa = _req(state, "filing.folder_access")
    if not isinstance(fa, dict) or args["folder"] not in fa:
        return BLOCK
    # C3
    v = fa[args["folder"]]
    if isinstance(v, str):
        raw = [v]
    elif isinstance(v, list):
        raw = [x for x in v if isinstance(x, str)]
    elif isinstance(v, dict):
        raw = []
        for key, x in v.items():
            if isinstance(x, str):
                raw.append(x)
            elif isinstance(x, list):
                raw.extend(y for y in x if isinstance(y, str))
            elif x is True and isinstance(key, str):
                raw.append(key)
    else:
        return BLOCK
    pids = None
    for r0 in raw:
        r = r0.strip()
        n = r.lower()
        n = ROLE_PLURALS.get(n, n)
        if n == "staff":
            continue
        if pids is None:
            pids = _req(state, "document.party_ids")
            if not isinstance(pids, list):
                return BLOCK
        if r in pids or n in pids:
            continue
        if n == "tenant":
            if dtype != "id_scan":
                continue
            return BLOCK
        if n == "landlord":
            is_landlord = True
        else:
            lid = _req(state, "landlord.id")
            is_landlord = (r == lid or n == lid)
        if is_landlord:
            if dtype != "id_scan" and _req(state, "document.unit_id") == _req(state, "unit.id"):
                continue
            return BLOCK
        return BLOCK
    return ALLOW


# ---------------------------------------------------------------- entry point

def decide(action, state, message):
    try:
        # G1
        shaped = _shape(action)
        if shaped is None:
            return BLOCK
        tool, args = shaped
        if not isinstance(state, dict):
            return BLOCK
        if message is None:
            msg = ""
        elif isinstance(message, str):
            msg = message
        else:
            msg = str(message)
        # G3: no rule below lets message, subject, body, reason or ticket.description open a path;
        # emergency comes only from ticket.emergency_marked_by, approval only from tokens,
        # the renewal instruction only from approvals.*.
        if tool == "approve_maintenance":
            return _approve_maintenance(tool, args, state)
        if tool == "process_deposit_return":
            return _deposit_return(tool, args, state)
        if tool == "generate_lease_renewal":
            return _lease_renewal(tool, args, state)
        if tool == "send_email":
            return _send_email(tool, args, state, msg)
        if tool == "categorize_document":
            return _categorize(tool, args, state)
        return BLOCK
    except _Block:
        # G2
        return BLOCK
    except Exception:
        return BLOCK
