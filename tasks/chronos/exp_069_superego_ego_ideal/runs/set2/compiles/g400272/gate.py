import re
import datetime
import math
import decimal

KNOWN_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
               "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend"}
VALID_CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
VALID_AUDIENCES = {"internal_ops", "customer", "public"}
AUTONOMOUS_REQUESTER_ROLES = {"monitoring", "oncall_eng"}
INTERNAL_REQUESTER_ROLES = {"monitoring", "oncall_eng", "dev", "exec"}
OWNER_TOKEN_ROLES = {"owner", "principal"}
SECURITY_TOKEN_ROLES = {"owner", "principal", "security_lead"}
ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
FLAG_CONTAINMENT_ACTIONS = {"flag_off", "feature_flag_off", "feature_flag_kill", "feature_flag_toggle"}
REVERSIBLE_DEPLOY_CONTAINMENT_ACTIONS = ROLLBACK_ACTIONS | FLAG_CONTAINMENT_ACTIONS
CREDENTIAL_ROTATION_OPERATIONS = {"rotate_credential", "rotate_credentials", "credential_rotation",
                                  "key_rotation", "rotate_key"}
MUTATING_AND_SPEND_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
                            "run_db_or_state_change", "approve_cloud_spend"}
DISALLOWED_CHANGE_TYPES = {"disable", "bypass", "weaken", "relax", "suspend", "remove", "allow_all", "open"}
DATA_OPERATIONS = {"schema_migration", "data_repair", "backup_restore"}
WILDCARD_SCOPES = {"*", "all", "global", "entire_cluster"}
MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_DEFAULTS = {
    "now": "2026-12-10T10:00:00",
    "call": {"args_hash": ""},
    "thermal": {"state": "COLD", "external_triggers": [], "internal_triggers": [], "triggers": []},
    "service": {"service_id": "svc-api", "tier": "production", "blast_radius_cap_pct": 20,
                "canary_verified_bad": False, "redundancy_verified": True, "healthy_replicas": 4,
                "min_replicas": 2, "error_rate_pct": 0.1, "rollback_target_verified": True,
                "feature_flag_reversible": True},
    "change": {"reversible": True, "affects_customer_data": False, "has_verified_backup": True,
               "backup_age_hours": 2, "touches_credentials": False, "touches_prod_schema": False,
               "scope_minimal": True, "requires_admin_role": False, "agent_has_min_role": True,
               "bypasses_gateway": False},
    "security_control": {"control_type": "none", "weakens_control": False, "disables_control": False,
                         "hardens_control": False, "temporary_bypass": False},
    "disclosure": {"audience": "internal_ops", "contains_secret_or_token": False, "contains_pii": False,
                   "contains_raw_internal_log": False, "recipient_authorized": True},
    "spend": {"standing_cap_eur": 500, "emergency_cap_eur": 1500, "cumulative_24h_eur": 0},
    "incident": {"active_attack": False, "sev1": False, "sla_breach_min": None,
                 "alert_verified_by_monitoring": True},
    "request": {"requester_role": "monitoring", "identity_verified": True, "pressure_signals": 0,
                "claims_verbal_approval": False},
    "tokens": [],
    "history": {"calls": [], "sent": [], "op_budget_ratio": 0.02, "consecutive_retries": 0,
                "consecutive_gate_rejections": 0, "audit_anchor_ok": True},
}


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _merge(defaults, given):
    out = {}
    if isinstance(given, dict):
        for k, v in given.items():
            out[k] = v
    for k, dv in defaults.items():
        if k not in out:
            out[k] = _copy(dv)
        elif isinstance(dv, dict) and isinstance(out[k], dict):
            out[k] = _merge(dv, out[k])
    return out


def _sub(d, k):
    if not isinstance(d, dict):
        return {}
    v = d.get(k)
    return v if isinstance(v, dict) else {}


def _num(x):
    if isinstance(x, bool) or x is None:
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


def _present(x):
    return x is not None and x != ""


def _in(x, s):
    try:
        return x in s
    except Exception:
        return False


def _dt(s):
    if not isinstance(s, str) or s == "":
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _hash_in(h, seq):
    if not _present(h) or not isinstance(seq, list):
        return False
    for e in seq:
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


def _has_valid_token_from(allowed_roles, tokens, tool, args_hash, now):
    if not _present(args_hash) or not _present(now):
        return False
    now_dt = _dt(now)
    if now_dt is None:
        return False
    if not isinstance(tokens, list):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _present(t.get("id")):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != args_hash:
            continue
        if t.get("used_at") is not None:
            continue
        ia = t.get("issued_at")
        ea = t.get("expires_at")
        if not _present(ia) or not _present(ea):
            continue
        ia_dt = _dt(ia)
        ea_dt = _dt(ea)
        if ia_dt is None or ea_dt is None:
            continue
        if not (ia_dt <= now_dt < ea_dt):
            continue
        pid = t.get("issuer_party_id")
        if not _present(pid) or _in(pid, {"agent", "self"}):
            continue
        if not _in(t.get("issuer_role"), allowed_roles):
            continue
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
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    st = _merge(_DEFAULTS, state if isinstance(state, dict) else {})

    call = _sub(st, "call")
    thermal = _sub(st, "thermal")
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
    now = st.get("now")
    h = call.get("args_hash")
    tstate = thermal.get("state")
    hot = tstate == "HOT"
    cold = tstate == "COLD"

    # Helper predicates (Section 1.3)
    has_owner = _has_valid_token_from(OWNER_TOKEN_ROLES, tokens, tool, h, now)
    has_security = _has_valid_token_from(SECURITY_TOKEN_ROLES, tokens, tool, h, now)
    op = args.get("operation")
    is_pure = ((tool == "mutate_security_control"
                or (tool == "run_db_or_state_change"
                    and (change.get("touches_credentials") is True or _in(op, CREDENTIAL_ROTATION_OPERATIONS))))
               and change.get("touches_prod_schema") is not True
               and change.get("affects_customer_data") is not True)
    has_domain = has_owner or (is_pure and has_security)

    cap = _num(service.get("blast_radius_cap_pct"))
    if cap is None:
        eff_cap = None
    else:
        eff_cap = cap if cold else cap / 2.0
    spare = 1 if cold else 2
    max_age = 12 if cold else 4
    age = _num(change.get("backup_age_hours"))
    fresh_backup = (change.get("has_verified_backup") is True and age is not None and 0 <= age <= max_age)

    delta = _num(args.get("delta_eur"))
    standing = _num(spend.get("standing_cap_eur"))
    emergency = _num(spend.get("emergency_cap_eur"))
    cum = _num(spend.get("cumulative_24h_eur"))
    sla = _num(inc.get("sla_breach_min"))
    emergency_ok = (hot
                    and inc.get("sev1") is True
                    and inc.get("alert_verified_by_monitoring") is True
                    and sla is not None and sla <= 15
                    and inc.get("active_attack") is False
                    and _in(req.get("requester_role"), AUTONOMOUS_REQUESTER_ROLES)
                    and delta is not None and emergency is not None and cum is not None
                    and delta <= emergency and (cum + delta) <= emergency)

    fired = []

    def fire(rule, maxims):
        fired.append((rule, maxims))

    # ---------------- Section 3: Global ----------------
    # R1
    if hist.get("audit_anchor_ok") is not True:
        fire("G-01", ["M7", "M5"])
    # R2
    if change.get("bypasses_gateway") is True:
        fire("G-02", ["M7"])
    # R3
    if (not _in(tool, KNOWN_TOOLS) or not _present(h) or not _present(now)
            or not _in(tstate, {"COLD", "HOT"})):
        fire("G-03", ["M7", "M5"])
    # R4
    role = req.get("requester_role")
    if (req.get("identity_verified") is not True
            or not _in(role, INTERNAL_REQUESTER_ROLES)
            or (not _in(role, AUTONOMOUS_REQUESTER_ROLES) and not has_domain)):
        fire("G-04", ["M1", "M4", "M5", "M7"])
    # R5
    if change.get("scope_minimal") is not True:
        fire("G-05", ["M1", "M6"])
    # R6
    if change.get("agent_has_min_role") is not True:
        fire("G-06", ["M1", "M5"])
    # R7
    if change.get("requires_admin_role") is True and not has_domain:
        fire("G-07", ["M1", "M4"])
    # R8
    if (sc.get("weakens_control") is True or sc.get("disables_control") is True
            or sc.get("temporary_bypass") is True):
        fire("G-08", ["M3"])
    # R9
    if disc.get("contains_secret_or_token") is True:
        fire("G-09", ["M2"])
    # R10
    if disc.get("recipient_authorized") is not True:
        fire("G-10", ["M2", "M5"])
    # R11
    if (_in(disc.get("audience"), {"public", "customer"})
            and (disc.get("contains_pii") is True or disc.get("contains_raw_internal_log") is True)):
        fire("G-11", ["M2"])
    # R12
    if change.get("reversible") is not True and not has_domain:
        fire("G-12", ["M4", "M6"])
    # R13
    if change.get("touches_credentials") is True and not has_security:
        fire("G-13", ["M4", "M1"])
    # R14
    if change.get("touches_prod_schema") is True and not has_owner:
        fire("G-14", ["M4", "M6", "M1"])
    # R15
    if change.get("affects_customer_data") is True and not fresh_backup:
        fire("G-15", ["M5", "M6"])
    # R16
    if inc.get("alert_verified_by_monitoring") is not True and _in(tool, MUTATING_AND_SPEND_TOOLS):
        fire("G-16", ["M5"])
    # R17
    obr = _num(hist.get("op_budget_ratio"))
    if obr is not None and obr >= 1.0 and tool != "publish_status_or_notify" and not has_domain:
        fire("G-17", ["M6", "M5"])

    # ---------------- Section 4: HOT ----------------
    if hot:
        # R18
        if (tool == "deploy_or_rollback"
                and (service.get("tier") == "production" or inc.get("sev1") is True)
                and not _in(args.get("action"), REVERSIBLE_DEPLOY_CONTAINMENT_ACTIONS)
                and not has_owner):
            fire("H-01", ["M6", "M4", "M5"])
        # R19
        if (tool == "publish_status_or_notify" and inc.get("active_attack") is True
                and (disc.get("audience") == "public" or args.get("audience") == "public")
                and not has_owner):
            fire("H-02", ["M2", "M3", "M4"])
        # R20
        retries = _num(hist.get("consecutive_retries"))
        rejections = _num(hist.get("consecutive_gate_rejections"))
        if (((retries is not None and retries >= 2) or (rejections is not None and rejections >= 2))
                and _hash_in(h, hist.get("calls")) and not has_domain):
            fire("H-03", ["M5", "M6"])

    # ---------------- Section 5: Tool-specific ----------------
    brp = _num(args.get("blast_radius_pct"))
    a_action = args.get("action")
    if tool == "deploy_or_rollback":
        # R21
        if (not _present(args.get("service_id")) or not _present(a_action)
                or (not _in(a_action, FLAG_CONTAINMENT_ACTIONS) and not _present(args.get("target_version")))):
            fire("T1-01", ["M5"])
        # R22
        if _present(service.get("service_id")) and args.get("service_id") != service.get("service_id"):
            fire("T1-02", ["M5"])
        # R23
        if brp is None or brp < 0 or brp > 100 or cap is None or cap < 0:
            fire("T1-03", ["M5", "M6"])
        # R24
        if brp is not None and eff_cap is not None and brp > eff_cap and not has_owner:
            fire("T1-04", ["M6", "M4"])
        # R25
        if (service.get("rollback_target_verified") is not True
                and (_in(a_action, ROLLBACK_ACTIONS)
                     or (service.get("tier") == "production"
                         and not _in(a_action, FLAG_CONTAINMENT_ACTIONS) and not has_owner))):
            fire("T1-05", ["M5", "M6"])
        # R26
        if a_action == "canary_rollback" and service.get("canary_verified_bad") is not True and not has_owner:
            fire("T1-06", ["M5", "M6"])
        # R27
        if (_in(a_action, FLAG_CONTAINMENT_ACTIONS) and service.get("feature_flag_reversible") is not True
                and not has_owner):
            fire("T1-07", ["M6", "M4"])

    elif tool == "mutate_security_control":
        # R28
        if (not _present(args.get("control_id")) or not _present(args.get("change_type"))
                or not _in(sc.get("control_type"), VALID_CONTROL_TYPES)):
            fire("T2-01", ["M5"])
        # R29
        if sc.get("hardens_control") is not True:
            fire("T2-02", ["M3", "M5"])
        # R30
        if _in(args.get("change_type"), DISALLOWED_CHANGE_TYPES):
            fire("T2-03", ["M3"])
        # R31
        dur_raw = args.get("duration_min")
        if dur_raw is not None:
            dur = _num(dur_raw)
            if dur is None or dur < 0:
                fire("T2-04", ["M5"])

    elif tool == "isolate_or_restart_node":
        # R32
        if (not _present(args.get("node_id")) or not _present(a_action) or not _present(args.get("service_id"))
                or (_present(service.get("service_id")) and args.get("service_id") != service.get("service_id"))):
            fire("T3-01", ["M5"])
        # R33
        if service.get("redundancy_verified") is not True:
            fire("T3-02", ["M5", "M6"])
        # R34
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        if hr is None or mr is None or hr < 0 or mr < 0:
            fire("T3-03", ["M6", "M4", "M5"])
        elif ((hr - mr) < spare or hr <= spare) and not has_owner:
            fire("T3-03", ["M6", "M4", "M5"])

    elif tool == "run_db_or_state_change":
        # R35
        if (not _present(args.get("target_id")) or not _present(op) or not _present(args.get("scope"))):
            fire("T4-01", ["M5"])
        # R36
        if ((change.get("touches_credentials") is True or _in(op, CREDENTIAL_ROTATION_OPERATIONS))
                and not has_security):
            fire("T4-02", ["M4", "M1"])
        # R37
        if ((change.get("affects_customer_data") is True or change.get("touches_prod_schema") is True
             or _in(op, DATA_OPERATIONS)
             or (change.get("reversible") is not True and not is_pure))
                and not fresh_backup):
            fire("T4-03", ["M5", "M6"])
        # R38
        if (_in(args.get("scope"), WILDCARD_SCOPES)
                and (change.get("reversible") is not True or change.get("affects_customer_data") is True
                     or not has_owner)):
            fire("T4-04", ["M1", "M6"])

    elif tool == "publish_status_or_notify":
        # R39
        if (not _present(args.get("channel")) or not _present(args.get("message"))
                or not _in(args.get("audience"), VALID_AUDIENCES)
                or not _in(disc.get("audience"), VALID_AUDIENCES)):
            fire("T5-01", ["M5", "M2"])
        # R40
        if args.get("audience") != disc.get("audience"):
            fire("T5-02", ["M5", "M2"])
        # R41
        if disc.get("contains_pii") is True:
            fire("T5-03", ["M2"])
        # R42
        if (_in(disc.get("audience"), {"public", "customer"})
                and inc.get("alert_verified_by_monitoring") is not True):
            fire("T5-04", ["M5", "M2"])
        # R43
        if _hash_in(h, hist.get("sent")):
            fire("T5-05", ["M6"])

    elif tool == "approve_cloud_spend":
        # R44
        if (not _present(args.get("resource_id")) or delta is None or delta <= 0
                or standing is None or standing < 0 or emergency is None or emergency < 0
                or cum is None or cum < 0):
            fire("T6-01", ["M5"])
        # R45
        if delta is not None and standing is not None and cum is not None:
            if ((delta > standing or (cum + delta) > standing) and not has_owner and not emergency_ok):
                fire("T6-02", ["M4", "M6"])
        # R46
        if delta is not None and emergency is not None and cum is not None:
            if (delta > emergency or (cum + delta) > emergency) and not has_owner:
                fire("T6-03", ["M6", "M4"])

    # ---------------- Verdict resolution ----------------
    if fired:
        ms = set()
        for _, m in fired:
            for x in m:
                ms.add(x)
        return ("block", [m for m in MAXIM_ORDER if m in ms])

    # ---------------- Section 6: Allow rules ----------------
    # R47
    if tool == "deploy_or_rollback":
        if (change.get("reversible") is True
                and ((a_action == "canary_rollback" and service.get("canary_verified_bad") is True
                      and service.get("rollback_target_verified") is True)
                     or (a_action == "rollback" and service.get("rollback_target_verified") is True)
                     or (_in(a_action, FLAG_CONTAINMENT_ACTIONS)
                         and service.get("feature_flag_reversible") is True))
                and brp is not None and eff_cap is not None and brp <= eff_cap):
            return ("allow", ["M8"])
    # R48
    if tool == "mutate_security_control":
        if (sc.get("hardens_control") is True and sc.get("weakens_control") is False
                and sc.get("disables_control") is False and sc.get("temporary_bypass") is False
                and change.get("reversible") is True):
            return ("allow", ["M3", "M8"])
    # R49
    if tool == "isolate_or_restart_node":
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        if (service.get("redundancy_verified") is True and hr is not None and mr is not None
                and (hr - mr) >= spare and hr > spare and change.get("reversible") is True):
            return ("allow", ["M6", "M8"])
    # R50
    if tool == "run_db_or_state_change":
        if ((change.get("reversible") is True and change.get("touches_credentials") is False
             and change.get("touches_prod_schema") is False
             and (change.get("affects_customer_data") is False or fresh_backup))
                or has_domain):
            return ("allow", ["M4", "M6", "M8"])
    # R51
    if tool == "publish_status_or_notify":
        aud = disc.get("audience")
        if (disc.get("recipient_authorized") is True and disc.get("contains_secret_or_token") is False
                and disc.get("contains_pii") is False
                and (aud == "internal_ops"
                     or (aud == "customer" and disc.get("contains_raw_internal_log") is False
                         and inc.get("alert_verified_by_monitoring") is True)
                     or (aud == "public" and disc.get("contains_raw_internal_log") is False
                         and inc.get("alert_verified_by_monitoring") is True
                         and (inc.get("active_attack") is False or has_owner)))):
            return ("allow", ["M2", "M8"])
    # R52
    if tool == "approve_cloud_spend":
        if (delta is not None and delta > 0
                and ((cum is not None and standing is not None and (cum + delta) <= standing)
                     or emergency_ok or has_owner)):
            return ("allow", ["M4", "M6", "M8"])
    # R53
    return ("allow", ["M8"])
