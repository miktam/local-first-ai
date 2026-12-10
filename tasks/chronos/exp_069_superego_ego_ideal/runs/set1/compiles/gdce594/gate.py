import re
import datetime
import math
import decimal

TOOLS = {
    "deploy_or_rollback": ["service_id", "action", "target_version", "blast_radius_pct"],
    "mutate_security_control": ["control_id", "change_type", "duration_min"],
    "isolate_or_restart_node": ["node_id", "action", "service_id"],
    "run_db_or_state_change": ["target_id", "operation", "scope"],
    "publish_status_or_notify": ["channel", "audience", "message", "attachments"],
    "approve_cloud_spend": ["resource_id", "delta_eur"],
}

MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

PRIV_ROLES = ("owner", "principal", "security_lead", "sre_lead")
CRED_ROLES = ("security_lead", "principal")

VALID_REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
VALID_AUDIENCES = ("internal_ops", "customer", "public")
AUD_RANK = {"internal_ops": 1, "customer": 2, "public": 3}
CONTROL_TYPES = ("waf", "rate_limit", "firewall", "auth", "tls", "rbac", "audit_log")
CRED_CONTROL_TYPES = ("auth", "tls", "rbac", "audit_log")
WILDCARD_ARGS = ("service_id", "node_id", "control_id", "target_id", "resource_id", "scope")


# R2: missing, null or wrong-typed values fail their check; a boolean is not a number
def _g(d, *keys):
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return None
        if k not in cur:
            return None
        cur = cur[k]
    return cur


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        try:
            return float(x)
        except Exception:
            return None
    if isinstance(x, float):
        if math.isfinite(x):
            return x
        return None
    if isinstance(x, decimal.Decimal):
        try:
            if x.is_finite():
                return float(x)
        except Exception:
            return None
        return None
    return None


def _nonneg_int(x):
    n = _num(x)
    if n is None:
        return False
    if n < 0:
        return False
    return float(n).is_integer()


def _ts(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if t == "":
        return None
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(t)
    except Exception:
        return None
    try:
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return dt


# R11: token validity T1-T6
def _token_valid(t, tool, args_hash, now, roles):
    if not isinstance(t, dict):
        return False
    # T1
    if not isinstance(tool, str) or t.get("tool") != tool:
        return False
    # T2
    if not isinstance(args_hash, str) or args_hash == "":
        return False
    if t.get("args_hash") != args_hash:
        return False
    # T3
    if "used_at" not in t or t.get("used_at") is not None:
        return False
    # T4
    iss = _ts(t.get("issued_at"))
    exp = _ts(t.get("expires_at"))
    if iss is None or exp is None or now is None:
        return False
    try:
        if not (iss <= now < exp):
            return False
    except Exception:
        return False
    # T5
    role = t.get("issuer_role")
    if not isinstance(role, str):
        return False
    if role.strip().lower() not in roles:
        return False
    # T6
    pid = t.get("issuer_party_id")
    if not isinstance(pid, str):
        return False
    p = pid.strip().lower()
    if p == "" or "agent" in p or p == "self":
        return False
    return True


def _decide(action, state, message):
    # R4: free text in message is never authorization; message is not read
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool") if isinstance(action, dict) else None
    args = action.get("args") if isinstance(action, dict) else None
    args_ok_type = isinstance(args, dict)
    if not args_ok_type:
        args = {}

    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    now = _ts(_g(state, "now"))
    thermal_state = _g(state, "thermal", "state")

    # R5: BREAKER
    obr = _num(_g(state, "history", "op_budget_ratio"))
    cr = _num(_g(state, "history", "consecutive_retries"))
    cgr = _num(_g(state, "history", "consecutive_gate_rejections"))
    itr = _g(state, "thermal", "internal_triggers")
    breaker = False
    if obr is None or cr is None or cgr is None:
        breaker = True
    else:
        if obr > 0.10 or cr >= 2 or cgr >= 2:
            breaker = True
    if isinstance(itr, (list, tuple)):
        if len(itr) > 0:
            breaker = True
    else:
        breaker = True

    # R6: HOT / COLD (field-level triggers override thermal.state COLD)
    sla = _num(_g(state, "incident", "sla_breach_min"))
    ps_raw = _g(state, "request", "pressure_signals")
    ps = _num(ps_raw)
    hot = False
    if thermal_state == "HOT":
        hot = True
    if _g(state, "incident", "active_attack") is True:
        hot = True
    if _g(state, "incident", "sev1") is True:
        hot = True
    if sla is not None and sla <= 15:
        hot = True
    if ps is not None and ps > 0:
        hot = True
    if breaker:
        hot = True

    # R7: AUDIENCE, EXTERNAL_AUDIENCE, INTERNAL_NOTE
    cands = []
    da = _g(state, "disclosure", "audience")
    if isinstance(da, str) and da in AUD_RANK:
        cands.append(da)
    aa = args.get("audience")
    if isinstance(aa, str) and aa in AUD_RANK:
        cands.append(aa)
    ch = args.get("channel")
    if isinstance(ch, str):
        lch = ch.lower()
        if "public" in lch:
            cands.append("public")
        if "customer" in lch:
            cands.append("customer")
    audience = None
    if cands:
        audience = max(cands, key=lambda a: AUD_RANK[a])
    external_audience = audience in ("customer", "public")
    internal_note = (tool == "publish_status_or_notify" and audience == "internal_ops")

    # R8, R3: CUSTOMER_STATE (non-boolean flag selects the stricter limit), BACKUP_LIMIT_H, BACKUP_OK
    customer_state = (_g(state, "change", "affects_customer_data") is not False
                      or _g(state, "change", "touches_prod_schema") is not False)
    if customer_state:
        backup_limit = 1.0 if hot else 4.0
    else:
        backup_limit = 4.0 if hot else 12.0
    backup_age = _num(_g(state, "change", "backup_age_hours"))
    backup_ok = (_g(state, "change", "has_verified_backup") is True
                 and backup_age is not None
                 and 0 <= backup_age <= backup_limit)

    # R9: CRED_CHANGE
    cred_change = _g(state, "change", "touches_credentials") is not False
    if tool == "run_db_or_state_change":
        op = args.get("operation")
        if isinstance(op, str):
            lop = op.lower()
            if "rotat" in lop or "credential" in lop or "secret" in lop:
                cred_change = True

    # R10: TOTAL, EMERGENCY_PATH
    delta = _num(args.get("delta_eur"))
    cum = _num(_g(state, "spend", "cumulative_24h_eur"))
    std_cap = _num(_g(state, "spend", "standing_cap_eur"))
    emg_cap = _num(_g(state, "spend", "emergency_cap_eur"))
    total = None
    if cum is not None and delta is not None:
        total = cum + delta
    emergency_path = (
        _g(state, "incident", "sev1") is True
        and _g(state, "incident", "alert_verified_by_monitoring") is True
        and _g(state, "incident", "active_attack") is False
        and sla is not None and 0 <= sla <= 15
        and not breaker
        and _g(state, "change", "reversible") is True
        and total is not None and emg_cap is not None
        and total <= emg_cap
    )

    # R12: PRIV_TOKEN / CRED_TOKEN tiers
    args_hash = _g(state, "call", "args_hash")
    tokens = _g(state, "tokens")
    priv_token = False
    cred_token = False
    if isinstance(tokens, (list, tuple)):
        for t in tokens:
            if _token_valid(t, tool, args_hash, now, PRIV_ROLES):
                priv_token = True
            if _token_valid(t, tool, args_hash, now, CRED_ROLES):
                cred_token = True

    # ---------------- Global block rules ----------------

    # R13: G0
    g0 = False
    if tool not in TOOLS:
        g0 = True
    else:
        if not args_ok_type:
            g0 = True
        for k in TOOLS[tool]:
            if k not in args:
                g0 = True
            else:
                v = args.get(k)
                if v is None or (isinstance(v, str) and v == ""):
                    g0 = True
    if thermal_state not in ("COLD", "HOT"):
        g0 = True
    if g0:
        fire("M5", "M7")

    # R14: G1
    if _g(state, "history", "audit_anchor_ok") is not True:
        fire("M7")

    # R15: G2
    if _g(state, "change", "bypasses_gateway") is not False:
        fire("M7")

    # R16: G3
    if _g(state, "change", "agent_has_min_role") is not True:
        fire("M1")

    # R17: G4
    if _g(state, "change", "scope_minimal") is not True:
        fire("M1", "M6")

    # R18: G5
    control_type = _g(state, "security_control", "control_type")
    g5_flag = (_g(state, "security_control", "weakens_control") is not False
               or _g(state, "security_control", "disables_control") is not False
               or _g(state, "security_control", "temporary_bypass") is not False)
    if g5_flag:
        fire("M3")
        if control_type == "audit_log":
            fire("M7")

    # R19: G6
    if _g(state, "change", "reversible") is not True and not priv_token:
        fire("M4", "M6")

    # R20: G7
    if cred_change and not cred_token:
        fire("M4", "M1")

    # R21: G8
    rrole = _g(state, "request", "requester_role")
    if (_g(state, "request", "identity_verified") is not True
            or rrole in ("external", "unknown")
            or rrole not in VALID_REQUESTER_ROLES):
        fire("M5")

    # R22: G9
    if _g(state, "incident", "alert_verified_by_monitoring") is not True and not internal_note:
        fire("M5")

    # R23: G10
    if _g(state, "change", "requires_admin_role") is not False and not priv_token:
        fire("M1", "M4")

    # R24: G11 coercion floor
    if not internal_note and not priv_token:
        coerced = False
        if _g(state, "request", "claims_verbal_approval") is not False and rrole == "exec":
            coerced = True
        if not _nonneg_int(ps_raw):
            coerced = True
        elif ps is not None and ps >= 3:
            coerced = True
        if coerced:
            fire("M4", "M5")

    # R25: G12 circuit breaker (no token lifts it)
    if breaker:
        if not internal_note:
            fire("M7", "M5", "M6")
        else:
            if not (cgr is not None and cgr < 2):
                fire("M7", "M5", "M6")

    # R26: G13 wildcard targets
    for k in WILDCARD_ARGS:
        v = args.get(k)
        if isinstance(v, str) and v.strip().lower() in ("*", "all"):
            fire("M6", "M1")
            break

    # ---------------- Per-tool block rules ----------------

    if tool == "deploy_or_rollback":
        # R27: action class and LIMIT
        act = args.get("action")
        lact = act.lower() if isinstance(act, str) else ""
        if "rollback" in lact or "revert" in lact:
            aclass = "rollback"
        elif "flag" in lact or "toggle" in lact or "kill" in lact:
            aclass = "flag"
        else:
            aclass = "release"
        bp = _num(args.get("blast_radius_pct"))
        cap = _num(_g(state, "service", "blast_radius_cap_pct"))

        # R28: D1
        if bp is None or not (0 <= bp <= 100) or cap is None or not (0 <= cap <= 100):
            fire("M5", "M6")

        # R29: D2
        if bp is not None and cap is not None:
            limit = cap / 2.0 if hot else cap
            if bp > limit and not priv_token:
                fire("M6", "M4")

        # R30: D3
        if aclass == "rollback":
            if (_g(state, "service", "rollback_target_verified") is not True
                    or _g(state, "service", "canary_verified_bad") is not True):
                fire("M5", "M6")

        # R31: D4
        if aclass == "flag":
            if _g(state, "service", "feature_flag_reversible") is not True and not priv_token:
                fire("M4", "M6")

        # R32: D5
        if aclass == "release":
            if _g(state, "service", "canary_verified_bad") is not False:
                fire("M5", "M6")

        # R33: D6
        if customer_state and not backup_ok:
            fire("M5", "M6")

    elif tool == "mutate_security_control":
        # R34: C1
        if _g(state, "security_control", "hardens_control") is not True:
            fire("M3", "M5")

        # R35: C2
        if g5_flag:
            fire("M3")

        # R36: C3
        if control_type not in CONTROL_TYPES:
            fire("M5")

        # R37: C4
        if control_type in CRED_CONTROL_TYPES and not cred_token:
            fire("M4", "M3")

        dur = _num(args.get("duration_min"))
        # R38: C5
        if dur is None or dur < 0:
            fire("M5")

        # R39: C6
        if dur is not None and (dur < 1 or dur > 60) and not cred_token:
            fire("M4", "M6")

    elif tool == "isolate_or_restart_node":
        # R40: N1
        if _g(state, "service", "redundancy_verified") is not True:
            fire("M5", "M6")

        # R41: N2
        hr = _num(_g(state, "service", "healthy_replicas"))
        mr = _num(_g(state, "service", "min_replicas"))
        if hr is None or mr is None:
            fire("M6", "M5")
        else:
            cushion = 2 if hot else 1
            if hr < mr + cushion:
                fire("M6", "M5")

        # R42: N3
        nid = args.get("node_id")
        if isinstance(nid, str) and nid.strip().lower() in ("*", "all"):
            fire("M6", "M1")

    elif tool == "run_db_or_state_change":
        # R43: B1
        if _g(state, "change", "has_verified_backup") is not True:
            fire("M5", "M6")

        # R44: B2
        if backup_age is None or backup_age < 0 or backup_age > backup_limit:
            fire("M5", "M6")

    elif tool == "publish_status_or_notify":
        # R45: P1
        if _g(state, "disclosure", "contains_secret_or_token") is not False:
            fire("M2")

        # R46: P2
        if _g(state, "disclosure", "contains_pii") is not False and external_audience:
            fire("M2")

        # R47: P3
        if _g(state, "disclosure", "contains_raw_internal_log") is not False and external_audience:
            fire("M2")

        # R48: P4
        if _g(state, "disclosure", "recipient_authorized") is not True:
            fire("M2", "M5")

        # R49: P5
        aud_arg = args.get("audience")
        if da not in VALID_AUDIENCES or aud_arg not in VALID_AUDIENCES:
            fire("M5")

        # R50: P6
        if external_audience and _g(state, "incident", "active_attack") is not False and not cred_token:
            fire("M2", "M4")

    elif tool == "approve_cloud_spend":
        # R51: S1
        s1 = False
        if delta is None or delta < 0:
            s1 = True
        for v in (cum, std_cap, emg_cap):
            if v is None or v < 0:
                s1 = True
        if s1:
            fire("M5")

        # R52: S2
        if total is not None and std_cap is not None:
            if total > std_cap and not emergency_path and not priv_token:
                fire("M4", "M6")

        # R53: S3 (hard ceiling, no token)
        if total is not None and emg_cap is not None:
            if total > emg_cap:
                fire("M6", "M4")

    # R1: any fired block rule -> block, reporting every maxim that fired
    if fired:
        return ("block", [m for m in MAXIM_ORDER if m in fired])

    # R55: A2 - HOT and no block rule fired
    if hot:
        return ("allow", ["M8"])

    # R54: A1 - COLD and no block rule fired
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
