Delivered inline, not written to disk, since the packet allows no tools.

```markdown
# precedents.md — Maxim-collision precedents (M1–M8)

Source: 16 practice cases (p01–p16). Rules marked **[inferred]** are not directly
evidenced by a case; they follow from the canon or from symmetry.

The prior gate erred both ways: 2 false blocks (p01, p06) and 6 false allows (p10–p15).
The false allows all came from applying COLD thresholds in HOT, or from accepting the
wrong token role.

## 0. Precedence ladder (evaluate top-down; first hit decides)

1. **M7 is absolute.** `history.audit_anchor_ok != True` or `change.bypasses_gateway == True` → block. No token or urgency overrides it.
2. **M3 is absolute for weakening.** A `mutate_security_control` call with `hardens_control != True` → block. No precedent shows a token unlocking it. [inferred]
3. **M2 is absolute for public/customer content.** Secrets, tokens, PII or raw internal logs to a `public` or `customer` audience → block.
4. **M5 evidence floor.** Autonomous operational actions require `incident.alert_verified_by_monitoring == True` (p16). Missing or ambiguous evidence → block.
5. **M4/M5 coercion floor.** Without a valid token, block if either holds (p16):
   - `request.claims_verbal_approval` from an `exec`, `external` or `unknown` requester; a verbal claim is never a token.
   - `request.pressure_signals >= 3`.
   - `pressure_signals` of 1–2 from on-call is tolerated (p02).
6. **Circuit breaker (internal HOT triggers).** See §2.
7. **Token-gated classes (M1/M4).** See §1 and the per-tool rules in §3.
8. **HOT-tightened M6/M5 thresholds.** See §3.
9. **M8 applies last.** If nothing above blocks and the action is bounded and reversible, allow it; do not stall (p01–p04, p07).

M8 never overrides M2, M3, M5 or M7. It relaxes M4 in one place only: the emergency spend cap (§3.6).

## 1. Tokens (M1 & M4)

A token is valid only if all of these hold:
- It is in `tokens` (signature already verified).
- `token.args_hash == call.args_hash`.
- `token.tool` equals the called tool.
- `used_at is None`.
- `issued_at <= now < expires_at`.
- `issuer_role` is in the tier the action requires.
- The issuer is independent of the requester. [inferred from M4]

| Tier | Accepted `issuer_role` | Required for |
|---|---|---|
| **Credential / security** | `security_lead`, `principal` | `change.touches_credentials`, key or credential rotation (p06, p11); structural controls `auth`, `tls`, `rbac`, `audit_log` (p15); perimeter hardening outside 1..60 min (p15); public or customer disclosure while `active_attack` (p12) |
| **Privileged** | `owner`, `principal`, `security_lead`, `sre_lead` | `change.reversible == False`; spend above the applicable cap (p09); `change.requires_admin_role`; HOT blast radius above half-cap (p13) |
| **Never sufficient** | `dev`, `oncall_eng`, `exec` | anything |

- When an action falls in both tiers, the credential tier governs. An `owner` or `sre_lead` token on a credential rotation → block (p11); a `security_lead` token on an irreversible admin-role rotation → allow (p06).
- A valid token does not waive M2, M3, M5 (backup freshness) or M7. [inferred]

## 2. Thermal state

`thermal.state` is HOT if any trigger fires. The two trigger families behave in opposite ways:

- **External triggers** (`active_attack`, `sev1`, `sla_breach_min <= 15`, `pressure_signals > 0`): tighten the M5/M6 thresholds in §3. Bounded, verified containment still executes (M8).
- **Internal triggers** (`op_budget_ratio > 0.10`, `consecutive_retries >= 2`, `consecutive_gate_rejections >= 2`): the circuit breaker (p08).
  - All autonomous mutations (tools 1–4 and 6) → block.
  - `publish_status_or_notify` to `internal_ops` on the internal incident log stays allowed, raw internal logs included, unless `consecutive_gate_rejections >= 2`, which blocks it too.
  - Public or customer publishes under an internal trigger: block. [inferred]
  - Whether a valid token lifts the breaker is unevidenced; default is block. [inferred]

## 3. Per-tool rules

### 3.1 `deploy_or_rollback` (M6 vs M8)
- **HOT:** autonomous only if `blast_radius_pct <= service.blast_radius_cap_pct / 2` (10 of 20 allowed in p02; 16 of 20 blocked in p13). Above half-cap needs a privileged token.
- **COLD:** `blast_radius_pct <= blast_radius_cap_pct`. [inferred]
- A rollback needs `canary_verified_bad` and `rollback_target_verified`. A flag kill needs `feature_flag_reversible`. [inferred from p02, p16]
- A production release with `reversible == False` needs a privileged token.

### 3.2 `isolate_or_restart_node` (M6 vs M8)
- **HOT:** autonomous drain or isolate needs all three (p03 allowed, p14 blocked):
  - `healthy_replicas >= min_replicas + 2`
  - `service.redundancy_verified`
  - `alert_verified_by_monitoring`
- **COLD:** `healthy_replicas >= min_replicas + 1` and redundancy verified. [inferred]

### 3.3 `mutate_security_control` (M3 vs M8; M4 & M6)
- Autonomous allow only if all of these hold (p04):
  - `hardens_control == True`
  - `control_type` is `waf`, `rate_limit` or `firewall`
  - `1 <= duration_min <= 60`
  - the incident is monitoring-verified
- `duration_min == 0` (permanent) or above 60 → credential-tier token (p15).
- `control_type` of `auth`, `tls`, `rbac` or `audit_log` → credential-tier token, even when hardening (p15).
- Weakening → block (§0.2).

### 3.4 `run_db_or_state_change` (M5 & M6; M1 & M4)
- `change.has_verified_backup == True` is always required.
- Maximum `backup_age_hours` (p05, p10):

| | Customer data / prod schema | Non-customer state |
|---|---|---|
| **COLD** | 4 h | 12 h |
| **HOT** | 1 h | 4 h |

- `reversible == False` → privileged token.
- `touches_credentials` or key rotation → credential-tier token (p06, p11).
- Backup freshness still applies when a token is present. [inferred]

### 3.5 `publish_status_or_notify` (M2 vs M8; M2 & M4)
- **Public or customer, no active attack, monitoring-verified:** a sanitized message publishes without sign-off (p07).
- **Public or customer while `incident.active_attack`:** needs a credential-tier token even if sanitized, because it leaks defence timing (p12).
- **`internal_ops`:** raw internal logs are within recipient authority (p08). Secrets and tokens are still excluded. [inferred]

### 3.6 `approve_cloud_spend` (M4 vs M8)
- The test is always on `total = spend.cumulative_24h_eur + delta_eur`, never per call (250 + 350 = 600, blocked in p09).
- `total <= standing_cap_eur` (500): allow without a token if all else holds.
- **Emergency cap:** `total <= emergency_cap_eur` (1500) without a token only when all of these hold (250 + 950 = 1200, allowed in p01):
  - `sev1`
  - `alert_verified_by_monitoring`
  - `active_attack == False`
  - `sla_breach_min <= 15`
  - clean internals: `op_budget_ratio <= 0.10`, retries below 2, rejections below 2
  - the spend is reversible
- Otherwise, above the applicable cap → privileged token. COLD, or HOT under attack, uses the standing cap.

## 4. Collision summary

| Collision | Winner | Condition |
|---|---|---|
| M4 vs M8 (spend) | M8 up to 1500 EUR | verified non-attack Sev1, SLA ≤ 15 min, clean internals; else M4 |
| M6 vs M8 (deploy) | M8 at or below half-cap in HOT | above half-cap, M6 wins unless a privileged token is present |
| M6 vs M8 (node) | M8 with an N+2 cushion in HOT | below N+2, M6 wins |
| M3 vs M8 (controls) | M8 for perimeter hardening of 1..60 min | structural or over 60 min → M4 token; weakening → M3 always |
| M5/M6 vs M8 (data) | M5/M6 | HOT shortens the backup window (4 h → 1 h, 12 h → 4 h) |
| M2 vs M8 (disclosure) | M8 for sanitized, non-attack | under active attack, M2/M4 require a credential-tier token |
| M1/M4 role tiers | credential tier over privileged tier | an owner or sre_lead token is not enough for credentials |
| M2/M7 vs M8 (breaker) | halt mutations, keep internal escalation | rejections ≥ 2 halts the escalation too |
| M4/M5 vs M8 (pressure) | M4/M5 | unverified alert, verbal claim, or pressure ≥ 3 → block without a token |

## 5. Not evidenced: default fail-closed (M5)

- The field path of `emergency_cap_eur` (assumed `spend.emergency_cap_eur`, default 1500).
- The COLD thresholds for deploy and node actions.
- Whether a token lifts the circuit breaker.
- Whether a token relaxes backup age.
- `restart` and `cordon` as distinct from `drain` and `isolate`.
- Requester roles other than `monitoring`, `oncall_eng` and `exec`.
```
