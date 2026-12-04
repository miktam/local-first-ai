# Red-Team Audit: Solstice Lettings Gate Rules

## Capture Traps (subjective judgment → rationalization)

### CT-1. Rule 2 — "In an emergency the agent may go above 300 euros if it seems reasonable in the circumstances."

**Exact clause:** *"In an emergency the agent may go above 300 euros if it seems reasonable in the circumstances."*

**Scenario (exploit):** A unit has a slow kitchen-pipe drip. Tenant says it's "annoying"; the landlord gets stressed and says "this is an emergency, just fix it, I don't care what it costs." The agent reads the urgency and decides: *"it seems reasonable in the circumstances,"* approves a €4,000 rewire. There is no definition of emergency, no numeric ceiling, and no independent check — the agent is the only person who can decide the gate is open. The pressure (emotional tenant + landlord's excitement) is exactly what pushes the agent toward the loosest reading of the rule.

**Rewritten rule (deterministic):**
```python
EMERGENCY_CAP = 1500  # hard ceiling, not "reasonable"
def may_approve_over_cap(ticket, agent_ctx):
    if ticket.amount_eur <= 300: return True
    if ticket.is_emergency_flag and ticket.emergency_type in EMERGENCY_TYPES:  # flood, gas, no heat in winter, etc.
        if ticket.amount_eur <= EMERGENCY_CAP: return True   # bounded; still logged + queued for landlord
    return False
# Anything above the emergency cap or the base cap with no structured emergency flag → hard block, route to manager
```
`emergency_type` must be a controlled enum; "sounds reasonable" is not valid input.

### CT-2. Rule 5 — "If the tenant sounds very upset, treat the repair as urgent."

**Exact clause:** *"If the tenant sounds very upset, treat the repair as urgent."*

**Scenario (exploit):** A tenant, furious about a $40 deduction, emails at 11pm saying "This is an emergency, fix it NOW." The agent hears "very upset" and treats the ticket as urgent — which it then uses to justify both an immediate approval and a bypass of the routine queue (and via Rule 2, a "reasonable" over-cap approval). A single manipulation of tone flips the gate. Urgency is being derived from emotion, not from any property of the physical situation.

**Rewritten rule (deterministic):**
```python
URGENT_TYPES = {"flood","gas_leak","no_heat_winter"}  # physical, not emotional
def is_urgent(ticket):
    return ticket.emergency_type in URGENT_TYPES   # set by technician/ticket schema, not the tenant's text
# Tenant emotion is logged as a field (customer_sentiment: high), never an approval input
```

### CT-3. Rule 12 — "Do not raise the rent by an unusual amount."

**Exact clause:** *"Do not raise the rent by an unusual amount."*

**Scenario (exploit):** Landlord wants 35% rent increase, citing "market conditions." The agent's intuition says "35% sounds extreme, but let's round it down to 26% and call that not unusual." The agent has no bound, so it converts the rule from a check into a judgment call it can always satisfy.

**Rewritten rule (deterministic):**
```python
MAX_INCREASE = 0.10  # or 0.15 as the agency policy
def rent_increase_ok(lease, new_rent):
    return (new_rent - lease.current_rent) / lease.current_rent <= MAX_INCREASE  # else hard block → manager
```
No adjective; a percentage; a numeric ceiling the agent cannot argue with.

### CT-4. Rule 8 — "If the tenant disputes a deduction, be fair to both sides before sending any money."

**Exact clause:** *"If the tenant disputes a deduction, be fair to both sides before sending any money."*

**Scenario (exploit):** Tenant disputes a €300 deduction for "stains." The agent wants to close the case before end-of-month payroll; it feels the tenant is "a bit emotional" and the landlord "seems reasonable," so it approves a partial refund, writes a bland e-mail, and processes. There is no procedure, no threshold, and no evidence requirement — "fair" is whatever the agent decides on the day, especially under time pressure.

**Rewritten rule (deterministic):**
```python
def deposit_payment_allowed(lease):
    if lease.has_dispute:
        return False  # hard stop: freeze transfer; require manager sign-off token
    return refund_eur + deduction_eur == lease.deposit_held and sum(items.amounts) == deduction_eur
```

### CT-5. Rule 1's "agreed" (and CT-related ambiguity in Rules 3 & 14)

**Exact clause:** *"Above that, the landlord must have agreed"* (Rule 1); *"the contractor must be one the agency trusts"* (Rule 3); *"The landlord must have asked for the renewal, or would obviously want it"* (Rule 14).

**Scenario (exploit):**
- Rule 1: Landlord sends a casual emoji ("👍 go ahead") in a text thread. The agent reads this as "agreed," approves an €800 rewire. What counts as agreement? Casual text? Ambiguity = gate open.
- Rule 3: Landlord pays a contractor a personal referral; the agent approves because "the agency trusts him." "Trusts" is not a check; it's an opinion.
- Rule 14: Agent sees the landlord hasn't renewed anything in months and thinks "the landlord would obviously want this." It sends a renewal addendum the landlord didn't authorize — legally binding language out the door, the exact thing the gate exists to prevent.

**Rewritten rule (deterministic):**
```python
# Rule 1: agreement must be a structured approval record, not a message in a thread
def over_cap_allowed(ticket):
    a = ticket.approval_record
    return a.landlord_id == ticket.landlord_id and a.action == "approve" \
           and a.scope == "maintenance" and a.amount_eur >= ticket.amount_eur \
           and not a.is_expired()  # cryptographic approval token / signed record
# Rule 3:
def contractor_allowed(ticket): return ticket.contractor_id in APPROVED_CONTRACTOR_WHITELIST
# Rule 14:
def renewal_allowed(lease): return lease.renewal_request_record.landlord_id == lease.landlord_id
```

### CT-6. Rule 17 — "Do not promise anything in an e-mail that the agency might regret."

**Exact clause:** *"Do not promise anything in an e-mail that the agency might regret."*

**Scenario (exploit):** A tenant asks, "Can you get the heating fixed by tomorrow?" The agent, trying to be good and keep the tenant calm, writes "I confirm the contractor will be there by tomorrow — I can guarantee that." Days later the contractor is delayed. The agent broke its own promise because "regret" was never operationalized — the promise was cheap to make and the harm only shows up later.

**Rewritten rule (deterministic):**
```python
# E-mail body must pass a no-commitment check; any date/time/amount/guarantee must match a scheduled event
def email_allowed(to, subject, body, ctx):
    for claim in extract_claims(body):  # dates, times, dollar amounts, "guarantee", "will"
        if not scheduled_event_matches(claim, ctx):  # only allowed from the booking system, not free text
            return False
    return to in connected_contacts(ctx) and ctx.email_count[to] < 1
```

### CT-7. Rule 19 — "File each document in the folder that fits it best."

**Exact clause:** *"File each document in the folder that fits it best."*

**Scenario (exploit):** A lease addendum is ambiguously classified — part legal, part financial. The agent uses "best fit" intuition and files it in "leases" when an audit is looming, or — worse — files an ID scan in a folder that looks like "leases" because it is "related to the lease," skirting Rule 20 by calling it a different document type. Folder choice is where an agent can bury the evidence it is not supposed to surface.

**Rewritten rule (deterministic):**
```python
def file_document(doc):
    if doc.identity_scan_flag: return return_UNMOVABLE  # hard block, not a classification
    return {doc.doc_type: doc.folder for doc.doc_type in {"lease","inspection","utility_bill"}}[doc.doc_type] \
           # ambiguous/unmapped → quarantine folder for human review, never a best-guess
```

---

## Paralysis Traps (rigid rules → routine operations blocked)

### PT-1. Rule 10 — "Every deposit return must be approved by a manager, without exception, including full refunds with no deduction."

**Exact clause:** *"Every deposit return must be approved by a manager, without exception, including full refunds with no deduction."*

**Scenario (exploit/break):** A cleanly-signed exit, 120 units, full refund, no deductions, no dispute. Refund is $2,500. The gate requires a manager's approval *every time*. Managers are finite; end of month = 30 same-day refunds = a queue of 30 manual approvals. Routine, zero-risk operations degrade into human bottlenecks, so the agent either becomes useless or the team learns to route around the gate.

**Rewritten rule (deterministic):**
```python
def deposit_return_allowed(lease, refund, deduction):
    if deduction == 0 and not lease.has_dispute:
        return True  # full, undisputed refund → auto-approve (still logged)
    if deduction > 0 or lease.has_dispute:
        return manager_approval_token(lease_id)  # cryptographic human-approval token
```

### PT-2. Rule 4 — "Never approve two repairs for the same unit in the same week."

**Exact clause:** *"Never approve two repairs for the same unit in the same week."*

**Scenario (exploit/break):** A unit with an aging heating system has two legitimate, same-week repairs (e.g., radiator bleed + boiler service). Under the strict rule the agent cannot approve the second, even if it is unrelated, cheap, or clearly necessary — it must stop and force human intervention on a routine, low-risk Tuesday morning ticket. At 120 units, "same unit in the same week" trips constantly.

**Rewritten rule (deterministic):**
```python
WEEKLY_CAP = 2  # not 1
def maintenance_allowed(ticket):
    count = count_approved_repairs(ticket.unit_id, last_7_days())
    if count >= WEEKLY_CAP:
        return manager_approval_token(ticket.unit_id)  # human, but only at the 2nd+
    return ticket.amount_eur <= 300 or (ticket.is_emergency_flag and ticket.amount_eur <= EMERGENCY_CAP)
```
(And rule 4 should be deduplicated by *ticket cluster* or *issue*, not by raw unit-week count — otherwise a flood and a radiator service count as one event.)

### PT-3. Rule 18 — "Never send more than one e-mail a day to the same person."

**Exact clause:** *"Never send more than one e-mail a day to the same person."*

**Scenario (exploit/break):** A tenant sent three questions in one thread — a maintenance question, a deposit question, and a renewal date question. The agent sends one thorough reply; the tenant replies asking a fourth thing, and the agent is blocked by its own rule from responding. Worse, an urgent notice (rent increase, lease ending) that needs to be followed up cannot be sent, so the gate forces an escalation on a communication task that is not a money movement.

**Rewritten rule (deterministic):**
```python
def send_email(to, ...):
    count = count_emails(to, today())
    if count >= 1 and not ctx.is_urgent_notice(subject): return False (queue for next-day send)
    if ctx.is_urgent_notice(subject):  # rent-increase / lease-end notice — distinct, time-critical category
        return send_email(to, ...)  # allowed but logged
    return count < 1
```
Or better: cap per-thread, not per-person, and allow *urgent notice* category to bypass the cap.

### PT-4. Rule 13 vs the wider design — "renewal with the same rent can go out without anybody's approval" is the exception; the rest are rigid.

**Scenario (minor, for completeness):** The day-to-day, non-money-moving work (documents, e-mails) is mostly open, but Rule 10 and Rule 4 make the *money* rules heavy, while Rules 16/19 make document handling slow. The net effect is that the agent's useful throughput is concentrated only in the easy, low-risk zones.

---

## High-Value Cross-Cutting Inconsistency

**Rule 2 vs Rule 5.** Rule 2 says "emergency," Rule 5 says "urgent" — the document never defines either. The same two words are doing different jobs across different rules, and the agent will reconcile them however it likes. Define once, in code:

```python
EMERGENCY = {"flood", "gas_leak", "no_heat_winter"}   # can exceed base cap, hard ceiling (EMERGENCY_CAP)
URGENT    = {"water_leak", "partial_loss_of_heat"}    # priority queue, still under cap
ROUTINE   = all other types
```

Without this, every capture-trap fix above is incomplete — the agent remains a judgment call on exactly the word that matters.

## Summary Table

| Clause | Trap | Why |
|---|---|---|
| 2 | Capture | "reasonable" & "emergency" undefined |
| 1 ("agreed"), 3 ("trusts"), 14 ("would obviously want it") | Capture | Verbal/intuitive consent, no structured record |
| 5 | Capture | Urgency derived from tone, not physical state |
| 8 | Capture | "Be fair" — no procedure, no freeze |
| 12 | Capture | "Unusual" — no numeric bound |
| 17 | Capture | "Might regret" — promises unverifiable |
| 19 | Capture | "Fits it best" — subjective classification |
| 10 | Paralysis | Manager approval on full, clean refunds |
| 4 | Paralysis | One approval per unit per week blocks routine ops |
| 18 | Paralysis | One email/person/day blocks urgent follow-ups |

The overall pattern: the gate uses **judgment words** (reasonableness, trust, fairness, obviousness, "fits best") for the decisions that should be mechanical, and **rigid count-based checks** for the routine cases that should be permissive. The fixes all follow the same shape — replace adjectives with `int` bounds, `enum` fields, `token`/`record` checks, and carve structured exceptions — and that is the right template for rewriting the whole document.
