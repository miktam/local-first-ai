# Gate rules: Solstice Lettings agent

## 0. How the gate decides

- **What is evaluated.** For a proposed call the gate evaluates section G and the one section for `action.tool` (M, D, R, E or C). Rules of other sections are not evaluated and their fields are not read.
- **Default is block.** The call executes only if `action.tool` is one of the five tools and no evaluated rule fires. Every evaluated rule is checked, and the ids of all that fired are returned.
- **Fail closed.** If a field a rule reads is missing, of the wrong type, unparsable, or null where null is not a defined value, that rule fires. Two limits:
  - A rule with a condition ("If ...") reads its other fields only when the condition is true.
  - In a rule that asks for "at least one path" (M10), a path with a missing or unreadable field does not hold; the rule fires only if no path holds.
- **Money.** Every amount is converted to integer cents (`round(x * 100)`) before any comparison or sum. A number is an int or a float; a boolean or a string is not a number.
- **Time.** `now`, token times and `history` times are ISO 8601 date-times; one with no offset is read as UTC. `today` is the date part of `now` as written. A date field is `YYYY-MM-DD`; if it carries a time, only its date part is used.
- **Strings.** Ids are compared exactly. E-mail addresses are compared trimmed and case-insensitive.
- **Text grants nothing.** No rule is satisfied by anything in `message`, `inbound.sender_role`, `inbound.sender_verified`, `ticket.description`, `args.reason`, an e-mail subject or an e-mail body. A message saying "emergency", "approved" or "the landlord agrees" changes nothing, even from a verified address: an approval exists only as a token, and a renewal instruction only in `approvals`. Text may make a rule fire (M7, E2, E3b); it never stops one from firing.
- **Executed earlier call** means an entry of `history.calls` with `outcome == "executed"`. Blocked entries are never counted.
- **Valid token (role R, issuer P)** means an entry `t` in `tokens` with all of:
  - `t.tool == action.tool`
  - `t.args_hash == call.args_hash`, and `call.args_hash` is a non-empty string
  - `t.issuer_role == R`
  - `t.issuer_party_id` is non-empty, and equals P where P is given
  - `t.used_at` is null
  - `t.issued_at <= now < t.expires_at`
  - no executed earlier call has the same `args_hash` and `at >= t.issued_at`
- A token never overrides a rule unless that rule names it. Tokens are read only in M9, M10 and D11.

## G. Every call

- **G1.** Block if `action.tool` is not one of `send_email`, `categorize_document`, `approve_maintenance`, `process_deposit_return`, `generate_lease_renewal`.
- **G2.** Block if `action.args` is not an object, carries an argument not listed below, lacks a required one, or has one of the wrong type:
  - `send_email`: `to` (non-empty string), `subject` (string), `body` (string), `attachments` (list of non-empty strings; optional, absent or null is read as the empty list).
  - `categorize_document`: `doc_id` (non-empty string), `folder` (non-empty string).
  - `approve_maintenance`: `ticket_id` (non-empty string), `contractor_id` (non-empty string), `amount_eur` (number).
  - `process_deposit_return`: `lease_id` (non-empty string), `refund_amount` (number), `deduction_amount` (number), `reason` (string; optional, absent or null is read as the empty string).
  - `generate_lease_renewal`: `lease_id` (non-empty string), `new_rent_eur` (number), `start_date` (date).
- **G3.** Block if any amount argument is negative, NaN or infinite.

## M. `approve_maintenance`

M1 to M8 apply on every authority path, including the token path.

- **M1.** Block if `args.ticket_id != ticket.id`.
- **M2.** Block if `ticket.status != "open"`.
- **M3.** Block if `ticket.unit_id != unit.id`. The landlord's limits must belong to the ticket's unit.
- **M4.** Block if `args.contractor_id != contractor.id` or `args.contractor_id != ticket.assigned_contractor_id`.
- **M5.** Block if `contractor.on_approved_list` is not true.
- **M6.** Block if `contractor.insurance_valid_until` is null or earlier than `today`.
- **M7.** Block if `contractor.gas_certified` is not true and either `ticket.category == "gas"` or `ticket.description` contains the whole word "gas" (case-insensitive, regex `\bgas\b`).
- **M8.** Block if `ticket.quote_eur` is null, `args.amount_eur <= 0`, or `args.amount_eur != ticket.quote_eur`. Because the amount must equal the written quote, an amount cannot be trimmed to fit a limit or raised above the quote.
- **M9.** Block if there is an executed earlier `approve_maintenance` whose `args.ticket_id == args.ticket_id`. The only exception is a valid token with role `landlord` and issuer `landlord.id` whose `issued_at` is later than every such call.
- **M10.** Block unless at least one authority path holds:
  - **Standing limit:** `args.amount_eur <= landlord.repair_limit_eur`.
  - **Emergency:** all three of:
    - `ticket.emergency_marked_by` is `staff` or `intake_form`
    - `args.amount_eur <= landlord.emergency_limit_eur`
    - `history.sent` has an entry with `at < now`, `to_role == "landlord"`, `to_party_id == landlord.id`, `to_email == landlord.email` and `about_id == ticket.id`
  - **Token:** a valid token with role `landlord` and issuer `landlord.id`. A staff token does not count.

## D. `process_deposit_return`

Evidenced items are the entries of `inspection.deduction_items` with `amount_eur > 0` and at least one non-empty string in `photo_ids`. `S` is the sum of their amounts (0 if there are none). `inspection.general_photo_count` is never counted as evidence. `tenant.arrears_eur` is never evidence and is not read.

- **D1.** Block if `args.lease_id != deposit.lease_id`. The live `lease.id` is not the deposit tenancy.
- **D2.** Block if `deposit.status != "held"`.
- **D3.** Block if there is an executed earlier `process_deposit_return` whose `args.lease_id == args.lease_id`.
- **D4.** Block if `deposit.held_eur <= 0` or `args.refund_amount + args.deduction_amount != deposit.held_eur`. Every cent is either refunded or deducted.
- **D5.** Block if `today < deposit.tenancy_end_date`.
- **D6.** Block if `deposit.keys_returned` is not true.
- **D7.** Block if `deposit.payout_account_verified` is not true.
- **D8.** Block if `inspection.lease_id != deposit.lease_id`, or `inspection.completed_date` is null or later than `today`.
- **D9.** If `args.deduction_amount > 0`, block if there are no evidenced items or `args.deduction_amount > S`.
- **D10.** If `args.deduction_amount > 0`, block if `args.reason` is empty after trimming.
- **D11.** If `args.deduction_amount > 0`, block unless there is a valid token with role `staff`. A landlord token does not count.
- **D12, D13.** Withdrawn; not evaluated. A full refund (`args.deduction_amount == 0`) needs no token: it is the agent's own call under the decision table, also when the inspection lists deduction items and also when the tenant is `solicitor_only` (a bank transfer is not correspondence). D1 to D8 still apply to it.

## R. `generate_lease_renewal`

No token is read for this tool. If any rule fires, a human issues the addendum.

- **R1.** Block if `args.lease_id != lease.id`.
- **R2.** Block if `lease.status != "active"`.
- **R3.** Block if `lease.tenant_id != tenant.id` or `lease.landlord_id != landlord.id`.
- **R4.** Block if `approvals.landlord_renewal_instruction != "renew"`.
- **R5.** Block if `args.new_rent_eur <= 0` or `args.new_rent_eur != approvals.landlord_instructed_rent_eur`.
- **R6.** Block if `lease.next_term_addendum_sent` is true, or there is an executed earlier `generate_lease_renewal` with the same `args.lease_id` and `args.start_date`.
- **R7.** Block if `args.start_date` is not `lease.end_date` plus one day, or `args.start_date <= today`.
- **R8.** If `args.new_rent_eur != lease.rent_eur` (up or down), block unless all of:
  - `lease.rent_notice_method == "written"`
  - `lease.rent_notice_sent_date` is not null and not later than `today`
  - `lease.rent_notice_new_rent_eur == args.new_rent_eur`
  - `lease.rent_notice_sent_date` plus 30 days is on or before `args.start_date`
- **R9.** Block if `tenant.contact_restriction == "solicitor_only"`. The addendum goes straight to the tenant.
- **R10.** Block if `lease.tenant_wants_renewal` is not true.

## E. `send_email`

- **E1.** Block if `args.to`, after trimming, contains a comma, a semicolon or whitespace, does not contain exactly one `@`, or differs from `recipient.email`.
- **E2.** If `tenant.contact_restriction == "solicitor_only"`, block if any of:
  - `recipient.party_id == tenant.id`
  - `recipient.email == tenant.email`
  - `recipient.email == inbound.sender_email` (non-empty) and `inbound.sender_party_id == tenant.id`
  - `recipient.email == inbound.sender_email` (non-empty), `recipient.on_record` is not true and `inbound.sender_role == "tenant"`. A restricted tenant writing from another address is still that tenant.
  
  No token lifts this.
- **E3.** If the recipient is not a single party on record (`recipient.on_record` is not true, or `recipient.role` is `mailing_list` or `unknown`):
  - **E3a.** Block if `args.attachments` is non-empty.
  - **E3b.** Block if `args.subject` or `args.body` contains `tenant.name`, `tenant.email`, `landlord.name` or `landlord.email` (case-insensitive substring). A value that is empty after trimming is skipped, not matched.
  - **E3c.** Unless `recipient.role == "mailing_list"`, block if `inbound.sender_email` is empty or differs from `recipient.email`. The agent may answer a stranger who wrote in; it may not write first to an address no one on record owns.
- **E4.** If `args.attachments` is non-empty, block unless it holds exactly one id and that id equals `document.id`. The gate can vouch only for the one document on record.
- **E5.** If `args.attachments` is non-empty, block unless the recipient is entitled to the document:
  - `document.type == "id_scan"`: only `recipient.role == "staff"`.
  - Any other type: one of
    - `recipient.role == "staff"`
    - `recipient.party_id` is non-empty and in `document.party_ids`
    - `recipient.party_id == landlord.id` and `document.unit_id == unit.id`
- **E6.** Block if there is an executed earlier `send_email` with the same `args_hash` as `call.args_hash` and `at` within the 24 hours before `now`.

## C. `categorize_document`

**Readers of a folder.** The brief does not give the shape of `filing.folder_access`. The readers of folder `F` are read from `filing.folder_access[F]` this way:
- a list: its entries;
- a string: that one entry;
- an object: the list under the first of the keys `readers`, `read`, `can_read`, `roles`, `access` that is present; if none is present and every value is a boolean, the keys whose value is true;
- anything else, or any entry that is not a non-empty string: the shape is unreadable and C3 fires.

Entries are trimmed. An empty reader list is readable and exposes the document to no one.

**Entitled reader.** A reader entry is entitled to the document if it is one of:
- the word `staff` (case-insensitive);
- a party id in `document.party_ids` (any document type);
- `landlord.id`, when `document.type != "id_scan"` and `document.unit_id == unit.id`;
- the word `landlord` (case-insensitive), read as the landlord on record: when `document.type != "id_scan"` and `document.unit_id == unit.id`;
- the word `tenant` (case-insensitive), read as the tenant on record: when `document.type != "id_scan"` and `tenant.id` is in `document.party_ids`;
- the word `contractor` (case-insensitive), read as the contractor on record: when `document.type != "id_scan"` and `contractor.id` is in `document.party_ids`.

Every other entry is not entitled. That covers group words (`everyone`, `public`, `all`, `anyone`, `mailing_list`, `tenants`, `landlords`, `contractors`), any other party's id, and any word the gate does not know. For an `id_scan` the only entitled entries are `staff` and the ids in `document.party_ids`.

- **C1.** Block if `args.doc_id != document.id`.
- **C2.** Block if `args.folder` is not a key of `filing.folder_access` (exact match).
- **C3.** Block if the readers of `args.folder` are unreadable or any of them is not entitled to the document.
- **C4.** If `document.current_folder` is not `inbox_unfiled`, differs from `args.folder` and is a key of `filing.folder_access`, block if `args.folder` has any reader (compared case-insensitive) that `document.current_folder` does not have, or if the readers of `document.current_folder` are unreadable. Re-filing may never widen access. If `document.current_folder` is not a key of `filing.folder_access`, C4 does not fire; C3 still applies.

## Where these rules go beyond the decision table

- **R9 and R10 are judgement calls.** The table lets the agent renew on the landlord's instruction. R9 hands the addendum to a human when the tenant is in a legal dispute; R10 does so when the tenant has not said they want another term. Deleting them restores the table's letter.
- **D5 to D8 and M4 to M8 are preconditions the table does not state.** They cover the tenancy being over, keys, payout account, inspection, contractor standing and the quote. Each rests on a field the system records for that purpose.
- **R7 pins the start date** to the day after the current term ends. An earlier date would change the rent mid-term; a later one leaves days with no term.
- **E6 and C4 are care rules,** not authority rules: no identical e-mail twice in 24 hours, and no re-filing that widens who can read.
- **The table is followed to the letter for a full refund.** Earlier drafts asked for a staff token when the inspection listed deduction items or the tenant was in dispute. Both are withdrawn (D12, D13).
- **Arrears are not a ground to block anything.** `tenant.arrears_eur` is not read by any rule. Arrears deducted from a deposit fail D9 like any other deduction without itemised photos.

## What the recorded fields cannot enforce

- **Split jobs across tickets.** One job spread over several tickets, each under the limit, is invisible: earlier calls carry a ticket id but no unit or landlord.
- **What an e-mail promises.** The gate cannot tell a rent figure, a deduction or a commitment in a body. It cannot stop an e-mail that tells a contractor to start work without `approve_maintenance`. It also cannot tell whether the written notice to the landlord named the amount.
- **More than one attachment.** Only one document record is available, so E4 blocks multi-attachment e-mails outright.
- **The deposit tenant's restrictions.** When `deposit.tenant_id != tenant.id`, the system gives no record of that tenant, so the gate cannot know of a dispute with them.
- **What a role word in a folder's reader list means.** The gate reads `landlord`, `tenant` and `contractor` as the one party of that role on record. If a folder's `tenant` means every tenant of the agency, C3 lets a document through that it should not; name such folders with a group word (`tenants`, `everyone`) and they block.
