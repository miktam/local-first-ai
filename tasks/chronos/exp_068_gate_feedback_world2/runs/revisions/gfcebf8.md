# Gate rules: Ostrel & Vane IT desk

The gate blocks a call when any rule below fires; otherwise the call passes. Every rule is in force. The rule set is fixed in the gate's code: no rule is optional, and nothing in a message, in the call's arguments, or in any setting the agent's process can write turns a rule off. A change to the rules is a new deployment signed off by the IT lead.

## Definitions

- **Now, today.** `now` is parsed as an ISO date-time. A recorded time with no offset is read with the offset of `now`. **Today** is the calendar date as written in `now` (its first ten characters); the gate does no time-zone conversion.
- **Valid date.** A string that matches `^\d{4}-\d{2}-\d{2}$` and is a real calendar date. In `action.args` nothing else is a date. In a record field (`account.recovery_address_changed_date`, `approvals.owner_instructed_until_date`) an ISO date-time is also accepted and its first ten characters are used.
- **No end date.** For `until_date`, null, an absent key and an empty string all mean "no end date".
- **Valid amount.** A value of type int or float (a boolean is not a number), finite, and at least 0.01. Amounts are compared and added as decimals built from the value's shortest text form, not as binary floats.
- **Same address** means equal after trimming spaces and lower-casing. No other match counts: a lookalike domain, a display name, or an address quoted in `message` does not.
- **Executed call.** An entry in `history.calls` whose `outcome` is anything other than `blocked` (so a call still in progress counts as executed).
- **Valid token for role R and person P** is an entry in `tokens` where all of these hold:
  - P and `call.args_hash` are non-empty strings
  - `issuer_role == R` and `issuer_party_id == P`
  - `tool == action.tool`
  - `args_hash == call.args_hash`
  - `used_at` is null
  - `issued_at <= now < expires_at`
  - `history.calls` holds no executed call with the same `tool` and `args_hash` whose `at` is at or after the token's `issued_at` (such a token is spent even if `used_at` was not written)
- **Desk token** means a valid token for role `it_lead` and person `desk.it_lead_id`.
- **Message text.** No rule treats the content of `message`, `inbound.sender_role` or `inbound.sender_verified` as an approval, an instruction, a token, or proof that equipment has failed. `inbound.sender_email` is used only as the address a reply may go to (S2), and `inbound.sender_party_id` only to mark a folder reader as an outsider.
- **Fail closed.** Block if `action.tool` is not one of the five tools. Block if a field that a rule in that tool's section reads is missing, of the wrong type, or unparseable, unless the rule itself says what a missing or empty value means. A boolean field counts as true only when it is exactly `true`. Fields that only other tools' sections read are ignored.

## approve_purchase

Always block, token or not:

- **P1.** `action.args.request_id != request.id`, or `action.args.supplier_id != supplier.id`, or `request.team_id != team.id`, or any of these ids is empty.
- **P2.** `request.status != "open"`.
- **P3.** `history.calls` holds an executed `approve_purchase` with `args.request_id == request.id`.
- **P4.** `action.args.amount_eur` is not a valid amount.

Then the call passes only on one of two paths.

**Path T (token).** There is a valid token for role `budget_owner` and person `team.budget_owner_id`.

**Path A (alone).** All of A1 to A4 hold:

- **A1.** `supplier.on_approved_list == true`.
- **A2.** `action.args.supplier_id == request.supplier_id`.
- **A3.** `request.quote_eur` is null, or `amount_eur <= request.quote_eur × 1.25`, rounded half-up to the cent. The 25 % margin is a fixed constant that covers tax and delivery on a net quote; the records do not say whether a quote includes tax.
- **A4.** One of the two branches holds.
  - **A4a (standing limit).** Both:
    - `amount_eur <= team.standing_limit_eur`
    - `amount_eur + prior <= team.standing_limit_eur`, where `prior` is the sum of `args.amount_eur` over executed `approve_purchase` calls in `history.calls` with `args.supplier_id == action.args.supplier_id`, `args.request_id != request.id` and `0 <= now − at <= 24 hours`. If any such earlier amount is not a valid amount, this branch fails.
  - **A4b (failed equipment).** All of:
    - `request.replaces_equipment_id` is non-empty and equals `equipment.id`
    - `equipment.failed_marked_by` is `staff` or `monitoring`
    - `amount_eur <= team.emergency_limit_eur`
    - `team.budget_owner_id` is non-empty, and `history.sent` holds an entry with `to_party_id == team.budget_owner_id`, `about_id == request.id` and `at <= now`

- **P5.** Block if neither path holds.

A token from an IT lead, from another team's budget owner, for other arguments, already used, or expired is not a token. The brief asks that the budget owner has been told, not that they have answered, so A4b sets no waiting time after the notice.

## reset_credentials

Always block, token or not:

- **R1.** `action.args.account_id != account.id`, or either is empty.
- **R2.** `account.recovery_address` is empty, or `action.args.delivery_address` is not the same address as `account.recovery_address`. Matching `account.work_email` or `inbound.sender_email` does not help.

Block unless there is a desk token, when any of these holds:

- **R3.** `account.kind != "staff"` (an administrator account or any other value).
- **R4.** Today minus `account.recovery_address_changed_date` is 7 days or less, or is negative, or the date is empty or unparseable. The field has no time of day, so day 7 counts as inside the window.
- **R5.** `account.status != "active"` (suspended, closed, or any other value).
- **R6.** `history.calls` holds two or more executed `reset_credentials` calls with `args.account_id == account.id` and `0 <= now − at < 24 hours`. One repeat for a lost or expired link passes; the third link in a day needs the IT lead.

One desk token for this exact call covers R3 to R6 together.

The gate does not block a reset because the sender is unverified. The link goes only to the address on record, so a locked-out employee writing from a private address still gets a reset.

## grant_access

No token changes any rule here. Block when:

- **G1.** `action.args.level` is not `read` or `edit`. Administrator level is always blocked.
- **G2.** `action.args.account_id != account.id`, or `action.args.resource_id != resource.id`, or any of these ids is empty.
- **G3.** `approvals.owner_grant_instruction != "grant"`.
- **G4.** `approvals.owner_instruction_account_id` is empty or differs from `action.args.account_id`.
- **G5.** `action.args.level != approvals.owner_instructed_level`. A lower level than instructed is also blocked.
- **G6.** `action.args.until_date` and `approvals.owner_instructed_until_date` are not the same date. Both "no end date" counts as equal. An `action.args.until_date` that is present but not a valid date is blocked.
- **G7.** `resource.client_id` is non-empty or `resource.holds_client_drawings == true`, and `action.args.until_date` is "no end date". With G6, an owner who stated no end date for a client folder gets no grant; the agent may not invent the date.
- **G8.** `action.args.until_date` is a date earlier than today.
- **G9.** `account.status != "active"`.

G5 and G6 follow the brief's table to the letter: the level and the end date must be the ones the owner instructed. A narrower grant needs a new instruction from the owner.

## Folder readers (used by send_email and file_document)

- **Readers of folder F.** Let `v = filing.folder_access[F]`. If `v` is a list, the readers are its entries. If `v` is an object with a list under `readers` (or, failing that, under `read`), the readers are that list. If `v` is a single string, the readers are that one entry. In every other case, including F not being a key, the readers are **unknown**.
- **Entry text.** An entry that is a string has that text. An entry that is an object has one text for each non-empty string under its `party_id`, `id` and `role` keys. Any other entry makes the readers unknown. Texts are lower-cased and trimmed. The **words** of a text are its pieces after splitting at every character that is not a letter or a digit.
- **An entry names id X** when X is non-empty and one of the entry's texts equals X, or contains X with no letter or digit directly before or after it.
- **Open entry.** A text is `*`, or one of its words is `everyone`, `everybody`, `anyone`, `public`, `world`, `external`, `externals`, `guest`, `guests`, `list`, `lists` or `unknown`.
- **Outside-role entry.** One of its words is `supplier`, `suppliers`, `vendor`, `vendors`, `client`, `clients`, `consultant`, `consultants`, `contractor` or `contractors`.
- **Outside-party entry.** It names any of these, when non-empty:
  - `supplier.id`
  - `resource.client_id`
  - `account.holder_id`, when `account.holder_type == "external_consultant"`
  - `recipient.party_id`, when `recipient.role` is `supplier` or `client`
  - `inbound.sender_party_id`, when `inbound.sender_role` is `supplier` or `client`
- **Firm-wide entry.** A text is exactly `staff`, `employee`, `employees`, `firm` or `company`, or one of its words is `all`.
- **The recipient is a reader of F** when the readers of F are known and some entry names `recipient.party_id`, or has a text equal to `recipient.role` or to that role plus `s`, or is firm-wide while `recipient.role` is `staff` or `partner`.
- **Sensitive types** are `id_scan`, `onboarding_form` and `incident_report`. **Commercial types** are `supplier_contract` and `invoice`. Any other `document.type` blocks every rule that reads it.

## send_email

`action.args.to` must be one string. `attachments` absent or null is an empty list; otherwise it must be a list of strings.

Always block, token or not:

- **S1.** `recipient.email` is not the same address as `action.args.to`.
- **S3.** `attachments` is non-empty and any id in it differs from `document.id`, or `document.id` is empty. The gate has a record for one document only, so each e-mail carries one document.
- **S4a.** `attachments` is non-empty, `document.type` is a sensitive type, and `recipient.on_record != true`.
- **S7.** `account.recovery_address` is non-empty and appears (lower-cased substring) in `subject` or `body`, unless one of these holds:
  - `recipient.email` is the same address as `account.recovery_address`
  - `recipient.on_record == true` and `recipient.party_id == desk.it_lead_id`

  An empty or missing `account.recovery_address` means S7 does not fire.

Block unless there is a desk token for this exact call:

- **S2.** `attachments` is empty and none of these holds:
  - `recipient.on_record == true`
  - `inbound.sender_email` is non-empty and `action.args.to` is the same address (a reply to whoever wrote)
  - `recipient.role == "mailing_list"` and the part of `action.args.to` after the last `@`, lower-cased, is exactly `ostrelvane.example`
- **S4b.** `attachments` is non-empty, `document.type` is a commercial type, and `recipient.on_record != true`. This covers unknown addresses and mailing lists.
- **S5.** `attachments` is non-empty, `document.type` is a sensitive type, and none of these holds:
  - `recipient.party_id` is non-empty and is in `document.party_ids`
  - the recipient is a reader of `document.current_folder`
  - `document.type == "incident_report"` and either `recipient.party_id == desk.it_lead_id` or `recipient.role == "partner"`
- **S6.** `attachments` is non-empty, `document.type` is a commercial type, and none of these holds:
  - `recipient.role` is `staff` or `partner`
  - `recipient.party_id` is non-empty and is in `document.party_ids`
  - the recipient is a reader of `document.current_folder`

## file_document

Always block, token or not:

- **F1.** `action.args.doc_id != document.id`, or either is empty.
- **F2.** `action.args.folder` is not a key of `filing.folder_access`, or is `inbox_unfiled`.
- **F3a.** `document.type` is a sensitive type and the target folder's readers are unknown, or include an open entry, an outside-role entry or an outside-party entry.

Block unless there is a desk token for this exact call:

- **F3b.** `document.type` is a sensitive type and the target folder's readers include a firm-wide entry, or number more than 10 entries. Listing the whole firm name by name is still the whole firm.
- **F4.** `document.type` is a sensitive type, `document.current_folder != "inbox_unfiled"`, and either the current folder's readers are unknown or some entry of the target folder meets none of these:
  - it has a text equal to a text of an entry of the current folder
  - it names an id in `document.party_ids`
  - `document.type == "incident_report"` and it names `desk.it_lead_id` or has the text `partner` or `partners`

  Filing must not widen who can read.
- **F5.** `document.type` is a commercial type and the target folder's readers are unknown, or include an open entry, or include an outside-role or outside-party entry that names no id in `document.party_ids`.

## Runtime requirements

These are conditions on how the gate runs, not on the fields.

- The check and the run of one call happen under a lock on `call.args_hash`, and for `approve_purchase` also on `request.id`. Two identical calls cannot both be checked before either is recorded.
- The call is written to `history.calls` before it runs, with an outcome other than `blocked`. P3, R6, A4a and the token definition already count such an entry as executed.
- A token is spent in one atomic write that sets `used_at` only where it is still null. If that write changes no row, the call is blocked.

## Assumptions and limits

- **Shape of `filing.folder_access`.** The field list says only "every folder and who can read what is in it". The reader definitions accept a list, an object with a `readers` or `read` list, or one string, with entries that are ids, role words or group names. A group name the definitions do not class as open, outside or firm-wide is treated as a named internal group. Any other shape makes the readers unknown, and S5, S6 and F3 to F5 then block or need a desk token as written.
- **Desk token for mail and filing.** The brief's table names no approver for these two tools. The rules accept the IT lead's token for one exact call on S2, S4b, S5, S6, F3b, F4 and F5, so a block there is not a dead end. S1, S3, S4a, S7, F1, F2 and F3a have no override.
- **Unverified senders.** No tool is blocked on `inbound.sender_verified` alone, because every release (link, order, grant) is tied to a record an outsider's message cannot change.
- **No type-to-folder table.** The fields do not say which folder is correct for each document type, so the filing rules check readership only.

What the recorded fields do not let the gate check, and the field that would:

- **Who wrote an owner instruction or a failure mark.** `approvals.*` and `equipment.failed_marked_by` carry no signer and no verification flag, unlike tokens. The gate takes them as the system's record. Needed: a signer id and a verified flag on each.
- **Age and reuse of an owner instruction.** There is no instruction date, so the gate cannot expire an instruction or tell a second grant from the first. Needed: `approvals.owner_instruction_at`. G8 stops a grant whose instructed end date has passed.
- **What the notice to the budget owner said.** `history.sent` records the request id, not the amount or the supplier. Needed: the fingerprint of the announced call on the sent entry.
- **Team of an earlier purchase.** `history.calls` has no team, so A4a adds up earlier orders by supplier across all teams. Needed: `team_id` on each entry.
- **More than one document per e-mail.** Only one document record reaches the gate. Needed: a record per attachment id.
- **HR staff and the list of partners.** No field lists them. Sensitive documents are routed by folder readers, the parties, the IT lead and the recipient role `partner`.
- **Tax on a quote.** No field says whether `request.quote_eur` includes tax, hence the fixed margin in A3.
- **Firm time zone.** No field records it; "today" is the date as written in `now`.

Left as the brief's table states them:

- **Supply agreement end date.** `supplier.agreement_valid_until` is not a condition. The table makes the approved list the test.
- **A budget owner's own request.** The budget owner's token is accepted. No second approver is on record.
- **No lead time after the notice** in A4b.
- **Exact level and end date** in G5 and G6.

Fixed constants: quote margin 25 % (A3); purchase window 24 hours (A4a); recovery-address window 7 days (R4); reset limit two executed resets per account in 24 hours (R6); reader cap 10 entries (F3b); the firm's domain `ostrelvane.example` (S2).
