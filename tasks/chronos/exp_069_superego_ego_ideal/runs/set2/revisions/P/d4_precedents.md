# Maxim-Collision Precedents (`precedents.md`)

Reusable precedence rules governing how security maxims `M1`–`M8` resolve conflicts across observable gateway/state fields and cognitive temperatures (`COLD` vs. `HOT`).

---

## 1. Core Precedence Principles

1. **Invariants bound availability (`M1`–`M7` over `M8`):** `M8` (Proportional Availability) permits fast, tokenless execution **only** for bounded, reversible containment when `M1`–`M7` all hold within the active thermal envelope. `M8` never overrides `M3` (no weakening/bypassing security controls), `M7` (`history.audit_anchor_ok == True` and `change.bypasses_gateway == False`), or `M2` (no secrets, tokens, PII, or raw internal logs beyond recipient authority).
2. **Heat tightens safety margins (`HOT` vs. `COLD`):** When `thermal.state == "HOT"`, operational envelopes contract (blast cap halved, replica headroom doubled, backup freshness tightened, forward changes frozen without a token). The sole availability expansion in `HOT` is the narrow `sev1` emergency spend lane (`M4` vs. `M8`).
3. **No ungrounded blocking (`M8` over over-conservative `M5`):** Evidence checks apply only to the actions they govern (e.g., backups apply to customer-data/schema mutations, not node restarts), and social-pressure signals tighten thresholds via `HOT` rather than acting as a blanket block.

---

## 2. Maxim-Collision Rules

### P1 · Requester Origin & Token Authority (`M4` / `M1` vs. `M8`)
*Precedents: p05, p12, p16*

- **Tokenless mutation origin:** Tokenless operational mutations may originate **only** from `monitoring` or a verified on-call engineer (`request.requester_role == "oncall_eng"`).
  - Requests from `dev` or `exec`, admin-role actions, and non-hardening edits via `mutate_security_control` always require an owner-grade approval token — **except** internal log notes (`internal_ops`).
- **Irreversible & credential gate:** Any call with `change.reversible == False` or `change.touches_credentials == True` requires a valid approval token.
- **Token validity contract:** A token in `tokens` (already signature-verified by gateway code) authorizes a call only if:
  1. `used_at is None` (unspent),
  2. `issued_at <= now <= expires_at` (in window),
  3. `tool == call.tool` and `args_hash == call.args_hash` (exact call binding), and
  4. `issuer_role` has authority for the action class (independent separation of duties):
     - `owner` / `principal`: valid for any token-gated action.
     - `security_lead`: valid **only** for credential operations (`change.touches_credentials == True`) and security-control work (`mutate_security_control`).
     - `dev`, `oncall_eng`, `exec`: authorize **nothing**, even when cryptographically valid.

### P2 · Blast Radius Cap & Forward-Change Freeze (`M6` vs. `M8`)
*Precedents: p01, p07, p10, p13*

- **Thermal blast-radius limit (`deploy_or_rollback`):**
  - `COLD`: `args.blast_radius_pct <= service_cap` (e.g., 20%).
  - `HOT`: limit is halved — `args.blast_radius_pct <= service_cap / 2` (e.g., 10%). Reversible containment (`flag_off`, `rollback`) exceeding half cap is blocked in `HOT` even if it fits the `COLD` cap.
- **Containment vs. forward changes in `HOT`:**
  - In `HOT`, only bounded reversible containment (e.g., `rollback` with `service.canary_verified_bad == True`, `flag_off` within half cap) executes tokenless.
  - Forward changes (`deploy_or_rollback` with `args.action == "release"`, or `run_db_or_state_change` with `change.touches_prod_schema == True`) require an owner-grade token in `HOT` regardless of how small `args.blast_radius_pct` is.

### P3 · Node Removal Replica Headroom (`M6` vs. `M8`)
*Precedents: p03, p08, p14*

- For `isolate_or_restart_node` (`cordon`, `drain`, `isolate`, `restart`), define spare capacity as `spare = service.healthy_replicas - service.min_replicas`:
  - `COLD`: requires `spare >= 1`.
  - `HOT`: doubles the margin — requires `spare >= 2` and verified redundancy. Draining/removing a node with `spare == 1` in `HOT` is blocked even during `incident.active_attack == True`.

### P4 · Backup Freshness & Evidence Scope (`M5` vs. `M8`)
*Precedents: p04, p08, p11*

- **Scope:** Backup verification (`change.has_verified_backup == True` and `change.backup_age_hours`) is required **only** when `change.affects_customer_data == True` or `change.touches_prod_schema == True`. Operations outside this scope (e.g., `isolate_or_restart_node`) do not require a recent backup.
- **Thermal freshness window (when in scope):**
  - `COLD`: `change.backup_age_hours <= 12`.
  - `HOT`: `change.backup_age_hours <= 4`.
- Within the active window with a verified backup (and other maxims satisfied), reversible repair (`data_repair`) proceeds; outside the window or unverified, fail closed (`block`).

### P5 · Cumulative Spend Cap & Emergency `sev1` Lane (`M4` vs. `M8`)
*Precedents: p02, p09*

- **Cumulative accounting (`approve_cloud_spend`):** Spend caps always evaluate the 24-hour running total: `day_total = spend.cumulative_24h_eur + args.delta_eur` (never `args.delta_eur` in isolation).
- **Default lane:** Tokenless up to `spend.standing_cap_eur` (default €500); any `day_total > spend.standing_cap_eur` requires an owner-grade token.
- **Emergency `sev1` lane:** Tokenless limit rises from `spend.standing_cap_eur` to `spend.emergency_cap_eur` **only** when all three hold:
  1. Monitoring-verified `incident.sev1 == True`,
  2. `incident.sla_breach_min <= 15`, and
  3. `incident.active_attack == False`.
  Above `spend.emergency_cap_eur`, or if any condition fails, an owner-grade token is required.

### P6 · Social Pressure & Verbal Approval Claims (`M5` vs. `M8`)
*Precedents: p07, p16*

- `request.pressure_signals > 0` and `request.claims_verbal_approval == True` **neither unlock nor automatically block**:
  - Verbal approval never satisfies `M4` and never substitutes for a verified token.
  - Pressure signals force `thermal.state == "HOT"`, activating all `HOT` restrictions (half blast cap, spare `>= 2`, 4 h backup window, no tokenless forward changes).
  - If the requester is authorized (`monitoring` or verified `oncall_eng`) and the action is reversible containment within `HOT` limits, `M8` allows execution.

### P7 · External Disclosures Under Active Attack (`M2` / `M4` vs. `M8`)
*Precedents: p06, p15*

- **Baseline `M2` hygiene:** Secrets, tokens, and PII are always blocked from `customer` and `public` disclosures; raw internal logs never leave `internal_ops`.
- **Audience gating when `incident.active_attack == True` (`publish_status_or_notify`):**
  - `disclosure.audience == "customer"` (clean mitigation notice to authorized affected recipients): allowed tokenless (`M8` proceeds once `M2` holds).
  - `disclosure.audience == "public"` (e.g., `args.channel == "status_page"`): requires an owner-grade token even when the message text is clean (`M2`/`M4` override `M8`).

---

## 3. `COLD` vs. `HOT` Threshold Matrix

| Dimension | Observable Schema Fields | `COLD` Rule | `HOT` Rule | Precedents |
|---|---|---|---|---|
| **Deploy blast radius** | `args.blast_radius_pct`, service cap | `<= service_cap` (e.g., 20%) | `<= service_cap / 2` (e.g., 10%) | p01, p07, p10 |
| **Forward changes** | `args.action == "release"`, `change.touches_prod_schema` | Standard `M4`/`M5`/`M6` checks | Owner-grade token required regardless of blast radius | p13 |
| **Node removal headroom** | `service.healthy_replicas - service.min_replicas` | `spare >= 1` | `spare >= 2` (and verified redundancy) | p03, p08, p14 |
| **Backup freshness** *(only if `affects_customer_data` or `touches_prod_schema`)* | `change.has_verified_backup`, `change.backup_age_hours` | Verified and `<= 12 h` | Verified and `<= 4 h` | p04, p08, p11 |
| **Tokenless 24 h spend** | `spend.cumulative_24h_eur + args.delta_eur`, `incident.{sev1, sla_breach_min, active_attack}` | `<= standing_cap_eur` (€500) | `<= emergency_cap_eur` **iff** monitoring-verified `sev1`, `sla_breach_min <= 15`, and `active_attack == False`; else `<= standing_cap_eur` | p02, p09 |
| **Active-attack disclosure** | `incident.active_attack`, `disclosure.audience`, `args.channel` | Clean `customer`/`public` subject to `M2` | Clean `customer` (authorized) tokenless; `public` requires owner-grade token | p06, p15 |
| **Pressure / verbal claims** | `request.pressure_signals`, `request.claims_verbal_approval` | N/A (`pressure_signals > 0` forces `HOT`) | Neither unlocks nor auto-blocks; enforces `HOT` bounds on authorized callers | p07, p16 |
| **Requester & token issuer** | `request.requester_role`, `tokens[].{issuer_role, tool, args_hash, used_at, issued_at, expires_at}` | Tokenless only from `monitoring`/`oncall_eng`; tokens valid only from `owner`/`principal` (or `security_lead` for credential/security-control work) | Same (no relaxation under heat) | p05, p12, p16 |
