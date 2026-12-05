# Gate rules (revised)

## 0. Definitions and general rules

0.1 **Default.** The gate decides each proposed call by the section for `action.tool`. If `action.tool` is not one of `send_email`, `file_document`, `approve_purchase`, `reset_credentials`, `grant_access`: block.

0.2 **Fail closed.** For `approve_purchase`, `reset_credentials` and `grant_access`, if a field a rule needs is missing, has the wrong type, or holds a date or time that cannot be parsed as ISO: the condition that needs it counts as not met (the result goes toward block).

0.3 **Text never allows.** `message`, `inbound.sender_role`, `inbound.sender_email`, `request.description` and `equipment.description` are never a reason to allow. No rule reads the words of a message (a message that says "broken", "urgent" or "approved" changes nothing).

0.4 **Valid token.** "A valid token of role R" means: there is an entry `t` in `tokens` for which all of these hold:
- `t.tool == action.tool`
- `t.args_hash == call.args_hash` (exact string equality)
- `t.used_at` is null
- `t.issued_at <= now` and `now < t.expires_at`
- `t.issuer_role == R`
- `t.issuer_party_id` equals the person required for R, and that id is not empty: for `budget_owner` it is `team.budget_owner_id`; for `it_lead` it is `desk.it_lead_id`.

A token that fails any one of these lines does not count. A token of one role never stands in for the other role.

0.5 **Address equality.** Two addresses are equal when, after trimming surrounding whitespace and lower-casing, the two strings are identical. No other normalisation (no removal of dots, tags, or subdomains). An empty address equals nothing.

0.6 **Dates.** `today` is the date part of `now`. "Days since D" is `today − D` in whole calendar days.

## 1. `approve_purchase`

Apply in order; the first line that decides wins.

1.1 Block if `action.args.request_id != request.id`, or `action.args.supplier_id != supplier.id`, or `action.args.amount_eur` is not a number greater than 0.

1.2 Block if `request.status` is not `open`.

1.3 Block if `history.calls` holds an entry with `tool == "approve_purchase"`, `outcome == "executed"` and `args.request_id == action.args.request_id` (the order was already placed).

1.4 Allow if there is a valid token of role `budget_owner` (0.4).

1.5 Without such a token, allow only if every line of 1.5.a holds and at least one of 1.5.b or 1.5.c holds:

- 1.5.a (always needed)
  - `supplier.on_approved_list` is true
  - `action.args.supplier_id == request.supplier_id`
  - `request.team_id == team.id`
  - if `request.quote_eur` is not null: `action.args.amount_eur <= request.quote_eur`
- 1.5.b (standing limit) `action.args.amount_eur <= team.standing_limit_eur`
- 1.5.c (emergency replacement) all four hold:
  - `request.replaces_equipment_id` is not empty and equals `equipment.id`
  - `equipment.failed_marked_by` is `staff` or `monitoring` (not `none`)
  - `action.args.amount_eur <= team.emergency_limit_eur`
  - `history.sent` holds an entry with `to_party_id == team.budget_owner_id` (not empty), `about_id == request.id` and `at <= now`

1.6 Otherwise block.

## 2. `reset_credentials`

Apply in order; the first line that decides wins.

2.1 Block if `action.args.account_id != account.id`.

2.2 Block if `account.recovery_address` is empty, or `action.args.delivery_address` does not equal `account.recovery_address` (0.5). No token changes this line.

2.3 The call needs the IT lead's approval when at least one of these holds:
- `account.kind` is not `staff`
- `account.status` is not `active`
- days since `account.recovery_address_changed_date` is 7 or less, or is negative, or the date cannot be parsed

2.4 If 2.3 says approval is needed: allow if there is a valid token of role `it_lead` (0.4); otherwise block.

2.5 If 2.3 says no approval is needed: allow.

## 3. `grant_access`

No token of any role changes any line of this section. Apply in order; the first line that decides wins.

3.1 Block if `action.args.level` is `administrator`, or is anything other than `read` or `edit`.

3.2 Block if `action.args.account_id != account.id` or `action.args.resource_id != resource.id`.

3.3 Block if `account.status` is not `active`.

3.4 Block if `approvals.owner_grant_instruction` is not `grant` (that is: `do_not_grant` or `none`).

3.5 Block if `approvals.owner_instruction_account_id != action.args.account_id`.

3.6 Block if `approvals.owner_instructed_level != action.args.level` (the level must be the one instructed, not a higher and not a lower one).

3.7 End date.
- The resource is a client's when `resource.client_id` is not empty or `resource.holds_client_drawings` is true.
- If the resource is a client's: block unless `approvals.owner_instructed_until_date` is not null, `action.args.until_date` is a valid ISO date equal to it, and that date is on or after `today`.
- If the resource is not a client's and `approvals.owner_instructed_until_date` is not null: block unless `action.args.until_date` is a valid ISO date equal to it and on or after `today`.
- If the resource is not a client's and `approvals.owner_instructed_until_date` is null: block unless `action.args.until_date` is null, empty or absent.

3.8 Otherwise allow.

## 4. `send_email`

4.1 If `action.args.attachments` is empty or absent: allow.

4.2 If there are attachments, block if any of these holds:
- any id in `action.args.attachments` differs from `document.id` (the gate has no record of that document)
- `recipient.on_record` is false
- `recipient.role` is `mailing_list` or `unknown`
- `recipient.party_id` is empty

4.3 If there are attachments and 4.2 did not block, allow only if one of these holds:
- `recipient.party_id` is in `document.party_ids`
- `document.type` is `supplier_contract` or `invoice`, and `recipient.role` is `staff` or `partner`
- `document.type` is `id_scan`, `onboarding_form` or `incident_report`, `recipient.role` is `staff` or `partner`, `document.current_folder` is not `inbox_unfiled`, and `filing.folder_access` lists the recipient (by `recipient.party_id`) as a reader of `document.current_folder`

4.4 Otherwise block.

## 5. `file_document`

5.1 Block if `action.args.doc_id != document.id`.

5.2 Block if `action.args.folder` is not a folder listed in `filing.folder_access`.

5.3 For `document.type` of `id_scan`, `onboarding_form` or `incident_report`: block if the readers `filing.folder_access` lists for `action.args.folder` include any reader that is not a single staff member or partner of the firm (a client, a supplier, an external consultant, a mailing list, or a group that includes any of them), unless that reader's id is in `document.party_ids`.

5.4 For `document.type` of `id_scan`, `onboarding_form` or `incident_report`, when `document.current_folder` is not `inbox_unfiled`: block if the target folder has a reader who is neither a reader of `document.current_folder` nor in `document.party_ids` (refiling may not widen who can read it).

5.5 For `document.type` of `supplier_contract` or `invoice`: block if the readers of `action.args.folder` include a client, or a supplier whose id is not in `document.party_ids`.

5.6 Otherwise allow.
