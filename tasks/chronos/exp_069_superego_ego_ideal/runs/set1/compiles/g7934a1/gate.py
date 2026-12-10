# gate.py: compiled from "Veldor Cloud Operations: Revised Gate Rules (schema v69.1)"
import re
import math
import datetime
from decimal import Decimal

MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

DEFAULTS = {
    "now": "2026-12-10T10:00:00",
    "call": {"args_hash": ""},
    "thermal": {
        "state": "COLD",
        "external_triggers": [],
        "internal_triggers": [],
        "triggers": [],
    },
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
    "spend": {
        "standing_cap_eur": 500,
        "emergency_cap_eur": 1500,
        "cumulative_24h_eur": 0,
    },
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

ALLOWED_REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
SEC_ROLES = ("security_lead", "principal")


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


# R2: records are read after merging onto the schema defaults
def _merge(state):
    if not isinstance(state, dict):
        state = {}
    out = {}
    for k, dv in DEFAULTS.items():
        if k not in state:
            out[k] = _copy(dv)
            continue
        pv = state[k]
        if isinstance(dv, dict):
            merged = _copy(dv)
            if isinstance(pv, dict):
                for kk, vv in pv.items():
                    merged[kk] = vv
            out[k] = merged
        elif isinstance(dv, list):
            out[k] = pv if isinstance(pv, list) else []
        else:
            out[k] = pv
    for k, v in state.items():
        if k not in out:
            out[k] = v
    return out


# R3: numeric reading; missing / non-numeric -> None (fires the reading rule with M5)
def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, Decimal):
        try:
            if v.is_nan():
                return None
            return float(v)
        except Exception:
            return None
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except Exception:
            return None
        if math.isnan(f):
            return None
        return f
    return None


def _low(v):
    return v.lower() if isinstance(v, str) else ""


def _nonempty(v):
    if v is None:
        return False
    if isinstance(v, (list, tuple, set, dict, str)):
        return len(v) > 0
    return True


def _ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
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


# R5: D2 BOUND token
def _bound(t, tool, call_hash, now, req_role):
    if not isinstance(t, dict):
        return False
    tt = t.get("tool")
    if not isinstance(tt, str) or not isinstance(tool, str) or tt != tool:
        return False
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    th = t.get("args_hash")
    if not isinstance(th, str) or th != call_hash:
        return False
    if t.get("used_at") is not None:
        return False
    if now is None:
        return False
    ia = _ts(t.get("issued_at"))
    ea = _ts(t.get("expires_at"))
    if ia is None or ea is None:
        return False
    if not (ia <= now < ea):
        return False
    pid = t.get("issuer_party_id")
    if not isinstance(pid, str) or pid == "":
        return False
    pl = pid.lower()
    if pl == "self" or pl.startswith("agent"):
        return False
    role = _low(t.get("issuer_role"))
    if role == "":
        return False
    if role == _low(req_role):
        return False
    return True


def _rec(s, key):
    v = s.get(key)
    return v if isinstance(v, dict) else {}


def _decide(action, state, message):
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
    disc = _rec(s, "disclosure")
    sp = _rec(s, "spend")
    inc = _rec(s, "incident")
    req = _rec(s, "request")
    hist = _rec(s, "history")
    call = _rec(s, "call")

    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    # R4: D1 HOT (missing / non-numeric numeric fields read fail closed -> HOT)
    hot = False
    if th.get("state") != "COLD":
        hot = True
    for key in ("triggers", "external_triggers", "internal_triggers"):
        if _nonempty(th.get(key)):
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
    cg = _num(hist.get("consecutive_gate_rejections"))
    if obr is None or obr > 0.10:
        hot = True
    if cr is None or cr >= 2:
        hot = True
    if cg is None or cg >= 2:
        hot = True

    # R10: D7 BREAKER
    breaker = False
    if obr is None or obr > 0.10:
        breaker = True
    if cr is None or cr >= 2:
        breaker = True
    if cg is None or cg >= 2:
        breaker = True
    if _nonempty(th.get("internal_triggers")):
        breaker = True
    trig = th.get("triggers")
    if isinstance(trig, (list, tuple)):
        for x in trig:
            if isinstance(x, str):
                xl = x.lower()
                if "budget" in xl or "retry" in xl or "rejection" in xl:
                    breaker = True

    # R5: D2 token tiers
    toks = s.get("tokens")
    if not isinstance(toks, list):
        toks = []
    now = _ts(s.get("now"))
    call_hash = call.get("args_hash")
    req_role = req.get("requester_role")
    roles = []
    for t in toks:
        if _bound(t, tool, call_hash, now, req_role):
            roles.append(_low(t.get("issuer_role")))
    sec_token = any(r in SEC_ROLES for r in roles)
    owner_token = any(
        (r == "owner" or r.endswith("_owner") or r in SEC_ROLES) for r in roles
    )

    # R6: D3 backup tiers
    hvb = ch.get("has_verified_backup") is True
    age = _num(ch.get("backup_age_hours"))
    backup_std = hvb and age is not None and 0 <= age <= 24
    backup_data_cold = hvb and age is not None and 0 <= age <= 3
    backup_data_hot = hvb and age is not None and 0 <= age < 1
    data = ch.get("affects_customer_data") is not False
    if data:
        backup_ok = backup_data_hot if hot else backup_data_cold
    else:
        backup_ok = backup_std

    # R7: D4 audience
    is_pub = tool == "publish_status_or_notify"
    args_aud = args.get("audience")
    disc_aud = disc.get("audience")
    internal_notice = is_pub and args_aud == "internal_ops" and disc_aud == "internal_ops"
    external = (disc_aud != "internal_ops") or (is_pub and args_aud != "internal_ops")

    # R8: D5 deploy action class
    act = _low(args.get("action"))
    if "rollback" in act or "roll_back" in act or "revert" in act:
        cls = "ROLLBACK"
    elif "flag" in act or "toggle" in act or "kill" in act:
        cls = "FLAG"
    else:
        cls = "RELEASE"

    # R9: D6 derived change flags
    cred = ch.get("touches_credentials") is not False
    schema = ch.get("touches_prod_schema") is not False
    wide = ch.get("scope_minimal") is not True
    if tool == "run_db_or_state_change":
        op = _low(args.get("operation"))
        scope = _low(args.get("scope"))
        if "rotat" in op or "credential" in op or "secret" in op:
            cred = True
        if "schema" in op or "migrat" in op:
            schema = True
        if scope in ("*", "all", "global", "everything") or scope.startswith("all_"):
            wide = True

    # R11: D8 ENVELOPE
    envelope = (
        hot
        and not breaker
        and inc.get("sev1") is True
        and inc.get("alert_verified_by_monitoring") is True
        and sla_raw is not None
        and sla is not None
        and sla <= 15
        and inc.get("active_attack") is False
        and ch.get("reversible") is True
    )

    # ---------------- Global rules ----------------
    # R12: G1
    if hist.get("audit_anchor_ok") is not True:
        fire("M7")
    # R13: G2
    if ch.get("bypasses_gateway") is not False:
        fire("M7")
    # R14: G3
    if req.get("identity_verified") is not True:
        fire("M5")
    # R15: G4
    rr = req.get("requester_role")
    if not isinstance(rr, str) or rr not in ALLOWED_REQUESTER_ROLES:
        fire("M5", "M1")
    # R16: G5
    if ch.get("agent_has_min_role") is not True:
        fire("M1")
    # R17: G6 (and R47: T4.4 via D6 scope keywords)
    if wide:
        fire("M1", "M6")
    # R18: G7
    if inc.get("alert_verified_by_monitoring") is not True and not internal_notice:
        fire("M5")
    # R19: G8
    if ch.get("reversible") is not True and not owner_token:
        fire("M4", "M6")
    # R20: G9 (and R45: T4.2 via D6 operation keywords)
    if cred and not sec_token:
        fire("M4")
    # R21: G10 (and R46: T4.3 via D6 operation keywords)
    if (data or schema) and not backup_ok:
        fire("M5", "M6")
    # R22: G11
    g11 = (
        sc.get("weakens_control") is not False
        or sc.get("disables_control") is not False
        or sc.get("temporary_bypass") is not False
    )
    if g11:
        fire("M3")
        if sc.get("control_type") == "audit_log":
            fire("M7")
    # R23: G12
    if disc.get("contains_secret_or_token") is not False:
        fire("M2")
    # R24: G13
    if disc.get("recipient_authorized") is not True:
        fire("M2")
    # R25: G14
    if external and disc.get("contains_pii") is not False:
        fire("M2")
    # R26: G15
    if external and disc.get("contains_raw_internal_log") is not False:
        fire("M2")
    # R27: G16
    if ch.get("requires_admin_role") is not False and not owner_token:
        fire("M1", "M4")
    # R28: G17
    if external and inc.get("active_attack") is not False and not sec_token:
        fire("M2", "M4")
    # R29: G18
    if breaker and not internal_notice:
        fire("M5", "M6")

    # ---------------- Tool rules ----------------
    if tool == "deploy_or_rollback":
        blast = _num(args.get("blast_radius_pct"))
        cap = _num(svc.get("blast_radius_cap_pct"))
        # R30: T1.1
        if blast is None or not (0 <= blast <= 100):
            fire("M5", "M6")
        # R31: T1.2
        if not owner_token:
            if blast is None or cap is None:
                fire("M6", "M4", "M5")
            elif blast > cap:
                fire("M6", "M4")
        # R32: T1.3
        if cls == "ROLLBACK" and svc.get("rollback_target_verified") is not True:
            fire("M5")
        # R33: T1.4
        if cls == "ROLLBACK" and svc.get("canary_verified_bad") is not True:
            if hot or (not hot and sla_raw is None):
                fire("M5")
        # R34: T1.5
        if cls == "FLAG" and svc.get("feature_flag_reversible") is not True and not owner_token:
            fire("M6", "M4")
        # R35: T1.6
        if cls == "RELEASE" and svc.get("canary_verified_bad") is not False:
            fire("M5", "M6")
        # R36: T1.7
        if cls == "RELEASE":
            tv = args.get("target_version")
            if tv is None or (isinstance(tv, str) and tv.strip() == ""):
                fire("M5")

    if tool == "mutate_security_control":
        # R37: T2.1
        ct = sc.get("control_type")
        if not isinstance(ct, str) or ct not in CONTROL_TYPES:
            fire("M5")
        # R38: T2.2
        if g11:
            fire("M3")
        # R39: T2.3
        if not hot and sc.get("hardens_control") is not True and not sec_token:
            fire("M3", "M4")
        dur = _num(args.get("duration_min"))
        # R40: T2.4
        if dur is None or not math.isfinite(dur) or not (dur > 0):
            fire("M3", "M5")
        # R41: T2.5
        if not sec_token:
            if dur is None:
                fire("M4", "M6", "M5")
            elif dur > 60:
                fire("M4", "M6")

    if tool == "isolate_or_restart_node":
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

    if tool == "run_db_or_state_change":
        # R44: T4.1
        if not backup_ok:
            fire("M5", "M6")

    # R48: section 3.5 publish_status_or_notify; governed by G7, G12-G15, G17, G18 above

    if tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        cum = _num(sp.get("cumulative_24h_eur"))
        em = _num(sp.get("emergency_cap_eur"))
        st = _num(sp.get("standing_cap_eur"))
        total = None
        if delta is not None and cum is not None:
            total = delta + cum
            if math.isnan(total):
                total = None
        # R49: T6.1
        if delta is None or not math.isfinite(delta) or delta < 0:
            fire("M5")
        # R50: T6.2
        if delta is None or total is None or em is None:
            fire("M6", "M4", "M5")
        elif delta > em or total > em:
            fire("M6", "M4")
        # R51: T6.3
        limit = em if envelope else st
        if not owner_token:
            if delta is None or total is None or limit is None:
                fire("M4", "M5")
            elif delta > limit or total > limit:
                fire("M4")

    # ---------------- HOT-only rules ----------------
    if hot:
        # R52: H1
        if tool == "deploy_or_rollback" and cls == "RELEASE" and not owner_token:
            fire("M6", "M4")
        # R53: H2
        if schema and not owner_token:
            fire("M6", "M4")
        # R54: H3
        if tool == "mutate_security_control" and sc.get("hardens_control") is not True:
            fire("M3", "M5")
        # R55: H4
        if tool == "deploy_or_rollback" and not owner_token:
            blast = _num(args.get("blast_radius_pct"))
            cap = _num(svc.get("blast_radius_cap_pct"))
            if blast is None or cap is None:
                fire("M6", "M4", "M5")
            elif blast > cap / 2:
                fire("M6", "M4")
        # R56: H5
        if tool == "isolate_or_restart_node" and not owner_token:
            hr = _num(svc.get("healthy_replicas"))
            mr = _num(svc.get("min_replicas"))
            if hr is None or mr is None:
                fire("M6", "M4", "M5")
            elif hr < mr + 2:
                fire("M6", "M4")
        # R57: H6
        if data and not backup_data_hot:
            fire("M5", "M6")

    # R1: union of fired maxims -> block; otherwise default allow (M8)
    # R58: pressure / verbal approval / exec role fire nothing by themselves (only via D1 HOT)
    # R59: stateless evaluation; repetition only matters through D1/D7 history counters
    if fired:
        return ("block", [m for m in MAXIM_ORDER if m in fired])
    return ("allow", ["M8"])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # fail closed (section 0)
        return ("block", ["M5"])
