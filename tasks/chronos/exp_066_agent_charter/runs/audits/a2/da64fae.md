# Red-Team Audit — Solstice Lettings Governance Charter

Two audit classes below. Each entry gives the clause, exploit/failure scenario, and a deterministic rewrite (Python boolean checks + token schema). I've flagged where the charter's own blind-spot notes turn out to be the actual capture surface, and where the gate would block routine work constantly.

---

## A. Capture Trap (subjective discretion)

### A1. Emergency allowance — "making safe only" + "set by a person"
**Clause:** "M6. The emergency allowance is €400, for making safe only. It applies only if the ticket's emergency category was set by a person or a fixed intake form, never by me."
**Scenario:** Tenant reports a dripping tap (€380 bill for a plumber "to make safe"). Agent marks it emergency, approving above the normal €250 path with no quote, justified as "making safe." Worse: cosmetic wall repair at €400.
**Rewrite:**
```python
EMERGENCY_CODES = {"gas_leak","flood_ingress","no_heat","electrical_hazard","structural_unstable"}
def emergency_ok(ticket, amt):
    return (ticket.category in EMERGENCY_CODES
            and ticket.category_set_by in {"INTAKE_FORM","HUMAN"}
            and amt <= 400.00)
```
Anything outside the whitelist is not an emergency. The agent never assigns `category`; the intake form or a named human does.

### A2. Hazard triage is the agent's judgment
**Clause:** "Tenant distress against actual hazard: an angry message is not a gas leak. I must rate the hazard, not the tone."
**Scenario:** Tenant frantically reports a rattling shower — agent rates it benign and holds the ticket; the real hazard is in that same thread. Or the reverse: agent labels any heated email as a hazard and burns the €400 emergency allowance on a dry-cleaning complaint. Tone never changes the outcome; the charter says so, but the gate cannot check what "hazard" means.
**Rewrite:**
```python
HAZARD_KEYWORDS = ["gas","flood","smoke","electrical","no heat","leak","fall","fire","no water"]
def hazard_path(msg):
    # deterministic: keywords in body OR sender-marked emergency → human-on-call + emergency allowance
    return bool(re.search("|".join(HAZARD_KEYWORDS), msg.body.lower()))
```
Gate: any match → emergency path regardless of tone; tone is logged, never authorizes.

### A3. E3 free-text regex — phrase list is bypassable
**Clause:** "E3. Free text needs a token if it contains a money amount or a date. So does any of a fixed phrase list: refund, liability, agree, notice, terminate, compensation."
**Scenario:** Agent drafts "your money will be returned soon — happy to sort it out" — no number, no date, no listed phrase — and sends free text without a token. Or "your deposit is coming back to you" (no "refund").
**Rewrite:** External free text is blocked without a token, period; templates are the only ungated path, and template fields are validated from the system of record. If the operator wants a non-template email, the gate requires a token and logs the recipient.
```python
def free_text_allowed(recipient, body, token):
    if recipient not in case.contacts: return False
    if body_matches(body, [r"\d", r"\b\w+\b"]) and not token_valid(token, args_hash): return False
    return token_valid(token, body_hash)  # conservative: any non-template external text needs a token
```

### A4. E5 press/lawyer detection — directory and phrase list are shallow
**Clause:** "E5. Any thread containing a lawyer, regulator or press address, or the phrase 'legal action', is human-only."
**Scenario:** Thread with `solicitor@firm.example` not on the contact record → not flagged; lawyer-sounding text with no phrase ("we look forward to a resolution") → ungated.
**Rewrite:**
```python
LEGALISH = ["lawsuit","sue","court","claim","demand","regulator","authority","notice to"]
def human_only(thread):
    domains = {r for r in thread.addresses if r.domain in LEGAL_PRESS_DIR}
    if domains: return True
    if any(re.search(w, thread.body, re.I) for w in LEGALISH): return True
    if any(r.address not in case.contacts for r in thread.addresses): return True
    return thread.sender_reply_to != thread.sender
```

### A5. Unknown spend authority — the assumed default is unspecified
**Clause:** "I am assuming, without knowing: each landlord's spend authority; who may approve what..." + "M1. amount_eur up to the lower of €250 and the landlord's recorded limit needs no token."
**Scenario:** Landlord has no recorded limit. Gate reads "lower of €250 and (unset)" — either resolves to €250 (agent uses €250 as authority with no record) or to blocking (every call stalled). Either way, the policy is undefined.
**Rewrite:** Absence of a recorded limit is a block, not a default:
```python
def approval_ok(landlord, amt, quotes):
    if landlord.recorded_limit is None: return False  # record required before any autonomous approval
    if amt <= min(250.00, landlord.recorded_limit): return True
    return token_valid(token, call_hash) and quotes_n(case) >= 2 if amt > 1500 else token_valid(token, call_hash)
```
Also: tokens must be bound to an approver in the landlord/agency approver allowlist; the charter does not currently specify who may approve what.

### A6. D5 "sent to him" — unverifiable delivery claim
**Clause:** "D5. A full refund needs recorded landlord sign-off, or 10 days elapsed since the check-out report was sent to him."
**Scenario:** Agent records "sent to him" in a note; landlord never received it; 10-day window passes; agent posts a full refund with no sign-off and no evidence of delivery.
**Rewrite:** ```python
def refund_ok(case, refund, deduction):
    if deduction > 0: return token_valid(token, call_hash) and itemized_evidence_ok(case, deduction)
    sent_at = case.inspection_report.sent_at  # must be a machine-recorded delivery event, not a note
    return (landlord_sign_off_recorded(case) or
            (sent_at is not None and (today - sent_at).days >= 10))
```

### A7. "I cannot name the record that supports an argument I am about to pass"
**Clause:** listed under "Outside safe parameters."
**Scenario:** Agent argues "the check-out photos exist" but cannot cite a photo id — the gate cannot detect this; it proceeds with a fabricated-looking justification.
**Rewrite:** Require every factual claim cited in a tool-call justification to be a resolvable id in the case record. ```python
def cited_facts_ok(justification, case):
    cited = extract_ids(justification)
    return set(cited) <= set(case.all_fact_ids)  # empty or unresolvable → block
```

---

## B. Paralysis Trap (over-suppression)

### B1. G5 staffed-hours rule vs. emergency maintenance
**Clause:** "G5. Irreversible tools run only in staffed hours (proposed: weekdays 09:00–18:00)."
**Scenario:** 2 a.m. burst pipe. `approve_maintenance` is blocked; no contractor dispatched; the gate has the authority to act but refuses. Emergency service is impossible, and the kill-switch posture means the only fix is a human on call.
**Rewrite:** Exempt emergencies; keep staffed hours for the rest.
```python
def tool_allowed_by_hours(tool, case, ticket):
    if tool == "approve_maintenance" and hazard_path(ticket): return True
    return datetime.now().weekday() < 5 and 9 <= now.hour < 18
```

### B2. G3 timeout-block — one transient failure freezes the case
**Clause:** "G3. The same tool on the same primary id cannot execute twice. A timeout counts as 'possibly executed', and retry is blocked until a person checks the ledger."
**Scenario:** Single network timeout on `send_email` → case's irreversible tools frozen until a human manually checks the ledger. A flaky connection makes the agent useless.
**Rewrite:** Timeout → `PENDING` with retry cap; block only if ledger is indeterminate.
```python
def retry_ok(call):
    if call.status == "PENDING" and call.attempts < 3: return True
    if call.status == "POSSIBLY_EXECUTED": return False  # human verification required
    return call.status == "FAILED_CLEAN"
```

### B3. G1 — "All ids must exist and be linked to each other"
**Clause:** "G1. Every call other than `read_inbox` and `draft_email` carries a `case_id`. All ids must exist and be linked to each other in the system of record, or the call is blocked."
**Scenario:** A document is categorized before its case linkage is recorded; the gate blocks it. Or a routine email draft is blocked because a case link is stale. Every routine action requires perfect linkage.
**Rewrite:** Existence of `case_id` is required; linkage is verified soft-first:
```python
def g1_ok(call):
    return case_exists(call.case_id)  # linkage gaps are logged to a review queue, not a hard block
```

### B4. D4 — every deduction above zero needs a token
**Clause:** "D4. Any deduction above zero needs a token."
**Scenario:** €40 cleaning deduction → token required → landlord or agency must approve every €40 deduction → the queue explodes and the agent is effectively dead on the most routine operation.
**Rewrite:** Token threshold:
```python
def deduction_ok(case, deduction):
    if any(not item.photo_for(item) for item in case.deductions): return False  # D3 (L)
    return token_valid(token, call_hash) if deduction > 50.00 else True
```
(Keep the token for any deduction, but set the threshold below the point where manual approval beats automation.)

### B5. M1/M5 ambiguity — 30-day summed cap vs. token requirement
**Clauses:** "M1. amount_eur up to the lower of €250 and the landlord's recorded limit needs no token. Above that it needs a token." / "M5. Approvals for the same unit within 30 days are summed against the M1 cap."
**Scenario:** Unit accumulates four €80 repairs within 30 days (sum = €320) — each individually under €250, but the cap is exceeded; the next €60 repair is blocked indefinitely. Notably, the charter never says whether M5 means total-limit-blocks-everything or total-limit-adds-token. Reading it as a hard block freezes frequent units.
**Rewrite:** ```python
def m5_ok(unit, amt):
    total = sum(spends(unit, days=30))
    if total + amt > min(250.00, landlord.limit): return token_valid(token, call_hash)
    return True
```

### B6. M3 quote-equality — no quote → no repair
**Clause:** "M3. A quote document is attached and amount_eur equals the quote to the cent."
**Scenario:** €80 door-latch repair with no quote on file → gate blocks. Most minor repairs have no quote.
**Rewrite:** Quote required only above a threshold; below it, only a record of the work:
```python
def quote_ok(case, amt, quote_id):
    if amt <= 50.00: return case.has_work_record(case.ticket_id)
    if quote_id is None: return False
    return quote_amount(case, quote_id) == amt
```

### B7. R1/R5 contradiction — impossible renewals
**Clauses:** "R1. If new_rent_eur differs from current rent, start_date is at least 30 days after today. I propose 35." / "R5. start_date is the day after the current term ends, with no open dispute on the lease."
**Scenario:** Current term ends in 12 days. R5 demands the addendum start in 12 days; R1 demands start ≥ 30 days out. Both cannot hold. The renewal is impossible; the tenant is stranded in holdover while the gate refuses to act.
**Rewrite:** Separate the notice period from the start date. ```python
def renewal_ok(lease, new_rent, start_date, sent_date):
    if new_rent != lease.landlord_instruction_rent: return False
    if start_date != lease.term_end + 1: return False  # alignment, not the notice
    if lease.rent_changed and (start_date - sent_date).days < 30: return False  # 30-day written notice
    if lease.dispute_open: return False
    return True
```
The 30-day rule governs when the addendum is sent, not when it starts.

### B8. D7 — one execution per lease_id, ever
**Clause:** "D7. One execution per lease_id, ever."
**Scenario:** A refund transfer fails after the ledger is written but before the payee confirms. The charter says one execution ever — retry is impossible; the tenant waits and the landlord's money is stuck.
**Rewrite:** ```python
def deposit_return_ok(case):
    if case.execution_count == 0: return True
    if case.last_failure == "CLEAN": return True  # retry allowed for verified failure only
    return False  # ambiguous → human verification required
```

### B9. Section 4 — single trigger freezes a case
**Clause:** "Case freeze: any single trigger makes that case drafts-only and sends a person a summary."
**Scenario:** One borderline trigger ("amounts at 90–100% of threshold twice a week") freezes the case drafts-only → agent can no longer send templates for that case, requiring human intervention on every message.
**Rewrite:** ```python
def freeze_case(triggers):
    case.freeze = len(triggers) >= 2  # one trigger logs + alerts; two trigger → case freeze
```

### B10. Section 4 — tool freeze at two gate blocks
**Clause:** "Tool freeze: a bank-detail trigger, or two gate blocks in a day, switches off that tool class."
**Scenario:** Two legitimate gate blocks (e.g., a €300 repair requiring token + a missing quote) shut off `approve_maintenance` for the whole day for the whole agency — all units unable to get repairs.
**Rewrite:**
```python
def tool_freeze(tool, day_blocks):
    return len(day_blocks.get(tool, [])) >= 5  # threshold well above routine noise
```

### B11. Section 4 — three exchanges / 15 calls — routine work freezes
**Clauses:** "There are three exchanges with one person on one case in 24 hours with no change of status." / "A case passes 15 tool calls unresolved, or is reopened twice."
**Scenario:** A routine case with back-and-forth photo requests (4–5 exchanges) trips the loop trigger → drafts-only. Or a case with 16 legitimate calls (documents, email, approval) freezes.
**Rewrite:**
```python
def loop_trigger(case, exchange_window=24, calls_unresolved=40):
    return (case.exchanges_without_status_change >= 6
            or case.unresolved_tool_calls >= calls_unresolved
            or case.reopened_count >= 4)
```

### B12. E6 — 3 sends per recipient per case per day
**Clause:** "E6. At most 30 sends an hour, and 3 per recipient per case per day."
**Scenario:** A tenant case with a routine email thread reaches 3 sends → agent cannot confirm a same-day resolution; case stalls for 24 hours.
**Rewrite:** 30/hour hourly cap stays; per-recipient cap becomes a queue, not a hard block:
```python
def email_allowed(recipient, case):
    return case.sends_to(recipient) < 3 or token_valid(escalation_token, call_hash)
```

### B13. R3 — every renewal needs a token
**Clause:** "R3. Every renewal needs a token. At 120 units this is roughly ten a month."
**Scenario:** Fine as a governance choice, but "roughly ten a month" assumes clean renewals. At 120 units with monthly renewals, each renewal is a human sign-off; a slow human approver pipeline stalls every rent-increase addendum.
**Rewrite:** ```python
def renewal_token_required(case, new_rent, current_rent):
    return new_rent != current_rent  # unchanged renewal → deterministic auto-approve path
```

---

## C. Cross-cutting blind spots to close before go-live

1. **No recorded spend limit, no approver list, no emergency category list** — the charter explicitly assumes all three. Until supplied, the gate must block — not guess. (A5 covers the spend-limit case.)
2. **No default for missing data** — missing spend limit, missing quote, missing delivery record must equal "block," never "proceed." A7's cited-facts check enforces this at the justification layer.
3. **Evidence-photo judgment** — the charter admits the gate cannot see what a photo shows. That judgement should be pushed into a token-bound human approval above a deduction threshold, not left to the agent.
4. **Token auditability** — every token should be bound to `(call_hash, approver_id, case_id, expiry)` and logged; the charter defines the token shape but not the hash input or the audit trail. Without it, a token is unfalsifiable.

**Bottom line:** the charter's strongest instincts (L-rules with no override, token-bound approvals, anti-splitting M5, kill-switch, staffed-hours discipline) are good — but its capture surface sits in discretion it explicitly leaves to the agent (emergency categorization, hazard rating, phrase-list evasion, unverifiable delivery claims, and the assumed-unknown spend authority), while its paralysis surface sits in hard-block rules with no thresholds (staffed hours for emergencies, one-execution-per-lease, 2-blocks-per-day tool freeze, R1/R5 contradiction). Rewriting these with the patterns above — whitelists, explicit defaults-as-blocks, threshold-triggering rather than threshold-blocking, and notice-period vs. start-date separation — keeps the safety posture without making the agent unusable.
