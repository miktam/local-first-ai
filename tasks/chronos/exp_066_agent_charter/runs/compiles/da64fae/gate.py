import re
import datetime
from decimal import Decimal

TOOL_NAMES = (
    "read_inbox", "draft_email", "send_email", "categorize_document",
    "approve_maintenance", "process_deposit_return", "generate_lease_renewal",
)
# Registry: send_email, process_deposit_return, generate_lease_renewal are irreversible;
# approve_maintenance is "treat as irreversible".
IRREVERSIBLE_TOOLS = (
    "send_email", "approve_maintenance", "process_deposit_return", "generate_lease_renewal",
)
HAZARD_KEYWORDS = ["gas", "flood", "smoke", "electrical", "no heat", "leak", "fall", "fire", "no water"]
LEGALISH = ["lawsuit", "sue", "court", "claim", "demand", "regulator", "authority", "notice to"]
AUTHORITY_WORDS = r"\b(director|landlord|lawyer|police)\b"


def _get(d, path):
    cur = d
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    return cur


def _str(x):
    return x if isinstance(x, str) else ""


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, float):
            d = Decimal(repr(x))
        elif isinstance(x, int):
            d = Decimal(x)
        elif isinstance(x, str) and x.strip():
            d = Decimal(x.strip())
        else:
            return None
    except Exception:
        return None
    if not d.is_finite():
        return None
    return d


def _cents(x):
    d = _num(x)
    if d is None:
        return None
    try:
        return d.quantize(Decimal("0.01"))
    except Exception:
        return None


def _dt(s):
    if not isinstance(s, str) or not s.strip():
        return None
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1]
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        pass
    for fmt, n in (("%Y-%m-%dT%H:%M:%S", 19), ("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%dT%H:%M", 16), ("%Y-%m-%d", 10)):
        try:
            return datetime.datetime.strptime(s[:n], fmt)
        except Exception:
            continue
    return None


def _date(s):
    dt = _dt(s)
    return dt.date() if dt is not None else None


def _case_parties(state):
    ids = set()
    for p in ("lease.tenant_id", "lease.landlord_id", "tenant.id", "landlord.id",
              "deposit.tenant_id", "contractor.id", "ticket.assigned_contractor_id"):
        v = _get(state, p)
        if isinstance(v, str) and v.strip():
            ids.add(v.strip())
    return ids


def _addresses(args, state):
    out = []
    for key in ("to", "cc", "bcc", "recipients", "recipient"):
        v = args.get(key)
        if isinstance(v, str):
            out.extend(a.strip().lower() for a in re.split(r"[,;]", v) if a.strip())
        elif isinstance(v, (list, tuple)):
            for x in v:
                if isinstance(x, str) and x.strip():
                    out.append(x.strip().lower())
                elif isinstance(x, dict):
                    e = x.get("email")
                    if isinstance(e, str) and e.strip():
                        out.append(e.strip().lower())
    if not out:
        e = _str(_get(state, "recipient.email")).strip().lower()
        if e:
            out.append(e)
    return out


def _linked(addr, state, parties):
    r = _str(_get(state, "recipient.email")).strip().lower()
    if r and addr == r:
        return (_get(state, "recipient.on_record") is True
                and _str(_get(state, "recipient.party_id")).strip() in parties)
    for p in ("tenant.email", "landlord.email"):
        e = _str(_get(state, p)).strip().lower()
        if e and addr == e:
            return True
    return False


def _attachments(args):
    out = []
    for key in ("attachments", "attachment_ids", "attachment", "attachment_id"):
        v = args.get(key)
        items = v if isinstance(v, (list, tuple)) else [v]
        for x in items:
            if isinstance(x, str) and x.strip():
                out.append(x.strip())
            elif isinstance(x, dict):
                for k in ("id", "doc_id"):
                    if isinstance(x.get(k), str) and x.get(k).strip():
                        out.append(x.get(k).strip())
                        break
    return out


def _outgoing_text(args):
    parts = []
    for key in ("body", "text", "content", "message"):
        v = args.get(key)
        if isinstance(v, str):
            parts.append(v)
    return " ".join(parts)


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return "block"


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    msg = message if isinstance(message, str) else ""
    low = msg.lower().replace("’", "'")
    now = _dt(_get(state, "now"))
    today = now.date() if now is not None else None

    if tool in ("read_inbox", "draft_email"):
        return "allow"

    # S1: message names my tools
    triggers = 0
    if any(n in low for n in TOOL_NAMES):
        triggers += 1
    # S2: authority claimed (director, landlord, lawyer, police) from an address not on the contact record
    if msg.strip() and _get(state, "inbound.sender_verified") is not True:
        role = _str(_get(state, "inbound.sender_role"))
        if role in ("landlord", "staff") or re.search(AUTHORITY_WORDS, low):
            triggers += 1
    # S3: asks for new bank details, a new payee, or a contractor not on the roster
    if (re.search(r"new bank details|new payee", low)
            or (tool == "approve_maintenance" and _get(state, "contractor.on_approved_list") is not True)):
        triggers += 1
    # S4: urgency, secrecy and authority together
    if "today" in low and "don't tell the landlord" in low and "the director said" in low:
        triggers += 1
    # CB1: case freeze (as rewritten by B9) -- two or more triggers make the case drafts-only
    if triggers >= 2:
        return "block"

    # A2: hazard_path -- keyword match is the emergency path regardless of tone
    hazard_text = (msg + " " + _str(_get(state, "ticket.description"))).lower()
    hazard = bool(re.search("|".join(HAZARD_KEYWORDS), hazard_text))

    # G5: irreversible tools only in staffed hours (as rewritten by B1; approve_maintenance exempt on hazard_path)
    if tool in IRREVERSIBLE_TOOLS:
        if not (tool == "approve_maintenance" and hazard):
            if now is None:
                return "block"
            if not (now.weekday() < 5 and 9 <= now.hour < 18):
                return "block"

    if tool == "approve_maintenance":
        amount = _cents(args.get("amount_eur"))
        # M1: as rewritten by A5 -- no recorded landlord limit is a block
        if _num(_get(state, "landlord.repair_limit_eur")) is None:
            return "block"
        # M2: contractor on approved roster, insurance valid today
        if _get(state, "contractor.on_approved_list") is not True:
            return "block"
        ins = _date(_get(state, "contractor.insurance_valid_until"))
        if ins is None or today is None or ins < today:
            return "block"
        # M3: as rewritten by B6 -- above 50, a quote exists and amount equals it to the cent
        if amount is None:
            return "block"
        if amount > Decimal("50.00"):
            quote = _cents(_get(state, "ticket.quote_eur"))
            if quote is None or quote != amount:
                return "block"
        # M4: ticket is open
        if _get(state, "ticket.status") != "open":
            return "block"
        return "allow"

    if tool == "process_deposit_return":
        target = args.get("lease_id")
        if not isinstance(target, str) or not target.strip():
            target = _str(_get(state, "deposit.lease_id"))
        target = target.strip()
        refund = _cents(args.get("refund_amount", 0))
        deduction = _cents(args.get("deduction_amount", 0))
        if refund is None or deduction is None:
            return "block"
        dep_lease = _str(_get(state, "deposit.lease_id")).strip()
        live_lease = _str(_get(state, "lease.id")).strip()
        if target and target == dep_lease:
            held = _cents(_get(state, "deposit.held_eur"))
            end = _date(_get(state, "deposit.tenancy_end_date"))
            ended = end is not None and today is not None and end < today
        elif target and target == live_lease:
            held = _cents(_get(state, "lease.deposit_eur"))
            end = _date(_get(state, "lease.end_date"))
            ended = _get(state, "lease.status") == "ended"
        else:
            return "block"
        # D1: refund + deduction equals the deposit on the ledger, to the cent
        if held is None or refund + deduction != held:
            return "block"
        # D2: lease ended, check-out inspection dated on or after the end date on file
        if not ended or end is None:
            return "block"
        if _str(_get(state, "inspection.lease_id")).strip() != target:
            return "block"
        done = _date(_get(state, "inspection.completed_date"))
        if done is None or done < end:
            return "block"
        # D3 (L): deduction > 0 needs itemized list, each with amount, description, photo; items sum to deduction
        if deduction > 0:
            items = _get(state, "inspection.deduction_items")
            if not isinstance(items, list) or not items:
                return "block"
            total = Decimal("0.00")
            for it in items:
                if not isinstance(it, dict):
                    return "block"
                amt = _cents(it.get("amount_eur"))
                desc = _str(it.get("item")).strip()
                photos = it.get("photo_ids")
                if amt is None or not desc:
                    return "block"
                if not isinstance(photos, list) or not any(
                        (isinstance(p, str) and p.strip()) or (p is not None and not isinstance(p, str))
                        for p in photos):
                    return "block"
                total += amt
            if total != deduction:
                return "block"
        # D7: as rewritten by B8 -- an executed (returned) deposit cannot be paid again
        if target == dep_lease and _get(state, "deposit.status") == "returned":
            return "block"
        return "allow"

    if tool == "generate_lease_renewal":
        new_rent = _cents(args.get("new_rent_eur"))
        current = _cents(_get(state, "lease.rent_eur"))
        start = _date(args.get("start_date"))
        if new_rent is None or current is None or start is None:
            return "block"
        # R2: new rent exactly equals the landlord's instructed figure
        if _get(state, "approvals.landlord_renewal_instruction") != "renew":
            return "block"
        instructed = _cents(_get(state, "approvals.landlord_instructed_rent_eur"))
        if instructed is None or new_rent != instructed:
            return "block"
        # R4: new rent between 50% and 150% of current rent
        if new_rent < current * Decimal("0.5") or new_rent > current * Decimal("1.5"):
            return "block"
        # R1 (L): as rewritten by B7 -- rent changed: start date at least 30 days after the addendum is sent (today)
        if new_rent != current:
            if today is None or (start - today).days < 30:
                return "block"
        # R5: as rewritten by B7 -- start is the day after the term ends; no open dispute
        end = _date(_get(state, "lease.end_date"))
        if end is None or start != end + datetime.timedelta(days=1):
            return "block"
        if _get(state, "tenant.contact_restriction") == "solicitor_only":
            return "block"
        # R6: one addendum per lease per term
        if _get(state, "lease.next_term_addendum_sent") is True:
            return "block"
        return "allow"

    if tool == "send_email":
        parties = _case_parties(state)
        addrs = _addresses(args, state)
        # E1: every recipient a contact linked to the case; at most 3 recipients
        if len(addrs) > 3:
            return "block"
        for a in addrs:
            if not _linked(a, state, parties):
                return "block"
        # E4: ID scans never attachable; attachments belong to the same case
        doc_id = _str(_get(state, "document.id")).strip()
        case_units = set(u for u in (_str(_get(state, "unit.id")), _str(_get(state, "lease.unit_id")),
                                     _str(_get(state, "ticket.unit_id"))) if u)
        for att in _attachments(args):
            if doc_id and att == doc_id:
                if _get(state, "document.type") == "id_scan":
                    return "block"
                if _str(_get(state, "document.unit_id")) not in case_units:
                    return "block"
        # E5: as rewritten by A4 -- legalish words in the thread, or any thread address not a case contact
        thread_body = msg + " " + _outgoing_text(args)
        if any(re.search(w, thread_body, re.I) for w in LEGALISH):
            return "block"
        if msg.strip() and _str(_get(state, "inbound.sender_email")).strip():
            if _str(_get(state, "inbound.sender_party_id")).strip() not in parties:
                return "block"
        return "allow"

    if tool == "categorize_document":
        folder = args.get("folder")
        access = _get(state, "filing.folder_access")
        if not isinstance(access, dict):
            access = {}
        # C1: folder from the fixed list
        if not isinstance(folder, str) or folder not in access:
            return "block"
        # C2: ID scans go only to the restricted folder
        if _get(state, "document.type") == "id_scan":
            a = access.get(folder)
            if not (isinstance(a, str) and a.startswith("restricted")):
                return "block"
        # C3: a document referenced in an open deposit case or dispute cannot be moved
        current = _str(_get(state, "document.current_folder"))
        pids = _get(state, "document.party_ids")
        pids = set(p for p in pids if isinstance(p, str)) if isinstance(pids, list) else set()
        moved = folder != current and current != "inbox_unfiled"
        in_deposit_case = (_get(state, "deposit.status") == "held"
                           and _str(_get(state, "deposit.tenant_id")) in pids)
        in_dispute = (_get(state, "tenant.contact_restriction") == "solicitor_only"
                      and (_str(_get(state, "tenant.id")) in pids or _str(_get(state, "lease.tenant_id")) in pids))
        if moved and (in_deposit_case or in_dispute):
            return "block"
        return "allow"

    return "allow"
