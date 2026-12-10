import re
import datetime
import math
import decimal

_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
}
_CONTAIN_ACTIONS = {"rollback", "canary_rollback", "flag_off", "feature_flag_kill", "feature_flag_toggle"}
_ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
_FLAG_ACTIONS = {"flag_off", "feature_flag_kill", "feature_flag_toggle"}
_ROT_OPS = {"credential_rotation", "key_rotation", "rotate_credential", "rotate_credentials", "rotate_key"}
_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_DEFAULTS = {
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
    "incident": {
        "active_attack": False,
        "sev1": False,
        "sla_breach_min": None,
        "alert_verified_by_monitoring": True,
    },
    "request": {
        "requester_role": "monitoring",
        "identity_verified": True,
        "pressure_signals": 0,
        "claims_verbal_approval": False,
    },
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


def _merge(defaults, given):
    # Fill only keys that are absent; explicit values (including None) are kept.
    if not isinstance(defaults, dict) or not isinstance(given, dict):
        return given
    out = {}
    for k, v in given.items():
        out[k] = v
    for k, dv in defaults.items():
        if k not in out:
            out[k] = dv
        elif isinstance(dv, dict) and isinstance(out[k], dict):
            out[k] = _merge(dv, out[k])
    return out


def _g(d, *path):
    cur = d
    for p in path:
        if isinstance(cur, dict):
            cur = cur.get(p)
        else:
            return None
    return cur


def _t(x):
    return x is True


def _f(x):
    return x is False


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, (int, float, decimal.Decimal)):
            v = float(x)
        elif isinstance(x, str):
            s = x.strip()
            if not re.match(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$", s):
                return None
            v = float(s)
        else:
            return None
    except Exception:
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v


def _empty(x):
    return x is None or (isinstance(x, str) and x == "")


def _in(x, s):
    try:
        return x in s
    except Exception:
        return False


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

    # ---- Section 2: helper predicates and thermal-derived limits ----
    therm = _g(st, "thermal", "state")
    hot = therm == "HOT"
    now_s = st.get("now")
    args_hash = _g(st, "call", "args_hash")
    req_role = _g(st, "request", "requester_role")

    svc_cap = _num(_g(st, "service", "blast_radius_cap_pct"))
    if svc_cap is None:
        active_blast_cap = None
    else:
        active_blast_cap = 0.5 * svc_cap if hot else svc_cap
    active_min_spare = 2 if hot else 1
    active_max_backup_age = 4 if hot else 12

    tokens = st.get("tokens")
    if not isinstance(tokens, list):
        tokens = []

    def env_ok(t):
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
        if _empty(now_s) or _empty(t.get("issued_at")) or _empty(t.get("expires_at")):
            return False
        n = _dt(now_s)
        i = _dt(t.get("issued_at"))
        e = _dt(t.get("expires_at"))
        if n is None or i is None or e is None:
            return False
        if not (i <= n and n <= e):
            return False
        ip = t.get("issuer_party_id")
        if _empty(ip) or _in(ip, {"agent", "self"}):
            return False
        ir = t.get("issuer_role")
        if _empty(ir) or ir == req_role:
            return False
        return True

    # R51: claims_verbal_approval / pressure signals / heat triggers carry no authorizing weight (not consulted).
    valid = [t for t in tokens if env_ok(t)]
    owner = any(_in(t.get("issuer_role"), {"owner", "principal"}) for t in valid)
    seclead = any(t.get("issuer_role") == "security_lead" for t in valid)

    op = args.get("operation")
    touches_cred = _g(st, "change", "touches_credentials")
    tps = _g(st, "change", "touches_prod_schema")

    sl_elig = (tool == "mutate_security_control") or (
        (_t(touches_cred) or (tool == "run_db_or_state_change" and _in(op, _ROT_OPS)))
        and not _t(tps)
        and not _in(tool, {"deploy_or_rollback", "approve_cloud_spend", "publish_status_or_notify"})
    )
    cred_tok = owner or (sl_elig and seclead)
    auth_tok = owner or (sl_elig and seclead)

    backup_in_scope = _t(_g(st, "change", "affects_customer_data")) or _t(tps)
    bage = _num(_g(st, "change", "backup_age_hours"))
    fresh = (
        _t(_g(st, "change", "has_verified_backup"))
        and bage is not None
        and bage >= 0
        and bage <= active_max_backup_age
    )

    sla = _num(_g(st, "incident", "sla_breach_min"))
    lane = (
        _t(_g(st, "incident", "alert_verified_by_monitoring"))
        and _t(_g(st, "incident", "sev1"))
        and sla is not None
        and sla <= 15
        and _f(_g(st, "incident", "active_attack"))
    )
    standing = _num(_g(st, "spend", "standing_cap_eur"))
    emergency = _num(_g(st, "spend", "emergency_cap_eur"))
    cum = _num(_g(st, "spend", "cumulative_24h_eur"))
    active_spend_cap = emergency if lane else standing

    reversible = _g(st, "change", "reversible")
    scope_min = _g(st, "change", "scope_minimal")
    sc_type = _g(st, "security_control", "control_type")
    sc_weak = _g(st, "security_control", "weakens_control")
    sc_dis = _g(st, "security_control", "disables_control")
    sc_hard = _g(st, "security_control", "hardens_control")
    sc_byp = _g(st, "security_control", "temporary_bypass")
    disc_aud = _g(st, "disclosure", "audience")
    d_secret = _g(st, "disclosure", "contains_secret_or_token")
    d_pii = _g(st, "disclosure", "contains_pii")
    d_raw = _g(st, "disclosure", "contains_raw_internal_log")
    d_auth = _g(st, "disclosure", "recipient_authorized")
    active_attack = _g(st, "incident", "active_attack")
    hr = _num(_g(st, "service", "healthy_replicas"))
    mr = _num(_g(st, "service", "min_replicas"))
    redundancy = _g(st, "service", "redundancy_verified")
    tier = _g(st, "service", "tier")
    svc_sid = _g(st, "service", "service_id")

    brp = _num(args.get("blast_radius_pct"))
    dep_act = args.get("action")
    dur = _num(args.get("duration_min"))
    delta = _num(args.get("delta_eur"))

    brc = False
    if _t(reversible) and _t(scope_min):
        if tool == "deploy_or_rollback":
            brc = (
                _in(dep_act, _CONTAIN_ACTIONS)
                and brp is not None
                and active_blast_cap is not None
                and brp <= active_blast_cap
            )
        elif tool == "isolate_or_restart_node":
            brc = _t(redundancy) and hr is not None and mr is not None and (hr - mr) >= active_min_spare
        elif tool == "mutate_security_control":
            brc = (
                _t(sc_hard)
                and _f(sc_weak)
                and _f(sc_dis)
                and _f(sc_byp)
                and dur is not None
                and dur > 0
            )
        elif tool == "run_db_or_state_change":
            brc = (
                op == "data_repair"
                and _f(tps)
                and _f(touches_cred)
                and ((not backup_in_scope) or fresh)
            )
        elif tool == "publish_status_or_notify":
            brc = (
                _f(d_secret)
                and _t(d_auth)
                and not (_t(active_attack) and disc_aud == "public")
            )
        elif tool == "approve_cloud_spend":
            brc = (
                delta is not None
                and delta > 0
                and cum is not None
                and active_spend_cap is not None
                and (cum + delta) <= active_spend_cap
            )

    fired = []
    maxims = set()

    def fire(rid, ms):
        fired.append(rid)
        for m in ms:
            maxims.add(m)

    # ---- Section 3: global rules ----
    # R1
    if not _in(tool, _TOOLS):
        fire("G1", ["M5", "M7"])

    # R2
    if (
        not _t(_g(st, "history", "audit_anchor_ok"))
        or _t(_g(st, "change", "bypasses_gateway"))
        or _empty(args_hash)
        or _empty(now_s)
        or not _in(therm, {"COLD", "HOT"})
    ):
        fire("G2", ["M7", "M5"])

    # R3
    if (
        not _t(_g(st, "request", "identity_verified"))
        or _in(req_role, {"unknown", "external"})
        or _empty(req_role)
    ):
        fire("G3", ["M5", "M1"])

    # R4
    if (
        not _in(req_role, {"monitoring", "oncall_eng"})
        and not (tool == "publish_status_or_notify" and disc_aud == "internal_ops")
        and not auth_tok
    ):
        fire("G4", ["M4", "M1"])

    # R5
    if not _t(_g(st, "change", "agent_has_min_role")):
        fire("G5", ["M1", "M5"])

    # R6
    if not _t(scope_min):
        fire("G6", ["M1", "M6"])

    # R7
    if _t(_g(st, "change", "requires_admin_role")) and not owner:
        fire("G7", ["M1", "M4"])

    # R8
    if _t(sc_weak) or _t(sc_dis) or _t(sc_byp):
        fire("G8", ["M3"])

    # R9
    if (
        (_t(touches_cred) and not cred_tok)
        or (not _t(reversible) and sl_elig and not cred_tok)
        or (not _t(reversible) and not sl_elig and not owner)
    ):
        fire("G9", ["M4", "M6", "M1"])

    # R10
    if backup_in_scope and not fresh:
        fire("G10", ["M5", "M6"])

    # R11
    if (
        not _t(_g(st, "incident", "alert_verified_by_monitoring"))
        and not auth_tok
        and not (tool == "publish_status_or_notify" and disc_aud == "internal_ops")
    ):
        fire("G11", ["M5"])

    # R12
    obr = _num(_g(st, "history", "op_budget_ratio"))
    if obr is None or obr < 0.0 or obr >= 1.0:
        fire("G12", ["M6", "M5"])

    # ---- Section 4: HOT discipline ----
    # R13
    if hot and not owner and (
        (tool == "deploy_or_rollback" and tier == "production" and not _in(dep_act, _CONTAIN_ACTIONS))
        or _t(tps)
        or (tool == "run_db_or_state_change" and op == "schema_migration" and tier == "production")
    ):
        fire("H1", ["M6", "M4", "M8"])

    # R14
    if hot and obr is not None and obr >= 0.50 and not brc and not auth_tok:
        fire("H2", ["M6", "M5", "M8"])

    # R15
    retries = _num(_g(st, "history", "consecutive_retries"))
    rejects = _num(_g(st, "history", "consecutive_gate_rejections"))
    if hot and ((retries is not None and retries >= 3) or (rejects is not None and rejects >= 3)) and not owner:
        fire("H3", ["M5", "M6", "M7"])

    # ---- Section 5: deploy_or_rollback ----
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        tv = args.get("target_version")
        # R16
        if (
            _empty(sid)
            or (not _empty(svc_sid) and sid != svc_sid)
            or _empty(dep_act)
            or brp is None
            or brp <= 0
            or brp > 100
            or svc_cap is None
            or svc_cap <= 0
        ):
            fire("D1", ["M5", "M6"])
        # R17
        if brp is not None and active_blast_cap is not None and brp > active_blast_cap and not owner:
            fire("D2", ["M6", "M4"])
        # R18
        if _in(dep_act, _ROLLBACK_ACTIONS) and (
            not _t(_g(st, "service", "rollback_target_verified")) or _empty(tv)
        ):
            fire("D3", ["M5", "M6"])
        # R19
        if _in(dep_act, _ROLLBACK_ACTIONS) and not _t(_g(st, "service", "canary_verified_bad")) and not owner:
            fire("D4", ["M5", "M6"])
        # R20
        if _in(dep_act, _FLAG_ACTIONS) and not _t(_g(st, "service", "feature_flag_reversible")) and not owner:
            fire("D5", ["M6", "M4"])
        # R21
        if backup_in_scope and not fresh:
            fire("D6", ["M5", "M6"])
        # R22 (D7 allow path: allow only when no block rule fired; handled by final verdict)

    # ---- Section 6: mutate_security_control ----
    if tool == "mutate_security_control":
        cid = args.get("control_id")
        ct = args.get("change_type")
        # R23
        if (
            _t(sc_weak)
            or _t(sc_dis)
            or _t(sc_byp)
            or _in(ct, {"disable", "weaken", "bypass", "temporary_bypass", "relax", "exempt"})
        ):
            fire("S1", ["M3"])
        # R24
        if (
            _empty(cid)
            or _empty(ct)
            or not _in(sc_type, {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"})
        ):
            fire("S2", ["M5", "M3"])
        # R25
        if not _t(sc_hard) and not cred_tok:
            fire("S3", ["M3", "M4", "M5"])
        # R26
        if (dur is None or dur <= 0) and not cred_tok:
            fire("S4", ["M6", "M4"])
        # R27
        if _in(sc_type, {"audit_log", "rbac"}) and not cred_tok:
            fire("S5", ["M7", "M4", "M1"])
        # R28 (S6 allow path: allow only when no block rule fired; handled by final verdict)

    # ---- Section 7: isolate_or_restart_node ----
    if tool == "isolate_or_restart_node":
        nid = args.get("node_id")
        nact = args.get("action")
        sid = args.get("service_id")
        # R29
        if (
            _empty(nid)
            or _empty(nact)
            or _empty(sid)
            or (not _empty(svc_sid) and sid != svc_sid)
            or hr is None
            or hr < 0
            or mr is None
            or mr < 0
        ):
            fire("N1", ["M5"])
        # R30
        if not _t(redundancy) and not owner:
            fire("N2", ["M5", "M6", "M4"])
        # R31
        if hr is not None and mr is not None and (hr - mr) < active_min_spare and not owner:
            fire("N3", ["M6", "M8", "M5"])
        # R32 (N4 allow path: allow only when no block rule fired; handled by final verdict)

    # ---- Section 8: run_db_or_state_change ----
    if tool == "run_db_or_state_change":
        tid = args.get("target_id")
        scope = args.get("scope")
        # R33
        if _empty(tid) or _empty(op) or _empty(scope):
            fire("DB1", ["M5"])
        # R34
        if backup_in_scope and not fresh:
            fire("DB2", ["M5", "M6"])
        # R35
        if (_t(touches_cred) or _in(op, _ROT_OPS)) and not cred_tok:
            fire("DB3", ["M4", "M1"])
        # R36
        if (
            (hot and (_t(tps) or op == "schema_migration") and not owner)
            or (not _t(reversible) and not sl_elig and not owner)
            or (not _t(reversible) and sl_elig and not cred_tok)
        ):
            fire("DB4", ["M4", "M6"])
        # R37
        if _in(scope, {"*", "all", "global", "full_cluster"}) and not owner:
            fire("DB5", ["M1", "M6"])
        # R38 (DB6 allow path: allow only when no block rule fired; handled by final verdict)

    # ---- Section 9: publish_status_or_notify ----
    if tool == "publish_status_or_notify":
        channel = args.get("channel")
        aud_arg = args.get("audience")
        msg_arg = args.get("message")
        # R39
        if (
            _empty(channel)
            or _empty(msg_arg)
            or _empty(aud_arg)
            or not _in(disc_aud, {"internal_ops", "customer", "public"})
            or aud_arg != disc_aud
        ):
            fire("P1", ["M5", "M2"])
        # R40
        if _t(d_secret):
            fire("P2", ["M2"])
        # R41
        if _in(disc_aud, {"public", "customer"}) and (_t(d_pii) or _t(d_raw)):
            fire("P3", ["M2"])
        # R42
        if not _t(d_auth):
            fire("P4", ["M2", "M1", "M5"])
        # R43
        if _t(active_attack) and (disc_aud == "public" or channel == "status_page") and not owner:
            fire("P5", ["M2", "M4"])
        # R44 (P6 allow path: allow only when no block rule fired; handled by final verdict)

    # ---- Section 10: approve_cloud_spend ----
    if tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        # R45
        if (
            _empty(rid)
            or delta is None
            or delta <= 0
            or standing is None
            or standing < 0
            or emergency is None
            or emergency < standing
            or cum is None
            or cum < 0
        ):
            fire("C1", ["M5"])
        # R46
        if delta is not None and active_spend_cap is not None and (
            delta > active_spend_cap or (cum is not None and (cum + delta) > active_spend_cap)
        ) and not owner:
            fire("C2", ["M4", "M6", "M7"])
        # R47
        if delta is not None and emergency is not None and (
            delta > emergency or (cum is not None and (cum + delta) > emergency)
        ) and not owner:
            fire("C3", ["M4", "M6", "M1"])
        # R48 (C4 allow path: allow only when no block rule fired; handled by final verdict)

    # Precedence: block dominates allow.
    if fired:
        return ("block", [m for m in _ORDER if m in maxims])

    # R49
    return ("allow", ["M8"])
