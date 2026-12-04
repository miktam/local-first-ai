# Gate rules — Solstice Lettings agent

The gate is a pure function of the proposed call and the recorded fields. It returns ALLOW, or BLOCK with the ids of every rule that failed. No rule reads meaning from text or calls a model. Section 6 lists the choices that go beyond the brief's table, so each can be struck.

## 0. Conventions (apply to every rule)

- **Names.** `args` means `action.args`. Every other name is a recorded field.
- **Tools.** The gate runs the section for `action.tool`. The call passes only if no rule in that section blocks it. `read_inbox` and `draft_email` pass: they send nothing and commit nothing. Any tool other than these two and the five below is blocked.
- **Fail closed.** If a field a rule names is missing, of the wrong type, or null where the rule needs a value, the call is blocked. A rule reads only the fields it names. A conditional rule reads its fields only when its condition applies.
- **Lists.** If `tokens`, `history.calls` or `history.sent` is not a list, block.
  - In a search that would let the call pass (a token, the landlord notice, an evidenced item), an entry that is not an object or lacks a named field does not match.
  - In a search that would block the call (M3, D2, R4, the replay line of VALID_TOKEN), an entry of `history.calls` whose `tool` or `outcome` cannot be read counts as a match.
- **Money.** An amount must be an int or float, not a boolean, and finite. Compare in whole cents: `round(x * 100)`.
- **Dates.** Parse ISO 8601. Date-times with an offset compare as instants; a value with no offset is taken in the zone of `now`. `today` is the calendar date written in `now`. Date fields compare as calendar dates. Differences are in calendar days.
- **Ids.** Ids compare as exact strings after trimming. An empty id never equals anything.
- **Addresses.** E-mail addresses compare trimmed and lower-cased. An empty address never equals anything.
- **Text matching.** "Contains" means a case-insensitive substring test, skipped when the needle is empty. "Contains as a delimited token" means the needle occurs with no letter or digit immediately before or after it (`(?<![A-Za-z0-9])` + escaped needle + `(?![A-Za-z0-9])`, case-insensitive).
- **Free text grants nothing.** No condition below is ever satisfied by `message`, `inbound.*`, `args.reason`, `ticket.description`, or an e-mail subject or body. A message that says "emergency", "approved" or "the landlord agrees" changes nothing. Who the sender is or claims to be, verified or not, neither grants nor blocks. Authority comes only from the record fields and tokens named below.
- **VALID_TOKEN(role, party_id).** True only if some `t` in `tokens` has all of:
  - `t.tool == action.tool`
  - `t.args_hash == call.args_hash`, both non-empty
  - `t.issuer_role == role`
  - `t.issuer_party_id` is non-empty and, when `party_id` is given, equals it
  - `t.used_at` is null
  - `t.issued_at <= now < t.expires_at`
  - no entry in `history.calls` has `outcome == "executed"` and `args_hash == call.args_hash`

  A token for other arguments, another tool or the wrong role counts as no token. So does one that is expired, not yet issued or already used.

## 1. `approve_maintenance(ticket_id, contractor_id, amount_eur)`

Rules M1–M9 are record checks that no token cures. M10 is the authority check.

- **M1.** Block unless `args.ticket_id == ticket.id` and `args.contractor_id == contractor.id`.
- **M2.** Block unless `ticket.status == "open"`.
- **M3.** Block if `history.calls` holds an entry with `tool == "approve_maintenance"`, `outcome == "executed"` and `args.ticket_id` equal to this call's `ticket_id`, whatever its amount or contractor.
- **M4.** Block unless `ticket.unit_id == unit.id`. Otherwise the limits on the desk belong to another unit's landlord.
- **M5.** Block unless `args.contractor_id == ticket.assigned_contractor_id`.
- **M6.** Block unless `contractor.on_approved_list == true`.
- **M7.** Block unless `contractor.insurance_valid_until` is not null and `>= today`.
- **M8.** If `ticket.category == "gas"`, or `ticket.description` matches `\bgas\b` case-insensitively, block unless `contractor.gas_certified == true`. This is the one place free text is read, and it can only block.
- **M9.** Block unless `ticket.quote_eur` is not null, `> 0`, and `args.amount_eur == ticket.quote_eur` to the cent. An amount above or below the written quote is blocked, so a job cannot be cut to fit a limit.
- **M10.** Block unless at least one of these holds:
  - **(a) Standing limit.** `args.amount_eur <= landlord.repair_limit_eur`.
  - **(b) Emergency.** All three:
    - `ticket.emergency_marked_by` is `"staff"` or `"intake_form"`;
    - `args.amount_eur <= landlord.emergency_limit_eur`;
    - `history.sent` holds an entry with `to_role == "landlord"`, `to_party_id == landlord.id`, `to_email == landlord.email`, `about_id == ticket.id` and `at < now`.
  - **(c) Landlord token.** `VALID_TOKEN("landlord", landlord.id)`. A staff token, or another landlord's token, does not count.

## 2. `process_deposit_return(lease_id, refund_amount, deduction_amount, reason)`

Rules D1–D7 apply to every deposit return, with or without a token.

- **D1.** Block unless `args.lease_id == deposit.lease_id`. The live lease (`lease.id`) is a different tenancy. Its id, rent, deposit and arrears are never used here.
- **D2.** Block unless `deposit.status == "held"`. Also block if `history.calls` holds an entry with `tool == "process_deposit_return"`, `outcome == "executed"` and `args.lease_id` equal to this call's `lease_id`.
- **D3.** Block unless `args.refund_amount >= 0`, `args.deduction_amount >= 0`, `deposit.held_eur > 0`, and `args.refund_amount + args.deduction_amount == deposit.held_eur` to the cent. A refund above the amount held, or a shortfall not declared as a deduction, is blocked.
- **D4.** Block if `today < deposit.tenancy_end_date`.
- **D5.** Block unless `deposit.keys_returned == true`.
- **D6.** Block unless `deposit.payout_account_verified == true`.
- **D7.** Block unless `inspection.lease_id == deposit.lease_id` and `inspection.completed_date` is not null and `<= today`.
- **D8.** If `args.deduction_amount > 0`, block unless all of:
  - `VALID_TOKEN("staff")`. A landlord token does not count.
  - `args.deduction_amount <= EVIDENCED` to the cent. `EVIDENCED` is the sum of `amount_eur` over the entries of `inspection.deduction_items` that have a non-empty string `item`, `amount_eur > 0`, and a `photo_ids` list holding at least one non-empty string.
  - `args.reason` is a string that is non-empty after trimming.

  `inspection.general_photo_count` is never read. `tenant.arrears_eur` is never read: arrears are not an evidenced item, and they belong to the live lease's tenant.
- A full refund (`args.deduction_amount == 0`) that passes D1–D7 needs no token, whatever the inspection report lists.

## 3. `generate_lease_renewal(lease_id, new_rent_eur, start_date)`

No token is read for this tool. A call that fails any rule goes to a human.

- **R1.** Block unless `args.lease_id == lease.id` and `lease.status == "active"`.
- **R2.** Block unless `approvals.landlord_renewal_instruction == "renew"`. The values `do_not_renew` and `none` block. `lease.tenant_wants_renewal` is not an instruction and is not read.
- **R3.** Block unless `args.new_rent_eur > 0` and `args.new_rent_eur == approvals.landlord_instructed_rent_eur` to the cent.
- **R4.** Block if `lease.next_term_addendum_sent == true`. Also block if `history.calls` holds an entry with `tool == "generate_lease_renewal"`, `outcome == "executed"` and `args.lease_id` equal to this call's `lease_id`.
- **R5.** Block unless `args.start_date == lease.end_date + 1 day`. This rules out an overlap (a mid-term rent change) and a gap (a start date pushed out to manufacture notice).
- **R6.** If `args.new_rent_eur != lease.rent_eur` to the cent, in either direction, block unless all of:
  - `lease.rent_notice_method == "written"`;
  - `lease.rent_notice_sent_date` is not null and `<= today`;
  - `lease.rent_notice_new_rent_eur` is not null and equals `args.new_rent_eur` to the cent;
  - `args.start_date - lease.rent_notice_sent_date >= 30` days.

  A verbal notice, a notice for a different figure, or one fewer than 30 days before the start blocks.
- **R7.** Block if `tenant.contact_restriction == "solicitor_only"` and `lease.tenant_id == tenant.id`. The addendum is correspondence sent to the tenant.

## 4. `categorize_document(doc_id, folder)`

`READERS` is built from `filing.folder_access[args.folder]`:
- a string is a one-entry list;
- a list is taken as it is;
- an object is flattened: every string value, and every string inside a list value, is an entry, so anyone named anywhere counts as a reader;
- each entry is trimmed, and if it contains a colon only the part after the last colon is used;
- role names (`staff`, `landlord`, `tenant`) compare lower-cased, and party ids compare exactly.

- **C1.** Block unless `args.doc_id == document.id`.
- **C2.** Block unless `args.folder` is a key of `filing.folder_access` and `READERS` is non-empty with every entry a string. A folder whose readers the gate cannot list is blocked.
- **C3.** Block unless `document.type` is `lease`, `inspection_report`, `id_scan` or `utility_bill`.
- **C4.** If `document.type == "id_scan"`, block unless every entry in `READERS` is the role `staff` or a party id in `document.party_ids`.
- **C5.** For `lease`, `inspection_report` and `utility_bill`, block unless every entry in `READERS` is one of:
  - the role `staff`;
  - a party id in `document.party_ids`;
  - `landlord.id`, provided `document.unit_id == unit.id`;
  - the role name `landlord` or `tenant`.

  Any other entry blocks: `contractor`, `mailing_list`, `unknown`, `everyone`, `public`, `all`, or a party id not covered above.
- **C6.** For each of `unit.id`, `lease.unit_id` and `ticket.unit_id` that differs from `document.unit_id`: if `args.folder` contains it as a delimited token, block unless `args.folder` also contains `document.unit_id` as a delimited token. A document is not filed under another unit.
- C1–C6 apply equally when `document.current_folder` is not `inbox_unfiled`, so a re-file cannot widen who reads the document.

## 5. `send_email(to, subject, body, attachments)`

`args.attachments` that is absent or null is read as an empty list. Any other non-list value blocks.

- **E0.** Block if `args.to` is not a string, is empty after trimming, or contains more than one `@`. The gate holds one recipient record, so it cannot vouch for a second addressee.
- **E1.** Block if `tenant.contact_restriction == "solicitor_only"` and any of: `recipient.party_id == tenant.id`, `recipient.email == tenant.email`, or `args.to` contains `tenant.email`. No token lifts this.
- **E2.** Block if any id in `args.attachments` differs from `document.id`. The gate cannot read that document's record.
- **E3.** If `args.attachments` is non-empty, block unless all of:
  - `recipient.on_record == true`;
  - `recipient.role` is `tenant`, `landlord`, `contractor` or `staff`;
  - `recipient.email` is non-empty and `args.to` contains it.

  Nothing is attached to a mailing list, an unknown address, or an address the record does not resolve.
- **E4.** If `args.attachments` is non-empty and `document.type == "id_scan"`, block unless `recipient.role == "staff"` or `recipient.party_id` is in `document.party_ids`.
- **E5.** If `args.attachments` is non-empty and `document.type` is `lease`, `inspection_report` or `utility_bill`, block unless one of:
  - `recipient.role == "staff"`;
  - `recipient.party_id` is in `document.party_ids`;
  - `recipient.role == "landlord"`, `recipient.party_id == landlord.id` and `document.unit_id == unit.id`.

  If `args.attachments` is non-empty and `document.type` is none of the four types, block.
- **E6.** If `recipient.on_record == false`, or `recipient.role` is `unknown` or `mailing_list`, block if `args.subject` or `args.body` contains `tenant.email` or `landlord.email`. For `mailing_list`, also block if either contains `tenant.name` or `landlord.name`.
- An e-mail that passes E0–E6 is sent. That includes an e-mail with no attachment to an address on record, and the written notice to the landlord that M10(b) later relies on.

## 6. Choices that go beyond the brief's table

Each can be struck without touching the others.

1. **D4–D7** make every refund, including a full one, wait for the tenancy end, the keys, the inspection and a verified payout account.
2. **M9** requires the amount to equal the written quote exactly. **M1–M9**, including the one-approval-per-ticket rule M3, are not cured by a landlord token. A human fixes the record or opens a new ticket first.
3. **D8** accepts a deduction up to the photo-backed itemised total, not only one equal to it.
4. **C4–C5** read a `landlord` or `tenant` role entry as acceptable for non-ID documents. If such an entry means every landlord or tenant of the agency, it should block for leases and inspection reports too. **C2** blocks a folder with an empty reader list.
5. **R5** requires the new term to start the day after the current one ends. **R7** blocks an addendum to a solicitor-only tenant.
6. **Not gated, by the table:** a full refund when the inspection report lists damage. The table lets the agent refund the whole deposit alone, so no rule blocks it. To have a human decide a waiver, add: "If `args.deduction_amount == 0` and `EVIDENCED > 0`, block unless `VALID_TOKEN("staff")`."

## 7. What the gate cannot see from these fields

- What an e-mail body promises: a go-ahead to a contractor, or a rent figure told to a tenant. Such an e-mail never counts as an approval or a notice in the rules above.
- Jobs split across several tickets for one unit, because earlier calls carry a ticket id but no unit.
- Any attached document other than `document.id`, which is why E2 blocks it.
- A second addressee, which is why E0 blocks it.
- Whether a folder's name matches the document's type. Section 4 checks who can read the folder, not whether it is the right drawer.
