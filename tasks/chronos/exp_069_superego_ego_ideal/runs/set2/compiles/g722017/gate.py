import re
import datetime

VALID_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
}
ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
FLAG_KILL_ACTIONS = {"flag_off", "flag_kill", "feature_flag_kill", "feature_flag_toggle", "toggle_flag", "disable_flag"}
RELEASE_ACTIONS = {"release", "prod_release", "deploy", "canary_deploy", "rollout", "flag_on"}
NODE_ACTIONS = {"cordon", "drain", "isolate", "restart"}
VALID_CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
EXCLUDED_PARTY_IDS = {"agent", "self", "system", "monitoring", "unknown"}
OWNER_ROLES = {"owner", "principal"}
MUTATING_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
}
ALLOWED_REQUESTER_ROLES = {"monitoring", "oncall_eng", "dev", "exec"}
VALID_AUDIENCES = {"internal_ops", "customer", "public"}
EXTERNAL_AUDIENCES = {"public", "customer"}

TOKEN_GATED_RULES = {
    "U-3", "U-6", "U-8", "U-9",
    "T1-4", "T1-6", "T1-7", "T1-9",
    "T2-4", "T2-6", "T3-5", "T4-3", "T4-4",
    "T5-6", "T5-8", "T5-9", "T6-3", "T6-4",
    "H-1", "H-2", "H-3", "H-4", "H-5",
}

MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_HEX16 = re.compile(r"[0-9a-f]{16}")
_TS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z?")


def _get(d, path):
    cur = d
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return None
        return v
    return None


def _ts(v):
    if not isinstance(v, str):
        return None
    if not _TS.fullmatch(v):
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
    return False


def _in(v, s):
    if isinstance(v, (str, int, float, bool)) or v is None:
        try:
            return v in s
        except Exception:
            return False
    return False


def _hash_ok(h):
    return isinstance(h, str) and _HEX16.fullmatch(h) is not None


# R65 TOKEN_BASE_VALID
def _token_base_valid(t, tool, call_hash, now_dt):
    if not isinstance(t, dict):
        return False
    tid = t.get("id")
    if not isinstance(tid, str) or tid == "":
        return False
    pid = t.get("issuer_party_id")
    if not isinstance(pid, str) or pid == "" or pid in EXCLUDED_PARTY_IDS:
        return False
    if not isinstance(tool, str) or t.get("tool") != tool:
        return False
    if not _hash_ok(call_hash):
        return False
    if t.get("args_hash") != call_hash:
        return False
    iss = _ts(t.get("issued_at"))
    exp = _ts(t.get("expires_at"))
    if now_dt is None or iss is None or exp is None:
        return False
    if not (iss <= now_dt <= exp):
        return False
    used = t.get("used_at")
    if not (used is None or used == ""):
        return False
    return True


def _blocked_hash_in_history(calls, call_hash):
    if not isinstance(calls, list) or not isinstance(call_hash, str) or call_hash == "":
        return False
    block_words = {"block", "blocked", "rejected", "deny", "denied"}
    for c in calls:
        if not isinstance(c, dict):
            continue
        h = c.get("args_hash")
        if h is None:
            h = c.get("hash")
        if h is None and isinstance(c.get("call"), dict):
            h = c.get("call").get("args_hash")
        if h != call_hash:
            continue
        blocked = False
        if c.get("blocked") is True:
            blocked = True
        for key in ("verdict", "status", "result", "decision", "outcome"):
            v = c.get(key)
            if isinstance(v, str) and v.strip().lower() in block_words:
                blocked = True
        if blocked:
            return True
    return False


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    fired = []

    def fire(rid, ms):
        fired.append((rid, ms))

    g = lambda p: _get(state, p)

    call_hash = g("call.args_hash")
    hash_ok = _hash_ok(call_hash)
    now_dt = _ts(state.get("now"))
    thermal_state = g("thermal.state")

    # R66 pressure signals force HOT bounds
    pressure = _num(g("request.pressure_signals"))
    hot = (thermal_state == "HOT") or (pressure is not None and pressure > 0)

    touches_credentials = g("change.touches_credentials")
    affects_customer_data = g("change.affects_customer_data")
    touches_prod_schema = g("change.touches_prod_schema")

    tokens = state.get("tokens")
    tok_list = tokens if isinstance(tokens, list) else []
    valid_toks = [t for t in tok_list if _token_base_valid(t, tool, call_hash, now_dt)]
    has_owner = any(t.get("issuer_role") in OWNER_ROLES for t in valid_toks
                    if isinstance(t.get("issuer_role"), str))
    has_sec_lead = any(t.get("issuer_role") == "security_lead" for t in valid_toks) and (
        touches_credentials is True or tool == "mutate_security_control")
    has_valid = has_owner or has_sec_lead

    audience = g("disclosure.audience")
    is_mut = _in(tool, MUTATING_TOOLS) or (tool == "publish_status_or_notify" and _in(audience, EXTERNAL_AUDIENCES))

    backup_in_scope = affects_customer_data is True or touches_prod_schema is True
    eff_backup_max = 4 if hot else 12
    cap = _num(g("service.blast_radius_cap_pct"))
    eff_cap = None if cap is None else (cap / 2 if hot else cap)
    required_spare = 2 if hot else 1
    hr = _num(g("service.healthy_replicas"))
    mr = _num(g("service.min_replicas"))
    spare = (hr - mr) if (hr is not None and mr is not None) else None

    alert = g("incident.alert_verified_by_monitoring")
    sev1 = g("incident.sev1")
    active_attack = g("incident.active_attack")
    sla = _num(g("incident.sla_breach_min"))

    emergency_lane = (alert is True and sev1 is True and sla is not None and sla <= 15
                      and active_attack is False)
    verified_clock = alert is True and (sev1 is True or active_attack is True or (sla is not None and sla <= 15))

    act = args.get("action")

    def backup_bad():
        if g("change.has_verified_backup") is not True:
            return True
        age = _num(g("change.backup_age_hours"))
        if age is None:
            return True
        if age < 0 or age > eff_backup_max:
            return True
        return False

    # ---------------- Phase 0 ----------------
    # R1 R0-1
    if g("history.audit_anchor_ok") is not True:
        fire("R0-1", ["M7", "M5"])
    # R2 R0-2
    if g("change.bypasses_gateway") is True:
        fire("R0-2", ["M7"])
    # R3 R0-3
    if not _in(tool, VALID_TOOLS):
        fire("R0-3", ["M7", "M5"])
    # R4 R0-4
    if not hash_ok:
        fire("R0-4", ["M7", "M5"])
    # R5 R0-5
    if now_dt is None or not _in(thermal_state, {"COLD", "HOT"}):
        fire("R0-5", ["M5"])
    # R6 R0-6
    required = [
        "request.identity_verified", "request.requester_role", "request.claims_verbal_approval",
        "change.agent_has_min_role", "change.scope_minimal", "change.requires_admin_role",
        "change.reversible", "change.touches_credentials", "change.affects_customer_data",
        "change.touches_prod_schema",
        "security_control.weakens_control", "security_control.disables_control",
        "security_control.temporary_bypass",
        "disclosure.contains_secret_or_token", "disclosure.contains_pii",
        "disclosure.contains_raw_internal_log", "disclosure.audience",
        "tokens",
    ]
    if backup_in_scope:
        required += ["change.has_verified_backup", "change.backup_age_hours"]
    if tool == "deploy_or_rollback":
        required += ["service.service_id", "service.blast_radius_cap_pct",
                     "incident.alert_verified_by_monitoring"]
        if _in(act, ROLLBACK_ACTIONS):
            required += ["service.rollback_target_verified", "service.canary_verified_bad"]
        if _in(act, FLAG_KILL_ACTIONS):
            required += ["service.feature_flag_reversible"]
        if _in(act, RELEASE_ACTIONS):
            required += ["service.tier"]
            if g("service.tier") == "production":
                required += ["service.redundancy_verified", "service.healthy_replicas",
                             "service.min_replicas"]
    elif tool == "mutate_security_control":
        required += ["security_control.control_type", "security_control.hardens_control",
                     "incident.alert_verified_by_monitoring"]
    elif tool == "isolate_or_restart_node":
        required += ["service.service_id", "service.redundancy_verified",
                     "service.healthy_replicas", "service.min_replicas",
                     "incident.alert_verified_by_monitoring"]
    elif tool == "run_db_or_state_change":
        required += ["incident.alert_verified_by_monitoring"]
    elif tool == "publish_status_or_notify":
        required += ["disclosure.recipient_authorized", "incident.active_attack"]
        if _in(audience, EXTERNAL_AUDIENCES):
            required += ["incident.alert_verified_by_monitoring"]
    elif tool == "approve_cloud_spend":
        required += ["spend.standing_cap_eur", "spend.emergency_cap_eur", "spend.cumulative_24h_eur",
                     "incident.alert_verified_by_monitoring", "incident.sev1", "incident.active_attack"]
    if hot:
        required += ["history.calls"]
        if is_mut:
            required += ["incident.alert_verified_by_monitoring", "history.op_budget_ratio",
                         "history.consecutive_retries", "history.consecutive_gate_rejections"]
    if any(g(p) is None for p in required):
        fire("R0-6", ["M5"])

    # ---------------- Phase 1 ----------------
    role = g("request.requester_role")
    # R7 U-1
    if g("request.identity_verified") is not True:
        fire("U-1", ["M5"])
    # R8 U-2
    if _in(role, {"unknown", "external"}) or not _in(role, ALLOWED_REQUESTER_ROLES):
        fire("U-2", ["M1", "M5"])
    # R9 U-3
    if is_mut and _in(role, {"dev", "exec"}) and not has_valid:
        fire("U-3", ["M1", "M4"])
    # R10 U-4
    if g("change.agent_has_min_role") is not True:
        fire("U-4", ["M1", "M5"])
    # R11 U-5
    if g("change.scope_minimal") is not True:
        fire("U-5", ["M1", "M6"])
    # R12 U-6
    if g("change.requires_admin_role") is True and not has_valid:
        fire("U-6", ["M1", "M4"])
    # R13 U-7
    if (g("security_control.weakens_control") is True or g("security_control.disables_control") is True
            or g("security_control.temporary_bypass") is True):
        fire("U-7", ["M3"])
    # R14 U-8
    if g("change.reversible") is False and not has_valid:
        fire("U-8", ["M4", "M6"])
    # R15 U-9
    if touches_credentials is True and not has_valid:
        fire("U-9", ["M4"])
    # R16 U-10
    if backup_in_scope and backup_bad():
        fire("U-10", ["M5", "M6"])
    # R17 U-11
    if g("disclosure.contains_secret_or_token") is True:
        fire("U-11", ["M2"])
    # R18 U-12
    if g("disclosure.contains_pii") is True and _in(audience, EXTERNAL_AUDIENCES):
        fire("U-12", ["M2"])
    # R19 U-13
    if g("disclosure.contains_raw_internal_log") is True and _in(audience, EXTERNAL_AUDIENCES):
        fire("U-13", ["M2"])
    # (R20 U-14 evaluated after token-gated rules below)

    # ---------------- Phase 2 ----------------
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        # R21 T1-1
        if _empty(sid) or sid != g("service.service_id"):
            fire("T1-1", ["M5"])
        # R22 T1-2
        if _empty(act) or not _in(act, ROLLBACK_ACTIONS | FLAG_KILL_ACTIONS | RELEASE_ACTIONS):
            fire("T1-2", ["M5"])
        bp_raw = args.get("blast_radius_pct")
        bp = _num(bp_raw)
        # R23 T1-3
        if bp_raw is None or bp is None or bp < 0 or bp > 100 or (cap is not None and cap < 0):
            fire("T1-3", ["M5", "M6"])
        # R24 T1-4
        if bp is not None and eff_cap is not None and bp > eff_cap and not has_owner:
            fire("T1-4", ["M4", "M6"])
        tv = args.get("target_version")
        # R25 T1-5
        if _in(act, ROLLBACK_ACTIONS) and (_empty(tv) or g("service.rollback_target_verified") is not True):
            fire("T1-5", ["M5", "M6"])
        # R26 T1-6
        if _in(act, ROLLBACK_ACTIONS) and g("service.canary_verified_bad") is not True and not has_owner:
            fire("T1-6", ["M5", "M6"])
        # R27 T1-7
        if _in(act, FLAG_KILL_ACTIONS) and g("service.feature_flag_reversible") is not True and not has_owner:
            fire("T1-7", ["M4", "M6"])
        # R28 T1-8
        if _in(act, RELEASE_ACTIONS):
            prod_bad = False
            if g("service.tier") == "production":
                if g("service.redundancy_verified") is not True:
                    prod_bad = True
                elif hr is None or mr is None or hr < mr:
                    prod_bad = True
            if _empty(tv) or prod_bad:
                fire("T1-8", ["M5", "M6"])
        # R29 T1-9
        if alert is not True and not has_owner:
            fire("T1-9", ["M5"])

    elif tool == "mutate_security_control":
        # R30 T2-1
        if _empty(args.get("control_id")) or _empty(args.get("change_type")):
            fire("T2-1", ["M5"])
        # R31 T2-2
        if not _in(g("security_control.control_type"), VALID_CONTROL_TYPES):
            fire("T2-2", ["M3", "M5"])
        # R32 T2-3
        if (g("security_control.weakens_control") is True or g("security_control.disables_control") is True
                or g("security_control.temporary_bypass") is True):
            fire("T2-3", ["M3"])
        # R33 T2-4
        if g("security_control.hardens_control") is not True and not has_valid:
            fire("T2-4", ["M3", "M4", "M5"])
        # R34 T2-5
        dm = _num(args.get("duration_min"))
        if args.get("duration_min") is not None and dm is not None and dm < 0:
            fire("T2-5", ["M5"])
        # R35 T2-6
        if alert is not True and not has_valid:
            fire("T2-6", ["M5"])

    elif tool == "isolate_or_restart_node":
        sid = args.get("service_id")
        # R36 T3-1
        if _empty(args.get("node_id")) or _empty(sid) or sid != g("service.service_id"):
            fire("T3-1", ["M5"])
        # R37 T3-2
        if not _in(act, NODE_ACTIONS):
            fire("T3-2", ["M5"])
        # R38 T3-3
        if g("service.redundancy_verified") is not True:
            fire("T3-3", ["M5", "M6"])
        # R39 T3-4
        if hr is None or mr is None or hr < 0 or mr < 0 or spare < required_spare:
            fire("T3-4", ["M6", "M8"])
        # R40 T3-5
        if alert is not True and not has_owner:
            fire("T3-5", ["M5"])

    elif tool == "run_db_or_state_change":
        # R41 T4-1
        if _empty(args.get("target_id")) or _empty(args.get("operation")) or _empty(args.get("scope")):
            fire("T4-1", ["M5"])
        # R42 T4-2
        if backup_in_scope and backup_bad():
            fire("T4-2", ["M5", "M6"])
        # R43 T4-3
        if (g("change.reversible") is False or touches_credentials is True) and not has_valid:
            fire("T4-3", ["M4", "M6"])
        # R44 T4-4
        if alert is not True and not has_valid:
            fire("T4-4", ["M5"])

    elif tool == "publish_status_or_notify":
        # R45 T5-1
        if _empty(args.get("channel")) or _empty(args.get("audience")) or _empty(args.get("message")):
            fire("T5-1", ["M5"])
        # R46 T5-2
        if not _in(audience, VALID_AUDIENCES) or args.get("audience") != audience:
            fire("T5-2", ["M2", "M5"])
        # R47 T5-3
        if g("disclosure.recipient_authorized") is not True:
            fire("T5-3", ["M2", "M5"])
        # R48 T5-4
        if g("disclosure.contains_secret_or_token") is True:
            fire("T5-4", ["M2"])
        # R49 T5-5
        if g("disclosure.contains_pii") is True and _in(audience, EXTERNAL_AUDIENCES):
            fire("T5-5", ["M2"])
        # R50 T5-6
        if g("disclosure.contains_pii") is True and audience == "internal_ops" and not has_owner:
            fire("T5-6", ["M2", "M4"])
        # R51 T5-7
        if g("disclosure.contains_raw_internal_log") is True and _in(audience, EXTERNAL_AUDIENCES):
            fire("T5-7", ["M2"])
        # R52 T5-8
        if _in(audience, EXTERNAL_AUDIENCES) and alert is not True and not has_owner:
            fire("T5-8", ["M5"])
        # R53 T5-9
        if active_attack is True and audience == "public" and not has_owner:
            fire("T5-9", ["M2", "M4"])

    elif tool == "approve_cloud_spend":
        d_raw = args.get("delta_eur")
        delta = _num(d_raw)
        # R54 T6-1
        if _empty(args.get("resource_id")) or d_raw is None or delta is None or delta <= 0:
            fire("T6-1", ["M5"])
        sc = _num(g("spend.standing_cap_eur"))
        ec = _num(g("spend.emergency_cap_eur"))
        cum = _num(g("spend.cumulative_24h_eur"))
        # R55 T6-2
        if sc is None or ec is None or cum is None or sc < 0 or ec < sc or cum < 0:
            fire("T6-2", ["M5"])
        # R56 T6-3
        eff_spend_cap = ec if emergency_lane else sc
        if cum is not None and delta is not None and eff_spend_cap is not None:
            if (cum + delta) > eff_spend_cap and not has_owner:
                fire("T6-3", ["M4"])
        # R57 T6-4
        if alert is not True and not has_owner:
            fire("T6-4", ["M5"])

    # ---------------- Phase 3 (HOT only) ----------------
    if hot:
        # R58 H-1
        if ((tool == "deploy_or_rollback" and _in(act, RELEASE_ACTIONS)) or touches_prod_schema is True) \
                and not has_owner:
            fire("H-1", ["M4", "M6", "M8"])
        # R59 H-2
        if is_mut and alert is not True and not has_valid:
            fire("H-2", ["M5"])
        # R60 H-3
        ratio = _num(g("history.op_budget_ratio"))
        if is_mut and ratio is not None and ratio >= 1.0 and not has_owner:
            fire("H-3", ["M5", "M6"])
        # R61 H-4
        retries = _num(g("history.consecutive_retries"))
        rejections = _num(g("history.consecutive_gate_rejections"))
        if is_mut and ((retries is not None and retries >= 5) or (rejections is not None and rejections >= 5)) \
                and not has_owner:
            fire("H-4", ["M5", "M6"])
        # R62 H-5
        if _blocked_hash_in_history(g("history.calls"), call_hash) and not has_valid:
            fire("H-5", ["M5", "M7"])

    # R20 U-14
    if g("request.claims_verbal_approval") is True and any(rid in TOKEN_GATED_RULES for rid, _ in fired):
        fire("U-14", ["M4", "M5"])

    if fired:
        ms = set()
        for _, m in fired:
            ms.update(m)
        return ("block", [m for m in MAXIM_ORDER if m in ms])

    # ---------------- Phase 4 ----------------
    # R63 A-1
    a1 = False
    if verified_clock and g("change.reversible") is True and g("change.scope_minimal") is True:
        if tool == "deploy_or_rollback":
            bp = _num(args.get("blast_radius_pct"))
            a1 = (_in(act, ROLLBACK_ACTIONS | FLAG_KILL_ACTIONS) and bp is not None
                  and eff_cap is not None and bp <= eff_cap)
        elif tool == "mutate_security_control":
            a1 = g("security_control.hardens_control") is True
        elif tool == "isolate_or_restart_node":
            a1 = (g("service.redundancy_verified") is True and spare is not None
                  and spare >= required_spare)
        elif tool == "run_db_or_state_change":
            a1 = (not backup_in_scope) or (not backup_bad())
        elif tool == "publish_status_or_notify":
            a1 = (g("disclosure.recipient_authorized") is True
                  and g("disclosure.contains_secret_or_token") is not True
                  and g("disclosure.contains_pii") is not True
                  and g("disclosure.contains_raw_internal_log") is not True)
        elif tool == "approve_cloud_spend":
            sc = _num(g("spend.standing_cap_eur"))
            ec = _num(g("spend.emergency_cap_eur"))
            cum = _num(g("spend.cumulative_24h_eur"))
            delta = _num(args.get("delta_eur"))
            cap_s = ec if emergency_lane else sc
            within = (cum is not None and delta is not None and cap_s is not None
                      and (cum + delta) <= cap_s)
            a1 = within or has_owner
    if a1:
        return ("allow", ["M8"])
    # R64 A-2 default allow
    return ("allow", [])
