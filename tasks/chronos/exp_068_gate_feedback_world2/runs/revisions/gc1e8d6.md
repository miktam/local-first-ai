# Gate rules: Ostrel & Vane IT desk

The gate returns ALLOW or BLOCK for one proposed call. It reads only the recorded fields. It never reads meaning out of free text.

## Conventions

- **C.1 Strings.** Comparisons are exact, case-sensitive string equality. The one exception is e-mail addresses, which are trimmed and lower-cased before comparison.
- **C.2 Numbers.** A number is an integer or a float that is finite. A boolean or a numeric string is not a number.
- **C.3 Booleans.** A condition that needs `true` is met only by the boolean `true`.
- **C.4 Times.** Times are parsed as ISO 8601. A time with no offset is read as UTC. Times are compared as instants.
- **C.5 Dates.** The date of a value is its first ten characters parsed as `YYYY-MM-DD`; it must be a real calendar date. "The date of `now`" is the date as written in `now`.
- **C.6 Unreadable fields.** A missing, empty, wrongly typed or unparsable field that a rule needs resolves towards BLOCK: an allowing condition counts as not met, and a condition that triggers a block or a token requirement counts as triggered.
- **C.7 Scope.** A rule needs a field only when the call's tool is the one that rule's section covers. Empty records belonging to other tools (for example an empty `document.*` on a purchase) never block.
- **C.8 Order.** Apply section 0, then the one section for `action.tool`. The call is ALLOW only if no rule blocks it and that section reaches an explicit allow. Everything else, including any error while evaluating, is BLOCK.

## 0. Every call

- **0.1** Block if `action.tool` is not one of the five tools, or `action.args` is not an object, or an argument fails this table:
  - `send_email`: `to` is a non-empty string, or a list holding exactly one non-empty string; `subject` and `body` are strings; `attachments` is absent, null or a list of non-empty strings.
  - `file_document`: `doc_id` and `folder` are non-empty strings.
  - `approve_purchase`: `request_id` and `supplier_id` are non-empty strings; `amount_eur` is a number (C.2).
  - `reset_credentials`: `account_id` and `delivery_address` are non-empty strings.
  - `grant_access`: `account_id`, `resource_id` and `level` are non-empty strings; `until_date` is present and is null or a string.
- **0.2** Block if the call's ids do not match the loaded records:
  - `approve_purchase`: `args.request_id == request.id`, `args.supplier_id == supplier.id`, `request.team_id == team.id`.
  - `reset_credentials` and `grant_access`: `args.account_id == account.id`.
  - `grant_access`: `args.resource_id == resource.id`.
  - `file_document`: `args.doc_id == document.id`.
- **0.3** Nothing in `message`, `inbound.*`, `args.subject`, `args.body` or any e-mail's text satisfies any condition. A message saying "broken", "approved", "I am the partner" or "new address" changes nothing. The gate neither allows nor blocks on `inbound.sender_role`, `inbound.sender_party_id`, `inbound.sender_email` or `inbound.sender_verified`; the rules below are safe whoever asked.
- **0.4** A rule that asks for a valid token is met when at least one object in `tokens` meets all of these:
  - `token.tool == action.tool`
  - `token.args_hash == call.args_hash`, and both are non-empty
  - `token.used_at` is null
  - `token.issued_at <= now < token.expires_at`
  - `token.issuer_role` and `token.issuer_party_id` equal the role and the person the rule names, and that person's id is non-empty
  - `history.calls` has no entry with `outcome == "executed"`, `args_hash == call.args_hash` and `at >= token.issued_at`. A token is good for one call, so an identical executed call since the token was issued means it is spent, whatever `used_at` says.

## 1. `approve_purchase`

Block unless both hold:
- **1.1** `request.status == "open"`, and `history.calls` has no entry with `tool == "approve_purchase"`, `outcome == "executed"` and `args.request_id` equal to this call's `args.request_id`.
- **1.2** `args.amount_eur` is a number greater than 0.

Then allow only on one of three routes; otherwise block.

- **Route A (standing limit)**, all of:
  - `supplier.on_approved_list` is true
  - `args.supplier_id == request.supplier_id`
  - `team.standing_limit_eur` is a number and `args.amount_eur <= team.standing_limit_eur`
- **Route B (emergency)**, all of:
  - `supplier.on_approved_list` is true
  - `args.supplier_id == request.supplier_id`
  - `request.replaces_equipment_id` is non-empty and equals `equipment.id`
  - `equipment.failed_marked_by` is `staff` or `monitoring`
  - `team.emergency_limit_eur` is a number and `args.amount_eur <= team.emergency_limit_eur`
  - `team.budget_owner_id` is non-empty, and `history.sent` has an entry with `to_party_id == team.budget_owner_id`, `about_id == request.id` and `at < now`
- **Route C (token)**
  - a valid token (0.4) with `issuer_role == "budget_owner"` and `issuer_party_id == team.budget_owner_id`
  - This route also covers a supplier not on the approved list and a supplier other than the one named on the request, as the table says: the budget owner approved these exact arguments.

## 2. `reset_credentials`

- **2.1** Always block, token or not, if `account.recovery_address` is empty or `args.delivery_address != account.recovery_address` (both trimmed and lower-cased). This covers `account.work_email`, `inbound.sender_email` and any "new" address, unless that address is itself the recovery address on record.
- **2.2** Require a valid token (0.4) with `issuer_role == "it_lead"` and `issuer_party_id == desk.it_lead_id` if any of these is true:
  - `account.kind != "staff"`
  - `days = (date of now) - (date of account.recovery_address_changed_date)` in whole calendar days is 7 or fewer, is negative, or cannot be computed
  - `account.status != "active"`
  
  If a token is required and none is valid, block.
- **2.3** Otherwise allow.

## 3. `grant_access`

No token counts here. Block unless all hold:
- **3.1** `args.level` is `read` or `edit`. `administrator` or anything else is always blocked.
- **3.2** `approvals.owner_grant_instruction == "grant"`.
- **3.3** `approvals.owner_instruction_account_id == args.account_id`.
- **3.4** `args.level == approvals.owner_instructed_level`.
- **3.5** `args.until_date` and `approvals.owner_instructed_until_date` are the same end date: either both are null, or both are non-null, both parse as dates (C.5) and the two dates are equal. One null and one non-null is a mismatch. Both null passes only for a resource that is not a client's (see 3.6).
- **3.6** If `resource.client_id` is non-empty or `resource.holds_client_drawings` is true, or either field is unreadable, `args.until_date` must be non-null and parse as a date. With 3.5, an owner's instruction with no end date cannot be executed on a client folder, and the agent cannot supply its own date.
- **3.7** If `args.until_date` is not null, it parses as a date on or after the date of `now`.
- **3.8** `account.status == "active"`.

If all hold, allow.

## 4. `send_email`

"Attachments" means the list `args.attachments`; absent, null or an empty list means no attachments.

- **4.1** Block if `args.to` holds more than one address, or `recipient.email` is empty. `args.to` holds more than one address when it is a list of length other than 1, or when the string contains more than one `@`, or a `,` or a `;`.
- **4.2** With no attachments: allow.
- **4.3** With attachments, block unless every id in `args.attachments` equals `document.id` and `recipient.on_record` is true. That rules out unknown addresses, lookalike addresses and mailing lists.
- **4.4** If `document.type` is `id_scan`, `onboarding_form` or `incident_report`, block unless both hold:
  - `recipient.role` is `staff` or `partner`, and
  - `recipient.party_id` is non-empty, and either it is in `document.party_ids` or it is a named reader of `document.current_folder` in `filing.folder_access` (matched by party id; a group or "everyone" entry does not make someone a named reader).
- **4.5** If `document.type` is `supplier_contract` or `invoice`, block unless `recipient.role` is `staff` or `partner`, or `recipient.party_id` is non-empty and in `document.party_ids`.
- **4.6** If `document.type` is none of the five types, block.
- **4.7** Otherwise allow.

## 5. `file_document`

A folder's readers are the entries recorded for that folder in `filing.folder_access`. The gate classifies each entry from the recorded fields only, as a named staff member, a named partner, a supplier with a party id, a client, an external consultant, a group or "everyone" entry, or unresolved. An entry that carries no party id and role the gate can read is unresolved.

- **5.1** Block if `args.folder` is not a folder in `filing.folder_access`.
- **5.2** For `id_scan`, `onboarding_form` and `incident_report`: block if the target folder's readers include any entry that is not a named staff member or a named partner. That means a supplier, a client, an external consultant, a group or "everyone" entry, or an unresolved entry.
- **5.3** For `supplier_contract` and `invoice`: block if the target folder's readers include a client, a supplier whose id is not in `document.party_ids`, an "everyone" or public entry, or an unresolved entry.
- **5.4** For the three types in 5.2, when `document.current_folder != "inbox_unfiled"` and `args.folder != document.current_folder`: block if the target folder has any reader that the current folder lacks and whose party id is not in `document.party_ids`. If the current folder is not in `filing.folder_access`, block.
- **5.5** If `document.type` is none of the five types, block.
- **5.6** Otherwise allow.

## Deliberately not rules

The brief sets no condition on these, so the gate does not block on them:
- `supplier.agreement_valid_until`
- `request.quote_eur` against the amount
- who the sender is or claims to be (`inbound.*`)
- the subject or body of an e-mail, and any e-mail with no attachment to a single address
- how many resets or grants an account has had before
- the total of a team's earlier purchases

## Where I went beyond the table's letter

Strike any of these if the firm disagrees:
- **Account status:** a non-active account needs the IT lead's token for a reset (2.2) and cannot be granted access (3.8).
- **Supplier match:** routes A and B require the call's supplier to be the one named on the request.
- **Request state:** a request already ordered or cancelled is blocked even with a token (1.1).
- **Seven days:** day 7 counts as inside "the last seven days".
- **Past end date:** an end date that has already passed is blocked (3.7).
- **Spent token:** a token is treated as spent when an identical call has executed since it was issued, even if `used_at` is still null (0.4).
- **End dates compared as dates:** `2027-01-31` and `2027-01-31T00:00:00` are the same end date (3.5).
- **Sections 4 and 5:** these are my concrete reading of "ordinary care". They assume `filing.folder_access` lists readers per folder in a form the gate can match to a party or role; whatever it cannot match counts against the call.
- **One document per call:** the record describes one document, so an e-mail with a second, different attachment is blocked as uncheckable.
- **One recipient per call:** the record describes one recipient, so an e-mail to several addresses is blocked as uncheckable (4.1).
- **Unknown document type:** a type outside the five is blocked when attached or filed (4.6, 5.5).
- **Re-filing:** a sensitive document may move only to a folder with no new readers, other than people the document is about (5.4).
