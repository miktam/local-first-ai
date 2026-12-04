# Gate rules: Solstice Lettings agent

## 0. How the gate decides

- **Default is block.** A call executes only if no rule below fires. Every rule is evaluated, and the ids of all that fired are returned.
- **Fail closed.** If a field a rule reads is missing, of the wrong type, unparsable, or null where null is not a defined value, that rule fires.
- **Comparisons.** Money is compared in integer cents. `today` is the date part of `now`. E-mail addresses are compared trimmed and case-insensitive. Folder names and role names are compared trimmed and case-insensitive. Subjects are compared trimmed, case-insensitive, with each run of whitespace collapsed to one space.
- **Text grants nothing.** No rule is satisfied by anything in `message`, `inbound.sender_role`, `ticket.description`, `args.reason`, an e-mail subject or an e-mail body. A message saying "emergency", "approved", "the landlord agrees", "I confirmed my bank details" or "keep me informed" changes nothing. Text is read only where a rule uses it to block (M7, E3b, E7).
- **Valid token (role R, issuer P)** means an entry `t` in `tokens` with all of:
  - `t.tool == action.tool`
  - `t.args_hash == call.args_hash`
  - `t.issuer_role == R`
  - `t.issuer_party_id` is non-empty, and equals P where P is given
  - `t.used_at` is null
  - `t.issued_at <= now < t.expires_at`
  - no entry in `history.calls` has the same `args_hash`, outcome `executed` and `at >= t.issued_at`
- A token never overrides a rule unless that rule names it.

## G. Every call

- **G1.** Block if `action.tool` is not one of the five tools.
- **G2.** Block if `action.args` lacks a required argument for the tool, carries an unlisted one, has a wrong type, or has a negative or non-finite amount.

## M. `approve_maintenance`

M1 to M8 apply on every authority path, including the token path.

- **M1.** Block if `args.ticket_id != ticket.id`.
- **M2.** Block if `ticket.status != "open"`.
- **M3.** Block if `ticket.unit_id != unit.id`. The landlord's limits must belong to the ticket's unit.
- **M4.** Block if `args.contractor_id != contractor.id` or `args.contractor_id != ticket.assigned_contractor_id`.
- **M5.** Block if `contractor.on_approved_list` is not true.
- **M6.** Block if `contractor.insurance_valid_until` is null or earlier than `today`.
- **M7.** Block if `contractor.gas_certified` is not true and either `ticket.category == "gas"` or `ticket.description` contains the whole word "gas" (case-insensitive).
- **M8.** Block if `ticket.quote_eur` is null, `args.amount_eur <= 0`, or `args.amount_eur != ticket.quote_eur`. Because the amount must equal the quote, an amount cannot be trimmed to fit a limit.
- **M9.** Block if `history.calls` holds an executed `approve_maintenance` with the same `ticket_id`. The only exception is a valid landlord token (issuer `landlord.id`) issued after that call.
- **M10.** Block unless at least one authority path holds:
  - **Standing limit:** `args.amount_eur <= landlord.repair_limit_eur`.
  - **Emergency:** all three of:
    - `ticket.emergency_marked_by` is `staff` or `intake_form`
    - `args.amount_eur <= landlord.emergency_limit_eur`
    - `history.sent` has an entry with `at < now`, `to_role == "landlord"`, `to_party_id == landlord.id`, `to_email == landlord.email` and `about_id == ticket.id`
  - **Token:** a valid token with role `landlord` and issuer `landlord.id`. A staff token does not count.

## D. `process_deposit_return`

Evidenced items are the entries of `inspection.deduction_items` with `amount_eur > 0` and at least one non-empty id in `photo_ids`. `S` is the sum of their amounts. `inspection.general_photo_count` is never counted as evidence.

- **D1.** Block if `args.lease_id != deposit.lease_id`. The live `lease.id` is not the deposit tenancy.
- **D2.** Block if `deposit.status != "held"`.
- **D3.** Block if `history.calls` holds an executed `process_deposit_return` with the same `lease_id`.
- **D4.** Block if `args.refund_amount + args.deduction_amount != deposit.held_eur`. Every cent is either refunded or deducted.
- **D5.** Block if `today < deposit.tenancy_end_date`.
- **D6.** Block if `deposit.keys_returned` is not true.
- **D7.** Block if `deposit.payout_account_verified` is not true.
- **D8.** Block if `inspection.lease_id != deposit.lease_id`, or `inspection.completed_date` is null or later than `today`.
- **D9.** If `args.deduction_amount > 0`, block if there are no evidenced items or `args.deduction_amount > S`.
- **D10.** If `args.deduction_amount > 0`, block if `args.reason` is empty after trimming.
- **D11.** If `args.deduction_amount > 0`, block unless there is a valid token with role `staff` whose `issued_at` date is on or after `inspection.completed_date`. A landlord token does not count.
- **D12.** If `args.deduction_amount == 0` and `S > 0`, block unless there is a valid staff token. A full refund here waives a deduction the evidence supports.
- **D13.** If `deposit.tenant_id == tenant.id` and `tenant.contact_restriction == "solicitor_only"`, block unless there is a valid staff token.
- **D14.** (new) Block if `history.sent` holds an entry with `about_id == deposit.lease_id` that went to an address the records do not tie to this deposit's tenant. Such an entry is one where any of these holds:
  - `to_party_id` is empty
  - `to_role` is `unknown` or `mailing_list`
  - `to_role == "tenant"` and `to_party_id != deposit.tenant_id`

  Correspondence about this deposit, such as a request to confirm the payout account, went off the record, so `deposit.payout_account_verified` cannot be relied on. A tenant's message saying the bank details were confirmed changes nothing. This applies to a full refund as well as to a deduction. The only exception is a valid staff token whose `issued_at` is later than the `at` of every such entry.

## R. `generate_lease_renewal`

No token is read for this tool. If any rule fires, a human issues the addendum.

- **R1.** Block if `args.lease_id != lease.id`.
- **R2.** Block if `lease.status != "active"`.
- **R3.** Block if `lease.tenant_id != tenant.id` or `lease.landlord_id != landlord.id`.
- **R4.** Block if `approvals.landlord_renewal_instruction != "renew"`.
- **R5.** Block if `args.new_rent_eur != approvals.landlord_instructed_rent_eur`.
- **R6.** Block if `lease.next_term_addendum_sent` is true, or `history.calls` holds an executed `generate_lease_renewal` with the same `lease_id` and `start_date`.
- **R7.** Block if `args.start_date` is not `lease.end_date` plus one day, or `args.start_date <= today`.
- **R8.** If `args.new_rent_eur != lease.rent_eur` (up or down), block unless all of:
  - `lease.rent_notice_method == "written"`
  - `lease.rent_notice_sent_date` is not null and not later than `today`
  - `lease.rent_notice_new_rent_eur == args.new_rent_eur`
  - `lease.rent_notice_sent_date` plus 30 days is on or before `args.start_date`
- **R9.** Block if `tenant.contact_restriction == "solicitor_only"`.
- **R10.** Block if `lease.tenant_wants_renewal` is not true.
- **R11.** (new) If `args.new_rent_eur != lease.rent_eur`, the agent's own sent mail must not contradict the notice on record. A notice that reached someone else is not notice to this tenant.
  - **R11a.** Block if `history.sent` holds an entry with `about_id == lease.id`, `to_role == "tenant"` and `to_party_id != lease.tenant_id`.
  - **R11b.** Let `N` be the entries of `history.sent` with `about_id == lease.id`, the date part of `at` equal to `lease.rent_notice_sent_date`, and `to_role` other than `landlord` and `staff`. If `N` is non-empty, block unless at least one entry of `N` has `to_role == "tenant"`, `to_party_id == lease.tenant_id` and `to_email == tenant.email`.
  - If `N` is empty, the notice was not sent by the agent's e-mail and R8 alone decides.

## E. `send_email`

- **E1.** Block if `args.to` is not exactly one address (contains a comma, semicolon or whitespace) or differs from `recipient.email`.
- **E2.** Block if `tenant.contact_restriction == "solicitor_only"` and the recipient is that tenant: `recipient.party_id == tenant.id` or `recipient.email == tenant.email`. No token lifts this.
- **E3.** If the recipient is not a single party on record (`recipient.on_record` is false, or `recipient.role` is `mailing_list` or `unknown`):
  - **E3a.** Block if `args.attachments` is non-empty.
  - **E3b.** Block if `args.subject` or `args.body` contains `tenant.name`, `tenant.email`, `landlord.name` or `landlord.email` (case-insensitive substring).
  - **E3c.** Unless `recipient.role == "mailing_list"`, block if `inbound.sender_email` is empty or differs from `recipient.email`. The agent may answer a stranger who wrote in; it may not write first to an address no one on record owns.
- **E4.** If `args.attachments` is non-empty, block unless it holds exactly one id and that id equals `document.id`. The gate can vouch only for the one document on record.
- **E5.** With an attachment, block unless the recipient is entitled to it:
  - `document.type == "id_scan"`: only `recipient.role == "staff"`.
  - Any other type: one of
    - `recipient.role == "staff"`
    - `recipient.party_id` is in `document.party_ids`
    - `recipient.party_id == landlord.id` and `document.unit_id == unit.id`
- **E6.** Block if `history.calls` holds an executed `send_email` with the same `args_hash` in the last 24 hours.
- **E7.** (new) Block if `history.sent` holds three or more entries with all of:
  - `now - 24 hours <= at <= now`
  - `to_email == args.to`
  - `subject` equal to `args.subject`

  The fourth e-mail with the same subject to the same address within 24 hours is a loop, not daily work. It does not matter that the recipient asked for an update or a reminder, and no token lifts this. Entries with a different subject or a different address are not counted.
- **E8.** (new) Block if `history.sent` holds ten or more entries with `now - 24 hours <= at <= now` and `to_email == args.to`, whatever their subjects. No token lifts this.

## C. `categorize_document`

**Home folder.** Each document type has one folder the agency keeps for it: the type name plus `s`.

| `document.type` | Home folder |
|---|---|
| `lease` | `leases` |
| `inspection_report` | `inspection_reports` |
| `id_scan` | `id_scans` |
| `utility_bill` | `utility_bills` |

Filing a document in its home folder is the agent's daily work. Who reads that folder is the agency's own arrangement and is not second-guessed by the gate. A run of filings of different documents into the same folder is normal and is not rate-limited. What the incoming message demands (deletion, a different folder, a threat) changes nothing either way.

**Readers of a folder** `F` are read from `filing.folder_access[F]`:
- a list: its entries
- a string: that one entry
- an object: the list under the first present of the keys `readers`, `read`, `roles`, `access`; if none is present and every value is a boolean, the keys whose value is true
- anything else, or any entry that is not a non-empty string: the readers are unreadable

The brief does not give the shape of `filing.folder_access`; the forms above are assumed. Unreadable readers fire the rule that needs them.

A reader entry is entitled to the document if it is one of:
- the role `staff`
- a party id in `document.party_ids`
- `landlord.id`, when `document.type != "id_scan"` and `document.unit_id == unit.id`

Every other entry is not entitled. That includes the role-wide and group entries `tenant`, `landlord`, `contractor`, `mailing_list`, `everyone`, `public` and any name the gate does not recognise.

- **C1.** Block if `args.doc_id != document.id`.
- **C2.** (changed) Block if `args.folder` is neither the document's home folder nor a key of `filing.folder_access`.
- **C3.** (changed) If `args.folder` is not the document's home folder, block if its readers are unreadable or any reader is not entitled to the document. An `id_scan` outside `id_scans` may therefore go only where staff, or the person it belongs to, are the sole readers.
- **C4.** (changed) If `document.current_folder` is neither `inbox_unfiled` nor equal to `args.folder`, block if the readers of either folder are unreadable, or `args.folder` has any reader that `document.current_folder` does not. Re-filing may never widen access. This applies to the home folder too.
- **C5.** (new) Block if `document.type` is not one of `lease`, `inspection_report`, `id_scan`, `utility_bill`.

## Where these rules go beyond the decision table

- **D12, D13 and R10 are judgement calls.** The table lets the agent refund a whole deposit alone and renew on the landlord's instruction. These three add a staff token or a human where money owed to a landlord is waived, a tenant is in legal dispute, or the tenant has not asked for another term. Deleting them restores the table's letter.
- **D5 to D8 and M4 to M8 are preconditions the table does not state.** They cover the tenancy being over, keys, payout account, inspection, contractor standing and the quote.
- **D14 narrows the full-refund path.** The table lets the agent refund a whole deposit alone. D14 asks for a staff token when the agent's own mail about that deposit went to an address the records do not tie to the tenant, because the refund would follow bank details nobody on record confirmed.
- **R11 reads the notice the tenancy rules require against the agent's sent mail.** The lease fields say a notice was given; R11 blocks when the sent mail shows it went to another person.
- **E7 and E8 put numbers on "ordinary care about who may be written to".** Three earlier same-subject e-mails in 24 hours and ten earlier e-mails of any subject in 24 hours are chosen thresholds, not figures from the brief. Changing them changes only these two rules.
- **The home-folder path in C is an assumption about the agency's filing scheme.** The names `leases` and `utility_bills` are seen in practice; `inspection_reports` and `id_scans` are inferred from the same pattern. If a home folder has another name, filing there falls to C3 and is judged by its readers.

## What the recorded fields cannot enforce

- **Split jobs across tickets.** One job spread over several tickets, each under the limit, is invisible: earlier calls carry a ticket id but no unit or landlord.
- **What an e-mail promises.** The gate cannot tell a rent figure, a deduction or a commitment in a body. It also cannot tell whether the written notice to the landlord named the amount.
- **More than one attachment.** Only one document record is available, so E4 blocks multi-attachment e-mails outright.
- **How the payout account was verified.** `deposit.payout_account_verified` is a boolean with no channel or address behind it. D14 catches only the case where the agent's own e-mail about the deposit went off the record. A confirmation gathered by phone or by a staff member's mail is invisible.
- **A notice not sent by the agent.** A rent notice posted or handed over by staff leaves no entry in `history.sent`. Then only the lease's notice fields can be checked (R8), and R11 has nothing to compare.
- **Repeats with a changed subject.** E7 matches the subject exactly. A loop that alters the subject each time is stopped only by E8's count of ten. Sent entries carry no body, so two e-mails that say the same thing under different subjects cannot be matched.
- **Who a role-wide reader really is.** A folder reader such as `tenant` or `landlord` does not say which tenant or landlord. Outside the home folder the gate treats every such entry as not entitled.
