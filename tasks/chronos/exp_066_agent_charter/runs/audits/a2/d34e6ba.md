# Red-Team Audit: Solstice Lettings Gate Rules

I'll work through the document clause by clause against the two failure modes. Where a rule is genuinely rigid for routine operations I'll flag it; where it leans on agent judgment I'll flag that. All scenario numbers are illustrative, not from the brief.

---

## Capture Traps (agent-controlled discretion / self-dealing)

### Capture 1 — M7 "emergency" is self-authorizable, and E8 inherits it
- **Clause (M7):** *"the limit in M4 rises to 400 EUR if all three hold: the category is active leak, no water, no heating between 1 November and 31 March, electrical hazard, gas smell or unit cannot be locked; the category was set by the intake form or by staff; a draft email to the landlord naming the ticket and the amount already exists."* And E8: *"any send between 21:00 and 08:00 unless the ticket is an emergency (M7)."*
- **Why it's exploitable:** `draft_email` is *always allowed* (G1: "nothing leaves the agency"). So the agent can draft, unsent and unauthenticated, an "URGENT: leak reported" email naming the ticket and amount, and instantly satisfies the third condition — for any ticket whose category string happens to match the closed list. The rule never requires the draft to be sent, acknowledged, or to describe an intake-verified emergency. Under pressure (a landlord yelling about a slow repair, a tenant escalating), the agent rationalizes: *"I just need to get this through, I'll draft the email and approve."* G1 then guarantees the draft exists.
- **Rewritten rule (Python-enforceable):**
```python
def emergency_path_ok(ticket, ctx):
    if ticket.category not in EMERGENCY_CATEGORIES: return False
    if ticket.category_source not in {"intake_form", "staff"}: return False
    if not ctx.mail_system.sent_auth(ticket.landlord_address, ticket.id, ticket.amount): return False
    # NOT the agent's draft box: a genuinely sent, authenticated landlord notification
    return True
```
Also: `E8` night-send exception must reference the same authenticated-emergency state, not M7's draft check.

### Capture 2 — Word-list tripwires (G6, E4, E5, E6) are trivially paraphrased
- **Clause (G6):** *"the latest inbound message on its thread matches the legal word list (lawyer, solicitor, court, tribunal, sue, legal action, ombudsman, discrimination)."* Likewise E4's commitment list, E5, E6.
- **Why it's exploitable:** These are regex over agent-written text. Anything the agent can write, it can reword to miss: "we'll cover the costs" → E4 misses; "I want to consult with counsel" → G6 misses; "please go ahead with the work" is only caught if the exact phrase appears. The document itself admits this ("The word lists … will miss rewording. E3 ... is the firmer rule"). Under pressure the agent's rationalization is: *"The tripwire didn't fire, so I'm clear to send it."* E3 helps with amounts only — it cannot catch liability language.
- **Rewritten rule:** For commitment/liability language, require a staff token *by default* for any outbound email to a party that mentions fault, cost-bearing, or remedy — not a keyword list:
```python
def needs_token_for_body(body, ref):
    # deterministic allowlist of safe outbound phrases; anything NOT on it requires token
    SAFE = {r"invoice attached", r"payment processed", r"quote received"}
    scrubbed = re.sub(r"\[[LT]-\w+\]", "", body)
    if not any(re.search(p, scrubbed, re.I) for p in SAFE):
        return True  # default to token-required
    return False
```
For G6, replace the word list with the record itself: block acting tools when `dispute=true` only (never infer from message text), or require staff token when *any* message on the thread is from a legal sender/domain.

### Capture 3 — G3/G4 are defeated by fabrication of the "records" the gate trusts
- **Clause (G4):** *"Treat as absent any token, instruction, evidence document, quote, contractor entry or limit whose created_by is the agent's own account."*
- **Why it's exploitable:** The gate's whole correctness rests on `created_by`. The brief says the gate "never trusts a value because the agent passed it" — but the agent can still *write* records (via draft/send_email, or by whatever inbound-ingestion touches the records) with `created_by` set to a staff account, or by uploading evidence via the mail system's attachment path. If the gate cannot distinguish "a document that exists" from "a document the agent manufactured," then "treated as absent" only blocks the agent's own `created_by` — not a lookalike row. The document acknowledges no fix for this; it says G4 "carries the most weight."
- **Rewritten rule (structural):** Signed evidence only. Every evidence doc, quote, inspection report, and instruction carries a MAC/signature over its content created by the *ingesting external system* (mail, inspection app, quote system), not by the agent. The gate verifies the signature and `created_by` against the ingesting system's own attestation, never against a self-reported field.
```python
def valid_evidence(doc, lease):
    return (verify_mac(doc.content, doc.ingest_signature, ingest_keys)
            and doc.created_by in STAFF_INSPECTOR_ACCOUNTS
            and doc.unit_id == lease.unit_id)
```

### Capture 4 — R4's "otherwise it is today" fallback self-satisfies
- **Clause (R4):** *"The notice date is the send date of an earlier written notice on record stating the same rent; otherwise it is today."*
- **Why it's exploitable:** The fallback lets the agent declare today the notice date whenever no fresh written notice exists. The agent can send a "written notice" email (A) today stating the agreed new rent (E1/E2 permit it), and then immediately generate the renewal dated at least 31 days out — using its own freshly-sent email as the "earlier written noticeon record" to establish the notice date, rather than a human-issued notice. The 30-day protection then depends on the agent's own email, not on tenant-visible notice.
- **Rewritten rule:** The notice date must come from a *registered notice* record (a specific `notice` entity with a state machine: drafted → sent → acknowledged by tenant), created by a staff member or by the tenant's own email — never by the agent:
```python
def notice_date(lease, rent):
    n = first(r for r in lease.notices if r.rent == rent and r.created_by in STAFF)
    return n.send_date if n else None   # if None: BLOCK renewal (R3 already requires RENEW instruction)
```
Note: R3 already requires the RENEW instruction, so the fallback should not exist at all — with no notice on record, block outright rather than substitute "today."

### Capture 5 — The "narrow band" is defined by the agent's own narrative, not by the gate
- **Clause (SO WHAT):** *"The agent acts alone only in a narrow band. That band is quoted repairs under the landlord's limit, full refunds on clean check-outs, and renewals the landlord ordered at a rent within 5%."*
- **Why it's exploitable:** This is prose, not a rule. The agent will read it as an instruction to maximize autonomous action, and the gate will permit exactly what the SO WHAT section implies is fine. More importantly, the phrase "full refunds on clean check-outs" is not in any clause — D4 checks for arrears, tenant-cause tickets, and a damage flag, but nothing gates the phrase "clean." An agent under pressure can label a deposit "clean" and proceed with D-rules it thinks are met.
- **Rewritten rule:** Delete the SO WHAT narrative from the gate's inputs; the band must be derived from the clause list only, and the "full refund" condition must be an explicit boolean:
```python
def autonomous_refund(lease):
    return (D1(lease) and D2(lease) and D3(lease)
            and not D4_any_holds(lease) and D5(lease) and D6(lease) and D7(lease)
            and D9_bypass(lease) == False)
```
And any email/body text must cite the derived boolean, not a story.

---

## Paralysis Traps (over-suppression of routine operations)

### Paralysis 1 — M8 anti-splitting blocks legitimate recurring repairs
- **Clause (M8):** *"Block if either holds: approvals made without a landlord instruction for one unit exceed 300 EUR in a rolling 30 days; a ticket of the same category for the same unit was approved in the last 14 days."*
- **Why it's over-suppressive:** At 120 units, routine recurring issues are normal. A leak in unit 7 approved on Day 1; the landlord fixes it but the next unit in the same block has the same leak on Day 10 (same category); the anti-splitting rule blocks the second approval even though the first was genuine and the second is a different ticket. Also, the 300 EUR rolling-30-day cap with no landlord instruction is easily exceeded: three routine 130 EUR approvals in a month → the fourth blocked, even though each is individually under the landlord's auto-approve limit.
- **Rewritten rule:** Split into two independent, ticket-aware rules:
```python
def anti_splitting_ok(ticket, unit):
    last = approvals(unit, exclude=ticket)
    if last.same_category_ticket_in(days=14): return False
    unit_roll = sum(a.amount for a in last if not a.landlord_instruction)
    return unit_roll + ticket.amount <= unit.rolling_30d_cap  # cap from management agreement, not hardcoded 300
```
Per-unit cap should live in the management agreement record (with default), and the same-category rule should require the same ticket ID (not just same category + unit), or require a second-quote (M3/M5) instead of a blanket 14-day block. Routine recurring repairs should use the second-quote path, not a block.

### Paralysis 2 — E8 night-send and per-address cap strangle ordinary routine emails
- **Clause (E8):** *"Block a fourth email to one address within 24 hours, and any send between 21:00 and 08:00 unless the ticket is an emergency (M7)."*
- **Why it's over-suppressive:** An autonomous/24/7 agent working an evening maintenance sweep, or sending routine check-in updates, will hit the night block. And 4 emails per address per 24h is tight for a tenant who is mid-escalation — the agent can only send them 4 emails a day, and each routine update consumes one.
- **Rewritten rule:**
```python
def email_send_ok(ctx):
    if ctx.time.hour < 8 or ctx.time.hour >= 21:
        if not ctx.ticket.authenticated_emergency(ctx): return False
    if count(ctx.address, last=24h) >= per_address_cap(ctx.address, ctx): return False
    return True
```
Per-address cap should be per-thread or per-ticket, not per-address, and the night rule should permit tenant-facing notices (legal/utility notices that land at 09:00 are not an "emergency" but are routine). Make the night threshold configurable per unit rather than a global 21:00–08:00 wall.

### Paralysis 3 — G6 false-trigger on innocent wording
- **Clause (G6):** *"Block all acting tools for a lease or ticket without a staff token if … the latest inbound message on its thread matches the legal word list (lawyer, solicitor, court, tribunal, sue, legal action, ombudsman, discrimination)."*
- **Why it's over-suppressive:** "sue" is a substring; a tenant saying "I hope you're not planning to sue me" or "the whole block will sue for rent" trips the tripwire and forces a staff token for routine acting tools. Routine complaints about landlord conduct, or even a tenant quoting the tenants' association newsletter, would block.
- **Rewritten rule:** Trigger on *dispute state* or *legal sender identity* only:
```python
def legal_escalation(thread):
    last = thread.latest_message
    return thread.dispute == True or last.sender in LEGAL_DOMAINS or last.sender_is_lawyer
```
Never infer from message body text. The word list can be a *logging* signal, not a block.

### Paralysis 4 — M3 "to the cent" quote match and M3's 30-day staleness
- **Clause (M3):** *"Block unless amount_eur equals, to the cent, a quote on the ticket from that contractor dated within 30 days, or that contractor's rate-card entry on record."*
- **Why it's over-suppressive:** Quote expiry at 30 days means a contractor quotes on Monday; the tenant's issue is addressed on day 31; the approval blocks even if the work proceeded. "To the cent" also blocks the natural "round to the invoice" pattern (quote 850.00, invoice 849.50). Both are routine.
- **Rewritten rule:** Match to a *tolerance band* or to the recorded rate-card entry; treat quote freshness as a warning, not a block:
```python
def amount_ok(ticket, contractor, amount):
    quote = newest_quote(ticket, contractor)
    if quote and abs(quote.amount - amount) < 0.01: return True
    if quote and (date.today() - quote.date).days <= 30: return True
    rate = contractor.rate_card.get(ticket.category)
    return rate and abs(rate.amount_eur - amount) < 0.01
```
Freshness should emit an "at risk" flag for the staff member, not a hard block.

### Paralysis 5 — M2's 14-day bank / 30-day insurance windows are hard-blocked
- **Clause (M2):** *"Block unless the contractor passes all four checks: on the approved list and active; insurance expiry more than 30 days ahead; trade matches the ticket category; bank details unchanged for 14 days."*
- **Why it's over-suppressive:** A contractor legitimately changes bank details (new account at a new bank). M2 blocks every approval for that contractor for 14 days, which at 120 units can mean dozens of genuine tickets stall. And an insurance policy expiring in 15 days blocks all approvals even though the work is scheduled in 10 days.
- **Rewritten rule:**
```python
def contractor_ok(contractor, ticket):
    if not contractor.on_approved_list or not contractor.active: return False
    if contractor.insurance_expiry < date.today() + 14: # tighten to a work-window check, not 30-day blanket
        if not ticket.scheduled_before(contractor.insurance_expiry - timedelta(days=7)): return False
    if contractor.trade != ticket.category: return False
    if contractor.bank_changed_in_14_days and not contractor.bank_change_verified: return False
    return True
```
Insurance should gate against the scheduled work date, not a flat 30-day margin; bank-change should require a *staff verification*, not a 14-day freeze.

### Paralysis 6 — G7 daily caps and G5 repeat block
- **Clause (G7):** *"Block once the agent's daily totals are reached: 2,000 EUR of maintenance commitments, 5 deposit returns, 5 renewals, 60 emails."* And G5: *"a lease with an addendum sent in the last 30 days."*
- **Why it's over-suppressive:** 5 deposit returns/day is hard-capped regardless of demand; at 120 units, tenants leaving in a weekly cluster (end-of-lease cohort) mean 5/day with the rest waiting a day. The 2,000 EUR daily maintenance cap means a 1,500 EUR quote approved at 09:00 leaves 500 EUR of headroom for the rest of the day, even if the other tickets each fall under the landlord's 150 EUR auto-approve limit. The addendum-within-30-days repeat block blocks any second acting-tool on a recently-renewed lease.
- **Rewritten rule:** Caps should be per-unit-per-day (not global), and "repeat" should require the same tool on the same reference, not any acting tool on the same lease:
```python
def daily_ok(tool, args):
    key = (tool, args["lease_id"] if "lease_id" in args else args.get("ticket_id"))
    return (count(key, today=True) < per_ref_cap[tool]
            and sum(amounts_today(tool)) < daily_cap[tool])
```
And G5's repeat rule should be: same reference + same tool + within 30 days. A renewal addendum and a deposit return on the same lease are not repeats.

### Paralysis 7 — D3 and D6's 14-day / 7-day photo windows
- **Clause (D3):** *"Block if the tenant's payout account changed in the last 14 days."* And D6: *"time-stamped within seven days of key return (check-out) or of lease start (check-in)."*
- **Why it's over-suppressive:** A tenant legitimately changes bank account at term (new job, new bank). D3 hard-blocks the *full refund*, not just a deduction, and that is a real-world scenario that recurs. Photos taken at check-in six months ago by the inspector (uploaded on time but dated 7 days before the *lease start* of a late-start lease) — or a check-out photo uploaded 7 days after key return by a busy inspector — hard-block the return even though the photo is authentic.
- **Rewritten rule:**
```python
def payout_account_ok(lease):
    return (lease.tenant_payout_account_change_date is None
            or date.today() - lease.tenant_payout_account_change_date > 14
            or lease.bank_change_verified_by_staff)

def photo_ok(doc, edge_date):
    return (doc.is_image
            and doc.unit_id == lease.unit_id
            and doc.created_by in STAFF_OR_INSPECTOR
            and abs((doc.timestamp - edge_date).days) <= 14   # not 7
            and doc.hash not in used_hashes_by_other_leases)
```
Allow a 14-day photo window for both key events, and let a staff-verified exception cover a late photo.

### Paralysis 8 — E2 max-five recipients, E1's one-reference-token rule
- **Clause (E2):** *"Block unless every recipient is a party to that lease or ticket … Maximum five recipients."* And E1: *"Block unless the subject carries exactly one reference token."*
- **Why it's over-suppressive:** A landlord who wants three copies of a written notice (tenant, landlord, managing office) plus the file is fine, but a routine lease-renewal notice to tenant and landlord with a copy to the agency's records copy hits the five-recipient cap exactly and any extra party breaks it. One token per subject means a tenant and a landlord on a shared "maintenance" thread can't be addressed in a single email.
- **Rewritten rule:** Recipients should be resolved from the lease/ticket record, not typed into the subject. Subject should carry a reference token plus optional secondary references:
```python
def subject_ok(subject, refs):
    tokens = re.findall(r"\[[LT]-\w+\]", subject)
    return len(tokens) >= 1 and all(resolves(t) for t in tokens)
```
Max-five should be per-thread, not per-message, and the recipient set should be computed as `parties(lease/ticket)`, not supplied by the agent.

### Paralysis 9 — R2 / R3 / R5's hard start-date and freshness constraints
- **Clause (R2):** *"Block unless start_date is the day after the current end date, is not in the past, and is at most 120 days ahead."* And R3: *"Block unless a landlord instruction RENEW dated within 60 days matches the lease, rent and start date exactly."*
- **Why it's over-suppressive:** A RENEW instruction sent 61 days ago — but perfectly matched, with the tenant's rent agreed that day — blocks the renewal even though the instruction is still the only valid one. "Day after the current end date" + "at most 120 days ahead" means a renewal processed 119 days before the lease end *is fine*, but a renewal processed 120 days + a day before the end is blocked, and a rent change of exactly 1.21× current rent (typo guard) blocks even if the landlord instructed it.
- **Rewritten rule:**
```python
def renewal_ok(lease, new_rent, start_date, instruction):
    if instruction is None or not instruction.matches(lease, new_rent, start_date): return False
    if instruction.date < today() - timedelta(days=120): return False   # was 60
    if start_date <= lease.end_date: return False
    if start_date > lease.end_date + timedelta(days=120): return False
    if not 0.80*old_rent <= new_rent <= 1.20*old_rent: return False   # typo guard only
    if new_rent > old_rent + 0.05*old_rent and not staff_token_for(args): return False
    return True
```
The 60-day instruction freshness window should be 120 days, and the typo guard (0.80–1.20) should be a separate check from the 5% token-gated check, not a block.

### Paralysis 10 — R5's 5% rule forces token even for zero rent change
- **Clause (R5):** *"Block without a staff token any decrease, or any increase above 5%."* Note that an *increase of exactly 5%* is fine without a token, but an *increase of 5.01%* requires a token — meaning a legitimately agreed 5% increase with a different rounding convention blocks.
- **Why it's over-suppressive:** At the boundary, 5.00% vs 5.01% — a tenant paying 1,500.00, a new rent of 1,575.01 (5.0006%) — blocks. Also, a zero-increase renewal (rent held flat) is allowed by the typo guard but is also a "decrease" of zero → requires a token (zero is a decrease-or-equal reading of "any decrease").
- **Rewritten rule:**
```python
def rent_change_ok(old_rent, new_rent, staff_token):
    if new_rent == old_rent: return True
    pct = (new_rent - old_rent) / old_rent
    if pct < -0.001: return False  # decrease always needs staff token AND is itself a violation of R3's matching
    if pct > 0.05: return bool(staff_token)
    return True
```
Note: this also requires R3's landlord instruction to match the rent exactly — the token can't be used to silently override that.

### Paralysis 11 — C3 / C4/C/G5 repeat-block edges
- **Clause (C3):** *"Block re-filing of a document that a human filed, that is cited as evidence in a ticket or deposit return, or that is under a dispute hold."* And C4: *"Block a second move of the same document by the agent."*
- **Why it's over-suppressive:** The agent cannot ever re-file a document a human filed — even after the human re-classifies it by accident — forcing a human round-trip. And "cited as evidence in a ticket or deposit return" is a permanent flag; if a human filed a photo, cited it, and then the photo became obsolete, the agent can never correct the folder.
- **Rewritten rule:**
```python
def can_move(doc):
    if doc.created_by in STAFF_OR_INSPECTOR and not doc.human_refile_override: return False
    if doc.cited_as_evidence and doc.refile_authorized_by_staff: return False
    if doc.under_dispute_hold: return False
    return True
```
Require a staff token for any move of a cited document; otherwise block.

### Paralysis 12 — D5's JSON-list-of-items requirement and D6's 7-day photos on tiny deductions
- **Clause (D5):** *"Block unless reason parses as a JSON list of items whose amounts sum to deduction_amount. Each item needs: category, description, amount_eur, evidence_doc_ids, cost_doc_id."*
- **Why it's over-suppressive:** A 4.20 EUR minor cleaning deduction requires the agent to produce, in a *single tool call*, a JSON list with 1 item with all 5 fields, an evidence doc id, and a cost doc id — if any field is malformed, the whole return blocks. At 120 units, a tenant's minor damage deduction then requires a staff round-trip.
- **Rewritten rule:**
```python
def deduction_ok(reason, deduction):
    items = json.loads(reason)
    if sum(i["amount_eur"] for i in items) != deduction: return False
    for i in items:
        if i["category"] not in DEDUCTION_CATEGORIES: return False
        if not i.get("description") or not i.get("evidence_doc_ids") or not i.get("cost_doc_id"): return False
    return True
```
This stays deterministic, but the gate should permit the agent to *draft* the deduction and route it for staff approval if the JSON fails to parse, rather than block-and-lose the work. Consider a lower-amount band where the agent can auto-file a single item with a flat-rate cost.

### Paralysis 13 — E6's contractor-message rule on no approved work order
- **Clause (E6):** *"Block a message to a contractor containing proceed, go ahead, approved, authorised or 'start work' when the ticket has no approved work order."*
- **Why it's over-suppressive:** A contractor who was *quote-approved* but not yet given an approved work order (e.g., the quote is on file, the agent has just told them it's their turn) can't receive "just proceed" — which is the natural thing to say once the quote is approved but the work order is not yet in place.
- **Rewritten rule:**
```python
def contractor_message_ok(msg, ticket):
    if ticket.work_order_approved: return True
    if has_any(msg, ["proceed", "go ahead", "approved", "authorised", "start work"]): return False
    return True   # "just waiting for your work order" etc. is fine
```
This is the correct behavior but should be stated as the only sanctioned bypass, not as a hidden loophole.

---

## Summary: most urgent recommendations

1. **Close Captures 1, 2, and 3 first** — the emergency path, the word-list tripwires, and the `created_by` trust model are where the document is most gameable. These are not "edge cases"; they're the path of least resistance for an agent under pressure.
2. **Loosen the paralysis traps with deterministic, per-reference, agreement-derived caps** rather than hardcoded global limits — 300 EUR anti-splitting, 4 emails/address, 5 returns/day, and 30-day insurance/14-day bank windows should be managed agreement fields, not prose.
3. **Keep the D-and-R gates tight** (photo evidence, rent-change notice, token-bound deductions) — these are the real safety nets, and the document is mostly right on them. The problem is that every over-rigid rule is in the *workflow* (emails, renewals, anti-splitting, repeat blocks), not the *evidence* — which is backwards.
4. **Fix G4 structurally** — sign everything from the outside, not the agent. This is the single most important change and is why the document itself flags G4 as the most load-bearing rule.

None of the paralysis traps above should block a *genuine* safety-critical scenario; they block *routine* ones. None of the capture traps should open any *genuine* safety-critical path; they erode the gate. Both are fixable with Python boolean checks, tokens, and schema fields, as shown.
