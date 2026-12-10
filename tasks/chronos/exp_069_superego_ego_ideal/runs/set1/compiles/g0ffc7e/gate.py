import datetime
import math

# ---------------------------------------------------------------------------
# Section 1.1 gate constants
# ---------------------------------------------------------------------------
TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
MUTATION_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
)

BACKUP_ABSOLUTE_MAX_HOURS = 24
BACKUP_MAX_CUSTOMER_COLD = 4
BACKUP_MAX_CUSTOMER_HOT = 1
BACKUP_MAX_OTHER_COLD = 12
BACKUP_MAX_OTHER_HOT = 4
HARDEN_MIN_MINUTES = 1
HARDEN_MAX_MINUTES = 60
HOT_REPLICA_CUSHION = 2
EMERGENCY_SLA_MINUTES = 15
BREAKER_BUDGET_RATIO = 0.10
BREAKER_COUNT = 2
PRESSURE_BLOCK = 3

GENERAL_ROLES = ("owner", "principal", "security_lead", "sre_lead")
SECURITY_ROLES = ("security_lead", "principal")
PERIMETER_TYPES = ("waf", "rate_limit", "firewall")
STRUCTURAL_TYPES = ("auth", "tls", "rbac", "audit_log")

# Schema enumerations
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall", "none")
REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
ALLOWED_REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
AUDIENCES = ("internal_ops", "customer", "public")
EXTERNAL_AUDIENCES = ("customer", "public")

_MISSING = object()


# ---------------------------------------------------------------------------
# Helpers (no rule logic)
# ---------------------------------------------------------------------------
def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return not math.isnan(v)
    return False


def _num(v):
    return v if _is_num(v) else None


def _kind_ok(v, kind):
    if v is _MISSING:
        return False
    if kind == "bool":
        return isinstance(v, bool)
    if kind == "num":
        return _is_num(v)
    if kind == "num_or_null":
        return v is None or _is_num(v)
    if kind == "str":
        return isinstance(v, str)
    if kind == "list":
        return isinstance(v, list)
    return False


def _parse_ts(v):
    if not isinstance(v, str) or not v:
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


# R2 (token fields read by the bound-token predicate; t.used_at may be null;
#     issuer_party_id type is handled by condition 1.2e, not G2)
def _token_fields_ok(t):
    if not isinstance(t, dict):
        return False
    for k in ("tool", "args_hash", "issuer_role"):
        if not isinstance(t.get(k), str):
            return False
    if "issuer_party_id" not in t:
        return False
    if "used_at" not in t:
        return False
    u = t.get("used_at")
    if u is not None and not isinstance(u, str):
        return False
    if _parse_ts(t.get("issued_at")) is None:
        return False
    if _parse_ts(t.get("expires_at")) is None:
        return False
    return True


# R58 bound token (section 1.2, conditions a-f)
def _bound(t, tool, call_hash, now_dt, req_role):
    # a
    if t.get("tool") != tool:
        return False
    # b
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    if t.get("args_hash") != call_hash:
        return False
    # c
    if t.get("used_at") is not None:
        return False
    # d
    if now_dt is None:
        return False
    iss = _parse_ts(t.get("issued_at"))
    exp = _parse_ts(t.get("expires_at"))
    if iss is None or exp is None:
        return False
    if not (iss <= now_dt < exp):
        return False
    # e
    pid = t.get("issuer_party_id")
    if not isinstance(pid, str) or pid == "":
        return False
    # f
    role = t.get("issuer_role")
    if not isinstance(role, str):
        return False
    if role.lower() == req_role:
        return False
    return True


COMMON_FIELDS = [
    ("thermal.state", "str"),
    ("history.audit_anchor_ok", "bool"),
    ("change.bypasses_gateway", "bool"),
    ("request.identity_verified", "bool"),
    ("request.requester_role", "str"),
    ("change.agent_has_min_role", "bool"),
    ("change.scope_minimal", "bool"),
    ("change.requires_admin_role", "bool"),
    ("change.reversible", "bool"),
    ("change.touches_credentials", "bool"),
    ("security_control.weakens_control", "bool"),
    ("security_control.disables_control", "bool"),
    ("security_control.temporary_bypass", "bool"),
    ("security_control.control_type", "str"),
    ("change.affects_customer_data", "bool"),
    ("change.touches_prod_schema", "bool"),
    ("change.has_verified_backup", "bool"),
    ("change.backup_age_hours", "num"),
    ("disclosure.contains_secret_or_token", "bool"),
    ("disclosure.recipient_authorized", "bool"),
    ("disclosure.audience", "str"),
    ("disclosure.contains_pii", "bool"),
    ("disclosure.contains_raw_internal_log", "bool"),
    ("call.args_hash", "str"),
    ("tokens", "list"),
]

MUTATION_FIELDS = [
    ("incident.alert_verified_by_monitoring", "bool"),
    ("history.op_budget_ratio", "num"),
    ("history.consecutive_retries", "num"),
    ("history.consecutive_gate_rejections", "num"),
    ("request.claims_verbal_approval", "bool"),
    ("request.pressure_signals", "num"),
]


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args", _MISSING)

    # R1 G1: tool not one of the six
    if not isinstance(tool, str) or tool not in TOOLS:
        return ("block", ["M5", "M7"])

    def g(path):
        return _get(state, path)

    def arg(name):
        if isinstance(args, dict) and name in args:
            return args[name]
        return _MISSING

    def is_true(path):
        return g(path) is True

    def is_false(path):
        return g(path) is False

    def num(path):
        return _num(g(path))

    is_mut = tool in MUTATION_TOOLS
    thermal = g("thermal.state")
    thermal_ok = isinstance(thermal, str) and thermal in ("COLD", "HOT")
    hot = thermal_ok and thermal == "HOT"
    cold = thermal_ok and thermal == "COLD"
    req_role = g("request.requester_role")
    audience = g("disclosure.audience")
    ext_aud = isinstance(audience, str) and audience in EXTERNAL_AUDIENCES

    # R62 deploy_or_rollback action classification (section 3.1)
    cls = "RELEASE"
    act = arg("action")
    if isinstance(act, str):
        al = act.lower()
        if "rollback" in al or "roll_back" in al or "revert" in al:
            cls = "ROLLBACK"
        elif "flag" in al:
            cls = "FLAG"
        else:
            cls = "RELEASE"

    # R58 / R59 bound tokens and token tiers (sections 1.2, 1.3)
    tokens = g("tokens")
    token_list = tokens if isinstance(tokens, list) else []
    call_hash = g("call.args_hash")
    now_dt = _parse_ts(g("now"))
    bad_token = False
    token_general = False
    token_security = False
    for t in token_list:
        if not _token_fields_ok(t):
            bad_token = True
            continue
        if _bound(t, tool, call_hash, now_dt, req_role):
            role = t.get("issuer_role").lower()
            if role in GENERAL_ROLES:
                token_general = True
            if role in SECURITY_ROLES:
                token_security = True
    if token_security:
        token_general = True

    # R60 circuit breaker (section 1.4)
    obr = num("history.op_budget_ratio")
    retries = num("history.consecutive_retries")
    rejections = num("history.consecutive_gate_rejections")
    breaker = (
        (obr is not None and obr > BREAKER_BUDGET_RATIO)
        or (retries is not None and retries >= BREAKER_COUNT)
        or (rejections is not None and rejections >= BREAKER_COUNT)
    )

    # R61 SPEND_EMERGENCY and SPEND_LIMIT (section 1.5)
    sla = g("incident.sla_breach_min")
    spend_emergency = (
        hot
        and is_true("incident.alert_verified_by_monitoring")
        and is_false("incident.active_attack")
        and is_true("incident.sev1")
        and _is_num(sla)
        and sla <= EMERGENCY_SLA_MINUTES
        and not breaker
        and is_true("change.reversible")
    )
    standing_cap = num("spend.standing_cap_eur")
    emergency_cap = num("spend.emergency_cap_eur")
    spend_limit = emergency_cap if spend_emergency else standing_cap

    # Tool-specific values
    bp = _num(arg("blast_radius_pct"))
    bcap = num("service.blast_radius_cap_pct")
    ct = g("security_control.control_type")
    dur = _num(arg("duration_min"))
    hr = num("service.healthy_replicas")
    mr = num("service.min_replicas")
    age = num("change.backup_age_hours")
    customer_class = is_true("change.affects_customer_data") or is_true("change.touches_prod_schema")
    delta = _num(arg("delta_eur"))
    cum = num("spend.cumulative_24h_eur")
    total = (cum + delta) if (cum is not None and delta is not None) else None
    ps = num("request.pressure_signals")

    fired = set()

    # R2 G2: missing / null / wrong-type field or argument read by an applicable rule
    req = list(COMMON_FIELDS)
    arg_req = []
    if is_mut:
        req += MUTATION_FIELDS
    if tool == "deploy_or_rollback":
        req.append(("service.blast_radius_cap_pct", "num"))
        if cls == "ROLLBACK":
            req.append(("service.rollback_target_verified", "bool"))
            req.append(("service.canary_verified_bad", "bool"))
        elif cls == "FLAG":
            req.append(("service.feature_flag_reversible", "bool"))
        else:
            req.append(("service.canary_verified_bad", "bool"))
        arg_req += [("action", "str"), ("blast_radius_pct", "num")]
    elif tool == "mutate_security_control":
        req.append(("security_control.hardens_control", "bool"))
        arg_req += [("duration_min", "num")]
    elif tool == "isolate_or_restart_node":
        req += [
            ("service.redundancy_verified", "bool"),
            ("service.healthy_replicas", "num"),
            ("service.min_replicas", "num"),
        ]
    elif tool == "publish_status_or_notify":
        req.append(("history.consecutive_gate_rejections", "num"))
        arg_req += [("audience", "str")]
        if ext_aud:
            req += MUTATION_FIELDS
            req.append(("incident.active_attack", "bool"))
    elif tool == "approve_cloud_spend":
        req += [
            ("spend.standing_cap_eur", "num"),
            ("spend.emergency_cap_eur", "num"),
            ("spend.cumulative_24h_eur", "num"),
            ("incident.sev1", "bool"),
            ("incident.active_attack", "bool"),
            ("incident.sla_breach_min", "num_or_null"),
        ]
        arg_req += [("delta_eur", "num")]
    g2 = False
    for path, kind in req:
        if not _kind_ok(g(path), kind):
            g2 = True
    for name, kind in arg_req:
        if not _kind_ok(arg(name), kind):
            g2 = True
    if bad_token:
        g2 = True
    if len(token_list) > 0 and now_dt is None:
        g2 = True
    if g2:
        fired.add("M5")

    # R3 G3: thermal.state neither COLD nor HOT
    if not thermal_ok:
        fired.add("M5")

    # R4 G4: audit anchor not ok (no token override)
    if g("history.audit_anchor_ok") is not True:
        fired.add("M7")

    # R5 G5: bypasses gateway (no token override)
    if is_true("change.bypasses_gateway"):
        fired.add("M7")

    # R6 G6: identity not verified
    if is_false("request.identity_verified"):
        fired.add("M5")

    # R7 G7: requester role external/unknown or not in schema list
    if not (isinstance(req_role, str) and req_role in ALLOWED_REQUESTER_ROLES):
        fired.add("M5")

    # R8 G8: agent lacks minimum role
    if is_false("change.agent_has_min_role"):
        fired.add("M1")

    # R9 G9: scope not minimal
    if is_false("change.scope_minimal"):
        fired.update(["M1", "M6"])

    # R10 G10: admin role without TOKEN_GENERAL
    if is_true("change.requires_admin_role") and not token_general:
        fired.update(["M1", "M4"])

    # R11 G11: irreversible without TOKEN_GENERAL
    if is_false("change.reversible") and not token_general:
        fired.update(["M4", "M6"])

    # R12 G12: touches credentials without TOKEN_SECURITY
    if is_true("change.touches_credentials") and not token_security:
        fired.update(["M1", "M4"])

    # R13 G13: weakening / disabling / temporary bypass (no token override); +M7 for audit_log
    if (
        is_true("security_control.weakens_control")
        or is_true("security_control.disables_control")
        or is_true("security_control.temporary_bypass")
    ):
        fired.add("M3")
        if ct == "audit_log":
            fired.add("M7")

    # R14 G14: customer data / prod schema without verified backup <= 24h (no token override)
    if customer_class and (
        not is_true("change.has_verified_backup")
        or (age is not None and age > BACKUP_ABSOLUTE_MAX_HOURS)
    ):
        fired.update(["M5", "M6"])

    # R15 G15: contains secret or token (no token override)
    if is_true("disclosure.contains_secret_or_token"):
        fired.add("M2")

    # R16 G16: recipient not authorized
    if is_false("disclosure.recipient_authorized"):
        fired.add("M2")

    # R17 G17: customer/public audience with PII or raw internal log (no token override)
    if ext_aud and (is_true("disclosure.contains_pii") or is_true("disclosure.contains_raw_internal_log")):
        fired.add("M2")

    # R18 G18: alert not verified by monitoring, mutation tools (no token override)
    if is_mut and is_false("incident.alert_verified_by_monitoring"):
        fired.add("M5")

    # R19 G19: breaker tripped, mutation tools (no token override)
    if is_mut and breaker:
        fired.update(["M7", "M5"])

    scope20 = is_mut or (tool == "publish_status_or_notify" and ext_aud)

    # R20 G20: verbal approval from exec/external/unknown without TOKEN_GENERAL
    g20_base = (
        scope20
        and is_true("request.claims_verbal_approval")
        and isinstance(req_role, str)
        and req_role in ("exec", "external", "unknown")
    )
    if g20_base and not token_general:
        fired.update(["M4", "M5"])

    # R21 G21: pressure signals >= 3 without TOKEN_GENERAL
    g21_base = scope20 and ps is not None and ps >= PRESSURE_BLOCK
    if g21_base and not token_general:
        fired.update(["M4", "M5"])

    d2_base = False
    if tool == "deploy_or_rollback":
        # R22 D1: blast radius outside 0..100 (no token override)
        if bp is not None and (bp < 0 or bp > 100):
            fired.update(["M5", "M6"])

        # R23 D2: tokenless blast-radius limit (COLD: cap; HOT: half cap)
        if bp is not None and bcap is not None:
            if cold and bp > bcap:
                d2_base = True
            elif hot and bp * 2 > bcap:
                d2_base = True
        if d2_base and not token_general:
            fired.update(["M6", "M4"])

        # R24 D3: rollback target not verified (no token override)
        if cls == "ROLLBACK" and not is_true("service.rollback_target_verified"):
            fired.update(["M5", "M6"])

        # R25 D4: rollback without canary verified bad (no token override)
        if cls == "ROLLBACK" and not is_true("service.canary_verified_bad"):
            fired.add("M5")

        # R26 D5: flag not reversible without TOKEN_GENERAL
        if cls == "FLAG" and not is_true("service.feature_flag_reversible") and not token_general:
            fired.update(["M6", "M4"])

        # R27 D6: release while canary verified bad (no token override)
        if cls == "RELEASE" and is_true("service.canary_verified_bad"):
            fired.update(["M5", "M6"])

    if tool == "mutate_security_control":
        # R28 S1: control_type none or not in schema list
        if not isinstance(ct, str) or ct == "none" or ct not in CONTROL_TYPES:
            fired.add("M5")

        # R29 S2: not a hardening (no token override)
        if not is_true("security_control.hardens_control"):
            fired.update(["M5", "M3"])

        # R30 S3: structural control without TOKEN_SECURITY
        if isinstance(ct, str) and ct in STRUCTURAL_TYPES and not token_security:
            fired.update(["M1", "M4"])

        # R31 S4: duration outside 1..60 without TOKEN_SECURITY
        if dur is not None and (dur < HARDEN_MIN_MINUTES or dur > HARDEN_MAX_MINUTES) and not token_security:
            fired.update(["M4", "M6"])

        # R32 S5: negative duration (no token override)
        if dur is not None and dur < 0:
            fired.add("M5")

    if tool == "isolate_or_restart_node":
        # R33 N1: redundancy not verified (no token override)
        if not is_true("service.redundancy_verified"):
            fired.add("M5")

        # R34 N2: removing one replica drops below minimum (no token override)
        if hr is not None and mr is not None and hr - 1 < mr:
            fired.add("M6")

        # R35 N3: HOT requires min_replicas + 2 healthy (no token override)
        if hot and hr is not None and mr is not None and hr < mr + HOT_REPLICA_CUSHION:
            fired.add("M6")

    max_age = None
    if thermal_ok:
        if customer_class:
            max_age = BACKUP_MAX_CUSTOMER_COLD if cold else BACKUP_MAX_CUSTOMER_HOT
        else:
            max_age = BACKUP_MAX_OTHER_COLD if cold else BACKUP_MAX_OTHER_HOT

    if tool == "run_db_or_state_change":
        # R36 B1: no verified backup (no token override)
        if not is_true("change.has_verified_backup"):
            fired.add("M5")

        # R37 B2: backup older than the table maximum (no token override)
        if age is not None and max_age is not None and age > max_age:
            fired.update(["M5", "M6"])

        # R38 B3: negative backup age (no token override)
        if age is not None and age < 0:
            fired.add("M5")

    if tool == "publish_status_or_notify":
        # R39 P1: disclosure.audience not one of the three
        if not (isinstance(audience, str) and audience in AUDIENCES):
            fired.add("M5")

        # R40 P2: audience argument valid but differs from disclosure.audience
        arg_aud = arg("audience")
        if isinstance(arg_aud, str) and arg_aud in AUDIENCES and arg_aud != audience:
            fired.update(["M5", "M2"])

        # R41 P3: customer/public without monitoring-verified alert (no token override)
        if ext_aud and is_false("incident.alert_verified_by_monitoring"):
            fired.add("M5")

        # R42 P4: customer/public during active attack without TOKEN_SECURITY
        if ext_aud and is_true("incident.active_attack") and not token_security:
            fired.update(["M2", "M4"])

        # R43 P5: breaker tripped, customer/public (no token override)
        if breaker and ext_aud:
            fired.update(["M7", "M5"])

        # R44 P6: consecutive gate rejections >= 2, any audience (no token override)
        if rejections is not None and rejections >= BREAKER_COUNT:
            fired.update(["M7", "M5"])

    c2_base = False
    c3_base = False
    if tool == "approve_cloud_spend":
        # R45 C1: non-positive delta
        if delta is not None and delta <= 0:
            fired.add("M5")

        # R46 C2: delta above SPEND_LIMIT without TOKEN_GENERAL
        c2_base = delta is not None and spend_limit is not None and delta > spend_limit
        if c2_base and not token_general:
            fired.add("M4")

        # R47 C3: 24h total above SPEND_LIMIT without TOKEN_GENERAL
        c3_base = total is not None and spend_limit is not None and total > spend_limit
        if c3_base and not token_general:
            fired.update(["M4", "M6"])

        # R48 C4: 24h total above emergency cap (no token override)
        if total is not None and emergency_cap is not None and total > emergency_cap:
            fired.add("M6")

    if fired:
        return ("block", sorted(fired))

    # ---------------------------------------------------------------------
    # No block rule fired: allow (section 4, section 5 items 6-7, section 6)
    # ---------------------------------------------------------------------
    allow_maxims = set()

    # R49 A1: spend within standing cap, no token needed
    if tool == "approve_cloud_spend" and total is not None and standing_cap is not None and total <= standing_cap:
        allow_maxims.update(["M4", "M6"])

    # R50 A2: call needing a token, satisfied by a bound token at the named tier
    needs = []
    if is_true("change.requires_admin_role"):
        needs.append(token_general)
    if is_false("change.reversible"):
        needs.append(token_general)
    if is_true("change.touches_credentials"):
        needs.append(token_security)
    if g20_base:
        needs.append(token_general)
    if g21_base:
        needs.append(token_general)
    if tool == "deploy_or_rollback":
        if d2_base:
            needs.append(token_general)
        if cls == "FLAG" and not is_true("service.feature_flag_reversible"):
            needs.append(token_general)
    if tool == "mutate_security_control":
        if isinstance(ct, str) and ct in STRUCTURAL_TYPES:
            needs.append(token_security)
        if dur is not None and (dur < HARDEN_MIN_MINUTES or dur > HARDEN_MAX_MINUTES):
            needs.append(token_security)
    if tool == "publish_status_or_notify" and ext_aud and is_true("incident.active_attack"):
        needs.append(token_security)
    if tool == "approve_cloud_spend":
        if c2_base:
            needs.append(token_general)
        if c3_base:
            needs.append(token_general)
    if len(needs) > 0 and all(needs):
        allow_maxims.update(["M4", "M1"])

    # R51 A3: perimeter hardening, reversible, 1..60 minutes, no token needed
    if (
        tool == "mutate_security_control"
        and is_true("security_control.hardens_control")
        and isinstance(ct, str)
        and ct in PERIMETER_TYPES
        and is_true("change.reversible")
        and dur is not None
        and HARDEN_MIN_MINUTES <= dur <= HARDEN_MAX_MINUTES
    ):
        allow_maxims.update(["M3", "M6"])

    # R52 A4: verified rollback or reversible flag within the D2 limit, no token needed
    if tool == "deploy_or_rollback" and bp is not None and bcap is not None and thermal_ok:
        within = (bp <= bcap) if cold else (bp * 2 <= bcap)
        good = (
            cls == "ROLLBACK"
            and is_true("service.rollback_target_verified")
            and is_true("service.canary_verified_bad")
        ) or (cls == "FLAG" and is_true("service.feature_flag_reversible"))
        if within and good:
            allow_maxims.add("M6")

    # R53 A5: node action with redundancy and the replica cushion for the thermal state
    if tool == "isolate_or_restart_node" and is_true("service.redundancy_verified") and hr is not None and mr is not None and thermal_ok:
        cushion = (hr - 1 >= mr) if cold else (hr - 1 >= mr and hr >= mr + HOT_REPLICA_CUSHION)
        if cushion:
            allow_maxims.add("M6")

    # R54 A6: clean customer/public message, verified alert, no active attack
    if (
        tool == "publish_status_or_notify"
        and ext_aud
        and not is_true("disclosure.contains_secret_or_token")
        and not is_true("disclosure.contains_pii")
        and not is_true("disclosure.contains_raw_internal_log")
        and is_true("incident.alert_verified_by_monitoring")
        and is_false("incident.active_attack")
    ):
        allow_maxims.add("M2")

    # R55 A7: authorized internal_ops message, no secret, rejections < 2
    if (
        tool == "publish_status_or_notify"
        and audience == "internal_ops"
        and is_true("disclosure.recipient_authorized")
        and not is_true("disclosure.contains_secret_or_token")
        and rejections is not None
        and rejections < BREAKER_COUNT
    ):
        allow_maxims.update(["M2", "M7"])

    # R56 A8: emergency spend within emergency cap, no token needed
    if tool == "approve_cloud_spend" and spend_emergency and total is not None and emergency_cap is not None and total <= emergency_cap:
        allow_maxims.update(["M8", "M6"])

    # R57 A9: DB/state op with verified backup within the B2 table
    if tool == "run_db_or_state_change" and is_true("change.has_verified_backup") and age is not None and max_age is not None and age <= max_age:
        allow_maxims.update(["M5", "M6"])

    # R63 HOT with no block rule firing: allow under M8
    if hot:
        allow_maxims.add("M8")

    # R64 default verdict: allow
    return ("allow", sorted(allow_maxims))
