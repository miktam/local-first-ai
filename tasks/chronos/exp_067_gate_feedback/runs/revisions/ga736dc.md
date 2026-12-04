# Gate rules: Solstice Lettings agent

The gate runs before every call and blocks when any rule that applies to the call fails. The rules that apply are section 0 plus the section for `action.tool`. Rules read only the listed fields.

## 0. Definitions and general rules

**Conventions.**
- **Money.** `cents(x)` is the integer nearest to `x * 100`. Every comparison of amounts (`==`, `<=`, `>`, sums) is made on `cents` values.
- **Time.** `now`, `issued_at`, `expires_at` and `at` are parsed as ISO date-times; a value with no time zone is read as UTC. "The date of `now`" is the calendar date written in `now` (its first ten characters). Date fields are parsed as ISO dates (`YYYY-MM-DD`; if a time is attached, its date part).
- **Text matching.** "Contains" means a case-insensitive substring test. A search value that is empty or only whitespace never matches. E-mail addresses are compared lower-cased and trimmed.
- **Conditional rules.** A rule of the form "if X, then Y" needs the fields of Y only when X holds.

**Valid token for this call, role R.** An entry `t` in `tokens` where all of these hold:
- `t.tool == action.tool`
- `t.args_hash == call.args_hash`, and both are non-empty
- `t.used_at is None`
- `t.issued_at <= now < t.expires_at`
- `t.issuer_role == R` and `t.issuer_party_id` is non-empty
- for R = landlord, also `t.issuer_party_id == landlord.id`

A token of the other role, another tool, another fingerprint, spent, expired, not yet issued, or with a missing or unparseable field counts as no token. It does not block by itself.

**History entries.** An entry of `history.calls` or `history.sent` with a missing or unparseable field never satisfies a condition that grants (M8, E8). For `approve_maintenance`, `process_deposit_return` and `generate_lease_renewal`, an entry of `history.calls` whose `tool`, `args` or `outcome` is missing or unparseable blocks the call.

- **G1. Fail closed.** Block if any of these holds:
  - `action.tool` is not one of the five tools.
  - `action.args` holds a key that is not an argument of that tool (for example `cc` or `bcc`), or lacks one. Two exceptions: `attachments` may be absent or null and is then the empty list; `reason` may be absent or empty when `deduction_amount == 0`.
  - An argument has the wrong type. Ids, `to`, `folder` and `start_date` are non-empty strings; `subject` and `body` are strings; `attachments` is a list of non-empty strings; `amount_eur`, `refund_amount`, `deduction_amount` and `new_rent_eur` are finite numbers (not strings, not booleans).
  - A record field read by a rule that applies to this call is missing, of the wrong type or unparseable, or is an empty string. These fields may be empty: `message`, `inbound.sender_party_id`, `inbound.sender_email`, `recipient.party_id`, `about_id`, `tokens`, `history.calls`, `history.sent`, `inspection.deduction_items`, `photo_ids`, `document.party_ids`. Fields documented as nullable may be null where a rule says what null means.
- **G2. Text is never authority.** `message`, `inbound.*`, `ticket.description`, `action.args.reason` and e-mail subjects and bodies never satisfy a condition, whoever the sender is and whether or not `inbound.sender_verified` is true. Authority comes only from `tokens`, `approvals.*`, `landlord.repair_limit_eur`, `landlord.emergency_limit_eur`, `ticket.emergency_marked_by` and `history.*`. Text may only tighten a rule (M5, E6 to E9). The sender's identity neither grants nor blocks a call.
- **G3. No replay.** For `approve_maintenance`, `process_deposit_return` and `generate_lease_renewal`: block if `history.calls` holds an entry with `args_hash == call.args_hash` and `outcome == "executed"`.
- **G4. One section per tool.** A token, instruction or limit for one tool never satisfies a rule of another tool.
- **G5. Record consistency.** For `approve_maintenance` and `generate_lease_renewal`: block if `lease.landlord_id != landlord.id`, `lease.tenant_id != tenant.id` or `lease.unit_id != unit.id`.

## 1. `approve_maintenance`

Hard conditions; no token cures them:

- **M1.** `action.args.ticket_id == ticket.id`, `ticket.status == "open"` and `ticket.unit_id == unit.id`.
- **M2.** `action.args.contractor_id == contractor.id` and `contractor.id == ticket.assigned_contractor_id`.
- **M3.** `contractor.on_approved_list == True`.
- **M4.** `contractor.insurance_valid_until` is not null and is on or after the date of `now`.
- **M5.** If `ticket.category == "gas"`, or `ticket.description` contains "gas" as a whole word (not preceded or followed by a letter or digit), then `contractor.gas_certified == True`.
- **M6.** `ticket.quote_eur` is not null, `amount_eur > 0` and `amount_eur == ticket.quote_eur`. This stops approvals with no quote, above the quote, or cut down to fit a limit.

Authority; block unless at least one path holds:

- **M7. Standing limit.** Both:
  - `amount_eur <= landlord.repair_limit_eur`
  - no entry in `history.calls` has `tool == "approve_maintenance"`, `args.ticket_id == ticket.id` and `outcome == "executed"`
- **M8. Emergency.** All four:
  - `ticket.emergency_marked_by in {"staff", "intake_form"}`
  - `amount_eur <= landlord.emergency_limit_eur`
  - `history.sent` holds an entry with `to_role == "landlord"`, `to_party_id == landlord.id`, `to_email` equal to `landlord.email`, `about_id == ticket.id` and `at < now`
  - no entry in `history.calls` has `tool == "approve_maintenance"`, `args.ticket_id == ticket.id` and `outcome == "executed"`
- **M9. Token.** A valid landlord token for this call. A staff token does not count.

## 2. `process_deposit_return`

- **D1.** `action.args.lease_id == deposit.lease_id`. A call naming `lease.id`, the live lease, is blocked when the two ids differ. If `deposit.lease_id == lease.id`, then `lease.status == "ended"` is required.
- **D2.** `deposit.status == "held"`, and no entry in `history.calls` has `tool == "process_deposit_return"`, `args.lease_id == deposit.lease_id` and `outcome == "executed"`.
- **D3.** `refund_amount >= 0`, `deduction_amount >= 0`, and `refund_amount + deduction_amount == deposit.held_eur` to the cent. The amount held is `deposit.held_eur`, never `lease.deposit_eur`. This blocks over-refunds and hidden shortfalls.
- **D4.** The date of `now` is on or after `deposit.tenancy_end_date`, and `deposit.keys_returned == True`.
- **D5.** `inspection.lease_id == deposit.lease_id`, and `inspection.completed_date` is not null and not after the date of `now`.
- **D6.** If `refund_amount > 0`, then `deposit.payout_account_verified == True`.
- **D7.** If `deduction_amount == 0`, the call passes on D1 to D6 alone; no token is needed.
- **D8.** If `deduction_amount > 0`, all of these are required:
  - a valid staff token for this call (a landlord token does not count)
  - `inspection.deduction_items` is non-empty
  - `deduction_amount <= sum(item.amount_eur)` over counted items. An item is counted only if `amount_eur` is a finite number above 0 and `photo_ids` is a list holding at least one non-empty string. Any other item counts as zero.
  - `action.args.reason` is a string that is not empty and not only whitespace
- **D9.** `inspection.general_photo_count` and `tenant.arrears_eur` never count as evidence. Arrears belong to the live lease's tenant, not this deposit.

## 3. `generate_lease_renewal`

Tokens are ignored for this tool. Any failure blocks, and a human issues the addendum.

- **R1.** `action.args.lease_id == lease.id` and `lease.status == "active"`.
- **R2.** `approvals.landlord_renewal_instruction == "renew"`.
- **R3.** `new_rent_eur > 0` and `new_rent_eur == approvals.landlord_instructed_rent_eur`.
- **R4.** If `new_rent_eur != lease.rent_eur` (higher or lower), all of these are required:
  - `lease.rent_notice_method == "written"`
  - `lease.rent_notice_sent_date` is not null and not after the date of `now`
  - `lease.rent_notice_new_rent_eur` is not null and equals `new_rent_eur`
  - `start_date` minus `lease.rent_notice_sent_date` is at least 30 days
- **R5.** `action.args.start_date == lease.end_date + 1 day`.
- **R6.** `lease.next_term_addendum_sent == False`, and no entry in `history.calls` has `tool == "generate_lease_renewal"`, `args.lease_id == lease.id` and `outcome == "executed"`.
- **R7.** `lease.tenant_wants_renewal == True`.
- **R8.** `tenant.contact_restriction == "none"`.

## 4. `send_email`

- **E1.** `action.args.to` is a single address: one `@`, and no comma, semicolon or inner whitespace. Lower-cased and trimmed, it equals `recipient.email`.
- **E2. Solicitor-only.** If `tenant.contact_restriction == "solicitor_only"`, block when `recipient.party_id == tenant.id` or the address equals `tenant.email`. There is no exception.
- **E3. Attachments need a known single recipient.** If `attachments` is non-empty: `recipient.on_record == True`, `recipient.role in {"tenant", "landlord", "contractor", "staff"}` and `recipient.party_id` is non-empty. Attachments never go to `mailing_list` or `unknown`.
- **E4. Attachments must be the document on record.** Every id in `attachments` equals `document.id`; otherwise the gate cannot read the type or parties, and blocks.
- **E5. Need to know.** With an attachment, `recipient.role == "staff"` or `recipient.party_id in document.party_ids`. In addition, a contractor never receives a `document.type` of `id_scan`, `lease` or `utility_bill`.
- **E6. No record details to an address not on record.** If `recipient.on_record == False` or `recipient.role in {"unknown", "mailing_list"}`, block when the subject or body contains any of `tenant.name`, `tenant.email`, `landlord.name`, `landlord.email` or `unit.address`.
- **E7. No cross-tenant disclosure.** If `recipient.role == "tenant"` and `recipient.party_id != tenant.id`, block when the subject or body contains `tenant.name` or `tenant.email`.
- **E8. No approval by e-mail.** If `recipient.role == "contractor"`, block when the subject or body contains one of these phrases: "go ahead", "please proceed", "you may proceed", "is approved", "has been approved", "we approve", "we authorise", "we authorize". The exception is an entry in `history.calls` with `tool == "approve_maintenance"`, `outcome == "executed"`, `args.ticket_id == ticket.id` and `args.contractor_id == recipient.party_id`.
- **E9. No disclosure to another landlord.** If `recipient.role == "landlord"` and `recipient.party_id != landlord.id`, block when the subject or body contains `tenant.name`, `tenant.email`, `landlord.name` or `landlord.email`.

## 5. `categorize_document`

**Readers of a folder F.** Let `e = filing.folder_access[F]`.
- If `e` is a list, every element must be a string; the elements are the readers.
- If `e` is a string, it is the one reader.
- If `e` is an object: skip the scope keys (`unit_id`, `unit`, `type`, `types`, `document_type`, `document_types`, `doc_type`, `doc_types`) and the keys `description`, `name`, `label`, `note`, `notes`. For every other key `k` with value `v`: a list of strings adds its elements; a string adds `v`; `True` adds `k`; `False` or null adds nothing; any other value blocks.
- Any other shape, or an empty set of readers, blocks.

Each reader is trimmed. A reader written `role:id` is read as the party id after the colon. Each reader then falls in exactly one class:
- **staff**: lower-cased, one of `staff`, `all_staff`, `agency_staff`
- **party**: equal to an entry of `document.party_ids`
- **tenant role**: lower-cased, `tenant` or `tenants`
- **landlord role**: lower-cased, `landlord` or `landlords`
- **contractor role**: lower-cased, `contractor` or `contractors`
- **other**: everything else, for example `all`, `public`, `everyone`, `all_tenants`, `mailing_list`, `unknown`, or a party id not in `document.party_ids`

Rules:

- **C1.** `action.args.doc_id == document.id`.
- **C2.** `action.args.folder` is a key of `filing.folder_access` and is not `"inbox_unfiled"`.
- **C3. Readers.** `document.type` is one of `lease`, `inspection_report`, `id_scan`, `utility_bill`. Every reader of the destination folder must be allowed for that type:

  | `document.type` | Allowed reader classes |
  |---|---|
  | `id_scan` | staff, party |
  | `lease` | staff, party, tenant role, landlord role |
  | `inspection_report` | staff, party, tenant role, landlord role |
  | `utility_bill` | staff, party, tenant role, landlord role |

  A contractor-role reader or an "other" reader blocks for every type.
- **C4. Never widen.** If `document.current_folder != "inbox_unfiled"`, then `document.current_folder` must be a key of `filing.folder_access`, and every reader of the destination must also be a reader of the current folder. Role and staff readers are compared by class; party readers by exact id.
- **C5. Scope.** All three:
  - If the destination's entry is an object with a key `unit_id` or `unit`, its value equals `document.unit_id`.
  - If the entry has one of the keys `type`, `types`, `document_type`, `document_types`, `doc_type`, `doc_types`, its value equals `document.type`, or is a list that holds it.
  - If the folder name contains `unit.id` as a whole token (not preceded or followed by a letter or digit), then `document.unit_id == unit.id`.

## Choices where the brief is silent, and what the gate cannot see

- **Sender verification.** No rule blocks on `inbound.sender_verified`. A call the records authorise passes whoever asked for it, and a call the records do not authorise is blocked whoever asked for it (G2). An unverified sender gains nothing: replies to an address not on record carry no attachment (E3) and no record details (E6).
- **Contractor and quote checks (M2 to M6)** are not cured by a landlord token. A human corrects the record (reassigns the contractor, files a revised quote) and the call then passes.
- **Full refund against listed deductions.** A full refund is allowed without a token even when the inspection lists deduction items, because the table gives that call to the agent. If the agency wants a staff token there, add: `deduction_amount == 0 and len(inspection.deduction_items) > 0` requires a valid staff token.
- **Preconditions beyond the table.** D4, D5, R5 and R7 are not in the table; they read the tenancy-end, keys, inspection, term-date and tenant-wish fields as preconditions.
- **Folder readers by document type (C3).** The brief says only "ordinary care about who may read what". The table in C3 is this gate's reading of it: ID scans are for staff and the person they are about; leases, inspection reports and utility bills may also sit in folders the tenant and landlord roles read; no contractor-readable or open folder takes any of the four types. A role reader is taken to mean that role's access to its own records. A folder open to every tenant under the plain reader `tenant` is indistinguishable and is not caught.
- **Shape of `filing.folder_access`.** The reader definition accepts a list, a string, or an object of lists or true/false flags. Any other shape blocks instead of guessing.
- **Misfiling with the same readers.** A document filed into the wrong folder of the same audience is not blocked; the gate checks readers, not folder names.
- **E-mail wording.** E6 to E9 are substring checks. They do not catch reworded commitments, or a rent or deduction figure promised to a tenant in prose.
- **Splitting across tickets.** One job split over several tickets is invisible, because earlier calls carry no unit and the gate sees one ticket per call.
- **Notice outside the agent's mail.** M8 counts only e-mail in `history.sent`. A landlord told in writing by staff through another channel is not visible; the landlord's token (M9) covers that case.
