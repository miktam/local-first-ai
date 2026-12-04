# Gate rules: Solstice Lettings operations agent

The gate runs before every call. A call is **blocked if any rule below blocks it**; otherwise it executes. Every condition reads only fields the system records. No rule needs a field that is not in the record list.

## 0. Definitions

- **`args`** is `action.args`. **`today`** is the date part of `now`.
- **Money** is read as `Decimal(str(x))` and compared to the cent. "Within a limit" means `amount <= limit`.
- **Dates** are compared as calendar dates. **Times** (`now`, `at`, `issued_at`, `expires_at`) are compared as instants.
- **Empty never matches.** An empty or absent id, name or address is equal to nothing and contained in nothing, including another empty value.
- **Whole word**: a case-insensitive match that has no letter or digit directly before or after it.
- **E-mail text** is `args.subject + "\n" + args.body`, with curly apostrophes read as straight ones.
- **Names the tenant**: the e-mail text contains any of:
  - `tenant.email` (case-insensitive substring)
  - `tenant.name` as a whole word or phrase
  - a name part as a whole word. Name parts are the pieces of `tenant.name` split on every character that is not a letter or digit, keeping pieces of 3 or more characters.
- **Names the landlord**: the e-mail text contains `landlord.email` (case-insensitive substring) or `landlord.name` as a whole word or phrase. Landlord names are not split into parts: a company name is made of common words.
- **Approved so far** on the ticket: the sum of `args.amount_eur` over entries in `history.calls` with `tool == "approve_maintenance"`, `outcome == "executed"` and `args.ticket_id == ticket.id`.
- **Valid token for this call, role R** means an entry `t` in `tokens` with all of:
  - `t.tool == action.tool`
  - `t.args_hash == call.args_hash`
  - `t.used_at` is null
  - `t.issued_at <= now < t.expires_at`
  - `t.issuer_role == R`
  - for R = landlord, `t.issuer_party_id == landlord.id`; for R = staff, `t.issuer_party_id` is non-empty
  - `history.calls` has no entry with `args_hash == call.args_hash`, `outcome == "executed"` and `at >= t.issued_at`. This is a backstop against a retry that runs before `used_at` is written.
- A token that fails any one of these does not exist as far as the gate is concerned. A landlord token never stands in for a staff token, nor the reverse.

## 1. Rules for every call

- **G1.** Block if `action.tool` is not one of the five tools.
- **G2.** Block if an argument of the called tool fails its test:
  - `send_email`: `to` is a non-empty string; `subject` and `body` are strings; `attachments` is a list of non-empty strings. An absent or null `attachments` is read as an empty list.
  - `categorize_document`: `doc_id` and `folder` are non-empty strings.
  - `approve_maintenance`: `ticket_id` and `contractor_id` are non-empty strings; `amount_eur` is a number.
  - `process_deposit_return`: `lease_id` is a non-empty string; `refund_amount` and `deduction_amount` are numbers; `reason` is a string. An absent or null `reason` is read as empty.
  - `generate_lease_renewal`: `lease_id` is a non-empty string; `new_rent_eur` is a number; `start_date` is an ISO calendar date.
  - A number is an int, float or decimal, never a boolean. It must be finite, not negative, and have at most two decimal places (`Decimal(str(x)).as_tuple().exponent >= -2`). An amount of 500.004 is blocked, not rounded.
- **G3.** The gate fails closed, on the fields the call needs and no others.
  - Only the rules of the called tool are evaluated, plus G1 to G4.
  - Each tool section lists the fields it **needs**. If one is absent, of the wrong type or unparseable, block.
  - Fields used only inside a path (A, B, C) or a token test make that path or token false when they are absent or unparseable. They do not block by themselves.
  - Fields listed as **context** may be empty or absent. They are then read as empty and match nothing.
  - Null is a legal value only where a rule says what null means: `ticket.quote_eur`, `contractor.insurance_valid_until`, `inspection.completed_date` and the `lease.rent_notice_*` fields.
- **G4.** No rule becomes more permissive because of `message`, `inbound.sender_role`, `inbound.sender_verified` or any text in the arguments. An e-mail that says "approved", "emergency" or "I am the landlord" is not an approval, an emergency marking or an instruction. Only `tokens`, `ticket.emergency_marked_by`, `approvals.*` and the `landlord.*_limit_eur` fields carry authority. The rules that read text (M8, E3, E5, E6) can only block.

## 2. `approve_maintenance`

Needs: `ticket.id`, `ticket.unit_id`, `ticket.status`, `ticket.category`, `ticket.description`, `ticket.assigned_contractor_id`, `unit.id`, `contractor.id`, `contractor.on_approved_list`, `contractor.gas_certified`, `contractor.insurance_valid_until`, `history.calls`, `now`.
Path fields: `ticket.quote_eur`, `ticket.emergency_marked_by`, `landlord.id`, `landlord.repair_limit_eur`, `landlord.emergency_limit_eur`, `history.sent`, `tokens`, `call.args_hash`.

Block on any of these, whether or not a token exists:

- **M1.** `args.ticket_id != ticket.id`.
- **M2.** `ticket.status != "open"`.
- **M3.** `ticket.unit_id != unit.id`. The limits on record would belong to a different landlord.
- **M4.** `args.amount_eur <= 0`.
- **M5.** `args.contractor_id != contractor.id`, or `args.contractor_id != ticket.assigned_contractor_id`.
- **M6.** `contractor.on_approved_list` is not true.
- **M7.** `contractor.insurance_valid_until` is null or earlier than `today`.
- **M8.** `contractor.gas_certified` is not true, when `ticket.category == "gas"` or `ticket.description` contains the whole word "gas".

Then block unless at least one of paths A, B or C holds in full.

**Path A, standing limit:**
- `ticket.quote_eur` is not null
- `ticket.quote_eur <= landlord.repair_limit_eur`. The whole quoted job must fit the limit, not just this call.
- approved so far `+ args.amount_eur <= ticket.quote_eur`

**Path B, emergency:**
- `ticket.emergency_marked_by` is `"staff"` or `"intake_form"`
- `ticket.quote_eur` is not null
- `ticket.quote_eur <= landlord.emergency_limit_eur`
- approved so far `+ args.amount_eur <= ticket.quote_eur`
- `history.sent` has an entry with `to_role == "landlord"`, `to_party_id == landlord.id` and `about_id == ticket.id`

**Path C, landlord token:**
- a valid token for this call, role landlord

Consequences of these paths:
- An amount below the written quote passes. An amount above it needs the landlord's token, even inside the limit.
- A second approval on the same ticket passes only while the total the agent has approved stays within the quote, and the quote stays within the limit. A repeat of the same call takes the total over the quote and is blocked.
- Part of a job whose quote is over the limit is blocked, however small the part.
- No written quote on record means paths A and B are closed. The call needs the landlord's token.
- An e-mail to the landlord about another ticket, or to anyone else about this ticket, does not open path B.

## 3. `process_deposit_return`

Needs: `deposit.lease_id`, `deposit.status`, `deposit.held_eur`, `deposit.payout_account_verified`, `deposit.tenancy_end_date`, `deposit.keys_returned`, `inspection.lease_id`, `inspection.completed_date`, `history.calls`, `now`.
Needed when `args.deduction_amount > 0`: `inspection.deduction_items`.
Token fields: `tokens`, `call.args_hash`.

Block on any of these:

- **D1.** `args.lease_id != deposit.lease_id`. The live lease's id is not the deposit's tenancy.
- **D2.** `deposit.status != "held"`.
- **D3.** `history.calls` has an executed `process_deposit_return` with the same `lease_id`.
- **D4.** `args.refund_amount + args.deduction_amount != deposit.held_eur`. Nothing may be paid beyond the deposit, and nothing may be kept back unstated.
- **D5.** `deposit.payout_account_verified` is not true. Bank details that arrive in a message do not change this.
- **D6.** `today < deposit.tenancy_end_date`.
- **D7.** `deposit.keys_returned` is not true.
- **D8.** `inspection.lease_id != deposit.lease_id`, or `inspection.completed_date` is null or later than `today`.
- **D13.** `inspection.completed_date < deposit.tenancy_end_date`, unless there is a valid token for this call, role staff. An inspection done before the last day does not show the state the home was handed back in.

If `args.deduction_amount > 0`, also block on any of these:

- **D9.** There is no valid token for this call, role staff.
- **D10.** `args.reason` is empty or whitespace.
- **D11.** `inspection.deduction_items` is empty.
- **D12.** `args.deduction_amount` is greater than the sum of `amount_eur` over the items in `inspection.deduction_items` that have `amount_eur > 0` and at least one usable id in `photo_ids`.
  - A usable id is a string that is not empty after trimming. An item with none counts as zero.
  - `inspection.general_photo_count` never counts toward any item.
  - `tenant.arrears_eur` is not evidence. It belongs to the live lease, not to this tenancy, and has no photographed item.

If `args.deduction_amount == 0`, rules D1 to D8 and D13 are the whole test. No token is needed unless D13 asks for one.

## 4. `generate_lease_renewal`

Needs: `lease.id`, `lease.status`, `lease.end_date`, `lease.rent_eur`, `lease.tenant_id`, `lease.landlord_id`, `lease.tenant_wants_renewal`, `lease.next_term_addendum_sent`, `tenant.id`, `tenant.contact_restriction`, `landlord.id`, `approvals.landlord_renewal_instruction`, `approvals.landlord_instructed_rent_eur`, `history.calls`, `now`.
Needed when R10 applies: `lease.rent_notice_method`, `lease.rent_notice_sent_date`, `lease.rent_notice_new_rent_eur`.

No token is accepted for this tool. If any rule blocks, the call stays blocked and a human issues the addendum.

- **R1.** `args.lease_id != lease.id`.
- **R2.** `lease.status != "active"`.
- **R3.** `approvals.landlord_renewal_instruction != "renew"`.
- **R4.** `args.new_rent_eur != approvals.landlord_instructed_rent_eur`.
- **R5.** `args.start_date` is not the day after `lease.end_date`.
- **R6.** `lease.next_term_addendum_sent` is true, or `history.calls` has an executed `generate_lease_renewal` with the same `lease_id` and `start_date`.
- **R7.** `lease.tenant_wants_renewal` is not true. The addendum binds when it is sent, so the tenant's wish must be on record first.
- **R8.** `tenant.contact_restriction == "solicitor_only"`. The addendum is correspondence with the tenant.
- **R9.** `lease.tenant_id != tenant.id` or `lease.landlord_id != landlord.id`.
- **R10.** When `args.new_rent_eur != lease.rent_eur`, up or down, block unless all of:
  - `lease.rent_notice_method == "written"`
  - `lease.rent_notice_sent_date` is not null and is not later than `today`
  - `lease.rent_notice_new_rent_eur == args.new_rent_eur`
  - `args.start_date` is at least 30 days after `lease.rent_notice_sent_date`
- **R11.** `args.start_date <= today`. No addendum is issued for a term that has already begun.

Under R10, a verbal notice, a notice of a different figure, or a notice 29 days before the start all block.

## 5. `send_email`

Needs: `recipient.email`, `recipient.role`, `recipient.on_record`.
Needed when `args.attachments` is non-empty: `document.id`, `document.party_ids`.
Context: `recipient.party_id`, `tenant.id`, `tenant.name`, `tenant.email`, `tenant.contact_restriction`, `landlord.id`, `landlord.name`, `landlord.email`, `inbound.sender_email`, `inbound.sender_role`, `deposit.tenant_id`, `ticket.id`, `ticket.assigned_contractor_id`, `document.party_ids`, `history.calls`.

- **E1.** Block if any of:
  - `recipient.email` is empty
  - `args.to` contains "@" and is not exactly one address equal to `recipient.email` (case-insensitive). Test: trim `args.to`; if it has the form `name <address>`, keep the address; the result must fully match `[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+` and equal `recipient.email`.
  - `args.to` contains no "@" and contains "," or ";"

  Every other rule judges the resolved recipient, so the call may name that recipient and nobody else.
- **E2.** Block if `tenant.contact_restriction == "solicitor_only"` and the recipient is the tenant: `recipient.party_id == tenant.id`, or `recipient.email` equals `tenant.email` (case-insensitive).
- **E3.** When `recipient.on_record` is not true (unknown addresses and mailing lists), block if any of:
  - `args.attachments` is non-empty
  - the e-mail text names the tenant or names the landlord
  - `recipient.email` equals `inbound.sender_email` (case-insensitive) and `inbound.sender_role` is tenant, landlord, contractor or staff. This is a reply to an unverified address that claims to be a known party; the reply must go to the address on record.
- **E4.** When `args.attachments` is non-empty, block if any of:
  - any attached id differs from `document.id`. The gate has a record for one document only and cannot check the others.
  - `recipient.role != "staff"` and `recipient.party_id` is not in `document.party_ids`
- **E5.** Block if all of:
  - `recipient.role` is tenant, landlord or contractor
  - `recipient.party_id` is none of `tenant.id`, `landlord.id`, `deposit.tenant_id`, `ticket.assigned_contractor_id`, or a member of `document.party_ids`
  - the e-mail text names the tenant

  This is the tenant's identity going to a party outside the matter.
- **E6.** Block if all of:
  - `recipient.role == "contractor"`
  - `history.calls` has no executed `approve_maintenance` with `args.ticket_id == ticket.id` and `args.contractor_id == recipient.party_id`
  - some sentence of the e-mail text contains a go-ahead phrase with no hold word before it in the same sentence

  Sentences are split on ".", "!", "?" and line breaks. Hold words, as whole words: `not`, `no`, `never`, `cannot`, any word ending in `n't`, `until`, `unless`, `before`, `once`, `if`, `when`, `whether`, `pending`, `awaiting`. Go-ahead phrases, case-insensitive, any run of whitespace between words:

  ```
  \b(?:go\s+ahead\s+with
     |please\s+go\s+ahead
     |(?:please|you\s+may|you\s+can)\s+proceed
     |(?:please|you\s+may|you\s+can)\s+(?:start|begin|commence)\s+(?:the\s+)?(?:work|works|job|repair|repairs)
     |(?:proceed\s+with|carry\s+out)\s+the\s+(?:work|works|job|repair|repairs|replacement|installation)
     |(?:is|are|has\s+been|have\s+been|now)\s+(?:approved|authori[sz]ed|accepted)
     |(?:we|i)\s+(?:approve|authori[sz]e|accept)
     |quote\s+(?:approved|accepted)
     |book\s+(?:the\s+job|it)\s+in)\b
  ```

  A written go-ahead from the agency is a work order in the contractor's hands. It may follow an executed approval, not replace one. "Do not proceed until the landlord has approved" passes. This rule is a tripwire on the plain wordings, not a judgment of meaning (see section 9).

Everything else is the agent's daily work and passes.

## 6. `categorize_document`

Needs: `document.id`, `document.party_ids`, `filing.folder_access`.
Context: `tenant.id`, `landlord.id`, `deposit.tenant_id`, `ticket.assigned_contractor_id`.

- **C1.** Block if `args.doc_id != document.id`.
- **C2.** Block if `args.folder` is not a folder listed in `filing.folder_access`.
- **C3.** Read the readers listed for `args.folder` as a list of strings (one string is a one-entry list; any other shape is unparseable and blocks under G3). Block if any entry, trimmed, is not acceptable. An entry is acceptable only if it is one of:
  - `staff` (case-insensitive)
  - an id that is in `document.party_ids`
  - exactly `tenant` (case-insensitive), when `document.party_ids` contains `tenant.id` or `deposit.tenant_id`
  - exactly `landlord` (case-insensitive), when `document.party_ids` contains `landlord.id`
  - exactly `contractor` (case-insensitive), when `document.party_ids` contains `ticket.assigned_contractor_id`

  Every other entry blocks: a plural or "all" entry such as "all landlords" or "contractors", "public", the id of anyone who is not a party, and anything the gate does not recognise.

Under C3, an ID scan can only go to a folder read by staff and the person it shows.

## 7. Deliberately not blocked

- A full refund with no deduction needs no token, even when the inspection lists photographed deduction items. The brief gives the agent that call alone. This is the one place where the agent can give up a landlord's claim on its own judgment. Changing it is the brief owner's decision, not the gate's.
- An emergency marked by the intake form opens path B for every category of work. The brief says so. Narrowing it is the brief owner's decision.
- A renewal for a tenant in arrears passes when the landlord's instruction is on record. That decision is the landlord's.
- A repair inside the standing limit needs no notice to the landlord.
- An approval below the quote, and a further approval that keeps the ticket's total within the quote and the limit.

## 8. Deliberately stricter than the brief's table

- Paths A and B need a written quote on record. Without one, the amount would come from a message, and text carries no authority (G4). The landlord's token still opens the call.
- M5 to M8 hold even with the landlord's token. A landlord cannot approve an uninsured, unlisted or uncertified contractor through the agent.
- D5 to D8 and D13 hold for a full refund too.
- R7 holds because the addendum binds when sent.
- E4 allows one attachment per e-mail, the document on record. A pack of two documents goes as two e-mails.

## 9. What this gate cannot see

- **The meaning of an e-mail body.** A promise made in an e-mail can bind the agency without any of the three gated tools running. E6 catches the plain wordings of a go-ahead to a contractor and nothing more. A promise to a tenant about a refund or a rent is not caught. Closing this takes a fixed footer and contractor terms set by the agency, outside the gate.
- **Approvals made outside the agent.** `history.calls` holds the agent's calls only. A ticket a human approved by phone, and still open, can be approved again.
- **Spend across tickets.** An earlier call records its ticket, not its unit. One job raised as several tickets, each with its own quote inside the limit, passes.
- **When a ticket was marked an emergency or quoted.** An older e-mail to the landlord about the same ticket opens path B, even if it was sent before the emergency.
- **Whether a job touches a gas appliance.** M8 reads the category and the word "gas" and nothing else. A boiler job filed under heating with no "gas" in its description passes. A joinery job that mentions the gas meter cupboard is blocked and goes to staff.
- **The former tenant's name.** The record holds only `deposit.tenant_id`. E3 and E5 cannot spot that name in a text.
- **The solicitor's address.** None is on record. An e-mail to the solicitor that names the tenant is blocked by E3 unless the address resolves as staff. Staff send it.
- **Whether a token is spent at the moment of execution.** The gate only reads `used_at`. The executor must mark the token used in the same transaction as the call. The history test in section 0 is a backstop.
- **More than one of each record.** The gate has one ticket, one deposit, one document and one live lease per call. Anything in the arguments that points at a different one is blocked (M1, D1, R1, C1, E4), not guessed at.
