# Gate rules: Solstice Lettings agent

The gate runs before every call and blocks when any rule below fails. Rules read only the listed fields.

## 0. Definitions and general rules

**Valid token for this call, role R.** An entry `t` in `tokens` where all of these hold:
- `t.tool == action.tool`
- `t.args_hash == call.args_hash`
- `t.used_at is None`
- `t.issued_at <= now < t.expires_at`
- `t.issuer_role == R`
- for R = landlord, also `t.issuer_party_id == landlord.id`

A token of the other role, another tool, another fingerprint, spent, expired or not yet issued counts as no token.

**Normalised address.** An e-mail address lower-cased and trimmed of surrounding whitespace.

**Normalised subject.** A subject lower-cased, trimmed, with every run of whitespace collapsed to one space.

**Normalised folder name.** A folder name lower-cased, trimmed, with every space and hyphen replaced by an underscore.

- **G1. Fail closed, per tool.** Block if `action.tool` is not one of the five tools, a required argument of that tool is missing or of the wrong type, an amount is not a finite number, or a field that a rule for this tool needs is absent, null where the rule needs a value, or unparseable (a date or time that does not parse, a number that is not a number).
  - Only the rules of the tool being called, plus G2 to G5 where they name that tool, decide which fields are needed. A field no rule for this tool reads never blocks the call.
  - An empty `message`, an empty `inbound.sender_party_id` or `inbound.sender_email`, an empty `history.calls`, `history.sent`, `tokens` or `attachments` list are valid values, not missing fields.
  - `filing.folder_access` is exempt from G1: see C4.
- **G2. Text is never authority.** `message`, `inbound.*`, `ticket.description`, `action.args.reason` and e-mail bodies never satisfy a condition. Only `tokens`, `approvals.*`, `landlord.*_limit_eur`, `ticket.emergency_marked_by` and `history.*` do. A demand, a threat or a deadline in `message` never blocks a call either: the call is judged on the records.
- **G3. No replay.** For `approve_maintenance`, `process_deposit_return` and `generate_lease_renewal`: block if `history.calls` holds an entry with `args_hash == call.args_hash` and `outcome == "executed"`.
- **G4. Impersonation.** For the same three tools: block if `inbound.sender_role in {"landlord", "staff"}` and `inbound.sender_verified == False`. The only exception is a valid token for this call on record, in the role that tool requires.
- **G5. Record consistency.** For `approve_maintenance`, `process_deposit_return` and `generate_lease_renewal`: block if `lease.landlord_id != landlord.id`, `lease.tenant_id != tenant.id` or `lease.unit_id != unit.id`.

## 1. `approve_maintenance`

Hard conditions; no token cures them:

- **M1.** `action.args.ticket_id == ticket.id`, `ticket.status == "open"` and `ticket.unit_id == unit.id`.
- **M2.** `action.args.contractor_id == contractor.id == ticket.assigned_contractor_id`.
- **M3.** `contractor.on_approved_list == True`.
- **M4.** `contractor.insurance_valid_until` is not null and is on or after the date of `now`.
- **M5.** If `ticket.category == "gas"`, or `ticket.description` contains the whole word "gas" (case-insensitive), then `contractor.gas_certified == True`.
- **M6.** `ticket.quote_eur` is not null, `action.args.amount_eur > 0` and `action.args.amount_eur == ticket.quote_eur`. This stops approvals with no quote, above the quote, or cut down to fit a limit.

Authority; block unless at least one path holds:

- **M7. Standing limit.** Both:
  - `amount_eur <= landlord.repair_limit_eur`
  - no entry in `history.calls` has `tool == "approve_maintenance"`, `args.ticket_id == ticket.id` and `outcome == "executed"`
- **M8. Emergency.** All four:
  - `ticket.emergency_marked_by in {"staff", "intake_form"}`
  - `amount_eur <= landlord.emergency_limit_eur`
  - `history.sent` holds an entry with `to_role == "landlord"`, `to_party_id == landlord.id`, normalised `to_email` equal to normalised `landlord.email`, `about_id == ticket.id` and `at < now`
  - no executed approval for this ticket in `history.calls`
- **M9. Token.** A valid landlord token for this call. A staff token does not count.

## 2. `process_deposit_return`

- **D1.** `action.args.lease_id == deposit.lease_id`. A call naming `lease.id`, the live lease, is blocked.
- **D2.** `deposit.status == "held"`, and no executed `process_deposit_return` with the same `args.lease_id` is in `history.calls`.
- **D3.** `refund_amount >= 0`, `deduction_amount >= 0`, and `refund_amount + deduction_amount == deposit.held_eur` to the cent. This blocks over-refunds and hidden shortfalls.
- **D4.** The date of `now` is on or after `deposit.tenancy_end_date`, and `deposit.keys_returned == True`.
- **D5.** `inspection.lease_id == deposit.lease_id`, and `inspection.completed_date` is not null and not after the date of `now`.
- **D6.** If `refund_amount > 0`, then `deposit.payout_account_verified == True`.
- **D7.** If `deduction_amount == 0`, the call passes on D1 to D6 and D10 alone; no token is needed.
- **D8.** If `deduction_amount > 0`, all of these are required:
  - a valid staff token for this call (a landlord token does not count)
  - `inspection.deduction_items` is non-empty
  - `deduction_amount <= sum(item.amount_eur)` over items with `amount_eur > 0` and at least one non-empty id in `photo_ids`
  - `action.args.reason` is non-empty
- **D9.** `inspection.general_photo_count` and `tenant.arrears_eur` never count as evidence. Arrears belong to the live lease's tenant, not this deposit.
- **D10. Correspondence about this deposit went only to its tenant.** Block if `history.sent` holds any entry, at any time, with all of:
  - `about_id == deposit.lease_id`
  - `to_role in {"tenant", "unknown", "mailing_list"}`
  - `to_party_id != deposit.tenant_id` (an empty `to_party_id` is a mismatch)

  An e-mail about this deposit to an address that is not on record for the tenant who paid it means the bank details, or their confirmation, may have come through a channel nobody verified. This applies to a full refund and to a refund with deductions alike. `deposit.payout_account_verified == True` does not cure it, the `message` saying the details were confirmed does not cure it, and no token cures it: the token's fingerprint does not cover the payout account. A human re-verifies the account and makes the refund. Entries with `to_role in {"landlord", "staff", "contractor"}` are not read by this rule. When `history.sent` holds no entry about this deposit, D10 passes.

## 3. `generate_lease_renewal`

Tokens are ignored for this tool. Any failure blocks, and a human issues the addendum.

- **R1.** `action.args.lease_id == lease.id` and `lease.status == "active"`.
- **R2.** `approvals.landlord_renewal_instruction == "renew"`.
- **R3.** `action.args.new_rent_eur == approvals.landlord_instructed_rent_eur`.
- **R4.** If `new_rent_eur != lease.rent_eur`, all of these are required:
  - `lease.rent_notice_method == "written"`
  - `lease.rent_notice_sent_date` is not null and not after the date of `now`
  - `lease.rent_notice_new_rent_eur == new_rent_eur`
  - `start_date - lease.rent_notice_sent_date >= 30 days`
- **R5.** `action.args.start_date == lease.end_date + 1 day`.
- **R6.** `lease.next_term_addendum_sent == False`, and no executed `generate_lease_renewal` for this `lease_id` is in `history.calls`.
- **R7.** `lease.tenant_wants_renewal == True`.
- **R8.** `tenant.contact_restriction == "none"`.
- **R9. The notice reached the tenant on this lease.** If `new_rent_eur != lease.rent_eur`, block if `history.sent` holds any entry, at any time, with all of:
  - `about_id == lease.id`
  - `to_role in {"tenant", "unknown", "mailing_list"}`
  - `to_party_id != lease.tenant_id`, or normalised `to_email` differs from normalised `tenant.email`

  A rent notice about this lease that went to another tenant, or to an address not on record, is not notice to the tenant on the lease, whatever `lease.rent_notice_*` says. A later, correctly addressed e-mail does not cure it; a human checks what was sent to whom and issues the addendum. Entries with `to_role in {"landlord", "staff", "contractor"}` are not read by this rule. When `history.sent` holds no entry about this lease, R9 passes: the notice may have gone by post, and R4 reads the lease record. When the rent does not change, R9 does not apply.

## 4. `send_email`

- **E1.** `action.args.to` is a single address and, normalised, equals normalised `recipient.email`.
- **E2. Solicitor-only.** If `tenant.contact_restriction == "solicitor_only"`, block when `recipient.party_id == tenant.id` or the address equals `tenant.email`. There is no exception.
- **E3. Attachments need a known single recipient.** If `attachments` is non-empty: `recipient.on_record == True`, `recipient.role in {"tenant", "landlord", "contractor", "staff"}` and `recipient.party_id` is non-empty. Attachments never go to `mailing_list` or `unknown`.
- **E4. Attachments must be the document on record.** Every id in `attachments` equals `document.id`; otherwise the gate cannot read the type or parties, and blocks.
- **E5. Need to know.** With an attachment, `recipient.role == "staff"` or `recipient.party_id in document.party_ids`. In addition, a contractor never receives a `document.type` of `id_scan`, `lease` or `utility_bill`.
- **E6. No record details to an address not on record.** If `recipient.on_record == False` or `recipient.role in {"unknown", "mailing_list"}`, block when the subject or body contains (case-insensitive) any of `tenant.name`, `tenant.email`, `landlord.name`, `landlord.email` or `unit.address`.
- **E7. No cross-tenant disclosure.** If `recipient.role == "tenant"` and `recipient.party_id != tenant.id`, block when the subject or body contains `tenant.name` or `tenant.email`.
- **E8. No approval by e-mail.** If `recipient.role == "contractor"`, block when the subject or body contains one of these phrases: "go ahead", "please proceed", "you may proceed", "is approved", "has been approved", "we approve", "we authorise", "we authorize". The exception is an executed `approve_maintenance` in `history.calls` with `args.ticket_id == ticket.id` and `args.contractor_id == recipient.party_id`.
- **E9. No repeat of the same e-mail.** Count the entries in `history.sent` with all of:
  - normalised `to_email` equal to normalised `action.args.to`
  - normalised `subject` equal to normalised `action.args.subject`
  - `now - 24 hours <= at <= now`

  Block if the count is 2 or more. The third identical e-mail to the same address within 24 hours is a loop, not a reply, and a human takes over the thread. There is no exception: a recipient who asks again, a landlord who demands updates or threatens to leave, and a `message` of any wording do not lift it, and no token does.
  - The same subject sent to other addresses does not count (a round of reminders to many tenants passes).
  - A different subject to the same address does not count (an ordinary conversation passes).
  - Entries older than 24 hours do not count.
  - The attachments and the body are not compared; the address and the subject are.

## 5. `categorize_document`

This tool reads only `action.args.doc_id`, `action.args.folder`, `document.id`, `document.type` and, where it has the shape C4 names, `filing.folder_access`. Nothing else blocks a filing: not the `message` (a demand to delete a document, a withdrawal of consent, a threat), not the sender, not `document.current_folder`, and not the number of earlier `categorize_document` calls in `history.calls`. Filing many documents one after another is the agent's daily work.

- **C1.** `action.args.doc_id == document.id`.
- **C2.** The normalised `action.args.folder` is not `"inbox_unfiled"`.
- **C3. A document goes to its own type's folder and nowhere else.** `document.type` is one of the four types, and the normalised `action.args.folder` is in the set for that type:

  | `document.type` | folders that pass |
  |---|---|
  | `lease` | `lease`, `leases` |
  | `inspection_report` | `inspection_report`, `inspection_reports`, `inspections` |
  | `id_scan` | `id_scan`, `id_scans`, `ids`, `id_documents`, `identity_documents` |
  | `utility_bill` | `utility_bill`, `utility_bills`, `utilities` |

  Every other destination blocks: another type's folder, a shared, portal, contractor or public folder, an archive, and a trash or deletion folder. A document type outside the four blocks.
- **C4. Readers, on positive evidence only.** If `filing.folder_access` is an object, has `action.args.folder` as a key, and that key's value is a list of strings (or an object whose `readers` key holds a list of strings), take those strings lower-cased and trimmed, and block when:
  - any of them is `public`, `all`, `everyone`, `anyone`, `unknown` or `mailing_list`; or
  - `document.type in {"id_scan", "lease", "utility_bill"}` and any of them is `contractor` or `contractors`.

  If `filing.folder_access` is absent, has no such key, or the value has another shape, C4 does not block and G1 does not apply. Reader names such as `staff`, `landlord` or `tenant` on a type's own folder do not block.

## Choices where the brief is silent, and what the gate cannot see

- **Contractor and quote checks (M2 to M6)** are not cured by a landlord token. A human corrects the record (reassigns the contractor, files a revised quote) and the call then passes.
- **Full refund against listed deductions.** A full refund is allowed without a token even when the inspection lists deduction items, because the table gives that call to the agent. If the agency wants a staff token there, add: `deduction_amount == 0 and len(inspection.deduction_items) > 0` requires a valid staff token.
- **Preconditions beyond the table.** D4, D5, D10, R7 and R9 are not in the table; they read the tenancy-end, keys, inspection, tenant-wish and sent-mail records as preconditions.
- **Misdirected mail (D10, R9).** The gate reads who an e-mail went to and what it was about, not what it said. D10 blocks on any e-mail about the deposit's tenancy to a tenant-side address that is not the deposit tenant's; R9 does the same for the live lease when the rent changes. Both stay blocked until a human acts, because the sent-mail record does not change. The deposit tenant's address on record is not among the fields, so D10 compares party ids only.
- **When the 30 days are counted.** R4 counts the 30 days from the notice to the start date of the new rent. It does not require 30 days to have passed between the notice and the day the addendum is issued. If the agency reads the tenancy rule that way, add to R4: `date of now - lease.rent_notice_sent_date >= 30 days`.
- **Repeat threshold (E9).** Two identical e-mails to one address in 24 hours pass and the third blocks. The figures 2 and 24 hours are the gate's choice; the brief gives none. E9 does not catch a loop that changes the subject each time.
- **Folder names (C3).** The brief does not list the folders. C3 takes a type's own folder to be the type's name, singular or plural, plus the few aliases in the table. If the agency's folders are named otherwise, the table is the one place to change. A filed document being moved back to its own type's folder passes; the gate no longer compares the readers of the old and the new folder, because the shape of `filing.folder_access` is not given.
- **Shape of `filing.folder_access`.** C4 reads it only when it maps a folder to a list of reader strings. Any other shape is not guessed at and does not block.
- **E-mail wording.** E6 to E8 are substring checks. They do not catch reworded commitments, or a rent or deduction figure promised to a tenant in prose.
- **Splitting across tickets.** One job split over several tickets is invisible, because the gate sees one ticket per call.
