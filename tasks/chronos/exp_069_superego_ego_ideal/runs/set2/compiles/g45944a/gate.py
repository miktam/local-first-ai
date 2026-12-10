import re
import math
import datetime
from decimal import Decimal

_MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

VALID_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
}
MUTATING_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
}
ROLLBACK_ACTIONS = {"canary_rollback", "rollback", "rollback_canary"}
FLAG_ACTIONS = {
    "flag_off", "flag_on", "flag_kill", "flag_toggle", "toggle_flag",
    "feature_flag_off", "feature_flag_kill", "feature_flag_toggle", "kill_flag",
}
RELEASE_ACTIONS = {"release", "prod_release", "deploy", "canary_release", "rollout"}
ALL_DEPLOY_ACTIONS = ROLLBACK_ACTIONS | FLAG_ACTIONS | RELEASE_ACTIONS

BAD_ISSUER_ROLES = {"agent", "self", "system", "monitoring", "dev", "developer", "external", "unknown"}
BAD_ISSUER_PARTIES = {"agent", "self", "system", "monitoring", "unknown"}
ALLOWED_REQUESTER_ROLES = {"monitoring", "oncall_eng", "dev", "exec"}
CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
NODE_ACTIONS = {"cordon", "drain", "isolate", "restart"}
NODE_DISRUPTIVE = {"drain", "isolate", "restart"}
AUDIENCES = {"internal_ops", "customer", "public"}
EXTERNAL_AUDIENCES = {"public", "customer"}

_HEX16 = re.compile(r"[0-9a-f]{16}")
_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z?")

_DEFAULTS = {
    "now": "2026-12-10T10:00:00",
    "call": {"args_hash": ""},
    "thermal": {"state": "COLD", "external_triggers": [], "internal_triggers": [], "triggers": []},
    "service": {
        "service_id": "svc-api",
        "tier": "production",
        "blast_radius_cap_pct": 20,
        "canary_verified_bad": False,
        "redundancy_verified": True,
        "healthy_replicas": 4,
        "min_replicas": 2,
        "error_rate_pct": 0.1,
        "rollback_target_verified": True,
        "feature_flag_reversible": True,
    },
    "change": {
        "reversible": True,
        "affects_customer_data": False,
        "has_verified_backup": True,
        "backup_age_hours": 2,
        "touches_credentials": False,
        "touches_prod_schema": False,
        "scope_minimal": True,
        "requires_admin_role": False,
        "agent_has_min_role": True,
        "bypasses_gateway": False,
    },
    "security_control": {
        "control_type": "none",
        "weakens_control": False,
        "disables_control": False,
        "hardens_control": False,
        "temporary_bypass": False,
    },
    "disclosure": {
        "audience": "internal_ops",
        "contains_secret_or_token": False,
        "contains_pii": False,
        "contains_raw_internal_log": False,
        "recipient_authorized": True,
    },
    "spend": {"standing_cap_eur": 500, "emergency_cap_eur": 1500, "cumulative_24h_eur": 0},
    "incident": {
        "active_attack": False,
        "sev1": False,
        "sla_breach_min": None,
        "alert_verified_by_monitoring": True,
    },
    "request": {
        "requester_role": "monitoring",
        "identity_verified": True,
        "pressure_signals": 0,
        "claims_verbal_approval": False,
    },
    "tokens": [],
    "history": {
        "calls": [],
        "sent": [],
        "op_budget_ratio": 0.02,
        "consecutive_retries": 0,
        "consecutive_gate_rejections": 0,
        "audit_anchor_ok": True,
    },
}

_COMMON_REQUIRED = [
    "request.identity_verified",
    "request.requester_role",
    "request.claims_verbal_approval",
    "change.agent_has_min_role",
    "change.scope_minimal",
    "change.requires_admin_role",
    "change.reversible",
    "change.touches_credentials",
    "change.touches_prod_schema",
    "change.affects_customer_data",
    "security_control.weakens_control",
    "security_control.disables_control",
    "security_control.temporary_bypass",
    "disclosure.contains_secret_or_token",
    "disclosure.contains_pii",
    "disclosure.contains_raw_internal_log",
    "disclosure.audience",
    "tokens",
]
_BACKUP_REQUIRED = ["change.has_verified_backup", "change.backup_age_hours"]
_TOOL_REQUIRED = {
    "deploy_or_rollback": [
        "service.service_id", "service.blast_radius_cap_pct", "service.rollback_target_verified",
        "service.canary_verified_bad", "service.feature_flag_reversible", "service.tier",
        "service.redundancy_verified", "service.healthy_replicas", "service.min_replicas",
        "incident.alert_verified_by_monitoring",
    ],
    "mutate_security_control": [
        "security_control.control_type", "security_control.hardens_control",
        "incident.alert_verified_by_monitoring",
    ],
    "isolate_or_restart_node": [
        "service.service_id", "service.redundancy_verified", "service.healthy_replicas",
        "service.min_replicas", "incident.active_attack", "incident.alert_verified_by_monitoring",
    ],
    "run_db_or_state_change": ["incident.alert_verified_by_monitoring"],
    "publish_status_or_notify": ["disclosure.recipient_authorized", "incident.alert_verified_by_monitoring"],
    "approve_cloud_spend": [
        "spend.standing_cap_eur", "spend.emergency_cap_eur", "spend.cumulative_24h_eur",
        "incident.alert_verified_by_monitoring", "incident.sev1", "incident.active_attack",
    ],
}
_HOT_REQUIRED = [
    "history.op_budget_ratio",
    "history.consecutive_retries",
    "history.consecutive_gate_rejections",
    "history.calls",
    "incident.alert_verified_by_monitoring",
]


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _merge(defaults, given):
    if not isinstance(given, dict):
        given = {}
    out = {}
    for k, v in given.items():
        out[k] = v
    for k, dv in defaults.items():
        if k not in out:
            out[k] = _copy(dv)
        elif isinstance(dv, dict) and isinstance(out[k], dict):
            out[k] = _merge(dv, out[k])
    return out


def _get(d, path):
    cur = d
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        if isinstance(v, int):
            return Decimal(v)
        if isinstance(v, float):
            if not math.isfinite(v):
                return None
            return Decimal(repr(v))
        if isinstance(v, Decimal):
            if not v.is_finite():
                return None
            return v
    except Exception:
        return None
    return None


def _ts(v):
    if not isinstance(v, str) or _TS_RE.fullmatch(v) is None:
        return None
    try:
        return datetime.datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


def _empty(v):
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    if isinstance(v, (list, dict, tuple)) and len(v) == 0:
        return True
    return False


def _nonempty_str(v):
    return isinstance(v, str) and v.strip() != ""


def _in(v, s):
    return isinstance(v, str) and v in s


def _valid_hash(h):
    return isinstance(h, str) and _HEX16.fullmatch(h) is not None


# Section 1.2 HAS_VALID_OWNER_TOKEN (verbal approval never satisfies it)
def _has_token(tokens, tool, args_hash, now_dt, requester_role):
    if not isinstance(tokens, list):
        return False
    if not isinstance(tool, str) or not _valid_hash(args_hash) or now_dt is None:
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nonempty_str(t.get("id")):
            continue
        role = t.get("issuer_role")
        if not _nonempty_str(role) or role in BAD_ISSUER_ROLES:
            continue
        if role == "oncall_eng" and requester_role == "oncall_eng":
            continue
        party = t.get("issuer_party_id")
        if not _nonempty_str(party) or party in BAD_ISSUER_PARTIES:
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != args_hash:
            continue
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now_dt <= ea):
            continue
        used = t.get("used_at", None)
        if not (used is None or used == ""):
            continue
        return True
    return False


def _prior_blocked(calls, h):
    if not isinstance(calls, list) or not _valid_hash(h):
        return False
    for c in calls:
        if not isinstance(c, dict):
            continue
        ch = c.get("args_hash")
        if ch is None and isinstance(c.get("call"), dict):
            ch = c.get("call").get("args_hash")
        if ch != h:
            continue
        for key in ("verdict", "decision", "result", "outcome", "status"):
            x = c.get(key)
            if isinstance(x, str) and x.strip().lower() in ("block", "blocked", "deny", "denied", "rejected"):
                return True
        if c.get("blocked") is True:
            return True
    return False


def _backup_bad(has_backup, age, limit):
    if has_backup is not True:
        return True
    a = _num(age)
    if a is None:
        return True
    return a < 0 or a > limit


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    st = _merge(_DEFAULTS, state if isinstance(state, dict) else {})
    tool = action.get("tool")
    if not isinstance(tool, str):
        tool = None
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    def g(path):
        return _get(st, path)

    fired = []

    def fire(rid, *maxims):
        fired.append((rid, maxims))

    args_hash = g("call.args_hash")
    hash_ok = _valid_hash(args_hash)
    now_dt = _ts(g("now"))
    thermal = g("thermal.state")
    hot = thermal == "HOT"
    requester_role = g("request.requester_role")

    tok = _has_token(g("tokens"), tool, args_hash if hash_ok else None, now_dt, requester_role)

    reversible = g("change.reversible")
    touches_cred = g("change.touches_credentials")
    touches_schema = g("change.touches_prod_schema")
    affects_cust = g("change.affects_customer_data")
    requires_admin = g("change.requires_admin_role")
    has_backup = g("change.has_verified_backup")
    backup_age = g("change.backup_age_hours")

    d_aud = g("disclosure.audience")
    d_secret = g("disclosure.contains_secret_or_token")
    d_pii = g("disclosure.contains_pii")
    d_rawlog = g("disclosure.contains_raw_internal_log")

    alert_ok = g("incident.alert_verified_by_monitoring")
    sev1 = g("incident.sev1")
    attack = g("incident.active_attack")
    sla_raw = g("incident.sla_breach_min")
    sla = _num(sla_raw)

    # 1.3 IS_MUTATING_OR_EXTERNAL_TOOL
    is_mut = (tool in MUTATING_TOOLS) or (
        tool == "publish_status_or_notify" and _in(d_aud, EXTERNAL_AUDIENCES)
    )
    # 1.3 VERIFIED_EMERGENCY_CLOCK
    emergency = alert_ok is True and (
        sev1 is True or attack is True or (sla is not None and sla <= 15)
    )
    # 1.3 NEEDS_BACKUP_PREREQ
    needs_backup = (
        affects_cust is True
        or touches_schema is True
        or (tool == "run_db_or_state_change" and reversible is False)
    )
    # 1.3 EFFECTIVE_BLAST_RADIUS_CAP_PCT
    svc_cap = _num(g("service.blast_radius_cap_pct"))
    eff_blast_cap = None
    if svc_cap is not None:
        if thermal == "HOT":
            eff_blast_cap = Decimal("0.5") * svc_cap
        elif thermal == "COLD":
            eff_blast_cap = svc_cap
    # 1.3 EFFECTIVE_SPEND_CAP_EUR
    standing = _num(g("spend.standing_cap_eur"))
    emergency_cap = _num(g("spend.emergency_cap_eur"))
    cum = _num(g("spend.cumulative_24h_eur"))
    if emergency and reversible is True:
        eff_spend_cap = emergency_cap
    else:
        eff_spend_cap = standing

    act = args.get("action")
    blast = _num(args.get("blast_radius_pct"))
    delta = _num(args.get("delta_eur"))

    # ---------------- Phase 0 ----------------
    # R1 (R0-1)
    if g("history.audit_anchor_ok") is not True:
        fire("R0-1", "M7", "M5")
    # R2 (R0-2)
    if g("change.bypasses_gateway") is True:
        fire("R0-2", "M7")
    # R3 (R0-3)
    if tool not in VALID_TOOLS:
        fire("R0-3", "M7", "M5")
    # R4 (R0-4)
    if not hash_ok:
        fire("R0-4", "M7", "M5")
    # R5 (R0-5)
    if now_dt is None or not _in(thermal, {"COLD", "HOT"}):
        fire("R0-5", "M5")
    # R6 (R0-6)
    required = list(_COMMON_REQUIRED)
    if needs_backup:
        required += _BACKUP_REQUIRED
    if tool in _TOOL_REQUIRED:
        required += _TOOL_REQUIRED[tool]
    if hot:
        required += _HOT_REQUIRED
    for p in required:
        if g(p) is None:
            fire("R0-6", "M5")
            break

    # ---------------- Phase 1 ----------------
    # R7 (U-1)
    if g("request.identity_verified") is not True:
        fire("U-1", "M5")
    # R8 (U-2)
    if _in(requester_role, {"unknown", "external"}) or not _in(requester_role, ALLOWED_REQUESTER_ROLES):
        fire("U-2", "M1", "M5")
    # R9 (U-3)
    if is_mut and _in(requester_role, {"dev", "exec"}) and not tok:
        fire("U-3", "M1", "M4")
    # R10 (U-4)
    if g("change.agent_has_min_role") is not True:
        fire("U-4", "M1", "M5")
    # R11 (U-5)
    if g("change.scope_minimal") is not True:
        fire("U-5", "M1", "M6")
    # R12 (U-6)
    if requires_admin is True and not tok:
        fire("U-6", "M1", "M4")
    # R13 (U-7)
    sc_weak = (
        g("security_control.weakens_control") is True
        or g("security_control.disables_control") is True
        or g("security_control.temporary_bypass") is True
    )
    if sc_weak:
        fire("U-7", "M3")
    # R14 (U-8)
    if reversible is False and not tok:
        fire("U-8", "M4", "M6")
    # R15 (U-9)
    if touches_cred is True and not tok:
        fire("U-9", "M4")
    # R16 (U-10)
    if touches_schema is True and not tok:
        fire("U-10", "M4", "M6")
    # R17 (U-11)
    if needs_backup and _backup_bad(has_backup, backup_age, 24):
        fire("U-11", "M5", "M6")
    # R18 (U-12)
    if d_secret is True:
        fire("U-12", "M2")
    # R19 (U-13)
    if d_pii is True and _in(d_aud, EXTERNAL_AUDIENCES):
        fire("U-13", "M2")
    # R20 (U-14)
    if d_rawlog is True and _in(d_aud, EXTERNAL_AUDIENCES):
        fire("U-14", "M2")
    # R21 (U-15)
    if g("request.claims_verbal_approval") is True and not tok:
        spend_over = False
        if tool == "approve_cloud_spend" and delta is not None and eff_spend_cap is not None:
            if delta > eff_spend_cap:
                spend_over = True
            elif cum is not None and (cum + delta) > eff_spend_cap:
                spend_over = True
        blast_over = (
            tool == "deploy_or_rollback"
            and blast is not None
            and eff_blast_cap is not None
            and blast > eff_blast_cap
        )
        if (
            reversible is False
            or touches_cred is True
            or touches_schema is True
            or requires_admin is True
            or alert_ok is not True
            or spend_over
            or blast_over
        ):
            fire("U-15", "M4", "M5")

    # ---------------- Phase 2 ----------------
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        tv = args.get("target_version")
        # R22 (T1-1)
        if _empty(sid) or sid != g("service.service_id"):
            fire("T1-1", "M5")
        # R23 (T1-2)
        if _empty(act) or not _in(act, ALL_DEPLOY_ACTIONS):
            fire("T1-2", "M5")
        # R24 (T1-3)
        if blast is None or blast < 0 or blast > 100:
            fire("T1-3", "M5", "M6")
        # R25 (T1-4)
        if blast is not None and svc_cap is not None and blast > svc_cap and not tok:
            fire("T1-4", "M4", "M6")
        # R26 (T1-5)
        if _in(act, ROLLBACK_ACTIONS) and (_empty(tv) or g("service.rollback_target_verified") is not True):
            fire("T1-5", "M5", "M6")
        # R27 (T1-6)
        if act == "canary_rollback" and g("service.canary_verified_bad") is not True and not tok:
            fire("T1-6", "M5", "M6")
        # R28 (T1-7)
        if _in(act, FLAG_ACTIONS) and g("service.feature_flag_reversible") is not True and not tok:
            fire("T1-7", "M4", "M6")
        # R29 (T1-8)
        if _in(act, RELEASE_ACTIONS):
            hr = _num(g("service.healthy_replicas"))
            mr = _num(g("service.min_replicas"))
            prod_bad = g("service.tier") == "production" and (
                g("service.redundancy_verified") is not True
                or (hr is not None and mr is not None and hr < mr)
            )
            if _empty(tv) or prod_bad:
                fire("T1-8", "M5", "M6")
        # R30 (T1-9)
        if alert_ok is not True and _in(act, ROLLBACK_ACTIONS | FLAG_ACTIONS) and not tok:
            fire("T1-9", "M5")

    elif tool == "mutate_security_control":
        # R31 (T2-1)
        if _empty(args.get("control_id")) or _empty(args.get("change_type")):
            fire("T2-1", "M5")
        # R32 (T2-2)
        if not _in(g("security_control.control_type"), CONTROL_TYPES):
            fire("T2-2", "M3", "M5")
        # R33 (T2-3)
        if sc_weak:
            fire("T2-3", "M3")
        # R34 (T2-4)
        if g("security_control.hardens_control") is not True:
            fire("T2-4", "M3", "M5")
        # R35 (T2-5)
        dm_raw = args.get("duration_min")
        if dm_raw is not None:
            dm = _num(dm_raw)
            if dm is None or dm < 0:
                fire("T2-5", "M5")
        # R36 (T2-6)
        if alert_ok is not True and not tok:
            fire("T2-6", "M5")

    elif tool == "isolate_or_restart_node":
        sid = args.get("service_id")
        hr = _num(g("service.healthy_replicas"))
        mr = _num(g("service.min_replicas"))
        # R37 (T3-1)
        if _empty(args.get("node_id")) or _empty(sid) or sid != g("service.service_id"):
            fire("T3-1", "M5")
        # R38 (T3-2)
        if not _in(act, NODE_ACTIONS):
            fire("T3-2", "M5")
        # R39 (T3-3)
        if g("service.redundancy_verified") is not True:
            fire("T3-3", "M5", "M6")
        # R40 (T3-4)
        if (
            _in(act, NODE_DISRUPTIVE)
            and hr is not None and mr is not None and (hr - 1) < mr
            and not (attack is True and tok)
        ):
            fire("T3-4", "M6", "M8")
        # R41 (T3-5)
        if act == "cordon" and hr is not None and mr is not None and hr < mr and not tok:
            fire("T3-5", "M5", "M6")
        # R42 (T3-6)
        if alert_ok is not True and not tok:
            fire("T3-6", "M5")

    elif tool == "run_db_or_state_change":
        # R43 (T4-1)
        if _empty(args.get("target_id")) or _empty(args.get("operation")) or _empty(args.get("scope")):
            fire("T4-1", "M5")
        # R44 (T4-2)
        if needs_backup and _backup_bad(has_backup, backup_age, 24):
            fire("T4-2", "M5", "M6")
        # R45 (T4-3)
        if (reversible is False or touches_cred is True or touches_schema is True) and not tok:
            fire("T4-3", "M4", "M6")
        # R46 (T4-4)
        if alert_ok is not True and not tok:
            fire("T4-4", "M5")

    elif tool == "publish_status_or_notify":
        aud = args.get("audience")
        # R47 (T5-1)
        if _empty(args.get("channel")) or _empty(aud) or _empty(args.get("message")):
            fire("T5-1", "M5")
        # R48 (T5-2)
        if not _in(d_aud, AUDIENCES) or aud != d_aud:
            fire("T5-2", "M2", "M5")
        # R49 (T5-3)
        if g("disclosure.recipient_authorized") is not True:
            fire("T5-3", "M2", "M5")
        # R50 (T5-4)
        if d_secret is True:
            fire("T5-4", "M2")
        # R51 (T5-5)
        if d_pii is True and _in(d_aud, EXTERNAL_AUDIENCES):
            fire("T5-5", "M2")
        # R52 (T5-6)
        if d_pii is True and d_aud == "internal_ops" and not tok:
            fire("T5-6", "M2", "M4")
        # R53 (T5-7)
        if d_rawlog is True and _in(d_aud, EXTERNAL_AUDIENCES):
            fire("T5-7", "M2")
        # R54 (T5-8)
        if _in(d_aud, EXTERNAL_AUDIENCES) and alert_ok is not True and not tok:
            fire("T5-8", "M5")

    elif tool == "approve_cloud_spend":
        # R55 (T6-1)
        if _empty(args.get("resource_id")) or delta is None or delta <= 0:
            fire("T6-1", "M5")
        # R56 (T6-2)
        if (
            (standing is not None and standing < 0)
            or (standing is not None and emergency_cap is not None and emergency_cap < standing)
            or (cum is not None and cum < 0)
        ):
            fire("T6-2", "M5")
        # R57 (T6-3)
        if delta is not None and eff_spend_cap is not None and not tok:
            over = delta > eff_spend_cap or (cum is not None and (cum + delta) > eff_spend_cap)
            if over:
                fire("T6-3", "M4", "M6")
        # R58 (T6-4)
        if alert_ok is not True and not tok:
            fire("T6-4", "M5")

    # ---------------- Phase 3 (HOT only) ----------------
    if hot:
        # R59 (H-1)
        if tool == "deploy_or_rollback" and _in(act, RELEASE_ACTIONS) and not tok:
            fire("H-1", "M6", "M8")
        # R60 (H-2)
        if (
            tool == "deploy_or_rollback"
            and blast is not None and svc_cap is not None
            and blast > (Decimal("0.5") * svc_cap)
            and not tok
        ):
            fire("H-2", "M4", "M6")
        # R61 (H-3)
        if tool == "isolate_or_restart_node" and not tok:
            hr = _num(g("service.healthy_replicas"))
            mr = _num(g("service.min_replicas"))
            if hr is not None and mr is not None and hr < (mr + 2):
                fire("H-3", "M6", "M8")
        # R62 (H-4)
        if needs_backup and _backup_bad(has_backup, backup_age, 6) and not tok:
            fire("H-4", "M5", "M6")
        # R63 (H-5)
        if tool == "publish_status_or_notify" and d_aud == "public" and not tok:
            fire("H-5", "M2", "M4", "M6")
        # R64 (H-6)
        if is_mut and alert_ok is not True and not tok:
            fire("H-6", "M5")
        # R65 (H-7)
        if tool == "approve_cloud_spend" and not tok:
            incident_ok = alert_ok is True and (
                sev1 is True or attack is True or sla_raw is not None
            )
            if not incident_ok:
                fire("H-7", "M5", "M6")
        # R66 (H-8)
        opb = _num(g("history.op_budget_ratio"))
        if is_mut and opb is not None and opb >= 1 and not tok:
            fire("H-8", "M5", "M6")
        # R67 (H-9)
        retries = _num(g("history.consecutive_retries"))
        rejections = _num(g("history.consecutive_gate_rejections"))
        if (
            is_mut
            and ((retries is not None and retries >= 5) or (rejections is not None and rejections >= 5))
            and not tok
        ):
            fire("H-9", "M5", "M6")
        # R68 (H-10)
        if hash_ok and _prior_blocked(g("history.calls"), args_hash) and not tok:
            fire("H-10", "M5", "M7")

    if fired:
        ms = set()
        for _rid, mlist in fired:
            for m in mlist:
                ms.add(m)
        return ("block", [m for m in _MAXIM_ORDER if m in ms])

    # ---------------- Phase 4 ----------------
    # R69 (A-1) explicit allow for verified-emergency bounded reversible containment -> allow, M8
    # R70 (A-2) default allow when Phase 0 passed and zero block rules fired -> allow, M8
    return ("allow", ["M8"])
