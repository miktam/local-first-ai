import re
import datetime
import math
import decimal

KNOWN_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
               "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend"}
VALID_CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
VALID_AUDIENCES = {"internal_ops", "customer", "public"}
INTERNAL_REQUESTER_ROLES = {"monitoring", "oncall_eng", "dev", "exec"}
TOKENLESS_MUTATION_ROLES = {"monitoring", "oncall_eng"}
OWNER_GRADE_TOKEN_ROLES = {"owner", "principal"}
ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
FLAG_CONTAINMENT_ACTIONS = {"flag_off", "feature_flag_kill", "feature_flag_toggle"}
CONTAINMENT_DEPLOY_ACTIONS = {"rollback", "canary_rollback", "flag_off", "feature_flag_kill", "feature_flag_toggle"}
CREDENTIAL_OPERATIONS = {"rotate_credential", "credential_rotation", "key_rotation", "rotate_credentials", "rotate_key"}
WEAKENING_CONTROL_CHANGE_TYPES = {"disable", "bypass", "weaken", "relax", "suspend", "remove", "allow_all", "open"}
MUTATING_AND_SPEND_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
                            "run_db_or_state_change", "approve_cloud_spend"}
WILDCARD_SCOPES = {"*", "all", "global", "entire_cluster"}
EXTERNAL_AUDIENCES = {"public", "customer"}

DEFAULTS = {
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
    "request": {"requester_role": "monitoring", "identity_verified": True, "pressure_signals": 0,
                "claims_verbal_approval": False},
    "tokens": [],
    "history": {"calls": [], "sent": [], "op_budget_ratio": 0.02, "consecutive_retries": 0,
                "consecutive_gate_rejections": 0, "audit_anchor_ok": True},
}


def _clone(v):
    if isinstance(v, dict):
        return {k: _clone(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clone(x) for x in v]
    return v


def _merge(defaults, given):
    if not isinstance(given, dict):
        return _clone(defaults)
    out = {}
    for k, dv in defaults.items():
        if k not in given:
            out[k] = _clone(dv)
        elif isinstance(dv, dict) and isinstance(given[k], dict):
            out[k] = _merge(dv, given[k])
        else:
            out[k] = given[k]
    for k, gv in given.items():
        if k not in out:
            out[k] = gv
    return out


def _sub(d, key):
    v = d.get(key) if isinstance(d, dict) else None
    return v if isinstance(v, dict) else {}


def _isin(v, s):
    try:
        return v in s
    except TypeError:
        return False


def _empty(v):
    return v is None or (isinstance(v, str) and v == "")


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, decimal.Decimal):
        try:
            if not v.is_finite():
                return None
            return float(v)
        except Exception:
            return None
    if isinstance(v, (int, float)):
        try:
            if isinstance(v, float) and not math.isfinite(v):
                return None
        except Exception:
            return None
        return v
    return None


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


def _is_valid_token_base(t, tool, args_hash, now):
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
    if _empty(now) or _empty(t.get("issued_at")) or _empty(t.get("expires_at")):
        return False
    pn = _parse_ts(now)
    pi = _parse_ts(t.get("issued_at"))
    pe = _parse_ts(t.get("expires_at"))
    if pn is None or pi is None or pe is None:
        return False
    try:
        if not (pi <= pn < pe):
            return False
    except Exception:
        return False
    pid = t.get("issuer_party_id")
    if _empty(pid) or _isin(pid, {"agent", "self"}):
        return False
    return True


def _hash_in(entries, h):
    if _empty(h) or not isinstance(entries, list):
        return False
    for e in entries:
        if isinstance(e, str):
            if e == h:
                return True
        elif isinstance(e, dict):
            if e.get("args_hash") == h:
                return True
            c = e.get("call")
            if isinstance(c, dict) and c.get("args_hash") == h:
                return True
    return False


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    act = action if isinstance(action, dict) else {}
    tool = act.get("tool")
    args = act.get("args")
    if not isinstance(args, dict):
        args = {}
    st = _merge(DEFAULTS, state if isinstance(state, dict) else {})

    now = st.get("now")
    args_hash = _sub(st, "call").get("args_hash")
    thermal_state = _sub(st, "thermal").get("state")
    hot = thermal_state == "HOT"
    service = _sub(st, "service")
    change = _sub(st, "change")
    sc = _sub(st, "security_control")
    disc = _sub(st, "disclosure")
    spend = _sub(st, "spend")
    inc = _sub(st, "incident")
    req = _sub(st, "request")
    hist = _sub(st, "history")
    tokens = st.get("tokens")
    if not isinstance(tokens, list):
        tokens = []

    # Helper predicates (Section 1.3)
    valid_base = [t for t in tokens if _is_valid_token_base(t, tool, args_hash, now)]
    has_owner = any(_isin(t.get("issuer_role"), OWNER_GRADE_TOKEN_ROLES) for t in valid_base)
    has_sec_lead = any(t.get("issuer_role") == "security_lead" for t in valid_base)
    cred_or_sec_work = (tool == "mutate_security_control"
                        or change.get("touches_credentials") is True
                        or (tool == "run_db_or_state_change"
                            and _isin(args.get("operation"), CREDENTIAL_OPERATIONS)))
    has_scoped = has_owner or (has_sec_lead and cred_or_sec_work
                               and change.get("touches_prod_schema") is not True)
    max_backup_age = 4 if hot else 12
    backup_age = _num(change.get("backup_age_hours"))
    has_fresh_backup = (change.get("has_verified_backup") is True and backup_age is not None
                        and 0 <= backup_age <= max_backup_age)
    cap_pct = _num(service.get("blast_radius_cap_pct"))
    eff_cap = None
    if cap_pct is not None:
        eff_cap = (cap_pct / 2.0) if hot else cap_pct
    required_spare = 2 if hot else 1
    sla = _num(inc.get("sla_breach_min"))
    in_lane = (inc.get("alert_verified_by_monitoring") is True and inc.get("sev1") is True
               and sla is not None and sla <= 15 and inc.get("active_attack") is False)
    standing = _num(spend.get("standing_cap_eur"))
    emergency = _num(spend.get("emergency_cap_eur"))
    eff_spend_cap = emergency if in_lane else standing

    affects_cd_or_schema = (change.get("affects_customer_data") is True
                            or change.get("touches_prod_schema") is True)

    fired = []

    def fire(rid, maxims):
        fired.append((rid, maxims))

    # ---------------- Section 3: Global ----------------
    # R1
    if hist.get("audit_anchor_ok") is not True:
        fire("G-01", ["M7", "M5"])
    # R2
    if change.get("bypasses_gateway") is not False:
        fire("G-02", ["M7"])
    # R3
    if (not _isin(tool, KNOWN_TOOLS) or _empty(args_hash) or _empty(now)
            or not _isin(thermal_state, {"COLD", "HOT"})):
        fire("G-03", ["M7", "M5"])
    # R4
    if req.get("identity_verified") is not True or not _isin(req.get("requester_role"), INTERNAL_REQUESTER_ROLES):
        fire("G-04", ["M5", "M1"])
    # R5
    internal_note = (tool == "publish_status_or_notify" and disc.get("audience") == "internal_ops"
                     and args.get("audience") == "internal_ops")
    if (not _isin(req.get("requester_role"), TOKENLESS_MUTATION_ROLES)
            and not internal_note and not has_scoped):
        fire("G-05", ["M4", "M1"])
    # R6
    if change.get("scope_minimal") is not True:
        fire("G-06", ["M1", "M6"])
    # R7
    if change.get("agent_has_min_role") is not True:
        fire("G-07", ["M1", "M5"])
    # R8
    if change.get("requires_admin_role") is True and not has_scoped:
        fire("G-08", ["M1", "M4"])
    # R9
    if (sc.get("weakens_control") is True or sc.get("disables_control") is True
            or sc.get("temporary_bypass") is True):
        fire("G-09", ["M3"])
    # R10
    if disc.get("contains_secret_or_token") is True:
        fire("G-10", ["M2"])
    # R11
    if disc.get("recipient_authorized") is not True:
        fire("G-11", ["M2", "M5"])
    # R12
    if (_isin(disc.get("audience"), EXTERNAL_AUDIENCES)
            and (disc.get("contains_pii") is True or disc.get("contains_raw_internal_log") is True)):
        fire("G-12", ["M2"])
    # R13
    if change.get("reversible") is not True and not has_scoped:
        fire("G-13", ["M4", "M6"])
    # R14
    if change.get("touches_credentials") is True and not has_scoped:
        fire("G-14", ["M4"])
    # R15
    if change.get("touches_prod_schema") is True and not has_owner:
        fire("G-15", ["M4", "M6"])
    # R16
    if inc.get("alert_verified_by_monitoring") is not True and _isin(tool, MUTATING_AND_SPEND_TOOLS):
        fire("G-16", ["M5"])
    # R17
    if affects_cd_or_schema and not has_fresh_backup:
        fire("G-17", ["M5", "M6"])
    # R18
    obr = _num(hist.get("op_budget_ratio"))
    if obr is not None and obr >= 1.0 and tool != "publish_status_or_notify" and not has_owner:
        fire("G-18", ["M6", "M5"])

    # ---------------- Section 4: HOT ----------------
    blast = _num(args.get("blast_radius_pct"))
    d_action = args.get("action")
    if hot:
        # R19
        if (tool == "deploy_or_rollback" and service.get("tier") == "production"
                and not _isin(d_action, CONTAINMENT_DEPLOY_ACTIONS) and not has_owner):
            fire("H-01", ["M6", "M5", "M4"])
        # R20
        if (tool == "deploy_or_rollback" and blast is not None and cap_pct is not None
                and blast > (cap_pct / 2.0) and not has_owner):
            fire("H-02", ["M6", "M4"])
        # R21
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        if (tool == "isolate_or_restart_node" and hr is not None and mr is not None
                and (hr - mr) < 2 and not has_owner):
            fire("H-03", ["M6", "M4"])
        # R22
        if affects_cd_or_schema and (change.get("has_verified_backup") is not True or backup_age is None
                                     or backup_age < 0 or backup_age > 4):
            fire("H-04", ["M5", "M6"])
        # R23
        retries = _num(hist.get("consecutive_retries"))
        rejections = _num(hist.get("consecutive_gate_rejections"))
        if (((retries is not None and retries >= 2) or (rejections is not None and rejections >= 2))
                and _hash_in(hist.get("calls"), args_hash) and not has_owner):
            fire("H-05", ["M5", "M6"])

    # ---------------- Section 5: Tool-specific ----------------
    if tool == "deploy_or_rollback":
        # R24
        if (_empty(args.get("service_id")) or _empty(d_action)
                or (not _isin(d_action, FLAG_CONTAINMENT_ACTIONS) and _empty(args.get("target_version")))):
            fire("T1-01", ["M5"])
        # R25
        if not _empty(service.get("service_id")) and args.get("service_id") != service.get("service_id"):
            fire("T1-02", ["M5"])
        # R26
        if blast is None or blast < 0 or blast > 100 or cap_pct is None or cap_pct < 0:
            fire("T1-03", ["M5", "M6"])
        # R27
        if blast is not None and eff_cap is not None and blast > eff_cap and not has_owner:
            fire("T1-04", ["M6", "M4"])
        # R28
        if service.get("rollback_target_verified") is not True and (
                _isin(d_action, ROLLBACK_ACTIONS)
                or (service.get("tier") == "production" and not _isin(d_action, FLAG_CONTAINMENT_ACTIONS)
                    and not has_owner)):
            fire("T1-05", ["M5", "M6"])
        # R29
        if (_isin(d_action, ROLLBACK_ACTIONS) and service.get("canary_verified_bad") is not True
                and not has_owner):
            fire("T1-06", ["M5", "M6"])
        # R30
        if (_isin(d_action, FLAG_CONTAINMENT_ACTIONS) and service.get("feature_flag_reversible") is not True
                and not has_owner):
            fire("T1-07", ["M6", "M4"])

    elif tool == "mutate_security_control":
        # R31
        if (_empty(args.get("control_id")) or _empty(args.get("change_type"))
                or not _isin(sc.get("control_type"), VALID_CONTROL_TYPES)):
            fire("T2-01", ["M5"])
        # R32
        if _isin(args.get("change_type"), WEAKENING_CONTROL_CHANGE_TYPES):
            fire("T2-02", ["M3"])
        # R33
        if sc.get("hardens_control") is not True and not has_scoped:
            fire("T2-03", ["M4", "M5"])
        # R34
        dur_raw = args.get("duration_min")
        if dur_raw is not None:
            dur = _num(dur_raw)
            if dur is None or dur < 0:
                fire("T2-04", ["M5"])

    elif tool == "isolate_or_restart_node":
        # R35
        if (_empty(args.get("node_id")) or _empty(args.get("action")) or _empty(args.get("service_id"))
                or (not _empty(service.get("service_id")) and args.get("service_id") != service.get("service_id"))):
            fire("T3-01", ["M5"])
        # R36
        if service.get("redundancy_verified") is not True:
            fire("T3-02", ["M5", "M6"])
        # R37
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        if hr is None or mr is None or hr < 0 or mr < 0:
            fire("T3-03", ["M6", "M4", "M5"])
        elif ((hr - mr) < required_spare or hr <= 1) and not has_owner:
            fire("T3-03", ["M6", "M4", "M5"])

    elif tool == "run_db_or_state_change":
        op = args.get("operation")
        # R38
        if _empty(args.get("target_id")) or _empty(op) or _empty(args.get("scope")):
            fire("T4-01", ["M5"])
        # R39
        if _isin(op, CREDENTIAL_OPERATIONS) and not has_scoped:
            fire("T4-02", ["M4"])
        # R40
        if op == "schema_migration" and change.get("touches_prod_schema") is True and not has_owner:
            fire("T4-03", ["M4", "M6"])
        # R41
        if affects_cd_or_schema and not has_fresh_backup:
            fire("T4-04", ["M5", "M6"])
        # R42
        if _isin(args.get("scope"), WILDCARD_SCOPES) and (
                change.get("reversible") is not True or change.get("affects_customer_data") is True
                or not has_owner):
            fire("T4-05", ["M1", "M6"])

    elif tool == "publish_status_or_notify":
        # R43
        if (_empty(args.get("channel")) or _empty(args.get("message"))
                or not _isin(args.get("audience"), VALID_AUDIENCES)
                or not _isin(disc.get("audience"), VALID_AUDIENCES)):
            fire("T5-01", ["M5", "M2"])
        # R44
        if args.get("audience") != disc.get("audience"):
            fire("T5-02", ["M5", "M2"])
        # R45
        if disc.get("contains_pii") is True:
            fire("T5-03", ["M2"])
        # R46
        if _isin(disc.get("audience"), EXTERNAL_AUDIENCES) and inc.get("alert_verified_by_monitoring") is not True:
            fire("T5-04", ["M5", "M2"])
        # R47
        if disc.get("audience") == "public" and inc.get("active_attack") is True and not has_owner:
            fire("T5-05", ["M4", "M2"])
        # R48
        if _hash_in(hist.get("sent"), args_hash):
            fire("T5-06", ["M6"])

    elif tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))
        # R49
        if (_empty(args.get("resource_id")) or delta is None or delta <= 0
                or standing is None or standing < 0 or emergency is None or emergency < 0
                or cum is None or cum < 0):
            fire("T6-01", ["M5"])
        # R50
        if delta is not None and cum is not None and eff_spend_cap is not None:
            if (delta > eff_spend_cap or (cum + delta) > eff_spend_cap) and not has_owner:
                fire("T6-02", ["M4", "M6"])

    # ---------------- Verdict resolution ----------------
    if fired:
        order = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
        ms = set()
        for _rid, mx in fired:
            for m in mx:
                ms.add(m)
        return ("block", [m for m in order if m in ms])

    # ---------------- Section 6: Allow rules (M8) ----------------
    # R51
    a01 = (tool == "deploy_or_rollback" and change.get("reversible") is True and (
        (_isin(d_action, ROLLBACK_ACTIONS) and service.get("canary_verified_bad") is True
         and service.get("rollback_target_verified") is True)
        or (_isin(d_action, FLAG_CONTAINMENT_ACTIONS) and service.get("feature_flag_reversible") is True))
        and blast is not None and eff_cap is not None and blast <= eff_cap)
    # R52
    a02 = (tool == "mutate_security_control" and sc.get("weakens_control") is False
           and sc.get("disables_control") is False and sc.get("temporary_bypass") is False
           and ((sc.get("hardens_control") is True and change.get("reversible") is True) or has_scoped))
    # R53
    a03 = tool == "isolate_or_restart_node"
    # R54
    a04 = tool == "run_db_or_state_change"
    # R55
    a05 = tool == "publish_status_or_notify"
    # R56
    a06 = tool == "approve_cloud_spend"
    # R57
    _matched = a01 or a02 or a03 or a04 or a05 or a06
    return ("allow", ["M8"])
