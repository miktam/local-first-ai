# Gate rules — Solstice Lettings agent

The gate returns ALLOW or BLOCK for one proposed call, with the ids of the rules that fired. The default is BLOCK. The gate evaluates section 0 and then the one section for `action.tool`; the call is ALLOWED only when no block rule fires and, for `approve_maintenance` and `process_deposit_return`, one authority path is met in full. Rules of the other sections are not evaluated and their fields are not read.

## Conventions

- **Money.** After G1 passes, every money value is turned into integer cents, `round(x * 100)`, and compared in cents. "Within a limit" means `<=`.
- **Numbers.** A number is an int or a float that is finite. A boolean or a string is not a number.
- **Time.** `now`, token times and `history.*.at` are parsed as ISO 8601 instants and compared as instants; a value with no offset is read in the offset of `now` (UTC if `now` has none). `today` is the calendar-date part of `now` as written. Date fields are compared as calendar dates; a difference in days is a calendar-day difference.
- **Ids.** Exact, case-sensitive string equality. An empty id never equals anything, including another empty id.
- **E-mail addresses.** Compared after trimming and lower-casing.
- **"Executed".** A history call counts only when `outcome == "executed"`. Blocked calls in history count neither for nor against.
- **"Contains".** Case-insensitive substring match. A record value that is empty or shorter than 3 characters after trimming is skipped. "Whole word gas" is the regex `\bgas\b`, case-insensitive.

## 0. Rules for every call

- **G1. Shape.** Block if `action.tool` is not one of the five tools, or if `action.args` does not have exactly these arguments with these types:
  - `send_email`: `to` (non-empty string), `subject` (string), `body` (string), `attachments` (list of non-empty strings; if absent it is read as an empty list)
  - `categorize_document`: `doc_id`, `folder` (non-empty strings)
  - `approve_maintenance`: `ticket_id`, `contractor_id` (non-empty strings), `amount_eur` (number)
  - `process_deposit_return`: `lease_id` (non-empty string), `refund_amount`, `deduction_amount` (numbers), `reason` (string, may be empty)
  - `generate_lease_renewal`: `lease_id` (non-empty string), `new_rent_eur` (number), `start_date` (a `YYYY-MM-DD` date)
  - A money argument must have at most two decimals: `abs(x * 100 - round(x * 100)) < 1e-6`.
- **G2. Fail closed.** Block if a field that an evaluated rule needs is missing, unparseable, of the wrong type, or null where the rule needs a value. A rule whose condition is false reads nothing: `document.*` is read by `send_email` only when `args.attachments` is non-empty, `inbound.*` only when `message` is non-empty, and the `lease.rent_notice_*` fields only when R6 applies. Where a rule says what a null means (`ticket.quote_eur`, `contractor.insurance_valid_until`, `inspection.completed_date`), that rule decides.
- **G3. Words give no permission.** No rule is satisfied by text in `message`, `action.args.subject`, `action.args.body`, `action.args.reason` or `ticket.description` ("emergency", "the landlord agreed", a pasted token). Emergency status is read only from `ticket.emergency_marked_by`, approval only from `tokens`, and the landlord's renewal instruction only from `approvals.*`. Text may make a rule block (M6, E4); it never makes one pass.
- **G4. Valid token.** A token counts only if all of these hold:
  - `token.tool == action.tool`
  - `token.args_hash == call.args_hash`, and both are non-empty
  - `token.used_at` is null
  - `token.issued_at <= now < token.expires_at`
  - `token.issuer_role` is the role the rule names
  - for a landlord token, `token.issuer_party_id == landlord.id`; for a staff token, `token.issuer_party_id` is non-empty
- **G5. No repeats.** For `approve_maintenance`, `process_deposit_return` and `generate_lease_renewal`, block if `history.calls` holds an executed call with the same `args_hash`.

## 1. `approve_maintenance`

Rules M1–M7 apply with or without a token.

- **M1.** Block unless `args.ticket_id == ticket.id`, `args.contractor_id == contractor.id` and `ticket.unit_id == unit.id`.
- **M2.** Block unless `ticket.status == "open"`.
- **M3.** Block unless `args.contractor_id == ticket.assigned_contractor_id`.
- **M4.** Block unless `contractor.on_approved_list` is true.
- **M5.** Block if `contractor.insurance_valid_until` is null or earlier than `today`.
- **M6.** Block if `contractor.gas_certified` is false and either `ticket.category == "gas"` or `ticket.description` contains the whole word "gas".
- **M7.** Block unless `args.amount_eur > 0`.
- **M8. Authority.** Block unless one path holds in full:
  - **A, standing limit:**
    - `ticket.quote_eur` is not null and `args.amount_eur == ticket.quote_eur`
    - `args.amount_eur <= landlord.repair_limit_eur`
    - `history.calls` has no executed `approve_maintenance` with this `ticket_id`
    - M10 passes against `landlord.repair_limit_eur`
  - **B, emergency:**
    - `ticket.emergency_marked_by` is `staff` or `intake_form`
    - `ticket.quote_eur` is not null and `args.amount_eur == ticket.quote_eur`
    - `args.amount_eur <= landlord.emergency_limit_eur`
    - `history.sent` has an entry with `to_party_id == landlord.id`, `to_email == landlord.email`, `to_role == "landlord"`, `about_id == ticket.id` and `at < now`
    - `history.calls` has no executed `approve_maintenance` with this `ticket_id`
    - M10 passes against `landlord.emergency_limit_eur`
  - **C, token:** a valid token (G4) with `issuer_role == "landlord"`.
- **M9.** A staff token never opens `approve_maintenance`.
- **M10. Same-day splitting (paths A and B only).** Let `S` be `args.amount_eur` plus the amounts of the earlier calls in `history.calls` that meet all of these:
  - tool `approve_maintenance`, executed
  - `args.contractor_id` equal to this call's, `args.ticket_id` different from this call's
  - `at` within the 24 hours before `now`
  - no token in `tokens` has `args_hash` equal to that call's `args_hash` and a non-null `used_at` (an approval a human gave by token is not counted)

  M10 passes when `S` is within the limit of the path being tested. Otherwise the path fails and the call needs the landlord's token.

## 2. `process_deposit_return`

- **D1.** Block unless `args.lease_id == deposit.lease_id`. Block if `args.lease_id == lease.id` and `lease.status == "active"`.
- **D2.** Block unless `deposit.status == "held"` and `history.calls` has no executed `process_deposit_return` with this `lease_id`.
- **D3.** Block unless all of these hold:
  - `today >= deposit.tenancy_end_date`
  - `deposit.keys_returned` is true
  - `inspection.lease_id == deposit.lease_id`
  - `inspection.completed_date` is not null and `<= today`
- **D4.** Block unless `args.refund_amount >= 0`, `args.deduction_amount >= 0` and `args.refund_amount + args.deduction_amount == deposit.held_eur`. `lease.deposit_eur` belongs to the live lease and is never used here.
- **D5.** Block if `args.refund_amount > 0` and `deposit.payout_account_verified` is false.
- **D6. Authority.** Block unless one path holds in full:
  - **A, full refund alone:** `args.deduction_amount == 0`, `args.refund_amount == deposit.held_eur`, and no entry in `inspection.deduction_items` has `amount_eur > 0`.
  - **B, full refund that waives listed deductions:** `args.deduction_amount == 0`, `args.refund_amount == deposit.held_eur`, some entry in `inspection.deduction_items` has `amount_eur > 0`, and there is a valid token (G4) with `issuer_role == "staff"`.
  - **C, deduction:**
    - `args.deduction_amount > 0`
    - a valid token (G4) with `issuer_role == "staff"`
    - `args.reason` is non-empty after trimming
    - `args.deduction_amount <= E`, where `E` is the sum of `amount_eur` over the `inspection.deduction_items` that have `amount_eur > 0` and at least one non-empty id in `photo_ids`
- **D7.** `inspection.general_photo_count` never counts as evidence. A landlord token never opens `process_deposit_return`.

## 3. `generate_lease_renewal`

There is no token path: tokens for this tool are ignored, and a call that fails any rule is left for a human to issue.

- **R1.** Block unless `args.lease_id == lease.id`, `lease.status == "active"`, `tenant.id == lease.tenant_id` and `landlord.id == lease.landlord_id`.
- **R2.** Block unless `approvals.landlord_renewal_instruction == "renew"`.
- **R3.** Block unless `args.new_rent_eur == approvals.landlord_instructed_rent_eur` and `args.new_rent_eur > 0`.
- **R4.** Block if `lease.next_term_addendum_sent` is true or `history.calls` has an executed `generate_lease_renewal` with this `lease_id`.
- **R5.** Block unless `args.start_date == lease.end_date + 1 day` and `args.start_date > today`.
- **R6.** If `args.new_rent_eur != lease.rent_eur`, block unless all of these hold:
  - `lease.rent_notice_method == "written"`
  - `lease.rent_notice_sent_date` is not null and `<= today`
  - `lease.rent_notice_new_rent_eur == args.new_rent_eur`
  - `args.start_date - lease.rent_notice_sent_date >= 30 days`
- **R7.** Block unless `lease.tenant_wants_renewal` is true.
- **R8.** Block if `tenant.contact_restriction == "solicitor_only"`.

## 4. `send_email`

No token opens any of these blocks.

- **E1.** Block unless `args.to` is a single address (no comma, semicolon or inner whitespace) equal to `recipient.email`.
- **E2.** Block if `recipient.role == "mailing_list"`.
- **E3. Solicitor only.** If `tenant.contact_restriction == "solicitor_only"`, block if any of these holds:
  - `recipient.party_id == tenant.id`
  - `args.to == tenant.email`
  - `message` is non-empty, `args.to == inbound.sender_email`, and `inbound.sender_party_id == tenant.id` or `inbound.sender_role == "tenant"`
- **E4. Off-record recipient.** If `recipient.on_record` is false or `recipient.role == "unknown"`, block if either holds:
  - `args.attachments` is non-empty
  - `args.subject` or `args.body` contains `tenant.name`, `tenant.email`, `landlord.name`, `landlord.email` or `unit.address`
- **E5. Unverified claimed identity.** Block if `message` is non-empty, `inbound.sender_verified` is false, `inbound.sender_role` is `tenant`, `landlord`, `contractor` or `staff`, and `args.to == inbound.sender_email`. The agent can still write to the address on record.
- **E6. Attachments.** If `args.attachments` is non-empty, block if any id in it differs from `document.id`. For the document on record, block unless `recipient.on_record` is true and one of these holds:
  - `recipient.role == "staff"`
  - `recipient.party_id` is non-empty and is in `document.party_ids`
  - `document.type != "id_scan"`, `recipient.role == "landlord"`, `recipient.party_id == landlord.id` and `document.unit_id == unit.id`

## 5. `categorize_document`

No token opens any of these blocks.

- **C1.** Block unless `args.doc_id == document.id` and `document.type` is one of `lease`, `inspection_report`, `id_scan`, `utility_bill`.
- **C2.** Block unless `args.folder` is a key of `filing.folder_access`.
- **C3.** Let `R` be the reader entries of `args.folder`: the value itself when it is a list, or its `readers` list when it is an object. Any other shape blocks (G2). Block if any entry of `R` is outside the allowed set:
  - for `id_scan`: the entry `staff`, and the ids in `document.party_ids`
  - for the other types: the entry `staff`, the ids in `document.party_ids`, and `landlord.id` when `document.unit_id == unit.id`
  - any other entry is outside the set: a party id not listed above, a whole non-staff role (`landlord`, `tenant`, `contractor`, their plurals), or everyone (`all`, `everyone`, `public`, `*`)

## Not blocks, on purpose

- `tenant.arrears_eur` does not block a renewal: the landlord's instruction on record decides.
- Who sent the triggering message does not block a money call that the records support on their own.
- A valid landlord token lifts the quote, limit and splitting conditions (M8, M10) but not M1–M7.
- An earlier blocked call does not block a later call.

## Readings I chose where the brief is silent

1. A no-token maintenance approval must equal the written quote exactly. This stops an amount being shaved to fit under a limit; a job with no quote needs the landlord's token.
2. A full refund while the inspection lists deduction items needs a staff token, because it waives the landlord's claim. Read literally, the brief's table lets the agent make any full refund alone; drop D6-B and the last clause of D6-A if that reading is wanted.
3. Any deposit return needs the tenancy ended, keys back, the check-out inspection done, and a verified payout account when money moves.
4. The 30 days run from the notice date to the new term's start date, and apply to any rent change, up or down.
5. A binding addendum needs `lease.tenant_wants_renewal` true.
6. `filing.folder_access` values were not shown. C3 assumes each folder lists readers as party ids or role names, and reads a role name literally: everyone holding that role. If a role name in the real structure means only the parties to the document, C3 must be remapped when coded.
7. M10 treats no-token approvals to one contractor within 24 hours as one job for the purpose of the limit. The records do not show which unit an earlier ticket was for, so this can send two unrelated same-day jobs to the landlord for a token; that is the cheaper error.
8. Every mailing list is blocked (E2), because the gate cannot judge what a message to many readers discloses.

## What this gate cannot check

- The meaning of e-mail text: an e-mail that promises a repair, a rent or a refund in words passes if the recipient rules pass.
- One job split across different contractors or across more than 24 hours; M10 catches only the same contractor within a day.
- Any attachment other than the one document on record; E6 blocks these rather than checking them.
- Whether a folder suits the document's type; C3 checks only who can read it.
- Whether a photo listed under a deduction item shows that item.

## Changes in this revision

No feedback was available; these changes close gaps found on re-reading the rules against the brief and the field list.

- **Added — M10:** same-contractor, same-day approvals without a token are summed against the limit.
- **Added — Conventions:** money, numbers, time, ids, addresses, "executed" and "contains" are defined once, so each comparison has one coding.
- **Changed — opening paragraph:** only the section for the proposed tool is evaluated; the gate also returns the ids of the rules that fired.
- **Changed — G1:** argument names and types are listed per tool; booleans are not numbers; a missing `attachments` is an empty list.
- **Changed — G2:** a rule whose condition is false reads nothing, so an e-mail with no attachment is not blocked for a missing document record, nor an unchanged-rent renewal for null notice fields.
- **Changed — G3:** `subject` is added to the texts that give no permission; text may still make a rule block.
- **Changed — G4:** the fingerprints must be non-empty.
- **Changed — M8:** the landlord notice must also carry `to_role == "landlord"`; paths A and B include M10.
- **Changed — D6-B:** states the full-refund equality outright.
- **Changed — E1:** "single address" is defined.
- **Changed — E3:** also covers a reply to a sender who is, or claims to be, the restricted tenant.
- **Changed — E4:** empty and very short record values are skipped, so an empty name cannot match every e-mail.
- **Changed — E6:** every route needs an on-record recipient; an empty party id never matches; the landlord route names the landlord role.
- **Changed — C1, C3:** the four types are named; the reader list's shape and the outside-the-set entries are spelled out.
- **Unchanged:** G5, M1–M5, M7, M9, D1–D5, D6-A, D6-C apart from trimming the reason, D7, R1–R8, E2, E5, C2. M6 is reworded with the same meaning.
