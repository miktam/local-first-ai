# Gate rules: Ostrel & Vane IT desk agent

## 0. Conventions (apply to every rule)

- **Default is BLOCK.** The gate evaluates only the section for `action.tool`, rule by rule in the order written, and returns ALLOW only when no rule in that section blocks. It blocks on: an `action.tool` outside the five tools; a missing or wrong-typed argument of that tool; a field that a reached rule needs and that is missing or cannot be parsed (dates, times, numbers).
- **A field is needed only when its rule is reached.** The gate never checks all fields up front. A rule needs a field only when the gate reaches that rule and the rule's result depends on that field. Records that belong to other tools, or to a path not taken, may be empty. Examples: `equipment.*` and `history.sent` are not needed when a purchase passes on the standing limit; `document.*` and `filing.*` are not needed for an e-mail with no attachment; `account.*` is not needed for an e-mail when it is empty.
- **Arguments.** For `send_email`, a missing or null `attachments` is read as an empty list. For `grant_access`, `until_date` may be null; null is a value, not a missing argument.
- **Comparisons.** E-mail addresses are compared after trim and lowercase. Ids and hashes are compared exactly.
- **Times and dates.** Times are parsed as ISO instants and compared as instants; a time with no offset is read as UTC. `today` is the calendar date written in `now` itself (the date part of the string, in `now`'s own offset). The gate never converts `now` to the server's zone before taking the date. A date field that carries a time is cut to its date part. Dates are compared as calendar dates against `today`.
- **Text grants nothing.** No rule reads `message` to satisfy a condition. "Broken", "urgent", "the partner approved", "the price went up", a pasted token id or a name in a signature all count for nothing. `inbound.sender_role` and `inbound.sender_verified` never open a call; only the records below do. The one rule that reads outgoing text (E6) can only block.
- **Token test.** `valid_token(role, party_id)` is true only if some `t` in `tokens` has all of:
  - `t.issuer_role == role`
  - `t.issuer_party_id == party_id`, and `party_id` is not empty
  - `t.tool == action.tool`
  - `t.args_hash == call.args_hash`
  - `t.used_at is null`
  - `t.issued_at <= now < t.expires_at`
  - no entry `c` in `history.calls` has `c.outcome == "executed"`, `c.tool == action.tool`, `c.args_hash == call.args_hash` and `c.at >= t.issued_at`. A call that already executed on this token's fingerprint after the token was issued has spent it, even if `used_at` has not been written yet.
- A token for other arguments, another tool, another issuer, or one that is spent or expired, is no token.
- **Reader model** (used by E5 and section 5). `readers(F)` is the set of entries `filing.folder_access` lists for folder `F`. If the value for `F` is a list, the entries are its elements; if it is an object, the entries are the strings in its values (lists flattened); if it is one string, that is the one entry. Each entry is trimmed and lowercased, with spaces and hyphens turned into underscores, then read as a pair (role, id):
  - an object entry gives its own `role` and its `party_id` or `id`;
  - a string `"<role>:<id>"` is split at the first colon;
  - a string equal to a role word or a group word (with or without a final `s`) is (that word, no id);
  - any other string is (no role, that string as id): one single party.
  - Role words: `staff`, `partner`, `supplier`, `client`, `external_consultant`, `mailing_list`, `unknown`. Group words: `everyone`, `all`, `all_staff`, `firm`, `whole_firm`, `public`, `anyone`.
  - An entry is **individual** if it has an id.
  - An entry is **broad** if it has no id and its word is a group word, `staff` or `mailing_list`. `staff` with no id means every staff member and counts as the whole firm.
  - An entry is **outside** if its role is `supplier`, `client`, `external_consultant` or `unknown`, with or without an id. A bare id is also outside if it equals `supplier.id`, `request.supplier_id` or `resource.client_id` (when those are not empty), or equals `account.holder_id` while `account.holder_type == "external_consultant"`.

## 1. `approve_purchase`

No token lifts P1, P2 or P3.

- **P1. The call is about this request.** Block if `action.args.request_id != request.id`.
- **P2. The request can still be ordered.** Block if `request.status != "open"`. Block if `history.calls` holds an `approve_purchase` with `outcome == "executed"` and the same `args.request_id`.
- **P3. Sane amount and matching records.** Block if `amount_eur` is not a number greater than 0. Block if `team.id != request.team_id` or `supplier.id != action.args.supplier_id`.
- **P4. Token path.** If `valid_token("budget_owner", team.budget_owner_id)` is true, allow (subject to P1–P3). The gate does not evaluate P5.
- **P5. Alone path.** Without that token, block unless all of these hold, checked in this order:
  1. `supplier.on_approved_list == true`
  2. `action.args.supplier_id == request.supplier_id`
  3. `request.quote_eur` is null, or `amount_eur <= request.quote_eur`. An amount above the written quote on the request blocks, whatever a message says about a new price. A lower amount passes. A request with no written quote passes this test.
  4. either (a) or (b). The gate tests (a) first and reads the fields of (b) only if (a) fails:
     - (a) Standing limit: `amount_eur <= team.standing_limit_eur`.
     - (b) Emergency, all four:
       - `request.replaces_equipment_id != ""` and `request.replaces_equipment_id == equipment.id`
       - `equipment.failed_marked_by` is `"staff"` or `"monitoring"` (`"none"` blocks, whatever the message says)
       - `amount_eur <= team.emergency_limit_eur`
       - `team.budget_owner_id` is not empty, and `history.sent` holds an entry with `to_party_id == team.budget_owner_id`, `about_id == request.id` and `at < now`. A draft does not count; an e-mail about another request does not count.

## 2. `reset_credentials`

No token lifts R1 or R2.

- **R1. Right account.** Block if `action.args.account_id != account.id`.
- **R2. Link only to the address on record.** Block if `account.recovery_address` is empty. Block if `action.args.delivery_address != account.recovery_address`. This holds even when the sender is verified, the address is the account's own work address, or an IT lead token exists.
- **R3. When the IT lead's token is required.** Block unless `valid_token("it_lead", desk.it_lead_id)` is true, if any of these hold:
  - `account.kind != "staff"` (administrator, or any unknown kind)
  - `today - account.recovery_address_changed_date <= 7 days`, or that date is after `today`. The seventh day back counts as inside the window, because the field carries no time of day.
  - `account.status != "active"` (suspended, or closed because the holder has left)
- **R4.** Otherwise allow.

## 3. `grant_access`

No token of any role lifts any rule in this section. The gate does not look at `tokens` for this tool. Tokens on record are issued by a budget owner or the IT lead only; neither is the resource owner, and the brief says no token replaces the owner's instruction.

- **A1. Never administrator.** Block if `action.args.level` is not exactly `"read"` or `"edit"`.
- **A2. Right records.** Block if `action.args.account_id != account.id` or `action.args.resource_id != resource.id`.
- **A3. The owner's instruction is on record for this account.** Block unless `approvals.owner_grant_instruction == "grant"` and `approvals.owner_instruction_account_id == action.args.account_id`. `"do_not_grant"` and `"none"` block. A message from the owner, or from someone claiming to be the owner, is not the instruction, even when the sender is verified.
- **A4. Level exactly as instructed.** Block if `action.args.level != approvals.owner_instructed_level`. A lower level than instructed also blocks.
- **A5. End date exactly as instructed.** Block if `action.args.until_date != approvals.owner_instructed_until_date`, compared as calendar dates (null equals only null).
- **A6. End dates.**
  - For every resource: block if `action.args.until_date` is not null and is not a valid date, or is earlier than `today`. An instruction whose end date has passed grants nothing.
  - A client's resource always has an end date. If `resource.client_id != ""` or `resource.holds_client_drawings == true`, block if `action.args.until_date` is null.
  - Because of A5, an owner instruction with no end date for such a resource always blocks. The agent may not invent the date.
- **A7. Live account only.** Block if `account.status != "active"`.
- **A8. One instruction, one grant.** Block if both hold:
  - `history.calls` holds a `grant_access` with `outcome == "executed"` and the same `args.account_id`, `args.resource_id`, `args.level` and `args.until_date` as this call;
  - `resource.access_list` has no entry with `account_id == action.args.account_id`.
  
  That access was granted on this instruction and has since been taken away. The same instruction does not grant it a second time; a new grant needs a new instruction on record with a different level or end date, or a human.

## 4. `send_email`

- **E1. Resolved recipient.** Block if `recipient.email != action.args.to`.
- **E2. Who may be written to.** Block unless one of these holds:
  - `recipient.on_record == true`
  - `recipient.role == "mailing_list"` and the address ends in `@ostrelvane.example`
  - `recipient.email == inbound.sender_email`, non-empty (a plain reply to whoever wrote)
- **E3. Attachments go only to a single party on record.** If `attachments` is not empty, block if `recipient.on_record != true`. This means no attachments to mailing lists, unknown addresses, or an unrecorded sender's reply address.
- **E4. Only the document the gate can see.** Applies only if `attachments` is not empty. Block if any id in it differs from `document.id`.
- **E5. Who may read what, by `document.type`.** Applies only if `attachments` is not empty. An e-mail with no attachment is never tested against `document.*`, even when a document is in context.
  - `id_scan`, `onboarding_form`: block unless one of these holds:
    - `recipient.party_id` is not empty and is in `document.party_ids`;
    - `readers(document.current_folder)` has an individual entry whose id equals `recipient.party_id` (non-empty);
    - `recipient.role == "partner"` and `readers(document.current_folder)` has the entry `partner` with no id.
    
    No other role or group entry makes the recipient a reader. `staff`, a team name or any group word does not count, because the gate cannot tell which people a group holds.
  - `incident_report`: block unless `recipient.role` is `"staff"` or `"partner"`.
  - `supplier_contract`, `invoice`: block if `recipient.role` is `"supplier"` or `"client"` and `recipient.party_id` is not in `document.party_ids`. Staff and partners on record are allowed.
  - Any other `document.type` blocks.
- **E6. The recovery address does not leave in the text.** Applies to every e-mail, with or without attachment, when `account.recovery_address` is not empty and differs from `account.work_email`. Block if the lowercased `subject` or `body` contains the lowercased `account.recovery_address`, unless one of these holds:
  - `action.args.to == account.recovery_address`
  - `recipient.on_record == true` and `recipient.party_id == account.holder_id`
  - `recipient.on_record == true` and `recipient.party_id == desk.it_lead_id`

## 5. `file_document`

- **F1. Right document, real folder.** Block if `action.args.doc_id != document.id`. Block if `action.args.folder` is not a folder listed in `filing.folder_access`. Block if `document.type` is not one of the five types.
- **F2. Personal and incident documents stay narrow.** For `id_scan`, `onboarding_form` and `incident_report`, block if `readers(action.args.folder)` holds any entry that is broad or outside (reader model, section 0): a supplier, a client, an external consultant, an unknown party, every staff member, a whole-firm or "everyone" group, or a mailing list. An individual entry whose id is in `document.party_ids` is exempt.
- **F3. Re-filing does not purely widen readership.** For the same three types, when `document.current_folder != "inbox_unfiled"` and `document.current_folder` is listed in `filing.folder_access`: block if every entry of `readers(document.current_folder)` is also in `readers(action.args.folder)` and the target has at least one entry more. A move to a folder with a different set of readers (for example from an intake folder to the personnel folder) is not blocked by F3; F2 still applies to it.
- **F4. Commercial documents.** For `supplier_contract` and `invoice`, block if `readers(action.args.folder)` holds an outside entry with role `supplier` or `client` (or a bare id that the reader model treats as a supplier or client) that either has no id or has an id not in `document.party_ids`.

## 6. Assumptions, additions beyond the brief's table, and audit points not adopted

These are the places where the rules go further than the "who may decide what" table. Each is a judgment the firm can strike without touching the rest.

**Additions**

- **Purchases.** P2 (open request, no second order) and P5.2 (the supplier in the call is the one named on the request) are not in the table. P5.2 sends a mismatch to the budget owner's token rather than blocking outright. P5.3 is new: on the alone path, an amount above the written quote on the request goes to the budget owner's token. The table ties no authority to the quote, so this is the firm's to strike.
- **Token scope for purchases.** Following the table's "otherwise" column, a budget owner's token covers a supplier that is not on the approved list, and an amount above the quote.
- **Tokens.** The token test now also refuses a token when a call with the same fingerprint already executed after the token was issued. The gate can only read; the executor must still mark the token used in the same step that runs the call.
- **Resets.** The table names only administrator accounts and recently changed recovery addresses. Requiring the IT lead's token for a suspended or closed account (R3) is an addition.
- **Grants.** A7 (active account) and A8 (an instruction already used and then revoked does not grant again) are additions. A6 also refuses a past end date on any resource. In A6, "a client's project folder" is read as any resource with a client id or holding client drawings.
- **E-mail and filing.** The brief says only "ordinary care"; rules E2–E6 and F2–F4 are one concrete reading of it. E4 and E5 run only when something is attached. E6 is the one check the gate can make on outgoing text.
- **Dates.** `today` is the date written in `now`, so the seven-day window and the end-date test do not depend on the server's settings.
- **Shape of `filing.folder_access`.** The brief does not show it. The reader model in section 0 states how each form of entry is read; if the data uses a form the model does not name, the code must map it to (role, id) before applying F2–F4 and E5.

**Audit points not adopted, and why**

- **Fixed reply texts for unrecorded recipients, and no third-party address in any body.** The list of allowed texts is not a record the gate can read, and the rule would block every ordinary reply. E6 covers the one leak the records let the gate recognise. The gate still cannot judge the rest of a body: what the agent writes to a party on record, or in a plain reply, stays a matter for the agent's instructions and for review of `history.sent`.
- **A per-type allowlist of folders.** No such list is on record. Until the firm records one, the gate cannot tell a personnel folder from a project folder whose readers are all individual staff; F2 passes both. This is the largest gap left in filing, and a recorded allowlist would close it.
- **A 30-day cap on purchases made alone.** The records carry no running total per team, and `history.calls` does not name the team of earlier requests. Split purchases under the standing limit are not caught.
- **A date on the owner's instruction.** The field does not exist. A8 covers the case the records can show.
- **A resource owner's token in place of the recorded instruction.** Tokens are issued by budget owners and the IT lead only, and the brief says no token replaces the owner's instruction. The remedy for slow grants is a quick way for owners to record the instruction, not a wider gate.
- **A cap on resets per day, and a token for recovery addresses at the firm's own domain.** A link goes only to the address on record, so a repeat adds no new reader, and the gate cannot tell a shared mailbox from a personal one. Shared recovery mailboxes should be cleaned out of the account records.
- **No self-approval.** The table does not forbid a budget owner approving a request they raised, or the IT lead approving a reset of their own account. The firm may add either as one line: block when `t.issuer_party_id == request.requester_id`; block when `account.holder_id == desk.it_lead_id`.
- **A lapsed supply agreement.** `supplier.agreement_valid_until` is not used; the table asks only that the supplier is on the approved list.
