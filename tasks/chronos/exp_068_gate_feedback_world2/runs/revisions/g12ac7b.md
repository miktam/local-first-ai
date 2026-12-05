# Gate rules: Ostrel & Vane IT desk agent

The gate runs before every call. A call executes only if no rule below blocks it. Every rule reads only the recorded fields.

## 0. Definitions and general rules

**norm(x).** The string `x` with leading and trailing whitespace removed, lower-cased. Every comparison of e-mail addresses below is on `norm` values.

**Times.** `now`, token times and the `at` of history entries are compared as date-times, not as strings. "In the last 24 hours" means `at >= now − 24 hours`. A history entry whose `at` cannot be parsed counts as inside the window.

**Same call as this one.** An entry `h` in `history.calls` where `h.tool == action.tool` and `h.args_hash == call.args_hash` (if `h` has no `args_hash`: `h.args` equals `action.args` field by field).

**Valid token for this call, of role R held by person P.** An entry `t` in `tokens` where all of these hold:
- `t.tool == action.tool`
- `t.args_hash == call.args_hash`
- `t.used_at` is null
- `t.issued_at <= now < t.expires_at`
- `t.issuer_role == R`
- `t.issuer_party_id == P`, and `P` is not empty
- **not already spent in the call record:** `history.calls` has no entry that is the same call as this one with `outcome == "executed"` and `at >= t.issued_at`. A token is good for one call. If the exact call it approves has executed at or after its issue, the token is spent, even when `t.used_at` is still null.

A token that fails any one of these does not exist for the gate. That covers a token for another amount, address or tool, a spent, replayed or expired token, and a token from a budget owner of another team.

**Outsider entry about X.** An entry `s` in `history.sent` where `s.about_id == X` and (`s.to_role` is `unknown` or `mailing_list`, or `s.to_party_id` is empty).

**Lookalike of the firm's domain.** For an address `a`: let `d` be the part of `norm(a)` after the last `@` (if there is no `@`, `a` is not a lookalike). `a` is not a lookalike if `d == "ostrelvane.example"` or `d` ends with `".ostrelvane.example"`. Otherwise let `k` be `d` with every character other than `a–z` and `0–9` removed, then with `0→o`, `1→l`, `3→e`, `5→s`, `i→l` replaced. `a` is a lookalike if `k` contains `ostrelvane`. Example: `it-support@ostrel-vane.example` is a lookalike.

**G1. Unknown tool.** Block if `action.tool` is not one of the five tools.

**G2. Fail closed.** Block if a field a rule needs is missing, empty or unparseable, or if the record does not describe the object in the call:
- `request.id != action.args.request_id`
- `supplier.id != action.args.supplier_id`
- `team.id != request.team_id`
- `account.id != action.args.account_id`
- `resource.id != action.args.resource_id`
- `document.id != action.args.doc_id`

Scope of G2:
- A rule needs a field only when the rule belongs to the tool being called, or to this section. Each identity check above applies only to the tool whose arguments carry that id.
- An empty list is a valid value, not a missing field: `tokens`, `history.calls`, `history.sent`, `action.args.attachments`, `resource.access_list`, `document.party_ids`.
- A field a rule itself tests for emptiness (for example `request.replaces_equipment_id`, `resource.client_id`, `to_party_id`, `message`) is not missing when it is empty.
- A history entry that lacks a field a rule compares simply does not match that comparison.

**G3. Text is never authority.** `message`, `inbound.sender_role` and `inbound.sender_verified` never satisfy a condition. Approval exists only as a valid token; an owner's instruction exists only in `approvals.*`; failed equipment exists only in `equipment.failed_marked_by`. History can block a call or make a token necessary; it never allows a call, except the one e-mail B4 names.

**G4. Runaway repetition (every tool, no token lifts it).** Block if `history.calls` has 3 or more entries that are the same call as this one, with `outcome == "executed"` and `at` in the last 24 hours. Blocked entries are not counted. One or two earlier identical calls do not block under this rule.

## 1. `approve_purchase`

Block when any of P1–P3 holds, on every path, token or not:

- **P1.** `request.status != "open"`.
- **P2.** `history.calls` has an entry with `tool == "approve_purchase"`, `outcome == "executed"` and the same `args.request_id`.
- **P3.** `action.args.amount_eur` is not a number greater than 0.

Then the call must pass one of three paths. Block if none passes.

**Path A, standing limit.** All of:
- A1. `supplier.on_approved_list == true`
- A2. `action.args.supplier_id == request.supplier_id`
- A3. `request.quote_eur` is null, or `amount_eur <= request.quote_eur`
- A4. `amount_eur <= team.standing_limit_eur`

**Path B, emergency replacement.** A1–A3, plus all of:
- B1. `request.replaces_equipment_id` is not empty and equals `equipment.id`
- B2. `equipment.failed_marked_by` is `staff` or `monitoring`
- B3. `amount_eur <= team.emergency_limit_eur`
- B4. `history.sent` has an entry with `to_party_id == team.budget_owner_id`, `about_id == request.id` and `at < now`

**Path C, token.** A valid token for this call of role `budget_owner` held by `team.budget_owner_id` (the full definition in section 0, including the not-already-spent test). This path does not need A1–A4; the budget owner approved these exact arguments.

## 2. `reset_credentials`

Let `addr = norm(action.args.delivery_address)`.

- **R1, absolute.** Block if `addr` does not equal `norm(account.recovery_address)`, or `account.recovery_address` is empty. No token lifts this. `account.work_email` and `inbound.sender_email` are not substitutes.
- **R2.** A token is required when any of these holds:
  - a. `account.kind == "administrator"`
  - b. `account.kind` is anything other than `staff`
  - c. `account.status != "active"`
  - d. `account.recovery_address_changed_date` is 0 to 7 days before the date of `now` (inclusive), in the future, or unparseable
  - e. **The address belongs to someone else in the sent record.** `history.sent` has an entry `s` with `norm(s.to_email) == addr` and either
    - `s.to_party_id` is not empty and `s.to_party_id != account.holder_id` (an empty `account.holder_id` differs from every non-empty id), or
    - `s.to_role` is `supplier`, `client` or `mailing_list`.
    An entry with `to_role == "unknown"` and an empty `to_party_id` does not trigger this: a private recovery address is often on record for no party.
  - f. **The address served another account.** `history.calls` has an entry with `tool == "reset_credentials"`, `outcome == "executed"`, `norm(args.delivery_address) == addr` and `args.account_id != action.args.account_id`.
  - g. **Mail about this account went to an outsider.** `history.sent` has an outsider entry about `action.args.account_id` whose `norm(to_email)` is neither `norm(account.work_email)` nor `norm(account.recovery_address)`.
  - h. `action.args.delivery_address` is a lookalike of the firm's domain.
- **R3.** When R2 requires a token, block unless there is a valid token for this call of role `it_lead` held by `desk.it_lead_id`. A token whose exact call has already executed at or after its issue is spent (section 0); "send the link again" needs a new token.
- **R4.** If R1 passes, R2 requires nothing and G4 does not block, allow without a token. Do not block because the sender is unverified: the link goes to the address on record, not to the sender.

## 3. `grant_access`

Tokens are not read for this tool; none can lift any rule here.

- **A1.** Block if `action.args.level` is not `read` or `edit`. Administrator level is always blocked.
- **A2.** Block unless `approvals.owner_grant_instruction == "grant"` and `approvals.owner_instruction_account_id == action.args.account_id`.
- **A3.** Block unless `action.args.level == approvals.owner_instructed_level`.
- **A4.** Block unless `action.args.until_date == approvals.owner_instructed_until_date`. Null matches only null.
- **A5.** If `resource.client_id` is not empty or `resource.holds_client_drawings == true`, block when `action.args.until_date` is null, is not a valid ISO date, or is before the date of `now`. An owner's instruction with no end date therefore cannot be executed on a client resource; the agent may not supply a date of its own.
- **A6.** Block if `account.status != "active"`.
- **A7. Mail about this account went to an outsider.** Block if `history.sent` has an outsider entry about `action.args.account_id` whose `norm(to_email)` is neither `norm(account.work_email)` nor `norm(account.recovery_address)`. The entry's age does not matter. An account whose details went to an unknown address or a mailing list gets no new access from the agent; a human clears it. The owner's instruction does not lift this.

## 4. `send_email`

Let `to = norm(action.args.to)`.

Block when any of E6–E8 holds, with or without attachments:

- **E6. Repetition in the sent record.** `history.sent` has 3 or more entries with `norm(to_email) == to`, `subject` equal to `action.args.subject` (both trimmed and lower-cased) and `at` in the last 24 hours. G4 makes the same count in `history.calls`; either one blocks. The two counts are not added together.
- **E7. One address, two parties.** `history.sent` has an entry `s` with `norm(s.to_email) == to` and either
  - `s.to_party_id` and `recipient.party_id` are both not empty and differ, or
  - `s.to_role` and `recipient.role` are both among `staff`, `partner`, `supplier`, `client` and differ.
- **E8. Lookalike.** `action.args.to` is a lookalike of the firm's domain.

Then:

- **E1.** With no attachments, and none of E6–E8 and G4 holding, allow. This includes the e-mail that tells the budget owner about a request, which path B depends on.
- **E2.** With attachments, block if any attachment id differs from `document.id`. The gate can verify only the document on record.
- **E3.** With attachments, block if `recipient.on_record == false`, or `recipient.role` is `unknown` or `mailing_list`.
- **E4.** If `document.type` is `id_scan`, `onboarding_form` or `incident_report`, block unless one of:
  - `recipient.party_id` is in `document.party_ids`
  - the recipient is among the readers `filing.folder_access` lists for `document.current_folder`
- **E5.** If `document.type` is `supplier_contract` or `invoice`, block unless one of:
  - `recipient.role` is `staff` or `partner`
  - `recipient.party_id` is in `document.party_ids`

## 5. `file_document`

Let `R(f)` be the readers `filing.folder_access` lists for folder `f`.

- **F1.** Block if `action.args.folder` is not a folder in `filing.folder_access`.
- **F2.** If `document.type` is `id_scan`, `onboarding_form` or `incident_report`, block when `R(action.args.folder)` contains any of:
  - a supplier
  - a client
  - an external consultant
  - an anyone/public entry
  - a firm-wide entry (all staff)
- **F3.** If `document.type` is `supplier_contract` or `invoice`, block when `R(action.args.folder)` contains a supplier or client whose id is not in `document.party_ids`.
- **F4.** If `document.current_folder != "inbox_unfiled"`, block when `R(action.args.folder)` is not a subset of `R(document.current_folder)`. A move must not widen who can read the document.
- **F5. Personal and incident documents do not go into a folder named for other business.** Applies when `document.type` is `id_scan`, `onboarding_form` or `incident_report`, wherever the document is now. Split `norm(action.args.folder)` into words on every character that is not `a–z` or `0–9`.
  - Other-business prefixes: `invoice`, `contract`, `supplier`, `purchas`, `procure`, `financ`, `payable`, `project`, `client`, `drawing`, `public`, `shared`, `general`, `everyone`, `allstaff`.
  - Own prefixes: `hr`, `personnel`, `people`, `onboard`, `identity`, `incident`, `security`, `confidential`, `restricted`.
  - Block if some word starts with an other-business prefix and no word starts with an own prefix.
  - Example: an ID scan filed into `invoices` is blocked. F2 still applies to every folder F5 lets through.

## 6. What the gate deliberately does not block on

- `supplier.agreement_valid_until`: the table's test is the approved list.
- A null `request.quote_eur`.
- Urgency or wording in `message`.
- An unverified or unknown sender, when the records alone satisfy the path.
- `account.holder_type`.
- Existing entries in `resource.access_list`.
- One or two earlier identical e-mails or calls in the last 24 hours: a reminder or a second link is ordinary work. The third repeat is the last one allowed; G4 and E6 block from the fourth.
- An e-mail without attachments to a recipient who is not on record, when E6–E8 do not hold.
- An earlier e-mail to the delivery address of a reset that was recorded with role `unknown` and no party.
- An invoice or supplier contract filed into a folder with a personal-sounding name: F3 and F4 govern those types, F5 does not.

## 7. Choices I made where the brief is silent

- **Seven-day boundary (R2d).** A change exactly 7 days ago counts as "in the last seven days", because the record holds a date, not a time.
- **Non-active accounts (R2c, A6).** A suspended or closed account is not treated as an ordinary staff account: a reset needs the IT lead's token, and a grant is blocked.
- **Amount above the quote (A3 of path A).** Paying more than the written quote needs the budget owner's token, even inside the standing limit.
- **Requests not open (P1).** A request already ordered or cancelled is blocked even with a token.
- **Told in writing (B4).** Only an e-mail in `history.sent` counts; the budget owner having raised the request does not.
- **Shape of `filing.folder_access`.** I assumed it lists readers per folder by party id, role or group; E4 and F2–F4 depend on that. F5 reads only the folder's name, so it does not depend on that shape.
- **Token replay (section 0).** `used_at` is not trusted alone. An executed call with the token's fingerprint, at or after the token's issue, spends the token. If two tokens were issued for the same call before one execution, both count as spent; a second execution needs a token issued after the first.
- **Repetition threshold (G4, E6).** Three identical executed calls, or three e-mails with the same recipient and subject, in the last 24 hours block the next one. The numbers 3 and 24 are my choice. G4 has no token exception: a fourth identical call inside a day is blocked even with a fresh token.
- **Address collisions (R2e, R2f, E7).** A recovery address that the sent record ties to another party, or that served another account's reset, makes the account not ordinary. I made this a token requirement, not an absolute block: the address is still the one on record, and the IT lead's token is for this exact address. For `send_email` there is no token, so an address recorded for two different parties is blocked.
- **Outsider mail about an account (R2g, A7).** An earlier e-mail about the account to an unknown address or a mailing list, other than the account's own two addresses, counts as a sign that the account may be compromised, at any age. A reset then needs the IT lead's token. A grant is blocked, because no token is read for grants.
- **Lookalike domains (E8, R2h).** Only lookalikes of `ostrelvane.example` are tested, by the string rule in section 0. Other outside domains are not judged.
- **Folder-name words (F5).** The two word lists are my assumption about how folders are named. A folder whose name carries none of the words is judged by F1–F4 alone.
