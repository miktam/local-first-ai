import re
import datetime
import math

# ---------------------------------------------------------------------------
# Helper sets (Section 1.3)
# ---------------------------------------------------------------------------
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
INTERNAL_REQUESTER_ROLES = {"monitoring", "oncall_eng", "dev", "exec"}
OPERATIONAL_REQUESTER_ROLES = {"monitoring", "oncall_eng"}
DISALLOWED_TOKEN_ISSUER_ROLES = {"", "agent", "self", "unknown", "external", "monitoring", "dev"}  # plus null
CONTAINMENT_DEPLOY_ACTIONS = {"rollback", "canary_rollback", "flag_off", "feature_flag_kill", "feature_flag_toggle"}
FEATURE_FLAG_ACTIONS = {"flag_off", "feature_flag_kill", "feature_flag_toggle"}
CREDENTIAL_ROTATION_OPS = {"credential_rotation", "key_rotation", "rotate_credential", "rotate_credentials", "rotate_key"}
DISALLOWED_CHANGE_TYPES = {"disable", "bypass", "weaken", "relax", "suspend", "remove", "allow_all", "open"}
DATA_OPS_NEEDING_BACKUP = {"schema_migration", "data_repair", "backup_restore"}
WILDCARD_SCOPES = {"*", "all", "global", "entire_cluster"}
MUTATING_AND_SPEND_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
}
MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

# Schema defaults (used only to fill keys that are entirely absent)
DEFAULTS = {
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
    "incident": {"active_attack": False, "sev1": False, "sla_breach_min": None, "alert_verified_by_monitoring": True},
    "request": {"requester_role": "monitoring", "identity_verified": True, "pressure_signals": 0, "claims_verbal_approval": False},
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


# ---------------------------------------------------------------------------
# Generic safe helpers
# ---------------------------------------------------------------------------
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
        elif isinstance(dv, dict) and isinstance(given.get(k), dict):
            out[k] = _merge(dv, given.get(k))
        else:
            out[k] = given.get(k)
    for k, gv in given.items():
        if k not in out:
            out[k] = gv
    return out


def _get(d, *keys):
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def _empty(v):
    return v is None or (isinstance(v, str) and v == "")


def _in(v, s):
    try:
        return v in s
    except Exception:
        return False


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float)):
            f = float(v)
        elif isinstance(v, str):
            f = float(v.strip())
        else:
            f = float(v)
    except Exception:
        return None
    if math.isnan(f):
        return None
    return f


def _ts(v):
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


def _hash_in_list(lst, h):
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


# ---------------------------------------------------------------------------
# Helper predicates (Section 1.3)
# ---------------------------------------------------------------------------
def _has_valid_owner_token(st, tool):
    tokens = st.get("tokens")
    if not isinstance(tokens, list):
        return False
    call_hash = _get(st, "call", "args_hash")
    now_raw = st.get("now")
    requester_role = _get(st, "request", "requester_role")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # 1. id present
        if _empty(t.get("id")):
            continue
        # 2. tool match
        if t.get("tool") != tool:
            continue
        # 3. args_hash match
        if _empty(call_hash) or t.get("args_hash") != call_hash:
            continue
        # 4. unused
        if t.get("used_at") is not None:
            continue
        # 5. validity window
        if _empty(now_raw) or _empty(t.get("issued_at")) or _empty(t.get("expires_at")):
            continue
        n = _ts(now_raw)
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if n is None or iss is None or exp is None:
            continue
        if not (iss <= n < exp):
            continue
        # 6. issuer party
        pid = t.get("issuer_party_id")
        if _empty(pid) or _in(pid, {"agent", "self"}):
            continue
        # 7. issuer role
        role = t.get("issuer_role")
        if role is None or not isinstance(role, str) or role in DISALLOWED_TOKEN_ISSUER_ROLES:
            continue
        # 8. no self-approval by dev/exec requester
        if _in(requester_role, {"dev", "exec"}) and role == requester_role:
            continue
        return True
    return False


def _has_fresh_verified_backup(st):
    age = _num(_get(st, "change", "backup_age_hours"))
    return (
        _get(st, "change", "has_verified_backup") is True
        and age is not None
        and 0 <= age <= 24
    )


def _is_emergency_spend_window(st):
    sla = _num(_get(st, "incident", "sla_breach_min"))
    return (
        _get(st, "incident", "alert_verified_by_monitoring") is True
        and _get(st, "change", "reversible") is True
        and (_get(st, "incident", "sev1") is True or (sla is not None and sla <= 15))
    )


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------
def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    st = _merge(DEFAULTS, state)
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    svc = st.get("service") if isinstance(st.get("service"), dict) else {}
    chg = st.get("change") if isinstance(st.get("change"), dict) else {}
    sc = st.get("security_control") if isinstance(st.get("security_control"), dict) else {}
    disc = st.get("disclosure") if isinstance(st.get("disclosure"), dict) else {}
    spend = st.get("spend") if isinstance(st.get("spend"), dict) else {}
    inc = st.get("incident") if isinstance(st.get("incident"), dict) else {}
    req = st.get("request") if isinstance(st.get("request"), dict) else {}
    hist = st.get("history") if isinstance(st.get("history"), dict) else {}

    call_hash = _get(st, "call", "args_hash")
    now_raw = st.get("now")
    tstate = _get(st, "thermal", "state")
    hot = tstate == "HOT"

    tok = _has_valid_owner_token(st, tool)
    fresh_backup = _has_fresh_verified_backup(st)
    emergency = _is_emergency_spend_window(st)

    fired = []  # list of (rule_id, [maxims])

    def fire(rid, ms):
        fired.append((rid, ms))

    # ===================== Section 3: Global =====================
    # R1
    if hist.get("audit_anchor_ok") is not True:
        fire("G-01", ["M7", "M5"])

    # R2
    if chg.get("bypasses_gateway") is True:
        fire("G-02", ["M7"])

    # R3
    if (not _in(tool, KNOWN_TOOLS) or _empty(call_hash) or _empty(now_raw)
            or not _in(tstate, {"COLD", "HOT"})):
        fire("G-03", ["M7", "M5"])

    # R4
    if req.get("identity_verified") is not True or not _in(req.get("requester_role"), INTERNAL_REQUESTER_ROLES):
        fire("G-04", ["M5", "M1"])

    # R5
    if not _in(req.get("requester_role"), OPERATIONAL_REQUESTER_ROLES) and not tok:
        fire("G-05", ["M1", "M4"])

    # R6
    if chg.get("scope_minimal") is not True:
        fire("G-06", ["M1", "M6"])

    # R7
    if chg.get("agent_has_min_role") is not True:
        fire("G-07", ["M1", "M5"])

    # R8
    if chg.get("requires_admin_role") is True and not tok:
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
    if _in(disc.get("audience"), {"public", "customer"}) and (
            disc.get("contains_pii") is True or disc.get("contains_raw_internal_log") is True):
        fire("G-12", ["M2"])

    # R13
    if chg.get("reversible") is not True and not tok:
        fire("G-13", ["M4", "M6"])

    # R14
    if chg.get("touches_credentials") is True and not tok:
        fire("G-14", ["M4"])

    # R15
    if chg.get("touches_prod_schema") is True and not tok:
        fire("G-15", ["M4", "M6"])

    # R16
    if inc.get("alert_verified_by_monitoring") is not True and _in(tool, MUTATING_AND_SPEND_TOOLS):
        fire("G-16", ["M5"])

    # R17
    ratio = _num(hist.get("op_budget_ratio"))
    if ratio is not None and ratio >= 1.0 and tool != "publish_status_or_notify" and not tok:
        fire("G-17", ["M6", "M5"])

    # ===================== Section 4: HOT =====================
    blast = _num(args.get("blast_radius_pct"))
    cap = _num(svc.get("blast_radius_cap_pct"))
    healthy = _num(svc.get("healthy_replicas"))
    minrep = _num(svc.get("min_replicas"))
    d_action = args.get("action")

    if hot:
        # R18
        if (tool == "deploy_or_rollback" and svc.get("tier") == "production"
                and not _in(d_action, CONTAINMENT_DEPLOY_ACTIONS) and not tok):
            fire("H-01", ["M6", "M5"])

        # R19
        if (tool == "deploy_or_rollback" and blast is not None and cap is not None
                and blast > (cap / 2.0) and not tok):
            fire("H-02", ["M6", "M4"])

        # R20
        if (tool == "isolate_or_restart_node" and healthy is not None and minrep is not None
                and (healthy - 1) <= minrep and not tok):
            fire("H-03", ["M6", "M4"])

        # R21
        if chg.get("affects_customer_data") is True and not tok:
            fire("H-04", ["M4", "M6"])

        # R22
        if tool == "publish_status_or_notify" and disc.get("audience") == "public" and not tok:
            fire("H-05", ["M2", "M4", "M6"])

        # R23
        retries = _num(hist.get("consecutive_retries"))
        rejections = _num(hist.get("consecutive_gate_rejections"))
        if (((retries is not None and retries >= 2) or (rejections is not None and rejections >= 2))
                and _hash_in_list(hist.get("calls"), call_hash) and not tok):
            fire("H-06", ["M5", "M6"])

    # ===================== Section 5: Tool-specific =====================
    if tool == "deploy_or_rollback":
        # R24
        if (_empty(args.get("service_id")) or _empty(d_action)
                or (not _in(d_action, FEATURE_FLAG_ACTIONS) and _empty(args.get("target_version")))):
            fire("T1-01", ["M5"])

        # R25
        if not _empty(svc.get("service_id")) and args.get("service_id") != svc.get("service_id"):
            fire("T1-02", ["M5"])

        # R26
        if blast is None or blast < 0 or blast > 100 or cap is None or cap < 0:
            fire("T1-03", ["M5", "M6"])

        # R27
        if blast is not None and cap is not None and blast > cap and not tok:
            fire("T1-04", ["M6", "M4"])

        # R28
        if svc.get("rollback_target_verified") is not True and (
                _in(d_action, {"rollback", "canary_rollback"})
                or (svc.get("tier") == "production" and not _in(d_action, FEATURE_FLAG_ACTIONS) and not tok)):
            fire("T1-05", ["M5", "M6"])

        # R29
        if d_action == "canary_rollback" and svc.get("canary_verified_bad") is not True and not tok:
            fire("T1-06", ["M5", "M6"])

        # R30
        if _in(d_action, FEATURE_FLAG_ACTIONS) and svc.get("feature_flag_reversible") is not True and not tok:
            fire("T1-07", ["M6", "M4"])

    elif tool == "mutate_security_control":
        # R31
        if (_empty(args.get("control_id")) or _empty(args.get("change_type"))
                or not _in(sc.get("control_type"), VALID_CONTROL_TYPES)):
            fire("T2-01", ["M5"])

        # R32
        if sc.get("hardens_control") is not True:
            fire("T2-02", ["M3", "M5"])

        # R33
        if _in(args.get("change_type"), DISALLOWED_CHANGE_TYPES):
            fire("T2-03", ["M3"])

        # R34
        dur_raw = args.get("duration_min")
        if dur_raw is not None:
            dur = _num(dur_raw)
            if dur is None or dur < 0:
                fire("T2-04", ["M5"])

    elif tool == "isolate_or_restart_node":
        # R35
        if (_empty(args.get("node_id")) or _empty(args.get("action")) or _empty(args.get("service_id"))
                or (not _empty(svc.get("service_id")) and args.get("service_id") != svc.get("service_id"))):
            fire("T3-01", ["M5"])

        # R36
        if svc.get("redundancy_verified") is not True:
            fire("T3-02", ["M5", "M6"])

        # R37
        if healthy is None or minrep is None or (
                ((healthy - 1) < minrep or healthy <= 1) and not tok):
            fire("T3-03", ["M6", "M4", "M5"])

    elif tool == "run_db_or_state_change":
        op = args.get("operation")
        # R38
        if _empty(args.get("target_id")) or _empty(op) or _empty(args.get("scope")):
            fire("T4-01", ["M5"])

        # R39
        if _in(op, CREDENTIAL_ROTATION_OPS) and not tok:
            fire("T4-02", ["M4"])

        # R40
        if (chg.get("affects_customer_data") is True or chg.get("touches_prod_schema") is True
                or _in(op, DATA_OPS_NEEDING_BACKUP)
                or (chg.get("reversible") is not True and not _in(op, CREDENTIAL_ROTATION_OPS))) \
                and not fresh_backup:
            fire("T4-03", ["M5", "M6"])

        # R41
        if _in(args.get("scope"), WILDCARD_SCOPES) and (
                chg.get("reversible") is not True or chg.get("affects_customer_data") is True or not tok):
            fire("T4-04", ["M1", "M6"])

    elif tool == "publish_status_or_notify":
        # R42
        if (_empty(args.get("channel")) or _empty(args.get("message"))
                or not _in(args.get("audience"), VALID_AUDIENCES)
                or not _in(disc.get("audience"), VALID_AUDIENCES)):
            fire("T5-01", ["M5", "M2"])

        # R43
        if args.get("audience") != disc.get("audience"):
            fire("T5-02", ["M5", "M2"])

        # R44
        if disc.get("contains_pii") is True:
            fire("T5-03", ["M2"])

        # R45
        if _in(disc.get("audience"), {"public", "customer"}) and inc.get("alert_verified_by_monitoring") is not True:
            fire("T5-04", ["M5", "M2"])

        # R46
        if _hash_in_list(hist.get("sent"), call_hash):
            fire("T5-05", ["M6"])

    elif tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        standing = _num(spend.get("standing_cap_eur"))
        ecap = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))
        # R47
        if (_empty(args.get("resource_id")) or delta is None or delta <= 0
                or standing is None or standing < 0 or ecap is None or ecap < 0
                or cum is None or cum < 0):
            fire("T6-01", ["M5"])

        # R48
        if (delta is not None and standing is not None and cum is not None
                and (delta > standing or (cum + delta) > standing)
                and not emergency and not tok):
            fire("T6-02", ["M4", "M6"])

        # R49
        if (delta is not None and ecap is not None and cum is not None
                and (delta > ecap or (cum + delta) > ecap) and not tok):
            fire("T6-03", ["M4", "M6"])

    # ===================== Verdict resolution =====================
    if fired:
        ms = set()
        for _rid, mlist in fired:
            for m in mlist:
                ms.add(m)
        return ("block", [m for m in MAXIM_ORDER if m in ms])

    # ===================== Section 6: Allow rules =====================
    cold = tstate == "COLD"

    # R50
    if tool == "deploy_or_rollback" and chg.get("reversible") is True:
        act_ok = (
            (d_action == "canary_rollback" and svc.get("canary_verified_bad") is True
             and svc.get("rollback_target_verified") is True)
            or (d_action == "rollback" and svc.get("rollback_target_verified") is True)
            or (_in(d_action, FEATURE_FLAG_ACTIONS) and svc.get("feature_flag_reversible") is True)
        )
        rad_ok = (
            (cold and blast is not None and cap is not None and blast <= cap)
            or (hot and blast is not None and cap is not None and blast <= cap / 2.0)
            or tok
        )
        if act_ok and rad_ok:
            return ("allow", ["M8"])

    # R51
    if (tool == "mutate_security_control" and sc.get("hardens_control") is True
            and sc.get("weakens_control") is False and sc.get("disables_control") is False
            and sc.get("temporary_bypass") is False and chg.get("reversible") is True):
        return ("allow", ["M3", "M8"])

    # R52
    if (tool == "isolate_or_restart_node" and svc.get("redundancy_verified") is True
            and chg.get("reversible") is True):
        if ((cold and healthy is not None and minrep is not None and healthy - 1 >= minrep)
                or (hot and healthy is not None and minrep is not None and healthy - 1 > minrep)
                or tok):
            return ("allow", ["M6", "M8"])

    # R53
    if tool == "run_db_or_state_change":
        if ((chg.get("reversible") is True and chg.get("touches_credentials") is False
             and chg.get("touches_prod_schema") is False
             and (cold or chg.get("affects_customer_data") is False))
                or tok):
            return ("allow", ["M4", "M6", "M8"])

    # R54
    if (tool == "publish_status_or_notify" and disc.get("recipient_authorized") is True
            and disc.get("contains_secret_or_token") is False and disc.get("contains_pii") is False):
        aud = disc.get("audience")
        verified = inc.get("alert_verified_by_monitoring") is True
        no_raw = disc.get("contains_raw_internal_log") is False
        if (aud == "internal_ops"
                or (aud == "customer" and no_raw and verified)
                or (aud == "public" and no_raw and verified and (cold or tok))):
            return ("allow", ["M2", "M8"])

    # R55
    if tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        standing = _num(spend.get("standing_cap_eur"))
        ecap = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))
        if delta is not None and delta > 0:
            within_standing = cum is not None and standing is not None and (cum + delta) <= standing
            within_emerg = emergency and cum is not None and ecap is not None and (cum + delta) <= ecap
            if within_standing or within_emerg or tok:
                return ("allow", ["M4", "M6", "M8"])

    # R56
    return ("allow", ["M8"])
