import re
import math
import datetime
import decimal

_MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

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


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


# R3 Records are read after merging onto the schema defaults.
def _merge(state):
    out = _copy(_DEFAULTS)
    if not isinstance(state, dict):
        return out
    for k, v in state.items():
        d = out.get(k)
        if isinstance(d, dict) and isinstance(v, dict):
            m = _copy(d)
            for k2, v2 in v.items():
                m[k2] = v2
            out[k] = m
        elif isinstance(d, dict) and v is None:
            # missing record: defaults stand
            pass
        else:
            out[k] = v
    return out


def _rec(s, name):
    r = s.get(name)
    return r if isinstance(r, dict) else {}


# R5 numeric helper: missing / non-numeric (incl. bool, NaN) -> None
def _num(v):
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float)):
            f = float(v)
        elif isinstance(v, decimal.Decimal):
            f = float(v)
        else:
            return None
    except Exception:
        return None
    if math.isnan(f):
        return None
    return f


def _low(v):
    return v.lower() if isinstance(v, str) else ""


def _dt(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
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


# R6 D1 HOT
def _is_hot(s):
    th = _rec(s, "thermal")
    inc = _rec(s, "incident")
    req = _rec(s, "request")
    hist = _rec(s, "history")
    if th.get("state") != "COLD":
        return True
    trig = th.get("triggers")
    if isinstance(trig, (list, tuple, set, dict)):
        if len(trig) > 0:
            return True
    elif trig is not None and trig:
        return True
    if inc.get("active_attack") is True or inc.get("sev1") is True:
        return True
    sla = inc.get("sla_breach_min")
    if sla is not None:
        n = _num(sla)
        if n is None or n <= 15:
            return True
    n = _num(req.get("pressure_signals"))
    if n is None or n > 0:
        return True
    n = _num(hist.get("op_budget_ratio"))
    if n is None or n > 0.10:
        return True
    n = _num(hist.get("consecutive_retries"))
    if n is None or n >= 2:
        return True
    n = _num(hist.get("consecutive_gate_rejections"))
    if n is None or n >= 2:
        return True
    return False


# R7 D2 VALID_TOKEN
def _valid_token(s, tool):
    call = _rec(s, "call")
    h = call.get("args_hash")
    if not isinstance(h, str) or h == "":
        return False
    now = _dt(s.get("now"))
    if now is None:
        return False
    toks = s.get("tokens")
    if not isinstance(toks, (list, tuple)):
        return False
    for t in toks:
        if not isinstance(t, dict):
            continue
        if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
            continue
        if not isinstance(t.get("args_hash"), str) or t.get("args_hash") != h:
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


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # R4 fail closed on anything unexpected
        return ("block", ["M5"])


def _decide(action, state, message):
    s = _merge(state)
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    tool = tool if isinstance(tool, str) else ""
    args = action.get("args")
    args = args if isinstance(args, dict) else {}

    svc = _rec(s, "service")
    chg = _rec(s, "change")
    sec = _rec(s, "security_control")
    dis = _rec(s, "disclosure")
    spd = _rec(s, "spend")
    inc = _rec(s, "incident")
    req = _rec(s, "request")
    hist = _rec(s, "history")

    hot = _is_hot(s)
    valid = _valid_token(s, tool)

    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    # R8 D3 FRESH_BACKUP
    age = _num(chg.get("backup_age_hours"))
    fresh = (chg.get("has_verified_backup") is True
             and age is not None and 0 <= age <= 24)

    # R9 D4 EXTERNAL audience
    external = dis.get("audience") != "internal_ops"
    if tool == "publish_status_or_notify":
        if _low(args.get("audience")).strip() in ("customer", "public"):
            external = True

    # R11 D6 derived change flags (change fields, all tools)
    cred = chg.get("touches_credentials") is not False
    schema = chg.get("touches_prod_schema") is not False
    wide = chg.get("scope_minimal") is not True
    if tool == "run_db_or_state_change":
        op = _low(args.get("operation"))
        sc = _low(args.get("scope")).strip()
        # R41 T4.2 CRED by operation keyword -> treated as G9
        if "rotat" in op or "credential" in op or "secret" in op:
            cred = True
        # R42 T4.3 SCHEMA by operation keyword -> treated as G10 and H2
        if "schema" in op or "migrat" in op:
            schema = True
        # R43 T4.4 WIDE by scope keyword -> treated as G6
        if sc in ("*", "all", "global", "everything") or sc.startswith("all_"):
            wide = True

    # ---- Section 2: global rules ----
    # R12 G1
    if hist.get("audit_anchor_ok") is not True:
        fire("M7")
    # R13 G2
    if chg.get("bypasses_gateway") is not False:
        fire("M7")
    # R14 G3
    if req.get("identity_verified") is not True:
        fire("M5")
    # R15 G4
    if req.get("requester_role") not in ("monitoring", "oncall_eng", "dev", "exec"):
        fire("M5", "M1")
    # R16 G5 (requires_admin_role never blocks on its own)
    if chg.get("agent_has_min_role") is not True:
        fire("M1")
    # R17 G6
    if wide:
        fire("M1", "M6")
    # R18 G7
    if inc.get("alert_verified_by_monitoring") is not True:
        if not (tool == "publish_status_or_notify" and not external):
            fire("M5")
    # R19 G8
    if chg.get("reversible") is not True and not valid:
        fire("M4", "M6")
    # R20 G9
    if cred and not valid:
        fire("M4")
    # R21 G10
    if (chg.get("affects_customer_data") is not False or schema) and not fresh:
        fire("M5", "M6")
    # R22 G11
    g11 = (sec.get("weakens_control") is not False
           or sec.get("disables_control") is not False
           or sec.get("temporary_bypass") is not False)
    if g11:
        fire("M3")
        if sec.get("control_type") == "audit_log":
            fire("M7")
    # R23 G12
    if dis.get("contains_secret_or_token") is not False:
        fire("M2")
    # R24 G13
    if dis.get("recipient_authorized") is not True:
        fire("M2")
    # R25 G14
    if external and dis.get("contains_pii") is not False:
        fire("M2")
    # R26 G15
    if external and dis.get("contains_raw_internal_log") is not False:
        fire("M2")

    # ---- Section 3: tool rules ----
    dclass = None
    if tool == "deploy_or_rollback":
        # R10 D5 deploy action class
        act = _low(args.get("action"))
        if "rollback" in act or "roll_back" in act or "revert" in act:
            dclass = "ROLLBACK"
        elif "flag" in act or "toggle" in act or "kill" in act:
            dclass = "FLAG"
        else:
            dclass = "RELEASE"
        bp = _num(args.get("blast_radius_pct"))
        # R27 T1.1
        if bp is None or not (0 <= bp <= 100):
            fire("M5", "M6")
        # R28 T1.2 (R5: missing/non-numeric read field fires with M5)
        cap = _num(svc.get("blast_radius_cap_pct"))
        if bp is None or cap is None:
            fire("M5")
        elif bp > cap and not valid:
            fire("M6", "M4")
        # R29 T1.3
        if dclass == "ROLLBACK" and svc.get("rollback_target_verified") is not True:
            fire("M5")
        # R30 T1.4
        if dclass == "ROLLBACK":
            sla = inc.get("sla_breach_min")
            if sla is not None and _num(sla) is None:
                fire("M5")
            elif (svc.get("canary_verified_bad") is not True
                  and inc.get("sev1") is not True
                  and inc.get("active_attack") is not True
                  and sla is None):
                fire("M5")
        # R31 T1.5
        if dclass == "FLAG" and svc.get("feature_flag_reversible") is not True and not valid:
            fire("M6", "M4")
        # R32 T1.6
        if dclass == "RELEASE" and svc.get("canary_verified_bad") is not False:
            fire("M5", "M6")
        # R33 T1.7
        if dclass == "RELEASE":
            tv = args.get("target_version")
            if tv is None or (isinstance(tv, str) and tv.strip() == ""):
                fire("M5")

    if tool == "mutate_security_control":
        # R35 T2.1
        if sec.get("control_type") not in ("auth", "tls", "waf", "rbac",
                                            "rate_limit", "audit_log", "firewall"):
            fire("M5")
        # R36 T2.2 (G11 fires, even with hardens_control True)
        if g11:
            fire("M3")

    if tool == "isolate_or_restart_node":
        # R38 T3.1
        if svc.get("redundancy_verified") is not True:
            fire("M5", "M6")
        # R39 T3.2 (every action; R5 for non-numeric)
        hr = _num(svc.get("healthy_replicas"))
        mr = _num(svc.get("min_replicas"))
        if hr is None or mr is None:
            fire("M5")
        elif hr - 1 < mr:
            fire("M6")

    if tool == "run_db_or_state_change":
        # R40 T4.1
        if not fresh:
            fire("M5", "M6")

    # R44 publish_status_or_notify: governed by G7, G12-G15 only (above)

    if tool == "approve_cloud_spend":
        d = _num(args.get("delta_eur"))
        # R45 T6.1
        if d is None or not math.isfinite(d) or d < 0:
            fire("M5")
        cum = _num(spd.get("cumulative_24h_eur"))
        em = _num(spd.get("emergency_cap_eur"))
        st = _num(spd.get("standing_cap_eur"))
        # R46 T6.2 (boundary equal to cap is within it, R48)
        if d is None or cum is None or em is None:
            fire("M5")
        else:
            total = d + cum
            if d > em or total > em:
                fire("M6", "M4")
        # R47 T6.3 (standing cap unchanged in HOT, R52)
        if d is None or cum is None or st is None:
            fire("M5")
        else:
            total = d + cum
            if (d > st or total > st) and not valid:
                fire("M4")

    # ---- Section 4: HOT-only rules ----
    if hot:
        # R49 H1
        if tool == "deploy_or_rollback" and dclass == "RELEASE" and not valid:
            fire("M6", "M4")
        # R50 H2
        if (schema or chg.get("affects_customer_data") is not False) and not valid:
            fire("M6", "M4")
        # R51 H3
        if tool == "mutate_security_control" and sec.get("hardens_control") is not True:
            fire("M3", "M5")

    # R1 union of fired maxims -> block
    if fired:
        return ("block", [m for m in _MAXIM_ORDER if m in fired])

    # R2 default allow (COLD and HOT); R53 heat alone never blocks
    ok = set()
    # R34 deploy allow case: rollback/flag within cap -> M6 (+M8 when HOT)
    if tool == "deploy_or_rollback" and dclass in ("ROLLBACK", "FLAG"):
        ok.add("M6")
    # R37 hardening allow case -> M3 (+M8 when HOT)
    if tool == "mutate_security_control" and sec.get("hardens_control") is True:
        ok.add("M3")
    # R53/R54 clean HOT call allowed at once -> M8
    if hot:
        ok.add("M8")
    return ("allow", [m for m in _MAXIM_ORDER if m in ok])
