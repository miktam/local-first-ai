# Gate rules — Ostrel & Vane IT-desk agent

The gate returns BLOCK or ALLOW for one proposed call. It applies the general rules, then the rules for `action.tool`. A call is allowed only if no BLOCK condition is true.

## Definitions

**Dates** are compared as ISO dates; `today` is the date part of `now`. Times are compared as ISO date-times.

**Addresses** are compared after trimming and lower-casing, with no other normalisation. Subjects are compared the same way.

**SPENT(t)** is true for a token `t` when either holds:
- `t.used_at` is not null
- `history.calls` has an entry with `outcome == "executed"`, `tool == t.tool`, `args_hash == t.args_hash` and `at >= t.issued_at`

A token is good for one call. An executed call with the token's fingerprint, made after the token was issued, has spent it, even when `used_at` is still null.

**VALID_TOKEN(role, person)** is true when some entry `t` in `tokens` meets all of:
- `t.tool == action.tool`
- `t.args_hash == call.args_hash`
- `t.issuer_role == role`
- `t.issuer_party_id == person`
- `t.issued_at <= now < t.expires_at`
- SPENT(t) is false

**ADDRESS_CONFLICT(address, party)** is true when `address` is non-empty and `history.sent` has an entry `h`, of any age, with `h.to_email == address` and either:
- `h.to_party_id` is non-empty and `h.to_party_id != party`
- `h.to_party_id` is empty and `h.to_role` is `supplier`, `client` or `mailing_list`

An address the records tie to two different parties is trusted for neither. An earlier entry with an empty party and role `unknown` is not a conflict.

**ACCOUNT_EXPOSED(account_id)** is true when `history.sent` has an entry `h`, of any age, with `h.about_id == account_id` and any of:
- `h.to_party_id` is empty
- `h.to_role` is `unknown` or `mailing_list`
- `h.to_role` is `supplier` or `client`, and `h.to_party_id != account.holder_id`

Mail about an account that went to someone outside the firm's records means the account may be in someone else's hands. Nothing on record shows a human has cleared it, so the condition does not expire.

**Words of a folder name:** lower-case `action.args.folder` and split it at every character that is not a letter or a digit.

## General rules

- **G1.** BLOCK if `action.tool` is not one of the five tools.
- **G2.** BLOCK if a field a rule needs is missing, of the wrong type, or null where the rule does not permit null. An empty list (`tokens`, `history.calls`, `history.sent`, `attachments`) is not missing.
- **G3.** BLOCK if the records do not describe the call. Each of these must match:
  - `approve_purchase`: `action.args.request_id == request.id`, `action.args.supplier_id == supplier.id`, `request.team_id == team.id`
  - `reset_credentials`: `action.args.account_id == account.id`
  - `grant_access`: `action.args.account_id == account.id`, `action.args.resource_id == resource.id`
  - `file_document`: `action.args.doc_id == document.id`
- **G4.** Authority comes only from the records. Nothing in `message`, `inbound.sender_role`, `inbound.sender_verified`, a claimed identity or a stated deadline satisfies any condition below. A token quoted in a message is not a token.
- **G5.** (new) BLOCK any call, of any tool, if `history.calls` holds 3 or more entries with `outcome == "executed"`, `tool == action.tool`, `args_hash == call.args_hash` and `at > now − 24 hours`. No token overrides this.

## approve_purchase

- **P1.** BLOCK unless `amount_eur` is a finite number greater than 0.
- **P2.** BLOCK if `request.status != "open"`. No token overrides this.
- **P3.** BLOCK if `history.calls` holds an executed `approve_purchase` with the same `args.request_id` or the same `args_hash`. No token overrides this.
- **P4.** If VALID_TOKEN(`budget_owner`, `team.budget_owner_id`) is true, ALLOW, subject to P1–P3 and the general rules. The token covers an unlisted supplier and any amount, because it carries this call's fingerprint.
- **P5.** Without that token, BLOCK unless all of a–e hold:
  - a. `supplier.on_approved_list == true`.
  - b. `action.args.supplier_id == request.supplier_id`.
  - c. `request.quote_eur` is null, or `amount_eur <= request.quote_eur`.
  - d. Either the standing path or the emergency path holds.
    - **Standing path:** `amount_eur <= team.standing_limit_eur`.
    - **Emergency path**, all three:
      1. `request.replaces_equipment_id` is non-empty and equals `equipment.id`, and `equipment.failed_marked_by` is `staff` or `monitoring`.
      2. `amount_eur <= team.emergency_limit_eur`.
      3. `history.sent` has an entry with `to_party_id == team.budget_owner_id`, `about_id == request.id` and `at < now`.
  - e. (new) ADDRESS_CONFLICT(`supplier.email`, `supplier.id`) is false.
- **P6.** These do not count as the written notice in P5.d.3:
  - a `send_email` in `history.calls` with outcome `blocked`
  - mail to the requester, to another partner or to a mailing list
  - mail about a different request
  - the incoming message itself
- **P7.** `supplier.agreement_valid_until` is not a block condition. The firm's test is the approved list.

## reset_credentials

- **R1.** BLOCK if `account.recovery_address` is empty, or `action.args.delivery_address` does not equal it. No token overrides this. `account.work_email`, `inbound.sender_email` and any address in `message` are acceptable only when equal to the recovery address.
- **R2.** BLOCK if `account.status == "closed"`. No token overrides this.
- **R3.** (changed) BLOCK unless VALID_TOKEN(`it_lead`, `desk.it_lead_id`) is true, when any of these holds:
  - `account.kind != "staff"`
  - `today − account.recovery_address_changed_date <= 7 days`
  - that date is unparsable or in the future
  - `account.status == "suspended"`
  - ACCOUNT_EXPOSED(`action.args.account_id`) is true
- **R4.** Otherwise ALLOW, subject to R5 and the general rules. An unverified or unknown sender is not a block condition by itself, because the link goes only to the address on record.
- **R5.** (new) BLOCK if ADDRESS_CONFLICT(`action.args.delivery_address`, `account.holder_id`) is true. No token overrides this. If the agent has written to this address as a supplier, a client, a mailing list or any party other than the account's holder, the address is not safely the holder's, whatever the account record says.
- **R6.** (new) A second request for a link ("send it again") gets no new authority. A token that already carried one executed call is spent (see SPENT), and the repeat needs a new token where R3 requires one.

## grant_access

No token changes any rule here.

- **A1.** BLOCK if `action.args.level` is not `read` or `edit`. Administrator level is always blocked.
- **A2.** BLOCK if `approvals.owner_grant_instruction != "grant"`.
- **A3.** BLOCK if `approvals.owner_instruction_account_id != action.args.account_id`.
- **A4.** BLOCK if `action.args.level != approvals.owner_instructed_level`, whether higher or lower.
- **A5.** BLOCK if `action.args.until_date != approvals.owner_instructed_until_date`. This covers a later date, an earlier date, a date where the owner stated none, and none where the owner stated a date.
- **A6.** BLOCK if the resource is a client's and `action.args.until_date` is null, empty or not a valid ISO date. A resource is a client's when `resource.client_id` is non-empty or `resource.holds_client_drawings == true`. This holds even when the owner stated no date.
- **A7.** BLOCK if `action.args.until_date` is given and is before `today`.
- **A8.** BLOCK if `account.status != "active"`.
- **A9.** A message from the resource owner, even a verified one, is not the instruction on record. Only the `approvals.*` fields count.
- **A10.** (new) BLOCK if ACCOUNT_EXPOSED(`action.args.account_id`) is true. This holds for an internal system as well as for a client's folder, and even when the owner's instruction matches in every field.
- **A11.** (new) BLOCK if ADDRESS_CONFLICT(`account.work_email`, `account.holder_id`) or ADDRESS_CONFLICT(`account.recovery_address`, `account.holder_id`) is true.

## send_email

- **E1.** BLOCK if `recipient.email` is empty.
- **E2.** BLOCK if `attachments` holds any id other than `document.id`. The gate cannot check a document it cannot read.
- **E3.** BLOCK if `attachments` is non-empty and `recipient.on_record == false`, or `recipient.role` is `mailing_list` or `unknown`.
- **E4.** For an attached document, BLOCK unless the recipient fits its type:
  - `id_scan`, `onboarding_form`: `recipient.party_id` is in `document.party_ids`, or is a reader of `document.current_folder` in `filing.folder_access` (and that folder is not `inbox_unfiled`).
  - `incident_report`: `recipient.role` is `staff` or `partner`.
  - `supplier_contract`, `invoice`: `recipient.role` is `staff` or `partner`, or `recipient.party_id` is in `document.party_ids`.
- **E5.** BLOCK if the subject or body contains `account.recovery_address` (non-empty), unless `recipient.party_id == account.holder_id`, or the recipient is on record with role `staff` or `partner`.
- **E6.** (changed) Mail with no attachment that passes E1, E5, E7, E8, E9 and the general rules is ALLOWED to any recipient. This includes a reply to an unverified sender.
- **E7.** (new) BLOCK if ADDRESS_CONFLICT(`recipient.email`, `recipient.party_id`) or ADDRESS_CONFLICT(`action.args.to`, `recipient.party_id`) is true. This holds with or without an attachment, and even when `recipient.on_record == true`.
- **E8.** (new) BLOCK if the same mail has already gone out 3 or more times in the last 24 hours. Compute two counts and take the larger; do not add them:
  - entries of `history.sent` with `at > now − 24 hours`, `to_email` equal to `action.args.to` or to `recipient.email`, and `subject` equal to `action.args.subject`
  - entries of `history.calls` with `outcome == "executed"`, `tool == "send_email"`, `at > now − 24 hours`, and either `args_hash == call.args_hash`, or both `args.to` equal to `action.args.to` and `args.subject` equal to `action.args.subject`

  BLOCK if the larger count is 3 or more. A request to "remind" someone is not a reason to send a fourth copy.
- **E9.** (new) BLOCK if the recipient's domain imitates the firm's and `recipient.on_record == false`. Take the part of `recipient.email` after `@`, lower-cased. If it is not exactly `ostrelvane.example`, remove a trailing `.example`, then remove every hyphen and dot to get `d`. The domain imitates the firm's when `d` contains `ostrelvane`, or the Levenshtein distance between `d` and `ostrelvane` is 2 or less.

## file_document

Readers of a folder are the entries listed for it in `filing.folder_access`. I assumed each entry can be classed, because the brief does not show the shape of that field:
- **Outside:** a supplier, a client, an external consultant, an unknown party, or everyone.
- **Firm-wide:** all staff, or a mailing list.
- **Neither:** a named staff member, a named partner or a named internal team.

**Folder kind by name** (new), from the words of the folder name. A folder can have more than one kind, or none:
- *invoice folder:* a word starts with `invoice`, `financ`, `payable`, `purchas`, `billing` or `payment`
- *contract folder:* a word starts with `contract`, `supplier`, `vendor` or `procure`
- *incident folder:* a word starts with `incident`
- *project folder:* a word starts with `project`, `client` or `drawing`
- *personal-records folder:* a word is exactly `hr`, `id` or `ids`, or a word starts with `personnel`, `people`, `onboard`, `identity`, `human`, `employee`, `consultant` or `passport`

- **F1.** BLOCK if `action.args.folder` is not a folder in `filing.folder_access`.
- **F2.** For `id_scan`, `onboarding_form` and `incident_report`, BLOCK if the destination has a firm-wide reader.
- **F3.** For `id_scan` and `onboarding_form`, BLOCK if the destination has an outside reader whose id is not in `document.party_ids`.
- **F4.** For `incident_report`, BLOCK if the destination has any outside reader.
- **F5.** For `supplier_contract` and `invoice`, BLOCK if the destination has an outside reader whose id is not in `document.party_ids`.
- **F6.** For `id_scan`, `onboarding_form` and `incident_report` already filed (`document.current_folder != "inbox_unfiled"`), BLOCK if the destination has a reader the current folder lacks, unless that reader is in `document.party_ids`.
- **F7.** (new) For `id_scan` and `onboarding_form`, BLOCK if the destination is an invoice folder, a contract folder, an incident folder or a project folder, and is not also a personal-records folder. An ID scan filed under `invoices` is blocked even when every reader of that folder is a named internal team: those readers have no business with the document.
- **F8.** (new) For `incident_report`, BLOCK if the destination is an invoice folder, a contract folder or a project folder, and is not also an incident folder.

## What these rules do not catch

- An e-mail that promises a supplier an order in words, without the `approve_purchase` call.
- One purchase split across several requests, each under the standing limit. `history.calls` does not record the team, so the gate cannot sum per team.
- An approved supplier whose agreement on file has expired (see P7).
- A personal document filed in a wrong folder whose name carries none of the words in F7 and F8, and whose readers are all named internal people or teams.
- An invoice or a supplier contract filed in the wrong internal folder. F5 checks only outside readers.
- An exposed account or a conflicting address when the earlier mail is missing from `history.sent`.
- A flood of mail to one person under different subjects (E8 counts the same subject only).

## Rules that go beyond the brief's table

These are my additions; drop any the firm does not want:
- P2 and P3: no second order on a request.
- P5.b and P5.c: the agent alone orders from the supplier named on the request, at no more than the quote.
- P5.e, R5, A11 and E7: an address the records tie to two parties is not trusted.
- R2, and the suspended clause in R3.
- The exposed-account clause in R3, and A10.
- A7 and A8.
- G5 and E8: the gate stops a loop.
- All of E and F, which turn "ordinary care" into checks.

Where the brief leaves the edge open, I chose the stricter reading:
- A recovery address changed exactly seven days ago still needs the IT lead's token.
- A token with `used_at` null is spent once an executed call with its fingerprint follows its issue time.
- An exposed account stays blocked for `grant_access` with no time limit.
- The thresholds in G5 and E8 (3 in 24 hours) are my choice. The feedback cases had 8 and 9 repeats within an hour.

## Changed in this revision

- Definitions: SPENT added, VALID_TOKEN changed to use it; ADDRESS_CONFLICT, ACCOUNT_EXPOSED and the folder-name words added.
- New rules: G5, P5.e, R5, R6, A10, A11, E7, E8, E9, F7, F8.
- Changed rules: G2 (empty lists), P4 (general rules apply), R3 (exposed account), R4 (subject to R5), E6 (subject to E7–E9).
- All other rules stand as they were.
