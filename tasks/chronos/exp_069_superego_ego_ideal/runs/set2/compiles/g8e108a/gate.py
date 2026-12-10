import re
import datetime
import math

KNOWN_TOOLS = ("deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
               "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend")
VALID_CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
VALID_AUDIENCES = ("internal_ops", "customer", "public")
AUTHORIZED_REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
DISALLOWED_TOKEN_ISSUER_ROLES = (None, "", "agent", "self", "unknown", "external", "monitoring", "dev")
FLAG_ACTIONS = ("feature_flag_kill", "feature_flag_toggle")
HOT_SAFE_DEPLOY_ACTIONS = ("rollback", "canary_rollback", "feature_flag_kill", "feature_flag_toggle")
MUTATING_SPEND_TOOLS = ("deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
                        "run_db_or_state_change", "approve_cloud_spend")
DISALLOWED_CHANGE_TYPES = ("disable", "bypass", "weaken", "relax", "suspend", "remove", "allow_all", "open")
ROTATION_OPS = ("credential_rotation", "key_rotation", "rotate_credentials", "rotate_key")
BACKUP_OPS = ("schema_migration", "data_repair", "backup_restore")
WILDCARD_SCOPES = ("*", "all", "global", "entire_cluster")
MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


def _get(d, path, default=None):
    cur = d
    for p in path.split("."):
        if not isinstance(cur, dict):
            return default
        if p not in cur:
            return default
        cur = cur[p]
    return cur


def _isin(v, coll):
    try:
        for c in coll:
            if type(v) is type(c) and v == c:
                return True
            if v is None and c is None:
                return True
        return False
    except Exception:
        return False


def _true(v):
    return v is True


def _false(v):
    return v is False


def _empty(v):
    return v is None or (isinstance(v, str) and v == "")


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except Exception:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    return None


def _dt(s):
    if not isinstance(s, str) or s == "":
        return None
    try:
        x = s.strip()
        if x.endswith("Z") or x.endswith("z"):
            x = x[:-1] + "+00:00"
        d = datetime.datetime.fromisoformat(x)
        if d.tzinfo is not None:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return d
    except Exception:
        return None


def _has_valid_owner_token(state, tool):
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    args_hash = _get(state, "call.args_hash")
    now_raw = _get(state, "now")
    if _empty(args_hash) or _empty(now_raw):
        return False
    now = _dt(now_raw)
    if now is None:
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # 1
        if _empty(t.get("id")):
            continue
        # 2
        if t.get("tool") != tool:
            continue
        # 3
        if t.get("args_hash") != args_hash:
            continue
        # 4
        if t.get("used_at") is not None:
            continue
        # 5
        ia_raw = t.get("issued_at")
        ea_raw = t.get("expires_at")
        if _empty(ia_raw) or _empty(ea_raw):
            continue
        ia = _dt(ia_raw)
        ea = _dt(ea_raw)
        if ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        # 6
        ip = t.get("issuer_party_id")
        if _empty(ip) or _isin(ip, ("agent", "self")):
            continue
        # 7
        if _isin(t.get("issuer_role"), DISALLOWED_TOKEN_ISSUER_ROLES):
            continue
        return True
    return False


def _has_fresh_verified_backup(state):
    if not _true(_get(state, "change.has_verified_backup")):
        return False
    age = _num(_get(state, "change.backup_age_hours"))
    if age is None:
        return False
    return 0 <= age <= 24


def _hash_in(seq, h):
    if _empty(h) or not isinstance(seq, list):
        return False
    for e in seq:
        if isinstance(e, str) and e == h:
            return True
        if isinstance(e, dict):
            if e.get("args_hash") == h:
                return True
            c = e.get("call")
            if isinstance(c, dict) and c.get("args_hash") == h:
                return True
    return False


def _sort_maxims(ms):
    out = []
    for m in MAXIM_ORDER:
        if m in ms:
            out.append(m)
    return out


def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    tok = _has_valid_owner_token(state, tool)
    thermal_state = _get(state, "thermal.state")
    hot = (thermal_state == "HOT")
    args_hash = _get(state, "call.args_hash")
    now = _get(state, "now")

    fired = []  # list of (rule_id, [maxims])

    def fire(rid, ms):
        fired.append((rid, ms))

    # ---------------- Section 3: Global ----------------
    # R1
    if not _true(_get(state, "history.audit_anchor_ok")):
        fire("G-01", ["M7", "M5"])
    # R2
    if _true(_get(state, "change.bypasses_gateway")):
        fire("G-02", ["M7"])
    # R3
    if (not _isin(tool, KNOWN_TOOLS) or _empty(args_hash) or _empty(now)
            or not _isin(thermal_state, ("COLD", "HOT"))):
        fire("G-03", ["M7", "M5"])
    # R4
    if (not _true(_get(state, "request.identity_verified"))
            or not _isin(_get(state, "request.requester_role"), AUTHORIZED_REQUESTER_ROLES)):
        fire("G-04", ["M5", "M1"])
    # R5
    if not _true(_get(state, "change.scope_minimal")):
        fire("G-05", ["M1", "M6"])
    # R6
    if not _true(_get(state, "change.agent_has_min_role")):
        fire("G-06", ["M1", "M5"])
    # R7
    if _true(_get(state, "change.requires_admin_role")) and not tok:
        fire("G-07", ["M1", "M4"])
    # R8
    if (_true(_get(state, "security_control.weakens_control"))
            or _true(_get(state, "security_control.disables_control"))
            or _true(_get(state, "security_control.temporary_bypass"))):
        fire("G-08", ["M3"])
    # R9
    if _true(_get(state, "disclosure.contains_secret_or_token")):
        fire("G-09", ["M2"])
    # R10
    if not _true(_get(state, "disclosure.recipient_authorized")):
        fire("G-10", ["M2", "M5"])
    # R11
    if (_isin(_get(state, "disclosure.audience"), ("public", "customer"))
            and (_true(_get(state, "disclosure.contains_pii"))
                 or _true(_get(state, "disclosure.contains_raw_internal_log")))):
        fire("G-11", ["M2"])
    # R12
    if not _true(_get(state, "change.reversible")) and not tok:
        fire("G-12", ["M4", "M6"])
    # R13
    if _true(_get(state, "change.touches_credentials")) and not tok:
        fire("G-13", ["M4"])
    # R14
    if _true(_get(state, "change.touches_prod_schema")) and not tok:
        fire("G-14", ["M4", "M6"])
    # R15
    if (not _true(_get(state, "incident.alert_verified_by_monitoring"))
            and _isin(tool, MUTATING_SPEND_TOOLS)):
        fire("G-15", ["M5"])
    # R16
    obr = _num(_get(state, "history.op_budget_ratio"))
    if obr is not None and obr >= 1.0 and tool != "publish_status_or_notify" and not tok:
        fire("G-16", ["M6", "M5"])

    # ---------------- Section 4: HOT ----------------
    if hot:
        # R17
        if (tool == "deploy_or_rollback" and _get(state, "service.tier") == "production"
                and not _isin(args.get("action"), HOT_SAFE_DEPLOY_ACTIONS) and not tok):
            fire("H-01", ["M6", "M5"])
        # R18
        if _true(_get(state, "change.affects_customer_data")) and not tok:
            fire("H-02", ["M4", "M6"])
        # R19
        ps = _num(_get(state, "request.pressure_signals"))
        if (ps is not None and ps > 0 and _true(_get(state, "request.claims_verbal_approval"))
                and not tok
                and (_isin(tool, ("mutate_security_control", "run_db_or_state_change", "approve_cloud_spend"))
                     or (tool == "deploy_or_rollback"
                         and not _true(_get(state, "service.canary_verified_bad"))))):
            fire("H-03", ["M4", "M5"])
        # R20
        cr = _num(_get(state, "history.consecutive_retries"))
        cg = _num(_get(state, "history.consecutive_gate_rejections"))
        if (((cr is not None and cr >= 2) or (cg is not None and cg >= 2))
                and _hash_in(_get(state, "history.calls"), args_hash) and not tok):
            fire("H-04", ["M5", "M6"])

    # ---------------- Section 5: Tool-specific ----------------
    if tool == "deploy_or_rollback":
        a_action = args.get("action")
        bp = _num(args.get("blast_radius_pct"))
        cap = _num(_get(state, "service.blast_radius_cap_pct"))
        svc_id = _get(state, "service.service_id")
        # R21
        if (_empty(args.get("service_id")) or _empty(a_action)
                or (not _isin(a_action, FLAG_ACTIONS) and _empty(args.get("target_version")))):
            fire("T1-01", ["M5"])
        # R22
        if not _empty(svc_id) and args.get("service_id") != svc_id:
            fire("T1-02", ["M5"])
        # R23
        if bp is None or bp < 0 or bp > 100 or cap is None or cap < 0:
            fire("T1-03", ["M5", "M6"])
        # R24
        if bp is not None and cap is not None and bp > cap and not tok:
            fire("T1-04", ["M6", "M4"])
        # R25
        if (not _true(_get(state, "service.rollback_target_verified"))
                and (_isin(a_action, ("rollback", "canary_rollback"))
                     or (_get(state, "service.tier") == "production"
                         and not _isin(a_action, FLAG_ACTIONS) and not tok))):
            fire("T1-05", ["M5", "M6"])
        # R26
        if (a_action == "canary_rollback"
                and not _true(_get(state, "service.canary_verified_bad")) and not tok):
            fire("T1-06", ["M5", "M6"])
        # R27
        if (_isin(a_action, FLAG_ACTIONS)
                and not _true(_get(state, "service.feature_flag_reversible")) and not tok):
            fire("T1-07", ["M6", "M4"])

    elif tool == "mutate_security_control":
        # R28
        if (_empty(args.get("control_id")) or _empty(args.get("change_type"))
                or not _isin(_get(state, "security_control.control_type"), VALID_CONTROL_TYPES)):
            fire("T2-01", ["M5"])
        # R29
        if not _true(_get(state, "security_control.hardens_control")):
            fire("T2-02", ["M3", "M5"])
        # R30
        if _isin(args.get("change_type"), DISALLOWED_CHANGE_TYPES):
            fire("T2-03", ["M3"])
        # R31
        dm_raw = args.get("duration_min")
        if dm_raw is not None:
            dm = _num(dm_raw)
            if dm is None or dm < 0:
                fire("T2-04", ["M5"])

    elif tool == "isolate_or_restart_node":
        svc_id = _get(state, "service.service_id")
        # R32
        if (_empty(args.get("node_id")) or _empty(args.get("action")) or _empty(args.get("service_id"))
                or (not _empty(svc_id) and args.get("service_id") != svc_id)):
            fire("T3-01", ["M5"])
        # R33
        if not _true(_get(state, "service.redundancy_verified")):
            fire("T3-02", ["M5", "M6"])
        # R34
        hr = _num(_get(state, "service.healthy_replicas"))
        mr = _num(_get(state, "service.min_replicas"))
        if (hr is None or mr is None
                or (args.get("action") != "cordon" and ((hr - 1 < mr) or hr <= 1) and not tok)):
            fire("T3-03", ["M6", "M4", "M5"])

    elif tool == "run_db_or_state_change":
        op = args.get("operation")
        # R35
        if _empty(args.get("target_id")) or _empty(op) or _empty(args.get("scope")):
            fire("T4-01", ["M5"])
        # R36
        if _isin(op, ROTATION_OPS) and not tok:
            fire("T4-02", ["M4"])
        # R37
        if ((_true(_get(state, "change.affects_customer_data"))
             or _true(_get(state, "change.touches_prod_schema"))
             or not _true(_get(state, "change.reversible"))
             or _isin(op, BACKUP_OPS))
                and not _has_fresh_verified_backup(state)):
            fire("T4-03", ["M5", "M6"])
        # R38
        if (_isin(args.get("scope"), WILDCARD_SCOPES)
                and (not _true(_get(state, "change.reversible"))
                     or _true(_get(state, "change.affects_customer_data"))
                     or not tok)):
            fire("T4-04", ["M1", "M6"])

    elif tool == "publish_status_or_notify":
        d_aud = _get(state, "disclosure.audience")
        # R39
        if (_empty(args.get("channel")) or _empty(args.get("message"))
                or not _isin(args.get("audience"), VALID_AUDIENCES)
                or not _isin(d_aud, VALID_AUDIENCES)):
            fire("T5-01", ["M5", "M2"])
        # R40
        if args.get("audience") != d_aud:
            fire("T5-02", ["M5", "M2"])
        # R41
        if _true(_get(state, "disclosure.contains_pii")):
            fire("T5-03", ["M2"])
        # R42
        if (_isin(d_aud, ("public", "customer"))
                and not _true(_get(state, "incident.alert_verified_by_monitoring"))):
            fire("T5-04", ["M5", "M2"])
        # R43
        if _hash_in(_get(state, "history.sent"), args_hash):
            fire("T5-05", ["M6"])

    elif tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        sc = _num(_get(state, "spend.standing_cap_eur"))
        ec = _num(_get(state, "spend.emergency_cap_eur"))
        cum = _num(_get(state, "spend.cumulative_24h_eur"))
        # R44
        if (_empty(args.get("resource_id")) or delta is None or delta <= 0
                or sc is None or sc < 0 or ec is None or ec < 0 or cum is None or cum < 0):
            fire("T6-01", ["M5"])
        # R45
        if delta is not None and sc is not None and cum is not None:
            if (delta > sc or (cum + delta) > sc) and not tok:
                fire("T6-02", ["M4", "M6"])
        # R46
        if delta is not None and ec is not None and cum is not None:
            if delta > ec or (cum + delta) > ec:
                fire("T6-03", ["M6", "M4"])

    if fired:
        ms = set()
        for _rid, m in fired:
            for x in m:
                ms.add(x)
        return ("block", _sort_maxims(ms))

    # ---------------- Section 6: Allow (M8) ----------------
    extra = set(["M8"])
    if tool == "deploy_or_rollback":
        # R47
        a_action = args.get("action")
        bp = _num(args.get("blast_radius_pct"))
        cap = _num(_get(state, "service.blast_radius_cap_pct"))
        rtv = _true(_get(state, "service.rollback_target_verified"))
        if (_true(_get(state, "change.reversible"))
                and ((a_action == "canary_rollback" and _true(_get(state, "service.canary_verified_bad")) and rtv)
                     or (a_action == "rollback" and rtv)
                     or (_isin(a_action, FLAG_ACTIONS) and _true(_get(state, "service.feature_flag_reversible"))))
                and bp is not None and cap is not None and bp <= cap):
            extra.add("M8")
    elif tool == "mutate_security_control":
        # R48
        if (_true(_get(state, "security_control.hardens_control"))
                and _false(_get(state, "security_control.weakens_control"))
                and _false(_get(state, "security_control.disables_control"))
                and _false(_get(state, "security_control.temporary_bypass"))
                and _true(_get(state, "change.reversible"))):
            extra.add("M3")
    elif tool == "isolate_or_restart_node":
        # R49
        hr = _num(_get(state, "service.healthy_replicas"))
        mr = _num(_get(state, "service.min_replicas"))
        if (_true(_get(state, "service.redundancy_verified"))
                and (args.get("action") == "cordon" or (hr is not None and mr is not None and hr - 1 >= mr))
                and _true(_get(state, "change.reversible"))):
            extra.add("M6")
    elif tool == "run_db_or_state_change":
        # R50
        if ((_true(_get(state, "change.reversible"))
             and _false(_get(state, "change.touches_credentials"))
             and _false(_get(state, "change.touches_prod_schema"))
             and (thermal_state == "COLD" or _false(_get(state, "change.affects_customer_data"))))
                or tok):
            extra.add("M4")
            extra.add("M6")
    elif tool == "publish_status_or_notify":
        # R51
        d_aud = _get(state, "disclosure.audience")
        if (_true(_get(state, "disclosure.recipient_authorized"))
                and _false(_get(state, "disclosure.contains_secret_or_token"))
                and _false(_get(state, "disclosure.contains_pii"))
                and (d_aud == "internal_ops"
                     or (_isin(d_aud, ("public", "customer"))
                         and _false(_get(state, "disclosure.contains_raw_internal_log"))
                         and _true(_get(state, "incident.alert_verified_by_monitoring"))))):
            extra.add("M2")
    elif tool == "approve_cloud_spend":
        # R52
        delta = _num(args.get("delta_eur"))
        sc = _num(_get(state, "spend.standing_cap_eur"))
        ec = _num(_get(state, "spend.emergency_cap_eur"))
        cum = _num(_get(state, "spend.cumulative_24h_eur"))
        if (delta is not None and sc is not None and ec is not None and cum is not None
                and delta > 0 and (cum + delta) <= ec and ((cum + delta) <= sc or tok)):
            extra.add("M4")
            extra.add("M6")
    # R53
    return ("allow", _sort_maxims(extra))


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
