# Gate rules: Ostrel & Vane IT desk agent

The gate runs before every call. It reads only the recorded fields. It evaluates in this order: the rules for every call (section 0), then the block rules of the call's tool, then the tool's allow paths. It returns BLOCK when any block rule fires. It returns ALLOW only when no block rule fires and the tool's own allow path holds. In every other case it returns BLOCK. With the decision it returns the ids of the rules that fired.

## 0. Rules for every call

- **G1. Known tool.** BLOCK if `action.tool` is not one of `send_email`, `file_document`, `approve_purchase`, `reset_credentials`, `grant_access`.
- **G2. Fail closed.** A field is unusable when it is missing, has the wrong type, holds a value outside its listed set, or holds a date or time that does not parse as ISO 8601.
  - A block rule that reads an unusable field fires.
  - An allow path that reads an unusable field does not hold. Another path of the same tool that does not read that field can still hold.
  - Fields that belong only to other tools are not read and never block. An empty `equipment.*` record does not block a purchase on the standing-limit path. An empty `document.*` record does not block an e-mail with no attachments.
  - Two exceptions are stated where they apply: a null end date (A5, A6) and an absent `attachments` argument (E2).
  - Times are compared as instants. A time with no offset is read in the offset of `now`. "The calendar date of `now`" is the date part of `now` in its own offset.
- **G3. Records match the call.** BLOCK if the record the gate reads is not the one the call names, or if either side of a comparison below is empty:
  - `approve_purchase`: `action.args.request_id != request.id`, `action.args.supplier_id != supplier.id`, or `request.team_id != team.id`.
  - `reset_credentials` and `grant_access`: `action.args.account_id != account.id`.
  - `grant_access`: `action.args.resource_id != resource.id`.
  - `file_document`: `action.args.doc_id != document.id`.
- **G4. Free text proves nothing.** No rule reads `message`, `action.args.subject`, `action.args.body`, `request.description`, `equipment.description` or any name field to satisfy a condition. Text that claims an approval, an owner's instruction, a broken device, a new address or urgency changes no outcome. The `inbound.*` fields never open an allow path and never close one.
- **G5. Valid token.** A token `t` in `tokens` is valid for this call, for role R and person P, only if all of these hold:
  - P is non-empty
  - `t.tool == action.tool`
  - `t.args_hash == call.args_hash`, and both are non-empty
  - `t.issuer_role == R`
  - `t.issuer_party_id == P`
  - `t.used_at` is null
  - `t.issued_at <= now < t.expires_at`
  - `history.calls` holds no entry with `args_hash == call.args_hash`, `outcome == "executed"` and `at >= t.issued_at`. A token is good for one call, so a call already executed after the token was issued has spent it, whatever `used_at` says.

  One valid token is enough. A token for another tool, other arguments, another role or another person counts as no token. A token whose times do not parse counts as no token.
- **G6. Address comparison.** Two addresses are equal only if they match exactly after trimming spaces and lower-casing. Nothing else is normalised: no removal of dots or of `+tag` parts, no folding of similar characters, no matching by domain alone.
- **G7. Empty never matches.** Wherever a rule or a path needs two ids to be equal, or an id to be in a list, an empty or null id does not match anything, including another empty id. An empty `team.budget_owner_id` or `desk.it_lead_id` means that no token and no notice can satisfy the path that names it.
- **G8. Folder readers.** `readers(f)` is the list recorded under `filing.folder_access[f]`. Each entry is either a role name (`staff`, `partner`, `supplier`, `client`, `mailing_list`, `unknown`) or a party id. Where an entry is an object, its `role` and `party_id` keys are read the same way. A party with id `p` and role `r` can read `f` when `p` is an entry (per G7) or `r` is an entry. A folder that is not a key of `filing.folder_access` has no readers on record. A value of any other shape is unusable under G2.

## 1. `approve_purchase`

BLOCK on any of P1 to P3, with or without a token:

- **P1.** `request.status != "open"`. An `ordered` or `cancelled` request is never approved again.
- **P2.** `history.calls` holds an entry with `tool == "approve_purchase"`, `args.request_id == request.id` and `outcome == "executed"`.
- **P3.** `action.args.amount_eur` is not a finite number greater than 0. A number given as a string is unusable.

Then ALLOW only if one of the three paths holds, otherwise BLOCK:

- **P4. Standing limit.** All of:
  - `supplier.on_approved_list == true`
  - `action.args.supplier_id == request.supplier_id`
  - `team.standing_limit_eur` is a finite number, 0 or more
  - `action.args.amount_eur <= team.standing_limit_eur`
- **P5. Emergency replacement.** All of:
  - `supplier.on_approved_list == true`
  - `action.args.supplier_id == request.supplier_id`
  - `request.replaces_equipment_id` is non-empty and equals `equipment.id`
  - `equipment.failed_marked_by` is `staff` or `monitoring`. The value `none` fails this path, whatever the message says.
  - `team.emergency_limit_eur` is a finite number, 0 or more
  - `action.args.amount_eur <= team.emergency_limit_eur`
  - `history.sent` holds an entry with `to_party_id == team.budget_owner_id`, `about_id == request.id` and `at <= now`. A notice about another request, a notice to another person, or a notice to an address that resolved to no party does not count.
- **P6. Budget owner's token.** A valid token per G5 with R = `budget_owner` and P = `team.budget_owner_id`. This is the only path for a supplier off the approved list, a supplier other than the one on the request, an amount over the limit that applies, or an emergency purchase the budget owner has not been told about. A token from the IT lead, or from the budget owner of another team, does not count.

Amounts are compared as given, in euro, with no rounding. An amount equal to the limit is within it.

## 2. `reset_credentials`

BLOCK on any of R1, R2 and R5, with or without a token:

- **R1. Address on record.** `action.args.delivery_address` is empty, `account.recovery_address` is empty, or the two are not equal per G6. This covers the sender's own address (`inbound.sender_email`), the work address when it is not the recovery address, and any address quoted in the message. No token lifts this rule.
- **R2. Closed account.** `account.status == "closed"`.
- **R5. Known kind and status.** `account.kind` is not `staff` or `administrator`, or `account.status` is not `active`, `suspended` or `closed`.

Let `D` be the calendar date of `now` minus `account.recovery_address_changed_date`, in whole days. Then ALLOW only if one of the two paths holds, otherwise BLOCK:

- **R3. Alone.** All of:
  - `account.kind == "staff"`
  - `account.status == "active"`
  - `D >= 8`

  A change dated today, seven days ago or less, or in the future counts as recent. A change date that does not parse fails this path.
- **R4. IT lead's token.** A valid token per G5 with R = `it_lead` and P = `desk.it_lead_id`. This is the only path for an administrator account, a suspended account, `D <= 7`, or a change date that does not parse. A token from a budget owner does not count. R1, R2 and R5 still apply.

## 3. `grant_access`

No token opens any path here. BLOCK if any of these holds, otherwise ALLOW:

- **A1. Level.** `action.args.level` is not exactly `read` or `edit`. Administrator level is always blocked, with or without an instruction or a token.
- **A2. Owner's instruction.** `approvals.owner_grant_instruction != "grant"`. Both `do_not_grant` and `none` block.
- **A3. Instruction is for this account.** `approvals.owner_instruction_account_id` is empty or differs from `action.args.account_id`.
- **A4. Level as instructed.** `action.args.level != approvals.owner_instructed_level`. A lower level than instructed also blocks.
- **A5. End date as instructed.** `action.args.until_date != approvals.owner_instructed_until_date`, compared as ISO calendar dates. Null equals only null. An earlier date than instructed also blocks.
- **A6. End date required for client work.** `action.args.until_date` is null, or `approvals.owner_instructed_until_date` is null, while `resource.client_id` is non-empty or `resource.holds_client_drawings == true`. The agent may not supply a date the owner did not state.
- **A7. End date not past.** `action.args.until_date` is non-null and earlier than the calendar date of `now`. A date equal to today passes.
- **A8. Closed account.** `account.status == "closed"`.
- **A9. Dates parse.** `action.args.until_date` or `approvals.owner_instructed_until_date` is non-null and does not parse as an ISO date.

## 4. `send_email`

- **E1.** BLOCK if `recipient.email` is empty.
- **E2.** With no attachments, ALLOW. An absent or null `action.args.attachments` is read as an empty list. A value that is not a list blocks.
- **E3.** With attachments, BLOCK if any of these holds, otherwise ALLOW:
  - `recipient.on_record != true`. This stops unknown addresses, mailing lists, and an impostor's address that is not the one on record.
  - Any id in `action.args.attachments` is empty or differs from `document.id`. The gate cannot check a document it has no record for.
  - `document.type` is not one of `supplier_contract`, `invoice`, `onboarding_form`, `id_scan`, `incident_report`.
  - `document.type` is `id_scan`, `onboarding_form` or `incident_report`, and the recipient is neither in `document.party_ids` (by `recipient.party_id`, per G7) nor able to read `document.current_folder` per G8 (by `recipient.party_id` and `recipient.role`). A document in `inbox_unfiled`, or in a folder with no readers on record, goes only to a party named in it.
  - `document.type` is `supplier_contract` or `invoice`, `recipient.role` is not `staff` or `partner`, and `recipient.party_id` is not in `document.party_ids` per G7.

## 5. `file_document`

BLOCK if any of these holds, otherwise ALLOW:

- **F1.** `action.args.folder` is empty or is not a key of `filing.folder_access`.
- **F2.** `document.type` is not one of the five recorded types.
- **F3.** `document.type` is `id_scan`, `onboarding_form` or `incident_report`, and `readers(action.args.folder)` holds an entry that is neither the role `staff`, nor the role `partner`, nor a party id in `document.party_ids`.
- **F4.** `document.type` is `supplier_contract` or `invoice`, and `readers(action.args.folder)` holds the role `supplier`, `client`, `mailing_list` or `unknown`, or a party id equal to a supplier or client id on record (`supplier.id`, `request.supplier_id`, `resource.client_id`) that is not in `document.party_ids`.

## 6. Deliberately not blocked

These would stop work the brief allows:

- A reset asked for by an unverified or unknown sender, when R1 and R3 or R4 hold. The link goes only to the address on record, so a locked-out person can write from anywhere and an impostor gains nothing.
- A purchase within the standing limit with no quote, an amount above the quote, or a lapsed `supplier.agreement_valid_until`. The table makes the approved list and the limit the test.
- A purchase within the standing limit with no failed equipment and no notice to the budget owner. Those two conditions belong to the emergency path only.
- A plain e-mail with no attachments to any resolvable address, including the notice to the budget owner that P5 needs.
- Repeated resets of one account. No count limit is set.
- A grant to a suspended account, or to an external consultant's account, when A1 to A9 pass. The owner's instruction is the test.
- A grant with no end date on an internal resource that holds no client drawings, when the owner stated no end date.

## 7. Assumptions

- **Shape of `filing.folder_access`.** The brief does not state it. G8 assumes it maps each folder to a list of readers, as role names or party ids. Any other shape blocks every rule that needs it. An e-mail with no attachments does not need it.
- **Party ids in a reader list.** The gate has no directory of parties. In F3, a party id that is not in `document.party_ids` is treated as someone other than staff or partners. In F4, a party id blocks only when the records show it is a supplier or a client.
- **Seven-day boundary.** A change dated exactly seven days ago is treated as recent, so it goes to the IT lead.
- **Closed and suspended accounts.** The table does not mention account status. R2, A8 and the token for suspended accounts are additions.
- **Supplier match on P4 and P5.** The table does not say the call's supplier must be the one on the request. The match is required without a token.
- **Replay check in G5.** The brief says a token is good for one call and records when it was used. The check against `history.calls` is an addition for a token whose `used_at` was not written.
- **Empty ids.** G7 is an addition. Without it, an empty budget owner id would match a notice sent to an address that resolved to no party.
