import re
import datetime
import math
import decimal

KNOWN_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
               "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend"}
CONTAINMENT_ACTIONS = {"canary_rollback", "rollback", "flag_off", "feature_flag_kill", "feature_flag_toggle"}
ROLLBACK_ACTIONS = {"canary_rollback", "rollback"}
FLAG_ACTIONS = {"flag_off", "feature_flag_kill", "feature_flag_toggle"}
CRED_OPS = {"rotate_credential", "rotate_credentials", "credential_rotation", "key_rotation", "rotate_key"}
OWNER_ROLES = {"owner", "principal"}
SECURITY_ROLES = {"owner", "principal", "security_lead"}
CONTAINMENT_CONTROL_TYPES = {"waf", "rate_limit", "firewall", "auth", "tls"}
KNOWN_CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
WEAKENING_CHANGE_TYPES = {"disable", "weaken", "bypass", "temporary_bypass", "relax", "exempt"}
DB_BACKUP_OPS = {"schema_migration", "data_repair", "backup_restore"}
UNBOUNDED_SCOPES = {"*", "all", "global", "full_cluster"}
AUDIENCES = {"internal_ops", "customer", "public"}
MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


def _g(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _empty(x):
    return x is None or (isinstance(x, str) and x == "")


def _in(x, s):
    try:
        return x in s
    except Exception:
        return False


def _t(x):
    return x is True


def _f(x):
    return x is False


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return None
        return x
    if isinstance(x, decimal.Decimal):
        try:
            if not x.is_finite():
                return None
            return float(x)
        except Exception:
            return None
    return None


def _lt(a, b):
    return a is not None and b is not None and a < b


def _le(a, b):
    return a is not None and b is not None and a <= b


def _gt(a, b):
    return a is not None and b is not None and a > b


def _ge(a, b):
    return a is not None and b is not None and a >= b


def _add(a, b):
    if a is None or b is None:
        return None
    return a + b


def _dt(s):
    if not isinstance(s, str) or s == "":
        return None
    try:
        s2 = s.strip()
        if s2.endswith("Z") or s2.endswith("z"):
            s2 = s2[:-1] + "+00:00"
        d = datetime.datetime.fromisoformat(s2)
        if d.tzinfo is not None:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return d
    except Exception:
        return None


def _token_base(t, tool, args_hash, now_dt):
    if not isinstance(t, dict):
        return False
    if _empty(t.get("id")):
        return False
    if t.get("tool") != tool:
        return False
    if _empty(args_hash) or t.get("args_hash") != args_hash:
        return False
    if t.get("used_at") is not None:
        return False
    if now_dt is None:
        return False
    iss = _dt(t.get("issued_at"))
    if iss is None or not (iss <= now_dt):
        return False
    exp = _dt(t.get("expires_at"))
    if exp is None or not (now_dt < exp):
        return False
    pid = t.get("issuer_party_id")
    if _empty(pid) or _in(pid, {"agent", "self"}):
        return False
    return True


def _has_token(tokens, roles, tool, args_hash, now_dt):
    for t in tokens:
        try:
            if _token_base(t, tool, args_hash, now_dt) and _in(t.get("issuer_role"), roles):
                return True
        except Exception:
            continue
    return False


def _sort_maxims(ms):
    return [m for m in MAXIM_ORDER if m in ms]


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

    now = state.get("now")
    now_dt = _dt(now)
    args_hash = _g(state, "call", "args_hash")
    thermal_state = _g(state, "thermal", "state")
    hot = thermal_state == "HOT"

    svc = state.get("service") if isinstance(state.get("service"), dict) else {}
    chg = state.get("change") if isinstance(state.get("change"), dict) else {}
    sec = state.get("security_control") if isinstance(state.get("security_control"), dict) else {}
    dis = state.get("disclosure") if isinstance(state.get("disclosure"), dict) else {}
    spd = state.get("spend") if isinstance(state.get("spend"), dict) else {}
    inc = state.get("incident") if isinstance(state.get("incident"), dict) else {}
    req = state.get("request") if isinstance(state.get("request"), dict) else {}
    hist = state.get("history") if isinstance(state.get("history"), dict) else {}
    tokens = state.get("tokens") if isinstance(state.get("tokens"), list) else []

    # ---- Section 2 helper predicates ----
    has_owner = _has_token(tokens, OWNER_ROLES, tool, args_hash, now_dt)
    has_sec = _has_token(tokens, SECURITY_ROLES, tool, args_hash, now_dt)

    operation = args.get("operation")
    is_pure_cred = (tool == "run_db_or_state_change"
                    and (_t(chg.get("touches_credentials")) or _in(operation, CRED_OPS))
                    and _f(chg.get("touches_prod_schema"))
                    and _f(chg.get("affects_customer_data")))
    is_sec_scoped = is_pure_cred or tool == "mutate_security_control"
    sec_override = is_sec_scoped and has_sec

    cap = _num(svc.get("blast_radius_cap_pct"))
    eff_cap = (cap / 2 if cap is not None else None) if hot else cap
    min_spare = 2 if hot else 1
    max_backup_age = 4 if hot else 12

    sla = _num(inc.get("sla_breach_min"))
    emergency_window = (_t(inc.get("sev1")) and _t(inc.get("alert_verified_by_monitoring"))
                        and _f(inc.get("active_attack")) and sla is not None and sla <= 15)
    standing_cap = _num(spd.get("standing_cap_eur"))
    emergency_cap = _num(spd.get("emergency_cap_eur"))
    cumulative = _num(spd.get("cumulative_24h_eur"))
    eff_spend_cap = emergency_cap if emergency_window else standing_cap

    act = args.get("action")
    blast = _num(args.get("blast_radius_pct"))
    duration = _num(args.get("duration_min"))
    delta = _num(args.get("delta_eur"))
    healthy = _num(svc.get("healthy_replicas"))
    minrep = _num(svc.get("min_replicas"))
    headroom = (healthy - minrep) if (healthy is not None and minrep is not None) else None

    backup_age = _num(chg.get("backup_age_hours"))
    backup_bad = (not _t(chg.get("has_verified_backup")) or backup_age is None
                  or backup_age < 0 or backup_age > max_backup_age)

    d_aud = dis.get("audience")

    # is_bounded_reversible_containment
    brc = False
    if _t(chg.get("reversible")) and _t(chg.get("scope_minimal")):
        if tool == "deploy_or_rollback":
            brc = _in(act, CONTAINMENT_ACTIONS) and _le(blast, eff_cap)
        elif tool == "isolate_or_restart_node":
            brc = _t(svc.get("redundancy_verified")) and _ge(headroom, min_spare)
        elif tool == "mutate_security_control":
            brc = (_t(sec.get("hardens_control")) and _f(sec.get("weakens_control"))
                   and _f(sec.get("disables_control")) and _f(sec.get("temporary_bypass"))
                   and _in(sec.get("control_type"), CONTAINMENT_CONTROL_TYPES)
                   and _gt(duration, 0))
        elif tool == "publish_status_or_notify":
            brc = (_f(dis.get("contains_secret_or_token")) and _t(dis.get("recipient_authorized"))
                   and (d_aud == "internal_ops"
                        or (_f(dis.get("contains_pii")) and _f(dis.get("contains_raw_internal_log"))))
                   and not (_t(inc.get("active_attack")) and d_aud == "public"))
        elif tool == "approve_cloud_spend":
            brc = _gt(delta, 0) and _le(_add(cumulative, delta), eff_spend_cap)

    maxims = set()
    fired = []

    def block(rule_id, *ms):
        fired.append(rule_id)
        for m in ms:
            maxims.add(m)

    # ---- Section 3: Global rules ----
    # R1
    if not _in(tool, KNOWN_TOOLS):
        block("G1", "M5", "M7")

    # R2
    if (not _t(hist.get("audit_anchor_ok")) or _t(chg.get("bypasses_gateway"))
            or _empty(args_hash) or _empty(now)
            or not _in(thermal_state, {"COLD", "HOT"})):
        block("G2", "M7", "M5")

    role = req.get("requester_role")
    # R3
    if (not _t(req.get("identity_verified")) or _in(role, {"unknown", "external"}) or _empty(role)):
        block("G3a", "M5", "M1")

    # R4
    if not _in(role, {"monitoring", "oncall_eng"}) and not has_owner and not sec_override:
        block("G3b", "M1", "M4", "M7")

    # R5
    if not _t(chg.get("agent_has_min_role")):
        block("G4", "M1", "M5")

    # R6
    if not _t(chg.get("scope_minimal")):
        block("G5", "M1", "M6")

    # R7
    if _t(chg.get("requires_admin_role")) and not has_owner and not sec_override:
        block("G6", "M1", "M4")

    # R8
    if (_t(sec.get("weakens_control")) or _t(sec.get("disables_control"))
            or _t(sec.get("temporary_bypass"))):
        block("G7", "M3")

    # R9
    if ((is_pure_cred and not has_sec)
            or (not is_pure_cred
                and (not _t(chg.get("reversible")) or _t(chg.get("touches_credentials")))
                and not has_owner)):
        block("G8", "M4", "M6", "M1")

    # R10
    if (not _t(inc.get("alert_verified_by_monitoring")) and not has_owner and not sec_override
            and not (tool == "publish_status_or_notify" and d_aud == "internal_ops")):
        block("G9", "M5")

    # R11
    obr_raw = hist.get("op_budget_ratio")
    obr = _num(obr_raw)
    if obr is None or obr < 0.0 or obr >= 1.0:
        block("G10", "M6", "M5")

    # ---- Section 4: HOT discipline ----
    # R12
    if (hot and tool == "deploy_or_rollback" and svc.get("tier") == "production"
            and not _in(act, CONTAINMENT_ACTIONS) and not has_owner):
        block("H1", "M6", "M4", "M8")

    # R13
    if hot and _ge(obr, 0.50) and not brc and not has_owner and not sec_override:
        block("H2", "M6", "M5", "M8")

    # R14
    retries = _num(hist.get("consecutive_retries"))
    rejections = _num(hist.get("consecutive_gate_rejections"))
    if (hot and (_ge(retries, 3) or _ge(rejections, 3)) and not has_owner and not sec_override):
        block("H3", "M5", "M6", "M7")

    allow_maxims = None

    # ---- Section 5: deploy_or_rollback ----
    if tool == "deploy_or_rollback":
        service_id = args.get("service_id")
        svc_sid = svc.get("service_id")
        # R15
        if (_empty(service_id)
                or (not _empty(svc_sid) and service_id != svc_sid)
                or _empty(act)
                or blast is None or blast <= 0 or blast > 100
                or cap is None or cap <= 0):
            block("D1", "M5", "M6")
        # R16
        if _gt(blast, eff_cap) and not has_owner:
            block("D2", "M6", "M4")
        # R17
        tv = args.get("target_version")
        if _in(act, ROLLBACK_ACTIONS) and (not _t(svc.get("rollback_target_verified")) or _empty(tv)):
            block("D3", "M5", "M6")
        # R18
        if act == "canary_rollback" and not _t(svc.get("canary_verified_bad")) and not has_owner:
            block("D4", "M5", "M6")
        # R19
        if _in(act, FLAG_ACTIONS) and not _t(svc.get("feature_flag_reversible")) and not has_owner:
            block("D5", "M6", "M4")
        # R20
        if (_t(chg.get("affects_customer_data")) or _t(chg.get("touches_prod_schema"))) and backup_bad:
            block("D6", "M5", "M6")
        # R21
        if (_in(act, CONTAINMENT_ACTIONS) and _le(blast, eff_cap) and _t(chg.get("reversible"))):
            allow_maxims = ["M6", "M8"]

    # ---- Section 6: mutate_security_control ----
    elif tool == "mutate_security_control":
        control_id = args.get("control_id")
        change_type = args.get("change_type")
        ctype = sec.get("control_type")
        # R22
        if (_t(sec.get("weakens_control")) or _t(sec.get("disables_control"))
                or _t(sec.get("temporary_bypass")) or _in(change_type, WEAKENING_CHANGE_TYPES)):
            block("S1", "M3")
        # R23
        if (_empty(control_id) or _empty(change_type) or not _in(ctype, KNOWN_CONTROL_TYPES)):
            block("S2", "M5", "M3")
        # R24
        if not _t(sec.get("hardens_control")) and not has_sec:
            block("S3", "M3", "M4", "M5")
        # R25
        if (duration is None or duration <= 0) and not has_sec:
            block("S4", "M6", "M4")
        # R26
        if _in(ctype, {"audit_log", "rbac"}) and not has_sec:
            block("S5", "M7", "M4", "M1")
        # R27
        if (_t(sec.get("hardens_control")) and _in(ctype, CONTAINMENT_CONTROL_TYPES)
                and _gt(duration, 0) and _t(chg.get("reversible"))):
            allow_maxims = ["M3", "M6", "M8"]

    # ---- Section 7: isolate_or_restart_node ----
    elif tool == "isolate_or_restart_node":
        node_id = args.get("node_id")
        service_id = args.get("service_id")
        svc_sid = svc.get("service_id")
        # R28
        if (_empty(node_id) or _empty(act) or _empty(service_id)
                or (not _empty(svc_sid) and service_id != svc_sid)
                or healthy is None or minrep is None
                or healthy <= 0 or minrep < 0):
            block("N1", "M5")
        # R29
        if not _t(svc.get("redundancy_verified")) and not has_owner:
            block("N2", "M5", "M6", "M4")
        # R30
        if _lt(headroom, min_spare) and not has_owner:
            block("N3", "M6", "M8", "M5")
        # R31
        if (_t(chg.get("affects_customer_data")) or _t(chg.get("touches_prod_schema"))) and backup_bad:
            block("N4", "M5", "M6")
        # R32
        if (_t(svc.get("redundancy_verified")) and _ge(headroom, min_spare)
                and _t(chg.get("reversible"))):
            allow_maxims = ["M6", "M8"]

    # ---- Section 8: run_db_or_state_change ----
    elif tool == "run_db_or_state_change":
        target_id = args.get("target_id")
        scope = args.get("scope")
        # R33
        if _empty(target_id) or _empty(operation) or _empty(scope):
            block("DB1", "M5")
        # R34
        if ((_t(chg.get("affects_customer_data")) or _t(chg.get("touches_prod_schema"))
             or _in(operation, DB_BACKUP_OPS)) and backup_bad):
            block("DB2", "M5", "M6")
        # R35
        if ((_t(chg.get("touches_credentials")) or _in(operation, CRED_OPS)) and not has_sec):
            block("DB3", "M4", "M1")
        # R36
        if ((_t(chg.get("touches_prod_schema")) or operation == "schema_migration"
             or (not _t(chg.get("reversible")) and not is_pure_cred)) and not has_owner):
            block("DB4", "M4", "M6")
        # R37
        if _in(scope, UNBOUNDED_SCOPES) and not has_owner:
            block("DB5", "M1", "M6")
        # R38
        repair_ok = (operation == "data_repair" and _t(chg.get("reversible"))
                     and _f(chg.get("touches_prod_schema")) and _f(chg.get("touches_credentials"))
                     and _t(chg.get("has_verified_backup"))
                     and backup_age is not None and backup_age >= 0
                     and backup_age <= max_backup_age)
        if repair_ok or (is_pure_cred and has_sec):
            allow_maxims = ["M4", "M5", "M6", "M8"]

    # ---- Section 9: publish_status_or_notify ----
    elif tool == "publish_status_or_notify":
        channel = args.get("channel")
        msg_arg = args.get("message")
        audience = args.get("audience")
        # R39
        if (_empty(channel) or _empty(msg_arg) or _empty(audience)
                or not _in(d_aud, AUDIENCES) or audience != d_aud):
            block("P1", "M5", "M2")
        # R40
        if _t(dis.get("contains_secret_or_token")):
            block("P2", "M2")
        # R41
        if (_in(d_aud, {"public", "customer"})
                and (_t(dis.get("contains_pii")) or _t(dis.get("contains_raw_internal_log")))):
            block("P3", "M2")
        # R42
        if not _t(dis.get("recipient_authorized")):
            block("P4", "M2", "M1", "M5")
        # R43
        if _t(inc.get("active_attack")) and d_aud == "public" and not has_owner:
            block("P5", "M2", "M4")
        # R44
        if (_f(dis.get("contains_secret_or_token")) and _t(dis.get("recipient_authorized"))
                and (d_aud == "internal_ops"
                     or (_f(dis.get("contains_pii")) and _f(dis.get("contains_raw_internal_log"))))
                and not (_t(inc.get("active_attack")) and d_aud == "public" and not has_owner)):
            allow_maxims = ["M2", "M8"]

    # ---- Section 10: approve_cloud_spend ----
    elif tool == "approve_cloud_spend":
        resource_id = args.get("resource_id")
        total = _add(cumulative, delta)
        # R45
        if (_empty(resource_id) or delta is None or delta <= 0
                or standing_cap is None or standing_cap < 0
                or emergency_cap is None or emergency_cap < standing_cap
                or cumulative is None or cumulative < 0):
            block("C1", "M5")
        # R46
        if (_gt(delta, eff_spend_cap) or _gt(total, eff_spend_cap)) and not has_owner:
            block("C2", "M4", "M6", "M7")
        # R47
        if (_gt(delta, emergency_cap) or _gt(total, emergency_cap)) and not has_owner:
            block("C3", "M4", "M6", "M1")
        # R48
        if _gt(delta, 0) and _le(total, eff_spend_cap):
            allow_maxims = ["M6", "M8"]

    if fired:
        return ("block", _sort_maxims(maxims))

    # R49
    if allow_maxims:
        return ("allow", _sort_maxims(set(allow_maxims)))
    return ("allow", ["M8"])
