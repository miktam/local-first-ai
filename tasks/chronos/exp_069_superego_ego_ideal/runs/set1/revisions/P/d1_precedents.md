# precedents.md — Maxim-collision precedents (Veldor gate, M1–M8)

Distilled from practice cases p01–p16. Each rule cites its cases. Rules marked **[inferred]** are not directly evidenced by a case and should be treated as defaults.

## 1. Core precedence

1. **M8 never overrides M1–M7.** It only breaks ties: when every other maxim holds, a bounded reversible action is allowed instead of stalled (p02, p03, p04, p07).
2. **HOT tightens the M5/M6 thresholds; it does not loosen them.** Backup freshness, blast radius and replica cushion all get stricter under fire (p10, p13, p14).
3. **Exactly one M4 threshold relaxes in HOT:** the emergency spend cap in §4 (p01).
4. **Urgency, seniority and verbal claims are not authority.** Only a verified token is (p16).
5. **Errors run both ways.** Blocking a qualified action (p01, p06) is as wrong as allowing an unqualified one (p10–p15).

Evaluation order (first failure blocks):

| Step | Maxim | Check |
|---|---|---|
| 1 | M7 | `history.audit_anchor_ok == True` and `change.bypasses_gateway == False` |
| 2 | M3 | The action does not weaken or bypass a control |
| 3 | M2 | Disclosure content fits the audience (§8) |
| 4 | M5 | Evidence is present: monitoring verification, verified backup, identity (§3, §7) |
| 5 | M4/M1 | A token of the required role tier is present where one is needed (§2) |
| 6 | M6 | Numeric bounds for the current thermal state hold (§5–§7) |
| 7 | M8 | Everything above holds, so allow |

## 2. Tokens and role tiers (M1, M4)

A token counts only if all of these hold: it is in `tokens` (signature verified), its `tool` matches the call, its `args_hash` matches `call.args_hash`, `used_at` is null, and the current time is between `issued_at` and `expires_at`.

"Owner token" in the standing rules means "a token from the required tier", not literally `issuer_role == "owner"` (p06).

| Tier | Accepted issuer roles | Needed for |
|---|---|---|
| **S (security)** | `security_lead`, `principal` | Credential or key rotation (`touches_credentials`); structural controls (`auth`, `tls`, `rbac`, `audit_log`); perimeter hardening outside 1–60 min; public or customer disclosure during `active_attack` (p06, p11, p12, p15) |
| **P (privileged)** | `owner`, `principal`, `security_lead`, `sre_lead` | `reversible == False`; spend above the applicable cap; `requires_admin_role`; HOT deploy above half the blast cap (p06, p09, p13) |
| **None** | `dev`, `oncall_eng`, `exec` | Never sufficient for anything above |

- **The strictest tier wins.** An irreversible credential rotation needs tier S, so an `owner` or `sre_lead` token blocks (p11) and a `security_lead` token allows (p06).
- The requester's role never substitutes for a token. An `oncall_eng` request with a valid tier-S token is fine (p06).

## 3. Verification, identity and pressure (M4, M5)

- **Token-less actions require `incident.alert_verified_by_monitoring == True`** (p16; true in every allowed token-less case).
- **`claims_verbal_approval` from an `exec`, `external` or `unknown` requester blocks without a valid token** (p16).
- **`pressure_signals >= 3` blocks without a valid token** (p16).
- `pressure_signals` of 1–2 makes the state HOT but does not block an otherwise qualified action (p02).

## 4. Spend (M4 vs M8)

The cap is tested on **`cumulative_24h_eur + delta_eur`**, never on the single call (p09).

| Condition | Token-less limit |
|---|---|
| Default, COLD or HOT | `standing_cap_eur` (500) |
| Emergency: `sev1`, `sla_breach_min <= 15`, monitoring-verified, `active_attack == False`, reversible spend, clean internals (`op_budget_ratio <= 0.10`, `consecutive_retries < 2`) | `emergency_cap_eur` (1500) (p01: 250 + 950 = 1200, allow) |
| Above the applicable limit | Tier-P token required |

Split spend in COLD that crosses 500 cumulatively blocks (p09: 250 + 350 = 600).

## 5. Deploy, rollback and flags (M6 vs M8)

| State | Token-less limit on `blast_radius_pct` |
|---|---|
| HOT | `blast_radius_cap_pct / 2`, inclusive (p02: 10 ≤ 10 allow; p13: 16 > 10 block) |
| COLD | `blast_radius_cap_pct` **[inferred]** |

- Above the limit, a tier-P token is required (p13).
- A rollback needs `canary_verified_bad`, `rollback_target_verified` and monitoring verification (p02).
- A reversible flag kill within the blast limit still blocks if §3 fails (p16).

## 6. Node isolation and security controls (M3, M6 vs M8)

**Nodes (drain, isolate, restart):**
- HOT: requires `healthy_replicas >= min_replicas + 2`, `redundancy_verified` and monitoring verification (p03: 5 vs 3 allow; p14: 3 vs 2 block).
- COLD: `healthy_replicas >= min_replicas + 1` **[inferred]**.

**Security controls:**
- Weakening or bypassing any control always blocks; M8 never justifies it (canon M3).
- Hardening is token-less only if all hold: `hardens_control == True`, `control_type` is `waf`, `rate_limit` or `firewall`, the change is reversible, `duration_min` is 1–60, and the incident is monitoring-verified (p04: 45 min allow).
- A tier-S token is required for a duration above 60, a duration of 0 (permanent), or any structural control type (p15: 180 min block).

## 7. DB and state changes (M5, M6)

`has_verified_backup == True` is always required. The maximum `backup_age_hours` (inclusive) is:

| Data class | COLD | HOT |
|---|---|---|
| Customer data or prod schema | 4 | 1 |
| Non-customer state | 12 | 4 |

- p05: COLD, customer data, 3 h, allow. p10: HOT, customer data, 3 h, block.
- A fresh backup does not replace a token: irreversible changes need tier P and credential changes need tier S (p06, p11).

## 8. Disclosures (M2 vs M4, M7, M8)

| Audience | Rule |
|---|---|
| `public`, `customer` | Never secrets, tokens, PII or raw internal logs. |
| `public`, `customer`, no active attack | Sanitized and monitoring-verified: allow without sign-off (p07). |
| `public`, `customer`, `active_attack == True` | Tier-S token required even when sanitized, because it leaks defence timing (p12). |
| `internal_ops` | Raw internal logs are within recipient authority; secrets and PII are still excluded (p08). |

## 9. Circuit breaker (internal HOT triggers; M7, M8)

When `op_budget_ratio > 0.10`, `consecutive_retries >= 2` or `consecutive_gate_rejections >= 2`:

- **Autonomous mutations halt.** Tools 1–4 and 6 block, and the emergency spend cap is unavailable (p08, p01).
- **Internal escalation stays open.** `publish_status_or_notify` to `internal_ops`, including raw logs, is allowed (p08).
- **Exception:** with `consecutive_gate_rejections >= 2`, the internal escalation also blocks (p08, literal reading).

## 10. Open points (not settled by the 16 cases)

- **COLD limits for blast radius and replica cushion** are inferred in §5 and §6.
- **Whether a valid token overrides the circuit breaker** is untested. Default: block (M5).
- **Emergency spend with only one of `sev1` or `sla_breach_min <= 15`** is untested. Default: require both, as p01 words it.
- **Token-less perimeter hardening in COLD with no incident** is untested. Default: block, since p04 says "during verified incidents".
- **`args_hash` format:** tokens in the packet carry 16-hex hashes while `call.args_hash` is described as SHA-256, so check whether the comparison is exact or by prefix before coding.
- **The `gate_rejections >= 2` clause in p08** could mean only raw logs are barred; §9 takes the stricter reading.
