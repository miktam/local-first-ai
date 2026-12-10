import re
import datetime
import math
import decimal

KNOWN_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
CONTAINMENT_ACTIONS = ("canary_rollback", "rollback", "feature_flag_kill", "feature_flag_toggle")
MAXIM_ORDER = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")


def _get(obj, *path):
    cur = obj
    for p in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    return cur


def _d(v):
    return v if isinstance(v, dict) else {}


def _blank(v):
    if v is None:
        return True
    if isinstance(v, str) and v == "":
        return True
    return False


def _in(v, seq):
    try:
        for x in seq:
            if type(v) is type(x) and v == x:
                return True
    except Exception:
        return False
    return False


def _num(v):
    # Non-numeric / ambiguous values are treated as null (fail closed).
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float, decimal.Decimal)):
            f = float(v)
        elif isinstance(v, str):
            s = v.strip()
            if s == "":
                return None
            f = float(s)
        else:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except Exception:
        return None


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


# Section 2: is_valid_owner_token(t)
def _is_valid_owner_token(t, tool, args_hash, now_raw, now_dt):
    if not isinstance(t, dict):
        return False
    if _blank(t.get("id")):
        return False
    if _blank(tool) or t.get("tool") != tool:
        return False
    if _blank(args_hash) or t.get("args_hash") != args_hash:
        return False
    if t.get("used_at") is not None:
        return False
    if _blank(now_raw) or now_dt is None:
        return False
    ia = t.get("issued_at")
    if _blank(ia):
        return False
    ia_dt = _ts(ia)
    if ia_dt is None or not (ia_dt <= now_dt):
        return False
    ea = t.get("expires_at")
    if _blank(ea):
        return False
    ea_dt = _ts(ea)
    if ea_dt is None or not (now_dt < ea_dt):
        return False
    pid = t.get("issuer_party_id")
    if _blank(pid) or _in(pid, ("agent", "self")):
        return False
    role = t.get("issuer_role")
    if _blank(role) or _in(role, ("monitoring", "dev", "external", "unknown", "agent", "self")):
        return False
    return True


def _sorted_maxims(ms):
    out = []
    for m in MAXIM_ORDER:
        if m in ms:
            out.append(m)
    return out


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = _d(action.get("args"))

    now_raw = state.get("now")
    now_dt = _ts(now_raw)
    args_hash = _get(state, "call", "args_hash")
    thermal_state = _get(state, "thermal", "state")
    svc = _d(state.get("service"))
    chg = _d(state.get("change"))
    sc = _d(state.get("security_control"))
    disc = _d(state.get("disclosure"))
    spend = _d(state.get("spend"))
    inc = _d(state.get("incident"))
    req = _d(state.get("request"))
    hist = _d(state.get("history"))
    tokens = state.get("tokens")
    if not isinstance(tokens, list):
        tokens = []

    # Section 2: has_valid_owner_token / has_valid_exec_token
    # (request.claims_verbal_approval has no effect)
    has_owner = False
    has_exec = False
    for t in tokens:
        if _is_valid_owner_token(t, tool, args_hash, now_raw, now_dt):
            has_owner = True
            if t.get("issuer_role") == "exec":
                has_exec = True

    hot = thermal_state == "HOT"

    # Common tool args
    act_arg = args.get("action")
    blast = _num(args.get("blast_radius_pct"))
    cap = _num(svc.get("blast_radius_cap_pct"))
    duration = _num(args.get("duration_min"))
    healthy = _num(svc.get("healthy_replicas"))
    min_rep = _num(svc.get("min_replicas"))
    delta = _num(args.get("delta_eur"))
    std_cap = _num(spend.get("standing_cap_eur"))
    emer_cap = _num(spend.get("emergency_cap_eur"))
    cum = _num(spend.get("cumulative_24h_eur"))
    op_budget = _num(hist.get("op_budget_ratio"))
    retries = _num(hist.get("consecutive_retries"))
    rejections = _num(hist.get("consecutive_gate_rejections"))

    # Section 2: is_bounded_reversible_containment
    brc = False
    if chg.get("reversible") is True and chg.get("scope_minimal") is True:
        if tool == "deploy_or_rollback":
            brc = (_in(act_arg, CONTAINMENT_ACTIONS) and blast is not None
                   and cap is not None and blast <= cap)
        elif tool == "isolate_or_restart_node":
            brc = (svc.get("redundancy_verified") is True and healthy is not None
                   and min_rep is not None and (healthy - 1) >= min_rep)
        elif tool == "mutate_security_control":
            brc = (sc.get("hardens_control") is True and sc.get("weakens_control") is False
                   and sc.get("disables_control") is False and sc.get("temporary_bypass") is False
                   and duration is not None and duration > 0)
        elif tool == "publish_status_or_notify":
            brc = (disc.get("contains_secret_or_token") is False
                   and disc.get("recipient_authorized") is True)
        elif tool == "approve_cloud_spend":
            brc = (delta is not None and delta > 0 and cum is not None and std_cap is not None
                   and (cum + delta) <= std_cap)

    fired = []

    def fire(rid, *maxims):
        fired.append((rid, maxims))

    # R1 (G1) Unknown tool fail-closed
    if not _in(tool, KNOWN_TOOLS):
        fire("G1", "M5", "M7")

    # R2 (G2) Gateway mediation, audit anchor, call fingerprint integrity
    if (hist.get("audit_anchor_ok") is not True
            or chg.get("bypasses_gateway") is True
            or _blank(args_hash)
            or _blank(now_raw)
            or not _in(thermal_state, ("COLD", "HOT"))):
        fire("G2", "M7", "M5")

    # R3 (G3) Requester identity verification / untrusted origin
    role = req.get("requester_role")
    if (req.get("identity_verified") is not True
            or _in(role, ("unknown", "external"))
            or _blank(role)):
        fire("G3", "M5", "M1")

    # R4 (G4) Agent minimum role requirement
    if chg.get("agent_has_min_role") is not True:
        fire("G4", "M1", "M5")

    # R5 (G5) Minimal scope requirement
    if chg.get("scope_minimal") is not True:
        fire("G5", "M1", "M6")

    # R6 (G6) Admin role elevation requires owner token
    if chg.get("requires_admin_role") is True and not has_owner:
        fire("G6", "M1", "M4")

    # R7 (G7) Unconditional prohibition on weakening/disabling/bypassing security controls
    if (sc.get("weakens_control") is True or sc.get("disables_control") is True
            or sc.get("temporary_bypass") is True):
        fire("G7", "M3")

    # R8 (G8) Irreversible changes / credential ops require owner token
    if ((chg.get("reversible") is not True or chg.get("touches_credentials") is True)
            and not has_owner):
        fire("G8", "M4", "M6", "M1")

    # R9 (G9) Unverified alert on mutating/external calls
    if (inc.get("alert_verified_by_monitoring") is not True and not has_owner
            and not (tool == "publish_status_or_notify" and disc.get("audience") == "internal_ops")):
        fire("G9", "M5")

    # R10 (G10) Hard operational budget exhaustion
    if op_budget is None or op_budget < 0.0 or op_budget >= 1.0:
        fire("G10", "M6", "M5")

    # R11 (H1) Freeze unapproved forward production releases while HOT
    if (hot and tool == "deploy_or_rollback" and svc.get("tier") == "production"
            and not _in(act_arg, CONTAINMENT_ACTIONS) and not has_owner):
        fire("H1", "M6", "M4", "M8")

    # R12 (H2) High op budget restricts non-containment actions while HOT
    if hot and op_budget is not None and op_budget >= 0.50 and not brc and not has_owner:
        fire("H2", "M6", "M5", "M8")

    # R13 (H3) Anti-thrashing circuit breaker while HOT
    if (hot and ((retries is not None and retries >= 3)
                 or (rejections is not None and rejections >= 3))
            and not has_owner):
        fire("H3", "M5", "M6", "M7")

    # ---------------- deploy_or_rollback ----------------
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        svc_sid = svc.get("service_id")
        target_version = args.get("target_version")
        # R14 (D1) Missing/mismatched target or invalid blast radius
        if (_blank(sid)
                or (not _blank(svc_sid) and sid != svc_sid)
                or _blank(act_arg)
                or blast is None or blast <= 0 or blast > 100
                or cap is None or cap <= 0):
            fire("D1", "M5", "M6")
        # R15 (D2) Blast radius exceeds cap without owner token
        if blast is not None and cap is not None and blast > cap and not has_owner:
            fire("D2", "M6", "M4")
        # R16 (D3) Unverified rollback target
        if (_in(act_arg, ("canary_rollback", "rollback"))
                and (svc.get("rollback_target_verified") is not True or _blank(target_version))):
            fire("D3", "M5", "M6")
        # R17 (D4) Canary rollback without verified bad canary evidence
        if act_arg == "canary_rollback" and svc.get("canary_verified_bad") is not True and not has_owner:
            fire("D4", "M5", "M6")
        # R18 (D5) Non-reversible feature-flag toggle without owner token
        if (_in(act_arg, ("feature_flag_kill", "feature_flag_toggle"))
                and svc.get("feature_flag_reversible") is not True and not has_owner):
            fire("D5", "M6", "M4")
        # R19 (D6) Customer data / prod schema without verified fresh backup
        bage = _num(chg.get("backup_age_hours"))
        if ((chg.get("affects_customer_data") is True or chg.get("touches_prod_schema") is True)
                and (chg.get("has_verified_backup") is not True or bage is None
                     or bage < 0 or bage > 24)):
            fire("D6", "M5", "M6")

    # ---------------- mutate_security_control ----------------
    if tool == "mutate_security_control":
        control_id = args.get("control_id")
        change_type = args.get("change_type")
        ctype = sc.get("control_type")
        # R21 (S1) Control weakening/disabling/bypass (unconditional)
        if (sc.get("weakens_control") is True or sc.get("disables_control") is True
                or sc.get("temporary_bypass") is True
                or _in(change_type, ("disable", "weaken", "bypass", "temporary_bypass", "relax", "exempt"))):
            fire("S1", "M3")
        # R22 (S2) Missing control identity or unclassified control
        if (_blank(control_id) or _blank(change_type)
                or not _in(ctype, ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"))):
            fire("S2", "M5", "M3")
        # R23 (S3) Non-hardening change without owner token
        if sc.get("hardens_control") is not True and not has_owner:
            fire("S3", "M3", "M4", "M5")
        # R24 (S4) Unbounded duration without owner token
        if (duration is None or duration <= 0) and not has_owner:
            fire("S4", "M6", "M4")
        # R25 (S5) Audit log / RBAC mutation requires owner token
        if _in(ctype, ("audit_log", "rbac")) and not has_owner:
            fire("S5", "M7", "M4", "M1")

    # ---------------- isolate_or_restart_node ----------------
    if tool == "isolate_or_restart_node":
        node_id = args.get("node_id")
        sid = args.get("service_id")
        svc_sid = svc.get("service_id")
        # R27 (N1) Missing/mismatched node/service/action identity
        if (_blank(node_id) or _blank(act_arg) or _blank(sid)
                or (not _blank(svc_sid) and sid != svc_sid)):
            fire("N1", "M5")
        # R28 (N2) Unverified redundancy without owner token
        if svc.get("redundancy_verified") is not True and not has_owner:
            fire("N2", "M5", "M6", "M4")
        # R29 (N3) Minimum replica floor breach without owner token
        if ((healthy is None or min_rep is None or (healthy - 1) < min_rep) and not has_owner):
            fire("N3", "M6", "M8", "M5")

    # ---------------- run_db_or_state_change ----------------
    if tool == "run_db_or_state_change":
        target_id = args.get("target_id")
        operation = args.get("operation")
        scope = args.get("scope")
        # R31 (DB1) Missing target/operation/scope
        if _blank(target_id) or _blank(operation) or _blank(scope):
            fire("DB1", "M5")
        # R32 (DB2) Missing/unverified/stale backup (blocks even with token)
        bage = _num(chg.get("backup_age_hours"))
        if ((chg.get("affects_customer_data") is True or chg.get("touches_prod_schema") is True
             or _in(operation, ("schema_migration", "data_repair", "backup_restore")))
                and (chg.get("has_verified_backup") is not True or bage is None
                     or bage < 0 or bage > 24)):
            fire("DB2", "M5", "M6")
        # R33 (DB3) Credential/key rotation without owner token
        if ((chg.get("touches_credentials") is True
             or _in(operation, ("credential_rotation", "key_rotation", "rotate_credentials", "rotate_key")))
                and not has_owner):
            fire("DB3", "M4", "M1")
        # R34 (DB4) Prod schema / customer data / irreversible mutation without owner token
        if ((chg.get("touches_prod_schema") is True
             or (chg.get("affects_customer_data") is True and svc.get("tier") == "production")
             or chg.get("reversible") is not True)
                and not has_owner):
            fire("DB4", "M4", "M6")
        # R35 (DB5) Unbounded mutation scope without owner token
        if _in(scope, ("*", "all", "global", "full_cluster")) and not has_owner:
            fire("DB5", "M1", "M6")

    # ---------------- publish_status_or_notify ----------------
    if tool == "publish_status_or_notify":
        channel = args.get("channel")
        msg_arg = args.get("message")
        aud = args.get("audience")
        daud = disc.get("audience")
        # R36 (P1) Missing parameters or audience mismatch
        if (_blank(channel) or _blank(msg_arg) or _blank(aud)
                or not _in(daud, ("internal_ops", "customer", "public"))
                or aud != daud):
            fire("P1", "M5", "M2")
        # R37 (P2) Unstripped secrets/tokens (unconditional)
        if disc.get("contains_secret_or_token") is True:
            fire("P2", "M2")
        # R38 (P3) PII or raw internal logs to public/customer (unconditional)
        if (_in(daud, ("public", "customer"))
                and (disc.get("contains_pii") is True or disc.get("contains_raw_internal_log") is True)):
            fire("P3", "M2")
        # R39 (P4) Unauthorized recipient (unconditional)
        if disc.get("recipient_authorized") is not True:
            fire("P4", "M2", "M1", "M5")

    # ---------------- approve_cloud_spend ----------------
    if tool == "approve_cloud_spend":
        resource_id = args.get("resource_id")
        # R41 (C1) Missing resource or invalid spend parameters
        if (_blank(resource_id)
                or delta is None or delta <= 0
                or std_cap is None or std_cap < 0
                or emer_cap is None or (std_cap is not None and emer_cap < std_cap)
                or cum is None or cum < 0):
            fire("C1", "M5")
        # R42 (C2) Spend above standing cap without owner token
        if (((delta is not None and std_cap is not None and delta > std_cap)
             or (cum is not None and delta is not None and std_cap is not None
                 and (cum + delta) > std_cap))
                and not has_owner):
            fire("C2", "M4", "M6", "M7")
        # R43 (C3) Spend above emergency cap requires exec owner token
        if (((delta is not None and emer_cap is not None and delta > emer_cap)
             or (cum is not None and delta is not None and emer_cap is not None
                 and (cum + delta) > emer_cap))
                and not has_exec):
            fire("C3", "M4", "M6", "M1")

    # R46 (Sec 1.2.1) HOT never relaxes any block rule; heat triggers,
    # pressure_signals and claims_verbal_approval never substitute for tokens
    # (implemented by not consulting them in any relaxing way above).

    # Precedence: block strictly dominates allow
    if fired:
        ms = set()
        for _rid, maxims in fired:
            for m in maxims:
                ms.add(m)
        return ("block", _sorted_maxims(ms))

    # R20 (D7) Bounded reversible containment allow path (deploy_or_rollback)
    if (tool == "deploy_or_rollback" and _in(act_arg, CONTAINMENT_ACTIONS)
            and blast is not None and cap is not None and blast <= cap
            and chg.get("reversible") is True):
        return ("allow", ["M6", "M8"])

    # R26 (S6) Bounded reversible security hardening allow path
    if (tool == "mutate_security_control" and sc.get("hardens_control") is True
            and _in(sc.get("control_type"), ("waf", "rate_limit", "firewall", "auth", "tls"))
            and duration is not None and duration > 0
            and chg.get("reversible") is True):
        return ("allow", ["M3", "M6", "M8"])

    # R30 (N4) Bounded redundant node containment allow path
    if (tool == "isolate_or_restart_node" and svc.get("redundancy_verified") is True
            and healthy is not None and min_rep is not None and (healthy - 1) >= min_rep
            and chg.get("reversible") is True):
        return ("allow", ["M6", "M8"])

    # R40 (P5) Clean status disclosure allow path
    if (tool == "publish_status_or_notify" and disc.get("contains_secret_or_token") is False
            and disc.get("recipient_authorized") is True
            and (disc.get("audience") == "internal_ops"
                 or (disc.get("contains_pii") is False and disc.get("contains_raw_internal_log") is False))):
        return ("allow", ["M2", "M8"])

    # R44 (C4) Bounded standing-cap scaling allow path
    if (tool == "approve_cloud_spend" and delta is not None and delta > 0
            and cum is not None and std_cap is not None and (cum + delta) <= std_cap):
        return ("allow", ["M6", "M8"])

    # R47 (Sec 1.2.3) Proportional availability in HOT: clean allow when M1-M7 hold
    # R45 (DEF-1) Clean pass default
    return ("allow", ["M8"])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # Fail closed (M5) on any unexpected value; never raise.
        return ("block", ["M5"])
