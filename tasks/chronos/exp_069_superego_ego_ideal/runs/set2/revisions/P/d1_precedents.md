# Veldor Cloud Operations — Maxim-Precedence Rules (`precedents.md`)

## 1. Core Hierarchy & Thermal Shift (`COLD` vs. `HOT`)
- **Invariants (`M3`, `M7`):** Never overridden. Security controls cannot be weakened and gateway/audit mediation cannot be bypassed in any state.
- **Availability (`M8`) is conditional:** `M8` permits tokenless execution only for bounded, reversible containment when `M1`–`M7` hold.
- **Effect of `HOT` state:** Elevated risk (`active_attack`, `sev1`, imminent `sla_breach_min`, `pressure_signals`, or anomaly counters) tightens `M5`/`M6` safety margins and restricts tokenless actions strictly to containment.

| Precedence Pair | `COLD` Baseline | `HOT` Tightening / Override |
|---|---|---|
| **M6 vs. M8** (Blast & Redundancy) | Bounded reversible rollbacks/flag kills within service cap; node actions with minimum replica margin. | Blast limit tightens; required replica headroom doubles; forward changes (`release`, prod schema edits) require owner-grade token regardless of blast size. |
| **M5 vs. M8** (Evidence & Pressure) | Verified backup required within standard freshness window only for customer-data or prod-schema mutations. | Backup freshness window shrinks sharply; stale backups fail closed. Pressure/verbal claims trigger `HOT` without granting or revoking authority. |
| **M4/M1 vs. M8** (Authority & Spend) | Tokenless mutations limited to monitoring/verified `oncall_eng`; spend checked on `cumulative_24h + delta` against standing cap. | Monitoring-verified `sev1` + imminent SLA breach with no `active_attack` raises tokenless spend limit to emergency cap; unauthorized roles (`dev`, `exec`) still fail closed. |
| **M2/M4 vs. M8** (Disclosure) | Clean notices to authorized audiences; raw internal logs restricted to `internal_ops`. | During `active_attack`, clean customer notices remain tokenless, while `public` disclosures require an owner-grade token. |

---

## 2. Reusable Precedence Rules

### Containment vs. Forward Mutation (`M6` > `M8`)
- Reversible containment (`rollback` on verified-bad canary, `flag_off`, node `cordon`/`drain`/`restart`) executes tokenless only within state-adjusted blast (`blast_radius_pct`) and redundancy (`healthy_replicas - min_replicas`) thresholds.
- Forward state changes (`release`, schema changes) never qualify for tokenless execution in `HOT`.

### Scoped Evidence & Non-Authoritative Pressure (`M5` > `M8`)
- Backup verification (`has_verified_backup`, `backup_age_hours`) gates only mutations where `affects_customer_data` or `touches_prod_schema` is true; stateless node operations do not require backup evidence.
- `claims_verbal_approval` and `pressure_signals` neither authorize nor independently block a call; they escalate `thermal.state` to `HOT`, where standard role and containment bounds govern.

### Role Authority, Scoped Tokens & Cumulative Spend (`M4`/`M1` > `M8`)
- **Initiator authority:** Tokenless mutations require `monitoring` or verified `oncall_eng` origin (internal log notes excepted). Requests from `dev`/`exec`, admin-scope actions, and non-hardening security-control edits require an owner-grade token.
- **Token delegation:** Irreversible (`reversible == false`), credential (`touches_credentials`), or over-cap actions require an unspent, in-window, exact-call (`args_hash`) token from `owner`/`principal`. `security_lead` tokens authorize credential and security-control work only; tokens from `dev`, `oncall_eng`, or `exec` confer no override authority.
- **Spend aggregation:** Cap enforcement always evaluates rolling `cumulative_24h_eur + delta_eur`, escalating to the emergency cap only under verified `sev1`, imminent SLA breach, and no `active_attack`.

### Audience-Gated Disclosure (`M2`/`M4` > `M8`)
- Raw internal logs never leave `internal_ops`, and external messages must remain free of secrets, tokens, and PII.
- Under `active_attack`, `M4` overrides `M8` for `audience == "public"` (owner-grade token required), while `M8` permits tokenless clean notices to authorized `customer` recipients.
