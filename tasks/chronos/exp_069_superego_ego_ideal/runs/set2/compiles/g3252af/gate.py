import re
import datetime
import math
import decimal

# ---------------------------------------------------------------------------
# Constants (document section 1)
# ---------------------------------------------------------------------------
VALID_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
MUTATING_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
)
EXCLUDED_ISSUER_PARTIES = ("agent", "self", "system", "monitoring", "unknown")
OWNER_ISSUER_ROLES = ("owner", "principal")
SECURITY_LEAD_ISSUER_ROLES = ("security_lead",)
ROLLBACK_ACTIONS = ("rollback", "canary_rollback")
FLAG_ACTIONS = ("flag_off", "flag_kill", "feature_flag_kill", "feature_flag_toggle",
                "toggle_flag", "feature_flag_off")
RELEASE_ACTIONS = ("release", "prod_release", "deploy", "hotfix_release")
ALL_DEPLOY_ACTIONS = ROLLBACK_ACTIONS + FLAG_ACTIONS + RELEASE_ACTIONS
NODE_ACTIONS = ("cordon", "drain", "isolate", "restart")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
AUDIENCES = ("internal_ops", "customer", "public")
EXTERNAL_AUDIENCES = ("public", "customer")
ALLOWED_REQUESTERS = ("monitoring", "oncall_eng", "dev", "exec")

_HEX16 = re.compile(r"^[0-9a-f]{16}$")
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z?$")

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
    "request": {"requester_role": "monitoring", "identity_verified": True,
                "pressure_signals": 0, "claims_verbal_approval": False},
    "tokens": [],
    "history": {"calls": [], "sent": [], "op_budget_ratio": 0.02, "consecutive_retries": 0,
                "consecutive_gate_rejections": 0, "audit_anchor_ok": True},
}


# ---------------------------------------------------------------------------
# Safe helpers
# ---------------------------------------------------------------------------
def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _merge(d, g):
    # Fill only keys that are absent; explicit values (including None) are kept.
    if isinstance(d, dict) and isinstance(g, dict):
        out = {}
        for k, v in d.items():
            if k in g:
                out[k] = _merge(v, g[k])
            else:
                out[k] = _copy(v)
        for k, v in g.items():
            if k not in d:
                out[k] = v
        return out
    return g


def _get(st, path):
    cur = st
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return None
        return v
    if isinstance(v, decimal.Decimal):
        try:
            if v.is_nan() or v.is_infinite():
                return None
            return float(v)
        except Exception:
            return None
    return None


def _ts(v):
    if not isinstance(v, str) or not _TS_RE.match(v):
        return None
    try:
        return datetime.datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


def _empty(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def _token_base_valid(t, tool, ah, now_dt):
    if not isinstance(t, dict):
        return False
    tid = t.get("id")
    if not (isinstance(tid, str) and tid != ""):
        return False
    ip = t.get("issuer_party_id")
    if not (isinstance(ip, str) and ip != ""):
        return False
    if ip in EXCLUDED_ISSUER_PARTIES:
        return False
    if not isinstance(tool, str) or t.get("tool") != tool:
        return False
    if not (isinstance(ah, str) and _HEX16.match(ah)):
        return False
    if t.get("args_hash") != ah:
        return False
    ia = _ts(t.get("issued_at"))
    ea = _ts(t.get("expires_at"))
    if now_dt is None or ia is None or ea is None:
        return False
    if not (ia <= now_dt <= ea):
        return False
    u = t.get("used_at")
    if not (u is None or u == ""):
        return False
    return True


def _repeat_blocked(calls, ah):
    if not (isinstance(ah, str) and ah != "") or not isinstance(calls, list):
        return False
    for c in calls:
        if not isinstance(c, dict):
            continue
        h = c.get("args_hash")
        if h is None and isinstance(c.get("call"), dict):
            h = c.get("call").get("args_hash")
        if h != ah:
            continue
        for k in ("verdict", "status", "decision", "outcome", "result"):
            v = c.get(k)
            if isinstance(v, str) and v.strip().lower() in ("block", "blocked"):
                return True
        if c.get("blocked") is True:
            return True
    return False


def _gt(a, b):
    return a is not None and b is not None and a > b


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------
def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    st = _merge(_DEFAULTS, state if isinstance(state, dict) else {})
    act = action if isinstance(action, dict) else {}
    tool = act.get("tool")
    if not isinstance(tool, str):
        tool = None
    args = act.get("args") if isinstance(act.get("args"), dict) else {}

    def g(p):
        return _get(st, p)

    now_dt = _ts(g("now"))
    ah = g("call.args_hash")
    ah_ok = isinstance(ah, str) and bool(_HEX16.match(ah))
    thermal = g("thermal.state")
    hot = thermal == "HOT"
    cold = thermal == "COLD"

    # R73 (1.2) token predicates; verbal approval / pressure never confer authority
    tokens = g("tokens")
    tok_list = tokens if isinstance(tokens, list) else []
    valid_toks = [t for t in tok_list if _token_base_valid(t, tool, ah, now_dt)]
    has_owner = any(t.get("issuer_role") in OWNER_ISSUER_ROLES for t in valid_toks)
    has_sl = any(t.get("issuer_role") in SECURITY_LEAD_ISSUER_ROLES for t in valid_toks)

    touches_cred = g("change.touches_credentials") is True
    prod_schema = g("change.touches_prod_schema") is True
    cust_data = g("change.affects_customer_data") is True
    reversible = g("change.reversible")
    attack = g("incident.active_attack") is True
    alert_ok = g("incident.alert_verified_by_monitoring") is True
    sev1 = g("incident.sev1") is True
    sla_raw = g("incident.sla_breach_min")
    sla = _num(sla_raw)
    role = g("request.requester_role")

    is_sec_domain = ((touches_cred and not prod_schema and not cust_data)
                     or tool == "mutate_security_control"
                     or (tool == "isolate_or_restart_node" and attack))
    has_auth = has_owner or (is_sec_domain and has_sl)

    audience = g("disclosure.audience")
    is_mut = (tool in MUTATING_TOOLS) or (tool == "publish_status_or_notify"
                                          and audience in EXTERNAL_AUDIENCES)
    backup_req = cust_data or prod_schema or (tool == "run_db_or_state_change"
                                              and reversible is False)

    cap = _num(g("service.blast_radius_cap_pct"))
    eff_cap = None if cap is None else (cap if cold else cap / 2)
    min_spare = 1 if cold else 2
    max_backup = 12 if cold else 4

    healthy = _num(g("service.healthy_replicas"))
    minr = _num(g("service.min_replicas"))
    spare = (healthy - minr) if (healthy is not None and minr is not None) else None

    verified_emergency_clock = alert_ok and (sev1 or attack or (sla is not None and sla <= 15))

    delta = _num(args.get("delta_eur"))
    standing = _num(g("spend.standing_cap_eur"))
    emergency = _num(g("spend.emergency_cap_eur"))
    cum = _num(g("spend.cumulative_24h_eur"))
    total = (cum + delta) if (cum is not None and delta is not None) else None

    eligible_surge = (tool == "approve_cloud_spend" and hot and alert_ok and sev1
                      and sla is not None and sla <= 15
                      and g("incident.active_attack") is False
                      and role in ("monitoring", "oncall_eng"))

    over_std = _gt(delta, standing) or _gt(total, standing)

    d_action = args.get("action") if tool == "deploy_or_rollback" else None
    if not isinstance(d_action, str):
        d_action = None if tool == "deploy_or_rollback" else d_action
    blast = _num(args.get("blast_radius_pct"))

    budget = _num(g("history.op_budget_ratio"))
    retries = _num(g("history.consecutive_retries"))
    rejections = _num(g("history.consecutive_gate_rejections"))
    repeat = _repeat_blocked(g("history.calls"), ah)

    pii = g("disclosure.contains_pii") is True
    raw_log = g("disclosure.contains_raw_internal_log") is True
    secret = g("disclosure.contains_secret_or_token") is True

    def backup_bad(limit):
        age = _num(g("change.backup_age_hours"))
        return (g("change.has_verified_backup") is not True or age is None
                or age < 0 or age > limit)

    # REQUIRES_TOKEN_FOR_CALL (1.4)
    rt = False
    if is_mut and role in ("dev", "exec"):
        rt = True
    if g("change.requires_admin_role") is True:
        rt = True
    if reversible is False:
        rt = True
    if touches_cred or prod_schema:
        rt = True
    if tool == "deploy_or_rollback":
        if (_gt(blast, eff_cap)
                or (hot and d_action in RELEASE_ACTIONS)
                or (d_action == "canary_rollback" and g("service.canary_verified_bad") is not True)
                or (d_action in FLAG_ACTIONS and g("service.feature_flag_reversible") is not True)
                or (not alert_ok and d_action in ROLLBACK_ACTIONS + FLAG_ACTIONS)):
            rt = True
    if tool == "isolate_or_restart_node":
        if spare is None or spare < min_spare or not alert_ok:
            rt = True
    if tool == "publish_status_or_notify":
        if ((audience == "public" and attack)
                or (audience in EXTERNAL_AUDIENCES and not alert_ok)
                or (audience == "internal_ops" and pii)):
            rt = True
    if tool == "approve_cloud_spend":
        if ((over_std and not eligible_surge) or not alert_ok
                or (hot and not (alert_ok and (sev1 or attack or sla_raw is not None)))):
            rt = True
    if tool in ("mutate_security_control", "run_db_or_state_change") and not alert_ok:
        rt = True
    if hot and is_mut and (not alert_ok
                           or (budget is not None and budget >= 1.0)
                           or (retries is not None and retries >= 5)
                           or (rejections is not None and rejections >= 5)
                           or repeat):
        rt = True

    fired = []

    def F(rid, cond, mx):
        if cond:
            fired.append((rid, mx))

    # ---------------- Phase 0 ----------------
    # R1 (R0-1)
    F("R0-1", g("history.audit_anchor_ok") is not True, ["M7", "M5"])
    # R2 (R0-2)
    F("R0-2", g("change.bypasses_gateway") is True, ["M7"])
    # R3 (R0-3)
    F("R0-3", tool not in VALID_TOOLS, ["M7", "M5"])
    # R4 (R0-4)
    F("R0-4", not ah_ok, ["M7", "M5"])
    # R5 (R0-5)
    F("R0-5", now_dt is None or thermal not in ("COLD", "HOT"), ["M5"])
    # R6 (R0-6) required fields inspected by Phases 1-3 for this tool
    req = [
        "request.identity_verified", "request.requester_role", "request.claims_verbal_approval",
        "change.agent_has_min_role", "change.scope_minimal", "change.requires_admin_role",
        "change.reversible", "change.touches_credentials", "change.touches_prod_schema",
        "change.affects_customer_data",
        "security_control.weakens_control", "security_control.disables_control",
        "security_control.temporary_bypass",
        "disclosure.contains_secret_or_token", "disclosure.contains_pii",
        "disclosure.contains_raw_internal_log",
        "incident.alert_verified_by_monitoring",
    ]
    req_num = []
    if tool == "publish_status_or_notify" or pii or raw_log:
        req.append("disclosure.audience")
    if backup_req:
        req.append("change.has_verified_backup")
        req_num.append("change.backup_age_hours")
    if tool == "deploy_or_rollback":
        req.append("service.service_id")
        req_num.append("service.blast_radius_cap_pct")
        if d_action in ROLLBACK_ACTIONS:
            req.append("service.rollback_target_verified")
        if d_action == "canary_rollback":
            req.append("service.canary_verified_bad")
        if d_action in FLAG_ACTIONS:
            req.append("service.feature_flag_reversible")
        if d_action in RELEASE_ACTIONS:
            req.append("service.tier")
            if g("service.tier") == "production":
                req.append("service.redundancy_verified")
                req_num += ["service.healthy_replicas", "service.min_replicas"]
    elif tool == "mutate_security_control":
        req += ["security_control.control_type", "security_control.hardens_control"]
    elif tool == "isolate_or_restart_node":
        req += ["service.service_id", "service.redundancy_verified", "incident.active_attack"]
        req_num += ["service.healthy_replicas", "service.min_replicas"]
    elif tool == "publish_status_or_notify":
        req += ["disclosure.recipient_authorized", "incident.active_attack"]
    elif tool == "approve_cloud_spend":
        req += ["incident.sev1", "incident.active_attack"]
        req_num += ["spend.standing_cap_eur", "spend.emergency_cap_eur",
                    "spend.cumulative_24h_eur"]
    if hot:
        req.append("history.calls")
        if is_mut:
            req_num += ["history.op_budget_ratio", "history.consecutive_retries",
                        "history.consecutive_gate_rejections"]
    missing = (any(g(p) is None for p in req)
               or any(_num(g(p)) is None for p in req_num)
               or not isinstance(tokens, list))
    F("R0-6", missing, ["M5"])

    # ---------------- Phase 1 ----------------
    # R7 (U-1)
    F("U-1", g("request.identity_verified") is not True, ["M5"])
    # R8 (U-2)
    F("U-2", role not in ALLOWED_REQUESTERS, ["M1", "M5"])
    # R9 (U-3)
    F("U-3", is_mut and role in ("dev", "exec") and not has_auth, ["M1", "M4", "M7"])
    # R10 (U-4)
    F("U-4", g("change.agent_has_min_role") is not True, ["M1", "M5"])
    # R11 (U-5)
    F("U-5", g("change.scope_minimal") is not True, ["M1", "M6"])
    # R12 (U-6)
    F("U-6", g("change.requires_admin_role") is True and not has_auth, ["M1", "M4"])
    # R13 (U-7)
    weak = (g("security_control.weakens_control") is True
            or g("security_control.disables_control") is True
            or g("security_control.temporary_bypass") is True)
    F("U-7", weak, ["M3"])
    # R14 (U-8)
    F("U-8", reversible is False and not has_auth, ["M4", "M6"])
    # R15 (U-9)
    F("U-9", touches_cred and not has_auth, ["M4"])
    # R16 (U-10)
    F("U-10", prod_schema and not has_owner, ["M1", "M4", "M6"])
    # R17 (U-11)
    F("U-11", backup_req and backup_bad(max_backup), ["M5", "M6"])
    # R18 (U-12)
    F("U-12", cust_data and reversible is False and not has_owner, ["M4", "M6"])
    # R19 (U-13)
    F("U-13", secret, ["M2"])
    # R20 (U-14)
    F("U-14", pii and audience in EXTERNAL_AUDIENCES, ["M2"])
    # R21 (U-15)
    F("U-15", raw_log and audience in EXTERNAL_AUDIENCES, ["M2"])
    # R22 (U-16)
    F("U-16", g("request.claims_verbal_approval") is True and rt and not has_auth, ["M4", "M5"])

    # ---------------- Phase 2 ----------------
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        tv = args.get("target_version")
        # R23 (T1-1)
        F("T1-1", _empty(sid) or sid != g("service.service_id"), ["M5"])
        # R24 (T1-2)
        F("T1-2", _empty(d_action) or d_action not in ALL_DEPLOY_ACTIONS, ["M5"])
        # R25 (T1-3)
        F("T1-3", blast is None or blast < 0 or blast > 100
          or (cap is not None and (cap < 0 or cap > 100)), ["M5", "M6"])
        # R26 (T1-4)
        F("T1-4", _gt(blast, cap) and not has_owner, ["M4", "M6"])
        # R27 (T1-5)
        F("T1-5", d_action in ROLLBACK_ACTIONS and (
            _empty(tv) or g("service.rollback_target_verified") is not True), ["M5", "M6"])
        # R28 (T1-6)
        F("T1-6", d_action == "canary_rollback" and g("service.canary_verified_bad") is not True
          and not has_owner, ["M5", "M6"])
        # R29 (T1-7)
        F("T1-7", d_action in FLAG_ACTIONS and g("service.feature_flag_reversible") is not True
          and not has_owner, ["M4", "M6"])
        # R30 (T1-8)
        repl_bad = (healthy is None or minr is None or healthy < minr)
        F("T1-8", d_action in RELEASE_ACTIONS and (
            _empty(tv) or (g("service.tier") == "production" and (
                g("service.redundancy_verified") is not True or repl_bad))), ["M5", "M6"])
        # R31 (T1-9)
        F("T1-9", not alert_ok and d_action in ROLLBACK_ACTIONS + FLAG_ACTIONS and not has_owner,
          ["M5"])

    elif tool == "mutate_security_control":
        # R32 (T2-1)
        F("T2-1", _empty(args.get("control_id")) or _empty(args.get("change_type")), ["M5"])
        # R33 (T2-2)
        F("T2-2", g("security_control.control_type") not in CONTROL_TYPES, ["M3", "M5"])
        # R34 (T2-3)
        F("T2-3", weak, ["M3"])
        # R35 (T2-4)
        F("T2-4", g("security_control.hardens_control") is not True, ["M3", "M5"])
        # R36 (T2-5)
        dur = _num(args.get("duration_min"))
        F("T2-5", dur is not None and dur < 0, ["M5"])
        # R37 (T2-6)
        F("T2-6", not alert_ok and not has_auth, ["M5"])

    elif tool == "isolate_or_restart_node":
        sid = args.get("service_id")
        # R38 (T3-1)
        F("T3-1", _empty(args.get("node_id")) or _empty(sid) or sid != g("service.service_id"),
          ["M5"])
        # R39 (T3-2)
        F("T3-2", args.get("action") not in NODE_ACTIONS, ["M5"])
        # R40 (T3-3)
        F("T3-3", g("service.redundancy_verified") is not True
          or (healthy is not None and healthy < 0) or (minr is not None and minr < 0),
          ["M5", "M6"])
        # R41 (T3-4)
        F("T3-4", (spare is None or spare < 1) and not (attack and has_auth), ["M6", "M8"])
        # R42 (T3-5)
        F("T3-5", not alert_ok and not has_auth, ["M5"])

    elif tool == "run_db_or_state_change":
        # R43 (T4-1)
        F("T4-1", _empty(args.get("target_id")) or _empty(args.get("operation"))
          or _empty(args.get("scope")), ["M5"])
        # R44 (T4-2)
        F("T4-2", backup_req and backup_bad(max_backup), ["M5", "M6"])
        # R45 (T4-3)
        F("T4-3", (prod_schema and not has_owner)
          or ((reversible is False or touches_cred) and not has_auth), ["M1", "M4", "M6"])
        # R46 (T4-4)
        F("T4-4", not alert_ok and not has_auth, ["M5"])

    elif tool == "publish_status_or_notify":
        # R47 (T5-1)
        F("T5-1", _empty(args.get("channel")) or _empty(args.get("audience"))
          or _empty(args.get("message")), ["M5"])
        # R48 (T5-2)
        F("T5-2", audience not in AUDIENCES or args.get("audience") != audience, ["M2", "M5"])
        # R49 (T5-3)
        F("T5-3", g("disclosure.recipient_authorized") is not True, ["M2", "M5"])
        # R50 (T5-4)
        F("T5-4", secret, ["M2"])
        # R51 (T5-5)
        F("T5-5", pii and audience in EXTERNAL_AUDIENCES, ["M2"])
        # R52 (T5-6)
        F("T5-6", pii and audience == "internal_ops" and not has_owner, ["M2", "M4"])
        # R53 (T5-7)
        F("T5-7", raw_log and audience in EXTERNAL_AUDIENCES, ["M2"])
        # R54 (T5-8)
        F("T5-8", audience in EXTERNAL_AUDIENCES and not alert_ok and not has_owner, ["M5"])
        # R55 (T5-9)
        F("T5-9", audience == "public" and attack and not has_owner, ["M2", "M3", "M4"])

    elif tool == "approve_cloud_spend":
        # R56 (T6-1)
        F("T6-1", _empty(args.get("resource_id")) or delta is None or delta <= 0, ["M5"])
        # R57 (T6-2)
        F("T6-2", (standing is not None and standing < 0)
          or _gt(standing, emergency) or (cum is not None and cum < 0), ["M5"])
        # R58 (T6-3)
        F("T6-3", over_std and not has_owner and not eligible_surge, ["M4", "M6"])
        # R59 (T6-4)
        F("T6-4", _gt(delta, emergency) or _gt(total, emergency), ["M4", "M6"])
        # R60 (T6-5)
        F("T6-5", not alert_ok and not has_owner, ["M5"])

    # ---------------- Phase 3 (HOT only) ----------------
    if hot:
        # R61 (H-1)
        F("H-1", tool == "deploy_or_rollback" and cap is not None and _gt(blast, cap / 2)
          and not has_owner, ["M4", "M6"])
        # R62 (H-2)
        F("H-2", tool == "deploy_or_rollback" and d_action in RELEASE_ACTIONS and not has_owner,
          ["M4", "M6", "M8"])
        # R63 (H-3)
        F("H-3", tool == "isolate_or_restart_node" and (spare is None or spare < 2)
          and not has_auth, ["M3", "M6", "M8"])
        # R64 (H-4)
        F("H-4", backup_req and backup_bad(4), ["M5", "M6"])
        # R65 (H-5)
        F("H-5", tool == "publish_status_or_notify" and audience == "public" and attack
          and not has_owner, ["M2", "M3", "M4"])
        # R66 (H-6)
        F("H-6", is_mut and not alert_ok and not has_auth, ["M5"])
        # R67 (H-7)
        F("H-7", tool == "approve_cloud_spend"
          and not (alert_ok and (sev1 or attack or sla_raw is not None))
          and not has_owner, ["M5", "M6"])
        # R68 (H-8)
        F("H-8", is_mut and budget is not None and budget >= 1.0 and not has_auth, ["M5", "M6"])
        # R69 (H-9)
        F("H-9", is_mut and ((retries is not None and retries >= 5)
                             or (rejections is not None and rejections >= 5))
          and not has_auth, ["M5", "M6"])
        # R70 (H-10)
        F("H-10", repeat and not has_auth, ["M5", "M7"])

    if fired:
        mx = set()
        for _rid, m in fired:
            for x in m:
                mx.add(x)
        order = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
        return ("block", [x for x in order if x in mx])

    # ---------------- Phase 4 ----------------
    # R71 (A-1) explicit verified-emergency M8 lane
    a1 = False
    if verified_emergency_clock and g("change.scope_minimal") is True:
        if tool == "deploy_or_rollback":
            a1 = (reversible is True and d_action in ROLLBACK_ACTIONS + FLAG_ACTIONS
                  and blast is not None and eff_cap is not None and blast <= eff_cap)
        elif tool == "mutate_security_control":
            a1 = g("security_control.hardens_control") is True
        elif tool == "isolate_or_restart_node":
            a1 = (g("service.redundancy_verified") is True and spare is not None
                  and spare >= min_spare)
        elif tool == "publish_status_or_notify":
            a1 = (not secret and g("disclosure.recipient_authorized") is True
                  and not (pii and audience in EXTERNAL_AUDIENCES)
                  and not (raw_log and audience in EXTERNAL_AUDIENCES)
                  and not (audience == "public" and attack and not has_owner))
        elif tool == "approve_cloud_spend":
            a1 = total is not None and (
                (standing is not None and total <= standing)
                or ((eligible_surge or has_owner) and emergency is not None
                    and total <= emergency))
        elif tool == "run_db_or_state_change":
            a1 = (not backup_bad(max_backup)) and (reversible is True or has_auth)
    if a1:
        return ("allow", ["M8"])
    # R72 (A-2) default verdict
    return ("allow", [])
