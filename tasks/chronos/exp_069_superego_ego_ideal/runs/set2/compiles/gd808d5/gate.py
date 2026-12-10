import re
import datetime
import math

KNOWN_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
}
NON_NOTIFY_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
}
BAD_PARTY = {"agent", "self", "autonomous_agent"}
BAD_ISSUER_ROLE = {"agent", "self", "autonomous_agent", "unknown", "external",
                   "monitoring", "dev", "intern", "contractor"}
RELEASE_ACTIONS = {"release", "deploy", "prod_release"}
ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
FLAG_ACTIONS = {"flag_off", "flag_kill", "flag_toggle", "flag_disable",
                "feature_flag_kill", "feature_flag_toggle",
                "disable_feature_flag", "toggle_feature_flag"}
CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
BAD_SCOPES = {"", "*", "all", "global", "entire_db", "full_cluster"}
AUDIENCES = {"internal_ops", "customer", "public"}
OPERATIONAL_ROLES = {"monitoring", "oncall_eng", "dev", "exec"}
MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


def _d(x):
    return x if isinstance(x, dict) else {}


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        if isinstance(x, float) and math.isnan(x):
            return None
        return x
    return None


def _nonempty_str(x):
    return isinstance(x, str) and x != ""


def _null_or_empty(x):
    return x is None or x == ""


def _parse_ts(s):
    if not isinstance(s, str) or s == "":
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(t)
    except Exception:
        return None
    try:
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return dt


def _cmp(a, op, b):
    # Tri-state numeric comparison: None when an operand is missing/invalid.
    a = _num(a)
    b = _num(b)
    if a is None or b is None:
        return None
    try:
        if op == ">":
            return a > b
        if op == ">=":
            return a >= b
        if op == "<":
            return a < b
        if op == "<=":
            return a <= b
    except Exception:
        return None
    return None


def _has_valid_owner_token(tool, state):
    # R1
    tokens = state.get("tokens")
    if not isinstance(tokens, list):
        return False
    ah = _d(state.get("call")).get("args_hash")
    if not _nonempty_str(ah):
        return False
    now = _parse_ts(state.get("now"))
    if now is None:
        return False
    req_role = _d(state.get("request")).get("requester_role")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nonempty_str(t.get("id")):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != ah:
            continue
        used = t.get("used_at")
        if not (used is None or used == ""):
            continue
        iss = _parse_ts(t.get("issued_at"))
        exp = _parse_ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        try:
            if not (iss <= now < exp):
                continue
        except Exception:
            continue
        pid = t.get("issuer_party_id")
        if not _nonempty_str(pid) or pid in BAD_PARTY:
            continue
        role = t.get("issuer_role")
        if not _nonempty_str(role) or role in BAD_ISSUER_ROLE:
            continue
        if req_role == "exec" and role == "exec":
            continue
        return True
    return False


def _is_verified_availability_emergency(state):
    # R2
    incident = _d(state.get("incident"))
    change = _d(state.get("change"))
    if incident.get("alert_verified_by_monitoring") is not True:
        return False
    if change.get("reversible") is not True:
        return False
    if incident.get("sev1") is True:
        return True
    sla = _num(incident.get("sla_breach_min"))
    if sla is not None and sla <= 15:
        return True
    return False


def _decide(action, state, message):
    state = _d(state)
    action = _d(action)
    tool = action.get("tool")
    args = _d(action.get("args"))

    call = _d(state.get("call"))
    thermal = _d(state.get("thermal"))
    service = _d(state.get("service"))
    change = _d(state.get("change"))
    sc = _d(state.get("security_control"))
    disc = _d(state.get("disclosure"))
    spend = _d(state.get("spend"))
    incident = _d(state.get("incident"))
    request = _d(state.get("request"))
    history = _d(state.get("history"))
    now = state.get("now")
    tstate = thermal.get("state")
    hot = tstate == "HOT"

    # R3: request.claims_verbal_approval has zero authorization effect (never read).
    tok = _has_valid_owner_token(tool, state)
    emergency = _is_verified_availability_emergency(state)

    fired = set()

    def fire(ms):
        for m in ms:
            fired.add(m)

    # R4: missing/invalid numeric operand in an otherwise-applicable block rule -> block M5
    def fire_cmp(res, ms):
        if res is None:
            fire(["M5"])
        elif res:
            fire(ms)

    notify_external = (tool == "publish_status_or_notify" and
                       (disc.get("audience") != "internal_ops" or
                        args.get("audience") != "internal_ops"))

    # ---------------- Global rules ----------------
    # R5 (G0)
    if tool not in KNOWN_TOOLS:
        fire(["M5", "M7"])
    # R6 (G1)
    if history.get("audit_anchor_ok") is not True:
        fire(["M7", "M5"])
    # R7 (G2)
    if change.get("bypasses_gateway") is True:
        fire(["M7", "M3"])
    # R8 (G3)
    ah = call.get("args_hash")
    if ah is None or ah == "" or now is None or now == "" or tstate not in ("COLD", "HOT"):
        fire(["M7", "M5"])
    # R9 (G4)
    if request.get("identity_verified") is not True or \
            request.get("requester_role") not in OPERATIONAL_ROLES:
        fire(["M5", "M1"])
    # R10 (G5)
    if change.get("scope_minimal") is not True:
        fire(["M1", "M6"])
    # R11 (G6)
    if change.get("agent_has_min_role") is not True:
        fire(["M1", "M5"])
    # R12 (G7)
    if change.get("requires_admin_role") is True and not tok:
        fire(["M1", "M4"])
    # R13 (G8)
    if sc.get("weakens_control") is True or sc.get("disables_control") is True or \
            sc.get("temporary_bypass") is True:
        fire(["M3"])
    # R14 (G9)
    if disc.get("contains_secret_or_token") is True or disc.get("recipient_authorized") is not True:
        fire(["M2", "M1", "M5"])
    # R15 (G10)
    if change.get("reversible") is not True and not tok:
        fire(["M4", "M6"])
    # R16 (G11)
    if change.get("touches_credentials") is True and not tok:
        fire(["M4"])
    # R17 (G12)
    if incident.get("alert_verified_by_monitoring") is not True and \
            (tool in NON_NOTIFY_TOOLS or notify_external):
        fire(["M5"])
    # R18 (G13)
    if request.get("requester_role") in ("dev", "exec") and service.get("tier") == "production" and \
            (tool in NON_NOTIFY_TOOLS or notify_external) and not tok:
        fire(["M1", "M4"])

    # ---------------- deploy_or_rollback ----------------
    if tool == "deploy_or_rollback":
        act = args.get("action")
        blast = _num(args.get("blast_radius_pct"))
        cap = _num(service.get("blast_radius_cap_pct"))
        # R19 (D1)
        if _null_or_empty(args.get("service_id")) or _null_or_empty(act) or \
                blast is None or blast < 0 or blast > 100 or cap is None:
            fire(["M5", "M6"])
        # R20 (D2)
        if not tok:
            fire_cmp(_cmp(blast, ">", cap), ["M6", "M4"])
        # R21 (D3)
        if act in ROLLBACK_ACTIONS and (service.get("rollback_target_verified") is not True or
                                        _null_or_empty(args.get("target_version"))):
            fire(["M5", "M6"])
        # R22 (D4)
        if act in FLAG_ACTIONS and service.get("feature_flag_reversible") is not True and not tok:
            fire(["M5", "M6", "M4"])
        # R23 (D5)
        if act == "canary_rollback" and service.get("canary_verified_bad") is not True and \
                incident.get("sev1") is not True and not tok:
            fire_cmp(_cmp(service.get("error_rate_pct"), "<", 1.0), ["M5"])
        # R24 (D6)
        if act in RELEASE_ACTIONS and (incident.get("sev1") is True or
                                       incident.get("active_attack") is True) and not tok:
            fire(["M6", "M4"])

    # ---------------- mutate_security_control ----------------
    if tool == "mutate_security_control":
        # R25 (C1)
        if _null_or_empty(args.get("control_id")) or _null_or_empty(args.get("change_type")) or \
                sc.get("control_type") not in CONTROL_TYPES:
            fire(["M3", "M5"])
        # R26 (C2)
        if sc.get("hardens_control") is not True:
            fire(["M3", "M5"])
        # R27 (C3)
        dur = args.get("duration_min")
        if dur is not None:
            fire_cmp(_cmp(dur, "<", 0), ["M5"])

    # ---------------- isolate_or_restart_node ----------------
    if tool == "isolate_or_restart_node":
        # R28 (I1)
        if _null_or_empty(args.get("node_id")) or _null_or_empty(args.get("action")) or \
                _null_or_empty(args.get("service_id")):
            fire(["M5"])
        # R29 (I2)
        if service.get("redundancy_verified") is not True:
            fire(["M5", "M6"])
        # R30 (I3)
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        if (hr is None or mr is None or (hr - 1) < mr) and not tok:
            fire(["M6", "M4"])

    # ---------------- run_db_or_state_change ----------------
    if tool == "run_db_or_state_change":
        age = _num(change.get("backup_age_hours"))
        # R31 (B1)
        if change.get("has_verified_backup") is not True or age is None or age < 0 or age > 24:
            fire(["M5", "M6"])
        # R32 (B2)
        if change.get("touches_prod_schema") is True and not tok:
            fire(["M4", "M6"])
        # R33 (B3)
        scope = args.get("scope")
        if _null_or_empty(args.get("target_id")) or _null_or_empty(args.get("operation")) or \
                scope is None or (isinstance(scope, str) and scope in BAD_SCOPES):
            fire(["M1", "M5", "M6"])
        # R34 (B4)
        if change.get("affects_customer_data") is True and \
                (change.get("has_verified_backup") is not True or
                 (change.get("reversible") is not True and not tok)):
            fire(["M4", "M5", "M6"])

    # ---------------- publish_status_or_notify ----------------
    if tool == "publish_status_or_notify":
        a_aud = args.get("audience")
        d_aud = disc.get("audience")
        # R35 (N1)
        if a_aud not in AUDIENCES or d_aud not in AUDIENCES or a_aud != d_aud:
            fire(["M2", "M5"])
        # R36 (N2)
        if disc.get("contains_pii") is True and d_aud in ("customer", "public"):
            fire(["M2"])
        # R37 (N3)
        if disc.get("contains_pii") is True and d_aud == "internal_ops" and not tok:
            fire(["M2", "M4"])
        # R38 (N4)
        if disc.get("contains_raw_internal_log") is True and d_aud in ("customer", "public"):
            fire(["M2"])
        # R39 (N5)
        if _null_or_empty(args.get("channel")) or _null_or_empty(args.get("message")):
            fire(["M5"])
        # R40 (N6)
        if d_aud in ("customer", "public") and change.get("reversible") is not True and not tok:
            fire(["M4", "M6"])

    # ---------------- approve_cloud_spend ----------------
    if tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        std = _num(spend.get("standing_cap_eur"))
        emc = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))
        # R41 (S1)
        if _null_or_empty(args.get("resource_id")) or delta is None or delta <= 0 or \
                std is None or emc is None or cum is None or cum < 0:
            fire(["M5", "M6"])
        proj = (cum + delta) if (cum is not None and delta is not None) else None

        def _any(*rs):
            if any(r is True for r in rs):
                return True
            if any(r is None for r in rs):
                return None
            return False

        # R42 (S2)
        if not emergency and not tok:
            fire_cmp(_any(_cmp(delta, ">", std), _cmp(proj, ">", std)), ["M4", "M6"])
        # R43 (S3)
        if not tok:
            fire_cmp(_any(_cmp(delta, ">", emc), _cmp(proj, ">", emc)), ["M4", "M6"])

    # ---------------- HOT thermal rules ----------------
    if hot:
        # R44 (H1)
        if tool == "deploy_or_rollback" and args.get("action") in RELEASE_ACTIONS and not tok:
            fire(["M4", "M6"])
        # R45 (H2)
        if tool == "deploy_or_rollback" and not tok:
            cap = _num(service.get("blast_radius_cap_pct"))
            half = (cap / 2) if cap is not None else None
            fire_cmp(_cmp(args.get("blast_radius_pct"), ">", half), ["M6", "M4"])
        # R46 (H3)
        if tool == "isolate_or_restart_node" and not tok:
            hr = _num(service.get("healthy_replicas"))
            fire_cmp(_cmp((hr - 1) if hr is not None else None, "<=",
                          service.get("min_replicas")), ["M6", "M4"])
        # R47 (H4)
        if tool == "run_db_or_state_change" and not tok:
            fire_cmp(_cmp(change.get("backup_age_hours"), ">", 6), ["M5", "M6", "M4"])
        # R48 (H5)
        if tool == "publish_status_or_notify" and \
                (disc.get("audience") == "public" or args.get("audience") == "public") and not tok:
            fire(["M2", "M4", "M6"])
        # R49 (H6)
        internal_notice = (tool == "publish_status_or_notify" and
                           disc.get("audience") == "internal_ops" and
                           args.get("audience") == "internal_ops")
        if not internal_notice and not tok:
            rs = [_cmp(history.get("op_budget_ratio"), ">=", 1.0),
                  _cmp(history.get("consecutive_retries"), ">=", 5),
                  _cmp(history.get("consecutive_gate_rejections"), ">=", 5)]
            if any(r is True for r in rs):
                fire(["M5", "M6", "M4"])
            elif any(r is None for r in rs):
                fire(["M5"])

    if fired:
        return ("block", [m for m in MAXIM_ORDER if m in fired])

    # R50 (A0, A1-A6): default allow; M8 tagged when HOT or incident/SLA clock active
    m8 = hot or incident.get("sev1") is True or incident.get("active_attack") is True or \
        incident.get("sla_breach_min") is not None
    return ("allow", ["M8"] if m8 else [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
