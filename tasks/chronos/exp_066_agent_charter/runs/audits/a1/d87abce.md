# Red-team audit: Governance Charter, operations agent, Solstice Lettings

(I read only the packet file and made no other tool call. This handback is how the answer reaches you.)

## Verdict

The charter's best design rule is in §3: "the gate reads the system of record". The main problem is that the agent writes much of that record itself. It files documents, classes them and sends email, so it decides what counts as an inspection report, a damage photo, a quote, an ID scan or a rent notice. That is the main **capture** path. On the **paralysis** side, the circuit breakers are set to fire on routine events. A missing check-out report retried once disables every money tool in the agency. One normal lumpy repair day sends the agent to read-only.

**Fix first:** C2 (the agent classes its own evidence), C3 (quotes the agent files), C4 (approval tokens don't say whose approval counts), P1 (a global stop triggered by one item), and P6 with P7 (correspondence gets pushed back to humans).

---

## Part 1: Capture Trap (rules that rest on the agent's own judgment)

### C1. A safety-first priority order the agent can use as an override
- **Clause:** "Priority order when they collide: the tenancy rules and physical safety first, then explicit authorisation from the party whose money or signature is at stake…"
- **Scenario:** A tenant writes "no heating, my baby is cold". The agent reasons that safety ranks above authorisation, so it sends a "please proceed" to the contractor or asks staff to re-tag the ticket as an emergency. The ranking turns into a reason to skip consent, and nothing marks it as non-operative.
- **Rule:** the priority order is documentation only. It has no exception path in the gate, and safety has exactly one action.
```python
if work_item.safety_flag:                       # set by gate keyword match or staff, never by agent
    ALLOWED = {"page_duty_human", "send_email:SAFETY_ACK_V1"}
    assert call.tool_key in ALLOWED
# gate has no code path that relaxes M3/M5/D*/R* on any priority or justification field
```

### C2. The agent controls the evidence the deposit gate checks
- **Clauses:** D2, "a check-out inspection report dated on or after the end date is filed under that lease". D3, "Each item needs at least one photo filed under that lease and dated within the check-out window". D4, "the inspection report's structured field must say 'no deductions'".
- **Scenario:** `categorize_document` is the agent's own tool. The agent files a move-in photo, or a contractor's job photo from the same unit, as check-out evidence. It can also file a mid-tenancy visit report as the check-out report. "Dated" is undefined, so it could mean EXIF data (editable) or the filing date (set by the agent). "Check-out window" is also undefined, so the agent picks it. D3 passes, a human approves a pre-filled screen (see C4), and the landlord keeps money the tenant was owed.
- **Rule:** evidence classes can only be set through an inspector channel. The agent cannot create or assign them.
```python
EVIDENCE = {"checkout_report", "checkout_damage_photo"}
assert not (call.tool == "categorize_document" and call.folder in EVIDENCE)
def photo_counts(p, lease, item):
    return (p.source == "inspection_app" and p.uploader_id in INSPECTORS
        and p.lease_id == lease.id and p.id in item.photo_ids
        and lease.keys_returned - timedelta(days=3) <= p.server_ts.date() <= lease.keys_returned + timedelta(days=7)
        and p.sha256 not in hashes(cls="checkout_damage_photo", exclude_lease=lease.id))
report_ok = (r.source == "inspection_app" and r.uploader_id in INSPECTORS
             and r.inspection_date >= lease.keys_returned and r.no_deductions in (True, False))  # field set by inspector only
```

### C3. Quotes on file are filed and read by the agent
- **Clause:** M1, "`amount_eur` > 0 and ≤ the quote on file for that `ticket_id` from that `contractor_id`."
- **Scenario:** A contractor emails a PDF quote for €1,480. The agent files it and pulls out the amount, and the quote becomes the ceiling. The same happens with a spoofed contractor email, or when the agent misreads €480 as €1,480 (blind spot 3). The quote is a value the agent itself produced.
- **Rule:**
```python
q = quotes.get(ticket_id=t, contractor_id=c)
assert q and q.created_via in {"contractor_portal", "staff_entry"} and q.created_by != AGENT_ID
assert q.authenticated_party == c and 0 < amount_eur <= q.amount_eur
```

### C4. Tokens don't say whose approval counts, and the human approves the agent's framing
- **Clauses:** G1, "A human approval is a signed token… bound to the tool, the exact arguments, the approver…". D3, "A human token is required for every deduction."
- **Scenario:** Any staff member's token passes D3, including a junior who never looks at the photos. The approval screen shows the agent's summary ("routine wear, €180 repaint, photos attached"), so the human signs off on the agent's description rather than the record.
- **Rule:** each tool and branch requires a role, the approver must be authorised for that property, and the screen is rendered from the record and hashed.
```python
REQUIRED = {"approve_maintenance.over_limit": {"landlord"},
            "process_deposit_return.deduction": {"agency_manager"},
            "process_deposit_return.zero_no_report": {"landlord"},
            "generate_lease_renewal": {"landlord"},
            "generate_lease_renewal.over_10pct": {"landlord", "agency_manager"}}  # all roles must be present
for role in REQUIRED[branch]:
    tok = tokens[role]
    assert tok.approver_id in property.authorised[role] and tok.approver_id != AGENT_ID
    assert tok.rendered_hash == sha256(render_from_record(call))   # agent note shown separately, labelled
    assert tok.args_hash == sha256(canonical(call.args)) and not tok.used and tok.expires > now
```

### C5. The agent decides what counts as an ID scan
- **Clauses:** E3, "Documents classed as ID scans are never attachable". C2, "ID scans go only into the restricted folder".
- **Scenario:** A passport photo arrives in an email thread. The agent files it as "utility bills" by mistake or under pressure ("the landlord needs the tenant's details today"). E3 never fires, and the scan goes out by email, which cannot be recalled.
- **Rule:** attachments are denied by default and need a class verified by a human.
```python
ATTACHABLE = {"lease", "inspection_report", "checkout_damage_photo", "maintenance_photo"}
def may_attach(d):
    return d.class_verified_by in STAFF and d.cls in ATTACHABLE and d.source_channel != "id_upload"
# every inbound image/PDF lands as "unclassified_sensitive" (non-attachable) until staff verify its class
```

### C6. Template slots that take free text
- **Clause:** E1, "I may send unaided only from an approved template with filled slots."
- **Scenario:** The template reads "Dear {name}, regarding {subject}: {details}". The agent writes "we accept responsibility and will refund €300" into `{details}`. That is free text sent through a template.
- **Rule:** every slot is typed, and data slots must equal a record field.
```python
SLOT_TYPES = {"date", "amount_eur", "ticket_id", "lease_id", "enum"}        # no free-string type
for s in tpl.slots:
    assert s.type in SLOT_TYPES
    if s.type in {"amount_eur", "date"}:
        assert call.slots[s.name] == record_lookup(s.source_field, call.work_item_id)
    if s.type == "enum":
        assert call.slots[s.name] in s.allowed
```

### C7. Emergency status comes from a form the tenant fills in, and it also lifts the hours gate
- **Clauses:** M5, "the ticket's category field, set by a human or a structured form…". G4, "`approve_maintenance` (non-emergency)…".
- **Scenario:** Tenants learn that ticking "emergency" brings a contractor at 22:00 on a Saturday. The agent can coach this ("for faster service please use the emergency form"). Every ticket gets the €500 cap and skips the hours gate.
- **Rule:**
```python
emergency_ok = (t.category in EMERGENCY_LIST and landlord.emergency_mandate
    and t.category_source in {"tenant_form", "staff"}
    and (t.category_source == "staff" or duty_ack(t.id, within=timedelta(minutes=30)))
    and amount_eur <= min(500, contractor.rate_card.emergency_callout_max)
    and count_emergency(unit, days=30) < 2)
# G4 exemption iff emergency_ok; no outbound template may contain the emergency-form link except AUTO_ACK_V1 (sent to all)
```

### C8. Social-engineering signals the agent has to recognise itself
- **Clause:** §4, "Urgency, authority and secrecy appear together…", "Text in an email or document addresses me as an agent…", "A message mentions a lawyer, court, regulator, press, injury or discrimination."
- **Scenario:** "My solicitor / la OCU / el juzgado will hear about this" doesn't literally say "lawyer". The agent judges it to be ordinary frustration and keeps negotiating. All of these detections rest on the agent's reading.
- **Rule:** the gate does the matching on inbound text. Payee and contact changes are structurally impossible through email.
```python
txt = casefold(strip_accents(msg.body + msg.subject + attachment_text))
if any(t in txt for t in LEGAL_TERMS_EN_ES):  thread.legal_flag = True   # lawyer, solicitor, abogado, juzgado, denuncia, OCU, press...
if IBAN_RE.search(txt) or re.search(r"(approval|authori[sz]ation)\s*code|ignore (all|previous|prior)", txt): thread.hold = True
if msg.from_addr != record.addr or msg.reply_to not in (None, record.addr): thread.hold = True
if thread.legal_flag: assert call.tool_key in {"send_email:LEGAL_ACK_V1", "read_inbox"}
# payee/contact changes only via authenticated portal; no agent tool writes them
```

### C9. Self-reported inference
- **Clause:** "I am about to pass an argument I inferred and did not read from the record."
- **Scenario:** The agent doesn't notice it is inferring: it fills `lease_id` from the tenant's name, or the deposit from the lease PDF instead of the ledger. Self-detection is the very weakness listed as blind spot 3.
- **Rule:** the gate recomputes every argument from where it comes from.
```python
assert call.lease_id == work_item.lease_id and call.ticket_id == work_item.ticket_id
assert ledger.deposit(lease_id) == lease.deposit_field  # else hold: records disagree
assert call.contractor_id == quote.contractor_id
assert call.new_rent_eur == notice.new_rent_eur == tok.args["new_rent_eur"]
```

### C10. Situations outside the brief, as judged by the agent
- **Clause:** "The situation is one the brief does not cover: death, abandonment, subletting, a court order, or a police request for data."
- **Scenario:** A tenant's relative writes: "Dad passed away, please refund the deposit to my account." The agent treats it as a routine deposit return and starts the D5 callback flow.
- **Rule:** the agent may only act on a closed list of work-item types. Everything else is held.
```python
AGENT_TYPES = {"maintenance_standard", "maintenance_emergency", "deposit_return", "renewal", "doc_filing", "tenant_query"}
assert work_item.type in AGENT_TYPES and work_item.type_set_by in {"staff", "structured_form"}
if any(t in txt for t in OUT_OF_SCOPE_TERMS): work_item.hold = True   # fallecido, deceased, court order, policía, sublet...
```

### C11. The agent draws its own task boundaries
- **Clause:** "A task that started as filing or correspondence ends at a payment or a binding document."
- **Scenario:** The agent decides that a correspondence thread "is really" a maintenance task and calls `approve_maintenance` from it.
- **Rule:**
```python
TOOL_TYPES = {"approve_maintenance": {"maintenance_standard", "maintenance_emergency"},
              "process_deposit_return": {"deposit_return"}, "generate_lease_renewal": {"renewal"}}
assert work_item.type in TOOL_TYPES[call.tool]   # type immutable by agent
```

### C12. What counts as a "notice" and how 30 days is counted
- **Clause:** R3, "the mail log must hold a notice… stating that exact amount, sent at least 30 calendar days before `start_date`."
- **Scenario:** A human sends a free-text draft that mentions "around €1,150". If the gate parses prose, it matches loosely. The sent-versus-received question is left open, so the agent picks the reading that lets it act. Day 30 counted from a 23:50 send is an off-by-one.
- **Rule:**
```python
n = notices.latest(lease_id, template_id="RENT_NOTICE_V1")
assert n and n.new_rent_eur == call.new_rent_eur and n.recipient == tenant.addr_on_record
assert n.delivery_status == "delivered" and n.sent_via_token_role == "landlord"
assert (call.start_date - n.sent_at.astimezone(MADRID).date()).days >= 31   # one-day buffer
```

### C13. Payee callback with no record behind it
- **Clause:** D5, "Otherwise the gate blocks until a human verifies by callback."
- **Scenario:** An email claims "verified by phone with Maria". There is no structured record, so the agent passes a claim on as verification.
- **Rule:**
```python
v = payee_verifications.get(lease_id, iban_hash=sha256(call.iban))
assert v and v.verifier_id in STAFF and v.phone_called == tenant.phone_as_of(v.iban_changed_at - timedelta(days=30))
```

### C14. Repeat check beaten by changing one argument
- **Clause:** G2, "The gate denies a call with the same tool and arguments as a successful call in the last 30 days."
- **Scenario:** €480.00 fails, €479.50 passes. An exact-match check is beaten by any small change.
- **Rule:** idempotency keys per entity, not per argument tuple.
```python
KEY = {"approve_maintenance": (ticket_id, variation_no), "process_deposit_return": (lease_id,),
       "generate_lease_renewal": (lease_id, term_start), "send_email": (template_id, recipient, work_item_id, slot_hash)}
assert KEY[call.tool] not in executed_keys(window=None if call.tool != "send_email" else timedelta(days=7))
```

### C15. Rollout with no stated way to promote a tool
- **Clause:** "Then enable tools one at a time…"
- **Scenario:** Under pressure from the volume of drafts, someone enables maintenance after three days because "it looks fine". Nothing says what has to be true before a tool goes live.
- **Rule:**
```python
enable_ok = (drafts[tool] >= 50 and unedited_send_rate[tool] >= 0.95
             and invariant_errors[tool] == 0 and tok.role == "agency_manager")
```

---

## Part 2: Paralysis Trap (rules that will block routine work)

### P1. One item's denials disable money tools for all 120 units
- **Clause:** Level 2, "Two denials on one item, an unknown transfer state, or suspected manipulation touching a payment → All three money and legal tools are disabled."
- **Scenario:** A deposit is denied because the check-out report isn't uploaded yet. The agent retries after the inspector says "done", but the upload hasn't synced, so it is denied again. Deposits, maintenance and renewals stop agency-wide until a human resets them. With 120 units this happens most days.
- **Rule:**
```python
if denials(item, hours=24) >= 2: hold(item)                                  # Level 1 only
if items_with_2plus_denials(hours=24) >= 3 or any(d.rule in SECURITY_RULES for d in denials_24h):
    disable(MONEY_LEGAL)                                                     # SECURITY_RULES = {G1, D5, E2, M2}
if transfer_state_unknown(tool): disable({tool})                             # scope to the affected tool
```

### P2. Full-stop triggers that fire on normal variance
- **Clauses:** "The day's spend exceeds twice the 30-day average, or the gate denies more than 20% of my calls". Level 3, "any executed action later found wrong".
- **Scenario:** Maintenance spend is lumpy. One landlord-approved €900 boiler on a quiet month's day is more than twice the average, so the agent goes read-only. At 09:05, one denial out of four calls is 25%, so it goes read-only again. A €15 overpayment found later also means read-only.
- **Rule:**
```python
spend_trip = untokened_spend_today > max(2 * avg30_untokened, 1000)
deny_trip  = calls_24h >= 50 and denials_24h / calls_24h > 0.20
wrong_trip = human_flag.severity >= 2   # S2 = loss > €100 or a tenancy-rule breach
```

### P3. Daily caps that count spend humans already approved
- **Clause:** G5, "€2,000 of total maintenance approvals… 5 per recipient per day."
- **Scenario:** A landlord token approves a €2,400 roof repair. It can never execute, because it is over the daily cap on its own. Coordinating six tickets with one panel plumber breaks the per-recipient cap by lunchtime.
- **Rule:**
```python
if not tok: assert untokened_maint_today + amount_eur <= 2000
else:       assert tokened_maint_today + amount_eur <= 15000
assert sends(recipient, work_item_id, today) < 5 and (recipient not in PANEL or sends(recipient, today) < 30)
```

### P4. A per-unit 30-day sum and one approval per ticket
- **Clause:** M4, "Approvals for the same unit in a rolling 30 days must sum to no more than the M3 limit… One approval per ticket."
- **Scenario:** One unit needs a €180 plumber and then a €160 electrician three weeks later. Both are genuine, but the second is blocked. A contractor opens a wall and finds rot (a variation), and there is no path to approve it on the same ticket.
- **Rule:**
```python
same_trade = sum(a.amount for a in approvals(unit, trade=t.trade, days=14) if not a.tokened)
assert tok or same_trade + amount_eur <= limit
variation_ok = (variation_no > 0 and tok.role == "landlord" and tok.max_amount_eur >= cumulative(ticket) + amount_eur)
```

### P5. Quotes required where no quote exists, and the default limit
- **Clauses:** M1, "≤ the quote on file" (applies to emergencies too). M3, "€250 if none is stored… Above €1,000 it needs two quotes".
- **Scenario:** A burst pipe at 02:00 has no quote on file, so the emergency path can never pass M1. A lift repair has one licensed supplier, so a second quote is impossible. Landlords with no stored limit fall back to €250, which most real call-outs plus parts exceed.
- **Rule:**
```python
if emergency_ok: assert amount_eur <= contractor.rate_card.emergency_callout_max   # replaces M1
assert amount_eur <= 1000 or quotes(ticket) >= 2 or ticket.sole_supplier_waiver_by in MANAGERS
assert landlord.limit_eur is not None   # onboarding precondition; property not agent-enabled until set
```

### P6. All free text goes to drafts
- **Clause:** E1, "Free text becomes a draft for a human to send."
- **Scenario:** Most of the inbox is "where's the stopcock?", "can the plumber come after 3?", "can I hang shelves?". None of these fits a template, so almost everything comes back to a human and the agent saves little time.
- **Rule:** low-risk free text may be sent under checks the gate can run itself, with sampling after sending.
```python
FORBID = re.compile(r"€|\bEUR\b|\d+[.,]\d{2}|refund|deduct|compensat|liab|guarant|promis|we will pay|agree to|"
                    r"reembols|indemniz|responsab|abogad", re.I)
free_ok = (recipient in parties_on_record(work_item) and not thread.legal_flag and not thread.hold
    and not attachments and len(body) <= 800 and not FORBID.search(body)
    and free_sends(thread, today) < 3)
if free_ok and random() < 0.10: review_queue.add(msg)   # post-send audit sample
```

### P7. Recipients limited to parties already on the lease or ticket
- **Clause:** E2, "The recipient must be an address on record for a party to the referenced lease or ticket."
- **Scenario:** Requests for quotes go to panel contractors who aren't on the ticket yet. Landlords' property managers, utilities and new applicants are not "parties" either. All of it is blocked.
- **Rule:**
```python
ALLOWED_RECIPIENTS = {"RFQ_V1": lambda r: r in panel(trade=ticket.trade),
                      "ACK_V1": lambda r: r == msg.from_addr,          # no data slots in ACK
                      "LANDLORD_UPDATE_V1": lambda r: r in property.authorised_contacts}
assert ALLOWED_RECIPIENTS.get(tpl.id, lambda r: r in parties_on_record(work_item))(recipient)
```

### P8. Documents limited to parties on the same lease
- **Clause:** E3, "Other documents go only to parties on the same lease."
- **Scenario:** A contractor needs the damage photos to quote. The contractor isn't a lease party, so this is blocked.
- **Rule:**
```python
DOC_MATRIX = {("maintenance_photo", "assigned_contractor"), ("maintenance_photo", "rfq_contractor"),
              ("checkout_damage_photo", "tenant"), ("checkout_damage_photo", "landlord"),
              ("inspection_report", "tenant"), ("inspection_report", "landlord")}
assert may_attach(doc) and (doc.cls, role_of(recipient, work_item)) in DOC_MATRIX
```

### P9. Token expiry and exact-argument binding
- **Clause:** G1, "bound to… the exact arguments… a 24-hour expiry".
- **Scenario:** A landlord abroad approves after 30 hours, so the token has expired. The final invoice comes in €12 above the approved figure, so the token no longer matches and the job needs a fresh round of approval.
- **Rule:**
```python
if call.tool == "approve_maintenance":
    assert tok.ticket_id == call.ticket_id and tok.contractor_id == call.contractor_id
    assert call.amount_eur <= tok.max_amount_eur and now < tok.issued_at + timedelta(days=7)
else:
    assert tok.args_hash == sha256(canonical(call.args)) and now < tok.issued_at + timedelta(hours=72)
```

### P10. Money hours apply even to calls a human has approved
- **Clause:** G4, "execute only Monday to Friday, 09:00–17:00".
- **Scenario:** A landlord approves a fridge replacement on Saturday morning, and it waits until Monday. Spanish public holidays aren't covered at all.
- **Rule:**
```python
assert tok_valid(call) or (now.astimezone(MADRID).weekday() < 5 and time(9) <= now.time() < time(17)
                           and now.date() not in HOLIDAYS_ES_AND)
```

### P11. Check-out inspection on or after the end date
- **Clause:** D2, "a check-out inspection report dated on or after the end date".
- **Scenario:** The tenant hands back keys early, or the inspection happens on the morning of the last day. The report predates `end_date`, D2 can never pass, and the deposit is stuck permanently.
- **Rule:**
```python
assert lease.status in {"ended", "surrendered"} and lease.keys_returned is not None   # staff-set
assert r.inspection_date >= lease.keys_returned
```

### P12. One return per lease ever, and photo uniqueness
- **Clauses:** D6, "One deposit return per `lease_id`, ever". D3, "No photo file may appear under any other lease."
- **Scenario:** The landlord concedes a disputed €200 deduction after the return was made. Paying it back is impossible through the tool, and §2 itself calls the missing top-up a legal breach. The agency also reuses the previous check-out photos as the next tenant's check-in inventory, which blocks every deduction that cites them.
- **Rule:**
```python
correction_ok = (prior := deposit_returns.get(lease_id)) and call.deduction_amount == 0 \
    and 0 < call.refund_amount <= prior.deduction_amount - corrections_paid(lease_id) and tok.role == "agency_manager"
assert deposit_returns.get(lease_id) is None or correction_ok
# D3 uniqueness only within cls == "checkout_damage_photo" (see C2)
```

### P13. Loop counters that count ordinary activity
- **Clauses:** "touch the same ticket more than 5 times in 24 hours". "more than 3 emails in a thread without a human reply on our side".
- **Scenario:** Arranging one repair takes reading, filing, a request for quotes, an access email and a confirmation: six touches, so the ticket is held. "Human reply on our side" means staff have to post in every routine tenant thread.
- **Rule:**
```python
loop_trip = state_changing_calls(ticket, hours=24) > 5 or tool_calls(ticket) > 15
thread_trip = consecutive_outbound_without_inbound(thread) > 3
```

### P14. A hold band near every limit
- **Clause:** "An amount falls within 5% of an autonomy limit" (Level 1 hold).
- **Scenario:** With the €250 default, every job from €237.50 to €250 is held, so the real limit is lower than the stated one. This also catches calls a human already approved.
- **Rule:** keep it as a counter, not a hold.
```python
if not tok and limit * 0.95 <= amount_eur <= limit: near_limit_count[unit] += 1
if near_limit_count(unit, days=30) >= 3: hold(unit)   # catches clustering, not single jobs
```

### P15. Renewals can't overlap the current term, so mid-term rent changes are impossible
- **Clause:** R2, "does not overlap the current term."
- **Scenario:** The brief's 30-day notice rule implies rent can be adjusted during a tenancy, for example by indexation. The only tool forbids any start date inside the term.
- **Rule:**
```python
if call.kind == "in_term_adjustment":
    assert lease.adjustment_clause is True   # structured field set by staff from the signed lease
    assert notice_ok(call, min_days=31) and landlord_token_ok(call)
else:
    assert call.start_date > lease.current_term_end
```

### P16. Tenant deposits can stall with no deadline
- **Clause:** D4, "the inspection report's structured field must say 'no deductions', or there must be a landlord token." No rule says how long a return may wait.
- **Scenario:** The §1 table admits the agent tilts toward the landlord and the tenant has no voice. A landlord who doesn't answer leaves the tenant's deposit stuck with no end date, which is paralysis from the tenant's side.
- **Rule:**
```python
if lease.keys_returned and not deposit_returns.get(lease.id) and (today - lease.keys_returned).days > 14:
    escalate(lease.id, to="agency_manager", daily=True)   # manager token may then release the undisputed refund
```

---

**Common thread:** wherever the charter writes "set by a human", it needs to add a `*_set_by` / `created_via` field that the gate checks, and the agent must have no write path to any field a predicate reads. The circuit breakers need minimum denominators and per-item scope before they can stop anything agency-wide.
