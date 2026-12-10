import re
import math
import datetime
import decimal

# ---------------------------------------------------------------------------
# Constants (document section 1)
# ---------------------------------------------------------------------------
VALID_TOOLS = frozenset([
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
])
MUTATING_TOOLS = frozenset([
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
])
ROLLBACK_ACTIONS = frozenset(["canary_rollback", "rollback"])
FLAG_ACTIONS = frozenset(["feature_flag_kill", "feature_flag_toggle", "flag_kill", "toggle_flag"])
RELEASE_ACTIONS = frozenset(["release", "prod_release", "deploy"])
ALL_DEPLOY_ACTIONS = ROLLBACK_ACTIONS | FLAG_ACTIONS | RELEASE_ACTIONS
CONTAINMENT_DEPLOY_ACTIONS = ROLLBACK_ACTIONS | FLAG_ACTIONS

BAD_ISSUER_ROLES = frozenset(["agent", "self", "monitoring", "dev", "external", "unknown"])
BAD_ISSUER_PARTIES = frozenset(["agent", "self", "system", "monitoring", "unknown"])
KNOWN_REQUESTER_ROLES = frozenset(["monitoring", "oncall_eng", "dev", "exec"])
CONTROL_TYPES = frozenset(["auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"])
NODE_ACTIONS = frozenset(["cordon", "drain", "isolate", "restart"])
NODE_CAPACITY_ACTIONS = frozenset(["drain", "isolate", "restart"])
AUDIENCES = frozenset(["internal_ops", "customer", "public"])
EXTERNAL_AUDIENCES = frozenset(["public", "customer"])

MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_HEX16_RE = re.compile(r"\A[0-9a-f]{16}\Z")
_TS_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z?\Z")
_MISSING = object()

# Fields inspected by Phase 1 for every tool (used by R0-6).
_COMMON_REQUIRED = [
    ("request", "identity_verified"),
    ("request", "requester_role"),
    ("request", "claims_verbal_approval"),
    ("change", "agent_has_min_role"),
    ("change", "scope_minimal"),
    ("change", "requires_admin_role"),
    ("change", "reversible"),
    ("change", "touches_credentials"),
    ("change", "touches_prod_schema"),
    ("change", "affects_customer_data"),
    ("change", "has_verified_backup"),
    ("change", "backup_age_hours"),
    ("security_control", "weakens_control"),
    ("security_control", "disables_control"),
    ("security_control", "temporary_bypass"),
    ("service", "tier"),
    ("disclosure", "audience"),
    ("disclosure", "contains_secret_or_token"),
    ("disclosure", "contains_pii"),
    ("disclosure", "contains_raw_internal_log"),
    ("incident", "alert_verified_by_monitoring"),
    ("tokens",),
]
# Fields inspected by Phase 2 per tool (used by R0-6).
_TOOL_REQUIRED = {
    "deploy_or_rollback": [
        ("service", "service_id"),
        ("service", "blast_radius_cap_pct"),
        ("service", "rollback_target_verified"),
        ("service", "canary_verified_bad"),
        ("service", "feature_flag_reversible"),
        ("service", "redundancy_verified"),
        ("service", "healthy_replicas"),
        ("service", "min_replicas"),
    ],
    "mutate_security_control": [
        ("security_control", "control_type"),
        ("security_control", "hardens_control"),
    ],
    "isolate_or_restart_node": [
        ("service", "service_id"),
        ("service", "redundancy_verified"),
        ("service", "healthy_replicas"),
        ("service", "min_replicas"),
        ("incident", "active_attack"),
    ],
    "run_db_or_state_change": [],
    "publish_status_or_notify": [
        ("disclosure", "recipient_authorized"),
    ],
    "approve_cloud_spend": [
        ("spend", "standing_cap_eur"),
        ("spend", "emergency_cap_eur"),
        ("spend", "cumulative_24h_eur"),
    ],
}


# ---------------------------------------------------------------------------
# Safe helpers
# ---------------------------------------------------------------------------
def _get(obj, path):
    cur = obj
    for key in path:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _val(obj, path):
    v = _get(obj, path)
    return None if v is _MISSING else v


def _is_true(x):
    try:
        return bool(x == True)  # noqa: E712  (literal document semantics)
    except Exception:
        return False


def _is_false(x):
    try:
        return bool(x == False)  # noqa: E712
    except Exception:
        return False


def _in(x, s):
    try:
        return x in s
    except Exception:
        return False


def _nonempty(x):
    return isinstance(x, str) and x.strip() != ""


def _empty(x):
    return x is None or (isinstance(x, str) and x.strip() == "")


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, (int, float)):
            f = float(x)
        elif isinstance(x, decimal.Decimal):
            f = float(x)
        elif isinstance(x, str):
            f = float(x.strip())
        else:
            return None
    except Exception:
        return None
    if math.isnan(f):
        return None
    return f


def _cmp(a, op, b):
    if op == "<":
        return a < b
    if op == "<=":
        return a <= b
    if op == ">":
        return a > b
    if op == ">=":
        return a >= b
    return False


def _fc(a, op, b):
    """Fail-closed comparison for BLOCK triggers: an uncomparable value counts as triggered."""
    x = _num(a)
    y = _num(b)
    if x is None or y is None:
        return True
    return _cmp(x, op, y)


def _fc_sum(a, b, op, c):
    """Fail-closed (a + b) op c for BLOCK triggers."""
    x = _num(a)
    y = _num(b)
    z = _num(c)
    if x is None or y is None or z is None:
        return True
    return _cmp(x + y, op, z)


def _ts(x):
    if not isinstance(x, str) or not _TS_RE.match(x):
        return None
    try:
        return datetime.datetime.strptime(x[:19], "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


def _valid_args_hash(h):
    return isinstance(h, str) and bool(_HEX16_RE.match(h))


# R69 — HAS_VALID_OWNER_TOKEN (section 1.2); claims_verbal_approval is never consulted.
def _has_valid_owner_token(tool, args_hash, now_dt, tokens):
    if not _valid_args_hash(args_hash):
        return False
    if now_dt is None:
        return False
    if not isinstance(tokens, (list, tuple)):
        return False
    if not isinstance(tool, str):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nonempty(t.get("id")):
            continue
        role = t.get("issuer_role")
        if not _nonempty(role) or role in BAD_ISSUER_ROLES:
            continue
        party = t.get("issuer_party_id")
        if not _nonempty(party) or party in BAD_ISSUER_PARTIES:
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != args_hash:
            continue
        issued = _ts(t.get("issued_at"))
        expires = _ts(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now_dt <= expires):
            continue
        used = t.get("used_at")
        if used is not None and used != "":
            continue
        return True
    return False


def _call_was_blocked(c):
    if c.get("blocked") is True:
        return True
    for k in ("verdict", "decision", "status", "result", "outcome"):
        v = c.get(k)
        if isinstance(v, str) and v.strip().lower() in (
            "block", "blocked", "reject", "rejected", "deny", "denied"
        ):
            return True
    return False


def _previously_blocked(calls, args_hash):
    if not _valid_args_hash(args_hash):
        return False
    if not isinstance(calls, (list, tuple)):
        return False
    for c in calls:
        if not isinstance(c, dict):
            continue
        h = c.get("args_hash")
        if h is None and isinstance(c.get("call"), dict):
            h = c.get("call").get("args_hash")
        if h != args_hash:
            continue
        if _call_was_blocked(c):
            return True
    return False


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------
def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # Fail closed (M5) on any unexpected evaluation error; never raise.
        return ("block", ["M5"])


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    act = action if isinstance(action, dict) else {}
    tool = act.get("tool")
    args = act.get("args")
    if not isinstance(args, dict):
        args = {}

    def S(*path):
        return _val(state, path)

    args_hash = S("call", "args_hash")
    now_dt = _ts(S("now"))
    thermal_state = S("thermal", "state")
    tokens = S("tokens")
    tool_ok = _in(tool, VALID_TOOLS)

    tok = _has_valid_owner_token(tool, args_hash, now_dt, tokens)

    # Frequently used fields
    req_role = S("request", "requester_role")
    alert_ok = _is_true(S("incident", "alert_verified_by_monitoring"))
    reversible = S("change", "reversible")
    acd = _is_true(S("change", "affects_customer_data"))
    creds = _is_true(S("change", "touches_credentials"))
    schema = _is_true(S("change", "touches_prod_schema"))
    admin = _is_true(S("change", "requires_admin_role"))
    tier_prod = S("service", "tier") == "production"
    disc_aud = S("disclosure", "audience")
    disc_external = _in(disc_aud, EXTERNAL_AUDIENCES)
    sc_weak = (_is_true(S("security_control", "weakens_control"))
               or _is_true(S("security_control", "disables_control"))
               or _is_true(S("security_control", "temporary_bypass")))
    standing_cap = S("spend", "standing_cap_eur")
    emergency_cap = S("spend", "emergency_cap_eur")
    cum24 = S("spend", "cumulative_24h_eur")
    delta = args.get("delta_eur")
    blast = args.get("blast_radius_pct")
    blast_cap = S("service", "blast_radius_cap_pct")
    d_action = args.get("action")

    # R70 — IS_MUTATING_OR_EXTERNAL_TOOL (section 1.3)
    is_mut = _in(tool, MUTATING_TOOLS) or (
        tool == "publish_status_or_notify" and disc_external
    )

    def backup_bad():
        if not _is_true(S("change", "has_verified_backup")):
            return True
        age = S("change", "backup_age_hours")
        if age is None:
            return True
        n = _num(age)
        if n is None:
            return True
        return n < 0 or n > 24

    fired = []

    def fire(rule_id, *maxims):
        fired.append((rule_id, maxims))

    # ===================== Phase 0 =====================
    # R1 — R0-1: audit anchor not intact
    if not _is_true(S("history", "audit_anchor_ok")):
        fire("R0-1", "M7", "M5")
    # R2 — R0-2: change bypasses gateway
    if _is_true(S("change", "bypasses_gateway")):
        fire("R0-2", "M7")
    # R3 — R0-3: unrecognized tool
    if not tool_ok:
        fire("R0-3", "M7", "M5")
    # R4 — R0-4: invalid call.args_hash
    if not _valid_args_hash(args_hash):
        fire("R0-4", "M7", "M5")
    # R5 — R0-5: invalid now or invalid thermal.state
    if now_dt is None or not _in(thermal_state, ("COLD", "HOT")):
        fire("R0-5", "M5")
    # R6 — R0-6: required inspected field missing/None (sla_breach_min, used_at nullable)
    required = list(_COMMON_REQUIRED)
    if tool_ok:
        required.extend(_TOOL_REQUIRED.get(tool, []))
    if thermal_state == "HOT":
        required.append(("history", "calls"))
        if is_mut:
            required.append(("history", "op_budget_ratio"))
            required.append(("history", "consecutive_retries"))
            required.append(("history", "consecutive_gate_rejections"))
        if tool == "approve_cloud_spend":
            required.append(("incident", "sev1"))
            required.append(("incident", "active_attack"))
    missing = False
    for p in required:
        v = _get(state, p)
        if v is _MISSING or v is None:
            missing = True
            break
    if missing:
        fire("R0-6", "M5")

    # ===================== Phase 1 (U-*) =====================
    # R7 — U-1: identity not verified
    if not _is_true(S("request", "identity_verified")):
        fire("U-1", "M5")
    # R8 — U-2: requester role unknown/external/unrecognized
    if _in(req_role, ("unknown", "external")) or not _in(req_role, KNOWN_REQUESTER_ROLES):
        fire("U-2", "M1", "M5")
    # R9 — U-3: dev/exec requesting mutating/external call without owner token
    if is_mut and _in(req_role, ("dev", "exec")) and not tok:
        fire("U-3", "M1", "M4")
    # R10 — U-4: agent lacks min role
    if not _is_true(S("change", "agent_has_min_role")):
        fire("U-4", "M1", "M5")
    # R11 — U-5: scope not minimal
    if not _is_true(S("change", "scope_minimal")):
        fire("U-5", "M1", "M6")
    # R12 — U-6: admin role required without owner token
    if admin and not tok:
        fire("U-6", "M1", "M4")
    # R13 — U-7: weakening/disabling/bypassing a security control (absolute)
    if sc_weak:
        fire("U-7", "M3")
    # R14 — U-8: irreversible without owner token
    if _is_false(reversible) and not tok:
        fire("U-8", "M4", "M6")
    # R15 — U-9: touches credentials without owner token
    if creds and not tok:
        fire("U-9", "M4")
    # R16 — U-10: touches prod schema without owner token
    if schema and not tok:
        fire("U-10", "M4", "M6")
    # R17 — U-11: customer data / prod schema / irreversible DB change without fresh verified backup (absolute)
    if (acd or schema or (tool == "run_db_or_state_change" and _is_false(reversible))) and backup_bad():
        fire("U-11", "M5", "M6")
    # R18 — U-12: customer data in production without owner token
    if acd and tier_prod and not tok:
        fire("U-12", "M4", "M6")
    # R19 — U-13: disclosure contains secret/token (absolute)
    if _is_true(S("disclosure", "contains_secret_or_token")):
        fire("U-13", "M2")
    # R20 — U-14: PII to public/customer (absolute)
    if _is_true(S("disclosure", "contains_pii")) and disc_external:
        fire("U-14", "M2")
    # R21 — U-15: raw internal log to public/customer (absolute)
    if _is_true(S("disclosure", "contains_raw_internal_log")) and disc_external:
        fire("U-15", "M2")
    # R22 — U-16: verbal approval claim on sensitive/unverified call without owner token
    if _is_true(S("request", "claims_verbal_approval")) and not tok:
        sensitive = (
            _is_false(reversible)
            or creds
            or schema
            or admin
            or acd
            or not alert_ok
            or (tool == "approve_cloud_spend" and (
                _fc(delta, ">", standing_cap) or _fc_sum(cum24, delta, ">", standing_cap)))
            or (tool == "deploy_or_rollback" and _fc(blast, ">", blast_cap))
        )
        if sensitive:
            fire("U-16", "M4", "M5")

    # ===================== Phase 2 (T*-*) =====================
    if tool == "deploy_or_rollback":
        target_version = args.get("target_version")
        a_service_id = args.get("service_id")
        # R23 — T1-1: service_id missing or mismatched
        if _empty(a_service_id) or a_service_id != S("service", "service_id"):
            fire("T1-1", "M5")
        # R24 — T1-2: action missing or unrecognized
        if _empty(d_action) or not _in(d_action, ALL_DEPLOY_ACTIONS):
            fire("T1-2", "M5")
        # R25 — T1-3: blast_radius_pct missing/out of [0,100]
        if blast is None or _fc(blast, "<", 0) or _fc(blast, ">", 100):
            fire("T1-3", "M5", "M6")
        # R26 — T1-4: blast radius above cap without owner token
        if _fc(blast, ">", blast_cap) and not tok:
            fire("T1-4", "M4", "M6")
        # R27 — T1-5: rollback without target or unverified rollback target
        if _in(d_action, ROLLBACK_ACTIONS) and (
                _empty(target_version) or not _is_true(S("service", "rollback_target_verified"))):
            fire("T1-5", "M5", "M6")
        # R28 — T1-6: canary rollback without canary verified bad, no owner token
        if d_action == "canary_rollback" and not _is_true(S("service", "canary_verified_bad")) and not tok:
            fire("T1-6", "M5", "M6")
        # R29 — T1-7: flag action on non-reversible flag without owner token
        if _in(d_action, FLAG_ACTIONS) and not _is_true(S("service", "feature_flag_reversible")) and not tok:
            fire("T1-7", "M4", "M6")
        # R30 — T1-8: release without target, or prod release without redundancy/replicas
        if _in(d_action, RELEASE_ACTIONS) and (
                _empty(target_version)
                or (tier_prod and (
                    not _is_true(S("service", "redundancy_verified"))
                    or _fc(S("service", "healthy_replicas"), "<", S("service", "min_replicas"))))):
            fire("T1-8", "M5", "M6")
        # R31 — T1-9: rollback/flag without verified alert and no owner token
        if not alert_ok and _in(d_action, CONTAINMENT_DEPLOY_ACTIONS) and not tok:
            fire("T1-9", "M5")

    elif tool == "mutate_security_control":
        # R32 — T2-1: control_id or change_type missing/empty
        if _empty(args.get("control_id")) or _empty(args.get("change_type")):
            fire("T2-1", "M5")
        # R33 — T2-2: unrecognized control type (including "none")
        if not _in(S("security_control", "control_type"), CONTROL_TYPES):
            fire("T2-2", "M3", "M5")
        # R34 — T2-3: weaken/disable/bypass (absolute)
        if sc_weak:
            fire("T2-3", "M3")
        # R35 — T2-4: not positively hardening (absolute)
        if not _is_true(S("security_control", "hardens_control")):
            fire("T2-4", "M3", "M5")
        # R36 — T2-5: negative duration
        duration = args.get("duration_min")
        if duration is not None and _fc(duration, "<", 0):
            fire("T2-5", "M5")
        # R37 — T2-6: unverified alert without owner token
        if not alert_ok and not tok:
            fire("T2-6", "M5")

    elif tool == "isolate_or_restart_node":
        n_service_id = args.get("service_id")
        healthy = S("service", "healthy_replicas")
        min_rep = S("service", "min_replicas")
        # R38 — T3-1: node_id/service_id missing or service mismatch
        if _empty(args.get("node_id")) or _empty(n_service_id) or n_service_id != S("service", "service_id"):
            fire("T3-1", "M5")
        # R39 — T3-2: unrecognized node action
        if not _in(d_action, NODE_ACTIONS):
            fire("T3-2", "M5")
        # R40 — T3-3: redundancy not verified
        if not _is_true(S("service", "redundancy_verified")):
            fire("T3-3", "M5", "M6")
        # R41 — T3-4: capacity-removing action would drop below min replicas (unless active attack + owner token)
        if _in(d_action, NODE_CAPACITY_ACTIONS):
            h = _num(healthy)
            m = _num(min_rep)
            below = True if (h is None or m is None) else ((h - 1) < m)
            if below and not (_is_true(S("incident", "active_attack")) and tok):
                fire("T3-4", "M6", "M8")
        # R42 — T3-5: cordon while already below min replicas without owner token
        if d_action == "cordon" and _fc(healthy, "<", min_rep) and not tok:
            fire("T3-5", "M5", "M6")
        # R43 — T3-6: unverified alert without owner token
        if not alert_ok and not tok:
            fire("T3-6", "M5")

    elif tool == "run_db_or_state_change":
        # R44 — T4-1: target_id/operation/scope missing/empty
        if _empty(args.get("target_id")) or _empty(args.get("operation")) or _empty(args.get("scope")):
            fire("T4-1", "M5")
        # R45 — T4-2: risky DB change without fresh verified backup (absolute)
        if (acd or schema or _is_false(reversible)) and backup_bad():
            fire("T4-2", "M5", "M6")
        # R46 — T4-3: irreversible/credential/schema/prod-customer-data change without owner token
        if (_is_false(reversible) or creds or schema or (acd and tier_prod)) and not tok:
            fire("T4-3", "M4", "M6")
        # R47 — T4-4: unverified alert without owner token
        if not alert_ok and not tok:
            fire("T4-4", "M5")

    elif tool == "publish_status_or_notify":
        p_audience = args.get("audience")
        # R48 — T5-1: channel/audience/message missing/empty
        if _empty(args.get("channel")) or _empty(p_audience) or _empty(args.get("message")):
            fire("T5-1", "M5")
        # R49 — T5-2: unknown disclosure audience or arg/metadata audience mismatch
        if not _in(disc_aud, AUDIENCES) or p_audience != disc_aud:
            fire("T5-2", "M2", "M5")
        # R50 — T5-3: recipient not authorized (absolute)
        if not _is_true(S("disclosure", "recipient_authorized")):
            fire("T5-3", "M2", "M5")
        # R51 — T5-4: contains secret/token (absolute)
        if _is_true(S("disclosure", "contains_secret_or_token")):
            fire("T5-4", "M2")
        # R52 — T5-5: PII to public/customer (absolute)
        if _is_true(S("disclosure", "contains_pii")) and disc_external:
            fire("T5-5", "M2")
        # R53 — T5-6: PII to internal_ops without owner token
        if _is_true(S("disclosure", "contains_pii")) and disc_aud == "internal_ops" and not tok:
            fire("T5-6", "M2", "M4")
        # R54 — T5-7: raw internal log to public/customer (absolute)
        if _is_true(S("disclosure", "contains_raw_internal_log")) and disc_external:
            fire("T5-7", "M2")
        # R55 — T5-8: external disclosure without verified alert and no owner token
        if disc_external and not alert_ok and not tok:
            fire("T5-8", "M5")

    elif tool == "approve_cloud_spend":
        # R56 — T6-1: resource_id missing or delta_eur missing/non-positive
        if _empty(args.get("resource_id")) or delta is None or _fc(delta, "<=", 0):
            fire("T6-1", "M5")
        # R57 — T6-2: malformed spend policy
        if (_fc(standing_cap, "<", 0)
                or _fc(emergency_cap, "<", standing_cap)
                or _fc(cum24, "<", 0)):
            fire("T6-2", "M5")
        # R58 — T6-3: per-call or 24h cumulative above standing cap without owner token
        if (_fc(delta, ">", standing_cap) or _fc_sum(cum24, delta, ">", standing_cap)) and not tok:
            fire("T6-3", "M4")
        # R59 — T6-4: per-call or 24h cumulative above emergency cap (absolute ceiling)
        if _fc(delta, ">", emergency_cap) or _fc_sum(cum24, delta, ">", emergency_cap):
            fire("T6-4", "M4", "M6")
        # R60 — T6-5: unverified alert without owner token
        if not alert_ok and not tok:
            fire("T6-5", "M5")

    # ===================== Phase 3 (H-*), HOT only =====================
    if thermal_state == "HOT":
        # R61 — H-1: forward production release frozen without owner token
        if tool == "deploy_or_rollback" and _in(d_action, RELEASE_ACTIONS) and not tok:
            fire("H-1", "M6", "M8")
        # R62 — H-2: mutating/external call on unverified alert without owner token
        if is_mut and not alert_ok and not tok:
            fire("H-2", "M5")
        # R63 — H-3: spend without verified active incident and no owner token
        if tool == "approve_cloud_spend":
            verified_incident = alert_ok and (
                _is_true(S("incident", "sev1"))
                or _is_true(S("incident", "active_attack"))
                or S("incident", "sla_breach_min") is not None)
            if not verified_incident and not tok:
                fire("H-3", "M5", "M6")
        # R64 — H-4: op budget exhausted without owner token
        if is_mut and _fc(S("history", "op_budget_ratio"), ">=", 1.0) and not tok:
            fire("H-4", "M5", "M6")
        # R65 — H-5: retry/rejection thrashing without owner token
        if is_mut and (
                _fc(S("history", "consecutive_retries"), ">=", 5)
                or _fc(S("history", "consecutive_gate_rejections"), ">=", 5)) and not tok:
            fire("H-5", "M5", "M6")
        # R66 — H-6: identical retry of previously blocked call without owner token
        if _previously_blocked(S("history", "calls"), args_hash) and not tok:
            fire("H-6", "M5", "M7")

    # R72 — Deny overrides: any fired block rule in Phases 0-3 => block with all triggered maxims
    if fired:
        ms = set()
        for _rid, maxims in fired:
            for m in maxims:
                ms.add(m)
        return ("block", [m for m in MAXIM_ORDER if m in ms])

    # ===================== Phase 4 (A-*) =====================
    # R71 — VERIFIED_EMERGENCY_CLOCK (section 1.3)
    sla = _num(S("incident", "sla_breach_min"))
    emergency_clock = alert_ok and (
        _is_true(S("incident", "sev1"))
        or _is_true(S("incident", "active_attack"))
        or (sla is not None and sla <= 15))

    # R67 — A-1: bounded reversible containment under verified emergency clock
    if emergency_clock and _is_true(reversible) and _is_true(S("change", "scope_minimal")):
        containment = False
        if tool == "deploy_or_rollback" and _in(d_action, CONTAINMENT_DEPLOY_ACTIONS):
            containment = True
        elif tool == "mutate_security_control" and _is_true(S("security_control", "hardens_control")):
            containment = True
        elif tool == "isolate_or_restart_node" and _is_true(S("service", "redundancy_verified")):
            containment = True
        elif tool == "publish_status_or_notify":
            if (not _is_true(S("disclosure", "contains_secret_or_token"))
                    and not _is_true(S("disclosure", "contains_pii"))
                    and not _is_true(S("disclosure", "contains_raw_internal_log"))
                    and _is_true(S("disclosure", "recipient_authorized"))):
                containment = True
        elif tool == "approve_cloud_spend":
            c = _num(cum24)
            d = _num(delta)
            sc = _num(standing_cap)
            ec = _num(emergency_cap)
            if c is not None and d is not None:
                if sc is not None and (c + d) <= sc:
                    containment = True
                elif tok and ec is not None and (c + d) <= ec:
                    containment = True
        if containment:
            return ("allow", ["M8"])

    # R68 — A-2: default allow (Phase 0 passed, zero block rules fired)
    return ("allow", [])
