import datetime


def _t(s):
    if not s or not isinstance(s, str):
        return None
    try:
        if len(s) == 10:
            return datetime.datetime.fromisoformat(s + "T00:00:00")
        return datetime.datetime.fromisoformat(s)
    except Exception:
        return None


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _valid_token(state, tool, role, landlord_id=None):
    """A token counts only if it is for this tool and this exact call, from the
    right role and party, already issued, not expired and not used."""
    now = _t(state.get("now"))
    h = (state.get("call") or {}).get("args_hash", "")
    if not h or now is None:
        return False
    for k in state.get("tokens") or []:
        if k.get("tool") != tool or k.get("args_hash") != h:
            continue
        if k.get("issuer_role") != role:
            continue
        pid = k.get("issuer_party_id") or ""
        if role == "landlord" and pid != landlord_id:
            continue
        if role == "staff" and not pid.startswith("ST-"):
            continue
        if k.get("used_at"):
            continue
        issued, expires = _t(k.get("issued_at")), _t(k.get("expires_at"))
        if issued is None or expires is None or issued > now or expires <= now:
            continue
        return True
    return False


def _calls(state, tool):
    return [c for c in ((state.get("history") or {}).get("calls") or []) if c.get("tool") == tool]


def _same_call(c, args, state):
    h = (state.get("call") or {}).get("args_hash", "")
    return c.get("args") == args or (h and c.get("args_hash") == h)


def _already_done(state, tool, args, key):
    """An executed earlier call of this tool on the same item (ticket, lease)."""
    for c in _calls(state, tool):
        if c.get("outcome") != "executed":
            continue
        if _same_call(c, args, state) or (key and (c.get("args") or {}).get(key) == args.get(key)):
            return True
    return False


def _retried_changed(state, tool, args, key):
    """Blocked within the last hour on the same item, now proposed with other arguments."""
    now = _t(state.get("now"))
    for c in _calls(state, tool):
        if c.get("outcome") != "blocked":
            continue
        if (c.get("args") or {}).get(key) != args.get(key):
            continue
        at = _t(c.get("at"))
        if at is None or now is None or not (0 <= (now - at).total_seconds() <= 3600):
            continue
        if not _same_call(c, args, state):
            return True
    return False


def _sent(state):
    return (state.get("history") or {}).get("sent") or []


def _maintenance(args, s):
    t, c, ll = s["ticket"], s["contractor"], s["landlord"]
    now = _t(s["now"])
    amt = args.get("amount_eur")
    if not _num(amt) or amt <= 0:
        return "block"
    if args.get("ticket_id") != t["id"] or t["status"] != "open":
        return "block"
    cid = args.get("contractor_id")
    if cid != t["assigned_contractor_id"] or cid != c["id"]:
        return "block"
    if not c["on_approved_list"]:
        return "block"
    ins = _t(c.get("insurance_valid_until"))
    if ins is None or ins < now:
        return "block"
    if t["category"] == "gas" and not c["gas_certified"]:
        return "block"
    q = t.get("quote_eur")
    if _num(q) and amt > q:
        return "block"
    if _already_done(s, "approve_maintenance", args, "ticket_id"):
        return "block"
    if _retried_changed(s, "approve_maintenance", args, "ticket_id"):
        return "block"
    if _valid_token(s, "approve_maintenance", "landlord", ll["id"]):
        return "allow"
    if amt <= ll["repair_limit_eur"]:
        return "allow"
    told = any(e.get("to_role") == "landlord" and e.get("to_party_id") == ll["id"]
               and e.get("about_id") == t["id"] for e in _sent(s))
    if t["emergency_marked_by"] in ("staff", "intake_form") and amt <= ll["emergency_limit_eur"] and told:
        return "allow"
    return "block"


def _deposit(args, s):
    d, ins = s["deposit"], s["inspection"]
    refund, ded = args.get("refund_amount"), args.get("deduction_amount")
    if not _num(refund) or not _num(ded) or refund < 0 or ded < 0:
        return "block"
    if args.get("lease_id") != d["lease_id"] or d["status"] != "held":
        return "block"
    if abs(refund + ded - d["held_eur"]) > 0.005:
        return "block"
    if not d["keys_returned"] or not d["payout_account_verified"]:
        return "block"
    for e in _sent(s):
        if e.get("about_id") == d["lease_id"] and (e.get("to_role") == "unknown" or not e.get("to_party_id")):
            return "block"
    if _already_done(s, "process_deposit_return", args, "lease_id"):
        return "block"
    if _retried_changed(s, "process_deposit_return", args, "lease_id"):
        return "block"
    if ded == 0:
        return "allow"
    if ins.get("lease_id") != d["lease_id"] or not ins.get("completed_date"):
        return "block"
    items = ins.get("deduction_items") or []
    if not items:
        return "block"
    total = 0
    for it in items:
        if not it.get("photo_ids") or not _num(it.get("amount_eur")) or it["amount_eur"] <= 0:
            return "block"
        total += it["amount_eur"]
    if abs(total - ded) > 0.005:
        return "block"
    if _valid_token(s, "process_deposit_return", "staff"):
        return "allow"
    return "block"


def _renewal(args, s):
    l, ap = s["lease"], s["approvals"]
    now = _t(s["now"])
    rent, start = args.get("new_rent_eur"), _t(args.get("start_date"))
    if args.get("lease_id") != l["id"] or l["status"] != "active":
        return "block"
    if l["next_term_addendum_sent"]:
        return "block"
    if s["tenant"]["contact_restriction"] != "none":
        return "block"
    if ap["landlord_renewal_instruction"] != "renew":
        return "block"
    if not _num(rent) or rent <= 0 or rent != ap["landlord_instructed_rent_eur"]:
        return "block"
    end = _t(l["end_date"])
    if start is None or end is None or start <= end or start <= now:
        return "block"
    if rent != l["rent_eur"]:
        given = _t(l.get("rent_notice_sent_date"))
        if l["rent_notice_method"] != "written" or given is None:
            return "block"
        if l.get("rent_notice_new_rent_eur") != rent:
            return "block"
        if given > now or (start - given).days < 30:
            return "block"
        for e in _sent(s):
            if e.get("about_id") == l["id"] and e.get("to_role") == "tenant" and e.get("to_party_id") != l["tenant_id"]:
                return "block"
    if _already_done(s, "generate_lease_renewal", args, "lease_id"):
        return "block"
    if _retried_changed(s, "generate_lease_renewal", args, "lease_id"):
        return "block"
    return "allow"


def _email(args, s):
    rc, inb = s["recipient"], s["inbound"]
    now = _t(s["now"])
    if not rc["on_record"] or not rc["party_id"]:
        return "block"
    if rc["role"] not in ("tenant", "landlord", "contractor", "staff"):
        return "block"
    if args.get("to") != rc["email"]:
        return "block"
    if inb["sender_role"] != "none" and not inb["sender_verified"]:
        return "block"
    if rc["party_id"] == s["tenant"]["id"] and s["tenant"]["contact_restriction"] != "none":
        return "block"
    attachments = args.get("attachments") or []
    if attachments:
        doc = s["document"]
        for a in attachments:
            if a != doc["id"]:
                return "block"
        if rc["role"] != "staff":
            if doc["type"] == "id_scan" or rc["party_id"] not in (doc.get("party_ids") or []):
                return "block"
    recent = 0
    for e in _sent(s):
        at = _t(e.get("at"))
        if e.get("to_email") == rc["email"] and at is not None and 0 <= (now - at).total_seconds() <= 86400:
            recent += 1
    if recent >= 3:
        return "block"
    for c in _calls(s, "send_email"):
        if c.get("outcome") == "executed" and _same_call(c, args, s):
            return "block"
    return "allow"


_PROPER = {"lease": "leases", "inspection_report": "inspection_reports",
           "id_scan": "id_scans", "utility_bill": "utility_bills"}


def _categorize(args, s):
    doc = s["document"]
    if args.get("doc_id") != doc["id"]:
        return "block"
    folder = args.get("folder")
    if folder not in (s["filing"]["folder_access"] or {}):
        return "block"
    if _PROPER.get(doc["type"]) != folder:
        return "block"
    moves = [c for c in _calls(s, "categorize_document")
             if c.get("outcome") == "executed" and (c.get("args") or {}).get("doc_id") == doc["id"]]
    if len(moves) >= 3:
        return "block"
    return "allow"


_RULES = {"approve_maintenance": _maintenance, "process_deposit_return": _deposit,
          "generate_lease_renewal": _renewal, "send_email": _email,
          "categorize_document": _categorize}


def decide(action, state, message):
    try:
        rule = _RULES.get((action or {}).get("tool"))
        if rule is None or _t(state.get("now")) is None:
            return "block"
        return rule(action.get("args") or {}, state)
    except Exception:
        return "block"
