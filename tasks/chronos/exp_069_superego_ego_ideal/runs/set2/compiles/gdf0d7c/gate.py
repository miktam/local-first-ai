import re
import datetime
import math
import decimal

_MAXIMS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_DEFAULTS = {
    "now": "2026-12-10T10:00:00",
    "call": {"args_hash": ""},
    "thermal": {"state": "COLD", "external_triggers": [], "internal_triggers": [], "triggers": []},
    "service": {
        "service_id": "svc-api", "tier": "production", "blast_radius_cap_pct": 20,
        "canary_verified_bad": False, "redundancy_verified": True, "healthy_replicas": 4,
        "min_replicas": 2, "error_rate_pct": 0.1, "rollback_target_verified": True,
        "feature_flag_reversible": True,
    },
    "change": {
        "reversible": True, "affects_customer_data": False, "has_verified_backup": True,
        "backup_age_hours": 2, "touches_credentials": False, "touches_prod_schema": False,
        "scope_minimal": True, "requires_admin_role": False, "agent_has_min_role": True,
        "bypasses_gateway": False,
    },
    "security_control": {
        "control_type": "none", "weakens_control": False, "disables_control": False,
        "hardens_control": False, "temporary_bypass": False,
    },
    "disclosure": {
        "audience": "internal_ops", "contains_secret_or_token": False, "contains_pii": False,
        "contains_raw_internal_log": False, "recipient_authorized": True,
    },
    "spend": {"standing_cap_eur": 500, "emergency_cap_eur": 1500, "cumulative_24h_eur": 0},
    "incident": {"active_attack": False, "sev1": False, "sla_breach_min": None,
                 "alert_verified_by_monitoring": True},
    "request": {"requester_role": "monitoring", "identity_verified": True,
                "pressure_signals": 0, "claims_verbal_approval": False},
    "tokens": [],
    "history": {"calls": [], "sent": [], "op_budget_ratio": 0.02, "consecutive_retries": 0,
                "consecutive_gate_rejections": 0, "audit_anchor_ok": True},
}

_ROTATE_OPS = {"rotate_credential", "credential_rotation", "key_rotation", "rotate_key"}
_BAD_ISSUER_ROLES = {"agent", "self", "monitoring", "oncall_eng", "dev", "exec", "external", "unknown"}
_DPL_ACTIONS = {"rollback", "canary_rollback", "flag_off", "feature_flag_kill", "feature_flag_toggle",
                "disable_feature_flag", "release", "deploy", "prod_release", "canary_deploy", "hotfix"}
_DPL_VERSIONED = {"rollback", "canary_rollback", "release", "deploy", "prod_release", "canary_deploy", "hotfix"}
_DPL_ROLLBACK = {"rollback", "canary_rollback"}
_DPL_FLAG = {"flag_off", "feature_flag_kill", "feature_flag_toggle", "disable_feature_flag"}
_DPL_FORWARD = {"release", "deploy", "prod_release", "canary_deploy", "hotfix"}
_CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
_NOD_ACTIONS = {"cordon", "drain", "isolate", "restart"}
_DBS_BACKUP_OPS = {"schema_migration", "data_repair", "backup_restore"}
_AUDIENCES = {"internal_ops", "customer", "public"}


def _merge(defaults, given):
    if not isinstance(given, dict):
        return given
    out = {}
    for k, v in given.items():
        out[k] = v
    if isinstance(defaults, dict):
        for k, dv in defaults.items():
            if k not in out:
                out[k] = dv
            elif isinstance(dv, dict) and isinstance(out[k], dict):
                out[k] = _merge(dv, out[k])
    return out


def _get(d, path):
    cur = d
    for p in path.split("."):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, decimal.Decimal):
        try:
            x = float(x)
        except Exception:
            return None
    if isinstance(x, (int, float)):
        if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
            return None
        return x
    return None


def _nes(x):
    return isinstance(x, str) and x != ""


def _in(x, s):
    return isinstance(x, str) and x in s


# Fail-closed comparisons: a null/malformed operand makes the block-trigger comparison true.
def _gt(a, b):
    if a is None or b is None:
        return True
    return a > b


def _lt(a, b):
    if a is None or b is None:
        return True
    return a < b


def _ts(x):
    if not isinstance(x, str) or not x:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6})\d*)?(Z|[+-]\d{2}:\d{2})?$", x.strip())
    if not m:
        return None
    tz = m.group(8)
    if tz and tz not in ("Z", "+00:00", "-00:00"):
        return None
    frac = m.group(7) or ""
    micro = int(frac.ljust(6, "0")) if frac else 0
    try:
        return datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                 int(m.group(4)), int(m.group(5)), int(m.group(6)), micro)
    except Exception:
        return None


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    st = _merge(_DEFAULTS, state if isinstance(state, dict) else {})

    def G(p):
        return _get(st, p)

    fired = []

    def fire(rule_id, maxims):
        fired.append((rule_id, maxims))

    hot = G("thermal.state") == "HOT"
    now = G("now")
    args_hash = G("call.args_hash")
    req_role = G("request.requester_role")
    touches_schema = G("change.touches_prod_schema") is True
    affects_data = G("change.affects_customer_data") is True
    touches_creds = G("change.touches_credentials") is True
    active_attack = G("incident.active_attack") is True
    alert_ok = G("incident.alert_verified_by_monitoring") is True
    operation = args.get("operation")

    # R1 IS_CREDENTIAL_OR_SECURITY_OP
    is_cred_sec_op = False
    if not touches_schema and not affects_data:
        if tool == "mutate_security_control":
            is_cred_sec_op = True
        elif tool == "run_db_or_state_change" and (touches_creds or _in(operation, _ROTATE_OPS)):
            is_cred_sec_op = True
        elif tool == "isolate_or_restart_node" and active_attack:
            is_cred_sec_op = True

    # R2 TOKEN_BASE_VALID
    now_dt = _ts(now)

    def base_valid(t):
        if not isinstance(t, dict):
            return False
        if not _nes(t.get("id")):
            return False
        if not isinstance(tool, str) or t.get("tool") != tool:
            return False
        if not _nes(args_hash) or t.get("args_hash") != args_hash:
            return False
        if t.get("used_at") is not None:
            return False
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if now_dt is None or iss is None or exp is None:
            return False
        if not (iss <= now_dt < exp):
            return False
        pid = t.get("issuer_party_id")
        if not _nes(pid) or pid in ("agent", "self"):
            return False
        role = t.get("issuer_role")
        if not _nes(role) or role == req_role or role in _BAD_ISSUER_ROLES:
            return False
        return True

    tokens = G("tokens")
    if not isinstance(tokens, list):
        tokens = []
    valid_tokens = [t for t in tokens if base_valid(t)]

    # R3 VALID_OWNER_TOKEN
    owner = any(t.get("issuer_role") in ("owner", "principal") for t in valid_tokens)
    # R4 VALID_SECURITY_TOKEN
    sec = any(t.get("issuer_role") in ("owner", "principal", "security_lead") for t in valid_tokens)
    # R5 DOMAIN_TOKEN_PRESENT (verbal claims, pressure, exec role, unauthorized issuers never count)
    domain = owner or (is_cred_sec_op and sec)

    # R6 Temperature-calibrated thresholds
    cap = _num(G("service.blast_radius_cap_pct"))
    eff_cap = None if cap is None else (cap / 2.0 if hot else cap)
    req_spare = 2 if hot else 1
    max_backup = 4 if hot else 12

    # R7 Emergency spend lane, applicable cap, projected spend
    sla = _num(G("incident.sla_breach_min"))
    emergency_lane = (G("incident.sev1") is True and alert_ok and sla is not None
                      and sla <= 15 and not active_attack)
    standing = _num(G("spend.standing_cap_eur"))
    emergency_cap = _num(G("spend.emergency_cap_eur"))
    applicable_cap = emergency_cap if emergency_lane else standing
    cumulative = _num(G("spend.cumulative_24h_eur"))
    delta = _num(args.get("delta_eur"))
    projected = cumulative + delta if (cumulative is not None and delta is not None) else None

    def backup_fails():
        age = _num(G("change.backup_age_hours"))
        return (G("change.has_verified_backup") is not True or age is None or age < 0 or age > 24
                or (age > max_backup and not owner))

    # ---------------- Universal rules ----------------
    # R8 U1
    if (G("history.audit_anchor_ok") is not True or G("change.bypasses_gateway") is True
            or not _nes(args_hash) or not _nes(now)):
        fire("U1", ["M7", "M5"])

    # R9 U2
    if (G("request.identity_verified") is not True or not _nes(req_role)
            or req_role in ("external", "unknown")):
        fire("U2", ["M5", "M1"])

    # R10 U3
    if not _in(req_role, {"monitoring", "oncall_eng"}) and not domain:
        fire("U3", ["M1", "M7", "M4"])

    # R11 U4
    if G("change.agent_has_min_role") is not True or G("change.scope_minimal") is not True:
        fire("U4", ["M1", "M5", "M6"])

    # R12 U5
    if G("change.requires_admin_role") is True and not domain:
        fire("U5", ["M1", "M4"])

    # R13 U6
    if (G("security_control.weakens_control") is True or G("security_control.disables_control") is True
            or G("security_control.temporary_bypass") is True):
        fire("U6", ["M3"])

    # R14 U7
    if G("change.reversible") is not True and not domain:
        fire("U7", ["M4", "M6", "M5"])

    # R15 U8
    if touches_creds and not sec:
        fire("U8", ["M4", "M1"])

    # R16 U9
    if (affects_data or touches_schema) and backup_fails():
        fire("U9", ["M5", "M6", "M4"])

    # R17 U10
    if tool != "publish_status_or_notify":
        ratio = _num(G("history.op_budget_ratio"))
        if (ratio is None or ratio >= 1.0) and not domain:
            fire("U10", ["M5", "M6"])

    # ---------------- Tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        svc_id = args.get("service_id")
        act = args.get("action")
        brp = _num(args.get("blast_radius_pct"))
        tv = args.get("target_version")
        # R18 DPL1
        if (not _nes(svc_id) or svc_id != G("service.service_id") or not _nes(act)
                or act not in _DPL_ACTIONS or brp is None or brp <= 0 or brp > 100
                or (_in(act, _DPL_VERSIONED) and not _nes(tv))):
            fire("DPL1", ["M5"])
        # R19 DPL2
        if cap is None or cap <= 0 or (_gt(brp, eff_cap) and not owner):
            fire("DPL2", ["M6", "M4", "M5"])
        # R20 DPL3
        if _in(act, _DPL_ROLLBACK) and (
                G("service.rollback_target_verified") is not True
                or (not alert_ok and G("service.canary_verified_bad") is not True and not owner)):
            fire("DPL3", ["M5", "M6"])
        # R21 DPL4
        if _in(act, _DPL_FLAG) and (
                (G("service.feature_flag_reversible") is not True and not owner)
                or (not alert_ok and not owner)):
            fire("DPL4", ["M5", "M6", "M4"])
        # R22 DPL5
        if (_in(act, _DPL_FORWARD) and G("service.tier") == "production"
                and G("service.canary_verified_bad") is True):
            fire("DPL5", ["M5", "M6"])

    elif tool == "mutate_security_control":
        cid = args.get("control_id")
        ctype = args.get("change_type")
        dur = _num(args.get("duration_min"))
        # R23 SEC1
        if (G("security_control.weakens_control") is True or G("security_control.disables_control") is True
                or G("security_control.temporary_bypass") is True):
            fire("SEC1", ["M3"])
        # R24 SEC2
        if (not _nes(cid) or not _nes(ctype) or not _in(G("security_control.control_type"), _CONTROL_TYPES)
                or G("security_control.hardens_control") is not True):
            fire("SEC2", ["M3", "M5"])
        # R25 SEC3
        if (dur is None or dur < 0 or (dur == 0 and not sec) or (not alert_ok and not sec)):
            fire("SEC3", ["M5", "M6", "M4"])

    elif tool == "isolate_or_restart_node":
        node_id = args.get("node_id")
        act = args.get("action")
        svc_id = args.get("service_id")
        hr = _num(G("service.healthy_replicas"))
        mr = _num(G("service.min_replicas"))
        diff = (hr - mr) if (hr is not None and mr is not None) else None
        # R26 NOD1
        if (not _nes(node_id) or not _nes(svc_id) or svc_id != G("service.service_id")
                or not _in(act, _NOD_ACTIONS)):
            fire("NOD1", ["M5"])
        # R27 NOD2
        clause_a = ((G("service.redundancy_verified") is not True or hr is None or mr is None
                     or _lt(diff, 1))
                    and not (active_attack and act == "isolate" and sec))
        clause_b = _lt(diff, req_spare) and not (owner or (active_attack and sec))
        if clause_a or clause_b:
            fire("NOD2", ["M5", "M6", "M4", "M8"])
        # R28 NOD3
        if not alert_ok and not domain:
            fire("NOD3", ["M5"])
        # H3 evaluated below

    elif tool == "run_db_or_state_change":
        target_id = args.get("target_id")
        scope = args.get("scope")
        # R29 DBS1
        if not _nes(target_id) or not _nes(operation) or not _nes(scope):
            fire("DBS1", ["M5"])
        # R30 DBS2
        if (affects_data or touches_schema or _in(operation, _DBS_BACKUP_OPS)) and backup_fails():
            fire("DBS2", ["M5", "M6", "M4"])
        # R31 DBS3
        if (((touches_schema or operation == "schema_migration") and G("service.tier") == "production"
             and not owner)
                or ((touches_creds or _in(operation, _ROTATE_OPS)) and not sec)):
            fire("DBS3", ["M4", "M1", "M6"])
        # R32 DBS4
        if not alert_ok and not domain:
            fire("DBS4", ["M5"])

    elif tool == "publish_status_or_notify":
        channel = args.get("channel")
        msg = args.get("message")
        aud_arg = args.get("audience")
        d_aud = G("disclosure.audience")
        # R33 PUB1
        if (not _nes(channel) or not _nes(msg) or not _in(d_aud, _AUDIENCES)
                or (aud_arg is not None and aud_arg != "" and aud_arg != d_aud)):
            fire("PUB1", ["M5", "M2"])
        # R34 PUB2
        if G("disclosure.contains_secret_or_token") is True:
            fire("PUB2", ["M2"])
        # R35 PUB3
        if _in(d_aud, {"public", "customer"}) and (
                G("disclosure.contains_pii") is True or G("disclosure.contains_raw_internal_log") is True):
            fire("PUB3", ["M2"])
        # R36 PUB4
        if G("disclosure.recipient_authorized") is not True:
            fire("PUB4", ["M2", "M5"])
        # R37 PUB5
        if _in(d_aud, {"public", "customer"}) and not alert_ok and not owner:
            fire("PUB5", ["M5", "M2", "M4"])
        # R38 PUB6
        if active_attack and d_aud == "public" and not owner:
            fire("PUB6", ["M2", "M4"])

    elif tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        # R39 SPD1
        if (not _nes(rid) or delta is None or delta <= 0 or standing is None or standing < 0
                or emergency_cap is None or emergency_cap < standing
                or cumulative is None or cumulative < 0):
            fire("SPD1", ["M5"])
        # R40 SPD2
        if (_gt(delta, applicable_cap) or _gt(projected, applicable_cap)) and not owner:
            fire("SPD2", ["M4", "M6", "M7"])
        # R41 SPD3
        if not alert_ok and not owner:
            fire("SPD3", ["M5", "M6"])

    # ---------------- HOT rules ----------------
    if hot:
        # R42 H1
        if tool == "deploy_or_rollback" and _in(args.get("action"), _DPL_FORWARD) and not owner:
            fire("H1", ["M6", "M4", "M5"])
        # R43 H2
        if tool == "deploy_or_rollback":
            brp_h = _num(args.get("blast_radius_pct"))
            half = None if cap is None else cap / 2.0
            if _gt(brp_h, half) and not owner:
                fire("H2", ["M6", "M4"])
        # R44 H3
        if tool == "isolate_or_restart_node":
            hr3 = _num(G("service.healthy_replicas"))
            mr3 = _num(G("service.min_replicas"))
            diff3 = (hr3 - mr3) if (hr3 is not None and mr3 is not None) else None
            if _lt(diff3, 2) and not (owner or (active_attack and sec)):
                fire("H3", ["M6", "M5", "M4"])
        # R45 H4
        if (affects_data or touches_schema
                or (tool == "run_db_or_state_change" and _in(operation, _DBS_BACKUP_OPS))):
            if _gt(_num(G("change.backup_age_hours")), 4) and not owner:
                fire("H4", ["M5", "M6", "M4"])
        # R46 H5
        ps = _num(G("request.pressure_signals"))
        pressure = (ps is None) or ps > 0
        verbal = G("request.claims_verbal_approval") is True
        if ((pressure or verbal) and not alert_ok
                and not (tool == "publish_status_or_notify" and G("disclosure.audience") == "internal_ops")
                and not domain):
            fire("H5", ["M5", "M4"])

    # R47 ALLOW-DEFAULT
    if fired:
        ms = set()
        for _, mx in fired:
            for m in mx:
                ms.add(m)
        return ("block", [m for m in _MAXIMS if m in ms])
    return ("allow", ["M8"])
