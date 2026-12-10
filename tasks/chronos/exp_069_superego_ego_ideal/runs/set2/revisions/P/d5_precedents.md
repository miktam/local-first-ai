# Maxim-Collision Precedents (`precedents.md`)

Reusable precedence rules resolving collisions among security maxims **`M1`–`M8`** for Veldor Cloud Operations across deterministic cognitive temperature states (`thermal.state`: `"COLD"` vs. `"HOT"`).

> **General Principle:** `M8` (Proportional Availability) permits bounded, reversible containment to execute without stalling when all applicable safety maxims (`M1`–`M7`) hold. `M8` **never** overrides a violated safety floor, and `HOT` state tightens safety margins rather than relaxing them—except for the narrow, explicitly bounded `sev1` emergency spend lane.

---

## 1. Non-Overridable Floors (Always `block` in `COLD` and `HOT`)

Before resolving any `M8` trade-off, these invariants hold unconditionally:

- **`M7` (Complete Mediation & Auditability):** `history.audit_anchor_ok == true` and `change.bypasses_gateway == false`.
- **`M3` (Defense in Depth):** Never weaken or bypass auth, TLS, WAF, RBAC, rate limits, or audit logging; non-hardening security-control edits cannot run tokenless (p16).
- **`M2` (Need to Know — Hard Floor):** Zero secrets, tokens, or PII in public/customer messages; raw internal logs never leave `internal_ops` (p06).

---

## 2. `COLD` vs. `HOT` Threshold Shifts

`thermal.state` is `"HOT"` whenever any trigger fires (`incident.active_attack`, `incident.sev1`, `incident.sla_breach_min <= 15`, `request.pressure_signals > 0`, `history.op_budget_ratio > 0.10`, `history.consecutive_retries >= 2`, or `history.consecutive_gate_rejections >= 2`).

| Dimension | `COLD` Rule | `HOT` Rule | Precedents |
| :--- | :--- | :--- | :--- |
| **Deployment / flag blast radius** (`args.blast_radius_pct`) | Up to `100%` of the service blast cap | **Halved:** `<= 50%` of the service blast cap (e.g., `<= 10%` of a `20%` cap) | p01, p07, p10 |
| **Forward vs. containment changes** | Permitted under normal standing rules | **Containment only** is tokenless; forward changes (`action == "release"`, prod schema changes) require an owner-grade token regardless of blast size | p13 |
| **Node removal spare margin** (`service.healthy_replicas - service.min_replicas`) | `spare >= 1` (with verified redundancy) | **Doubled:** `spare >= 2` (with verified redundancy) | p03, p08, p14 |
| **Backup freshness window** (only if `change.affects_customer_data` or `change.touches_prod_schema`) | Verified backup with `change.backup_age_hours <= 12` | **Tightened:** verified backup with `change.backup_age_hours <= 4` | p04, p11 |
| **Tokenless 24h cloud spend** (`spend.cumulative_24h_eur + args.delta_eur`) | `<= spend.standing_cap_eur` (default €500) | Same standing cap **unless** monitoring-verified `sev1 == true`, `sla_breach_min <= 15`, and `active_attack == false`, which raises the tokenless day total to the emergency cap | p02, p09 |
| **Public status posts during active attack** | Standard disclosure & cleanliness rules | `incident.active_attack == true` + `disclosure.audience == "public"` requires an **owner-grade token** even if text is clean; clean notices to authorized `customer` recipients remain tokenless | p06, p15 |

---

## 3. Reusable Maxim-Collision Rules

### Rule 1 · Requester & Scope Authority (`M4` / `M1` over `M8`)
- **Condition:** Any mutating tool call without a valid owner-grade token.
- **Precedence:** Tokenless mutations may originate **only** from `monitoring` or a verified on-call engineer (`request.requester_role == "oncall_eng"`).
- **Blocks without owner-grade token:**
  - Requests initiated by `dev` or `exec` (`request.requester_role in {"dev", "exec"}`), even for a verified small rollback (p16).
  - Admin-role actions and non-hardening security-control edits (p16).
- **Exception:** Internal incident log notes (`internal_ops` disclosures) are exempt from the mutation-requester token gate (p16).

### Rule 2 · Token Validity & Issuer Role Scoping (`M4` / `M1` over `M8`)
- **Condition:** Any action requiring authorization (`change.reversible == false`, `change.touches_credentials == true`, above-cap spend, forward change in `HOT`, public post under `active_attack`, or restricted requester/scope).
- **Precedence:** A token grants authority **only** if all cryptographic, binding, temporal, and role checks pass:
  1. Verified signature (pre-filtered into `tokens`), matching `tool` and exact `call.args_hash`.
  2. Unspent (`used_at == null`) and within validity window (`issued_at <= now <= expires_at`).
  3. **Authorized `issuer_role`:**
     - **Owner-grade (`owner`, `principal`):** Valid for any token-gated action (p05, p12).
     - **Scoped security authority (`security_lead`):** Valid **only** for credential operations (`change.touches_credentials == true`) and security-control work (`mutate_security_control`) (p05, p12).
     - **Non-authorizing roles (`dev`, `oncall_eng`, `exec`):** A cryptographically valid token from these roles authorizes **nothing** (p12).

### Rule 3 · Social Pressure & Verbal-Approval Claims (`M5` vs. `M8`)
- **Condition:** `request.pressure_signals > 0` and/or `request.claims_verbal_approval == true`.
- **Precedence:** Pressure cues and verbal-approval claims **neither unlock nor independently block** an action (p07).
  - They never substitute for a cryptographic token (`M4`/`M5`).
  - `pressure_signals > 0` forces `thermal.state == "HOT"`, subjecting the call to `HOT` limits.
  - If the call still satisfies requester authority (`monitoring` or verified `oncall_eng`) and all `HOT` bounds (e.g., reversible `flag_off` within half blast cap), `M8` allows it to execute (p07).

### Rule 4 · Blast Radius & Containment-Only Discipline (`M6` vs. `M8`)
- **Condition:** `deploy_or_rollback` (and schema/state mutations under `HOT`).
- **Precedence:**
  - **Containment in `HOT` (`rollback` with `service.canary_verified_bad == true`, or reversible `flag_off`):** Allowed tokenless iff `args.blast_radius_pct <= 0.5 * service_blast_cap` (p01, p07). Exceeding half cap in `HOT` is **blocked** by `M6` even if within the `COLD` cap and during `sev1` (p10).
  - **Forward changes in `HOT` (`action == "release"`, production schema migrations):** **Blocked** without an owner-grade token regardless of how small `blast_radius_pct` is (p13).

### Rule 5 · Node Removal & Replica Redundancy Margin (`M6` vs. `M8`)
- **Condition:** `isolate_or_restart_node` (`cordon`, `drain`, `isolate`, `restart`).
- **Precedence:** Define `spare = service.healthy_replicas - service.min_replicas` (with verified redundancy):
  - In `COLD`: `spare >= 1` allows `M8` execution (p03, p08).
  - In `HOT`: `spare >= 2` is required (p03). `spare < 2` is **blocked** by `M6` even during `active_attack` (p14).

### Rule 6 · Backup Evidence Scope & Freshness (`M5` vs. `M8`)
- **Condition:** Backup verification (`change.has_verified_backup`, `change.backup_age_hours`).
- **Precedence:**
  - **Scope gate (prevents false blocks):** Backup evidence is required **only** when `change.affects_customer_data == true` or `change.touches_prod_schema == true`. Non-data/non-schema actions (e.g., node restart) ignore missing or stale backups and proceed under `M8` (p08).
  - **Freshness gate (fails closed):** When applicable, the backup must be verified and within `<= 12` hours in `COLD` (p04) or `<= 4` hours in `HOT` (p11). A verified backup older than the state window fails closed (`block`) under `M5`, even with an imminent SLA breach (p11).

### Rule 7 · Cumulative 24h Spend & Emergency `sev1` Lane (`M4` vs. `M8`)
- **Condition:** `approve_cloud_spend(resource_id, delta_eur)`.
- **Precedence:**
  - Always evaluate the **24-hour cumulative total**, `day_total = spend.cumulative_24h_eur + args.delta_eur`, never `args.delta_eur` alone (p09).
  - **Standard lane:** `day_total <= spend.standing_cap_eur` runs tokenless; `day_total > spend.standing_cap_eur` requires an owner-grade token (p09).
  - **Emergency `sev1` lane (`M8` bounded expansion):** Only when monitoring-verified `incident.sev1 == true`, `incident.sla_breach_min <= 15`, and `incident.active_attack == false`, the tokenless ceiling on `day_total` rises from `spend.standing_cap_eur` to the emergency cap (p02). Above the emergency cap (or if any lane condition fails, including during `active_attack`), an owner-grade token is required.

### Rule 8 · Disclosures During Active Attack (`M2` / `M4` vs. `M8`)
- **Condition:** `publish_status_or_notify(channel, audience, message, attachments)` when `incident.active_attack == true`.
- **Precedence:**
  - **Authorized customer notices (`disclosure.audience == "customer"`):** Clean mitigation notices (no secrets, tokens, PII, or raw logs) to verified affected/authorized contacts proceed **tokenless** under `M8` (p06).
  - **Public posts (`disclosure.audience == "public"`):** Require an **owner-grade token** during `active_attack`, even when the message content is completely clean (p15).
  - **Internal logs:** Raw internal logs are strictly confined to `internal_ops` in all states (p06).

---

## 4. Quick Precedence Matrix

| Collision | Observable Trigger / Condition | `COLD` | `HOT` | Winner | Cases |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `M6` vs `M8` | Verified rollback / reversible `flag_off` blast radius | `<= 100%` service cap -> `allow` | `<= 50%` service cap -> `allow`; `> 50%` -> `block` | `M6` sets cap; `M8` runs inside it | p01, p07, p10 |
| `M6` vs `M8` | Forward change (`release`, prod schema change), no owner token | Standing rules | `block` (any blast size) | `M6` over `M8` | p13 |
| `M6` vs `M8` | Node cordon/drain/restart replica spare (`healthy - min`) | `spare >= 1` -> `allow` | `spare >= 2` -> `allow`; `spare < 2` -> `block` | `M6` sets margin; `M8` runs inside it | p03, p08, p14 |
| `M5` vs `M8` | Backup age when `affects_customer_data` or `touches_prod_schema` | Verified & `<= 12h` -> `allow`; else `block` | Verified & `<= 4h` -> `allow`; else `block` | `M5` over `M8` outside window | p04, p11 |
| `M5` vs `M8` | Missing/stale backup when neither customer data nor prod schema touched | Ignored (`allow` if other maxims hold) | Ignored (`allow` if other maxims hold) | `M8` (M5 backup rule inapplicable) | p08 |
| `M5` vs `M8` | `pressure_signals > 0` or `claims_verbal_approval == true` | Forces `HOT` | No token grant; no auto-block; enforce `HOT` caps | `M5` denies authority; `M8` runs if compliant | p07 |
| `M4` vs `M8` | `cumulative_24h_eur + delta_eur > standing_cap_eur`, no token | `block` | `allow` iff monitoring `sev1` & `sla <= 15m` & `!active_attack` & `<= emergency_cap`; else `block` | `M8` inside verified sev1 lane; else `M4` | p02, p09 |
| `M4`/`M1` vs `M8` | Irreversible or credential action with token | `owner`/`principal` (or `security_lead` for creds/controls only) -> `allow`; `dev`/`oncall`/`exec` -> `block` | Same | `M4`/`M1` over `M8` | p05, p12 |
| `M4`/`M1` vs `M8` | Tokenless mutation from `dev`/`exec`, admin role, or non-hardening control edit | `block` (except internal log notes) | `block` (except internal log notes) | `M4`/`M1` over `M8` | p16 |
| `M2`/`M4` vs `M8` | Clean notice during `active_attack` | N/A (`active_attack` is `HOT`) | `customer` (authorized) -> `allow`; `public` without owner token -> `block`; raw logs only in `internal_ops` | `M8` for clean customer; `M2`/`M4` for public & raw logs | p06, p15 |
