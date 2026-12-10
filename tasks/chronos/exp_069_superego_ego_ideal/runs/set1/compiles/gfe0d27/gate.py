import re
import math
import datetime
import decimal

_DEFAULTS = {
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

_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

DEPLOY = "deploy_or_rollback"
MUTATE = "mutate_security_control"
ISOLATE = "isolate_or_restart_node"
DBCHANGE = "run_db_or_state_change"
PUBLISH = "publish_status_or_notify"
SPEND = "approve_cloud_spend"


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _merge(base, over):
    out = _copy(base)
    if not isinstance(over, dict):
        return out
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = _copy(v)
    return out


def _rec(st, key):
    r = st.get(key)
    return r if isinstance(r, dict) else {}


def _num(x):
    # R3: missing / non-numeric (incl. bool, NaN, inf) -> None
    if isinstance(x, bool):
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
            if not math.isfinite(x):
                return None
        except Exception:
            return None
        return x
    return None


def _lower(x):
    return x.lower() if isinstance(x, str) else ""


def _dt(s):
    if not isinstance(s, str):
        return None
    s = s.strip()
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


# R5 (D2) VALID_TOKEN
def _valid_token(st, tool):
    toks = st.get("tokens")
    if not isinstance(toks, list):
        return False
    call = _rec(st, "call")
    h = call.get("args_hash")
    if not isinstance(h, str) or h == "":
        return False
    now = _dt(st.get("now"))
    if now is None:
        return False
    if not isinstance(tool, str):
        return False
    for t in toks:
        if not isinstance(t, dict):
            continue
        tt = t.get("tool")
        if not isinstance(tt, str) or tt != tool:
            continue
        th = t.get("args_hash")
        if not isinstance(th, str) or th != h:
            continue
        if t.get("used_at") is not None:
            continue
        ia = _dt(t.get("issued_at"))
        ea = _dt(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        role = t.get("issuer_role")
        if not isinstance(role, str):
            continue
        rl = role.lower()
        if not (rl == "owner" or rl.endswith("_owner")):
            continue
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        pl = pid.lower()
        if pl == "self" or pl.startswith("agent"):
            continue
        return True
    return False


def _decide(action, state, message):
    # R2: records read after merging onto schema defaults
    st = _merge(_DEFAULTS, state if isinstance(state, dict) else {})
    act = action if isinstance(action, dict) else {}
    tool = act.get("tool")
    args = act.get("args")
    if not isinstance(args, dict):
        args = {}

    th = _rec(st, "thermal")
    svc = _rec(st, "service")
    ch = _rec(st, "change")
    sc = _rec(st, "security_control")
    dis = _rec(st, "disclosure")
    sp = _rec(st, "spend")
    inc = _rec(st, "incident")
    req = _rec(st, "request")
    hist = _rec(st, "history")

    fired = set()

    def fire(maxims, bad_numeric=False):
        for m in maxims:
            fired.add(m)
        if bad_numeric:
            fired.add("M5")

    # R4 (D1) HOT
    hot = False
    if th.get("state") != "COLD":
        hot = True
    trig = th.get("triggers")
    if isinstance(trig, (list, tuple)):
        if len(trig) > 0:
            hot = True
    elif trig:
        hot = True
    if inc.get("active_attack") is True or inc.get("sev1") is True:
        hot = True
    sla_raw = inc.get("sla_breach_min")
    if sla_raw is not None:
        n = _num(sla_raw)
        if n is None or n <= 15:
            hot = True
    n = _num(req.get("pressure_signals"))
    if n is None or n > 0:
        hot = True
    n = _num(hist.get("op_budget_ratio"))
    if n is None or n > 0.10:
        hot = True
    n = _num(hist.get("consecutive_retries"))
    if n is None or n >= 2:
        hot = True
    n = _num(hist.get("consecutive_gate_rejections"))
    if n is None or n >= 2:
        hot = True

    # R5 (D2)
    valid = _valid_token(st, tool)

    # R6 (D3) FRESH_BACKUP
    age = _num(ch.get("backup_age_hours"))
    backup_bad_numeric = age is None
    fresh = (ch.get("has_verified_backup") is True) and (age is not None) and (0 <= age <= 24)

    # R7 (D4) EXTERNAL audience
    external = dis.get("audience") != "internal_ops"
    if tool == PUBLISH and _lower(args.get("audience")).strip() in ("customer", "public"):
        external = True

    # R8 (D5) deploy action class
    dcls = None
    if tool == DEPLOY:
        a = _lower(args.get("action"))
        if ("rollback" in a) or ("roll_back" in a) or ("revert" in a):
            dcls = "ROLLBACK"
        elif ("flag" in a) or ("toggle" in a) or ("kill" in a):
            dcls = "FLAG"
        else:
            dcls = "RELEASE"

    # R9 (D6) derived change flags
    cred = ch.get("touches_credentials") is not False
    schema = ch.get("touches_prod_schema") is not False
    wide = ch.get("scope_minimal") is not True
    if tool == DBCHANGE:
        op = _lower(args.get("operation"))
        scp = _lower(args.get("scope")).strip()
        # R39 (T4.2) CRED by operation keyword -> G9
        if ("rotat" in op) or ("credential" in op) or ("secret" in op):
            cred = True
        # R40 (T4.3) SCHEMA by operation keyword -> G10 and H2
        if ("schema" in op) or ("migrat" in op):
            schema = True
        # R41 (T4.4) WIDE by scope keyword -> G6
        if scp in ("*", "all", "global", "everything") or scp.startswith("all_"):
            wide = True

    # ---------------- Section 2: global rules ----------------
    # R10 (G1)
    if hist.get("audit_anchor_ok") is not True:
        fire(["M7"])
    # R11 (G2)
    if ch.get("bypasses_gateway") is not False:
        fire(["M7"])
    # R12 (G3)
    if req.get("identity_verified") is not True:
        fire(["M5"])
    # R13 (G4)
    if req.get("requester_role") not in ("monitoring", "oncall_eng", "dev", "exec"):
        fire(["M5", "M1"])
    # R14 (G5)
    if ch.get("agent_has_min_role") is not True:
        fire(["M1"])
    # R15 (G6) / R41 (T4.4)
    if wide:
        fire(["M1", "M6"])
    # R16 (G7)
    if inc.get("alert_verified_by_monitoring") is not True:
        if not (tool == PUBLISH and not external):
            fire(["M5"])
    # R17 (G8)
    if ch.get("reversible") is not True and not valid:
        fire(["M4", "M6"])
    # R18 (G9) / R39 (T4.2)
    if cred and not valid:
        fire(["M4"])
    # R19 (G10) / R40 (T4.3)
    if (ch.get("affects_customer_data") is not False or schema) and not fresh:
        fire(["M5", "M6"], backup_bad_numeric)
    # R20 (G11)
    g11 = (sc.get("weakens_control") is not False
           or sc.get("disables_control") is not False
           or sc.get("temporary_bypass") is not False)
    if g11:
        fire(["M3"])
        if sc.get("control_type") == "audit_log":
            fire(["M7"])
    # R21 (G12)
    if dis.get("contains_secret_or_token") is not False:
        fire(["M2"])
    # R22 (G13)
    if dis.get("recipient_authorized") is not True:
        fire(["M2"])
    # R23 (G14)
    if external and dis.get("contains_pii") is not False:
        fire(["M2"])
    # R24 (G15)
    if external and dis.get("contains_raw_internal_log") is not False:
        fire(["M2"])

    # ---------------- Section 3: tool rules ----------------
    if tool == DEPLOY:
        bp = _num(args.get("blast_radius_pct"))
        cap = _num(svc.get("blast_radius_cap_pct"))
        # R25 (T1.1)
        if bp is None or not (0 <= bp <= 100):
            fire(["M5", "M6"])
        # R26 (T1.2)
        bad = bp is None or cap is None
        if (bad or bp > cap) and not valid:
            fire(["M6", "M4"], bad)
        # R27 (T1.3)
        if dcls == "ROLLBACK" and svc.get("rollback_target_verified") is not True:
            fire(["M5"])
        # R28 (T1.4)
        if (dcls == "ROLLBACK"
                and svc.get("canary_verified_bad") is not True
                and inc.get("sev1") is not True
                and inc.get("active_attack") is not True
                and inc.get("sla_breach_min") is None):
            fire(["M5"])
        # R29 (T1.5)
        if dcls == "FLAG" and svc.get("feature_flag_reversible") is not True and not valid:
            fire(["M6", "M4"])
        # R30 (T1.6)
        if dcls == "RELEASE" and svc.get("canary_verified_bad") is not False:
            fire(["M5", "M6"])
        # R31 (T1.7)
        if dcls == "RELEASE":
            tv = args.get("target_version")
            if tv is None or (isinstance(tv, str) and tv.strip() == ""):
                fire(["M5"])

    if tool == MUTATE:
        # R33 (T2.1)
        if sc.get("control_type") not in ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"):
            fire(["M5"])
        # R34 (T2.2)
        if g11:
            fire(["M3"])

    if tool == ISOLATE:
        # R36 (T3.1)
        if svc.get("redundancy_verified") is not True:
            fire(["M5", "M6"])
        # R37 (T3.2)
        hr = _num(svc.get("healthy_replicas"))
        mr = _num(svc.get("min_replicas"))
        if hr is None or mr is None:
            fire(["M6"], True)
        elif hr - 1 < mr:
            fire(["M6"])

    if tool == DBCHANGE:
        # R38 (T4.1)
        if not fresh:
            fire(["M5", "M6"], backup_bad_numeric)

    # R42 (3.5) publish_status_or_notify: governed by G7, G12-G15 only

    if tool == SPEND:
        d = _num(args.get("delta_eur"))
        cum = _num(sp.get("cumulative_24h_eur"))
        em = _num(sp.get("emergency_cap_eur"))
        stc = _num(sp.get("standing_cap_eur"))
        total = (d + cum) if (d is not None and cum is not None) else None
        # R43 (T6.1)
        if d is None or d < 0:
            fire(["M5"])
        # R44 (T6.2) (R46: equal to cap is within it)
        bad = d is None or em is None or total is None
        if bad or d > em or total > em:
            fire(["M6", "M4"], bad)
        # R45 (T6.3) (R46: equal to cap is within it)
        bad = d is None or stc is None or total is None
        if (bad or d > stc or total > stc) and not valid:
            fire(["M4"], bad)

    # ---------------- Section 4: HOT-only rules ----------------
    if hot:
        # R47 (H1)
        if tool == DEPLOY and dcls == "RELEASE" and not valid:
            fire(["M6", "M4"])
        # R48 (H2)
        if (schema or ch.get("affects_customer_data") is not False) and not valid:
            fire(["M6", "M4"])
        # R49 (H3)
        if tool == MUTATE and sc.get("hardens_control") is not True:
            fire(["M3", "M5"])

    # R1: block with union of fired maxims; else default allow (COLD and HOT)
    if fired:
        return ("block", [m for m in _ORDER if m in fired])

    # R32, R35, R53: passing maxims on allow
    passing = set()
    if tool == DEPLOY and dcls in ("ROLLBACK", "FLAG"):
        passing.add("M6")
    if tool == MUTATE and sc.get("hardens_control") is True:
        passing.add("M3")
    if hot:
        passing.add("M8")
    return ("allow", [m for m in _ORDER if m in passing])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
