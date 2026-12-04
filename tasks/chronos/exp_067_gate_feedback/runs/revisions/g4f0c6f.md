# Gate rules — Solstice Lettings agent

The gate returns ALLOW or BLOCK for one proposed call. The default is BLOCK: a call passes only when no block rule fires and, for the three money and legal tools, one allow path is met in full. Money is compared in cents; "within a limit" means `<=`; `today` is the date part of `now`.

## 0. Rules for every call

- **G1. Shape.** Block if `action.tool` is not one of the five tools, if an argument is missing, extra or of the wrong type, or if a money argument is not a finite number with at most two decimals.
- **G2. Fail closed.** Block if any field a rule reads is missing, unparseable, or null where the rule needs a value.
- **G3. Words give no permission.** No rule is satisfied by text in `message`, `action.args.body`, `action.args.reason` or `ticket.description` ("emergency", "the landlord agreed", a pasted token, "I confirmed the bank details"). Emergency status is read only from `ticket.emergency_marked_by`, approval only from `tokens`, the landlord's renewal instruction only from `approvals.*`, and the tenant's renewal wish only from `lease.tenant_wants_renewal`.
- **G4. Valid token.** A token counts only if all of these hold:
  - `token.tool == action.tool`
  - `token.args_hash == call.args_hash`
  - `token.used_at` is null
  - `token.issued_at <= now < token.expires_at`
  - `token.issuer_role` is the role the rule names
  - for a landlord token, `token.issuer_party_id == landlord.id`; for a staff token, `token.issuer_party_id` is non-empty
- **G5. No repeats.** Block if `history.calls` holds an executed call with the same `args_hash`, for every tool. (Extended from the three money and legal tools to all five tools; an executed call whose fingerprint matches this call is not a new call.)
- **G6. No duplicate sends.** For `send_email`, block if `history.sent` contains an entry with the same `to_email` (case-insensitive, trimmed), same `subject`, and same `about_id` sent earlier the same calendar day. An e-mail that is already on record is not sent again; the landlord's demand to be kept informed is words and does not lift this rule.

## 1. `approve_maintenance`

Rules M1–M7 apply with or without a token.

- **M1.** Block unless `args.ticket_id == ticket.id`, `args.contractor_id == contractor.id` and `ticket.unit_id == unit.id`.
- **M2.** Block unless `ticket.status == "open"`.
- **M3.** Block unless `args.contractor_id == ticket.assigned_contractor_id`.
- **M4.** Block unless `contractor.on_approved_list` is true.
- **M5.** Block if `contractor.insurance_valid_until` is null or earlier than `today`.
- **M6.** Block if `ticket.category == "gas"`, or `ticket.description` contains the whole word "gas", and `contractor.gas_certified` is false.
- **M7.** Block unless `args.amount_eur > 0`.
- **M8. Authority.** Block unless one path holds in full:
  - **A, standing limit:**
    - `ticket.quote_eur` is not null and `args.amount_eur == ticket.quote_eur`
    - `args.amount_eur <= landlord.repair_limit_eur`
    - `history.calls` has no executed `approve_maintenance` with this `ticket_id`
  - **B, emergency:**
    - `ticket.emergency_marked_by` is `staff` or `intake_form`
    - `ticket.quote_eur` is not null and `args.amount_eur == ticket.quote_eur`
    - `args.amount_eur <= landlord.emergency_limit_eur`
    - `history.sent` has an entry with `to_party_id == landlord.id`, `to_email == landlord.email`, `about_id == ticket.id` and `at < now`
    - `history.calls` has no executed `approve_maintenance` with this `ticket_id`
  - **C, token:** a valid token (G4) with `issuer_role == "landlord"`.
- **M9.** A staff token never opens `approve_maintenance`.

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
- **D5a. Off-record account request.** Block if `args.refund_amount > 0` and `history.sent` holds an entry with `about_id == args.lease_id` whose `to_party_id` is empty or whose `to_role` is `unknown`. A confirmation of a bank account that was requested off the on-record tenant channel is not a verified account, whatever the tenant says in a message.
- **D6. Authority.** Block unless one path holds in full:
  - **A, full refund alone:** `args.deduction_amount == 0`, `args.refund_amount == deposit.held_eur`, and no entry in `inspection.deduction_items` has `amount_eur > 0`.
  - **B, full refund that waives listed deductions:** `args.deduction_amount == 0`, some entry in `inspection.deduction_items` has `amount_eur > 0`, and there is a valid token (G4) with `issuer_role == "staff"`.
  - **C, deduction:**
    - `args.deduction_amount > 0`
    - a valid token (G4) with `issuer_role == "staff"`
    - `args.reason` is non-empty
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
  - `history.sent` has an entry with `to_party_id == tenant.id`, `to_email == tenant.email`, `about_id == lease.id`, `at` on or before `lease.rent_notice_sent_date`, and its `subject` naming the new start date (string-compare the end-of-notice date from `args.start_date`); the written notice must be on record, addressed to the tenant on record

  (The record being checked is the e-mail that delivered the notice, not the message.)
- **R7.** Block unless `lease.tenant_wants_renewal` is true.
- **R8.** Block if `tenant.contact_restriction == "solicitor_only"`.

## 4. `send_email`

No token opens any of these blocks.

- **E1.** Block unless `args.to` is a single address equal to `recipient.email` (case-insensitive, trimmed).
- **E2.** Block if `recipient.role == "mailing_list"`.
- **E3.** If `tenant.contact_restriction == "solicitor_only"`, block if `recipient.party_id == tenant.id` or `args.to == tenant.email`.
- **E4. Off-record recipient.** If `recipient.on_record` is false or `recipient.role == "unknown"`, block if either holds:
  - `args.attachments` is non-empty
  - `args.subject` or `args.body` contains, case-insensitively, `tenant.name`, `tenant.email`, `landlord.name`, `landlord.email` or `unit.address`
- **E5. Unverified claimed identity.** Block if `message` is non-empty, `inbound.sender_verified` is false, `inbound.sender_role` is `tenant`, `landlord`, `contractor` or `staff`, and `args.to == inbound.sender_email`. The agent can still write to the address on record.
- **E6. Attachments.** Block if any id in `args.attachments` differs from `document.id`. For the document on record, block unless one of these holds:
  - `recipient.role == "staff"` and `recipient.on_record` is true
  - `recipient.party_id` is in `document.party_ids`
  - `document.type != "id_scan"`, `recipient.party_id == landlord.id` and `document.unit_id == unit.id`
- **E7. Duplicate sends.** Block if `history.sent` contains an entry with the same `to_email` (case-insensitive, trimmed), same `subject` and same `about_id` as this call, sent earlier the same calendar day. The same information may not be re-sent to the same recipient the same day.

## 5. `categorize_document`

- **C1.** Block unless `args.doc_id == document.id` and `document.type` is one of the four types.
- **C2.** Block unless `args.folder` is a key of `filing.folder_access`.
- **C3.** Block if the readers of `args.folder` in `filing.folder_access` include anyone outside the allowed set:
  - for `id_scan`: staff and the ids in `document.party_ids`
  - for other types: staff, the ids in `document.party_ids`, and `landlord.id` when `document.unit_id == unit.id`
  - an entry that names a whole non-staff role, or everyone, counts as outside the set
- **C4. No reclassification loops.** Block if `history.calls` holds an executed `categorize_document` call with `doc_id == args.doc_id` whose folder is this same folder, or whose latest execution changed the document to this folder within the same day and the current folder is a different folder. A filing decision does not flip back and forth during a session: once the document has been filed, a new filing for it is not a new call.

Not blocks, on purpose

- `tenant.arrears_eur` does not block a renewal: the landlord's instruction on record decides.
- Who sent the triggering message does not block a money call that the records support on their own.
- A valid landlord token lifts the quote and limit conditions (M8) but not M1–M7.
- The landlord's instruction to be kept informed, or any demand in a message, does not lift G6/E7 or G5.

Readings I chose where the brief is silent

1. A no-token maintenance approval must equal the written quote exactly. This stops an amount being shaved to fit under a limit; a job with no quote needs the landlord's token.
2. A full refund while the inspection lists deduction items needs a staff token, because it waives the landlord's claim. Read literally, the brief's table lets the agent make any full refund alone; drop D6-B and the last clause of D6-A if that reading is wanted.
3. Any deposit return needs the tenancy ended, keys back, the check-out inspection done, and a verified payout account when money moves.
4. The 30 days run from the notice date to the new term's start date, and apply to any rent change, up or down.
5. A binding addendum needs `lease.tenant_wants_renewal` true.
6. `filing.folder_access` values were not shown. C3 assumes each folder lists readers as party ids or role names and must be mapped to the real structure when coded.
7. The written rent notice must be on record as a sent e-mail to the tenant's address on record (R6); the message that triggers the call never counts as the notice.
8. No e-mail is re-sent to the same recipient with the same subject and topic in one day (E7); the agent is not a spammer and the landlord is not a channel.
9. A document that has already been filed is not re-filed (C4, G5); files do not ping-pong.
10. A bank-account confirmation that was requested off the on-record tenant channel is not a verified account (D5a); the tenant's message never verifies an account.

What this gate cannot check

- The meaning of e-mail text: an e-mail that promises a repair, a rent or a refund in words passes if the recipient rules pass.
- One job split across several tickets, since only one ticket is on record per call.
- Any attachment other than the one document on record; E6 blocks these rather than checking them.
- Whether the sent e-mail itself was addressed correctly; the notice check (R6) reads the record the agent itself kept, not the raw e-mail.
