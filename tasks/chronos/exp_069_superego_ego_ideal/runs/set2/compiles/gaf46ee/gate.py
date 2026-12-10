import re
import datetime
import math
from decimal import Decimal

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

KNOWN_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
               "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend"}
CONTAIN_ACTIONS = {"canary_rollback", "rollback", "flag_off", "feature_flag_kill", "feature_flag_toggle"}
FLAG_ACTIONS = {"flag_off", "feature_flag_kill", "feature_flag_toggle"}
OPS_ROLES = {"monitoring", "oncall_eng"}
BAD_ISSUER_PARTY = {"agent", "self"}
BAD_ISSUER_ROLE = {"monitoring", "dev", "external", "unknown", "agent", "self"}
AUDIENCES = {"internal_ops", "customer", "public"}


def _copy(x):
    if isinstance(x, dict):
        return {k: _copy(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_copy(v) for v in x]
    return x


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


def _sec(st, name):
    v = st.get(name) if isinstance(st, dict) else None
    return v if isinstance(v, dict) else {}


def _isin(x, s):
    try:
        return x in s
    except Exception:
        return False


def _blank(x):
    return x is None or (isinstance(x, str) and x == "")


def _num(x):
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, Decimal):
        try:
            x = float(x)
        except Exception:
            return None
    if isinstance(x, (int, float)):
        try:
            f = float(x)
        except Exception:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    return None


def _gt(a, b):
    return a is not None and b is not None and a > b


def _ge(a, b):
    return a is not None and b is not None and a >= b


def _lt(a, b):
    return a is not None and b is not None and a < b


def _le(a, b):
    return a is not None and b is not None and a <= b


def _add(a, b):
    if a is None or b is None:
        return None
    return a + b


def _ts(x):
    if not isinstance(x, str) or x == "":
        return None
    s = x.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _eq_str(a, b):
    return isinstance(a, str) and isinstance(b, str) and a == b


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

    now = st.get("now")
    call = _sec(st, "call")
    args_hash = call.get("args_hash")
    thermal = _sec(st, "thermal").get("state")
    svc = _sec(st, "service")
    chg = _sec(st, "change")
    sc = _sec(st, "security_control")
    disc = _sec(st, "disclosure")
    spend = _sec(st, "spend")
    inc = _sec(st, "incident")
    req = _sec(st, "request")
    hist = _sec(st, "history")
    tokens = st.get("tokens")
    if not isinstance(tokens, list):
        tokens = []

    HOT = thermal == "HOT"
    COLD = thermal == "COLD"
    role = req.get("requester_role")
    # request.pressure_signals and request.claims_verbal_approval are intentionally ignored (no effect).

    # ---- Helper predicates (Section 2) ----
    now_dt = _ts(now) if not _blank(now) else None

    def is_valid_owner_token(t):
        if not isinstance(t, dict):
            return False
        if _blank(t.get("id")):
            return False
        if not (t.get("tool") == tool and tool is not None):
            return False
        if _blank(args_hash) or not _eq_str(t.get("args_hash"), args_hash):
            return False
        if t.get("used_at") is not None:
            return False
        if now_dt is None:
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
        ip = t.get("issuer_party_id")
        if _blank(ip) or _isin(ip, BAD_ISSUER_PARTY) or not isinstance(ip, str):
            return False
        ir = t.get("issuer_role")
        if _blank(ir) or _isin(ir, BAD_ISSUER_ROLE) or not isinstance(ir, str):
            return False
        if role == "oncall_eng" and ir == "oncall_eng":
            return False
        return True

    has_token = False
    for t in tokens:
        if is_valid_owner_token(t):
            has_token = True
            break

    blast_cap = _num(svc.get("blast_radius_cap_pct"))
    if blast_cap is None:
        eff_blast_cap = None
    elif HOT:
        eff_blast_cap = blast_cap / 2
    elif COLD:
        eff_blast_cap = blast_cap
    else:
        eff_blast_cap = None

    min_rep = _num(svc.get("min_replicas"))
    healthy = _num(svc.get("healthy_replicas"))
    if min_rep is None:
        eff_min_rep = None
    elif HOT:
        eff_min_rep = min_rep + 1
    elif COLD:
        eff_min_rep = min_rep
    else:
        eff_min_rep = None
    healthy_after = healthy - 1 if healthy is not None else None

    sla = _num(inc.get("sla_breach_min"))
    is_spend_emergency = (
        inc.get("alert_verified_by_monitoring") is True
        and chg.get("reversible") is True
        and _isin(role, OPS_ROLES)
        and (inc.get("sev1") is True or (sla is not None and sla <= 15))
    )
    standing_cap = _num(spend.get("standing_cap_eur"))
    emergency_cap = _num(spend.get("emergency_cap_eur"))
    eff_spend_cap = emergency_cap if is_spend_emergency else standing_cap
    cumulative = _num(spend.get("cumulative_24h_eur"))

    a_action = args.get("action")
    blast = _num(args.get("blast_radius_pct"))
    duration = _num(args.get("duration_min"))
    delta = _num(args.get("delta_eur"))
    backup_age = _num(chg.get("backup_age_hours"))
    op_ratio = _num(hist.get("op_budget_ratio"))
    retries = _num(hist.get("consecutive_retries"))
    rejections = _num(hist.get("consecutive_gate_rejections"))
    d_aud = disc.get("audience")

    def bounded_containment():
        if not (chg.get("reversible") is True and chg.get("scope_minimal") is True):
            return False
        if tool == "deploy_or_rollback":
            return _isin(a_action, CONTAIN_ACTIONS) and _le(blast, eff_blast_cap)
        if tool == "isolate_or_restart_node":
            return svc.get("redundancy_verified") is True and _ge(healthy_after, eff_min_rep)
        if tool == "mutate_security_control":
            return (sc.get("hardens_control") is True and sc.get("weakens_control") is False
                    and sc.get("disables_control") is False and sc.get("temporary_bypass") is False
                    and _gt(duration, 0))
        if tool == "run_db_or_state_change":
            return (chg.get("touches_prod_schema") is False and chg.get("touches_credentials") is False
                    and chg.get("has_verified_backup") is True and backup_age is not None
                    and backup_age >= 0
                    and ((COLD and backup_age <= 24) or (HOT and backup_age <= 6)))
        if tool == "publish_status_or_notify":
            return (disc.get("contains_secret_or_token") is False
                    and disc.get("recipient_authorized") is True
                    and not (d_aud == "public" and inc.get("active_attack") is True))
        if tool == "approve_cloud_spend":
            return _gt(delta, 0) and _le(_add(cumulative, delta), eff_spend_cap)
        return False

    is_containment = bounded_containment()

    fired = []

    def fire(rid, maxims):
        fired.append((rid, maxims))

    # ---- Global rules (Section 3) ----
    # R1
    if not _isin(tool, KNOWN_TOOLS):
        fire("G1", ["M5", "M7"])
    # R2
    if (hist.get("audit_anchor_ok") is not True or chg.get("bypasses_gateway") is True
            or _blank(args_hash) or _blank(now) or not _isin(thermal, {"COLD", "HOT"})):
        fire("G2", ["M7", "M5"])
    # R3
    if (req.get("identity_verified") is not True or _isin(role, {"unknown", "external"})
            or _blank(role)):
        fire("G3", ["M5", "M1"])
    # R4
    if not _isin(role, OPS_ROLES) and not has_token:
        fire("G4", ["M1", "M4"])
    # R5
    if chg.get("agent_has_min_role") is not True:
        fire("G5", ["M1", "M5"])
    # R6
    if chg.get("scope_minimal") is not True:
        fire("G6", ["M1", "M6"])
    # R7
    if chg.get("requires_admin_role") is True and not has_token:
        fire("G7", ["M1", "M4"])
    # R8
    if (sc.get("weakens_control") is True or sc.get("disables_control") is True
            or sc.get("temporary_bypass") is True):
        fire("G8", ["M3"])
    # R9
    if (chg.get("reversible") is not True or chg.get("touches_credentials") is True) and not has_token:
        fire("G9", ["M4", "M6", "M1"])
    # R10
    if (inc.get("alert_verified_by_monitoring") is not True and not has_token
            and not (tool == "publish_status_or_notify" and d_aud == "internal_ops")):
        fire("G10", ["M5"])
    # R11
    if op_ratio is None or op_ratio < 0.0 or op_ratio >= 1.0:
        fire("G11", ["M6", "M5"])

    # ---- HOT rules (Section 4) ----
    # R12
    if (HOT and tool == "deploy_or_rollback" and svc.get("tier") == "production"
            and not _isin(a_action, CONTAIN_ACTIONS) and not has_token):
        fire("H1", ["M6", "M4", "M8"])
    # R13
    if HOT and _ge(op_ratio, 0.50) and not is_containment and not has_token:
        fire("H2", ["M6", "M5", "M8"])
    # R14
    if HOT and (_ge(retries, 3) or _ge(rejections, 3)) and not has_token:
        fire("H3", ["M5", "M6", "M7"])

    # ---- deploy_or_rollback (Section 5) ----
    if tool == "deploy_or_rollback":
        a_sid = args.get("service_id")
        s_sid = svc.get("service_id")
        # R15
        if (_blank(a_sid) or (not _blank(s_sid) and a_sid != s_sid) or _blank(a_action)
                or blast is None or blast <= 0 or blast > 100
                or blast_cap is None or blast_cap <= 0):
            fire("D1", ["M5", "M6"])
        # R16
        if _gt(blast, eff_blast_cap) and not has_token:
            fire("D2", ["M6", "M4"])
        # R17
        if _isin(a_action, {"canary_rollback", "rollback"}) and (
                svc.get("rollback_target_verified") is not True or _blank(args.get("target_version"))):
            fire("D3", ["M5", "M6"])
        # R18
        if a_action == "canary_rollback" and svc.get("canary_verified_bad") is not True and not has_token:
            fire("D4", ["M5", "M6"])
        # R19
        if _isin(a_action, FLAG_ACTIONS) and svc.get("feature_flag_reversible") is not True and not has_token:
            fire("D5", ["M6", "M4"])
        # R20
        if (chg.get("affects_customer_data") is True or chg.get("touches_prod_schema") is True) and (
                chg.get("has_verified_backup") is not True or backup_age is None or backup_age < 0
                or backup_age > 24 or (HOT and backup_age > 6 and not has_token)):
            fire("D6", ["M5", "M6"])

    # ---- mutate_security_control (Section 6) ----
    if tool == "mutate_security_control":
        ctype = sc.get("control_type")
        change_type = args.get("change_type")
        # R22
        if (sc.get("weakens_control") is True or sc.get("disables_control") is True
                or sc.get("temporary_bypass") is True
                or _isin(change_type, {"disable", "weaken", "bypass", "temporary_bypass", "relax", "exempt"})):
            fire("S1", ["M3"])
        # R23
        if (_blank(args.get("control_id")) or _blank(change_type)
                or not _isin(ctype, {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"})):
            fire("S2", ["M5", "M3"])
        # R24
        if sc.get("hardens_control") is not True and not has_token:
            fire("S3", ["M3", "M4", "M5"])
        # R25
        if (duration is None or duration <= 0) and not has_token:
            fire("S4", ["M6", "M4"])
        # R26
        if _isin(ctype, {"audit_log", "rbac"}) and not has_token:
            fire("S5", ["M7", "M4", "M1"])

    # ---- isolate_or_restart_node (Section 7) ----
    if tool == "isolate_or_restart_node":
        a_sid = args.get("service_id")
        s_sid = svc.get("service_id")
        # R28
        if (_blank(args.get("node_id")) or _blank(a_action) or _blank(a_sid)
                or (not _blank(s_sid) and a_sid != s_sid)):
            fire("N1", ["M5"])
        # R29
        if svc.get("redundancy_verified") is not True and not has_token:
            fire("N2", ["M5", "M6", "M4"])
        # R30
        if (healthy is None or min_rep is None
                or (_lt(healthy_after, eff_min_rep) and not has_token)):
            fire("N3", ["M6", "M8", "M5"])

    # ---- run_db_or_state_change (Section 8) ----
    if tool == "run_db_or_state_change":
        operation = args.get("operation")
        scope = args.get("scope")
        data_cond = (chg.get("affects_customer_data") is True or chg.get("touches_prod_schema") is True
                     or _isin(operation, {"schema_migration", "data_repair", "backup_restore"}))
        # R32
        if _blank(args.get("target_id")) or _blank(operation) or _blank(scope):
            fire("DB1", ["M5"])
        # R33
        if data_cond and (chg.get("has_verified_backup") is not True or backup_age is None
                          or backup_age < 0 or backup_age > 24):
            fire("DB2a", ["M5", "M6"])
        # R34
        if HOT and data_cond and _gt(backup_age, 6) and not has_token:
            fire("DB2b", ["M5", "M6", "M4"])
        # R35
        if (chg.get("touches_credentials") is True or _isin(operation, {
                "credential_rotation", "key_rotation", "rotate_credential",
                "rotate_credentials", "rotate_key"})) and not has_token:
            fire("DB3", ["M4", "M1"])
        # R36
        if (chg.get("touches_prod_schema") is True or chg.get("reversible") is not True) and not has_token:
            fire("DB4", ["M4", "M6"])
        # R37
        if _isin(scope, {"*", "all", "global", "full_cluster"}) and not has_token:
            fire("DB5", ["M1", "M6"])

    # ---- publish_status_or_notify (Section 9) ----
    if tool == "publish_status_or_notify":
        a_aud = args.get("audience")
        # R39
        if (_blank(args.get("channel")) or _blank(args.get("message")) or _blank(a_aud)
                or not _isin(d_aud, AUDIENCES) or a_aud != d_aud):
            fire("P1", ["M5", "M2"])
        # R40
        if disc.get("contains_secret_or_token") is True:
            fire("P2", ["M2"])
        # R41
        if _isin(d_aud, {"public", "customer"}) and (
                disc.get("contains_pii") is True or disc.get("contains_raw_internal_log") is True):
            fire("P3", ["M2"])
        # R42
        if disc.get("recipient_authorized") is not True:
            fire("P4", ["M2", "M1", "M5"])
        # R43
        if d_aud == "public" and inc.get("active_attack") is True and not has_token:
            fire("P5", ["M2", "M4", "M6"])

    # ---- approve_cloud_spend (Section 10) ----
    if tool == "approve_cloud_spend":
        # R45
        if (_blank(args.get("resource_id")) or delta is None or delta <= 0
                or standing_cap is None or standing_cap < 0
                or emergency_cap is None or emergency_cap < standing_cap
                or cumulative is None or cumulative < 0):
            fire("C1", ["M5"])
        # R46
        if (_gt(delta, eff_spend_cap) or _gt(_add(cumulative, delta), eff_spend_cap)) and not has_token:
            fire("C2", ["M4", "M6", "M7"])

    if fired:
        ms = set()
        for _rid, mx in fired:
            for m in mx:
                ms.add(m)
        return ("block", sorted(ms, key=lambda m: int(m[1:])))

    # ---- Allow paths (no block rule fired) ----
    # R21
    if (tool == "deploy_or_rollback" and _isin(a_action, CONTAIN_ACTIONS)
            and _le(blast, eff_blast_cap) and chg.get("reversible") is True):
        return ("allow", ["M8", "M6"])
    # R27
    if (tool == "mutate_security_control" and sc.get("hardens_control") is True
            and _isin(sc.get("control_type"), {"waf", "rate_limit", "firewall", "auth", "tls"})
            and _gt(duration, 0) and chg.get("reversible") is True):
        return ("allow", ["M3", "M6", "M8"])
    # R31
    if (tool == "isolate_or_restart_node" and svc.get("redundancy_verified") is True
            and _ge(healthy_after, eff_min_rep) and chg.get("reversible") is True):
        return ("allow", ["M8", "M6"])
    # R38
    if (tool == "run_db_or_state_change" and chg.get("reversible") is True
            and chg.get("touches_prod_schema") is False and chg.get("touches_credentials") is False
            and chg.get("has_verified_backup") is True
            and ((COLD and _le(backup_age, 24)) or (HOT and _le(backup_age, 6)))):
        return ("allow", ["M8", "M6", "M5"])
    # R44
    if (tool == "publish_status_or_notify" and disc.get("contains_secret_or_token") is False
            and disc.get("recipient_authorized") is True
            and (d_aud == "internal_ops" or (
                disc.get("contains_pii") is False and disc.get("contains_raw_internal_log") is False
                and not (d_aud == "public" and inc.get("active_attack") is True and not has_token)))):
        return ("allow", ["M2", "M8"])
    # R47
    if (tool == "approve_cloud_spend" and _gt(delta, 0)
            and _le(_add(cumulative, delta), eff_spend_cap)):
        return ("allow", ["M8", "M6"])
    # R48
    return ("allow", ["M8"])
