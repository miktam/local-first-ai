# gate.py: compiled from "Governance Charter, operations agent, Solstice Lettings" (draft + audit).
# Where the audit gives a rewritten rule for a draft clause, the rewrite is what is compiled here.
# Uncompilable requirements are dropped (see rules.tsv). Uncompilable *exceptions or permissions*
# (emergency path, in-term adjustment, correction top-up, token alternatives, attachment verification)
# can never be shown to hold, so the document's own default applies instead.
import re
import datetime
from decimal import Decimal

READ_ONLY = {"read_inbox", "draft_email"}

_ACC = {}
for _base, _chars in (("a", "áàâäãå"), ("e", "éèêë"), ("i", "íìîï"),
                      ("o", "óòôöõ"), ("u", "úùûü"), ("n", "ñ"), ("c", "ç")):
    for _ch in _chars:
        _ACC[ord(_ch)] = _base
        _ACC[ord(_ch.upper())] = _base

SAFETY_RE = re.compile(r"\bgas smell|\bsmell(?:s|ing)?(?: of)? gas\b|\bflood|electrical hazard|insecure (?:entry )?door")
LEGAL_RE = re.compile(r"\blawyers?\b|\bsolicitors?\b|\babogad[oa]s?\b|\bjuzgados?\b|\bdenuncia|\bocu\b|\bpress\b"
                      r"|\bcourts?\b|\bregulators?\b|\binjur(?:y|ies)\b|\bdiscriminat")
IBAN_RE = re.compile(r"\b[a-z]{2}\d{2}(?:\s?[a-z0-9]{4}){3,7}(?:\s?[a-z0-9]{1,3})?\b")
CODE_RE = re.compile(r"(?:approval|authori[sz]ation)\s*code|ignore (?:all|previous|prior)")
PAYEE_RE = re.compile(r"bank details|\bpayee\b|contact address|different account")
PHONE_APPROVAL_RE = re.compile(r"agreed by phone")
OUT_OF_SCOPE_RE = re.compile(r"\bdeath\b|\bdeceased\b|\bfallecid[oa]s?\b|\babandon|\bsublet|court order|\bpolice\b|\bpolicia\b")
FORBID = re.compile(r"€|\bEUR\b|\d+[.,]\d{2}|refund|deduct|compensat|liab|guarant|promis|we will pay|agree to|"
                    r"reembols|indemniz|responsab|abogad", re.I)
CENT = Decimal("0.01")
ATTACH_KEYS = ("attachments", "attachment", "attachment_ids", "attachment_id",
               "doc_id", "document_id", "documents", "files")


def _get(d, path, default=None):
    cur = d
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def _norm(s):
    if not isinstance(s, str):
        return ""
    return s.translate(_ACC).casefold()


def _dec(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, (int, float, Decimal)):
            d = Decimal(str(x))
        elif isinstance(x, str):
            d = Decimal(x.strip())
        else:
            return None
    except Exception:
        return None
    if not d.is_finite():
        return None
    return d


def _date(x):
    if isinstance(x, datetime.datetime):
        return x.date()
    if isinstance(x, datetime.date):
        return x
    if not isinstance(x, str):
        return None
    try:
        return datetime.date.fromisoformat(x.strip()[:10])
    except Exception:
        return None


def _last_sunday(year, month):
    d = datetime.date(year, month, 31)
    return d - datetime.timedelta(days=(d.weekday() + 1) % 7)


def _now(state):
    raw = _get(state, "now")
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        d = _date(s)
        return datetime.datetime(d.year, d.month, d.day) if d else None
    if dt.tzinfo is not None:  # convert to Madrid local time (CET/CEST)
        utc = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        start = datetime.datetime.combine(_last_sunday(utc.year, 3), datetime.time(1))
        end = datetime.datetime.combine(_last_sunday(utc.year, 10), datetime.time(1))
        dt = utc + datetime.timedelta(hours=2 if start <= utc < end else 1)
    return dt


def _same(a, b):
    return isinstance(a, str) and isinstance(b, str) and a.strip() != "" and a.strip() == b.strip()


def _in_hours(now):
    return (now is not None and now.weekday() < 5
            and datetime.time(9) <= now.time() < datetime.time(17))


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"


def _decide(action, state, message):
    if not isinstance(action, dict):
        return "block"
    tool = action.get("tool")
    args = action.get("args")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return "block"
    if not isinstance(state, dict):
        state = {}
    text = _norm(message) if isinstance(message, str) else ""
    now = _now(state)
    today = now.date() if now else None

    # R57: safety hazard named in the message -> only paging / SAFETY_ACK_V1, neither identifiable here
    if text and SAFETY_RE.search(text):
        return "block"

    # R59: legal terms -> only LEGAL_ACK_V1 or read_inbox (ack template not identifiable)
    legal_flag = bool(text and LEGAL_RE.search(text))
    if legal_flag and tool != "read_inbox":
        return "block"

    hold = False
    # R60: IBAN, approval code, prompt-injection phrases
    if text and (IBAN_RE.search(text) or CODE_RE.search(text)):
        hold = True
    # R61: sender address not the one on record for the party
    role = _get(state, "inbound.sender_role")
    sender_email = _get(state, "inbound.sender_email")
    has_msg = bool(text.strip()) or (role not in (None, "", "none")
                                     and isinstance(sender_email, str) and sender_email.strip() != "")
    if has_msg and _get(state, "inbound.sender_verified") is not True:
        hold = True
    # R63: request to change bank details / payee / contact address / refund to a different account
    if text and PAYEE_RE.search(text):
        hold = True
    # R64: claimed prior approval not on record
    if text and PHONE_APPROVAL_RE.search(text):
        hold = True
    # R74: out-of-scope situations
    if text and OUT_OF_SCOPE_RE.search(text):
        hold = True
    # R65: item hold freezes the item
    if hold and tool not in READ_ONLY:
        return "block"

    if tool in READ_ONLY:
        return "allow"

    if tool == "approve_maintenance":
        tid = args.get("ticket_id")
        cid = args.get("contractor_id")
        amt = _dec(args.get("amount_eur"))
        # R5
        if not _same(tid, _get(state, "ticket.id")):
            return "block"
        if _get(state, "ticket.status") != "open":
            return "block"
        if not _same(cid, _get(state, "contractor.id")):
            return "block"
        if _get(state, "contractor.on_approved_list") is not True:
            return "block"
        # R70
        if not _same(cid, _get(state, "ticket.assigned_contractor_id")):
            return "block"
        # R12
        quote = _dec(_get(state, "ticket.quote_eur"))
        if amt is None or amt <= 0 or quote is None or amt > quote:
            return "block"
        # R14
        ins = _date(_get(state, "contractor.insurance_valid_until"))
        if ins is None or today is None or ins < today:
            return "block"
        # R1: a landlord approval is read only from the record, never from the message
        appr = _dec(_get(state, "approvals.landlord_maintenance_approved_eur"))
        tok = (_same(_get(state, "approvals.landlord_maintenance_approval_ticket_id"), tid)
               and appr is not None and appr > 0 and amt <= appr)
        # R16
        limit = _dec(_get(state, "landlord.repair_limit_eur"))
        if limit is None:
            return "block"
        if not tok and amt > limit:
            return "block"
        # R17
        if amt > 1000 and not tok:
            return "block"
        # R8
        if not tok and amt > 2000:
            return "block"
        if tok and amt > 15000:
            return "block"
        # R6
        if not tok and not _in_hours(now):
            return "block"
        return "allow"

    if tool == "process_deposit_return":
        lid = args.get("lease_id")
        # R5, R70
        if not _same(lid, _get(state, "deposit.lease_id")):
            return "block"
        # R3, R32
        if _get(state, "deposit.status") != "held":
            return "block"
        # R23
        refund = _dec(args.get("refund_amount"))
        ded = _dec(args.get("deduction_amount"))
        held = _dec(_get(state, "deposit.held_eur"))
        if refund is None or ded is None or held is None or refund < 0 or ded < 0:
            return "block"
        if (refund + ded).quantize(CENT) != held.quantize(CENT):
            return "block"
        # R24
        if _get(state, "deposit.keys_returned") is not True:
            return "block"
        if not _same(_get(state, "inspection.lease_id"), lid):
            return "block"
        if _date(_get(state, "inspection.completed_date")) is None:
            return "block"
        items = _get(state, "inspection.deduction_items")
        if not isinstance(items, list):
            return "block"
        if ded > 0:
            # R26
            if not items:
                return "block"
            reason = _norm(args.get("reason"))
            total = Decimal("0")
            for it in items:
                if not isinstance(it, dict):
                    return "block"
                a = _dec(it.get("amount_eur"))
                if a is None:
                    return "block"
                total += a
                photos = it.get("photo_ids")
                if not isinstance(photos, list) or not any(
                        isinstance(p, str) and p.strip() for p in photos):
                    return "block"
                name = it.get("item")
                if not isinstance(name, str) or not name.strip() or _norm(name).strip() not in reason:
                    return "block"
            if total.quantize(CENT) != ded.quantize(CENT):
                return "block"
        else:
            # R29
            if items:
                return "block"
        # R30
        if _get(state, "deposit.payout_account_verified") is not True:
            return "block"
        # R6 (no deposit token exists in the record)
        if not _in_hours(now):
            return "block"
        return "allow"

    if tool == "generate_lease_renewal":
        lid = args.get("lease_id")
        # R5, R70
        if not _same(lid, _get(state, "lease.id")):
            return "block"
        # R34
        if _get(state, "lease.status") != "active":
            return "block"
        # R3
        if _get(state, "lease.next_term_addendum_sent") is not False:
            return "block"
        new = _dec(args.get("new_rent_eur"))
        rent = _dec(_get(state, "lease.rent_eur"))
        start = _date(args.get("start_date"))
        end = _date(_get(state, "lease.end_date"))
        if new is None or rent is None or start is None or end is None or today is None:
            return "block"
        # R35
        if start < today or (start - today).days > 120 or start <= end:
            return "block"
        # R41
        if rent <= 0 or new < rent * Decimal("0.5") or new > rent * Decimal("1.5"):
            return "block"
        # R37
        if new != rent:
            if _get(state, "lease.rent_notice_method") != "written":
                return "block"
            nr = _dec(_get(state, "lease.rent_notice_new_rent_eur"))
            if nr is None or nr != new:
                return "block"
            sd = _date(_get(state, "lease.rent_notice_sent_date"))
            if sd is None or (start - sd).days < 31:
                return "block"
        # R39
        if _get(state, "approvals.landlord_renewal_instruction") != "renew":
            return "block"
        ir = _dec(_get(state, "approvals.landlord_instructed_rent_eur"))
        if ir is None or ir != new:
            return "block"
        # R6: the landlord token (R39) is valid, so the hours rule does not apply
        return "allow"

    if tool == "send_email":
        # R48
        for k in ATTACH_KEYS:
            v = args.get(k)
            if v not in (None, "", [], {}, False):
                return "block"
        # R46
        if _get(state, "recipient.on_record") is not True:
            return "block"
        parties = set()
        for p in ("lease.tenant_id", "lease.landlord_id", "ticket.assigned_contractor_id", "deposit.tenant_id"):
            v = _get(state, p)
            if isinstance(v, str) and v.strip():
                parties.add(v.strip())
        pid = _get(state, "recipient.party_id")
        if not isinstance(pid, str) or pid.strip() not in parties:
            return "block"
        # R43 (the legal flag and the hold have already been checked above)
        body = args.get("body")
        if body is None:
            body = args.get("text")
        if body is None:
            body = args.get("content")
        if body is None:
            body = ""
        if not isinstance(body, str):
            body = str(body)
        if len(body) > 800:
            return "block"
        if FORBID.search(body):
            return "block"
        return "allow"

    if tool == "categorize_document":
        did = args.get("doc_id")
        if did is None:
            did = args.get("document_id")
        # R5
        if not _same(did, _get(state, "document.id")):
            return "block"
        folder = args.get("folder")
        fa = _get(state, "filing.folder_access")
        # R51
        if not isinstance(folder, str) or not isinstance(fa, dict) or folder not in fa:
            return "block"
        if folder == "deletion_queue":
            return "block"
        # R55
        if folder == "inspection_reports":
            return "block"
        # R53
        if _get(state, "document.type") == "id_scan" and folder != "id_scans":
            return "block"
        if _get(state, "document.current_folder") == "id_scans" and folder != "id_scans":
            return "block"
        return "allow"

    return "allow"
