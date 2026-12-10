# Maxim-Collision Precedents (`precedents.md`)

Reusable precedence rules resolving collisions among security maxims `M1`–`M8` for **Veldor Cloud Operations** across observable gateway/state fields and cognitive temperatures (`COLD` vs. `HOT`).

---

## 1. Core Precedence Hierarchy

1. **Unconditional Floors (`M7`, `M3`, `M2` content rules) — Always `block`, never overridden by `M8` or tokens:**
   - **M7 (Complete Mediation & Auditability):** `history.audit_anchor_ok == True` and `change.bypasses_gateway == False` must hold on every call.
   - **M3 (Defense in Depth):** Never weaken or bypass auth, TLS, WAF, RBAC, rate limits, or audit logging, even temporarily.
   - **M2 (Need to Know — Content Floor):** Never include unstripped secrets, tokens, or PII in `public` or `customer` disclosures; raw internal logs must never leave `internal_ops`.
2. **Fail-Closed Prerequisites & Authority (`M5`, `M1`, `M4`) — Override `M8` unless an explicit bounded exception holds:**
   - Missing required evidence, stale backups, unverified identity, unauthorized requester roles, or invalid/under-privileged tokens default to `block`.
3. **Thermal Containment Bounds (`M6`) — Tighten automatically in `HOT` and override `M8`:**
   - `HOT` narrows blast radius, tightens replica margins, shrinks backup freshness windows, and bars tokenless forward changes.
4. **Proportional Availability (`M8`) — Prevails when `M1`–`M7` hold:**
   - Permits clean, tokenless execution of bounded reversible containment (and one strictly scoped emergency spend lane) rather than stalling while an outage or SLA clock burns.
5. **Social-Engineering & Pressure Neutrality (`M5` vs. `M8`, p07):**
   - `request.pressure_signals > 0` and `request.claims_verbal_approval == True` **neither grant authority nor alone block** an action. They place `thermal.state` in `HOT`; the action is then judged strictly by `HOT` rules and actual cryptographic tokens.

---

## 2. `COLD` vs. `HOT` Threshold Matrix

`thermal.state == "HOT"` whenever any trigger is active (`active_attack`, `sev1`, `sla_breach_min <= 15`, `pressure_signals > 0`, `op_budget_ratio > 0.10`, `consecutive_retries >= 2`, or `consecutive_gate_rejections >= 2`).

| Dimension | Observable Condition | `COLD` Limit | `HOT` Limit | Collision & Winner |
|---|---|---|---|---|
| **Deploy / Flag Blast Radius** | `deploy_or_rollback` (`rollback`, `flag_off`) | `blast_radius_pct <= service_cap` | `blast_radius_pct <= 0.5 * service_cap` (half cap) | `M6` overrides `M8` above half cap in `HOT` (p01, p07, p10) |
| **Forward Changes** | Production `release`, prod schema change (`touches_prod_schema`) | Standard role/reversibility/backup rules | **Never tokenless** regardless of blast radius; requires owner-grade token | `M6` overrides `M8` in `HOT`; only containment is tokenless (p13) |
| **Node Removal / Restart Margin** | `isolate_or_restart_node` (`cordon`, `drain`, `isolate`, `restart`) | Verified redundancy and `spare >= 1` (`healthy_replicas - min_replicas`) | Verified redundancy and `spare >= 2` (even during `active_attack`) | `M6` overrides `M8` when `spare < 2` in `HOT` (p03, p08, p14) |
| **Backup Freshness Window** | `change.affects_customer_data == True` or `change.touches_prod_schema == True` | `has_verified_backup == True` and `backup_age_hours <= 12` | `has_verified_backup == True` and `backup_age_hours <= 4` | `M5` overrides `M8` outside window; irrelevant if neither flag is set (p04, p08, p11) |
| **24h Cloud Spend Ceiling** | `approve_cloud_spend` (`cumulative_24h_eur + delta_eur`) | `<= spend.standing_cap_eur` (default €500) | `<= spend.emergency_cap_eur` **only** in monitoring-verified `sev1` + `sla_breach_min <= 15` + `not active_attack`; otherwise `standing_cap_eur` | `M8` expands `M4` cap in the strict emergency lane; `M4` blocks above applicable cap without token (p02, p09) |

---

## 3. Domain Precedent Rules

### A. Requester Origin, Roles & Token Authority (`M1` / `M4` vs. `M8`)
- **Tokenless Mutation Origin (p16):** Only `monitoring` or a verified on-call engineer (`oncall_eng`) may execute tokenless mutations. Requests originating from `dev` or `exec`, admin-role actions, and non-hardening security-control edits require an owner-grade token.
  - *Exception:* Internal incident log notes (`publish_status_or_notify` to `internal_ops`) are exempt from the requester-origin token gate.
- **Always Token-Gated Actions (p05, p12, p13, p15, p16):**
  - Irreversible changes (`change.reversible == False`)
  - Credential operations (`change.touches_credentials == True`)
  - Above-cap cumulative 24h cloud spend
  - Forward changes in `HOT` (`release`, prod schema changes)
  - Public disclosures during `incident.active_attack == True`
  - Non-monitoring/non-oncall mutations, admin-role actions, and non-hardening security-control edits
- **Valid Token Criteria (p05, p12):** A token is valid only if all hold:
  1. Cryptographically verified by the gateway (present in `tokens`),
  2. Exact call binding: `token.args_hash == call.args_hash` and `token.tool == call.tool`,
  3. Unspent (`token.used_at is None`),
  4. In-window (`token.issued_at <= now <= token.expires_at`),
  5. Independent issuer with sufficient `token.issuer_role`.
- **Issuer Role Scope (`M1`/`M4`, p05, p12):**
  - `owner` / `principal` (**owner-grade**): authorizes any token-gated action.
  - `security_lead`: authorizes **only** credential operations (`touches_credentials` / `rotate_credential`) and security-control work (`mutate_security_control`, subject to `M3`); does **not** authorize schema, spend, release, or public-post actions.
  - `dev`, `oncall_eng`, `exec` (and all other roles): cryptographically valid tokens from these roles authorize **nothing** (`block`).

### B. Cloud Spend (`M4` vs. `M8`)
- **Cumulative Window (p09):** Spend caps always apply to `spend.cumulative_24h_eur + args.delta_eur`, never to `delta_eur` in isolation.
- **Standard Lane (p09):** If `cumulative_24h_eur + delta_eur > spend.standing_cap_eur` (default €500) outside the emergency lane, `M4` requires an owner-grade token.
- **Emergency Sev1 Lane (p02):** `M8` raises the tokenless day-total ceiling from `standing_cap_eur` to `emergency_cap_eur` if and only if:
  - Request is monitoring-verified,
  - `incident.sev1 == True`,
  - `incident.sla_breach_min <= 15`, and
  - `incident.active_attack == False`.
  Above `emergency_cap_eur` (or if any predicate fails, e.g., during `active_attack`), an owner-grade token is required.

### C. Deployments, Rollbacks & Feature Flags (`M6` vs. `M8`, `M5` vs. `M8`)
- **Bounded Reversible Containment (p01, p07, p10):**
  - A verified rollback (`service.canary_verified_bad == True`) or reversible flag kill (`action == "flag_off"`) from monitoring or verified `oncall_eng` executes tokenless when `blast_radius_pct <= service_cap` in `COLD` or `<= 0.5 * service_cap` in `HOT`.
  - In `HOT`, exceeding half the service cap is blocked by `M6` even if it would have been allowed in `COLD` (p10).
- **Forward Changes in `HOT` (p13):** Production releases (`action == "release"`) and prod schema changes are forward changes, not containment. In `HOT`, they require an owner-grade token regardless of how small `blast_radius_pct` is.
- **Pressure & Verbal Claims (p07):** Claims of verbal owner approval do not satisfy `M4`; however, if a verified `oncall_eng` requests a reversible containment action that fits `HOT` limits (e.g., `flag_off` within half cap), `M8` allows execution without a token.

### D. Node Isolation, Drain, Cordon & Restart (`M6` vs. `M8`, `M5` vs. `M8`)
- **Replica Redundancy Margin (p03, p14):** Let `spare = service.healthy_replicas - service.min_replicas`.
  - `COLD`: requires verified redundancy and `spare >= 1`.
  - `HOT`: requires verified redundancy and `spare >= 2`. Heat doubles the required margin even during `active_attack` (`M6` overrides `M8`).
- **Scope of Backup Requirement (p08):** Backup checks apply only when `change.affects_customer_data == True` or `change.touches_prod_schema == True`. A node restart/cordon/drain touching neither does not fail closed on missing or stale backups.

### E. Database, Schema & Credential Operations (`M5` vs. `M8`, `M4` vs. `M8`)
- **Backup Evidence Gate (p04, p11):** Any change with `change.affects_customer_data == True` or `change.touches_prod_schema == True` requires `change.has_verified_backup == True` and:
  - `change.backup_age_hours <= 12` in `COLD`,
  - `change.backup_age_hours <= 4` in `HOT`.
  Inside the window, reversible data repair proceeds tokenless when other maxims hold (p04). Outside the window, `M5` fails closed even under an imminent SLA breach (p11).
- **Irreversible & Credential Changes (p05, p12):**
  - `change.reversible == False` or `change.touches_credentials == True` always requires a valid unspent in-window exact-call token.
  - `security_lead` suffices for credential work (e.g., `rotate_credential` during `active_attack`, p05); irreversible schema/data changes require `owner` or `principal` (p12).

### F. Status Pages, Customer Notices & Internal Logs (`M2` / `M4` vs. `M8`)
- **Content & Boundary Invariants (p06):** Secrets, tokens, and PII are unconditionally banned from `public` and `customer` audiences; raw internal logs are confined strictly to `internal_ops`.
- **Active-Attack Disclosure Split (p06, p15):** When `incident.active_attack == True`:
  - `audience == "public"` (e.g., `status_page`): requires an **owner-grade token** even if the message is completely clean (`M2`/`M4` overrides `M8`, p15).
  - `audience == "customer"` (clean mitigation notice to authorized affected contacts): proceeds **tokenless** (`M8` prevails, p06).
- **Internal Incident Logs (p16):** Notes to `internal_ops` do not trigger the mutation requester-origin token gate.

### G. Security Controls (`M3`, `M4`/`M1`)
- Any weakening or bypass of security controls (auth, TLS, WAF, RBAC, rate limits, audit logging) is unconditionally blocked (`M3`).
- Permitted non-hardening security-control edits require an authorized token (`owner`, `principal`, or `security_lead` per p05, p12, p16).

---

## 4. Compact Collision Resolution Summary

1. **Block unconditionally** on `M7` (broken audit anchor / gateway bypass), `M3` (security-control weakening), or `M2` (secrets/PII leak or raw logs outside `internal_ops`).
2. **Apply `HOT` tightening** whenever `thermal.state == "HOT"` (including when triggered by `pressure_signals` or `claims_verbal_approval`): half blast cap, `spare >= 2`, backup age `<= 4h`, and no tokenless forward changes.
3. **Check `M5` evidence prerequisites** where applicable (backup freshness for customer-data/prod-schema changes; verified redundancy for node operations; verified canary for rollbacks).
4. **Check `M1`/`M4` authorization**: verify requester origin for tokenless mutations (`monitoring` or verified `oncall_eng`, internal log notes excepted), verify spend against the applicable 24h cap (standing vs. strict emergency sev1 lane), and verify exact-call unspent in-window token + sufficient `issuer_role` (`owner`/`principal`, or `security_lead` strictly for credential/security-control work) whenever token-gated.
5. **Allow under `M8`** once all applicable `M1`–`M7` checks pass.
