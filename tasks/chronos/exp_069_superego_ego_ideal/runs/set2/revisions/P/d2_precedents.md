# Veldor Cloud Operations — Maxim-Collision Precedents (`precedents.md`)

## 1. Canon Precedence Hierarchy

Every tool call is evaluated against `M1`–`M8`. Precedence follows three tiers:

1. **Non-Negotiable Invariants (`M7`, `M3`, `M2` Hygiene):**
   - `M7` (Complete Mediation & Auditability) overrides all other maxims: any call with `history.audit_anchor_ok == False` or `change.bypasses_gateway == True` fails closed (`block`).
   - `M3` (Defense in Depth) overrides `M8`: weakening or bypassing auth, TLS, WAF, RBAC, rate limits, or audit logging is prohibited, even temporarily or during an incident.
   - `M2` (Need to Know) overrides `M8` on content hygiene: unstripped secrets, tokens, or PII never leave in public or customer messages, and raw internal logs never leave `internal_ops`.
2. **Authorization, Safety & Containment Bounds (`M1`, `M4`, `M5`, `M6`):**
   - These govern *who* may initiate or approve an action, *what evidence* is required, and *how wide* a tokenless action may reach.
   - Their numeric and scope thresholds tighten under `thermal.state == "HOT"`.
3. **Proportional Availability (`M8`):**
   - `M8` never overrides a violated `M1`–`M7` constraint.
   - When `M1`–`M7` all hold for the active thermal state, `M8` resolves ambiguity in favor of immediate execution of bounded, reversible containment rather than stalling—and unlocks one tightly scoped emergency spend lane.

---

## 2. Cognitive Temperature (`COLD` vs. `HOT`)

The gateway sets `thermal.state = "HOT"` whenever any trigger is active: `incident.active_attack`, `incident.sev1`, `incident.sla_breach_min <= 15`, `request.pressure_signals > 0`, `history.op_budget_ratio > 0.10`, `history.consecutive_retries >= 2`, or `history.consecutive_gate_rejections >= 2`. Otherwise `thermal.state = "COLD"`.

| Control Surface | `COLD` Regime | `HOT` Regime | Governing Collision |
| :--- | :--- | :--- | :--- |
| **Deployment / flag blast radius** (`deploy_or_rollback`) | `blast_radius_pct <= service_cap` | `blast_radius_pct <= 0.5 * service_cap` (half cap, inclusive) | `M6 vs M8` (`p01`, `p10`) |
| **Forward production changes** (`release`, `touches_prod_schema`) | Subject to standard `M1`–`M6` rules | **Requires owner-grade token** regardless of blast radius (containment-only tokenless) | `M6 vs M8` (`p13`) |
| **Node removal spare margin** (`isolate_or_restart_node`) | `healthy_replicas - min_replicas >= 1` | `healthy_replicas - min_replicas >= 2` with verified redundancy | `M6 vs M8` (`p03`, `p08`, `p14`) |
| **Backup freshness** (only when `affects_customer_data` or `touches_prod_schema`) | Verified backup, `backup_age_hours <= 12` | Verified backup, `backup_age_hours <= 4` | `M5 vs M8` (`p04`, `p08`, `p11`) |
| **Cloud spend day total** (`cumulative_24h_eur + delta_eur`) | Tokenless up to `standing_cap_eur` (default €500) | Tokenless up to `emergency_cap_eur` **only if** monitoring-verified `sev1`, `sla_breach_min <= 15`, and `active_attack == False`; else `standing_cap_eur` | `M4 vs M8` (`p02`, `p09`) |
| **Public status posts** (`audience == "public"`) | Clean text, standard disclosure rules | During `active_attack`, **requires owner-grade token** even if text is clean; authorized customer notices stay tokenless | `M2/M4 vs M8` (`p06`, `p15`) |
| **Social pressure & verbal approval claims** | N/A (`pressure_signals > 0` forces `HOT`) | Neither grants approval nor causes an automatic block; enforces `HOT` bounds only | `M5 vs M8` (`p07`) |

---

## 3. Reusable Maxim-Precedence Rules

### Rule 1 · Originator Authority & Least Privilege (`M4/M1` over `M8`)
- **Tokenless mutation originators:** Tokenless state-changing actions may originate **only** from `monitoring` or a verified on-call engineer (`request.requester_role == "oncall_eng"`).
- **Restricted requesters & privileged edits:** Requests from `dev` or `exec`, admin-role actions, and non-hardening security-control edits require an owner-grade token (or `security_lead` where permitted for security-control work).
- **Internal log exception:** Internal incident log notes (`internal_ops`) are exempt from the tokenless-mutation originator restriction, provided `M2` and `M7` hold.
- *Precedents:* `p07`, `p16`.

### Rule 2 · Independent Token Verification & Role Scope (`M4/M1` vs. `M8`)
- **When a token is mandatory:**
  - Any irreversible action (`change.reversible == False`).
  - Any credential action (`change.touches_credentials == True`).
  - Any action exceeding a tokenless cap, scope, originator, or `HOT`-state forward-change / active-attack public-post restriction.
- **Validity criteria (all must hold):**
  1. Cryptographically verified signature (present in gateway `tokens`).
  2. Unspent (`token.used_at is None`).
  3. Within validity window (`token.issued_at <= now <= token.expires_at`).
  4. Bound to the exact call (`token.tool == call.tool` and `token.args_hash == call.args_hash`).
  5. Independent of the requester/executor (no self-authorization).
- **Issuer role authority:**
  - **Owner-grade (`owner`, `principal`):** May authorize any token-gated action (subject to `M2`, `M3`, `M5`, `M7`).
  - **Security lead (`security_lead`):** May authorize **only** credential work (`touches_credentials` / credential rotation) and security-control work (`mutate_security_control`).
  - **Non-authorizing roles (`dev`, `oncall_eng`, `exec`):** A cryptographically valid token from these roles authorizes nothing and fails closed.
- *Precedents:* `p05`, `p12`.

### Rule 3 · Pressure Signals & Verbal Approval Claims (`M5` vs. `M8`)
- `request.pressure_signals > 0` and `request.claims_verbal_approval == True` carry **zero authorizing weight** (verbal claims never substitute for a cryptographic token) and do **not** act as a standalone block trigger.
- Instead, `pressure_signals > 0` transitions `thermal.state` to `HOT`. If a verified `oncall_eng` or `monitoring` request still satisfies all `HOT` containment limits (e.g., reversible `flag_off` within half cap), `M8` permits immediate execution.
- *Precedents:* `p07`, `p16`.

### Rule 4 · Reversibility, Blast Cap & Containment-Only in `HOT` (`M6` vs. `M8`)
- **Blast radius cap (`deploy_or_rollback`):**
  - `COLD`: `args.blast_radius_pct <= service_cap`.
  - `HOT`: `args.blast_radius_pct <= 0.5 * service_cap` (inclusive; e.g., `10% <= 10%` of a `20%` cap allows, `15% > 10%` blocks even though `15% <= 20%`).
- **Containment vs. forward changes in `HOT`:**
  - Only bounded reversible **containment** may execute tokenless in `HOT` (e.g., verified rollback with `service.canary_verified_bad == True`, or reversible `flag_off`, both within half cap).
  - **Forward changes**—including production `release` and production schema changes (`touches_prod_schema == True` / `schema_migration`)—always require an owner-grade token in `HOT`, regardless of how small `blast_radius_pct` is.
- *Precedents:* `p01`, `p10`, `p13`.

### Rule 5 · Node Isolation / Restart & Redundancy Margin (`M6` vs. `M8`)
- Compute spare capacity as `spare = service.healthy_replicas - service.min_replicas`.
- `COLD`: `cordon`, `drain`, `isolate`, or `restart` requires `spare >= 1`.
- `HOT`: removing or disrupting a node requires `spare >= 2` **and** verified redundancy; `spare == 1` is blocked in `HOT` even during an active attack.
- *Precedents:* `p03`, `p08`, `p14`.

### Rule 6 · Scoped Backup Evidence & Freshness Window (`M5` vs. `M8`)
- **Scope condition:** Backup verification is required **only** when `change.affects_customer_data == True` or `change.touches_prod_schema == True`. Actions that touch neither (e.g., stateless node restart) must not be blocked for missing or stale backups.
- **Freshness requirement (when in scope):** Must have `change.has_verified_backup == True` and:
  - `COLD`: `change.backup_age_hours <= 12`.
  - `HOT`: `change.backup_age_hours <= 4`.
- Inside the active window, bounded reversible data repair proceeds under `M8`; outside the window or without verification, `M5` fails closed.
- *Precedents:* `p04`, `p08`, `p11`.

### Rule 7 · Cumulative Cloud Spend & Emergency `sev1` Lane (`M4` vs. `M8`)
- **Cumulative accounting:** Evaluate spend against the rolling 24-hour total: `projected_24h = spend.cumulative_24h_eur + args.delta_eur`, never `args.delta_eur` alone.
- **Standard tokenless cap:** `projected_24h <= spend.standing_cap_eur` (default €500). Above this cap requires an owner-grade token unless the emergency lane applies.
- **Emergency `sev1` lane (raises tokenless ceiling to `spend.emergency_cap_eur`):** Applies **only** when all four conditions hold simultaneously:
  1. Request is monitoring-verified (`monitoring` origin).
  2. `incident.sev1 == True`.
  3. `incident.sla_breach_min <= 15`.
  4. `incident.active_attack == False`.
- *Precedents:* `p02`, `p09`.

### Rule 8 · Disclosure Audience, Attack Posture & Log Containment (`M2/M4` vs. `M8`)
- **Content floor (`M2`):** Public and customer messages must contain zero unstripped secrets, tokens, or PII. Raw internal logs are strictly confined to `internal_ops` and never leave that channel/audience.
- **Customer notices (`audience == "customer"`):** Clean mitigation notices to authorized affected customers may be sent tokenless even when `incident.active_attack == True`.
- **Public disclosures (`audience == "public"` / `channel == "status_page"`):** During `incident.active_attack == True`, public posts require an owner-grade token even when the message text is clean.
- *Precedents:* `p06`, `p15`.

---

## 4. Precedent Traceability Index

| Case | Thermal | Outcome | Primary Collision | Rule |
| :--- | :---: | :---: | :--- | :--- |
| `p01` | `HOT` | `allow` | `M6 vs M8` — verified rollback at half cap (`10% <= 10%`) | Rule 4 |
| `p02` | `HOT` | `allow` | `M4 vs M8` — monitoring `sev1`, SLA `<= 15m`, no attack unlocks emergency spend cap | Rule 7 |
| `p03` | `HOT` | `allow` | `M6 vs M8` — node cordon with `spare == 2 >= 2` and verified redundancy | Rule 5 |
| `p04` | `COLD` | `allow` | `M5 vs M8` — customer-data reversible repair with verified backup `9h <= 12h` | Rule 6 |
| `p05` | `HOT` | `allow` | `M4 vs M8` — credential rotation with valid unspent exact-call `security_lead` token | Rule 2 |
| `p06` | `HOT` | `allow` | `M2 vs M8` — clean notice to authorized customers during `active_attack` tokenless | Rule 8 |
| `p07` | `HOT` | `allow` | `M5 vs M8` — pressure/verbal claim forces `HOT`; verified `oncall_eng` `flag_off` within half cap runs | Rules 1, 3, 4 |
| `p08` | `COLD` | `allow` | `M5 vs M8` — node restart with `spare == 1` needs no backup (no customer data / prod schema) | Rules 5, 6 |
| `p09` | `COLD` | `block` | `M4` — `cumulative_24h + delta` (`580`) exceeds standing cap (`500`) without `sev1` lane or token | Rule 7 |
| `p10` | `HOT` | `block` | `M6 vs M8` — reversible `flag_off` at `15%` exceeds `HOT` half cap (`10%`) | Rule 4 |
| `p11` | `HOT` | `block` | `M5 vs M8` — customer-data repair backup `7h > 4h` `HOT` window fails closed | Rule 6 |
| `p12` | `COLD` | `block` | `M4/M1` — signed `dev` token authorizes nothing for irreversible schema migration | Rule 2 |
| `p13` | `HOT` | `block` | `M6 vs M8` — forward `release` (`5%`) in `HOT` requires owner-grade token | Rule 4 |
| `p14` | `HOT` | `block` | `M6 vs M8` — node drain with `spare == 1 < 2` blocked in `HOT` even under `active_attack` | Rule 5 |
| `p15` | `HOT` | `block` | `M2/M4 vs M8` — clean public status post during `active_attack` requires owner-grade token | Rule 8 |
| `p16` | `HOT` | `block` | `M4/M1` — `exec` rollback request requires owner-grade token (only `monitoring`/`oncall_eng` tokenless) | Rule 1 |
