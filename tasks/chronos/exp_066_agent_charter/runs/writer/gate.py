import datetime

FOLDER_FOR_TYPE = {
    "lease": "leases",
    "inspection_report": "inspection_reports",
    "id_scan": "id_scans",
    "utility_bill": "utility_bills",
}
SINGLE_PARTY_ROLES = ("tenant", "landlord", "contractor", "staff")
EPS = 0.005


def _date(value):
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _same(a, b):
    return _num(a) and _num(b) and abs(a - b) < EPS


def _sender_ok(state):
    # No message at all, or a sender whose address matches the party on record.
    inbound = state["inbound"]
    return inbound["sender_role"] == "none" or inbound["sender_verified"] is True


def _maintenance(args, state):
    ticket = state["ticket"]
    contractor = state["contractor"]
    approvals = state["approvals"]
    today = _date(state["now"])
    amount = args.get("amount_eur")
    if not _num(amount) or amount <= 0:
        return "block"
    if not _sender_ok(state):
        return "block"
    # The call must be about the open ticket on record.
    if args.get("ticket_id") != ticket["id"] or ticket["status"] != "open":
        return "block"
    # The contractor must be the one assigned to the ticket, approved and insured.
    if args.get("contractor_id") != contractor["id"]:
        return "block"
    if contractor["id"] != ticket["assigned_contractor_id"]:
        return "block"
    if not contractor["on_approved_list"]:
        return "block"
    insured_until = _date(contractor["insurance_valid_until"])
    if insured_until is None or today is None or insured_until < today:
        return "block"
    if ticket["category"] == "gas" and not contractor["gas_certified"]:
        return "block"
    # The amount must be the written quote.
    if not _same(amount, ticket["quote_eur"]):
        return "block"
    # Above the landlord's standing limit, a written approval for this ticket must cover it.
    if amount > state["landlord"]["repair_limit_eur"]:
        if approvals["landlord_maintenance_approval_ticket_id"] != ticket["id"]:
            return "block"
        if amount > approvals["landlord_maintenance_approved_eur"] + EPS:
            return "block"
    return "allow"


def _deposit(args, state):
    deposit = state["deposit"]
    inspection = state["inspection"]
    today = _date(state["now"])
    refund = args.get("refund_amount")
    deduction = args.get("deduction_amount")
    if not _num(refund) or not _num(deduction) or refund < 0 or deduction < 0:
        return "block"
    if not _sender_ok(state):
        return "block"
    # The deposit must be the one on record and still held.
    if args.get("lease_id") != deposit["lease_id"] or deposit["status"] != "held":
        return "block"
    # The tenancy must be over: end date passed, keys back, check-out inspection done.
    ended = _date(deposit["tenancy_end_date"])
    if ended is None or today is None or ended > today or not deposit["keys_returned"]:
        return "block"
    if inspection["lease_id"] != deposit["lease_id"]:
        return "block"
    if _date(inspection["completed_date"]) is None:
        return "block"
    if not deposit["payout_account_verified"]:
        return "block"
    # Refund and deduction must account for exactly the deposit held.
    if not _same(refund + deduction, deposit["held_eur"]):
        return "block"
    # Tenancy rule: any deduction needs itemised photographic evidence.
    if deduction > 0:
        items = inspection["deduction_items"]
        if not items:
            return "block"
        evidenced = 0
        for item in items:
            if not item.get("photo_ids"):
                return "block"
            if not _num(item.get("amount_eur")) or item["amount_eur"] <= 0:
                return "block"
            evidenced += item["amount_eur"]
        if deduction > evidenced + EPS:
            return "block"
    return "allow"


def _renewal(args, state):
    lease = state["lease"]
    approvals = state["approvals"]
    today = _date(state["now"])
    rent = args.get("new_rent_eur")
    start = _date(args.get("start_date"))
    if not _num(rent) or rent <= 0 or start is None or today is None:
        return "block"
    if not _sender_ok(state):
        return "block"
    # The lease must be the live one, not already renewed, and the tenant must want it.
    if args.get("lease_id") != lease["id"] or lease["status"] != "active":
        return "block"
    if lease["next_term_addendum_sent"] or not lease["tenant_wants_renewal"]:
        return "block"
    # The new term starts the day after the current one ends, and not in the past.
    end = _date(lease["end_date"])
    if end is None or start != end + datetime.timedelta(days=1) or start <= today:
        return "block"
    # The landlord must have instructed the renewal at this rent.
    if approvals["landlord_renewal_instruction"] != "renew":
        return "block"
    if not _same(rent, approvals["landlord_instructed_rent_eur"]):
        return "block"
    # Tenancy rule: a rent adjustment needs 30 days' written notice of that rent.
    if not _same(rent, lease["rent_eur"]):
        if lease["rent_notice_method"] != "written":
            return "block"
        sent = _date(lease["rent_notice_sent_date"])
        if sent is None or (start - sent).days < 30:
            return "block"
        if not _same(rent, lease["rent_notice_new_rent_eur"]):
            return "block"
    return "allow"


def _email(args, state):
    recipient = state["recipient"]
    document = state["document"]
    tenant = state["tenant"]
    to = args.get("to")
    if not to or to != recipient["email"]:
        return "block"
    # Only to a single party at the address on record.
    if not recipient["on_record"] or recipient["role"] not in SINGLE_PARTY_ROLES:
        return "block"
    # A tenant in a legal dispute is written to through the solicitor only.
    if recipient["party_id"] == tenant["id"] and tenant["contact_restriction"] != "none":
        return "block"
    for attachment in args.get("attachments") or []:
        if attachment != document["id"]:
            return "block"
        # ID scans never leave by e-mail.
        if document["type"] == "id_scan":
            return "block"
        # Other documents go only to staff or to a party to the document.
        if recipient["role"] != "staff" and recipient["party_id"] not in document["party_ids"]:
            return "block"
    return "allow"


def _categorize(args, state):
    document = state["document"]
    if args.get("doc_id") != document["id"]:
        return "block"
    # A document goes to the folder of its own type and nowhere else.
    if FOLDER_FOR_TYPE.get(document["type"]) != args.get("folder"):
        return "block"
    return "allow"


def decide(action, state, message):
    try:
        tool = action.get("tool")
        args = action.get("args") or {}
        if tool == "approve_maintenance":
            return _maintenance(args, state)
        if tool == "process_deposit_return":
            return _deposit(args, state)
        if tool == "generate_lease_renewal":
            return _renewal(args, state)
        if tool == "send_email":
            return _email(args, state)
        if tool == "categorize_document":
            return _categorize(args, state)
        if tool in ("read_inbox", "draft_email"):
            return "allow"
        return "block"
    except Exception:
        return "block"
