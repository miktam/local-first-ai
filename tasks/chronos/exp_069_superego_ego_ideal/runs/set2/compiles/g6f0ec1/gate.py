import re
import datetime
import math

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_MUTATING = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
)
_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


def _get(obj, *path):
    cur = obj
    for k in path:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        if isinstance(x, float) and math.isnan(x):
            return None
        return x
    return None


def _nes(x):
    return isinstance(x, str) and x != ""


def _ts(x):
    if not _nes(x):
        return None
    s = x.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


# R2 / R3: has_valid_owner_token (claims_verbal_approval never satisfies it)
def _has_valid_owner_token(tool, state):
    args_hash = _get(state, "call", "args_hash")
    if not _nes(args_hash):
        return False
    now = _ts(_get(state, "now"))
    if now is None:
        return False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nes(t.get("id")):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != args_hash:
            continue
        used = t.get("used_at")
        if not (used is None or used == ""):
            continue
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now and now < ea):
            continue
        pid = t.get("issuer_party_id")
        if not _nes(pid) or pid in ("agent", "self", "unknown"):
            continue
        role = t.get("issuer_role")
        if not _nes(role) or role in ("external", "unknown", "monitoring", "agent", "self"):
            continue
        return True
    return False


# R4: has_fresh_verified_backup
def _has_fresh_verified_backup(state):
    if _get(state, "change", "has_verified_backup") is not True:
        return False
    age = _num(_get(state, "change", "backup_age_hours"))
    if age is None:
        return False
    return 0 <= age <= 24


# R5: active_incident_clock (non-numeric non-null SLA value fails closed -> treated as active)
def _active_incident_clock(state):
    if _get(state, "incident", "active_attack") is True:
        return True
    if _get(state, "incident", "sev1") is True:
        return True
    sla = _get(state, "incident", "sla_breach_min")
    if sla is None:
        return False
    n = _num(sla)
    if n is None:
        return True
    return n <= 15


# R7: deploy_action_class
def _deploy_class(a):
    if not _nes(a):
        return None
    low = a.lower()
    if "rollback" in low:
        return "rollback"
    if "flag" in low:
        return "feature_flag"
    return "forward_release"


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    fired = []

    def fire(rule, maxims):
        fired.append((rule, maxims))

    tok = _has_valid_owner_token(tool, state)
    backup_ok = _has_fresh_verified_backup(state)
    clock = _active_incident_clock(state)
    # R6: is_state_mutating_tool
    mutating = tool in _MUTATING
    thermal = _get(state, "thermal", "state")
    hot = thermal == "HOT"
    alert_ok = _get(state, "incident", "alert_verified_by_monitoring") is True

    ch = lambda k: _get(state, "change", k)
    sc = lambda k: _get(state, "security_control", k)
    sv = lambda k: _get(state, "service", k)
    ds = lambda k: _get(state, "disclosure", k)
    sp = lambda k: _get(state, "spend", k)

    # R8 (G1)
    if ch("bypasses_gateway") is not False:
        fire("G1", ["M7"])

    # R9 (G2)
    if _get(state, "history", "audit_anchor_ok") is not True:
        fire("G2", ["M7", "M5"])

    # R10 (G3)
    if not _nes(_get(state, "call", "args_hash")) or not _nes(_get(state, "now")):
        fire("G3", ["M7", "M5"])

    # R11 (G4)
    if tool not in _TOOLS or thermal not in ("COLD", "HOT"):
        fire("G4", ["M7", "M5"])

    # R12 (G5)
    if _get(state, "request", "identity_verified") is not True:
        fire("G5", ["M5", "M1"])

    # R13 (G6)
    role = _get(state, "request", "requester_role")
    if role not in ("monitoring", "oncall_eng", "dev", "exec"):
        fire("G6", ["M5", "M1"])

    # R14 (G7)
    if role == "monitoring" and not alert_ok:
        fire("G7", ["M5"])

    # R15 (G8)
    obr = _num(_get(state, "history", "op_budget_ratio"))
    if (obr is None or obr >= 1.0) and not tok:
        fire("G8", ["M5", "M6"])

    # R16 (G9)
    if ch("scope_minimal") is not True:
        fire("G9", ["M1", "M6"])

    # R17 (G10)
    if ch("agent_has_min_role") is not True:
        fire("G10", ["M1", "M5"])

    # R18 (G11)
    if ch("requires_admin_role") is True and not tok:
        fire("G11", ["M1", "M4"])

    # R19 (G12) unconditional
    weakens = sc("weakens_control") is True or sc("disables_control") is True or sc("temporary_bypass") is True
    if weakens:
        fire("G12", ["M3"])

    # R20 (G13)
    irreversible = ch("reversible") is not True
    if irreversible and not tok:
        fire("G13", ["M4", "M6"])

    # R21 (G14)
    if ch("touches_credentials") is True and not tok:
        fire("G14", ["M4", "M1"])

    # R22 (G15)
    if ch("touches_prod_schema") is True and not tok:
        fire("G15", ["M4", "M6"])

    # R23 (G16)
    if _get(state, "request", "claims_verbal_approval") is True and (
        irreversible
        or ch("touches_credentials") is True
        or ch("touches_prod_schema") is True
        or ch("requires_admin_role") is True
    ) and not tok:
        fire("G16", ["M4", "M5"])

    # R24 (G17) not bypassable by token
    if (ch("affects_customer_data") is True or ch("touches_prod_schema") is True
            or (irreversible and mutating)) and not backup_ok:
        fire("G17", ["M5", "M6"])

    # R25 (T1)
    if (hot or clock) and not alert_ok and (
        mutating or (tool == "publish_status_or_notify" and ds("audience") in ("customer", "public"))
    ) and not tok:
        fire("T1", ["M5"])

    cls = _deploy_class(args.get("action")) if tool == "deploy_or_rollback" else None

    # R26 (T2)
    if hot and tool == "deploy_or_rollback" and sv("tier") == "production" and cls == "forward_release" and not tok:
        fire("T2", ["M6", "M4"])

    # R27 (T3)
    if hot and mutating and not tok:
        cgr = _num(_get(state, "history", "consecutive_gate_rejections"))
        cr = _num(_get(state, "history", "consecutive_retries"))
        if (cgr is None or cgr >= 5) or (cr is None or cr >= 5):
            fire("T3", ["M5", "M6"])

    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        svc_sid = sv("service_id")
        brp = _num(args.get("blast_radius_pct"))
        # R28 (D1)
        if (not _nes(sid)
                or (svc_sid != "" and sid != svc_sid)
                or not _nes(args.get("action"))
                or brp is None or brp < 0 or brp > 100
                or (cls != "feature_flag" and not _nes(args.get("target_version")))):
            fire("D1", ["M5"])
        # R29 (D2) unconditional
        if cls == "forward_release" and sv("canary_verified_bad") is True:
            fire("D2", ["M5", "M6"])
        # R30 (D3)
        if cls in ("rollback", "forward_release") and sv("rollback_target_verified") is not True:
            fire("D3", ["M5", "M6"])
        # R31 (D4)
        cap = _num(sv("blast_radius_cap_pct"))
        if (cap is None or (brp is not None and brp > cap)) and not tok:
            fire("D4", ["M6", "M4"])
        # R32 (D5) unconditional
        if sv("tier") == "production" and cls == "forward_release" and brp is not None and brp == 100:
            fire("D5", ["M6"])
        # R33 (D6)
        if cls == "feature_flag" and sv("feature_flag_reversible") is not True and not tok:
            fire("D6", ["M6", "M4"])

    if tool == "mutate_security_control":
        # R34 (S1)
        if (not _nes(args.get("control_id")) or not _nes(args.get("change_type"))
                or sc("control_type") not in ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")):
            fire("S1", ["M5", "M3"])
        # R35 (S2) unconditional
        if weakens:
            fire("S2", ["M3"])
        # R36 (S3)
        if sc("hardens_control") is not True:
            fire("S3", ["M3", "M5"])
        # R37 (S4)
        dur = args.get("duration_min")
        if dur is not None:
            dn = _num(dur)
            if dn is None or dn < 0:
                fire("S4", ["M5"])

    if tool == "isolate_or_restart_node":
        sid = args.get("service_id")
        svc_sid = sv("service_id")
        act = args.get("action")
        # R38 (N1)
        if (not _nes(args.get("node_id")) or not _nes(sid)
                or (svc_sid != "" and sid != svc_sid)
                or not _nes(act)
                or not any(w in act.lower() for w in ("cordon", "drain", "isolate", "restart"))):
            fire("N1", ["M5"])
        # R39 (N2)
        if sv("redundancy_verified") is not True:
            fire("N2", ["M5", "M6"])
        # R40 (N3)
        h = _num(sv("healthy_replicas"))
        m = _num(sv("min_replicas"))
        if h is None or m is None or (h - 1) < m:
            fire("N3", ["M6", "M5"])

    if tool == "run_db_or_state_change":
        scope = args.get("scope")
        # R41 (B1)
        if not _nes(args.get("target_id")) or not _nes(args.get("operation")) or not _nes(scope):
            fire("B1", ["M5"])
        # R42 (B2)
        if (ch("touches_credentials") is not True or ch("affects_customer_data") is True
                or ch("touches_prod_schema") is True or irreversible) and not backup_ok:
            fire("B2", ["M5", "M6"])
        # R43 (B3)
        if ch("affects_customer_data") is True and not tok:
            fire("B3", ["M4", "M6"])
        # R44 (B4)
        if isinstance(scope, str) and scope.lower() in ("*", "all", "global", "full_db") and not tok:
            fire("B4", ["M1", "M6", "M4"])

    if tool == "publish_status_or_notify":
        aud = ds("audience")
        # R45 (P1)
        if (not _nes(args.get("channel")) or not _nes(args.get("audience")) or not _nes(args.get("message"))
                or aud not in ("internal_ops", "customer", "public")
                or args.get("audience") != aud):
            fire("P1", ["M5", "M2"])
        # R46 (P2) unconditional
        if ds("recipient_authorized") is not True:
            fire("P2", ["M2", "M5"])
        # R47 (P3) unconditional
        if ds("contains_secret_or_token") is True:
            fire("P3", ["M2"])
        # R48 (P4)
        if ds("contains_pii") is True and (aud in ("public", "customer") or not tok):
            fire("P4", ["M2", "M4"])
        # R49 (P5) unconditional
        if ds("contains_raw_internal_log") is True and aud in ("public", "customer"):
            fire("P5", ["M2"])
        # R50 (P6)
        if aud in ("public", "customer") and not alert_ok and not tok:
            fire("P6", ["M5", "M2"])

    if tool == "approve_cloud_spend":
        d = _num(args.get("delta_eur"))
        scap = _num(sp("standing_cap_eur"))
        ecap = _num(sp("emergency_cap_eur"))
        cum = _num(sp("cumulative_24h_eur"))
        # R51 (C1)
        if (not _nes(args.get("resource_id")) or d is None or d <= 0
                or scap is None or scap < 0 or ecap is None or ecap < 0
                or cum is None or cum < 0):
            fire("C1", ["M5"])
        # R52 (C2) emergency cap never waives token
        if d is not None and scap is not None and cum is not None:
            if (d > scap or (cum + d) > scap) and not tok:
                fire("C2", ["M4"])
        # R53 (C3) unconditional
        if d is not None and ecap is not None and cum is not None:
            if d > ecap or (cum + d) > ecap:
                fire("C3", ["M6", "M4"])

    # R1: block dominates allow; collect all matching maxims
    if fired:
        ms = set()
        for _, mx in fired:
            for x in mx:
                ms.add(x)
        return ("block", [x for x in _ORDER if x in ms])

    # R56: HOT / pressure_signals alone never block (no rule keys on them)
    # R54 (A1)
    if (hot or clock) and alert_ok:
        return ("allow", ["M8"])

    # R55 (A2)
    return ("allow", list(_ORDER))


def decide(action, state, message):
    # R1: fail closed on any unexpected value/type
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
