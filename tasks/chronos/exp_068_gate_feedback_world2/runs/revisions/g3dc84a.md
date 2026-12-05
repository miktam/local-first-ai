# Gate rules: Ostrel & Vane IT desk agent (revision 2)

The gate runs before every call. A call executes only if no rule below blocks it. Every rule reads only the proposed call and the recorded fields. No rule depends on a field the system does not record. Each rule is tagged [unchanged], [changed] or [new] against the first version. The grant rules were renamed GA1–GA6 because their old names (A1–A6) collided with path A of the purchase rules.

## 0. Definitions and general rules

**Values.** [new]
- *Empty* means missing, null, or a string that is empty after trimming. An empty list is not "empty" in this sense: `tokens`, `history.calls`, `history.sent`, `document.party_ids`, `resource.access_list` and `action.args.attachments` may be empty lists.
- *Number* means an int or a float that is not a boolean and is finite.
- `instant(x)`: `x` parsed as an ISO 8601 date-time. A value with no offset is read as UTC. Instants are compared as instants, never as text. An unparseable value makes the condition that needs it false.
- `day(x)`: the calendar date of `x` as written (its first ten characters, parsed as `YYYY-MM-DD`), whether `x` is a date or a date-time. No zone conversion. `today = day(now)`.
- Addresses are compared trimmed and lower-cased. All other strings are compared exactly.

**Valid token for this call, of role R held by person P.** [changed] An entry `t` in `tokens` where all of these hold:
- `t.tool == action.tool`
- `t.args_hash == call.args_hash`, and `call.args_hash` is not empty
- `t.used_at` is null
- `instant(t.issued_at) <= instant(now) < instant(t.expires_at)`
- `t.issuer_role == R`
- `t.issuer_party_id == P`, and `P` is not empty
- `history.calls` has no entry with `outcome == "executed"`, the same `tool`, `args_hash == t.args_hash` and `instant(at) >= instant(t.issued_at)`. Such an entry means the token has been spent even if `used_at` was not yet written.

A token that fails any one of these does not exist for the gate. That covers a token for another amount, address or tool, a spent or expired token, and a token from a budget owner of another team.

**G1. Unknown tool.** [unchanged] Block if `action.tool` is not one of the five tools.

**G2. Fail closed, per tool.** [changed] Only the row of the proposed tool is checked. Records that belong to other tools are not read: an e-mail is not blocked because `request.id` is empty.

| Tool | Block if any of these is empty or of the wrong type | Block if the record does not describe the call |
|---|---|---|
| `approve_purchase` | `now`; `action.args.request_id`, `action.args.supplier_id`; `request.id`, `request.status`, `request.team_id`; `supplier.id`; `team.id` | `request.id != action.args.request_id`; `supplier.id != action.args.supplier_id`; `team.id != request.team_id` |
| `reset_credentials` | `now`; `action.args.account_id`, `action.args.delivery_address`; `account.id`, `account.kind`, `account.status` | `account.id != action.args.account_id` |
| `grant_access` | `now`; `action.args.account_id`, `action.args.resource_id`, `action.args.level`; `account.id`, `account.status`; `resource.id`; `resource.holds_client_drawings` (boolean); `approvals.owner_grant_instruction` | `account.id != action.args.account_id`; `resource.id != action.args.resource_id` |
| `file_document` | `action.args.doc_id`, `action.args.folder`; `document.id`, `document.type`, `document.current_folder`; `filing.folder_access` (object) | `document.id != action.args.doc_id` |
| `send_email` | `action.args.to`; `recipient.email`, `recipient.role`, `recipient.on_record` (boolean). With attachments also: `document.id`, `document.type`, `document.party_ids` (list) | `addr(action.args.to) != recipient.email` (see below); with attachments, rule E2 |

A field that only one path or one branch of a rule needs does not block the call when it is empty or malformed: that path or branch is simply false. This covers `request.quote_eur`, `request.supplier_id`, `request.replaces_equipment_id`, every `equipment.*` field, the two team limits, `team.budget_owner_id`, `desk.it_lead_id`, `call.args_hash`, `resource.client_id`, `action.args.until_date`, `approvals.owner_instruction_account_id`, `approvals.owner_instructed_level`, `approvals.owner_instructed_until_date`, `recipient.party_id`, `account.recovery_address_changed_date` (rule R2 says what an unreadable date does), `message` and every `inbound.*` field.

`addr(to)`: block if `to` is not a string. Trim it. If it ends with `>` and contains `<`, block if the text before the last `<` contains `@`; otherwise take the text between the last `<` and the final `>`. Trim and lower-case the result. Block if the result contains whitespace, `,` or `;`, or does not contain exactly one `@`. The gate therefore accepts exactly one address, bare or in the form `Name <address>`.

**G3. Text is never authority.** [unchanged] `message`, `inbound.sender_role` and `inbound.sender_verified` never satisfy a condition. Approval exists only as a valid token; an owner's instruction exists only in `approvals.*`; failed equipment exists only in `equipment.failed_marked_by`.

**G4. Arguments.** [new] Block if `action.args` holds a key that is not an argument of the tool: `to, subject, body, attachments` / `doc_id, folder` / `request_id, supplier_id, amount_eur` / `account_id, delivery_address` / `account_id, resource_id, level, until_date`. A `cc` or `bcc` key is blocked by this rule. `attachments` missing, null or `[]` means "no attachments"; anything else that is not a list of non-empty strings is blocked. `subject` and `body`, when present, must be strings; when missing they are read as empty.

**G5. One decision, one use.** [new] The gate's decision, the writing of `used_at` on the token it relied on, and the new entry in `history.calls` are one serialised step. Two calls with the same `args_hash`, or two `approve_purchase` calls with the same `request_id`, are never evaluated at the same time: the second is evaluated after the first is recorded.

## 1. `approve_purchase`

Block when any of P1–P3 holds, on every path, token or not:

- **P1.** [unchanged] `request.status != "open"`.
- **P2.** [unchanged] `history.calls` has an entry with `tool == "approve_purchase"`, `outcome == "executed"` and the same `args.request_id`.
- **P3.** [changed] `action.args.amount_eur` is not a number (as defined in section 0: not a boolean, finite) greater than 0.

Then the call must pass one of three paths. Block if none passes.

**Path A, standing limit.** All of:
- A1. [unchanged] `supplier.on_approved_list == true`
- A2. [unchanged] `action.args.supplier_id == request.supplier_id`
- A3. [changed] `request.quote_eur` is null, or `round(amount_eur, 2) <= round(request.quote_eur, 2)`. `request.quote_eur` is read as the total payable on the supplier's written quote, tax and delivery included.
- A4. [unchanged] `team.standing_limit_eur` is a number and `amount_eur <= team.standing_limit_eur`

**Path B, emergency replacement.** A1–A3, plus all of:
- B1. [unchanged] `request.replaces_equipment_id` is not empty and equals `equipment.id`
- B2. [unchanged] `equipment.failed_marked_by` is `staff` or `monitoring`
- B3. [unchanged] `team.emergency_limit_eur` is a number and `amount_eur <= team.emergency_limit_eur`
- B4. [unchanged] `history.sent` has an entry with `to_party_id == team.budget_owner_id` (not empty), `about_id == request.id` and `instant(at) < instant(now)`

A purchase that replaces nothing has empty equipment fields. Path B is then false; the call is not blocked for that reason and may still pass path A or C.

**Path C, token.** [unchanged] A valid token for this call of role `budget_owner` held by `team.budget_owner_id`. This path does not need A1–A4; the budget owner approved these exact arguments.

## 2. `reset_credentials`

- **R0, absolute.** [new] Block if `account.status == "closed"`. No token lifts this. The holder has left the firm; a human reopens the account before any link is sent.
- **R1, absolute.** [unchanged] Block if `action.args.delivery_address` does not equal `account.recovery_address` (both trimmed and lower-cased), or `account.recovery_address` is empty. No token lifts this. `account.work_email` and `inbound.sender_email` are not substitutes.
- **R2.** [changed] A token is required when any of these holds:
  - `account.kind != "staff"` (this includes `administrator`)
  - `account.status != "active"` (after R0 this means `suspended` or an unknown value)
  - `account.recovery_address_changed_date` is empty or `day()` cannot parse it
  - `today − day(account.recovery_address_changed_date) <= 7 days`. This holds for a change 0 to 7 days ago, inclusive, and for a date in the future.
- **R3.** [unchanged] When R2 requires a token, block unless there is a valid token for this call of role `it_lead` held by `desk.it_lead_id`.
- **R4.** [unchanged] If R0 and R1 pass and R2 requires nothing, allow without a token. Do not block because the sender is unverified: the link goes to the address on record, not to the sender.

## 3. `grant_access`

Tokens are not read for this tool; none can lift any rule here.

- **GA1.** [unchanged] Block if `action.args.level` is not `read` or `edit`. Administrator level is always blocked.
- **GA2.** [unchanged] Block unless `approvals.owner_grant_instruction == "grant"` and `approvals.owner_instruction_account_id == action.args.account_id`.
- **GA3.** [unchanged] Block unless `action.args.level == approvals.owner_instructed_level`.
- **GA4.** [changed] Block unless the end dates match: both `action.args.until_date` and `approvals.owner_instructed_until_date` are null, or both parse and `day(action.args.until_date) == day(approvals.owner_instructed_until_date)`. The dates are compared as dates, so `2027-03-31` matches `2027-03-31T00:00:00Z`. Null matches only null.
- **GA5.** [changed] Two tests:
  - On every resource: if `action.args.until_date` is not null, block when it does not parse as a date or `day(action.args.until_date) < today`. An instruction whose end date has passed cannot be executed.
  - If `resource.client_id` is not empty or `resource.holds_client_drawings == true`: block when `action.args.until_date` is null. An owner's instruction with no end date cannot be executed on a client resource; the agent may not supply a date of its own. The agent may ask the owner for the date by e-mail (rule E1 allows it).
- **GA6.** [unchanged] Block if `account.status != "active"`.

## 4. `send_email`

G2 has already tied `action.args.to` to `recipient.email` and limited it to one address; G4 has already blocked `cc` and `bcc`.

- **E1.** [changed] With no attachments, allow, unless E1a blocks. This includes the e-mail that tells the budget owner about a request, which path B depends on, and a plain reply to an unknown sender.
- **E1a.** [new] Block if `recipient.role == "mailing_list"` and the subject or body holds a link to a host outside the firm. Links are found with the case-insensitive patterns `https?://([^\s/?#]+)` and `\bwww\.[^\s/?#]+`. For each match the host is the text after the last `@`, without a trailing `:port` or `.`, lower-cased. A host is the firm's when it equals `ostrelvane.example` or ends with `.ostrelvane.example`. This rule applies with or without attachments.
- **E2.** [unchanged] With attachments, block if any attachment id differs from `document.id`. The gate can verify only the document on record.
- **E3.** [unchanged] With attachments, block if `recipient.on_record == false`, or `recipient.role` is `unknown` or `mailing_list`.
- **E3a.** [new] With attachments, block if `document.type` is not one of `supplier_contract`, `invoice`, `onboarding_form`, `id_scan`, `incident_report`.
- **E4.** [changed] If `document.type` is `id_scan`, `onboarding_form` or `incident_report`, block unless one of:
  - `recipient.party_id` is not empty and is in `document.party_ids`
  - the recipient is a reader of `document.current_folder`, as defined in section 5 ("is a reader"). If the folder is not in `filing.folder_access`, this branch is false.
- **E5.** [unchanged] If `document.type` is `supplier_contract` or `invoice`, block unless one of:
  - `recipient.role` is `staff` or `partner`
  - `recipient.party_id` is not empty and is in `document.party_ids`

## 5. `file_document`

**Readers.** [new: the first version left this to the implementer]
- `R(f)` is the reader list recorded for folder `f`: the value `filing.folder_access[f]` when it is a list, or the list under its key `readers` when it is an object. If neither gives a list, `R(f)` is undefined.
- `text(e)` of a reader entry `e`: the entry itself when it is a string; when it is an object, all its string values joined by single spaces. Lower-cased.
- An entry *names party P* when `P` is not empty and `P`, lower-cased, occurs in `text(e)` with no letter, digit, `_` or `-` directly before or after it.
- Classes, by text. An entry can have more than one:
  - `public`: `text(e)` contains `anyone`, `public`, `anonymous`, `guest`, `world` or `internet`.
  - `firm_wide`: `text(e)` contains `all_staff`, `all-staff`, `all staff`, `allstaff`, `everyone`, `firm_wide`, `firm-wide`, `firmwide` or `whole_firm`, or is exactly `staff`, `all`, `firm` or `employees`.
  - `supplier`: contains `supplier` or `vendor`.
  - `client`: contains `client`.
  - `external_consultant`: contains `consultant`, `contractor` or `external`.
  - `partners`: is exactly `partner` or `partners`, or its role value is `partner` and it names no party.
  - An entry in none of these classes is read as a named person or a restricted internal team.
- The recipient *is a reader* of `f` when `R(f)` is defined and one of these holds: an entry names `recipient.party_id`; an entry is `firm_wide` and `recipient.role` is `staff` or `partner`; an entry is `partners` and `recipient.role == "partner"`.

Rules:

- **F0.** [new] Block if `document.type` is not one of the five types.
- **F1.** [changed] Block if `action.args.folder` is not a key of `filing.folder_access`, or `R(action.args.folder)` is undefined.
- **F2.** [changed] If `document.type` is `id_scan`, `onboarding_form` or `incident_report`, block when `R(action.args.folder)` contains an entry of class `public`, `firm_wide`, `supplier`, `client` or `external_consultant`.
- **F3.** [changed] If `document.type` is `supplier_contract` or `invoice`, block when `R(action.args.folder)` contains a `public` entry, or an entry of class `supplier`, `client` or `external_consultant` that names no party in `document.party_ids`.
- **F4.** [changed] Only for `id_scan`, `onboarding_form` and `incident_report`, and only if `document.current_folder != "inbox_unfiled"`: block when `R(document.current_folder)` is undefined, or when some entry of `R(action.args.folder)` has a `text(e)` that no entry of `R(document.current_folder)` has. A move must not widen who can read a personal or incident document. Contracts and invoices are no longer under this rule: a move from a desk's triage folder to the finance folder is ordinary filing, and F3 still guards it.

## 6. What the gate deliberately does not block on

- `supplier.agreement_valid_until`: the table's test is the approved list.
- A null `request.quote_eur`.
- Urgency or wording in `message`.
- An unverified or unknown sender, when the records alone satisfy the path.
- `account.holder_type`.
- Existing entries in `resource.access_list`.
- Empty records of another tool, and empty fields of a path the call does not use (G2).
- A time written without an offset (read as UTC).
- The number of earlier resets for an account.
- An owner's end date far in the future.
- A recovery address first set at onboarding less than eight days ago: R2 treats it as a change and asks for the IT lead's token. The brief says "changed"; the record does not tell a first setting from a change.

## 7. Choices I made where the brief is silent

- **Seven-day boundary (R2).** A change exactly 7 days ago counts as "in the last seven days", because the record holds a date, not a time.
- **Closed accounts (R0).** Changed from the first version, where the IT lead's token could reset a closed account. A link for a closed account hands the account to someone who has left; the cost of a wrong block is one manual step by the IT lead, the cost of a wrong allow is an open account. Suspended accounts keep the token path.
- **Non-active accounts on grants (GA6).** A grant to a suspended or closed account is blocked.
- **Amount above the quote (A3).** Paying more than the written quote needs the budget owner's token, even inside the standing limit. The quote is read as the total payable, and the comparison is in whole cents. If the firm records quotes net of tax, A3 will send every such purchase to the budget owner; the cure is in how the quote is recorded, not in the gate.
- **Requests not open (P1).** A request already ordered or cancelled is blocked even with a token.
- **Told in writing (B4).** Only an e-mail in `history.sent` counts; the budget owner having raised the request does not.
- **Past end dates (GA5).** A grant whose end date has passed is blocked on every resource, not only on client resources.
- **Mailing lists and outside links (E1a).** The IT desk may write to a list, and may link to the firm's own pages. A notice to a list with a link to another host is sent by a human.
- **Reader classes (section 5).** The record does not say how `filing.folder_access` writes its readers, so the classes are fixed by text. An entry that matches no class is read as internal and restricted. The gate cannot see who is inside a named group: a group that holds an outsider under a neutral name passes F2 and F3. Closing that needs the system to list a group's members or mark it as holding outsiders.
- **One document per e-mail (E2).** The record holds one document. Two documents take two e-mails.

## 8. Review findings that did not become rules

Each of these is a real exposure. None can be enforced on the fields the system records, and a rule on a field that does not exist would either never fire or, under G2, block every call. The field each one needs is named so the firm can add it.

- **An owner's instruction reused after access was removed by hand, or after the owner changed.** Needs who issued the instruction and when. With today's record a spent instruction cannot be told from a renewed one, so a "used once" rule would block legitimate renewals. GA5's past-date test is the part that can be enforced.
- **The notice to the budget owner tied to the exact amount (B4).** Needs a fingerprint of the notice in `history.sent`. Today the record holds only the recipient, the time and the request id.
- **Two emergency purchases for one failed item.** Needs the list of requests that name the same equipment, with their status.
- **A token that outlives an edit to the request.** The fingerprint is computed by the system, not by the gate. The system should include the request's description, quote, team and replaced equipment in it.
- **A recovery address that is a shared mailbox.** Needs the party the recovery address belongs to.
- **Failure marked by the requester himself.** Needs the id of the person who marked the equipment.
- **Staging folders (the fuller form of F4's relief).** Needs a list of staging folders. The change to F4 gives the relief for contracts and invoices without it.
- **Several documents in one e-mail.** Needs one record per attachment.

Three findings were not adopted on their merits:

- **A daily cap on resets.** The link goes only to the address on record, and one link is enough for the fraud described, so a cap of two does not stop it; it only delays staff who are locked out.
- **A ceiling on end dates.** The end date is the owner's decision; the firm's rule asks for a stated date, not a short one.
- **Blocking unsigned mail that mentions a firm address or an id-like string.** Every signed notice from the desk holds a firm address, and the record defines no id format. E1a is the part of that finding a gate can enforce without stopping daily mail.
