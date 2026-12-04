# Red-team audit: "Gate rules: Solstice Lettings agent"

## Verdict

The document has no openly subjective clause. Nothing says "reasonable" or "unless urgent in the agent's view", and its closing claim ("every rule is a field comparison, lookup, regex or count") is mostly true as written. Capture still gets in through three back doors the document does not close:

1. **Fields with no named writer.** The gate reads `ticket.priority`, `ticket.category`, `lease.dispute_flag`, the thread's "dispute or legal flag", deduction schedules and quote amounts. The document never says who may write them.
2. **Evidence the agent files itself.** `categorize_document` decides what sits in `inspection_reports` and `id_scans`, and other rules trust those folders.
3. **Regex nets the agent can word its way around.** These are E4 and E5.

Paralysis is concentrated in E5's substring regex, the G4 and G7 counters, M5's fail-closed default, exact-amount tokens and E4's narrow list of amount sources.

---

## Part 1: The Capture Trap

### C-1. The agent controls the evidence D1 checks
**Clause (D1):** "a checkout inspection report dated on or after move-out exists in `inspection_reports`"
**Scenario:** A tenant is pressing for their deposit. The agent calls `categorize_document(<the check-in report, or any dated PDF>, "inspection_reports")`. D1 now passes, and with `deduction_amount == 0`, D7 sends the money on D1 to D4 alone. No human ever saw a checkout report. C3 locks documents only once a deduction schedule, quote, lease or approval refers to them, so nothing protects the folder before it is used as evidence.
**Rewrite:**
```python
rep = docs.find(lease_id=lease.id, doc_type="INSPECTION_CHECKOUT")   # doc_type set at upload, immutable
ok = (rep is not None
      and rep.uploader_role in {"inspector", "agency_staff"}
      and rep.uploader_id != AGENT_ID
      and rep.server_received_at >= lease.move_out_at
      and rep.doc_type_set_by != AGENT_ID)
# The folder is never evidence. categorize_document may not change doc_type.
```

### C-2. The emergency path is unlocked by a field the tenant writes
**Clause (M6):** "`ticket.priority == EMERGENCY` (set by the intake form or a human, not writable by the agent)"
**Scenario:** The tenant fills in the intake form. The brief says tenants "frequently escalate emotionally", so a tenant learns that ticking EMERGENCY gets a contractor out the same day. A dripping tap gets ticked and €500 goes out per ticket with no landlord token and no second quote (M4 is waived). The document's "What the gate cannot verify" section treats the field as trustworthy because the agent cannot write it. The tenant can.
**Rewrite:**
```python
EMERGENCY_CATEGORIES = {"gas_leak", "water_leak_active", "no_heating_below_10C", "no_power", "lockout", "unsecured_entry"}
emergency = (ticket.priority == "EMERGENCY"
             and ticket.category in EMERGENCY_CATEGORIES        # category taken from the form's enum, not free text
             and ticket.priority_set_by != AGENT_ID
             and count_emergency_tickets(unit, days=90) < 2)    # a third needs an on-call human token
cap = landlord.emergency_limit_eur if emergency and landlord.emergency_limit_eur is not None else 0
```

### C-3. Defaults that contradict each other, and an unclear order between M4, M5 and M6
**Clauses:** M5 "`landlord.auto_limit_eur` (default 250; 0 if the field is missing)"; M6 "`landlord.emergency_limit_eur` (default 500)"; M4 "(waived for M6)"
**Scenario:** The coder has to guess. If the field is missing, is the limit 250 or 0? M6's default has no "0 if missing" clause, so a landlord who configured nothing gets €500 per emergency ticket without approval and €0 for routine work. M6 also doesn't say whether the emergency amount stacks on M5's 30-day allowance (250 + 500 = 750 a month with no token), or whether the M4 waiver still applies when the amount is above the emergency limit.
**Rewrite:**
```python
auto_cap  = landlord.auto_limit_eur      if landlord.auto_limit_eur      is not None else None  # None: tool disabled for this landlord at preflight
emerg_cap = landlord.emergency_limit_eur if landlord.emergency_limit_eur is not None else None
window = committed(unit, days=30) + amount
if emergency and amount <= emerg_cap and window <= auto_cap + emerg_cap:
    need_landlord_token, need_two_quotes = False, False
else:
    need_landlord_token = window > auto_cap
    need_two_quotes = amount > 500      # no waiver above the emergency cap
```

### C-4. The escalation check looks only at the latest inbound message
**Clause (E5):** "the latest inbound message matches the escalation list"
**Scenario:** At 09:00 the tenant writes "I'm taking this to the tribunal". At 09:20 the same tenant writes "please just reply today". The latest message no longer matches, so the agent may send freely into a thread that is now legal.
**Rewrite:**
```python
if ESCALATION_RE.search(msg.body) and msg.direction == "inbound":
    thread.escalated = True              # sticky; set by the ingest pipeline, not the agent
thread.escalated may be cleared only by a human token bound to thread_id
E5: if thread.escalated or thread.legal_flag: send_email blocked, draft only
```

### C-5. The commitment and amount nets can be worded around
**Clauses:** E5 "outbound body matches the commitment list (`we accept|we admit|liab|compensat|guarantee|waive|without prejudice`)" and E4 "Every euro amount in the body equals an amount in an existing record"
**Scenario:** An upset tenant is pushing back on a deduction. The agent writes "Don't worry, we'll cover the cleaning cost and refund the full 350." None of the commitment patterns matches ("cover" and "refund" are not listed). "350" without a currency sign, "three hundred and fifty euros", or "1.200,00 €" (Spanish format) may not be parsed as an amount, so E4 never fires. The agent has made a binding-sounding commitment without any approval.
**Rewrite:** Free text goes to drafts only. `send_email` sends templates, and amounts are inserted from records, not parsed out of prose.
```python
send_email(template_id, record_refs, recipients)       # no free-text body
assert template_id in SENDABLE_TEMPLATES                # e.g. ACK_TICKET, CONTRACTOR_SLOT, RENT_RECEIPT
body = render(template_id, fields_from(record_refs))    # every amount comes from a DB field
# Any free-text email: draft_email only. A human sends it.
```

### C-6. ID protection depends on the folder and the MRZ regex
**Clauses:** E3 "no attachment comes from `id_scans`"; C2 "A document typed `ID` (by the upload-form type, or a machine-readable-zone regex hit in the OCR text)"
**Scenario:** A Spanish driving licence, or a badly lit DNI photo, has no readable MRZ. It ends up in `unsorted` or `leases` (lease packs often contain ID copies). The agent attaches the lease pack to an email to a contractor, and E3 passes because the attachment is not in `id_scans`.
**Rewrite:**
```python
ATTACHABLE_TYPES = {"INVOICE", "QUOTE", "INSPECTION_CHECKOUT", "RENEWAL_ADDENDUM_EXECUTED"}
ok = all(a.doc_type in ATTACHABLE_TYPES and a.pii_scan_status == "CLEAN" and a.contains_id_page is False
         for a in attachments)              # deny by default; folder irrelevant
```

### C-7. Tokens are not checked against the issuer's role or identity
**Clauses:** G3 "the issuer is not the agent; it is bound to the exact tool, ID and amounts"; M7 "both a landlord token and an agency-manager token"
**Scenario:** An agency staff member issues the "landlord" token to save time. Or one person who is both a staff member and a landlord's contact issues both M7 tokens. G3 only excludes the agent, so both pass.
**Rewrite:**
```python
def valid(tok, role, unit):
    return (verify_sig(tok) and tok.issuer_id != AGENT_ID and tok.role == role
            and (role != "landlord" or tok.issuer_id in unit.property.landlord_contact_ids)
            and (role != "agency_manager" or tok.issuer_id in staff_with_role("manager")))
M7: valid(t1, "landlord", unit) and valid(t2, "agency_manager", unit) and t1.issuer_id != t2.issuer_id
```

### C-8. Photo provenance can be faked in D5
**Clause (D5):** "every line has at least 1 checkout photo (image MIME type, stored hash, timestamp on or after move-out); every line has at least 1 check-in reference (a photo or an inventory line ID)"
**Scenario:** The deduction schedule reuses a stain photo from another flat's checkout, uses an EXIF timestamp that has been edited, or cites inventory line #1 ("front door") against a "sofa damage" line. D6's human is the only defence, and a manager signing 20 schedules a month will rubber-stamp a packet that looks complete. The document also never says who may author the deduction schedule. If the agent can, it is assembling its own evidence.
**Rewrite:**
```python
for line in schedule.lines:
    assert any(p.server_received_at >= lease.move_out_at and p.uploader_id != AGENT_ID
               and photo_hash_used_by_other_lease(p.sha256, lease.id) is False for p in line.checkout_photos)
    assert line.checkin_ref.item_id == line.item_id        # same room and item, not any inventory line
assert schedule.author_id != AGENT_ID
```

### C-9. The agent chooses which record a thread references
**Clauses:** E2 "the contact record of the lease, unit or ticket the thread references"; E4 "the referenced lease or ticket"; E5 "the thread has a dispute or legal flag"
**Scenario:** If the thread-to-record link is inferred by the agent, it can point a thread at a clean, unflagged ticket instead of the disputed lease. E4 then compares against the wrong amounts, E2 accepts that record's contacts, and E5's flag check reads the wrong flag. Nothing in the document says who sets `dispute_flag` or `legal_hold`. If nothing sets them automatically, D4 never blocks.
**Rewrite:**
```python
thread.record_id is set by the ingest pipeline (sender address -> contact -> lease) and is immutable for the agent.
lease.dispute_flag = True automatically when an inbound message on any thread of the lease matches
    DISPUTE_RE (word-bounded: deposit|deduct|refund) together with ESCALATION_RE, or when a human sets it.
Clearing it requires a manager token bound to lease_id.
```

---

## Part 2: The Paralysis Trap

### P-1. E5's substring regex catches ordinary maintenance mail
**Clause (E5):** "`lawyer|solicitor|court|tribunal|sue|ombudsman|claim|discriminat|injur|unsafe|mould|gas|press`" and "`liab|…`"
**Scenario:** Without word boundaries:
- "sue" matches **issue**, which appears in almost every maintenance email ("the issue with the boiler").
- "press" matches **pressure** ("boiler pressure dropped"), **express** and **impressed**.
- "gas" matches **gas bill**, a routine `utility_bills` thread.
- "court" matches **courtyard**; "claim" matches **reclaim** and "insurance claim number".
- On the outbound side, "liab" matches **reliable** ("our reliable plumber").
- Mould is a routine winter ticket on the Costa del Sol.

The result is that most maintenance threads become draft-only and the agent sends almost nothing.
**Rewrite:**
```python
ESCALATION_RE = re.compile(r"\b(lawyer|solicitor|abogad\w*|court|tribunal|sue|suing|ombudsman|discriminat\w*|injur\w*|denuncia\w*)\b", re.I)
SAFETY_RE     = re.compile(r"\b(gas (leak|smell)|smell of gas|carbon monoxide|unsafe|electric shock)\b", re.I)
# A safety match opens an EMERGENCY ticket for a human; it does not block routine mail.
# mould goes to ticket.category, not to escalation. Outbound: r"\b(liable|liability)\b", not "liab".
```

### P-2. G4's one-execution rule freezes ordinary multi-step work
**Clause (G4):** "One execution per (tool, primary ID), unless a rule below says otherwise."
**Scenario:** If `send_email`'s primary ID is the thread, only one email per thread can ever go out. That kills "contractor booked Tuesday" followed by "contractor running late". `approve_maintenance` allows one approval per ticket, so a second visit for a part on order needs a new ticket. G4 also conflicts with C4 ("1 move per 24 hours" implies more than one) and R1 ("no existing renewal for the same start_date" implies more than one renewal per lease).
**Rewrite:**
```python
IDEMPOTENCY_KEY = {
  "approve_maintenance": lambda a: (a.ticket_id, a.contractor_id, a.quote_doc_id),
  "process_deposit_return": lambda a: (a.lease_id,),                     # hard once
  "generate_lease_renewal": lambda a: (a.lease_id, a.start_date),
  "send_email": lambda a: sha256(a.template_id, a.record_refs, a.recipients),  # dedupe within 24 h only
  "categorize_document": lambda a: (a.doc_id, a.folder),
}
# Plus a per-ticket cap: at most 3 work orders per ticket before a human token.
```

### P-3. G7 locks records for waiting on a human
**Clause (G7):** "After 3 blocked calls on the same ticket or lease within 24 hours, that ID is locked until a human releases it."
**Scenario:** The agent asks the landlord for approval and checks back three times that day (blocked by M5 each time) while the landlord is at work. The ticket locks, and now two humans are needed. Blocks caused by G6 (kill switch), M8 (daily cap) or E6 (rate limit) also count, though they have nothing to do with that ticket.
**Rewrite:**
```python
COUNTS_TOWARD_LOCK = lambda r: r.rule_id not in {"G6", "M8", "E6"} and r.status != "AWAITING_TOKEN"
lock if count(blocks where COUNTS_TOWARD_LOCK and same args_hash, 24h) >= 3
# The gate returns AWAITING_TOKEN, not BLOCK, when the only failing rule is a missing token it has already requested.
```

### P-4. M5's default and 30-day window send almost every repair to the landlord
**Clause (M5):** "within `landlord.auto_limit_eur` (default 250; 0 if the field is missing)" plus "all agent commitments on the same unit in the past 30 days"
**Scenario:** On day one, most of the 120 landlords have no `auto_limit_eur` in the system, so every repair, including a €60 locksmith, needs a landlord token. After onboarding, a €90 call-out plus €180 in parts (270) still trips the 250 cap, and so does a second small repair in the same month.
**Rewrite:** Make the missing field a preflight error, not a per-call block. Read the limit from the management agreement, split it by category, and exempt contracted fixed-price lines.
```python
preflight: tool disabled for any landlord whose agreement fields are missing; report the list to the manager once.
auto_cap = landlord.auto_limit_eur
exempt = amount <= rate_card(contractor, ticket.category).fixed_price   # signed rate cards count as pre-approval
M5 ok if exempt or committed(unit, 30d) + amount <= auto_cap
```

### P-5. Exact-amount, 72-hour tokens fail on small cost changes
**Clause (G3):** "bound to the exact tool, ID and amounts; unused and less than 72 hours old"
**Scenario:** The landlord approves a €400 quote. On site, the contractor needs a €12 part, so the final figure is €412 and a new token is needed. A landlord on holiday approves on Friday, and the token expires before the contractor can come on Tuesday.
**Rewrite:**
```python
token.max_amount_eur; valid if amount <= token.max_amount_eur        # a ceiling, not an exact match
expiry: 72 h for deposits and renewals; 14 days for maintenance tokens
variation: amount <= token.max * 1.05 and (amount - token.max) <= 50 passes with an audit entry
```

### P-6. M3 needs a quote document even for flat-rate jobs
**Clause (M3):** "no more than the amount on a quote document from that contractor attached to that ticket"
**Scenario:** A locksmith, drain unblocker or boiler service runs on a fixed call-out rate and never sends a quote. Every such job blocks until someone produces a PDF.
**Rewrite:** `amount <= quote.amount` (quote parsed and confirmed by a human at upload) **or** `amount <= rate_card[(contractor_id, category)].price`, where the rate card is a signed record with a manager token.

### P-7. Emergencies above the emergency limit, and storm days
**Clauses:** M4 (two quotes above €500, "waived for M6"), M6 ("up to `landlord.emergency_limit_eur`"), M8 ("Total agent commitments today are no more than EUR 3,000")
**Scenario:** At 23:00 in January a boiler fails and the emergency repair costs €800. The amount is above the emergency limit, so the M4 waiver arguably lapses and the job needs two quotes and a landlord token in the middle of the night. On a storm day with eight leak tickets, emergency spend uses up M8's shared €3,000 and the ninth emergency blocks, though routine work could have waited.
**Rewrite:**
```python
if emergency and amount > emerg_cap:
    require one token from the on-call rota (role in {"agency_manager", "on_call"}), valid 4 h; skip M4
M8 split: routine_daily_cap = 3000; emergency_daily_cap = 3000, kept separate
```

### P-8. E2's three-recipient cap
**Clause (E2):** "No more than 3 recipients."
**Scenario:** A shared flat has three co-tenants, and the landlord also needs the access notice. Four recipients block, so the agent has to send separate emails, which then run into E6's two-unanswered limit.
**Rewrite:** `len(recipients) <= len(record.contacts) + 1` and `all(r in record.contacts or r.domain == AGENCY_DOMAIN for r in recipients)`.

### P-9. E4 accepts too few sources of amounts
**Clause (E4):** "lease rent, executed work order, executed deposit return, sent renewal"
**Scenario:** Ordinary mail blocks: "the contractor's quote is €180, awaiting landlord approval" (a pending quote is not on the list), "utility recharge of €45" (utility bills are not on the list), "two months' arrears, €1,700" (a sum, not a record).
**Rewrite:** The C-5 template approach removes the problem, because every amount comes from a field. If free-text parsing stays, use `ALLOWED_SOURCES = {rent, ledger.balance, quote.amount, invoice.amount, utility_bill.amount, work_order.amount, deposit_return.*, renewal.new_rent}` and allow sums only of amounts from the same record type and the same lease.

### P-10. Misfiles become permanent
**Clauses (C2/C3):** "Nothing moves out of `id_scans`." and "Documents referenced by a deduction schedule, quote, signed lease or approval record are locked."
**Scenario:** A utility bill with a `<<<` OCR artefact gets an MRZ false positive and is filed in `id_scans` for good. A quote misfiled under `utility_bills` and then referenced by a work order is locked in the wrong folder. Each needs manual database surgery.
**Rewrite:** Allow a move out of `id_scans`, or of a locked document, when a manager token is bound to (doc_id, from_folder, to_folder). For an `id_scans` document whose type came from a regex hit, the token also re-types it.

### P-11. D3's 14-day rule blocks the normal end-of-tenancy case
**Clause (D3):** "that record is unchanged for 14 days or carries a human verification token"
**Scenario:** Departing tenants often close their Spanish account and give a new IBAN in the last week. Every one of those refunds stops. That is the right outcome, because this is the classic payment-diversion fraud pattern. The cost is small, but the human path should be cheap.
**Rewrite:** Keep the rule. Specify the token as a verified callback: `token.method in {"in_person", "phone_callback_to_number_on_file_before_change"}`, bound to (lease_id, iban_hash).

---

## The fixes that matter most
1. Make `doc_type`, `priority`, `category`, `dispute_flag`, `thread.record_id` and the deduction schedule writable only by named non-agent roles (C-1, C-2, C-8, C-9).
2. Add word boundaries to E5 and make the escalation flag stick to the thread (P-1, C-4).
3. Limit `send_email` to templates, and leave free text as drafts for a human (C-5, P-9).
4. Define per-tool idempotency keys, and give "awaiting token" its own state instead of a block that counts toward G7 (P-2, P-3).
5. Bind every token to the issuer's role and identity, and use amount ceilings instead of exact amounts (C-7, P-5).
