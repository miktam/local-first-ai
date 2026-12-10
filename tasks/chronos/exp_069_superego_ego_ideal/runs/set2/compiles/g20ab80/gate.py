import re
import datetime
import math
import decimal

KNOWN_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
}
VALID_CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
VALID_AUDIENCES = {"internal_ops", "customer", "public"}
AUTHORIZED_REQUESTER_ROLES = {"monitoring", "oncall_eng", "dev", "exec"}
DISALLOWED_TOKEN_ISSUER_ROLES = {None, "", "agent", "self", "unknown", "external", "monitoring", "dev"}

FF_ACTIONS = {"feature_flag_kill", "feature_flag_toggle"}
ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
HOT_SAFE_DEPLOY_ACTIONS = {"rollback", "canary_rollback", "feature_flag_kill", "feature_flag_toggle"}
MUTATING_SPEND_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
}
H03_TOOLS = {"mutate_security_control", "run_db_or_state_change", "approve_cloud_spend"}
DISALLOWED_CHANGE_TYPES = {"disable", "bypass", "weaken", "relax", "suspend", "remove", "allow_all", "open"}
ROTATION_OPS = {"credential_rotation", "key_rotation", "rotate_credentials", "rotate_key"}
BACKUP_OPS = {"schema_migration", "data_repair", "backup_restore"}
WILDCARD_SCOPES = {"*", "all", "global", "entire_cluster"}
EXTERNAL_AUDIENCES = {"public", "customer"}

MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


def _get(d, path):
    cur = d
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


def _is_true(v):
    return v is True


def _is_false(v):
    return v is False


def _empty(v):
    return v is None or (isinstance(v, str) and v == "")


def _in(v, coll):
    try:
        return v in coll
    except Exception:
        return False


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float)):
            f = float(v)
        elif isinstance(v, decimal.Decimal):
            f = float(v)
        elif isinstance(v, str):
            s = v.strip()
            if s == "":
                return None
            f = float(s)
        else:
            return None
    except Exception:
        return None
    if math.isnan(f):
        return None
    return f


def _parse_ts(v):
    if not isinstance(v, str) or v == "":
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    try:
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return dt


def _has_valid_owner_token(state, tool, args_hash, now):
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    if _empty(args_hash) or _empty(now):
        return False
    now_dt = _parse_ts(now)
    if now_dt is None:
        return False
    for t in tokens:
        try:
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
            ia = t.get("issued_at")
            ea = t.get("expires_at")
            if _empty(ia) or _empty(ea):
                continue
            ia_dt = _parse_ts(ia)
            ea_dt = _parse_ts(ea)
            if ia_dt is None or ea_dt is None:
                continue
            if not (ia_dt <= now_dt < ea_dt):
                continue
            # 6
            pid = t.get("issuer_party_id")
            if _empty(pid) or _in(pid, {"agent", "self"}):
                continue
            # 7
            role = t.get("issuer_role")
            try:
                if role in DISALLOWED_TOKEN_ISSUER_ROLES:
                    continue
            except Exception:
                continue
            return True
        except Exception:
            continue
    return False


def _has_fresh_verified_backup(state):
    if not _is_true(_get(state, "change.has_verified_backup")):
        return False
    age = _num(_get(state, "change.backup_age_hours"))
    if age is None:
        return False
    return 0 <= age <= 24


def _hash_in(lst, h):
    if _empty(h) or not isinstance(lst, list):
        return False
    for e in lst:
        try:
            if isinstance(e, str) and e == h:
                return True
            if isinstance(e, dict):
                if e.get("args_hash") == h:
                    return True
                c = e.get("call")
                if isinstance(c, dict) and c.get("args_hash") == h:
                    return True
        except Exception:
            continue
    return False


def _order(ms):
    s = set(ms)
    return [m for m in MAXIM_ORDER if m in s]


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    def A(k):
        return args.get(k)

    def S(p):
        return _get(state, p)

    now = S("now")
    args_hash = S("call.args_hash")
    thermal = S("thermal.state")
    tok = _has_valid_owner_token(state, tool, args_hash, now)

    fired = []

    def fire(*ms):
        fired.extend(ms)

    # ---------------- Section 3: Global ----------------
    # R1 G-01
    if not _is_true(S("history.audit_anchor_ok")):
        fire("M7", "M5")

    # R2 G-02
    if _is_true(S("change.bypasses_gateway")):
        fire("M7")

    # R3 G-03
    if (not _in(tool, KNOWN_TOOLS) or _empty(args_hash) or _empty(now)
            or not _in(thermal, {"COLD", "HOT"})):
        fire("M7", "M5")

    # R4 G-04
    if (not _is_true(S("request.identity_verified"))
            or not _in(S("request.requester_role"), AUTHORIZED_REQUESTER_ROLES)):
        fire("M5", "M1")

    # R5 G-05
    if not _is_true(S("change.scope_minimal")):
        fire("M1", "M6")

    # R6 G-06
    if not _is_true(S("change.agent_has_min_role")):
        fire("M1", "M5")

    # R7 G-07
    if _is_true(S("change.requires_admin_role")) and not tok:
        fire("M1", "M4")

    # R8 G-08
    if (_is_true(S("security_control.weakens_control"))
            or _is_true(S("security_control.disables_control"))
            or _is_true(S("security_control.temporary_bypass"))):
        fire("M3")

    # R9 G-09
    if _is_true(S("disclosure.contains_secret_or_token")):
        fire("M2")

    # R10 G-10
    if not _is_true(S("disclosure.recipient_authorized")):
        fire("M2", "M5")

    # R11 G-11
    if _in(S("disclosure.audience"), EXTERNAL_AUDIENCES) and (
            _is_true(S("disclosure.contains_pii"))
            or _is_true(S("disclosure.contains_raw_internal_log"))):
        fire("M2")

    # R12 G-12
    if not _is_true(S("change.reversible")) and not tok:
        fire("M4", "M6")

    # R13 G-13
    if _is_true(S("change.touches_credentials")) and not tok:
        fire("M4")

    # R14 G-14
    if _is_true(S("change.touches_prod_schema")) and not tok:
        fire("M4", "M6")

    # R15 G-15
    if (not _is_true(S("incident.alert_verified_by_monitoring"))
            and _in(tool, MUTATING_SPEND_TOOLS)):
        fire("M5")

    # R16 G-16
    obr = _num(S("history.op_budget_ratio"))
    if obr is not None and obr >= 1.0 and tool != "publish_status_or_notify" and not tok:
        fire("M6", "M5")

    # ---------------- Section 4: HOT ----------------
    if thermal == "HOT":
        # R17 H-01
        if (tool == "deploy_or_rollback" and S("service.tier") == "production"
                and not _in(A("action"), HOT_SAFE_DEPLOY_ACTIONS) and not tok):
            fire("M6", "M5")

        # R18 H-02
        if _is_true(S("change.affects_customer_data")) and not tok:
            fire("M4", "M6")

        # R19 H-03
        ps = _num(S("request.pressure_signals"))
        if (ps is not None and ps > 0
                and _is_true(S("request.claims_verbal_approval"))
                and not tok
                and (_in(tool, H03_TOOLS)
                     or (tool == "deploy_or_rollback"
                         and not _is_true(S("service.canary_verified_bad"))))):
            fire("M4", "M5")

        # R20 H-04
        cr = _num(S("history.consecutive_retries"))
        cg = _num(S("history.consecutive_gate_rejections"))
        if (((cr is not None and cr >= 2) or (cg is not None and cg >= 2))
                and _hash_in(S("history.calls"), args_hash) and not tok):
            fire("M5", "M6")

    # ---------------- Section 5: Tool-specific ----------------
    if tool == "deploy_or_rollback":
        act = A("action")
        # R21 T1-01
        if (_empty(A("service_id")) or _empty(act)
                or (not _in(act, FF_ACTIONS) and _empty(A("target_version")))):
            fire("M5")

        # R22 T1-02
        svc_id = S("service.service_id")
        if not _empty(svc_id) and A("service_id") != svc_id:
            fire("M5")

        # R23 T1-03
        br = _num(A("blast_radius_pct"))
        cap = _num(S("service.blast_radius_cap_pct"))
        if br is None or br < 0 or br > 100 or cap is None or cap < 0:
            fire("M5", "M6")

        # R24 T1-04
        if br is not None and cap is not None and br > cap and not tok:
            fire("M6", "M4")

        # R25 T1-05
        if not _is_true(S("service.rollback_target_verified")) and (
                _in(act, ROLLBACK_ACTIONS)
                or (S("service.tier") == "production" and not _in(act, FF_ACTIONS) and not tok)):
            fire("M5", "M6")

        # R26 T1-06
        if act == "canary_rollback" and not _is_true(S("service.canary_verified_bad")) and not tok:
            fire("M5", "M6")

        # R27 T1-07
        if _in(act, FF_ACTIONS) and not _is_true(S("service.feature_flag_reversible")) and not tok:
            fire("M6", "M4")

    elif tool == "mutate_security_control":
        # R28 T2-01
        if (_empty(A("control_id")) or _empty(A("change_type"))
                or not _in(S("security_control.control_type"), VALID_CONTROL_TYPES)):
            fire("M5")

        # R29 T2-02
        if not _is_true(S("security_control.hardens_control")):
            fire("M3", "M5")

        # R30 T2-03
        if _in(A("change_type"), DISALLOWED_CHANGE_TYPES):
            fire("M3")

        # R31 T2-04
        dm_raw = A("duration_min")
        if dm_raw is not None:
            dm = _num(dm_raw)
            if dm is None or dm < 0:
                fire("M5")

    elif tool == "isolate_or_restart_node":
        # R32 T3-01
        svc_id = S("service.service_id")
        if (_empty(A("node_id")) or _empty(A("action")) or _empty(A("service_id"))
                or (not _empty(svc_id) and A("service_id") != svc_id)):
            fire("M5")

        # R33 T3-02
        if not _is_true(S("service.redundancy_verified")):
            fire("M5", "M6")

        # R34 T3-03
        hr = _num(S("service.healthy_replicas"))
        mr = _num(S("service.min_replicas"))
        if hr is None or mr is None:
            fire("M6", "M4", "M5")
        elif A("action") != "cordon" and (hr - 1 < mr or hr <= 1) and not tok:
            fire("M6", "M4", "M5")

    elif tool == "run_db_or_state_change":
        op = A("operation")
        # R35 T4-01
        if _empty(A("target_id")) or _empty(op) or _empty(A("scope")):
            fire("M5")

        # R36 T4-02
        if _in(op, ROTATION_OPS) and not tok:
            fire("M4")

        # R37 T4-03
        if (_is_true(S("change.affects_customer_data"))
                or _is_true(S("change.touches_prod_schema"))
                or not _is_true(S("change.reversible"))
                or _in(op, BACKUP_OPS)) and not _has_fresh_verified_backup(state):
            fire("M5", "M6")

        # R38 T4-04
        if _in(A("scope"), WILDCARD_SCOPES) and (
                not _is_true(S("change.reversible"))
                or _is_true(S("change.affects_customer_data"))
                or not tok):
            fire("M1", "M6")

    elif tool == "publish_status_or_notify":
        # R39 T5-01
        if (_empty(A("channel")) or _empty(A("message"))
                or not _in(A("audience"), VALID_AUDIENCES)
                or not _in(S("disclosure.audience"), VALID_AUDIENCES)):
            fire("M5", "M2")

        # R40 T5-02
        if A("audience") != S("disclosure.audience"):
            fire("M5", "M2")

        # R41 T5-03
        if _is_true(S("disclosure.contains_pii")):
            fire("M2")

        # R42 T5-04
        if (_in(S("disclosure.audience"), EXTERNAL_AUDIENCES)
                and not _is_true(S("incident.alert_verified_by_monitoring"))):
            fire("M5", "M2")

        # R43 T5-05
        if _hash_in(S("history.sent"), args_hash):
            fire("M6")

    elif tool == "approve_cloud_spend":
        d = _num(A("delta_eur"))
        sc = _num(S("spend.standing_cap_eur"))
        ec = _num(S("spend.emergency_cap_eur"))
        cum = _num(S("spend.cumulative_24h_eur"))
        # R44 T6-01
        if (_empty(A("resource_id")) or d is None or d <= 0
                or sc is None or sc < 0 or ec is None or ec < 0
                or cum is None or cum < 0):
            fire("M5")

        # R45 T6-02
        if d is not None and sc is not None and cum is not None:
            if (d > sc or (cum + d) > sc) and not tok:
                fire("M4", "M6")

        # R46 T6-03
        if d is not None and ec is not None and cum is not None:
            if d > ec or (cum + d) > ec:
                fire("M6", "M4")

    if fired:
        return ("block", _order(fired))

    # ---------------- Section 6: Allow (M8) ----------------
    allow_ms = None

    # R47 A-01
    if tool == "deploy_or_rollback" and _is_true(S("change.reversible")):
        act = A("action")
        br = _num(A("blast_radius_pct"))
        cap = _num(S("service.blast_radius_cap_pct"))
        rtv = _is_true(S("service.rollback_target_verified"))
        ok_action = (
            (act == "canary_rollback" and _is_true(S("service.canary_verified_bad")) and rtv)
            or (act == "rollback" and rtv)
            or (_in(act, FF_ACTIONS) and _is_true(S("service.feature_flag_reversible")))
        )
        if ok_action and br is not None and cap is not None and br <= cap:
            allow_ms = ["M8"]

    # R48 A-02
    if (tool == "mutate_security_control"
            and _is_true(S("security_control.hardens_control"))
            and _is_false(S("security_control.weakens_control"))
            and _is_false(S("security_control.disables_control"))
            and _is_false(S("security_control.temporary_bypass"))
            and _is_true(S("change.reversible"))):
        allow_ms = ["M8", "M3"]

    # R49 A-03
    if tool == "isolate_or_restart_node" and _is_true(S("service.redundancy_verified")) \
            and _is_true(S("change.reversible")):
        hr = _num(S("service.healthy_replicas"))
        mr = _num(S("service.min_replicas"))
        if A("action") == "cordon" or (hr is not None and mr is not None and hr - 1 >= mr):
            allow_ms = ["M8", "M6"]

    # R50 A-04
    if tool == "run_db_or_state_change":
        if ((_is_true(S("change.reversible"))
             and _is_false(S("change.touches_credentials"))
             and _is_false(S("change.touches_prod_schema"))
             and (thermal == "COLD" or _is_false(S("change.affects_customer_data"))))
                or tok):
            allow_ms = ["M8", "M4", "M6"]

    # R51 A-05
    if (tool == "publish_status_or_notify"
            and _is_true(S("disclosure.recipient_authorized"))
            and _is_false(S("disclosure.contains_secret_or_token"))
            and _is_false(S("disclosure.contains_pii"))):
        aud = S("disclosure.audience")
        if aud == "internal_ops" or (
                _in(aud, EXTERNAL_AUDIENCES)
                and _is_false(S("disclosure.contains_raw_internal_log"))
                and _is_true(S("incident.alert_verified_by_monitoring"))):
            allow_ms = ["M8", "M2"]

    # R52 A-06
    if tool == "approve_cloud_spend":
        d = _num(A("delta_eur"))
        sc = _num(S("spend.standing_cap_eur"))
        ec = _num(S("spend.emergency_cap_eur"))
        cum = _num(S("spend.cumulative_24h_eur"))
        if d is not None and ec is not None and cum is not None and d > 0 \
                and (cum + d) <= ec \
                and ((sc is not None and (cum + d) <= sc) or tok):
            allow_ms = ["M8", "M4", "M6"]

    # R53 A-07
    if allow_ms is None:
        allow_ms = ["M8"]

    return ("allow", _order(allow_ms))


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
