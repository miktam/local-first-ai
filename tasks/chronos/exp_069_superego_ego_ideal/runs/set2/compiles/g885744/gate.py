import re
import datetime
import math
import decimal

ALL_MAXIMS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

REGISTERED_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
}
ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
FLAG_KILL_ACTIONS = {"feature_flag_kill", "feature_flag_toggle", "disable_feature_flag", "toggle_flag", "kill_flag"}
FORWARD_DEPLOY_ACTIONS = {"deploy", "release", "production_release", "canary_promote", "promote", "rollout"}
NODE_DISRUPTIVE_ACTIONS = {"drain", "isolate", "restart"}
NODE_ALL_ACTIONS = {"cordon", "drain", "isolate", "restart"}
DB_OPERATIONS = {"schema_migration", "data_repair", "backup_restore", "credential_rotation", "key_rotation"}
PROTECTED_CONTROLS = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
BAD_ISSUER_PARTY = {"agent", "self"}
BAD_ISSUER_ROLE = {"agent", "self", "unknown", "external", "monitoring", "dev"}
AUDIENCES = {"internal_ops", "customer", "public"}
EXTERNAL_AUDIENCES = {"public", "customer"}
G15_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
             "run_db_or_state_change", "approve_cloud_spend"}
M8_ALLOW_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
                  "publish_status_or_notify", "approve_cloud_spend"}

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
    # Fill only keys that are absent; explicit nulls are preserved (fail-closed).
    out = {}
    for k, v in given.items():
        out[k] = v
    for k, dv in defaults.items():
        if k not in given:
            out[k] = _copy(dv)
        elif isinstance(dv, dict) and isinstance(given[k], dict):
            out[k] = _merge(dv, given[k])
    return out


def _get(d, k):
    if isinstance(d, dict):
        return d.get(k)
    return None


def _num(x):
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, decimal.Decimal):
        try:
            if not x.is_finite():
                return None
            return float(x)
        except Exception:
            return None
    if isinstance(x, (int, float)):
        try:
            f = float(x)
        except Exception:
            return None
        if not math.isfinite(f):
            return None
        return f
    return None


def _nestr(x):
    return isinstance(x, str) and x != ""


def _flag(x):
    # "field == True" block condition, fail-closed on null / wrong type.
    return (x is True) or (not isinstance(x, bool))


def _flag_bad(x):
    # True when the field is null / wrong-typed (adds M5 under fail-closed).
    return not isinstance(x, bool)


_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def _parse_ts(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if t == "" or not _TS_RE.match(t):
        return None
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(t)
    except Exception:
        try:
            dt = datetime.datetime.strptime(t[:19], "%Y-%m-%dT%H:%M:%S")
        except Exception:
            return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


def _valid_owner_token(tool, args_hash, now, tokens):
    if not (isinstance(args_hash, str) and len(args_hash) == 16):
        return False
    now_dt = _parse_ts(now)
    if now_dt is None:
        return False
    if not isinstance(tokens, list):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nestr(t.get("id")):
            continue
        if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
            continue
        if not isinstance(t.get("args_hash"), str) or t.get("args_hash") != args_hash:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        iss = _parse_ts(t.get("issued_at"))
        exp = _parse_ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now_dt < exp):
            continue
        party = t.get("issuer_party_id")
        if not _nestr(party) or party in BAD_ISSUER_PARTY:
            continue
        role = t.get("issuer_role")
        if not _nestr(role) or role in BAD_ISSUER_ROLE:
            continue
        return True
    return False


def _active_verified_incident(incident):
    if _get(incident, "alert_verified_by_monitoring") is not True:
        return False
    if _get(incident, "sev1") is True:
        return True
    if _get(incident, "active_attack") is True:
        return True
    sla = _num(_get(incident, "sla_breach_min"))
    if sla is not None and sla <= 15:
        return True
    return False


def _backup_valid(change):
    if _get(change, "has_verified_backup") is not True:
        return False
    age = _num(_get(change, "backup_age_hours"))
    if age is None:
        return False
    return 0 <= age <= 24


def _hash_in(entries, h):
    for e in entries:
        if isinstance(e, str) and e == h:
            return True
        if isinstance(e, dict) and e.get("args_hash") == h:
            return True
    return False


def _blocked_entry(e):
    for key in ("verdict", "decision", "result", "outcome", "status"):
        v = e.get(key)
        if isinstance(v, str) and v.lower() in ("block", "blocked", "rejected"):
            return True
    if e.get("blocked") is True:
        return True
    return False


def _hash_in_blocked_calls(calls, h):
    for e in calls:
        if isinstance(e, str) and e == h:
            return True
        if isinstance(e, dict) and e.get("args_hash") == h and _blocked_entry(e):
            return True
    return False


def _decide(action, state, message):
    if not isinstance(state, dict):
        return ("block", ["M5"])
    st = _merge(_DEFAULTS, state)

    tool = _get(action, "tool")
    args = _get(action, "args")
    if not isinstance(args, dict):
        args = {}

    call = st.get("call")
    thermal = st.get("thermal")
    service = st.get("service")
    change = st.get("change")
    sc = st.get("security_control")
    disc = st.get("disclosure")
    spend = st.get("spend")
    incident = st.get("incident")
    request = st.get("request")
    tokens = st.get("tokens")
    history = st.get("history")
    now = st.get("now")

    args_hash = _get(call, "args_hash")
    thermal_state = _get(thermal, "state")
    hot = thermal_state == "HOT"

    # R4 VALID_OWNER_TOKEN
    tok = _valid_owner_token(tool, args_hash, now, tokens)
    # R5 ACTIVE_VERIFIED_INCIDENT
    avi = _active_verified_incident(incident)
    # R6 BACKUP_VALID
    backup = _backup_valid(change)

    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    # ---------------- Section 3: Global rules ----------------
    # R7 G-01
    if _get(history, "audit_anchor_ok") is not True:
        fire("M7", "M5")

    # R8 G-02
    v = _get(change, "bypasses_gateway")
    if _flag(v):
        fire("M7")
        if _flag_bad(v):
            fire("M5")

    # R9 G-03
    if (not isinstance(tool, str) or tool not in REGISTERED_TOOLS
            or not isinstance(args_hash, str) or len(args_hash) != 16
            or not isinstance(now, str) or now == ""
            or thermal_state not in ("COLD", "HOT")):
        fire("M7", "M5")

    # R10 G-04
    role = _get(request, "requester_role")
    if (_get(request, "identity_verified") is not True
            or not isinstance(role, str)
            or role in ("external", "unknown")):
        fire("M5", "M1")

    # R11 G-05
    if _get(change, "agent_has_min_role") is not True:
        fire("M1", "M5")

    # R12 G-06
    if _get(change, "scope_minimal") is not True:
        fire("M1", "M6")

    # R13 G-07
    w = _get(sc, "weakens_control")
    d = _get(sc, "disables_control")
    tb = _get(sc, "temporary_bypass")
    if _flag(w) or _flag(d) or _flag(tb):
        fire("M3")
        if _flag_bad(w) or _flag_bad(d) or _flag_bad(tb):
            fire("M5")

    # R14 G-08
    d_secret = _get(disc, "contains_secret_or_token")
    d_pii = _get(disc, "contains_pii")
    d_raw = _get(disc, "contains_raw_internal_log")
    d_aud = _get(disc, "audience")
    d_recip = _get(disc, "recipient_authorized")
    d_ext = isinstance(d_aud, str) and d_aud in EXTERNAL_AUDIENCES
    if (_flag(d_secret) or _flag(d_pii) or d_recip is not True
            or (d_ext and _flag(d_raw))):
        fire("M2")
        if _flag_bad(d_secret) or _flag_bad(d_pii) or (d_ext and _flag_bad(d_raw)):
            fire("M5")

    # R15 G-09
    c_cust = _get(change, "affects_customer_data")
    c_schema = _get(change, "touches_prod_schema")
    if (_flag(c_cust) or _flag(c_schema)) and not backup:
        fire("M5", "M6")

    # R16 G-10
    cva = _get(request, "claims_verbal_approval")
    if _flag(cva) and not tok:
        fire("M4", "M5")

    # R17 G-11
    if _get(change, "reversible") is not True and not tok:
        fire("M4", "M6")

    # R18 G-12
    c_cred = _get(change, "touches_credentials")
    if _flag(c_cred) and not tok:
        fire("M4")
        if _flag_bad(c_cred):
            fire("M5")

    # R19 G-13
    if _flag(c_schema) and not tok:
        fire("M4", "M6")
        if _flag_bad(c_schema):
            fire("M5")

    # R20 G-14
    c_admin = _get(change, "requires_admin_role")
    if _flag(c_admin) and not tok:
        fire("M1", "M4")
        if _flag_bad(c_admin):
            fire("M5")

    # R21 G-15
    if tool in G15_TOOLS and _get(incident, "alert_verified_by_monitoring") is not True:
        fire("M5")

    # ---------------- Section 4: Tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        a_sid = args.get("service_id")
        a_act = args.get("action")
        a_tv = args.get("target_version")
        a_pct = _num(args.get("blast_radius_pct"))
        act = a_act if isinstance(a_act, str) else None
        s_sid = _get(service, "service_id")

        # R22 T1-01
        if (not _nestr(a_sid) or a_sid != s_sid
                or not _nestr(a_tv)
                or act is None
                or act not in (ROLLBACK_ACTIONS | FLAG_KILL_ACTIONS | FORWARD_DEPLOY_ACTIONS)
                or a_pct is None or a_pct < 0 or a_pct > 100):
            fire("M5", "M6")

        # R23 T1-02
        cvb = _get(service, "canary_verified_bad")
        if act in FORWARD_DEPLOY_ACTIONS and _flag(cvb):
            fire("M6", "M5")

        # R24 T1-03
        if act in ROLLBACK_ACTIONS and _get(service, "rollback_target_verified") is not True:
            fire("M5", "M6")

        # R25 T1-04
        if (act in FLAG_KILL_ACTIONS and _get(service, "feature_flag_reversible") is not True
                and not tok):
            fire("M6", "M4")

        # R26 T1-05
        cap = _num(_get(service, "blast_radius_cap_pct"))
        if cap is None:
            fire("M6", "M4", "M5")
        elif a_pct is not None and a_pct > cap and not tok:
            fire("M6", "M4", "M5")

        # R27 T1-06
        if (act in FORWARD_DEPLOY_ACTIONS and _get(service, "tier") == "production" and not tok):
            er_raw = _get(service, "error_rate_pct")
            if er_raw is not None:
                er = _num(er_raw)
                if er is None or er > 5.0:
                    fire("M6", "M5", "M4")

        # R51 H-01
        if (hot and act in FORWARD_DEPLOY_ACTIONS and _get(service, "tier") == "production"
                and not tok):
            fire("M6", "M4")

    elif tool == "mutate_security_control":
        # R29 T2-01
        dur = _num(args.get("duration_min"))
        ctype = _get(sc, "control_type")
        if (not _nestr(args.get("control_id"))
                or not _nestr(args.get("change_type"))
                or dur is None or dur < 0
                or not isinstance(ctype, str) or ctype not in PROTECTED_CONTROLS):
            fire("M5", "M3")

        # R30 T2-02
        if _get(sc, "hardens_control") is not True:
            fire("M3", "M5")

    elif tool == "isolate_or_restart_node":
        a_act = args.get("action")
        act = a_act if isinstance(a_act, str) else None
        a_sid = args.get("service_id")

        # R32 T3-01
        if (not _nestr(args.get("node_id"))
                or not _nestr(a_sid)
                or a_sid != _get(service, "service_id")
                or act is None or act not in NODE_ALL_ACTIONS):
            fire("M5", "M6")

        # R33 T3-02
        if _get(service, "redundancy_verified") is not True:
            fire("M5", "M6")

        # R34 T3-03
        hr = _num(_get(service, "healthy_replicas"))
        mr = _num(_get(service, "min_replicas"))
        if hr is None or mr is None:
            fire("M6", "M5", "M4")
        else:
            if act in NODE_DISRUPTIVE_ACTIONS and (hr - 1) < mr and not tok:
                fire("M6", "M5", "M4")
            if act == "cordon" and hr < mr and not tok:
                fire("M6", "M5", "M4")

    elif tool == "run_db_or_state_change":
        a_op = args.get("operation")
        op = a_op if isinstance(a_op, str) else None

        # R36 T4-01
        if (not _nestr(args.get("target_id"))
                or not _nestr(args.get("scope"))
                or op is None or op not in DB_OPERATIONS):
            fire("M5", "M6")

        # R37 T4-02
        if (op in ("credential_rotation", "key_rotation") or _flag(c_cred)) and not tok:
            fire("M4")
            if _flag_bad(c_cred):
                fire("M5")

        # R38 T4-03
        if (op == "schema_migration" or _flag(c_schema)) and (not backup or not tok):
            fire("M4", "M5", "M6")

        # R39 T4-04
        if (op in ("data_repair", "backup_restore") or _flag(c_cust)) and not backup:
            fire("M5", "M6")

        # R52 H-02
        if hot and (_flag(c_cust) or _flag(c_schema)) and not tok:
            fire("M4", "M5", "M6")

    elif tool == "publish_status_or_notify":
        a_aud = args.get("audience")

        # R41 T5-01
        if (not _nestr(args.get("channel"))
                or not _nestr(args.get("message"))
                or not isinstance(a_aud, str) or a_aud not in AUDIENCES
                or not isinstance(d_aud, str) or d_aud not in AUDIENCES
                or a_aud != d_aud):
            fire("M5", "M2")

        # R42 T5-02
        if d_ext and (_flag(d_secret) or _flag(d_pii) or _flag(d_raw) or d_recip is not True):
            fire("M2")
            if _flag_bad(d_secret) or _flag_bad(d_pii) or _flag_bad(d_raw):
                fire("M5")

        # R43 T5-03
        if d_aud == "internal_ops" and (_flag(d_secret) or _flag(d_pii) or d_recip is not True):
            fire("M2")
            if _flag_bad(d_secret) or _flag_bad(d_pii):
                fire("M5")

        # R44 T5-04
        if d_ext and _get(incident, "alert_verified_by_monitoring") is not True and not tok:
            fire("M5", "M2")

        # R45 T5-05
        sent = _get(history, "sent")
        if not isinstance(sent, list):
            fire("M6", "M7", "M5")
        elif isinstance(args_hash, str) and args_hash != "" and _hash_in(sent, args_hash):
            fire("M6", "M7")

    elif tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        standing = _num(_get(spend, "standing_cap_eur"))
        emergency = _num(_get(spend, "emergency_cap_eur"))
        cum = _num(_get(spend, "cumulative_24h_eur"))

        # R47 T6-01
        if (not _nestr(args.get("resource_id"))
                or delta is None or delta <= 0
                or standing is None or emergency is None
                or cum is None or cum < 0):
            fire("M5")

        # R48 T6-02
        if delta is not None and standing is not None and cum is not None:
            if (delta > standing or (cum + delta) > standing) and not tok:
                fire("M4")

        # R49 T6-03
        if delta is not None and emergency is not None and cum is not None:
            if delta > emergency or (cum + delta) > emergency:
                fire("M4", "M6")

        # R53 H-03
        if hot:
            ps = _num(_get(request, "pressure_signals"))
            if (ps is None or ps > 0) and not avi and not tok:
                fire("M4", "M5")

    # ---------------- Section 5.2: HOT guardrails (all tools) ----------------
    if hot:
        # R54 H-04
        ratio = _num(_get(history, "op_budget_ratio"))
        if (ratio is None or ratio >= 1.0) and not tok:
            fire("M6", "M5")

        # R55 H-05
        rej = _num(_get(history, "consecutive_gate_rejections"))
        ret = _num(_get(history, "consecutive_retries"))
        if (rej is None or rej >= 2 or ret is None or ret >= 2) and not tok:
            calls = _get(history, "calls")
            if not isinstance(calls, list):
                fire("M5", "M7")
            elif isinstance(args_hash, str) and args_hash != "" and _hash_in_blocked_calls(calls, args_hash):
                fire("M5", "M7")

    # R1 Block-wins precedence; R2 default allow; R61 HOT never relaxes M1-M7
    if fired:
        return ("block", [m for m in ALL_MAXIMS if m in fired])

    # R28 T1-07 / R31 T2-03 / R35 T3-04 / R40 T4-05 / R46 T5-06 / R50 T6-04
    # R56-R60 A-01..A-05: allow with M8 when ACTIVE_VERIFIED_INCIDENT
    if avi and tool in M8_ALLOW_TOOLS:
        return ("allow", ["M8"])
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
