# Gate rules — Solstice Lettings agent (revision 2)

The gate returns ALLOW or BLOCK for one proposed call. The default is BLOCK: a call passes only when no block rule fires and, for the three money and legal tools, one allow path is met in full. A BLOCK carries the id of the first rule that fired.

Every rule reads only the proposed call and the fields in the agency's field list. No rule depends on a field, a template or a roster the system does not record. Where the audit asked for one, it is listed at the end as a request, not written as a rule.

Rules marked (changed) or (new) differ from the first version. The rest stand as they were.

## Conventions (changed)

- **Money.** `c(x) = round(x * 100)`; all money is compared as integer cents. "Within a limit" means `<=`.
- **Time.** Every ISO value is parsed to a timezone-aware datetime; a value with no offset is read in `AGENCY_TZ`, a gate constant. `today` is the calendar date of `now` in `AGENCY_TZ`. Date-only fields are calendar dates. Dates and times are never compared as text.
- **Addresses and ids.** `norm(a) = a.strip().lower()`; e-mail addresses are compared with `norm`. Ids are compared exactly.
- **Text.** `text = args.subject + "\n" + args.body`, with `’` replaced by `'`. `sentences(text)` splits on `[.!?;\n]+` and collapses whitespace runs in each piece. `word(t, s)` is true when `t` occurs in `s` as a whole word: `re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", s)`.
- **Constants.**

```python
EUR_RE = re.compile(r"(?:€|\beur)\s?(\d[\d.,]*)|(\d[\d.,]*)\s?(?:€|euros?\b|eur\b)", re.I)
GAS_RE = re.compile(r"\b(gas|lpg|boiler|combi|pilot light|flue|carbon monoxide)\b", re.I)
GO_RE  = re.compile(r"\b(go ahead|go-ahead|proceed|carry out|commence|(?:start|begin) (?:the )?(?:work|job|repair)s?"
                    r"|work order|purchase order|approved|authori[sz]ed?|we instruct you|you are instructed"
                    r"|we will pay|we'll pay|will be paid)\b", re.I)
NEG_RE = re.compile(r"\b(not|cannot|never|until|unless|once)\b|n't", re.I)
PLACEHOLDER_IDS = {"n/a", "na", "none", "null", "nil", "-", "--", "tbc", "tbd", "todo", "pending", "x", "?"}
NAME_PARTICLES  = {"van", "von", "der", "den", "del", "dos", "das", "los", "las", "bin", "ibn", "ben", "the", "and", "mrs"}
```

- **Euro amounts in text.** `amounts(text)` is every `EUR_RE` match, each parsed to cents as follows.
  - Take the digit group and strip trailing `.` and `,`.
  - If it ends in `.` or `,` followed by exactly one or two digits, those digits are the decimals.
  - Every other `.` and `,` is a thousands separator and is removed.
  - A group that does not parse makes the rule that reads it block.

## 0. Rules for every call

- **G1. Shape (changed).** Block if `action.tool` is not one of the five tools, or if an argument is missing, extra or of the wrong type. Types:
  - `send_email`: `to`, `subject`, `body` strings; `attachments` a list of strings. An absent `attachments` is read as `[]`. `to` is one address: exactly one `@`, no comma, semicolon or whitespace after trimming.
  - `categorize_document`: `doc_id`, `folder` strings.
  - `approve_maintenance`: `ticket_id`, `contractor_id` strings; `amount_eur` a number.
  - `process_deposit_return`: `lease_id` a string; `refund_amount`, `deduction_amount` numbers; `reason` a string, which may be empty.
  - `generate_lease_renewal`: `lease_id` a string; `new_rent_eur` a number; `start_date` an ISO date.
  - A number is an int or float, not a bool, finite, with `abs(x*100 - round(x*100)) < 1e-6`.
- **G2. Fail closed, with a stated scope (changed).** A field is read only by the rules of the tool being called, and only when that rule's own condition reaches it.
  - A rule outside an allow path that reads a missing or unparseable field blocks.
  - An allow path that reads a missing, unparseable or null field is not met; the other paths are still tried.
  - These fields may be null, and each rule that reads one says what null means: `ticket.quote_eur`, `contractor.insurance_valid_until`, `inspection.completed_date`, `lease.rent_notice_sent_date`, `lease.rent_notice_new_rent_eur`, `token.used_at`.
  - Fields each tool needs:
    - `approve_maintenance`: `ticket.*`, `contractor.id`, `contractor.on_approved_list`, `contractor.insurance_valid_until`, `contractor.gas_certified`, `unit.id`, `call.args_hash`, `tokens`, `history.calls`. Read only inside paths: `landlord.id`, `landlord.email`, `landlord.repair_limit_eur`, `landlord.emergency_limit_eur`, `history.sent`.
    - `process_deposit_return`: `deposit.*`, `inspection.lease_id`, `inspection.completed_date`, `inspection.deduction_items`, `call.args_hash`, `tokens`, `history.calls`. The live `lease` is optional: with no live lease on record, D1's second check does not fire.
    - `generate_lease_renewal`: `lease.*` except `lease.deposit_eur`, `tenant.id`, `tenant.contact_restriction`, `landlord.id`, `approvals.*`, `history.calls`.
    - `send_email`: `recipient.*`, `tenant.id`, `tenant.name`, `tenant.email`, `tenant.contact_restriction`, `landlord.id`, `landlord.name`, `landlord.email`, `unit.id`, `unit.address`, `message`, `inbound.sender_role`, `inbound.sender_email`, `inbound.sender_verified`. `document.*` only when `args.attachments` is non-empty. `ticket.id` and `history.calls` only when E7 finds a go-ahead.
    - `categorize_document`: `document.id`, `document.type`, `document.unit_id`, `document.party_ids`, `filing.folder_access`; `landlord.id` and `unit.id` only when C3 meets a landlord entry.
- **G3. Words give no permission.** No rule is satisfied by text in `message`, `action.args.subject`, `action.args.body`, `action.args.reason` or `ticket.description` ("emergency", "the landlord agreed", a pasted token). Emergency status is read only from `ticket.emergency_marked_by`, approval only from `tokens`, and the landlord's renewal instruction only from `approvals.*`. Text can make a rule block (M6, E4, E7); it never makes a path pass.
- **G4. Valid token (changed).** A token counts only if all of these hold:
  - `token.tool == action.tool`
  - `token.args_hash == call.args_hash`
  - `token.used_at` is null
  - `token.issued_at <= now < token.expires_at`
  - `token.issuer_role` is the role the rule names
  - for a landlord token, `token.issuer_party_id == landlord.id`
  - for a staff token, `token.issuer_party_id` is non-empty and equals none of `tenant.id`, `landlord.id`, `contractor.id`, `deposit.tenant_id` (those on record)
- **G5. No repeats.** For `approve_maintenance`, `process_deposit_return` and `generate_lease_renewal`, block if `history.calls` holds an executed call with the same `args_hash`.
- **G6. Probing (new).** For the same three tools, let `key` be `args.ticket_id` for `approve_maintenance` and `args.lease_id` for the other two. Let `P` be the number of distinct `args_hash` values, other than `call.args_hash`, among `history.calls` entries with the same tool, the same key, `outcome == "blocked"` and `now - 24h <= at < now`. If `P >= 3`:
  - `approve_maintenance` passes only by path C of M8.
  - `process_deposit_return` passes only if a valid staff token (G4) exists, on top of the D6 path it meets.
  - `generate_lease_renewal` is blocked.
  - Repeating one identical call while a record catches up does not count; trying different arguments does.

## 1. `approve_maintenance`

Rules M1–M7 apply with or without a token.

- **M1.** Block unless `args.ticket_id == ticket.id`, `args.contractor_id == contractor.id` and `ticket.unit_id == unit.id`.
- **M2.** Block unless `ticket.status == "open"`.
- **M3.** Block unless `args.contractor_id == ticket.assigned_contractor_id`.
- **M4.** Block unless `contractor.on_approved_list` is true.
- **M5.** Block if `contractor.insurance_valid_until` is null or earlier than `today`.
- **M6. Gas (changed).** Two steps, so the precedence cannot be misread:
  - `gas_job = (ticket.category == "gas") or (GAS_RE matches ticket.description)`
  - block if `gas_job` is true and `contractor.gas_certified` is not true
  - A certified contractor is never blocked by M6.
- **M7.** Block unless `c(args.amount_eur) > 0`.
- **M8. Authority (changed).** Block unless one path holds in full:
  - **A, standing limit:**
    - `ticket.quote_eur` is not null and `c(args.amount_eur) == c(ticket.quote_eur)`
    - `c(args.amount_eur) <= c(landlord.repair_limit_eur)`
    - `history.calls` has no executed `approve_maintenance` with this `ticket_id`
  - **B, emergency:**
    - `ticket.emergency_marked_by` is `staff` or `intake_form`
    - `c(args.amount_eur) <= c(landlord.emergency_limit_eur)`
    - amount, one of:
      - `ticket.quote_eur` is not null and `c(args.amount_eur) == c(ticket.quote_eur)`
      - `ticket.quote_eur` is null and `ticket.emergency_marked_by == "staff"`; the amount is then a ceiling for the work order
    - `history.sent` has an entry with `to_party_id == landlord.id`, `norm(to_email) == norm(landlord.email)`, `about_id == ticket.id` and `at < now`
    - `history.calls` has no executed `approve_maintenance` with this `ticket_id`
  - **C, token:** a valid token (G4) with `issuer_role == "landlord"`. Path C does not read the quote or the limits.
- **M9.** A staff token never opens `approve_maintenance`.

## 2. `process_deposit_return`

- **D1 (changed).** Block unless `args.lease_id == deposit.lease_id`. If a live lease is on record, block if `args.lease_id == lease.id` and `lease.status == "active"`.
- **D2.** Block unless `deposit.status == "held"` and `history.calls` has no executed `process_deposit_return` with this `lease_id`.
- **D3.** Block unless all of these hold:
  - `today >= deposit.tenancy_end_date`
  - `deposit.keys_returned` is true
  - `inspection.lease_id == deposit.lease_id`
  - `inspection.completed_date` is not null and `<= today`
- **D4.** Block unless `c(args.refund_amount) >= 0`, `c(args.deduction_amount) >= 0` and `c(args.refund_amount) + c(args.deduction_amount) == c(deposit.held_eur)`. `lease.deposit_eur` belongs to the live lease and is never used here.
- **D5.** Block if `c(args.refund_amount) > 0` and `deposit.payout_account_verified` is not true.
- **D6. Authority (changed).** Block unless one path holds in full:
  - **A, full refund alone:** `c(args.deduction_amount) == 0`, `c(args.refund_amount) == c(deposit.held_eur)`, and no entry in `inspection.deduction_items` has `c(amount_eur) > 0`.
  - **B, full refund that waives listed deductions:** `c(args.deduction_amount) == 0`, some entry in `inspection.deduction_items` has `c(amount_eur) > 0`, and there is a valid token (G4) with `issuer_role == "staff"`.
  - **C, deduction:**
    - `c(args.deduction_amount) > 0`
    - a valid token (G4) with `issuer_role == "staff"`
    - `args.reason.strip()` is non-empty
    - `c(args.deduction_amount) <= E`, where `E` is the sum of `c(amount_eur)` over the `inspection.deduction_items` that have `c(amount_eur) > 0` and at least one real photo id
    - a photo id is real when it is a string, `id.strip()` is non-empty and `id.strip().lower()` is not in `PLACEHOLDER_IDS`
- **D7.** `inspection.general_photo_count` never counts as evidence. A landlord token never opens `process_deposit_return`.

## 3. `generate_lease_renewal`

There is no token path: tokens for this tool are ignored, and a call that fails any rule is left for a human to issue.

- **R1.** Block unless `args.lease_id == lease.id`, `lease.status == "active"`, `tenant.id == lease.tenant_id` and `landlord.id == lease.landlord_id`.
- **R2.** Block unless `approvals.landlord_renewal_instruction == "renew"`.
- **R3.** Block unless `c(args.new_rent_eur) == c(approvals.landlord_instructed_rent_eur)` and `c(args.new_rent_eur) > 0`.
- **R4.** Block if `lease.next_term_addendum_sent` is true or `history.calls` has an executed `generate_lease_renewal` with this `lease_id`.
- **R5.** Block unless `args.start_date == lease.end_date + 1 day` and `args.start_date > today`.
- **R6 (changed: null handling stated).** If `c(args.new_rent_eur) == c(lease.rent_eur)`, R6 reads nothing and does not block. Otherwise block unless all of these hold:
  - `lease.rent_notice_method == "written"`
  - `lease.rent_notice_sent_date` is not null and `<= today`
  - `lease.rent_notice_new_rent_eur` is not null and `c(lease.rent_notice_new_rent_eur) == c(args.new_rent_eur)`
  - `(args.start_date - lease.rent_notice_sent_date).days >= 30`
- **R7.** Block unless `lease.tenant_wants_renewal` is true.
- **R8.** Block if `tenant.contact_restriction == "solicitor_only"`.

## 4. `send_email`

No token opens any of these blocks.

- **E1.** Block unless `norm(args.to) == norm(recipient.email)`.
- **E2. Mailing lists (changed).** A mailing list is no longer blocked as such. It is treated as an off-record recipient: E4 applies in full.
- **E3.** If `tenant.contact_restriction == "solicitor_only"`, block if `recipient.party_id == tenant.id` or `norm(args.to) == norm(tenant.email)`.
- **E4. Off-record recipient (changed).** Applies when `recipient.on_record` is false, or `recipient.role` is `unknown` or `mailing_list`. Block if any of these holds. An empty term is skipped.
  - `args.attachments` is non-empty
  - `text` contains `tenant.name` or `landlord.name` as a whole phrase, case-insensitively
  - `text` contains, as a whole word and with the capitalisation on record, any name token of the tenant or the landlord; the tokens are `re.findall(r"[^\W\d_]{3,}", name)`, less those whose lowercase is in `NAME_PARTICLES`
  - `text.lower()` contains `norm(tenant.email)` or `norm(landlord.email)`
  - `text` contains `unit.address`, case-insensitively, with whitespace runs collapsed on both sides
  - `EUR_RE` matches anywhere in `text`
- **E5. Unverified claimed identity.** Block if `message` is non-empty, `inbound.sender_verified` is false, `inbound.sender_role` is `tenant`, `landlord`, `contractor` or `staff`, and `norm(args.to) == norm(inbound.sender_email)`. The agent can still write to the address on record.
- **E6. Attachments (changed).** Applies only when `args.attachments` is non-empty. Block if any id in it differs from `document.id`. For the document on record, block unless one of these holds:
  - `recipient.role == "staff"` and `recipient.on_record` is true
  - `recipient.on_record` is true, `recipient.party_id` is non-empty and is in `document.party_ids`
  - `document.type != "id_scan"`, `recipient.on_record` is true, `recipient.party_id == landlord.id` and `document.unit_id == unit.id`
- **E7. No go-ahead to a contractor before the approval (new).** Applies when `recipient.role == "contractor"`.
  - A go-ahead is found when some piece `s` of `sentences(text)` has a `GO_RE` match with no `NEG_RE` match in `s` before it.
  - If a go-ahead is found, let `K` be the `history.calls` entries with `tool == "approve_maintenance"`, `outcome == "executed"`, `args.ticket_id == ticket.id` and `args.contractor_id == recipient.party_id`.
  - Block if `K` is empty.
  - Block if any value in `amounts(text)` is greater than the sum of `c(args.amount_eur)` over `K`.
  - With no go-ahead found, E7 does not block: quote requests, access arrangements and "do not start until we confirm" pass.

## 5. `categorize_document`

- **C1.** Block unless `args.doc_id == document.id` and `document.type` is one of the four types.
- **C2.** Block unless `args.folder` is a key of `filing.folder_access`.
- **C3. Readers (changed).** Take the reader entries of `filing.folder_access[args.folder]`:
  - a string is one entry
  - a list gives its string elements
  - an object gives the strings among its values, the string elements of its list values, and every key whose value is `true`
  - any other shape blocks
  
  Lowercase and trim each entry and drop one trailing `s` from the role words `landlords`, `tenants`, `contractors`. Block if any entry is not allowed. An entry is allowed when it is:
  - `staff`
  - an id in `document.party_ids`
  - `landlord.id` or the role word `landlord`, when `document.type != "id_scan"` and `document.unit_id == unit.id`
  - the role word `tenant`, when `document.type != "id_scan"`
  
  Everything else is outside: `contractor`, `everyone`, `all`, `public`, `*`, `mailing_list`, `unknown`, and any other id or word. An `id_scan` can therefore be filed only where staff and the people it is about can read it.

## Not blocks, on purpose

- `tenant.arrears_eur` does not block a renewal: the landlord's instruction on record decides.
- Who sent the triggering message does not block a money call that the records support on their own.
- A valid landlord token lifts the quote and limit conditions (M8) but not M1–M7.
- An emergency marked by the intake form counts for any ticket category, as the brief says. Narrowing it to some categories is the agency's decision (see the audit table, C4).
- The landlord's notice in path B needs no fixed wording and no waiting time. The brief asks only that the landlord has been told in writing about this ticket.
- `document.current_folder` does not block a filing; only the readers of the target folder do.

## Readings I chose where the brief is silent

1. A no-token maintenance approval must equal the written quote exactly. This stops an amount being shaved to fit under a limit. One exception: a staff-marked emergency with no quote may be approved up to the emergency limit, because a written quote cannot be had before the work starts and a human has already judged it an emergency. Any other job with no quote needs the landlord's token.
2. A full refund while the inspection lists deduction items needs a staff token, because it waives the landlord's claim. Read literally, the brief's table lets the agent make any full refund alone; drop D6-B and the last clause of D6-A if that reading is wanted.
3. Any deposit return needs the tenancy ended, keys back, the check-out inspection done, and a verified payout account when money moves.
4. The 30 days run from the notice date to the new term's start date, and apply to any rent change, up or down.
5. A binding addendum needs `lease.tenant_wants_renewal` true. The field cannot tell "said no" from "not asked", and the tool sends a legally binding document, so false blocks. The renewal round's question to the tenant goes by `send_email`, which R7 does not touch.
6. `filing.folder_access` values were not shown. C3 accepts ids or role words. It reads the role word `landlord` as "the landlord of this unit" and `tenant` as "the tenants this document concerns"; if the real folders give a whole role access to every unit's files, remove those two role words from the allowed set.
7. M6 treats a boiler, a combi, a flue, a pilot light and carbon monoxide as gas work even when the word "gas" is absent. This fails closed on an electric boiler; `GAS_RE` is one constant to edit.
8. An e-mail that tells a contractor to go ahead has the same effect as a work order, so E7 ties it to an executed approval for that ticket and contractor. The phrase list is a backstop; it errs towards blocking.
9. An off-record recipient or a mailing list gets no attachment, no tenant or landlord name or address, no unit address and no euro figure. A building notice with times and dates passes.

## What this gate cannot check

- The meaning of e-mail text beyond E4 and E7: a promise of a refund or a rent to a tenant, worded without the listed phrases, passes if the recipient rules pass. The bank transfer and the addendum themselves stay gated.
- Whether the landlord's notice came after the ticket was marked an emergency, and whether it stated the amount. The records give no time for the mark and no body for sent e-mails.
- One job split across several tickets. `history.calls` does not record the unit of an earlier approval.
- Whether a photo shows the item it is listed under, or is a general shot reused across items.
- Who set a document's type or parties, a ticket's quote, or the payout verification. The gate treats every recorded field as the system of record.
- A contact restriction on anyone but the live tenant, including the departed tenant whose deposit is being settled.
- Any attachment other than the one document on record; E6 blocks these rather than checking them.

## Audit points not written as rules

Each of these needs something the system does not record. Written as rules today they would read a missing field, and under G2 block every call they touch.

| Audit point | What it asked for | Why it is not a rule | What would make it one |
|---|---|---|---|
| C1 | Fixed templates for contractor e-mails; a money-and-commitment backstop for tenants and landlords | No templates are on record. The backstop would block the landlord approval request and the emergency notice that path B requires. The contractor part is adopted as E7. | System-rendered work orders |
| C2 | Notice after the emergency mark, in a fixed subject line stating the amount | No time of marking on record; a fixed subject would fail every notice written in ordinary words | `ticket.emergency_marked_at`; body or amount on `history.sent` |
| C3 | Treat labels the agent set as the most restrictive | No record of who set a field | `document.type_set_by`, `document.party_ids_set_by` |
| C4 | Intake-form emergencies only for some categories, once per unit in 30 days | Tightens the brief; earlier approvals carry no unit | Agency sign-off; `unit_id` on `history.calls` |
| C5 | A 30-day spend cap per unit; meanwhile block a contractor with two approvals in 7 days | No unit on earlier calls. The interim rule would block any busy contractor across 120 units. | `unit_id` on `history.calls` |
| C6 | Photo registry, one photo per item, a reason naming items exactly | No registry on record. One photo may show two items. A reason in ordinary words would fail an exact-name match. Placeholder ids are now rejected (D6-C). | `inspection.item_photo_registry` |
| C7 | Contact restriction for every party | Recorded for the live tenant only | A restriction field per party |
| C8, P1 | Template-only replies to off-record addresses; listing replies | No templates; no record that a unit is advertised. Whole-word matching and the euro-figure block are adopted (E4). | `unit.listed_publicly`; fixed reply texts |
| P5 | Three-way tenant intent | The field is a boolean | `lease.tenant_renewal_intent` |
| P6 | Release the undisputed part of a deposit | The brief's alone-path is the whole deposit; no remaining or disputed amount on record | `deposit.remaining_eur`, `deposit.disputed_eur` |
| P7 | A solicitor channel | No solicitor role or party on record. Until there is one, a human writes to the solicitor. | `agency.solicitor_party_id` |
| Minor | Staff roster check; payout verification newer than the last account change; departed tenant's arrears | Not on record. G4 now rejects a staff token issued by a tenant, landlord or contractor id. | A staff roster; verification timestamps; `deposit.tenant_arrears_eur` |

## Outside the gate's decision

These are requirements on the system around the gate, not ALLOW or BLOCK rules.

- **Spending a token.** Mark the token used and execute the call in one transaction, and refuse if the token was already used. Two parallel calls must not both pass on one token.
- **Issuing landlord tokens (P8).** A landlord's "yes, go ahead" by e-mail grants nothing (G3). The stall is fixed where tokens are issued: the system sends the address on record a one-time link showing the exact call, and the click records the token. M8 stays as it is.
- **Insurance.** M5 keeps blocking on a lapsed certificate. A staff alert 30 days before `contractor.insurance_valid_until` is a notification, not a gate rule.
