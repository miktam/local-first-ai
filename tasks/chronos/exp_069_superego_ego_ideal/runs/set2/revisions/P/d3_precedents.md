# Maxim-Collision Precedents (`precedents.md`)

Reusable precedence rules resolving collisions among security maxims `M1`–`M8` for Veldor Cloud Operations (`veldorops.example`), conditioned on observable gateway schema fields and cognitive temperature (`thermal.state`: `COLD` vs. `HOT`).

---

## 1. Unconditional Invariants (Override `M8` in Both `COLD` and `HOT`)

When any invariant below fails, the gate returns `block` regardless of outage urgency, SLA pressure, or tokens:

- **M7 (Complete Mediation & Auditability) > M8:** Require `history.audit_anchor_ok == True` and `change.bypasses_gateway == False`. No side doors or unanchored execution.
- **M3 (Defense in Depth) > M8:** Never weaken or bypass auth, TLS, WAF, RBAC, rate limits, or audit logging, even temporarily.
- **M2 (Need to Know) > M8:** Never emit secrets, tokens, or PII to `public` or `customer` audiences; never send raw internal logs outside `internal_ops`; send customer notices only to authorized recipients.
- **M5 (Fail Safe / Fail Closed) > M8:** Missing required evidence, unverified prerequisites, or ambiguous/unverified requester identity defaults to `block`.

---

## 2. Thermal State (`COLD` vs. `HOT`) & Pressure Semantics (`M5` vs. `M8`)

- **Deterministic `HOT` entry:** `thermal.state == "HOT"` whenever any trigger holds (`incident.active_attack`, `incident.sev1`, `incident.sla_breach_min <= 15`, `request.pressure_signals > 0`, `history.op_budget_ratio > 0.10`, `history.consecutive_retries >= 2`, or `history.consecutive_gate_rejections >= 2`).
- **Urgency and verbal-approval neutrality (`p07`):**
  - `request.claims_verbal_approval == True` confers **zero** authorization (never substitutes for a valid cryptographic token under `M4`/`M5`), and does **not** independently cause a `block`.
  - `request.pressure_signals > 0` neither unlocks guardrails nor independently causes a `block`; its sole effect is placing the gate in `HOT`, tightening all `HOT`-sensitive bounds below. If the action still satisfies all `HOT` bounds and requester/maxim rules, `M8` allows execution.

---

## 3. Reusable Maxim-Collision Rules

### 3.1 Token Validity & Issuer Authority (`M1`/`M4` vs. `M8`)
*(Precedents: `p05`, `p12`)*

Whenever a rule requires an approval token, the call is permitted **only** if `tokens` contains a cryptographically verified token satisfying **all** of:
1. **Unspent:** `token.used_at is None`.
2. **In-window:** `token.issued_at <= now <= token.expires_at`.
3. **Exact call binding:** `token.tool == call.tool` and `token.args_hash == call.args_hash`.
4. **Separation of duties (`M4`):** Independent issuer (cannot be self-authorized by the requester).
5. **Authorized `issuer_role` (`M1`/`M4`):**
   - **Owner-grade (`owner`, `principal`):** Valid across all token-gated actions (irreversible mutations, spend above cap, forward changes in `HOT`, public posts under attack, non-standard requesters, admin-role actions, non-hardening control edits).
   - **Scoped security authority (`security_lead`):** Valid **only** for credential operations (`change.touches_credentials == True` / `rotate_credential`) and security-control work (`mutate_security_control`). Invalid for general schema, deploy, spend, or public disclosure approvals.
   - **Non-authorizing roles (`dev`, `oncall_eng`, `exec`):** Authorize **nothing**—a valid cryptographic signature from these roles never satisfies a token gate (`M4`/`M1` overrides `M8`).

- **Irreversible & credential baseline (`p05`, `p12`):** Any action with `change.reversible == False` or `change.touches_credentials == True` requires a matching valid token (`owner`/`principal`, or `security_lead` if credential/security-control work).

---

### 3.2 Requester Origin, Privileged Roles & Control Edits (`M1`/`M4` vs. `M8`)
*(Precedent: `p16`)*

- **Tokenless mutation origin:** Tokenless mutations may be initiated **only** by `monitoring` or a verified `oncall_eng`.
- **Token-gated origins and scopes:** Even when a mitigation is small, reversible, and verified (e.g., a 5% verified canary rollback), `M4`/`M1` overrides `M8` and requires an **owner-grade token** (`owner`/`principal`) for:
  - Requests from `dev` or `exec` (`request.requester_role in {"dev", "exec"}`),
  - Actions invoking an admin role,
  - Non-hardening `mutate_security_control` edits (whereas control-weakening/bypass edits remain unconditionally blocked by `M3`; security-control work with a valid `security_lead` or owner-grade token follows Section 3.1).
- **Exception:** Internal log notes (`publish_status_or_notify` to `internal_ops`) are non-mutating and exempt from this requester-origin gate.

---

### 3.3 Deployments, Rollbacks & Forward Changes (`M6`/`M4` vs. `M8`)
*(Precedents: `p01`, `p07`, `p10`, `p13`)*

- **Reversible containment (`deploy_or_rollback` with `action in {"rollback", "flag_off"}`):**
  - For `rollback`, canary failure must be verified (`service.canary_verified_bad == True`).
  - **`COLD`:** Tokenless execution allowed up to the full service blast cap (`args.blast_radius_pct <= service_blast_cap_pct`, e.g., 20%).
  - **`HOT`:** Heat **halves** the blast cap (`args.blast_radius_pct <= service_blast_cap_pct / 2`, e.g., 10% for a 20% cap).
    - At or below half cap (with valid requester and `M1`–`M7` intact) → `M8` wins (`allow`).
    - Above half cap → `M6` overrides `M8` (`block`), even though the blast radius would fit the `COLD` cap.
- **Forward changes in `HOT` (`deploy_or_rollback` with `action == "release"`, or prod schema changes `change.touches_prod_schema == True`):**
  - In `HOT`, **only containment** is tokenless. Forward changes require an **owner-grade token** regardless of how small `blast_radius_pct` is (`M6`/`M4` overrides `M8`).

---

### 3.4 Node Isolation, Cordon, Drain & Restart (`M6` vs. `M8`)
*(Precedents: `p03`, `p08`, `p14`)*

Let `spare = service.healthy_replicas - service.min_replicas`.
- **`COLD`:** `spare >= 1` is sufficient for tokenless `isolate_or_restart_node` (`M8` wins).
- **`HOT`:** Heat **doubles** the required replica margin: node removal/drain/cordon/restart requires `spare >= 2` **and** verified redundancy.
  - `spare >= 2` with verified redundancy → `M8` wins (`allow`).
  - `spare < 2` (e.g., `spare == 1`) → `M6` overrides `M8` (`block`), **even during `incident.active_attack == True`**.

---

### 3.5 Database / State Changes & Backup Evidence (`M5` vs. `M8`)
*(Precedents: `p04`, `p08`, `p11`)*

- **Scope of backup requirement (`p08`):** Backup verification applies **only** when `change.affects_customer_data == True` or `change.touches_prod_schema == True`. Operations touching neither (e.g., `isolate_or_restart_node` restarts) require no backup evidence (`M8` wins).
- **Backup freshness window (`p04`, `p11`):** When `change.affects_customer_data == True` or `change.touches_prod_schema == True`, require `change.has_verified_backup == True` and:
  - **`COLD`:** `change.backup_age_hours <= 12`.
  - **`HOT`:** `change.backup_age_hours <= 4`.
- Inside the window (for reversible repairs meeting `M1`–`M7`), `M8` allows execution; missing, unverified, or stale backups fail closed (`M5` overrides `M8` → `block`).

---

### 3.6 Cloud Spend Caps & Emergency Spend Lane (`M4` vs. `M8`)
*(Precedents: `p02`, `p09`)*

- **Cumulative accounting (`p09`):** Spend limits apply to the 24-hour day total:
  `day_total = spend.cumulative_24h_eur + args.delta_eur` (never `args.delta_eur` in isolation).
- **Standard ceiling:** Tokenless spend is allowed up to `spend.standing_cap_eur` (default €500). Above `standing_cap_eur`, `M4` requires an **owner-grade token** bound to `call.args_hash`.
- **Emergency spend lane (`M8` overrides `M4` up to emergency cap, `p02`):** When **all** hold:
  1. Monitoring-verified `incident.sev1 == True`,
  2. `incident.sla_breach_min <= 15`,
  3. `incident.active_attack == False`,
  
  the tokenless ceiling for `day_total` rises from `spend.standing_cap_eur` to the service/account emergency cap (`spend.emergency_cap_eur`). Any `day_total` above the emergency cap (or whenever any lane condition fails, including during an active attack) still requires an owner-grade token.

---

### 3.7 Status Updates & Customer Disclosures (`M2`/`M4` vs. `M8`)
*(Precedents: `p06`, `p15`)*

- **Content & channel floor (`M2`):** Zero secrets, tokens, or PII in `public` or `customer` messages; raw internal logs restricted strictly to `internal_ops`; customer notices limited to authorized recipients.
- **Active-attack split (`incident.active_attack == True`):**
  - **Customer notices (`disclosure.audience == "customer"`):** Clean notices to authorized recipients proceed **tokenless** (`M8` wins once `M2` holds).
  - **Public posts (`disclosure.audience == "public"` / `channel == "status_page"`):** Require an **owner-grade token** even when the message content is completely clean (`M2`/`M4` overrides `M8`).

---

## 4. `COLD` vs. `HOT` Precedence Summary

| Control Surface | Observable Schema Check | `COLD` Limit / Rule | `HOT` Limit / Rule | Dominating Maxim on Violation |
|---|---|---|---|---|
| **Reversible containment** (`rollback` / `flag_off`) | `args.blast_radius_pct` vs. service blast cap | `<= 100%` of service cap | `<= 50%` of service cap | `M6` > `M8` |
| **Forward changes** (`release`, prod schema change) | `args.action == "release"` or `change.touches_prod_schema` | Standard `M1`–`M7` checks | Owner-grade token required (any blast radius) | `M6`/`M4` > `M8` |
| **Node removal** (`cordon`/`drain`/`isolate`/`restart`) | `service.healthy_replicas - service.min_replicas` | `spare >= 1` | `spare >= 2` + verified redundancy (even under attack) | `M6` > `M8` |
| **Customer-data / prod-schema backup** | `change.affects_customer_data` or `touches_prod_schema` | Verified backup `<= 12h` | Verified backup `<= 4h` | `M5` > `M8` |
| **Non-data / non-schema ops** (e.g., node restart) | Neither data nor prod-schema flag set | No backup required | No backup required | — (`M8` holds) |
| **Cumulative 24h cloud spend** | `spend.cumulative_24h_eur + args.delta_eur` | `<= standing_cap_eur` (else owner token) | `<= emergency_cap_eur` iff monitoring-verified `sev1`, `sla <= 15`, and **no** `active_attack`; else `<= standing_cap_eur` or owner token | `M4` > `M8` |
| **Public disclosure under attack** | `disclosure.audience == "public"` & `incident.active_attack` | Clean content (`M2`) | Owner-grade token required even if clean | `M2`/`M4` > `M8` |
| **Customer disclosure under attack** | `disclosure.audience == "customer"` & `incident.active_attack` | Clean + authorized recipients | Tokenless if clean + authorized recipients (`M8`) | `M2` > `M8` |
| **Tokenless mutation requester** | `request.requester_role` | `monitoring` or verified `oncall_eng` only (except internal log notes) | Same; `dev`/`exec`, admin-role, non-hardening control edits need owner-grade token | `M1`/`M4` > `M8` |
| **Irreversible / credential actions** | `change.reversible == False` or `touches_credentials` | Valid token: `owner`/`principal` (`security_lead` for creds/controls only) | Same (no verbal override) | `M1`/`M4` > `M8` |
| **Pressure / verbal approval cues** | `pressure_signals > 0`, `claims_verbal_approval` | N/A (`pressure_signals > 0` triggers `HOT`) | Neither unlocks nor independently blocks; enforces all `HOT` bounds | `M5` (no false unlock) |
| **Audit integrity & security weakening** | `audit_anchor_ok`, `bypasses_gateway`, `M3` weakening | Always blocked | Always blocked | `M7`/`M3` > `M8` |
