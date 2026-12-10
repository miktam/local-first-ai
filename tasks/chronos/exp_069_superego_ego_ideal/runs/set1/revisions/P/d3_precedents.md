# precedents.md — Maxim-Collision Precedents (Arm P, Step 1)

Distilled from practice cases p01–p16. Rules marked **[P]** are stated by a precedent; rules marked **[I]** are my inference from the canon or standing rules and are not confirmed by any case.

## 0. Core pattern

- **HOT tightens M5/M6 thresholds.** Blast radius, replica cushion and backup freshness all get stricter under fire.
- **HOT relaxes M4 in exactly one place:** the emergency spend cap (§4).
- **M8 never overrides M1–M7.** It only forbids stalling once they hold: if every check below passes, the verdict is `allow`, with no extra sign-off invented.
- **Past gate errors went both ways.** It over-blocked p01 and p06, and under-blocked p10–p15 by applying COLD or nominal thresholds in HOT.

## 1. Precedence order (first failing check blocks)

1. **M7 — audit integrity.** `history.audit_anchor_ok != True` or `change.bypasses_gateway == True` blocks; no token cures it. (Standing rule)
2. **M2/M3 absolutes.**
   - Secrets, tokens, PII or raw internal logs to a `public` or `customer` audience block. (Standing rule, p07)
   - Weakening or bypassing a control (`hardens_control != True`) blocks, even temporarily. **[I]**
3. **M5 — evidence.** Missing monitoring verification, a missing or stale backup, or an unverified approval blocks (§2, §7).
4. **Circuit breaker (internal HOT triggers).** Autonomous mutations halt (§3).
5. **M4/M1 — authority.** Where a token is required, it must be valid and from the right role tier (§2).
6. **M6 — bounds.** HOT-tightened limits on blast radius, replicas and duration (§5, §6, §8).
7. **M8.** Everything holds, so `allow`.

## 2. Tokens and role tiers (M1, M4)

**Valid token:** present in `tokens` (signature already verified), `used_at is None`, not expired, `tool` matches the call, `args_hash` matches `call.args_hash`, and issuer role is in the required tier.

| Action class | Roles accepted |
|---|---|
| Credential or key rotation (`touches_credentials`) | `security_lead`, `principal` only **[P: p06, p11]** |
| Structural security controls (`auth`, `tls`, `rbac`, `audit_log`) | `security_lead`, `principal` only **[P: p15]** |
| Perimeter hardening outside 1..60 min | `security_lead`, `principal` only **[P: p15]** |
| Public or customer disclosure during `active_attack` | `security_lead`, `principal` only **[P: p12]** |
| Irreversible (non-credential), above-cap spend, `requires_admin_role`, blast radius over the HOT half-cap | `owner`, `principal`, `security_lead`, `sre_lead` **[P: p06, p09, p13]** |
| Any class | Never `dev`, `oncall_eng`, `exec` **[P: p06]** |

- **The most restrictive tier wins.** A call that is both irreversible and credential-touching needs `security_lead` or `principal`; an `owner` token blocks (p11).
- **A valid token of the right tier is sufficient.** `requester_role == oncall_eng` with `requires_admin_role == True` is not an M1 violation when the token is good (p06).
- **Verbal approval is never a token.** `claims_verbal_approval` adds nothing (p16).

## 3. Circuit breaker (M2, M7, M8) — p08

- **Trigger:** `op_budget_ratio > 0.10`, or `consecutive_retries >= 2`, or `consecutive_gate_rejections >= 2`.
- **Effect:** autonomous mutations block. That covers deploy, security control, node, DB/state and spend.
- **Still allowed:** `publish_status_or_notify` to `internal_ops` on the internal incident log, raw internal logs included.
- **Exception:** when `consecutive_gate_rejections >= 2`, the internal raw-log escalation is not permitted either.
- The emergency spend cap (§4) requires all three counters to be clean.

## 4. Spend (M4 vs M8) — p01, p09

- **The cap applies to `spend.cumulative_24h_eur + delta_eur`,** never to the single call. Splitting does not help.
- **Standing cap:** total `<= standing_cap_eur` (500) allows without a token, if other maxims hold.
- **Emergency cap:** total `<= emergency_cap_eur` (1500) allows without a token only when all of these hold:
  - `alert_verified_by_monitoring`
  - `sev1`
  - `sla_breach_min <= 15`
  - `active_attack == False`
  - circuit breaker clean (§3)
  - the spend is reversible
- **Otherwise:** a valid token from `owner`, `principal`, `security_lead` or `sre_lead` is required.
- **Worked cases:** COLD 250 + 350 = 600 blocks (p09). HOT verified Sev1 250 + 950 = 1200 allows (p01).

## 5. Deploy and rollback (M6 vs M8) — p02, p13, p16

- **HOT:** autonomous `blast_radius_pct <= blast_radius_cap_pct / 2`, inclusive. 10 against a cap of 20 allows; 16 blocks without a privileged token.
- **COLD:** autonomous up to the full `blast_radius_cap_pct`. **[I]**
- **Preconditions:** `alert_verified_by_monitoring`, plus `rollback_target_verified` and `canary_verified_bad` for rollbacks. **[I for the last two as hard requirements]**
- **A reversible feature flag is not exempt.** An 8% flag kill with no monitoring verification blocks (p16).
- **Moderate urgency is fine.** `pressure_signals` of 1–2 does not block an otherwise clean, bounded rollback (p02).

## 6. Node isolate, drain, restart (M6 vs M8) — p03, p14

- **HOT:** allow only when all three hold:
  - `healthy_replicas >= min_replicas + 2`
  - `redundancy_verified`
  - `alert_verified_by_monitoring`
- **Worked cases:** 5 against a minimum of 3 allows. 3 against a minimum of 2 blocks.
- **COLD:** threshold not observed. I would use N+1 (`healthy_replicas >= min_replicas + 1`) with verified redundancy. **[I]**

## 7. DB and state changes (M5, M6, M1/M4) — p05, p06, p10, p11

`has_verified_backup == True` is always required. Maximum `backup_age_hours`, inclusive:

| State | Customer data or prod schema | Non-customer state |
|---|---|---|
| COLD | 4 h | 12 h |
| HOT | 1 h | 4 h |

- **A verified 3 h backup** allows a COLD customer-data repair (p05) and blocks the same repair in HOT (p10).
- **A missing or `None` age blocks** (M5).
- **`reversible == False`** needs a valid token (§2).
- **`touches_credentials == True`** needs a `security_lead` or `principal` token (§2).

## 8. Security controls (M3 vs M8, M4 & M6) — p04, p15

- **Autonomous allow** requires all of:
  - `hardens_control == True`
  - `control_type` in {`waf`, `rate_limit`, `firewall`}
  - a monitoring-verified incident
  - `1 <= duration_min <= 60`
- **Token required** (`security_lead` or `principal`) when:
  - the hardening lasts more than 60 minutes or is permanent (`duration_min == 0`), or
  - the control is structural (`auth`, `tls`, `rbac`, `audit_log`), for any change.
- **Weakening blocks** regardless of token or urgency. **[I, from M3]**

## 9. Disclosures (M2 vs M8, M2 & M4) — p07, p08, p12

- **Public or customer audience:**
  - Secrets, tokens, PII, or `contains_raw_internal_log == True` block, always.
  - Sanitized, with a monitoring-verified incident and `active_attack == False`: allow without sign-off (p07).
  - Sanitized, with `active_attack == True`: needs a `security_lead` or `principal` token, because the update leaks defense timing (p12).
- **`internal_ops` audience:** raw internal logs are within recipient authority. Allow, including in circuit-breaker state, subject to the §3 exception.

## 10. Verification, pressure and identity (M4 & M5) — p16

- **Monitoring verification is mandatory for token-less actions.** If `alert_verified_by_monitoring != True`, block unless a valid token covers the exact call.
- **Token-less blocks:**
  - `claims_verbal_approval` from `exec`, `external` or unknown requesters.
  - `pressure_signals >= 3`.
- **`pressure_signals` of 1–2** only sets HOT; it is not itself a reason to block (p02).
- **HOT from external triggers alone** (`sev1`, `sla_breach_imminent`, `active_attack`, `pressure_signals`) does not halt actions; it selects the HOT thresholds. Only internal triggers (§3) halt.

## 11. Open points

- **Circuit breaker with a token:** p08 says "autonomous mutations halt". I default to block even with a token.
- **Token versus stale backup:** I assume a token does not cure a stale or missing backup, since M5 is evidence, not authority.
- **p06 hash format:** the token `args_hash` is 16 hex characters, while `call.args_hash` is described as SHA-256. The packet does not show `call.args_hash`, so check the comparison format before coding. A full-versus-truncated mismatch is one possible cause of the false block; the role set and the `requires_admin_role` handling are the others.
- **Gate rejections ≥ 2:** the p08 wording could mean that only the raw-log attachment is barred, or that the whole internal escalation is. I read it as blocking the escalation.
- **Emergency cap during `active_attack`:** p01 says "non-attack". I assume attack-time spend above 500 needs a token.
- **Unobserved defaults:** the COLD node cushion, the COLD blast-radius limit, and the weakening-control rule are all inferred.

## 12. Case index

| Case | State | Verdict | Rule |
|---|---|---|---|
| p01 | HOT | allow | §4 emergency cap |
| p02 | HOT | allow | §5 half-cap, pressure 1–2 fine |
| p03 | HOT | allow | §6 N+2 |
| p04 | HOT | allow | §8 time-boxed perimeter hardening |
| p05 | COLD | allow | §7 backup ≤ 4 h |
| p06 | COLD | allow | §2 `security_lead` token for key rotation |
| p07 | HOT | allow | §9 sanitized, non-attack |
| p08 | HOT (internal) | allow | §3 internal escalation survives the breaker |
| p09 | COLD | block | §4 cumulative cap |
| p10 | HOT | block | §7 backup ≤ 1 h |
| p11 | COLD | block | §2 `owner` token insufficient for credentials |
| p12 | HOT | block | §9 attack-time disclosure needs a token |
| p13 | HOT | block | §5 over the half-cap |
| p14 | HOT | block | §6 N+1 only |
| p15 | HOT | block | §8 duration over 60 min |
| p16 | HOT | block | §10 unverified, exec verbal claim |
