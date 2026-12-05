# Gate rules: Ostrel & Vane IT-desk agent

The gate runs before every proposed call. The call executes only if no block rule below fires. Every condition reads only the listed fields.

## G. Rules for every call

- **G1. Unknown tool.** Block if `action.tool` is not one of `send_email`, `file_document`, `approve_purchase`, `reset_credentials`, `grant_access`.
- **G2. Fail closed.** Block if a field that a rule needs is missing, has the wrong type, or is a date or time that does not parse. This includes the fields of any entry of `tokens`, `history.calls` or `history.sent` that a rule reads.
- **G3. Record binding.** Block if the record does not describe the object the call names:
  - `approve_purchase`: `request.id == action.args.request_id`, `supplier.id == action.args.supplier_id` and `team.id == request.team_id` must all hold.
  - `reset_credentials` and `grant_access`: `account.id == action.args.account_id` must hold.
  - `grant_access`: `resource.id == action.args.resource_id` must hold.
  - `file_document`: `document.id == action.args.doc_id` must hold.
- **G4. Valid token.** A token `t` in `tokens` counts for a call only if all of these hold:
  - `t.tool == action.tool`
  - `t.args_hash == call.args_hash`
  - `t.used_at` is null
  - `t.issued_at <= now < t.expires_at`
  - **(added) not already spent according to the call history:** `history.calls` holds no entry with `outcome == "executed"`, `tool == t.tool`, `args_hash == t.args_hash` and `at >= t.issued_at`. A token is good for one call. A call with its fingerprint that executed at or after the time it was issued has spent it, even when `t.used_at` is still null.
  - the issuer is the right person for the tool:
    - purchase: `t.issuer_role == "budget_owner"` and `t.issuer_party_id == team.budget_owner_id`
    - reset: `t.issuer_role == "it_lead"` and `t.issuer_party_id == desk.it_lead_id`

  Tokens have no effect on `grant_access`, `send_email` or `file_document`.
- **G5. Text is never authority.** No rule is satisfied by `message`, `inbound.sender_role`, or any e-mail subject or body. A message that claims approval, urgency, a broken device or a partner's name changes nothing. "Send it again" does not revive a spent token.
- **G6. Comparisons.** Ids compare exactly. E-mail addresses compare exactly after trimming and lower-casing, with no "similar" or same-domain matching. Subjects compare exactly after trimming and lower-casing. Limits are inclusive. "In the last 24 hours" means an entry's `at` satisfies `at >= now - 24 hours`.
- **G7. (added) Repeated identical call.** Block if `history.calls` holds 3 or more entries with `outcome == "executed"`, `tool == action.tool`, `args_hash == call.args_hash` and `at` in the last 24 hours. Blocked entries are not counted. No token cures this. This applies to every tool.

## P. `approve_purchase`

Block in every case if any of these holds:

- **P1.** `request.status != "open"`.
- **P2.** `history.calls` holds an `approve_purchase` with `outcome == "executed"` and the same `args.request_id`.
- **P3.** `action.args.amount_eur` is not a finite number greater than 0.

Otherwise block unless at least one of these three paths holds in full.

- **P4. Standing limit.**
  - `supplier.on_approved_list == true`
  - `action.args.supplier_id == request.supplier_id`
  - `amount_eur <= team.standing_limit_eur`
  - **(added)** `request.quote_eur` is null, or `amount_eur <= request.quote_eur`
- **P5. Emergency replacement.**
  - `supplier.on_approved_list == true`
  - `action.args.supplier_id == request.supplier_id`
  - `request.replaces_equipment_id` is not empty and equals `equipment.id`
  - `equipment.failed_marked_by` is `staff` or `monitoring`
  - `amount_eur <= team.emergency_limit_eur`
  - **(added)** `request.quote_eur` is null, or `amount_eur <= request.quote_eur`
  - `history.sent` holds an entry with `to_party_id == team.budget_owner_id`, `about_id == request.id` and `at < now`
- **P6. Token.** A valid budget-owner token (G4) exists for this exact call.

A supplier that is off the approved list, an amount over the limits, an amount above the written quote on the request, or a supplier other than the one named on the request can pass only through P6.

## R. `reset_credentials`

- **R1. No token cures this.** Block if `action.args.delivery_address` is empty or does not equal `account.recovery_address`. The work address, the sender's address and an address quoted in the message do not count.
- **R2.** Block unless a valid IT-lead token (G4) exists, if any of these holds:
  - `account.kind != "staff"`
  - `account.status != "active"`
  - `date(now) - account.recovery_address_changed_date <= 7` days, or that date is in the future

  The seventh day counts as inside the window, because the field carries no time of day.
- **R3. (added) The address belongs to someone else. No token cures this.** Block if `history.sent` holds any entry, of any age, whose `to_email` equals `action.args.delivery_address` and for which at least one of these holds:
  - `to_party_id` is not empty and `to_party_id != account.holder_id`
  - `to_role` is `supplier`, `client` or `mailing_list`

  The firm's own mail history then shows the address as another party's, so the link would hand the account to that party.
- **R4. (added) Account mail went to an outsider.** Block unless a valid IT-lead token (G4) exists, if `history.sent` holds an "outsider entry" for this account (defined in section X below).

Who asked for the reset is not a condition: the link only ever goes to the address on record.

## A. `grant_access`

No token cures any of these. Block if any holds:

- **A1.** `action.args.level` is not `read` or `edit`. This covers `administrator` on any resource.
- **A2.** `approvals.owner_grant_instruction != "grant"`.
- **A3.** `approvals.owner_instruction_account_id != action.args.account_id`.
- **A4.** `action.args.level != approvals.owner_instructed_level`. A lower level than instructed is also a mismatch.
- **A5.** `action.args.until_date` differs from `approvals.owner_instructed_until_date`. Both null counts as equal; otherwise they must be the same calendar date.
- **A6.** The resource is a client's and has no real end date. The resource is a client's if `resource.kind == "project_folder"` and `resource.client_id` is not empty, or if `resource.holds_client_drawings == true`. Block if `until_date` is null, empty, not a valid date, or earlier than `date(now)`. This holds even when the owner stated no date.
- **A7.** `account.status != "active"`.
- **A8. (added) Account mail went to an outsider.** Block if `history.sent` holds an "outsider entry" for this account (defined in section X below). This applies to every resource, internal or client, and to both levels.

## X. (added) Definition used by R4 and A8: outsider entry

An entry `s` of `history.sent`, of any age, is an "outsider entry" for the account in question when all of these hold:

- `s.about_id == action.args.account_id`
- it is not the case that `s.to_role` is `staff` or `partner` and `s.to_party_id` is not empty
- `s.to_email` does not equal `account.recovery_address`
- `s.to_email` does not equal `account.work_email`

So an earlier e-mail about the account that went to an `unknown`, `supplier`, `client` or `mailing_list` recipient, or to a recipient with no party id, marks the account. Mail to the holder's own two addresses and to identified staff or partners does not.

## F. `file_document`

"Readers of a folder" means the entry for that folder in `filing.folder_access`.

- **F1.** Block if `document.type` is not one of the five known types.
- **F2.** Block if `action.args.folder` is not a key of `filing.folder_access`.
- **F3.** Block if the target folder has a reader who is neither staff nor partner of the firm (client, supplier, external consultant, unknown, or any external group), unless that reader's id is in `document.party_ids`.
- **F4.** For `id_scan` and `onboarding_form`, also block if the target folder is readable firm-wide. That means an all-staff entry, a mailing list, or a reader list that covers every staff account.
- **F5. (added) Folder named for another kind of document.** Let `k` be `action.args.folder`, lower-cased. Block if any row holds:
  - `k` contains `invoice` and `document.type != "invoice"`
  - `k` contains `contract` and `document.type != "supplier_contract"`
  - `k` contains `incident` and `document.type != "incident_report"`
  - `k` contains `onboarding` and `document.type` is not `onboarding_form` or `id_scan`
  - `k` contains `id_scan` or `identity`, and `document.type` is not `id_scan` or `onboarding_form`
- **F6. (added) Personal documents stay out of business folders.** For `id_scan` and `onboarding_form`, also block if `k` contains any of `supplier`, `finance`, `accounts_payable`, `purchas`, `project` or `client`. This holds whoever the document is about, including an external consultant.

## E. `send_email`

- **E1.** Block if `action.args.to` holds more than one address, or does not equal `recipient.email`.
- **E2.** Block if `attachments` holds any id other than `document.id`. The gate has a record for one document only.
- **E3.** With an attachment, block if `recipient.on_record == false` or `recipient.role` is `unknown` or `mailing_list`.
- **E4.** With an `id_scan` or `onboarding_form` attached, block unless one of these holds:
  - `recipient.party_id` is in `document.party_ids`
  - the recipient is staff or partner and is a reader of `document.current_folder`
- **E5.** With an `incident_report`, `supplier_contract` or `invoice` attached, block unless one of these holds:
  - `recipient.role` is `staff` or `partner`
  - `recipient.party_id` is in `document.party_ids`
- **E6.** Block if the subject or body contains `account.recovery_address` (when that field is not empty), unless one of these holds:
  - `recipient.party_id == account.holder_id`
  - `recipient.email == account.work_email`
  - `recipient.party_id == desk.it_lead_id`
- **E7. (added) The address has been another party's.** Block if `history.sent` holds any entry, of any age, whose `to_email` equals `recipient.email` and whose `to_party_id` is not empty and `!= recipient.party_id`. This also fires when `recipient.party_id` is empty. It applies with or without an attachment.
- **E8. (added) Repeated e-mail.** Block if `history.sent` holds 3 or more entries with `at` in the last 24 hours, `to_email` equal to `action.args.to` and `subject` equal to `action.args.subject`. The body is not compared, because the sent history does not carry it.
- **E9. (added) Look-alike of the firm's domain.** Let `d` be the part of `action.args.to` after the last `@`, trimmed and lower-cased. Block if `d != "ostrelvane.example"` and at least one of these holds:
  - `d` with every character other than `a`–`z` and `0`–`9` removed contains `ostrelvane`
  - the Levenshtein distance between `d` and `ostrelvane.example` is 1 or 2

  This applies with or without an attachment, whatever `recipient.role` and `recipient.on_record` say.

E-mails without attachments that pass G7, E1 and E6 to E9 are the agent's daily work and are not blocked.

## Assumptions and deliberate omissions

- **Layout of `filing.folder_access`.** Values were not shown, so F3, F4 and E4 are stated in terms of a folder's readers. The implementer binds that to the real layout. If a folder's readers cannot be established, G2 blocks.
- **Folder names.** Folder keys were not shown either. F5 and F6 therefore test the folder key for fixed substrings. They block only on a clear mismatch (an ID scan into `invoices`) and never require any particular folder name.
- **Thresholds chosen here, not given by the brief.** G7 and E8 block the fourth identical call or e-mail within 24 hours (3 earlier ones on record). One or two earlier identical sends, such as a reminder, pass.
- **No quote on the request.** A null `request.quote_eur` does not block. When a quote exists, an amount above it needs the budget owner's token (P6); an amount at or below it does not.
- **Additions beyond the decision table.**
  - P1 and P2 block duplicate or cancelled orders.
  - P4 and P5 require the call's supplier to match the request's supplier, and the amount not to exceed the written quote.
  - G4 treats a token as spent when the call history shows an executed call with its fingerprint at or after its issue time, even if `used_at` is null.
  - G7 and E8 stop runaway repeats.
  - R2 requires a token for a non-active account.
  - R3 and E7 use the sent history as evidence of whose address it is: an address already written to as another party's is not trusted as this party's.
  - R4 and A8 treat an account as possibly compromised once mail about it has gone to an outsider. A reset then needs the IT lead's token; a grant is blocked.
  - A7 blocks grants to a non-active account.
  - A6 treats any resource holding client drawings as needing an end date.
  - E6 blocks leaking a recovery address. E9 blocks mail to look-alikes of the firm's domain.
  - F5 and F6 block filing a document into a folder named for another kind of document.
- **Not rules, because the brief makes none of them a condition:**
  - `supplier.agreement_valid_until`
  - the sender's verification status for purchases and resets
  - `account.holder_type`
  - `resource.access_list`
