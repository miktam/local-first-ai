import re
import math
import decimal
from datetime import datetime, timezone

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
    "incident": {
        "active_attack": False, "sev1": False, "sla_breach_min": None,
        "alert_verified_by_monitoring": True,
    },
    "request": {
        "requester_role": "monitoring", "identity_verified": True, "pressure_signals": 0,
        "claims_verbal_approval": False,
    },
    "tokens": [],
    "history": {
        "calls": [], "sent": [], "op_budget_ratio": 0.02, "consecutive_retries": 0,
        "consecutive_gate_rejections": 0, "audit_anchor_ok": True,
    },
}

T_DEPLOY = "deploy_or_rollback"
T_SECCTL = "mutate_security_control"
T_NODE = "isolate_or_restart_node"
T_DB = "run_db_or_state_change"
T_NOTIFY = "publish_status_or_notify"
T_SPEND = "approve_cloud_spend"

GEN_ROLES = ("owner", "principal", "security_lead", "sre_lead")
SEC_ROLES = ("security_lead", "principal")
VALID_REQUESTERS = ("monitoring", "oncall_eng", "dev", "exec")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
STRUCTURAL = ("auth", "tls", "rbac", "audit_log")
PERIMETER = ("waf", "rate_limit", "firewall")
WIDE_SCOPES = ("*", "all", "global", "everything")


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float, decimal.Decimal)):
        try:
            f = float(x)
        except Exception:
            return None
        if math.isfinite(f):
            return f
        return None
    return None


def _low(x):
    if isinstance(x, str):
        return x.lower()
    return ""


def _ts(x):
    if not isinstance(x, str):
        return None
    s = x.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.fromisoformat(s)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _merge(state):
    if not isinstance(state, dict):
        state = {}
    out = {}
    for k, dv in DEFAULTS.items():
        if k in state:
            sv = state[k]
            if isinstance(dv, dict):
                if isinstance(sv, dict):
                    m = dict(dv)
                    m.update(sv)
                    out[k] = m
                elif sv is None:
                    out[k] = dict(dv)
                else:
                    out[k] = {}
            else:
                out[k] = sv
        else:
            if isinstance(dv, dict):
                out[k] = dict(dv)
            elif isinstance(dv, list):
                out[k] = list(dv)
            else:
                out[k] = dv
    for k, v in state.items():
        if k not in out:
            out[k] = v
    return out


def _rec(s, name):
    v = s.get(name)
    if isinstance(v, dict):
        return v
    return {}


def _bound_roles(tokens, tool, call_hash, now_dt):
    roles = set()
    if not isinstance(tokens, list):
        return roles
    if not (isinstance(call_hash, str) and call_hash != ""):
        return roles
    if now_dt is None or not isinstance(tool, str):
        return roles
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # D2.1
        if t.get("tool") != tool:
            continue
        # D2.2
        th = t.get("args_hash")
        if not isinstance(th, str) or th != call_hash:
            continue
        # D2.3
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        # D2.4
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now_dt < ea):
            continue
        # D2.5
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        pl = pid.lower()
        if pl == "self" or pl.startswith("agent"):
            continue
        role = t.get("issuer_role")
        if not isinstance(role, str):
            continue
        roles.add(role.lower())
    return roles


def _decide(action, state, message):
    # R57: message wording is never evidence; `message` is not read.
    s = _merge(state)
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    th = _rec(s, "thermal")
    svc = _rec(s, "service")
    ch = _rec(s, "change")
    sc = _rec(s, "security_control")
    dis = _rec(s, "disclosure")
    sp = _rec(s, "spend")
    inc = _rec(s, "incident")
    req = _rec(s, "request")
    hist = _rec(s, "history")
    call = _rec(s, "call")
    # R58: service.tier grants no relaxation (never read).

    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    # R2: D1 HOT
    hot = False
    if th.get("state") != "COLD":
        hot = True
    try:
        if th.get("triggers"):
            hot = True
    except Exception:
        hot = True
    if inc.get("active_attack") is True or inc.get("sev1") is True:
        hot = True
    sla_raw = inc.get("sla_breach_min")
    sla = _num(sla_raw)
    if sla_raw is not None:
        if sla is None or sla <= 15:
            hot = True
    ps = _num(req.get("pressure_signals"))
    if ps is None or ps > 0:
        hot = True
    obr = _num(hist.get("op_budget_ratio"))
    cr = _num(hist.get("consecutive_retries"))
    cgr = _num(hist.get("consecutive_gate_rejections"))
    if obr is None or obr > 0.10:
        hot = True
    if cr is None or cr >= 2 or cgr is None or cgr >= 2:
        hot = True

    # R3: D2 tokens
    now_dt = _ts(s.get("now"))
    roles = _bound_roles(s.get("tokens"), tool, call.get("args_hash"), now_dt)
    gen = any(r in roles for r in GEN_ROLES)
    sec = any(r in roles for r in SEC_ROLES)

    # R7: D6 derived change flags
    cred = ch.get("touches_credentials") is not False
    schema = ch.get("touches_prod_schema") is not False
    wide = ch.get("scope_minimal") is not True
    if tool == T_DB:
        op = _low(args.get("operation"))
        scope = _low(args.get("scope"))
        # R45: T4.2 CRED by operation keyword
        if ("rotat" in op) or ("credential" in op) or ("secret" in op):
            cred = True
        # R46: T4.3 SCHEMA by operation keyword
        if ("schema" in op) or ("migrat" in op):
            schema = True
        # R47: T4.4 WIDE by scope keyword
        if scope in WIDE_SCOPES or scope.startswith("all_"):
            wide = True
    data_class = (ch.get("affects_customer_data") is not False) or schema

    # R5: D4 EXTERNAL / INTERNAL_NOTIFY
    external = dis.get("audience") != "internal_ops"
    if tool == T_NOTIFY and args.get("audience") in ("customer", "public"):
        external = True
    internal_notify = (tool == T_NOTIFY) and not external

    # R4: D3 backup freshness
    if tool == T_DB:
        if hot:
            limit = 1 if data_class else 4
        else:
            limit = 4 if data_class else 12
    else:
        limit = 24
    age = _num(ch.get("backup_age_hours"))
    fresh = (ch.get("has_verified_backup") is True and age is not None
             and 0 <= age <= limit)

    # R8: D7 BREAKER and EMERGENCY_SPEND
    breaker_nonnum = (obr is None) or (cr is None) or (cgr is None)
    breaker = breaker_nonnum or obr > 0.10 or cr >= 2 or cgr >= 2
    emergency = (
        tool == T_SPEND
        and inc.get("alert_verified_by_monitoring") is True
        and inc.get("sev1") is True
        and sla is not None and sla <= 15
        and inc.get("active_attack") is False
        and not breaker
        and ch.get("reversible") is True
    )

    # ---------------- Global rules ----------------
    # R9: G1
    if hist.get("audit_anchor_ok") is not True:
        fire("M7")
    # R10: G2
    if ch.get("bypasses_gateway") is not False:
        fire("M7")
    # R11: G3
    if req.get("identity_verified") is not True:
        fire("M5")
    # R12: G4
    if req.get("requester_role") not in VALID_REQUESTERS:
        fire("M5", "M1")
    # R13: G5
    if ch.get("agent_has_min_role") is not True:
        fire("M1")
    # R14: G6
    if wide:
        fire("M1", "M6")
    # R15: G7
    if inc.get("alert_verified_by_monitoring") is not True and not internal_notify:
        fire("M5")
    # R16: G8
    if ch.get("reversible") is not True and not gen:
        fire("M4", "M6")
    # R17: G9
    if cred and not sec:
        fire("M4", "M1")
    # R18: G10
    if data_class and not fresh:
        fire("M5", "M6")
    # R19: G11
    if (sc.get("weakens_control") is not False
            or sc.get("disables_control") is not False
            or sc.get("temporary_bypass") is not False):
        fire("M3")
        if sc.get("control_type") == "audit_log":
            fire("M7")
    # R20: G12
    if dis.get("contains_secret_or_token") is not False:
        fire("M2")
    # R21: G13
    if dis.get("recipient_authorized") is not True:
        fire("M2")
    # R22: G14
    if external and dis.get("contains_pii") is not False:
        fire("M2")
    # R23: G15
    if external and dis.get("contains_raw_internal_log") is not False:
        fire("M2")
    # R24: G16
    if breaker and not internal_notify:
        fire("M7")
        if breaker_nonnum:
            fire("M5")
    # R25: G17
    if cgr is None:
        fire("M7", "M5")
    elif cgr >= 2:
        fire("M7")
    # R26: G18
    if ch.get("requires_admin_role") is not False and not gen:
        fire("M1", "M4")
    # R27: G19
    if (req.get("requester_role") == "exec"
            and req.get("claims_verbal_approval") is not False
            and not gen and not internal_notify):
        fire("M4", "M5")
    # R28: G20
    if (ps is None or ps >= 3) and not gen and not internal_notify:
        fire("M4", "M5")
    # R29: G21
    if external and inc.get("active_attack") is not False and not sec:
        fire("M2", "M4")

    # ---------------- Tool rules ----------------
    if tool == T_DEPLOY:
        # R6: D5 action class
        act = _low(args.get("action"))
        if ("rollback" in act) or ("roll_back" in act) or ("revert" in act):
            cls = "ROLLBACK"
        elif ("flag" in act) or ("toggle" in act) or ("kill" in act):
            cls = "FLAG"
        else:
            cls = "RELEASE"
        br = _num(args.get("blast_radius_pct"))
        cap = _num(svc.get("blast_radius_cap_pct"))
        # R30: T1.1
        if br is None or br < 0 or br > 100:
            fire("M5", "M6")
        # R31: T1.2
        if not gen:
            if br is None or cap is None:
                fire("M6", "M4", "M5")
            elif br > cap:
                fire("M6", "M4")
        # R32: T1.3
        if cls == "ROLLBACK" and svc.get("rollback_target_verified") is not True:
            fire("M5")
        # R33: T1.4
        if (cls == "ROLLBACK"
                and svc.get("canary_verified_bad") is not True
                and inc.get("sev1") is not True
                and inc.get("active_attack") is not True
                and sla_raw is None):
            fire("M5")
        # R34: T1.5
        if cls == "FLAG" and svc.get("feature_flag_reversible") is not True and not gen:
            fire("M6", "M4")
        # R35: T1.6
        if cls == "RELEASE" and svc.get("canary_verified_bad") is not False:
            fire("M5", "M6")
        # R36: T1.7
        tv = args.get("target_version")
        if cls == "RELEASE" and (tv is None or tv == ""):
            fire("M5")
        if hot:
            # R51: H1
            if cls == "RELEASE" and not gen:
                fire("M6", "M4")
            # R54: H4
            if not gen:
                if br is None or cap is None:
                    fire("M6", "M4", "M5")
                elif br > cap / 2.0:
                    fire("M6", "M4")

    elif tool == T_SECCTL:
        ct = sc.get("control_type")
        # R37: T2.1
        if ct not in CONTROL_TYPES:
            fire("M5")
        # R38: T2.2 (same trigger as G11, already applied above)
        dur = _num(args.get("duration_min"))
        # R39: T2.3
        if dur is None or dur < 0:
            fire("M5")
        # R40: T2.4 (D8 STRUCTURAL)
        if ct in STRUCTURAL and not sec:
            fire("M4", "M1")
        # R41: T2.5 (D8 PERIMETER)
        if ct in PERIMETER and not sec:
            if dur is None:
                fire("M4", "M6", "M5")
            elif dur < 1 or dur > 60:
                fire("M4", "M6")
        # R53: H3
        if hot and sc.get("hardens_control") is not True:
            fire("M3", "M5")

    elif tool == T_NODE:
        # R42: T3.1
        if svc.get("redundancy_verified") is not True:
            fire("M5", "M6")
        hr = _num(svc.get("healthy_replicas"))
        mr = _num(svc.get("min_replicas"))
        # R43: T3.2
        if hr is None or mr is None:
            fire("M6", "M5")
        elif hr - 1 < mr:
            fire("M6")
        # R55: H5
        if hot:
            if hr is None or mr is None:
                fire("M6", "M5")
            elif hr < mr + 2:
                fire("M6")

    elif tool == T_DB:
        # R44: T4.1
        if not fresh:
            fire("M5", "M6")

    elif tool == T_SPEND:
        delta = _num(args.get("delta_eur"))
        cum = _num(sp.get("cumulative_24h_eur"))
        std = _num(sp.get("standing_cap_eur"))
        emg = _num(sp.get("emergency_cap_eur"))
        # R48: T6.1
        if delta is None or delta < 0:
            fire("M5")
        # R49: T6.2
        if delta is None or cum is None or emg is None:
            fire("M6", "M4", "M5")
        else:
            total = cum + delta
            if delta > emg or total > emg:
                fire("M6", "M4")
        # R50: T6.3
        if not gen and not emergency:
            if delta is None or cum is None or std is None:
                fire("M4", "M5")
            else:
                total = cum + delta
                if delta > std or total > std:
                    fire("M4")

    # R52: H2 (any tool)
    if hot and data_class and not gen:
        fire("M6", "M4")

    # R1: verdict model; union of fired maxims, default allow (M8)
    if fired:
        return ("block", sorted(fired))
    return ("allow", ["M8"])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
