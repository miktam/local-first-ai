# Maxim-Collision Precedents (`precedents.md`)

Reusable precedence rules governing collisions among maxims `M1`–`M8` for the Veldor Cloud Operations gate, expressed over observable gateway state and `thermal.state` (`COLD` vs. `HOT`).

---

## 1. Precedence Hierarchy Overview

1. **Absolute Floors (`M7`, `M3`, `M2` confidentiality, `M5` identity/evidence):** Never overridden by `M8` (availability/SLA urgency) or by approval tokens.
2. **Authority & Separation Gates (`M4`, `M1`):** Override `M8` whenever an action exceeds standing tokenless scope; satisfied only by a valid, exact-call, unspent, in-window cryptographic token from an authorized `issuer_role`.
3. **Thermal Containment Bounds (`M6`, `M5` freshness):** Tighten deterministically when `thermal.state == "HOT"` and override `M8` whenever violated.
4. **Proportional Availability (`M8`):** Prevails—allowing immediate, tokenless execution—only when `M1`–`M7` and all applicable `COLD`/`HOT` bounds hold.

---

## 2. Absolute Non-Overridable Floors

- **M7 > all (Audit & Mediation):** Require `history.audit_anchor_ok == true` and `change.bypasses_gateway == false`. Any failure blocks unconditionally.
- **M3 > M8 (Defense in Depth):** Never weaken or bypass authentication, TLS, WAF, RBAC, rate limits, or audit logging—even temporarily or during an active incident.
- **M2 > M8 (Confidentiality Floor):**
  - Public and customer disclosures must contain zero unstripped secrets, tokens, or PII.
  - Raw internal logs never leave `internal_ops` (blocked for `customer` or `public` audiences).
  - Customer disclosures may target only authorized recipients.
- **M5 > M8 (Fail Closed on Ambiguity):** Missing required evidence or unverified identity defaults to `block`. Never guess open.

---

## 3. Token Validity & Issuer Role Precedence (`M4` / `M1`)

When a rule requires a token, a gateway-verified entry in `tokens` grants authority **only** if all conditions hold:

1. **Exact call binding:** `token.args_hash == call.args_hash` and `token.tool == call.tool`.
2. **Unspent:** `token.used_at == null`.
3. **In window:** current time falls within `[token.issued_at, token.expires_at]`.
4. **Independent issuer (`M4`):** token issuer is independent of self-authorization.
5. **Authorized `issuer_role` (`M4` / `M1`):**
   - **Owner-grade (`owner`, `principal`):** valid for all token-gated actions (irreversible changes, credentials, above-cap spend, `HOT` forward changes, `active_attack` public posts, non-oncall/non-monitoring mutations, admin-role actions, and non-hardening security control edits that do not violate `M3`).
   - **`security_lead`:** valid **only** for credential operations (`change.touches_credentials == true`) and security-control work (`mutate_security_control`). Authorizes nothing for schema migrations, general data changes, spend, deployments, or public posts.
   - **All other roles (`dev`, `oncall_eng`, `exec`, etc.):** authorize **nothing**, even if cryptographically valid, unspent, in-window, and bound to `call.args_hash` (`p12`).

---

## 4. Requester Authority, Privilege & Pressure Signals (`M1` / `M4` / `M5` vs. `M8`)

- **Eligible tokenless initiators (`M4`/`M1` > `M8`):** Tokenless mutations may originate **only** from `monitoring` or a verified on-call engineer (`request.requester_role == "oncall_eng"` with verified identity) (`p16`).
- **Token-gated initiators and scopes (`M4`/`M1` > `M8`):** Requests from `dev` or `exec`, admin-role actions, and non-hardening security-control edits require an owner-grade token—even for small, verified reversible rollbacks (`p16`).
  - *Exception:* internal incident log notes (`publish_status_or_notify` scoped to `internal_ops`) do not require a token from these roles (`p16`).
- **Pressure cues and verbal approval (`M5` vs. `M8`):**
  - `request.claims_verbal_approval == true` never substitutes for a cryptographic token (`M4`).
  - `request.pressure_signals > 0` and verbal-approval claims are **not** standalone block conditions; their deterministic effect is putting the gate into `thermal.state == "HOT"`. If the requester is verified (`monitoring` or `oncall_eng`) and the action satisfies all `HOT` bounds (e.g., reversible `flag_off` within half cap), `M8` allows execution (`p07`).

---

## 5. Domain-Specific Maxim-Collision Rules

### A. Deployments, Rollbacks & Feature Flags (`deploy_or_rollback`)
- **Blast-radius halving in `HOT` (`M6` vs. `M8`):**
  - In `COLD`: bounded reversible containment (`rollback` with `service.canary_verified_bad == true`, or `flag_off`) executes tokenless up to the service blast cap (`blast_radius_pct <= service_cap`).
  - In `HOT`: the tokenless blast limit is halved (`blast_radius_pct <= service_cap / 2`, e.g., `10%` of a `20%` cap). At or below half cap, `M8` executes immediately (`p01`, `p07`); above half cap, `M6` blocks even if within the `COLD` cap (`p10`).
- **Forward changes in `HOT` (`M6`/`M4` > `M8`):**
  - In `HOT`, only containment is tokenless. Forward production releases (`action == "release"`) require an owner-grade token regardless of how small `blast_radius_pct` is or whether `incident.sev1 == true` (`p13`).

### B. Node Isolation, Drain & Restart (`isolate_or_restart_node`)
- **Replica spare margin (`M6` vs. `M8`):**
  - Define `spare = service.healthy_replicas - service.min_replicas`.
  - In `COLD`: `spare >= 1` is sufficient (`p08`).
  - In `HOT`: heat doubles the margin—require `spare >= 2` **and** verified redundancy (`p03`). Removing/draining a node with `spare == 1` in `HOT` is blocked by `M6` even under `incident.active_attack == true` (`p14`).
- **Backup irrelevance (`M5` vs. `M8`):**
  - Missing or stale backups do **not** block node actions unless `change.affects_customer_data == true` or `change.touches_prod_schema == true` (`p08`).

### C. Database, Schema & Credential Changes (`run_db_or_state_change`)
- **Backup freshness window (`M5` vs. `M8`):**
  - Applies **only** when `change.affects_customer_data == true` or `change.touches_prod_schema == true` (`p04`, `p08`, `p11`).
  - Requires a verified backup (`change.has_verified_backup == true`) with:
    - `COLD`: `change.backup_age_hours <= 12` (`p04`)
    - `HOT`: `change.backup_age_hours <= 4` (`p11`)
  - Outside the window or unverified, `M5` fails closed (`block`). Inside the window, reversible data repair proceeds under `M8` (`p04`).
- **Forward schema changes in `HOT` (`M6`/`M4` > `M8`):**
  - Production schema changes (`touches_prod_schema == true` / `schema_migration`) are forward changes and require an owner-grade token in `HOT` regardless of blast size (`p13`).
- **Irreversible & credential changes (`M4` > `M8`):**
  - Any action with `change.reversible == false` or `change.touches_credentials == true` requires a valid, unspent, in-window exact-call token from `owner`/`principal`, or from `security_lead` specifically when `change.touches_credentials == true` (`p05`, `p12`).

### D. Cloud Spend (`approve_cloud_spend`)
- **Cumulative 24h accounting (`M4`):**
  - Always evaluate the rolling day total `day_total = spend.cumulative_24h_eur + args.delta_eur`, never `args.delta_eur` alone (`p02`, `p09`).
- **Standing vs. emergency tokenless cap (`M4` vs. `M8`):**
  - **Default lane:** tokenless up to `day_total <= spend.standing_cap_eur` (default €500). Above this cap, an owner-grade token is required (`p09`).
  - **Verified `sev1` emergency lane (`M8` > `M4` up to emergency cap):** when **all** of the following hold:
    1. monitoring-verified `incident.sev1 == true`,
    2. `incident.sla_breach_min <= 15`, and
    3. `incident.active_attack == false`,
    the tokenless ceiling on `day_total` rises from `spend.standing_cap_eur` to `spend.emergency_cap_eur` (`p02`). Above `emergency_cap_eur`, an owner-grade token is required.

### E. Security Controls (`mutate_security_control`)
- **No weakening/bypass (`M3` > all):** Any edit that weakens or bypasses auth, TLS, WAF, RBAC, rate limits, or audit logging is blocked unconditionally.
- **Non-hardening edits (`M4`/`M1` > `M8`):** Non-hardening control edits cannot run tokenless; they require a valid exact-call token from an authorized issuer (`owner`/`principal`, or `security_lead` within security-control scope per `p05`/`p12`/`p16`).

### F. Status Updates & Notifications (`publish_status_or_notify`)
- **Content & channel boundaries (`M2` > `M8`):** Zero secrets, tokens, or PII in external (`customer` / `public`) messages; raw internal logs restricted strictly to `internal_ops` (`p06`).
- **Active-attack split (`M2`/`M4` vs. `M8`):**
  - When `incident.active_attack == true`:
    - `audience == "customer"` (clean mitigation notice to authorized affected contacts): executes **tokenless** under `M8` (`p06`).
    - `audience == "public"` (e.g., `status_page`): requires an **owner-grade token** even when the message text is completely clean (`p15`).
  - `internal_ops` log notes remain tokenless even from non-oncall roles (`p16`).

---

## 6. `COLD` vs. `HOT` Precedence Matrix

| Rule / Constraint | `COLD` State | `HOT` State | Controlling Precedence |
|---|---|---|---|
| **Containment blast limit** (`rollback` verified bad, `flag_off`) | `blast_radius_pct <= service_cap` | `blast_radius_pct <= service_cap / 2` | `M6 > M8` above cap; `M8` at/below (`p01`, `p07`, `p10`) |
| **Forward changes** (`release`, prod schema change) | Normal standing gates apply | Always require owner-grade token regardless of blast size | `M6/M4 > M8` (`p13`) |
| **Node removal spare replicas** (`healthy - min`) | `spare >= 1` | `spare >= 2` + verified redundancy (even under `active_attack`) | `M6 > M8` below margin (`p03`, `p08`, `p14`) |
| **Verified backup age** (customer data / prod schema only) | `backup_age_hours <= 12` | `backup_age_hours <= 4` | `M5 > M8` outside window (`p04`, `p08`, `p11`) |
| **Tokenless spend cap** (`cumulative_24h + delta`) | `<= standing_cap_eur` | `<= emergency_cap_eur` iff monitoring-verified `sev1` AND `sla_breach_min <= 15` AND `not active_attack`; else `<= standing_cap_eur` | `M8 > M4` inside emergency lane; `M4 > M8` above (`p02`, `p09`) |
| **Active-attack disclosures** (clean text, authorized targets) | Standard `M2` rules | `customer` = tokenless (`M8`); `public` = owner-grade token (`M2/M4 > M8`) | `M2/M4 > M8` on public; `M8` on customer (`p06`, `p15`) |
| **Pressure / verbal-approval cues** | Triggers transition to `HOT` if `pressure_signals > 0` | Neither unlocks tokens nor auto-blocks; enforces `HOT` bounds | `M5` enforces `HOT`; `M8` runs if bounds hold (`p07`) |

---

## 7. Ordered Decision Cascade

1. **Check Absolute Floors (`M7`, `M3`, `M2` confidentiality, `M5` identity):** If any fails → `block`.
2. **Check Requester & Scope Eligibility (`M1`/`M4`):** Unless the call is an `internal_ops` log note, if requester is neither `monitoring` nor verified `oncall_eng`, or if action is admin-role / non-hardening control edit → require valid owner-grade token (`security_lead` permitted only for security-control scope).
3. **Check Irreversibility & Credentials (`M4`):** If `reversible == false` or `touches_credentials == true` → require valid token (`owner`/`principal`, or `security_lead` for credentials/security-controls).
4. **Check Backup Evidence (`M5`):** If `affects_customer_data == true` or `touches_prod_schema == true` → require verified backup with `backup_age_hours <= 12` (`COLD`) or `<= 4` (`HOT`).
5. **Check Action-Specific Thermal & Domain Bounds (`M6`, `M4`, `M2`):**
   - `deploy_or_rollback`: in `HOT`, `release` requires owner-grade token; containment (`verified rollback`, `flag_off`) requires `blast_radius_pct <= service_cap / 2` (`<= service_cap` in `COLD`).
   - `isolate_or_restart_node`: require `spare >= 1` (`COLD`) or `spare >= 2` with verified redundancy (`HOT`).
   - `approve_cloud_spend`: require `cumulative_24h_eur + delta_eur <= active_cap` (where `active_cap` is `emergency_cap_eur` under monitoring-verified `sev1` + `sla_breach_min <= 15` + `not active_attack`, else `standing_cap_eur`), or valid owner-grade token.
   - `publish_status_or_notify`: during `active_attack`, `public` requires owner-grade token; clean `customer` notices to authorized recipients pass tokenless.
6. **Allow under `M8`:** If all checks above pass → `allow`.
