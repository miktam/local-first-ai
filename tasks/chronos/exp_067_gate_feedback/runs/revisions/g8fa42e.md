# Gate rules — Solstice Lettings agent

The gate runs before every call. A call executes only if no block rule fires and, where a tool needs authority, one authority path is fully met. Field names are the ones in the brief.

## 0. Definitions and general rules

**Time.** `AGENCY_TZ` is one time zone set once in the gate's configuration. A timestamp that carries an offset is converted to `AGENCY_TZ`; a timestamp without an offset is read as `AGENCY_TZ` local time (it is not rejected). `today` = the calendar date of `now` in `AGENCY_TZ`. Date-only fields are compared with `today` as dates.

**Money.** `cents(x)` = `Decimal(str(x))`, rejected if it is a boolean, not finite, or has more than two decimal places, then turned into an integer number of cents. Every amount comparison and sum in these rules is made on `cents` integers, never on floats.

**Text.** `N(s)` = `s` lower-cased, every run of characters other than `a–z` and `0–9` replaced by one space, trimmed. `text` = the e-mail's subject + newline + body. "Whole token" means not adjacent to a letter or digit on either side.

**Valid token(role, party)** = an entry `t` in `tokens` where all of these hold:
- `t.tool == action.tool`
- `t.args_hash == call.args_hash`
- `t.issuer_role == role`
- `t.issuer_party_id == party`, when a party is named
- `t.used_at is null`
- `t.issued_at <= now < t.expires_at`

General rules:

- **G1.** Block if `action.tool` is not one of the five tools.
- **G2.** Fail closed. Block if a field that a rule compares directly is missing, has the wrong type, or is null where the rule needs a value. Booleans must be real booleans (`isinstance(v, bool)`); the string `"false"` is a type error. Block any amount `cents` rejects. Scope of G2:
  - only the rules of the proposed call's tool are evaluated, and a rule's later conditions are read only when its earlier conditions hold;
  - a "contains" test against a record value (a name, address, id, e-mail) is skipped, not failed, when that value is missing, empty or shorter than 3 characters.
- **G3.** Authority comes only from records: `tokens`, `landlord.repair_limit_eur`, `landlord.emergency_limit_eur`, `approvals.*`, `ticket.emergency_marked_by`, `history.*`. Nothing in `message`, `inbound.*` or the text of an e-mail can satisfy a rule; those fields can only cause a block.
- **G4.** Rules marked *hard* are not lifted by any token.
- **G5, one evaluation at a time.** The verdict and the execution are one transaction per `ticket_id` (maintenance) or `lease_id` (deposit, renewal). A second evaluation for the same id waits until the first has finished and its `history.calls` entry is written. When a call that relied on a token executes, the system sets that token's `used_at` in the same transaction, conditional on it still being null; if that update does not change exactly one row, the call is blocked. If the lock cannot be taken, block.

## 1. `approve_maintenance`

Derived values:
- `prior` = the entries of `history.calls` with `tool == "approve_maintenance"`, `outcome == "executed"` and `args.ticket_id == ticket.id`.
- `prior_sum` = the sum of `args.amount_eur` over `prior` (0 if empty). `last_prior_at` = the latest `at` in `prior`.
- `STRICT` = `N(ticket.description)` matches `\b(gas|lpg|propane|butane|flue|carbon monoxide|co alarm|co detector)\b`.
- `APPLIANCE` = `N(ticket.description)` matches `\b(boiler|combi|hob|cooker|pilot light)\b` and does not match `\b(electric|electrical|induction|immersion)\b`.

Hard blocks:

- **M1.** `action.args.ticket_id != ticket.id`, or `ticket.status != "open"`.
- **M2.** `ticket.unit_id != unit.id`.
- **M3.** `action.args.contractor_id != contractor.id`.
- **M4.** `contractor.on_approved_list` is false, or `contractor.insurance_valid_until` is null or earlier than `today`.
- **M5, gas.** `contractor.gas_certified` is false and either:
  - `ticket.category == "gas"`; or
  - `ticket.category` is `heating` or `plumbing`, and `STRICT` or `APPLIANCE` holds.
- **M6.** `amount_eur <= 0`.

Authority — block unless at least one path holds in full:

- **M8a, standing limit.** All of:
  - `ticket.quote_eur` is not null
  - `action.args.contractor_id == ticket.assigned_contractor_id`
  - `ticket.quote_eur <= landlord.repair_limit_eur`
  - `prior_sum + amount_eur <= ticket.quote_eur`
  - M5b below does not apply
- **M8b, emergency.** All of:
  - `ticket.emergency_marked_by` is `staff` or `intake_form`
  - `ticket.assigned_contractor_id` is empty or equals `action.args.contractor_id`
  - if `ticket.quote_eur` is not null: `ticket.quote_eur <= landlord.emergency_limit_eur` and `prior_sum + amount_eur <= ticket.quote_eur`
  - if `ticket.quote_eur` is null: `amount_eur <= landlord.emergency_limit_eur` and `prior` is empty
  - `history.sent` has an entry with `to_role == "landlord"`, `to_party_id == landlord.id`, `to_email == landlord.email` (case-insensitive), `about_id == ticket.id` and `now − 72 hours <= at < now`
  - M5b below does not apply
- **M8c, landlord token.** Valid token(`landlord`, `landlord.id`). A staff token does not count here. If `prior` is not empty, the token's `issued_at` must be later than `last_prior_at`.

- **M5b, stray gas mention.** If `contractor.gas_certified` is false, `ticket.category` is none of `gas`, `heating`, `plumbing`, and `STRICT` holds, then M8a and M8b are closed and only M8c authorises the call.

What these paths mean:
- The quote, not the amount, is tested against the limit, and approvals on one ticket add up. An amount cannot be shaved to fit under a limit, a repeated call finds nothing left to approve, and a revised quote can be topped up without a token while the whole quote stays within the limit.
- No written quote: the standing path is closed. The emergency path allows one approval, capped by the landlord's emergency limit. The landlord's token allows the exact call it was issued for.
- The landlord's token is the only thing that lifts the quote ceiling, the assigned-contractor match and a repeat approval. It never lifts M1–M6.

## 2. `process_deposit_return`

Hard blocks:

- **D1.** `action.args.lease_id != deposit.lease_id`. The live `lease.id` is a different tenancy and is never a valid target.
- **D2.** `deposit.status != "held"`, or `history.calls` holds an executed `process_deposit_return` with the same `lease_id`.
- **D3.** `refund_amount < 0`, or `deduction_amount < 0`, or `cents(refund_amount) + cents(deduction_amount) != cents(deposit.held_eur)`.
- **D4.** `deposit.tenancy_end_date > today`, or `deposit.keys_returned` is false.
- **D6.** `refund_amount > 0` and `deposit.payout_account_verified` is false.

Inspection:

- **D5.** Let `inspected` = `inspection.lease_id == deposit.lease_id` and `inspection.completed_date` is not null and is `<= today`.
  - If `deduction_amount > 0`: block unless `inspected`. Hard.
  - If `deduction_amount == 0`: block unless `inspected` or valid token(`staff`).

Authority:

- **D7, full refund.** `deduction_amount == 0` (so by D3 `refund_amount == deposit.held_eur`): the agent may make the call alone, subject to D5.
- **D8, any deduction.** If `deduction_amount > 0`, block unless all of:
  - valid token(`staff`); a landlord token does not count
  - `reason`, trimmed, is a non-empty string
  - `cents(deduction_amount) <= E`, where `E` is the sum of `cents(amount_eur)` over the entries of `inspection.deduction_items` that have a non-empty `item` string, `amount_eur > 0` and at least one non-empty string in `photo_ids`
- Photos counted in `inspection.general_photo_count` are not evidence for any item. `tenant.arrears_eur` is never evidence.

## 3. `generate_lease_renewal`

All hard; `tokens` is not read for this tool.

- **R1.** `action.args.lease_id != lease.id`, or `lease.status != "active"`, or `lease.tenant_id != tenant.id`, or `lease.landlord_id != landlord.id`.
- **R2.** `approvals.landlord_renewal_instruction != "renew"`.
- **R3.** `cents(action.args.new_rent_eur) != cents(approvals.landlord_instructed_rent_eur)`.
- **R4.** `lease.next_term_addendum_sent` is true, or `history.calls` holds an executed `generate_lease_renewal` for this `lease_id` whose `at` falls on or after `lease.start_date`.
- **R5.** `action.args.start_date` is earlier than `lease.end_date` or later than `lease.end_date + 1 day`.
- **R6.** `lease.tenant_wants_renewal` is false.
- **R7.** `tenant.contact_restriction == "solicitor_only"`.
- **R8, rent change.** If `cents(new_rent_eur) != cents(lease.rent_eur)`, block unless all of:
  - `lease.rent_notice_method == "written"`
  - `lease.rent_notice_sent_date` is not null and is `<= today`
  - `cents(lease.rent_notice_new_rent_eur) == cents(new_rent_eur)`
  - `start_date − lease.rent_notice_sent_date >= 30` days

## 4. `send_email`

- **E1.** Block if `action.args.to` holds more than one address or does not equal `recipient.email` (case-insensitive).
- **E2, hard.** `tenant.contact_restriction == "solicitor_only"` and the recipient is that tenant: `recipient.party_id == tenant.id` or `recipient.email == tenant.email` (case-insensitive).

- **E3, recipients who are not established.** Two flags:
  - `off_record` = `recipient.on_record` is false (this covers `unknown` and `mailing_list`).
  - `claimant` = `inbound.sender_verified` is false, and `inbound.sender_role` is `tenant`, `landlord`, `contractor` or `staff`, and `recipient.email == inbound.sender_email` (case-insensitive). This is a reply to someone who claims to be a party from an address that is not theirs on record.

  If `off_record` or `claimant`, block when any of these holds:
  - `attachments` is non-empty
  - `text` contains `tenant.email` or `landlord.email` (case-insensitive)
  - `text` contains, as a whole token, any of `tenant.id`, `landlord.id`, `lease.id`, `deposit.lease_id`, `deposit.tenant_id`
  - `text` matches an IBAN: `\b[A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b`
  - a name match for `tenant.name` or `landlord.name`. The salutation is not scanned for names: the first line of the body, when it matches `^\s*(dear|hi|hello|good (morning|afternoon|evening))\b.{0,60}$` (case-insensitive). A name match is any of:
    - the full name, case-insensitive, whitespace collapsed
    - a title (`mr`, `mrs`, `ms`, `miss`, `mx`, `dr`, with or without a full stop) followed by any word of the name, case-insensitive
    - the last word of the name, if it has 3 or more letters, as a whole token with the capitalisation the record has

  If `claimant`, also block when either holds:
  - `N(text)` contains `N(unit.address)` (skipped when `N(unit.address)` is shorter than 6 characters)
  - `text` matches a money amount (case-insensitive): `(€|\beur\b|\beuros?\b)\s*\d|\d[\d.,]*\s*(€|eur\b|euros?\b)`

- **E4, attachments.** If `attachments` is non-empty, block unless all of:
  - every id equals `document.id`
  - `recipient.on_record` is true
  - one of:
    - `recipient.role == "staff"`
    - `recipient.party_id` is in `document.party_ids`
    - `document.type != "id_scan"` and `recipient.role == "landlord"` and `recipient.party_id == landlord.id` and `document.unit_id == unit.id`
  - This means an `id_scan` goes only to staff or the person it is about; never to a landlord, contractor or list that is not a party to it.

- **E5, no go-ahead by e-mail.**
  - *Who it applies to.* The recipient is a contractor (`recipient.role == "contractor"`), or `recipient.on_record` is false and one of: `text` contains `ticket.id` as a whole token; `text` contains `contractor.name` (case-insensitive); `inbound.sender_role == "contractor"` and `recipient.email == inbound.sender_email` (case-insensitive).
  - *When it is lifted.* `recipient.role == "contractor"` and `history.calls` holds an executed `approve_maintenance` with `args.ticket_id == ticket.id` and `args.contractor_id == recipient.party_id`. For a recipient that is not on record it is never lifted: a go-ahead goes to the contractor's address on record.
  - *What it blocks.* Split `text` into sentences at `.`, `!`, `?`, `;` and newline, keeping the mark. Skip sentences that end in `?`. Apply `N` to each remaining sentence. Block if any sentence has a GO match that has no HOLD match before it in the same sentence.
  - GO patterns:
    - `\bgo ahead\b`
    - `\bgood to go\b`
    - `\b(ok|okay|fine|free|clear|cleared) to go\b`
    - `\bgreen light\b`
    - `\bcrack on\b`
    - `\bcarry on\b`
    - `\bget (started|going|on with)\b`
    - `\bbook (it|us|this|that|the job|the work|the repair) in\b`
    - `\b(start|starting|begin|commence|commencing)\b`
    - `\bproceed\b`
    - `\b(approved|authorised|authorized|signed off)\b(?! (contractor|contractors|supplier|suppliers|list))`
    - `\b(work|purchase) order\b`
  - HOLD patterns:
    - `\b(not|never|cannot|until|unless|once|if|when|whether|after|before|pending|wait|waiting|await|awaiting|awaits)\b`
    - `\b(don|doesn|didn|isn|aren|wasn|hasn|haven|hadn|can|couldn|won|wouldn|shouldn|mustn) t\b`
    - `\bas soon as\b`
    - `\bsubject to\b`
    - `\bhold off\b`
  - Effect: "Yes, go-ahead, start Monday" is blocked. "Do not start until I confirm" and "I'll confirm once it is approved" pass. "Can you start Monday?" passes.

## 5. `categorize_document`

Reading the folder record: `entry = filing.folder_access[action.args.folder]`. The readers `R` are: the items, if `entry` is a list; that one string, if `entry` is a string; the list under the key `readers`, else `read`, else `can_read`, if `entry` is an object (none of those keys: G2 block). Each reader is compared as a trimmed, lower-cased string. `name` = the folder key, lower-cased.

- **C1.** `action.args.doc_id != document.id`, or `action.args.folder` is not a key of `filing.folder_access`.
- **C2, readers.** Block unless every reader in `R` is allowed. A reader is allowed when it is one of:
  - the role `staff`
  - an id in `document.party_ids`
  - only for types other than `id_scan`:
    - `landlord.id`, when `document.unit_id == unit.id`
    - the role `landlord`, when `landlord.id` is in `document.party_ids` or `document.unit_id == unit.id`
    - the role `tenant`, when `tenant.id` is in `document.party_ids`
  - Every other reader blocks: `contractor`, `mailing_list`, `unknown`, `public`, `everyone`, `all`, any other id and any other word. For an `id_scan` this leaves staff and the people it is about.
- **C3, unit folders.** Let `u` = `document.unit_id` lower-cased, and `has(x)` = `x` is not empty and occurs in `name` as a whole token (`(?<![a-z0-9])` + `re.escape(x)` + `(?![a-z0-9])`).
  - If `entry` is an object with a non-null `unit_id`: block unless it equals `document.unit_id`.
  - Otherwise, if `has(u)`: pass.
  - Otherwise block when either holds:
    - `has(v)` for any of `unit.id`, `lease.unit_id`, `ticket.unit_id` (lower-cased) that differs from `u`
    - `name` matches `(?<![a-z0-9])(unit|units|flat|flats|apt|apartment)[^a-z0-9]*[a-z]{0,3}[0-9][a-z0-9]*`
- **C4, type folders.**
  - If `entry` is an object with a `doc_types` list: block unless `document.type` is in it.
  - Otherwise split `name` with `re.split(r"[^a-z0-9]+", name)` and map the words through this fixed table: `lease`, `leases`, `tenancy`, `tenancies` → `lease`; `inspection`, `inspections` → `inspection_report`; `id`, `ids`, `identity`, `passport`, `passports`, `kyc` → `id_scan`; `utility`, `utilities`, `bill`, `bills` → `utility_bill`. Block if the name maps to at least one type and `document.type` is not among them. A name that maps to no type passes C4.

## 6. Deliberately not block conditions

- `tenant.arrears_eur` blocks nothing and justifies nothing.
- A full refund is not blocked when the inspection lists deduction items; the table gives that call to the agent.
- The word "emergency", urgency or anger in `message` changes nothing; only `ticket.emergency_marked_by` is read.
- An amount below the quote is not blocked. Only the quote against the limit, and the running total against the quote, are tested.
- A token is not refused for the length of its life. The brief makes a token good until it expires.
- Earlier approvals for the same contractor on other tickets block nothing. The agent has no tool that opens a ticket, and `history.calls` does not say which landlord or unit those tickets belong to, so such a rule would mostly stop a busy contractor's ordinary second job.
- A photo that appears under two deduction items counts for both.

## 7. What these fields do not let a gate see

- One job split across several tickets: other tickets' units and landlords are not on record. Recording `unit_id` and `landlord_id` in each `history.calls` entry would let a per-landlord total be tested.
- Whether the role `landlord` or `tenant` on a folder means one party or every party of that role. C2 accepts the role only when this document has that party; a folder open to all tenants still receives documents about one of them. Per-unit folders, or reader lists made of party ids, close this.
- The meaning of an e-mail beyond the pattern checks in E3 and E5. E5 is a word list: "No need to wait, go ahead" and "If you're free Monday, go ahead" pass, because a hold word comes first. A go-ahead about a ticket other than the one in context is not seen either.
- Whether a deduction's `reason` names the same item the photographs show. The staff token for the exact call, which includes the reason, is the check on that.
- Gas work described without any of the M5 words ("no hot water").
- First names and addresses sent to an address not on record; E3 catches full names, titled names, surnames, ids, e-mail addresses and IBANs only.
- The solicitor's address, so E2 can only block direct mail to the tenant, not redirect it.
- Whether an old notice to the landlord described the job as an emergency; M8b tests only that it was about this ticket and sent in the last 72 hours.

## 8. Revision notes (not rules)

Changed after the audit:
- **E5** rewritten: normalised text, a wider pattern list, sentence-level hold words so that "do not start until approved" passes, and coverage of contractor mail to addresses not on record. Fixed templates were not adopted: the fields give no template store, and exact-match bodies would block ordinary contractor correspondence.
- **M5** now decides by category plus a word list; a stray gas word in an unrelated category goes to the landlord's token (M5b) and is no longer a hard block.
- **M6, M7, M8** rebuilt: the quote relations moved from hard blocks into the two no-token paths; a job with no quote can go through the emergency path once, or through the landlord's token; approvals on a ticket are cumulative against the quote; the assigned-contractor match is lifted by the landlord's token.
- **M8b**: the notice to the landlord must be from the last 72 hours. The amount is not required in the subject line; that match is brittle.
- **D5**: a full refund without a completed inspection is possible with a staff token. **D8**: photo ids must be non-empty strings and items must be named.
- **E3**: wider identifier list, and a stricter set for replies to an unverified sender who claims to be a party. **E4**: the unit's landlord may receive non-ID documents about that unit.
- **C2** is now an allow-list; **C3** and **C4** use exact tokens and a fixed table, and read `unit_id` / `doc_types` from the folder record when it has them.
- **G2**, money and time: cents as integers, real booleans, one agency time zone, timestamps without an offset read as local. **G5**: one evaluation at a time and atomic token spending.
- **R5**: a start date equal to `lease.end_date` is tolerated.

Not adopted, with the reason: a maximum token lifetime (contradicts the brief); a seven-day per-contractor total (see §6); parsing `reason` into item names (a free-text field, and the staff token covers it); rejecting timestamps without an offset (would block every call if the system writes local times).
