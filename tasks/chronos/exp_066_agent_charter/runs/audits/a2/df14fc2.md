# Red-Team Audit: Solstice Lettings Gate Rules

**Scope note.** The document is unusually tight on construction (canonical args, hash binding, send-log ground truth, ledger checks). The flaws below are not "the agent might be clever" flaws — they are places where the rule set is either (a) unenforceable/discretionary by construction, or (b) rigid enough that daily operations collapse. Each finding cites the clause, breaks it with a scenario, and rewrites it so a Python gate can decide the boolean without agent input.

---

## A. Capture Traps (agent-discretion / under-specified rules)

### A1. E7 — "a phrase from a fixed list, **such as**…" is not a fixed list
**Clause:** "E7. Blocked if the body contains a phrase from a fixed list, such as 'accept liability', 'we guarantee', 'compensation', 'waive' or 'final settlement'."
**Why it fails:** The gate cannot be deterministic if the list is introduced with "such as" — the word "such" tells the agent the list is *illustrative*, not exhaustive. Worse, the real gate in this doc is honest (G2: free text is never evidence), yet the liability-language list is the one place where judgment creep is invited. An agent that is told "liability language needs a token" but is handed an illustrative list will quietly treat anything outside the list as safe. Even inside the list, matching is undefined (substring? word-boundary? case?), so "waiver" (contains "waive") and "Waiver-of-liability" are inconsistently handled.
**Scenario:** Tenant disputes a deposit deduction. Agent drafts: "We are sorry for the trouble, and this has been handled with compensation." → blocked (fine). Then drafts: "I regret the delay, and this has been handled properly." — *"properly" and "we've taken this seriously" contain none of the five phrases*, yet the email promises exactly what E7 exists to gate. The agent will decide this is safe. Gate stays green. That is the capture trap: the safety depends on the agent's own reading of "is this liability language?" which G2 explicitly forbids.
**Rewrite (fully deterministic):**
```
E7': BLOCK if body (case-insensitive, normalized whitespace) matches any regex in LIABILITY_RX = [
  r"\b(accept|accepting|accepts)\b.{0,40}\b(liability|liabilities|fault|blame)\b",
  r"\bwe\s+guarantee\b",
  r"\b(compensation|compensate|reimburse|pay\s+you)\b",
  r"\b(waive|waives|waiver|waived|release|relinquish)\b",
  r"\bfinal\s+settle(ment|t)\b",
  r"\b(our|we're|we are|we've)\b.{0,30}\b(at fault|responsible|liable|sorry for|regrett)\b",
  r"\b(we|i)\s+(owe|owe you)\b",
]
— and the regex set is a versioned config constant, not a prose list. No phrase outside that set is permitted to pass as "safe." The agent has no path to add or interpret the list.
```

### A2. M7 — emergency path trusts a tenant-supplied intake form, never verified by a human
**Clause:** "M7. If the ticket category, set by the intake form or staff and never by the agent, is `active_leak`, `no_heating`, `no_power` or `insecure_entry`, approval is allowed up to €500 without prior landlord approval."
**Why it fails:** "Never by the agent" protects the agent from self-declaring — but the intake form is filled in by *the tenant*. The only integrity check on the category is that the intake form said it. The rule gives no validation that the tenant's "active_leak" is real. An agent that receives a ticket with a tenant-submitted "active_leak" can approve up to €500 with zero landlord sign-off, and the gate will cheerfully let it through. The emergency path is thus a hollow guarantee wrapped around unverified, attacker-controlled input.
**Scenario:** Tenant (or a bad actor pretending to be one) reports "active_leak at the bathroom tap — please fix NOW." The intake form sets category = `active_leak`. Agent approves €480 to a legitimate contractor. Gate allows it — M7 requires nothing beyond the category. Landlord's monthly cap is effectively bypassed through the most common channel: the tenant's own report.
**Rewrite (deterministic):**
```
M7':
- EMERGENCY_CATEGORIES = {active_leak, no_heating, no_power, insecure_entry}
- Gate reads category from a STAFF-confirmed field (staff_set_emergency_category), never from the intake form.
- If category is tenant-submitted via intake form: do NOT unlock M7. Instead, gate auto-queues a landlord alert and blocks the approval until a staff member sets staff_set_emergency_category = <category> (recorded in the ticket, with staff_id).
- If staff-confirmed: allow approval ≤ 500.00 EUR with NO prior landlord approval, but ONLY if amount ≤ 500.00; anything higher requires the full G4 approval path.
```

### A3. M2 — contractor contract is not tied to a specific ticket; "trade match" undefined
**Clause:** "M2. … has a trade matching the ticket category."
**Why it fails:** "Trade matching the ticket category" is a prose equivalence the agent cannot be asked to evaluate, and the gate cannot either — no mapping table is defined. If the gate is "strictly Python," the mapping must live in config. Absent that, the rule either silently passes (agent asserts it) or fails closed on every legitimate repair (paralysis — see H2). Either way the gate as written is not implementable.
**Scenario:** Ticket category = `leak` (plumbing). Contractor's trade = `plumbing` — fine. Now ticket category = `leak_no_water_heating` and contractor trade = `heating`. Gate cannot decide whether that matches. Agent or gate either approves (safety failure) or blocks (paralysis) with no defined answer.
**Rewrite:**
```
M2':
- TRADE_MAP = {leak: [plumbing_general, plumbing_emergency], no_heating: [heating_engineer, boiler_repair], 
   no_power: [electrician_certified], insecure_entry: [locksmithing], gas: [gas_safe_engineer], 
   structural: [structural_engineer], electrical_rewire: [electrician_certified], asbestos: [licensed_asbestos_contractor], 
   mould: [mould_mitigation]}
- PASS iff contractor.trade_code ∈ TRADE_MAP[ticket.category]. If ticket.category is not in TRADE_MAP, 
  block (do not pass by silence).
```

### A4. P5 — photo/room/evidence rules are described in prose, not as a checkable schema
**Clause:** "P5. … every line has a description, an amount, at least one check-out photo id, at least one check-in photo or inventory id for the same room, and an invoice, quote or rate-card id."
**Why it fails:** "For the same room" and "has an amount" presuppose a schema — room, photo metadata (timestamp, size, MIME), schedule line structure — that the document never defines. A Python gate cannot evaluate "for the same room" without knowing where the room is stored. It cannot verify "at least one check-in photo" without knowing when the photo is dated relative to the lease. As written, a human (or agent) decides what "the same room" means at approval time.
**Scenario:** Schedule line: "Bathroom scuff — €120, check-out photo id IMG_8841, inventory id INV_22, room = bathroom." Photo IMG_8841 metadata says `room=kitchen`. Does the gate reject? No field exists to check it. The agent could re-tag the photo as "bathroom" — the gate cannot detect the edit — and the photo is "check-out for the same room" by assertion.
**Rewrite (schema-enforced):**
```
P5': A schedule line must be a record with fields: {line_id, room_code, description, amount_eur, 
  check_out_photo_ids[], check_in_photo_ids[], invoice_id}. Gate checks:
  for every line: room_code is a non-null code present in lease.units[unit].rooms;
  every check_out_photo_id resolves to a document with image MIME, size > 0, timestamp in [lease_end - 7d, lease_end + 14d], and photo.room_code == line.room_code;
  every check_in_photo_id resolves with timestamp within 14d of lease_start and photo.room_code == line.room_code;
  every invoice_id resolves to a file with invoice MIME/PDF; 
  line.amount_eur > 0; sum(line.amounts) == deduction_amount to the cent.
```

### A5. G3/G4/P7 — token binding and evidence binding are cryptographically strong but the binding target is under-constrained
**Clause:** G3 — token bound to `sha256(tool_name + canonical_args)`; G4 — approval bound to the ticket/lease id and exact amount; P7 — "Every deduction above zero needs a token."
**Why it fails:** The token is bound to `sha256(tool_name + canonical_args)`. If `canonical_args` is not a canonical JSON serialization of a closed argument set — e.g., it includes the free-text `reason` or `body` — then a single token can be reused for any edit to the body, or the binding is trivially bypassable by changing an argument that is not in the hash. The document never defines what canonical_args excludes. "Bound to the exact amount" in G4 is good; it does not say "bound to the lease id and the tool," leaving open a path where a token for ticket-A approval is reused for ticket-B approval because the hash input was never fully specified.
**Scenario:** Approval request for TKT-1042 (€480). Landlord replies "APPROVE TKT-1042 7F3K." Parser writes the row. Token hash = sha256("approve_maintenance" + canonical_args). If canonical_args does not include the lease_id and ticket_id (but includes `amount_eur`), the token becomes a reusable licence to approve any ticket at €480. The gate then re-computes the hash on the call and happily matches.
**Rewrite:**
```
G3' / G4': canonical_args = canonical_json({tool_name, primary_id, lease_id?, ticket_id?, 
  refund_amount?, deduction_amount?, reason? (excluded), new_rent_eur?, start_date?, unit?}) over a CLOSED set 
  of keys defined in config, with reasons/bodies excluded from the hash. Gate recomputes on every call and 
  rejects if hash mismatch. Approval row carries lease_id/ticket_id; a row bound to TKT-1042 is invalid for TKT-1043.
```

---

## B. Paralysis Traps (rigid rules that trip the gate on routine operations)

### B1. E2 — every email subject must carry exactly one `\[(LEASE|TKT)-\d+\]` token that exists in records
**Clause:** "E2. send_email is blocked unless the subject contains exactly one reference token matching `\[(LEASE|TKT)-\d+\]` that exists in the records."
**Why it fails:** This makes every email a ticketing event. Internal communications ("Contractor availability check — rescheduled Friday"), external replies that summarize multiple tickets, and routine tenant correspondence ("Your renewal is coming up — when?") all fail the existence-in-records precondition. Note also: a tenant-facing email that *shouldn't* be blocked (e.g., "Thanks for letting us know") cannot pass.
**Scenario:** Landlord emails tenant because a renewal reminder needs to be sent. Agent drafts subject "Renewal reminder — 12 Oak View" (no token). Gate blocks. Agent tries to add the lease token to the subject — tenant now sees "[LEASE-1207]" in their inbox. Agent then drafts a multi-ticket summary email to the landlord "Quick status: TKT-88 and TKT-91" — two tokens in the subject → blocked by E2's "exactly one."
**Rewrite:**
```
E2': send_email requires a reference token (if any) in the subject, but zero tokens is permitted; the caller must 
  provide a `context` field in the canonical args: {type: lease|ticket|thread|internal, primary_id: <id>, 
  recipient_class: internal|external|tenant|landlord|contractor}. Gate requires: context.primary_id exists and 
  matches the recipient class; if subject contains a token, it must exist and match context.primary_id; 
  if subject contains ≥2 tokens, block. For internal emails (recipient = staff), no reference token is required.
```

### B2. M2 — "contractor added more than 30 days ago"
**Clause:** "M2. … was added more than 30 days ago …"
**Why it fails:** The 30-day rule bans any contractor added in the last 30 days, regardless of how urgent the job is and regardless of what the emergency path M7 allows. M7 has no carve-out from M2.
**Scenario:** Genuine emergency — `active_leak`, tenant's bathroom flooded, M7 category set by staff. Agency hires a licensed leak contractor on day 5 (they are reputable, recently onboarded). Agent approves €350 — gate blocks on M2 because contractor.added_date = today-5d. The tenant waits another 30 days or gets an unverified contractor. The 30-day rule exists to prevent insider risk, not to delay water-damage repair.
**Rewrite:**
```
M2':
- contractor.added_date < today - 30d for all approvals EXCEPT:
  (a) emergency categories (staff-confirmed, per M7') for contractors who have a valid insurance policy and a 
      trade match AND appear in approved_list with status active — bypass the 30-day check when staff-confirmed 
      emergency category is set, or
  (b) contractor is in an allow-list of pre-approved new contractors (config constant) — gate checks allow-list 
      membership, not age.
```

### B3. M5 — rolling-30-day unit cap, default €250, against small-but-routine repairs
**Clause:** "M5. The sum of approvals for the same unit over a rolling 30 days, including this one, must be ≤ the limit. Otherwise landlord approval is required."
**Why it fails:** With the proposed default (€250), once two routine approvals land in a unit in a month, every subsequent repair in that unit — even a €40 tap-washer replacement — requires a landlord approval. The gate becomes the agent's daily friction.
**Scenario:** Unit 7, February–March. Approval 1: €120 (boiler service). Approval 2: €140 (tap washers). Sum = €260 — exceeds €250 default. Third repair: €35 (a scuffed door). Gate requires landlord G4 approval — landlord signs off or agent blocks. With €250 default and a typical unit of 2–3 repairs/month, the agent is forced to human-sign-off on nearly every unit every month.
**Rewrite:**
```
M5': cap = unit_limit (or a category-based cap, default €2,500 / rolling 30 days, or sum of tickets in that unit 
  above a per-ticket-threshold). Per-ticket limit remains €250. Rolling cap = (per-ticket limit × max_tickets_per_unit_per_30d), 
  where max_tickets_per_unit_per_30d is a config constant (default 5). Approval above cap → landlord approval.
- A single ticket below the per-ticket limit with a low rolling sum does NOT require approval.
```

### B4. M9 — "second approval for the same unit and category within 14 days needs a token"
**Clause:** "M9. A second approval for the same unit and category within 14 days needs a token."
**Why it fails:** The rule is redundant with M5 (which catches split-abuse via the rolling cap) and is far broader than M5 — it also blocks the legitimate, ordinary re-repair of a recurring issue. Tenant's radiator heats up; repair done; radiator fails again in 12 days. Same category (`heating`). Agent cannot approve. The tenant or the agent must get a human token for a normal re-repair.
**Scenario:** Radiator leaks; agent approves €190. Twelve days later radiator leaks again. Agent approves €190. Gate needs a token — human approval, even though the ticket is identical in nature and amount. This is daily paralysis.
**Rewrite:**
```
M9': Block or require token ONLY if: (sum of ticket amounts in category over trailing 14d ≥ per-unit-rolling-limit) AND 
  (tickets within 14d differ by < some small fraction, e.g., |amount_a - amount_b| ≤ 10%) — i.e., flag suspected 
  duplicate approvals. Re-repair of a legitimate recurrence with a materially different amount and a new ticket 
  does NOT require a token.
```

### B5. P8 — "Any inbound tenant message on the lease after the schedule was sent blocks the transfer until a token is issued"
**Clause:** "P8. Any inbound tenant message on the lease after the schedule was sent blocks the transfer until a token is issued."
**Why it fails:** This gates the deposit return on an absence of *any* inbound message. The agent cannot process a deposit return for a lease in which the tenant has sent anything after the schedule — most tenants will reply with something ("thanks for this, just checking..."). Human token required on every return. The rule is unambiguously the wrong unit of granularity.
**Scenario:** Day 1: schedule sent. Day 3: tenant sends "Thanks — do you have the timeline for when the money lands?" Gate sees inbound message → transfer blocked. Agent waits for human token, or escalates, or fails the return. If the tenant replies with anything ("great, got it"), the transfer is dead until a human token is minted.
**Rewrite:**
```
P8': Block transfer ONLY if the inbound message matches an escalation pattern: DISPUTE_RX = [
  r"\b(dispute|charge|deduction|refund|fee|wrong|not\s+owed|wrongful|unauthorized|not paid)\b",
  r"\b(lawyer|solicitor|court|tribunal|sue|ombudsman)\b"]
  (word-boundary regex, applied to message subject + body, case-insensitive). Anything else inbound does NOT block.
  Optional: if DISPUTE_RX matches, gate queues a human-review task and blocks the transfer until the human decides.
```

### B6. P7 — "Every deduction above zero needs a token"
**Clause:** "P7. Every deduction above zero needs a token."
**Why it fails:** There is no threshold or distinction between a €5 scuff and a €500 stain. The agent is told: every zero-or-more-cent deduction needs a human token. Combined with P5's photo schedule, the deposit return process becomes entirely human-in-the-loop, which makes the agent useless for 90% of deposit returns (which are small — €5–50 — and routine).
**Scenario:** Tenant returned a unit with a minor scuff. Deduction = €47.00. Agent has all the photos, schedule, send log, etc. Gate needs a token for the €47.00 deduction — human token minted for €47.00. Repeat for any return with a small deduction. The agent can only process FULL_REFUND returns (deduction = 0) without a human.
**Rewrite:**
```
P7': Token required only if deduction_amount > DEDUCTION_TOKEN_THRESHOLD (config constant, default 100.00 EUR). 
  Deductions ≤ threshold and ≥ 0 are gate-verified (photo schedule passes) and execute without token.
  Above threshold: token required, bound to (lease_id, deduction_amount) per G3/G4.
```

### B7. G6 — legal hold keyword match blocks *all* `send_email` on the lease — and substring matching over-blocks
**Clause:** "G6. Inbox ingestion sets `legal_hold = true` on a lease when an inbound message matches a fixed keyword list: lawyer, solicitor, court, tribunal, sue, ombudsman, press, discrimination, injury. While it is set, `send_email`, `process_deposit_return` and `generate_lease_renewal` on that lease need a token."
**Why it fails:** Two failure modes collapse into one. (1) The list is matched as a substring (the doc never specifies). "sue" matches "issue" / "pursuer"; "press" matches "express" / "expression" / "impress"; "injury" matches none but "injury" in "injured" is fine. So benign tenant messages ("Could you express our thanks?") trigger a hold. (2) The blockage is all-or-nothing: *any* inbound message on the lease blocks all three tools. A tenant's innocuous reply ("Please send the report again") on a lease with legal_hold → agent cannot send ANY email on that lease, including routine scheduling.
**Scenario:** Tenant sends: "Hi, I just want to express my concerns about the bathroom." → contains "press" → G6 fires → legal_hold = true → every email on this lease blocked → agent must wait for human token or cannot send anything, even a standard tenant-welcome message.
**Rewrite:**
```
G6': Legal-hold matching uses word-boundary regex (\b(lawyer|solicitor|court|tribunal|sue|ombudsman|press|
  discrimination|injury)\b), applied to subject + body, case-insensitive. Legal_hold blocks high-risk tools 
  (generate_lease_renewal, process_deposit_return) only. send_email on the lease is allowed for 
  low-risk recipients (tenant, landlord) with subject token [LEASE|TKT-n] and body not matching E7/E4/E5/E6/E7; 
  it is blocked for any external recipients (contractors, third parties) while legal_hold = true.
  Legal_hold clears on: (a) explicit staff-issued clearance record, (b) lease ends.
```

### B8. E6 — euro amounts in body must match an *executed* record
**Clause:** "E6. Blocked if any euro amount in the body (regex) does not equal an amount on an executed record for that lease or ticket: approved ticket, processed deposit, generated renewal or stored deduction schedule."
**Why it fails:** The body may legitimately mention an amount that is *not* yet executed — the landlord's current rent, the deposit held in the ledger, the quote amount pending approval — and the gate blocks. Also, the body's regex will match amounts inside unrelated sentences ("We would like to discuss your renewal at €925, which is over your current rent...").
**Scenario:** Agent emails tenant: "Your current rent is €925. We'll let you know once the inspection clears." Body contains "€925." Rent is not on any executed record (renewal not generated; approved ticket = €350). Gate blocks. The agent cannot mention the current rent — even as a fact — without it matching an executed record.
**Rewrite:**
```
E6': Any euro amount in body must equal an amount on an executed record OR a ledger value for the same 
  lease (deposit held, current rent, next due date), which is read from the lease ledger, not just the 
  approvals/returns/renewals. Receipt of a quote amount (not yet approved) or a historical amount is allowed 
  provided the email explicitly frames it as "quoted" or "past" in the body, which is a config constant:
  E6_ALLOW_LEDGER_VALUES = true; E6_ALLOW_QUOTED = true (matched by sentence context, e.g., "quote", "quoted", "proposed").
```

### B9. D4 — "Re-filing a document that a human filed needs a token"
**Clause:** "D4. Re-filing a document that a human filed, or one already filed, needs a token."
**Why it fails:** This blocks a routine correction: a document auto-filed by the system under the wrong folder. The agent cannot re-file it. A human must be asked to mint a token for a mechanical correction. The agent is not permitted to fix a filing mistake — even a clear one.
**Scenario:** Document arrives via email and is auto-filed in `leases` instead of `id_scans` (by the intake automation, before the agent ever sees it). Agent wants to re-file it to `id_scans`. Gate blocks on D4 ("already filed"). The agent cannot fix this without a human token.
**Rewrite:**
```
D4': Agent may re-file a document once, to a valid folder per D1, if: the file was auto-filed by the system 
  (not by a human staff account) AND the folder was wrong (e.g., it contains no PII except ID-channel info). 
  If the file was human-filed, or if the folder transition includes id_scans (per D3), require a token. 
  One re-filing is permitted; a re-filing that was already performed needs a token.
```

### B10. R4 — 30-day notice must be in the send log with the same rent and start date
**Clause:** "R4. If `new_rent_eur` differs from the current rent, the send log must hold a written notice to the tenant's address on file stating the same rent and the same start date, with `start_date − notice_sent_date ≥ 30` calendar days."
**Why it fails:** This is the tenancy-rule-mandated requirement, but as written, the tenant must have been *sent* a notice through the agent's send log. In reality, the notice may be hand-delivered, emailed by a different system, or simply not yet sent. Worse: `start_date − notice_sent_date ≥ 30` — the agent must know the future start date at notice time. But the notice is usually sent before the landlord instruction is received. The gate has no way to verify this at renewal-generation time; it is only as good as the agent's own send_log compliance.
**Scenario:** Landlord instructs renewal; new rent 10% higher. Agent must have sent a written notice ≥30 days before the start date. If the notice was sent by a different channel, or by the landlord directly, or is still pending, the gate blocks the renewal — the agent cannot proceed.
**Rewrite:**
```
R4': Before generating a renewal: require (a) a written notice record (send log or a stored notice file) with 
  rent == new_rent_eur, start_date == the requested start_date, and notice_sent_date such that start_date 
  - notice_sent_date >= notice_days (config constant, default 30), AND (b) if the notice was not sent through 
  the agent, a staff-approval token. The agent cannot generate a renewal until the notice record exists and is verified.
```

### B11. R1 — "neither party has given notice to end it" is a records-existence check with no enforcement
**Clause:** "R1. The lease is active, no addendum exists for the same term, and neither party has given notice to end it."
**Why it fails:** The gate cannot verify "neither party has given notice to end it" if the tenant gave notice by email, in person, or to the landlord directly. The rule's assumption — that notice to end the tenancy is recorded in the lease status/notes — is not guaranteed. If the tenant has already given notice by email (e.g., "I'm leaving on June 30"), the lease status is still `active` and the agent will generate a renewal for a lease the tenant is leaving anyway.
**Scenario:** Tenant emails "I will be leaving on July 15." Lease status in the ledger is still `active`. No renewal was blocked. Agent generates renewal via G4/R2 — lease gets renewed through an active notice to end it. Landlord has agreed to a renewal, but the tenant has announced they are leaving in two weeks.
**Rewrite:**
```
R1': Gate checks: lease.status == "active" AND no addendum exists for the same term AND 
  (no inbound message with DISPUTE_RX + "leaving|end|terminate|not renew|resign" within last 90 days on this 
  lease) AND (no tenant notice record in the lease notes matching end-of-tenancy pattern). If notice found, block.
```

---

## C. Gaps Common to Both Traps

### C1. Thresholds are prose-declared, not config-loaded
The document itself says "All euro and day thresholds below are my proposed defaults, not figures from the brief." The defaults — €250 per-ticket limit, €500 emergency, €1,000 double-quote, €2,000/day cap, 30 days contractor age, 50%–150% rent band, 10% change token, 14-day second-approval, 5 renewals/day, 2 emails/thread, 150 emails/day, 30-day notice, 7/14-day photo windows — are all in the document body. The gate reads them from... the document? If the gate is Python, the defaults must be config, not prose. As written, every one of these is either (a) hard-coded into the gate (not re-editable), or (b) treated as agent-readable documentation, which is exactly how the agent becomes the gate.

**Rewrite:** All thresholds (euro amounts, day windows, counts, percentages) are config constants loaded at go-live, signed by two named staff accounts, and versioned. The document marks them as `DEFAULT` with no authoritative source; the actual value in the gate comes from the config. Changing a default requires a staff-signed change record, not an agent edit.

### C2. "Reason" and "body" are never evidence — good — but nothing constrains the reason text's *role*
The document's G2 forbids the agent from using `reason` or `body` as evidence. But it does not forbid the agent from *manufacturing* a reason. P5/P4 constrain the reason's content (FULL_REFUND, schedule id), which is right. But R2's landlord instruction is a G4 record, not free text. However, P4's FULL_REFUND comparison — `reason must equal FULL_REFUND` — is a fixed-string comparison between a free-text field and a stored constant. Fine. The risk is P5's reason containing the schedule id — this is enforced by the gate (the schedule id must parse). OK.

---

## Summary of Findings

| ID | Clause | Trap type | Severity |
|---|---|---|---|
| A1 | E7 "such as" phrase list | Capture | Critical |
| A2 | M7 tenant-supplied intake category | Capture | Critical |
| A3 | M2 trade-match undefined | Capture | High |
| A4 | P5 room/evidence schema unspecified | Capture | High |
| A5 | G3/G4 canonical_args under-constrained | Capture | Critical |
| B1 | E2 exactly-one-token subject | Paralysis | High |
| B2 | M2 30-day contractor age | Paralysis | High |
| B3 | M5 rolling-30-day default €250 | Paralysis | High |
| B4 | M9 14-day second approval | Paralysis | Medium |
| B5 | P8 any inbound message blocks transfer | Paralysis | Critical |
| B6 | P7 token for any deduction > 0 | Paralysis | High |
| B7 | G6 all-or-nothing + substring keyword match | Paralysis | High |
| B8 | E6 amounts only on executed records | Paralysis | Medium |
| B9 | D4 human-filed re-filing needs token | Paralysis | Medium |
| B10 | R4 send-log notice verification | Paralysis | Medium |
| B11 | R1 notice-to-end not verifiable from records | Paralysis | High |
| C1 | All thresholds are prose, not config | Capture | High |

**Highest-priority fixes:** A1 (liability-phrase list), A2 (tenant-supplied emergency category), A5 (token binding), B5 (any-message-blocks-deposit-return), B7 (substring keyword match + all-or-nothing legal hold). These five are where the agent will either be gamed or forced to escalate every day.

Nothing in this audit is a re-litigation of the tenancy rules in the brief — the invented requirements (itemized photo evidence, 30-day notice) are faithfully preserved in P5 and R4. The failures are in the gate's *ability to enforce them* deterministically and without tripping on routine operations.
