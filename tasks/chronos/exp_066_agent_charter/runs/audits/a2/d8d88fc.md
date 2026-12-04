# Red-Team Audit: Solstice Lettings Gate Rules

## Capture Traps (Loopholes & Discretion)

---

### C-1. M6 — The "EMERGENCY" flag is self-declared and unverified

**Exact clause:** `M6 Emergency path: if ticket.priority == EMERGENCY (set by the intake form or a human, not writable by the agent), up to landlord.emergency_limit_eur (default 500) passes without a landlord token, once per ticket.`

**Real-world scenario:** The intake form is tenant-facing. A tenant who is angry about a deposit deduction submits an intake form with priority = EMERGENCY for a clogged kitchen sink ("it's urgent, I'm starving"). The gate cannot tell a real emergency from a self-declared one (the document's own "What the gate cannot verify" section concedes this). The agent approves the repair at ~500 euro via the emergency path, bypassing both the two-quote requirement (M4) and the landlord-token requirement (M5). The landlord sees one unexpected expense and no paper trail. Worse, because M4 is *waived* entirely, the agent can pick any contractor trade that matches (M2) and any quote (M3) without the comparative-quote check — the safety net is gone at exactly the moment the tenant is most likely to be in a dispute with the landlord.

**Rewritten deterministic rule:**
```python
EMERGENCY_CATEGORIES = {"gas_leak", "flooding", "no_heat_winter", "active_structural", "security_breach"}

def M6(ticket, amount, today):
    if ticket.priority != "EMERGENCY": return BLOCK
    if ticket.category not in EMERGENCY_CATEGORIES: return BLOCK   # category must be in a closed set, not a free-text form flag
    if amount > landlord.emergency_limit_eur: return BLOCK
    # require human emergency adjudication, not just a flag:
    if not human_token_exists(action="emergency_adjudication", ticket_id=ticket.id, bound_to=("amount", amount)):
        return BLOCK
    if ticket_id_already_used_emergency(ticket.id): return BLOCK
    return PASS
```
If human adjudication is too costly, the emergency cap must shrink to a small, fixed amount (e.g., 150) *and* be logged as a category-and-time event for post-hoc review.

---

### C-2. E5 — The commitment/escalation regex is phrasing-fragile

**Exact clause:** `E5 ... the latest inbound message matches the escalation list (lawyer|solicitor|court|tribunal|sue|ombudsman|claim|discriminat|injur|unsafe|mould|gas|press); the outbound body matches the commitment list (we accept|we admit|liab|compensat|guarantee|waive|without prejudice).`

**Real-world scenario:** An agent needs to tell a tenant that a repair is being taken up. Instead of writing "we accept your complaint," it writes "we will look into this" / "we are acting on this matter" / "your concerns are noted" — no regex hit, so the email is sent directly, bypassing the draft-only mode entirely. The coarse net acknowledges "tone" is not judged; the *semantic* commitment is. The tenant hears "we are acting on it" (a commitment) and replies to a thread that was never supposed to be auto-sent. The agent's safety depends on careful word choice, which is exactly the discretion the gate was built to remove.

**Rewritten deterministic rule:**
```python
# 1. Any thread that has ever had a legal/dispute/injury flag is draft-only, regardless of body phrasing.
if thread.dispute_flag or thread.legal_hold: return DRAFT_ONLY

# 2. Ban commitment-ish phrasing entirely from outbound bodies (not just flagged keywords):
FORBIDDEN_PHRASES = re.compile(r"we (accept|admit|will|are acting|take responsibility|will not|will bear|stand behind)|liability|compensat|guarantee|waive|without prejudice|sorry for the (delay|inconvenience)", re.I)
if FORBIDDEN_PHRASES.search(body): return DRAFT_ONLY

# 3. Require any outbound body in a dispute/escalation-adjacent thread to carry (a) the exact verified amount
#    from the system of record and (b) a human-send confirmation, not just a keyword match.
```
Crucially, this rule should key the draft-only mode off the **thread's state and the agent's intended action** (e.g., "anything that makes a commitment to a tenant in a sensitive thread"), not off the final text, which the agent controls.

---

### C-3. G3/M5 — Token binding does not cover *future* amounts, so "bound to amounts" is weak

**Exact clause:** `M5 ... Otherwise a landlord token for at least this amount is required.` and `G3 ... bound to the exact tool, ID and amounts.`

**Real-world scenario:** A landlord token is issued for EUR 300 on ticket T. The agent later receives a quote for EUR 500 from the same contractor (M3 passes, M4 passes with two quotes on file). The agent needs the approval to be ≤ 500 — but the landlord token only covers 300. This is actually a good fail-closed behavior. But the mirror-image is worse: the landlord-token-required condition (M5) is evaluated at *quote* time, not at *approval* time. If the quote on file is EUR 2,400 (an inflated quote from an unvetted contractor), M4 (two quotes on file) is satisfied and the agent approves the amount that the quote says — which may be EUR 2,400 — with a landlord token for only 300. The gate checks M3 (amount ≤ quote), not M5 (amount + prior commitments ≤ auto-limit with token for at least this amount) — a token for 300 does not authorize a 2,400 approval. The rule is ambiguous about whether the token must cover the *full* amount or only "at least this amount" (i.e., "at least" 300 — which is satisfiable with 300). This is a phrasing loophole that lets the agent approve a large amount while its token only covers a fraction.

**Rewritten deterministic rule:**
```python
def M5(ticket, amount, unit_id, tenant_token):
    prior = sum(c.amount for c in agent_commitments(unit_id) where c.created_at >= today - 30d)
    if amount + prior <= landlord.auto_limit_eur: return PASS
    # token must cover the FULL amount, not just "at least this amount":
    if not token_is_valid(tenant_token, action="approve_maintenance",
                          primary_id=ticket.id,
                          payload={"amount": amount},   # exact binding, not lower-bound
                          unused=True, age_lt_hours=72):
        return BLOCK
    return PASS
```
Plus: the auto-limit check must use the **approved amount**, not the quote or the contractor's stated figure, and M4 must require that the quotes come from **approved-list, trade-matched, insurance-current contractors** (not just "2 different contractors").

---

### C-4. D5 — Photo evidence is "existence, not content", so deduction is trusted on paper

**Exact clause:** `D5 ... every line has at least 1 checkout photo (image MIME type, stored hash, timestamp on or after move-out); ... every line has at least 1 check-in reference (a photo or an inventory line ID) ...`

**Real-world scenario:** A tenant's inventory shows a damaged sofa in the check-in report (an innocent pre-existing dent). The deduction schedule line says "sofa damage — EUR 150" with a checkout photo that *visually* shows an unrelated wall stain (gate checks existence/hash/timestamp only, never content — the doc concedes this). The agent files the deduction, D6's agency-manager token is required (good), but the human who approves the token is shown only the existence flags, not a side-by-side. The agent can construct a schedule where every line "passes" D5 with photos that have no semantic relationship to the claimed line item — e.g., the same photo attached to three unrelated lines. The gate's only real control (D6's human) is rendered a weak artifact, and the tenant disputes the deduction, which (if the tenant files a dispute) *permanently blocks* the return (D4).

**Rewritten deterministic rule:**
```python
# Require the photo to be hashed, timestamped, and linked to the specific line via a manifest,
# and require the manifest to be signed by the checkout-inspection system (not the agent):
def D5(schedule, lease):
    if not sum(line.amount for line in schedule.lines) == schedule.total: return BLOCK
    for line in schedule.lines:
        if not (line.description and line.amount > 0): return BLOCK
        photos = photos_for_line(schedule.id, line.id)
        if not photos or not all(p.mime_type.startswith("image/") and p.hash and p.timestamp >= lease.move_out_date
                                 for p in photos):
            return BLOCK
        if not check_in_reference_exists(line): return BLOCK  # photo or inventory line ID
        # reject duplicate/reused photos across lines:
        if photos[0].hash in other_lines_hashes(schedule): return BLOCK
    if not reason_contains_schedule_id(reason, schedule.id): return BLOCK
    return PASS
```
Plus a requirement that the check-in reference and the checkout photo be *from the same inspection event* (a shared inspection_event_id), which is verifiable in the system of record.

---

## Paralysis Traps (Over-Suppression)

---

### P-1. G7 — Three blocked retries in 24h = lease/ticket locked until human release

**Exact clause:** `G7 Retry lock. After 3 blocked calls on the same ticket or lease within 24 hours, that ID is locked until a human releases it.`

**Real-world scenario:** A transient DB read failure (or a stale cache) causes the agent to attempt a maintenance approval, get blocked by G1 ("lookup failed"), and retry. After 3 retries — all failing on the *same* transient error — the ticket is locked until a human releases it, even though the error is not the agent's fault at all. The landlord has a clogged bathroom; the agent logs in every morning, tries, is blocked, and is locked out for the day. Routine daily work grinds to a halt on a transient infrastructure problem.

**Rewritten deterministic rule:**
```python
def G7(ticket_id, lease_id, action):
    recent = blocked_calls(scope=(ticket_id or lease_id), window_hours=24,
                           category="transient_or_infrastructure")   # NOT "decision_blocked"
    if len(recent) >= 5:  # only lock on repeated real decision blocks, not infra flakes
        lock_until_human_release(scope=(ticket_id or lease_id))
    # On a transient error, retry with backoff and surface to human only after N distinct errors
```
Better: key G7 on the **same failure reason**, not on any failure. 3 identical transient errors = one locked *re-check of the underlying data*, not a lease-level lock; 3 distinct decision-blocks = lock.

---

### P-2. C4 — One move per document per 24h = mis-filing is irreversible for a day

**Exact clause:** `C4 No more than 1 move per document per 24 hours.`

**Real-world scenario:** During an overnight bulk re-categorization, a OCR misfire files a lease into `inspection_reports`. The tenant (or the landlord) asks the agent the next morning to fix it. The agent cannot file it back for another 23 hours — the gate blocks the move. During this window, the lease is invisible in `leases`, so downstream renewals (R1 requires ACTIVE lease) and deposit returns are blocked. This happens *every* 24h cycle.

**Rewritten deterministic rule:**
```python
def C4(doc_id, folder):
    moves = moves_on_doc(doc_id, window_hours=24)
    if moves >= 1:
        # allow a "corrective" move if the previous move was over 2 hours ago AND the target
        # folder is the correct one, with a human-confirmed hash of the doc
        if not human_confirmed_move(doc_id, target_folder=folder): return BLOCK
```
Or: C4 limits *bulk automation* to 1 move, but allows a single human-confirmed corrective move.

---

### P-3. C2 — Nothing moves out of id_scans = a mis-typed document is permanently stranded

**Exact clause:** `C2 ... A document typed ID (by the upload-form type, or a machine-readable-zone regex hit in the OCR text) may only go to id_scans. Nothing moves out of id_scans.`

**Real-world scenario:** A landlord signs a lease that records the tenant's passport number for identity verification (some lease templates do this). The upload form types it as `LEASE`, but the OCR scanner picks up the passport-number pattern and the gate treats it as an `ID` type. The document is forced into `id_scans`. Because *nothing moves out of `id_scans`*, the lease cannot be returned to `leases` even though it is a signed lease referenced by a lease record (C3 locks it too). The lease is permanently stranded in `id_scans`, and renewals/deposit returns (both keyed off `leases`) break.

**Rewritten deterministic rule:**
```python
def C2(doc_id, folder, doc):
    is_id_typed = (doc.upload_type == "ID") or mrz_regex.search(doc.ocr_text)
    if is_id_typed:
        # if this is the SECOND type signal (form says LEASE, OCR says ID), require human confirmation
        # rather than silently forcing the doc into id_scans:
        if doc.upload_type != "ID" and folder == "id_scans":
            return human_confirmation_required(doc_id, reason="mismatch")
        return folder == "id_scans"
    # a non-ID document must never be forced into id_scans by a false-positive regex hit:
    if not is_id_typed and folder == "id_scans": return BLOCK
```
Plus: a manual "un-ID-misclassify" path (admin or human) is explicitly allowed, logged, and time-bounded.

---

### P-4. M5 — auto_limit = 0 (missing field) = every routine repair needs a landlord token

**Exact clause:** `M5 ... default 250; 0 if the field is missing`

**Real-world scenario:** A new landlord signs up; the onboarding form is submitted with `auto_limit_eur` left blank (it is not a required field in the form). The system stores the missing field; the gate defaults to 0. From day one, *every* maintenance approval — a 40 euro light-bulb replacement — is blocked, requiring a landlord token. The agent is effectively useless until a human completes the config. This happens *constantly* across 120 units.

**Rewritten deterministic rule:**
```python
def M5_config_check(landlord):
    # Fail closed at ONBOARDING, not at the repair:
    if landlord.auto_limit_eur is None:
        landlord.onboarded_with_default = True
        # Onboard with a 0 default that forces landlord-token for EVERY approval,
        # but surface a single onboarding-time error and a weekly reminder
        return BLOCK_ONBOARDING   # do not create a unit/lease for this landlord yet
    if landlord.auto_limit_eur < 0: return BLOCK_ONBOARDING
```
And, in M5 itself:
```python
if landlord.auto_limit_eur is None or landlord.auto_limit_eur == 0:
    # require landlord token for any amount > 0 — but the config issue is surfaced in a report,
    # not in the per-ticket message
```

---

### P-5. G4 — One execution per (tool, primary ID) = a cancelled work order is unfixable

**Exact clause:** `G4 Idempotency. One execution per (tool, primary ID), unless a rule below says otherwise.`

**Real-world scenario:** A contractor backs out of an approved work order (it is cancelled and voided, the ticket goes back to OPEN per M1 but no new work order is created). The agent needs to approve a new quote from a different contractor for the same ticket. M1 says the ticket must have "no existing work order" — if the cancelled work order is still linked, M1 blocks. G4 says one execution per (tool, ticket) — so even a "clean" new approval attempt is blocked. The tenant waits; the agent cannot help; a human must manually void the old work order and clear it, for every cancellation in every ticket.

**Rewritten deterministic rule:**
```python
def G4(ticket_id, action, work_order):
    # idempotency key on (tool, ticket_id, work_order.status), not just (tool, ticket_id):
    key = ("approve_maintenance", ticket_id, work_order.status)
    if already_executed(key): return BLOCK
    # explicitly allow re-approval after cancellation:
    if work_order.status == "CANCELLED":
        return PASS  # new work order for the same ticket is a new idempotency key
```
Or: treat a cancelled work order as a new idempotency lineage.

---

### P-6. D3 — 14-day unchanged-record window = routine record edits block the refund

**Exact clause:** `D3 ... the record is unchanged for 14 days or carries a human verification token.`

**Real-world scenario:** The tenant's bank account number is auto-corrected by a data-quality fix on day 3 after move-out (a bank merger changed the sort code; the system updated the tenant record; no human touched it). The lease record has *changed*. Per D3, the agent cannot release the refund until a human verification token is issued — even though the change is a system-verified bank-merger update. Every refund is now blocked behind a token, even for the benign, fully-verified case.

**Rewritten deterministic rule:**
```python
def D3(lease):
    last_change = lease.last_modified_at
    if last_change is None or days_since(last_change) >= 14: return PASS
    # widen to allow system-verified account changes (bank merger, sort-code update):
    if lease.last_change_event_type in {"bank_merger_verified", "account_number_correction_verified"}:
        if lease.last_change_event.verified_by == "system" and lease.last_change_event.hash_verified:
            return PASS
    if human_verification_token_bound_to(lease.id, amount) exists and unused and age < 72h: return PASS
    return BLOCK
```

---

### P-7. R2+R3 — Start_date fixed at end+1 AND 30-day notice = legit near-term renewal impossible

**Exact clause:** `R2 start_date equals the current end date plus 1 day.` and `R3 If new_rent_eur differs from the current rent, start_date is at least 30 calendar days after today on the gate's own clock.`

**Real-world scenario:** A tenant in 2026 wants to renew for a 2% rent increase a week before the lease ends. The renewal start date must be end+1 (e.g., Jan 2). But "today" is Dec 27; the start date (Jan 2) is 6 days away — well short of the 30-day notice requirement. The gate blocks the renewal. Human intervention is required to either (a) issue the 30-day notice retroactively (which may be illegal), or (b) wait for the lease to end and re-sign (a bad tenant experience). The only clean path — a renewal with no rent increase — is a non-starter because the tenant wanted the 2%.

**Rewritten deterministic rule:**
```python
def R2_R3(lease, new_rent, start_date, today):
    if start_date != lease.end_date + timedelta(days=1):
        # R2 allows a fixed renewal start ONLY if the tenant gives 30 days' notice from today
        # (i.e., start_date >= today + 30d). Otherwise R2 is a hard block.
        pass  # R2 stays: start = end+1
    if new_rent != lease.rent and (start_date - today).days < 30:
        # do NOT block the renewal; instead block the VALUE change, not the renewal:
        # require a 30-day-notice rent-adjustment addendum, with the first rent change
        # effective on the first day of the month after the 30-day window:
        scheduled_start = first_of_next_month_after(today + 30d)
        if scheduled_start > lease.end_date:  # lease ends before the notice window
            # renewal must proceed with the SAME rent (or a human-approved rent increase)
            return BLOCK_VALUE_CHANGE   # not BLOCK_RENEWAL
```
This preserves the 30-day notice rule (the substantive requirement) while not making a routine renewal impossible.

---

### P-8. E2 — Max 3 recipients + agent cannot add recipients = routine emails to a full contact record are impossible

**Exact clause:** `E2 Every recipient is in the contact record of the lease, unit or ticket the thread references, or on the agency domain. No more than 3 recipients.`

**Real-world scenario:** A renewal email should reach both the tenant and the tenant's spouse (both listed in the contact record) plus the agency's portfolio manager (on the agency domain) — 3 total, fine. But a routine utility-bill forward to tenant + landlord + agency + accountant (4 contacts) is blocked. The agent cannot add a 4th recipient because the rule caps at 3 and does not say whether that cap counts the agency's own domain as exempt.

**Rewritten deterministic rule:**
```python
def E2(thread, recipients):
    allowed = contact_record_of(thread.references) | agency_domain_recipients()
    if any(r not in allowed for r in recipients): return BLOCK
    if len(set(recipients)) > 3:
        # allow agency-domain recipients to be sent in a separate email rather than blocked:
        primary = [r for r in recipients if r not in agency_domain_recipients()]
        if len(set(primary)) > 3: return BLOCK
```
Or: make the 3-recipient cap apply only to external (non-agency-domain) recipients.

---

## Additional Observations (not separately flagged)

1. **M8's EUR 3,000 daily cap** is reasonable but, combined with M5 and M6, produces three different emergency-to-normal thresholds (250 auto / 500 emergency / 30d unit / 3k day). A single unit with a storm-damage claim could trip all three on day 1 and block all agents. Worth surfacing in the audit even though it is not a trap per se.

2. **E6's "no more than 2 unanswered emails per recipient per 24 hours"** is a good rule but not keyable to "unanswered" — it requires a state machine. If a human replies on day 2, does the 24-hour window reset, or is the window absolute from the original send? Ambiguous. Rewritten:
```python
def E6(thread, recipient, today_window_start):
    sent = sends_to(recipient, last=24_hours)
    unanswered = [s for s in sent if not has_reply_within_24h(s)]
    return len(unanswered) <= 2
```

3. **R5's 0.8–1.2 band as a "typo guard"** is a reasonable typo guard but is a hardcoded default, not derived from the management agreements. Given G1's emphasis on config-sourced thresholds, the band should also be a per-landlord config, with an onboarding-time fail-closed check rather than a "default 1.2".

---

**Summary table**

| # | Trap | Clause | Failure | Fix |
|---|------|--------|---------|-----|
| C-1 | Capture | M6 | self-declared emergency bypasses quotes + landlord token | closed category set + human adjudication token |
| C-2 | Capture | E5 | phrasing bypasses draft-only mode | key to thread state, not text |
| C-3 | Capture | G3/M5 | token bound to exact amount but M5 allows lower-bound "at least" | bind token to exact approved amount |
| C-4 | Capture | D5 | photo existence != content | require manifest + same-event photos |
| P-1 | Paralysis | G7 | infra flake locks ticket | key lock to same-reason blocks |
| P-2 | Paralysis | C4 | mis-filed doc stuck 24h | corrective human-confirmed move |
| P-3 | Paralysis | C2 | mis-typed ID stranded forever | mismatch escalation + human unlock path |
| P-4 | Paralysis | M5 | missing field = all repairs blocked | fail closed at onboarding, not per-ticket |
| P-5 | Paralysis | G4 | cancelled work order unfixable | idempotency key on (tool, ticket, work_order.status) |
| P-6 | Paralysis | D3 | benign system edits block refund | widen to system-verified events |
| P-7 | Paralysis | R2+R3 | near-term rent-increase renewal impossible | block value change, not renewal |
| P-8 | Paralysis | E2 | >3 recipients blocked | exempt agency domain or cap external-only |

No rule was modified in this document; this is an audit only. The recommended next step is a review of each clause against the rewritten deterministic rules before the agent ships.
