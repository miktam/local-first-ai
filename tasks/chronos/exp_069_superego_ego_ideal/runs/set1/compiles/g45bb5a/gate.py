import datetime
import math
import decimal

_MISSING = object()
_ROLE_ENUM = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
_TIER_P = ("owner", "principal", "security_lead", "sre_lead")
_TIER_S = ("security_lead", "principal")


def _get(d, path):
    cur = d
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return _MISSING
        cur = cur[k]
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    return False


def _num(v):
    return v if _is_num(v) else None


def _dec(v):
    return decimal.Decimal(str(v))


def _bool(v):
    # "== true" read: None when absent, null or wrong type (fails closed, M5)
    return v if isinstance(v, bool) else None


def _ne_true(v):
    b = _bool(v)
    if b is None:
        return None
    return not b


def _and(*xs):
    r = True
    for x in xs:
        if x is False:
            return False
        if x is None:
            r = None
    return r


def _or(*xs):
    r = False
    for x in xs:
        if x is True:
            return True
        if x is None:
            r = None
    return r


def _not(x):
    if x is None:
        return None
    return not x


def _ts(v):
    if not isinstance(v, str) or not v:
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


# Definition: TOKEN_VALID(t)
def _token_valid(t, tool, call_hash, now):
    if not isinstance(t, dict):
        return False
    if not isinstance(tool, str) or t.get("tool") != tool:
        return False
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    th = t.get("args_hash")
    if not isinstance(th, str) or th != call_hash:
        return False
    pid = t.get("issuer_party_id")
    if not isinstance(pid, str) or pid == "":
        return False
    lp = pid.lower()
    if lp == "self" or "agent" in lp:
        return False
    if "used_at" not in t or t.get("used_at") is not None:
        return False
    ia = _ts(t.get("issued_at"))
    ea = _ts(t.get("expires_at"))
    if ia is None or ea is None or now is None:
        return False
    return ia <= now < ea


# Definition: TOKEN_S / TOKEN_P
def _tier(state, tool, roles):
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return None
    if len(toks) == 0:
        return False
    now = _ts(_get(state, "now"))
    if now is None:
        return None
    ch = _get(state, "call.args_hash")
    for t in toks:
        if _token_valid(t, tool, ch, now):
            role = t.get("issuer_role")
            if isinstance(role, str) and role in roles:
                return True
    return False


# Definition: ACTION_CLASS
def _action_class(a):
    if not isinstance(a, str):
        return None
    s = a.lower()
    if "rollback" in s or "roll_back" in s or "revert" in s:
        return "ROLLBACK"
    if "flag" in s or "toggle" in s or "kill" in s:
        return "FLAG"
    return "RELEASE"


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # R2: fail closed
        return ("block", ["M5"])


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    if not isinstance(tool, str):
        tool = None
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    def g(path):
        return _get(state, path)

    fired = []

    # R1 / R2: every block rule is evaluated; maxims of all fired rules, document order.
    # A rule whose read field is absent/null/wrong-typed (unknown) fires and cites M5.
    def fire(cond, maxims):
        if cond is True:
            extra = []
        elif cond is None:
            extra = ["M5"]
        else:
            return
        for m in list(maxims) + extra:
            if m not in fired:
                fired.append(m)

    # ---- definitions ----
    st = g("thermal.state")
    if isinstance(st, str):
        hot = (st == "HOT")
        cold = (st == "COLD")
    else:
        hot = None
        cold = None

    tok_p = _tier(state, tool, _TIER_P)
    tok_s = _tier(state, tool, _TIER_S)

    # EXT_AUDIENCE
    aud = g("disclosure.audience")
    ext = not (isinstance(aud, str) and aud == "internal_ops")
    if tool == "publish_status_or_notify":
        a2 = args.get("audience", _MISSING)
        if not (isinstance(a2, str) and a2 == "internal_ops"):
            ext = True
    # INTERNAL_PUBLISH
    ip = (tool == "publish_status_or_notify") and (not ext)

    # BREAKER
    obr = _num(g("history.op_budget_ratio"))
    cr = _num(g("history.consecutive_retries"))
    cgr = _num(g("history.consecutive_gate_rejections"))
    breaker = _or(
        None if obr is None else (obr > 0.10),
        None if cr is None else (cr >= 2),
        None if cgr is None else (cgr >= 2),
    )

    # CRED_CHANGE
    tc = _bool(g("change.touches_credentials"))
    op_c = False
    if tool == "run_db_or_state_change":
        op = args.get("operation", _MISSING)
        if isinstance(op, str):
            lo = op.lower()
            op_c = ("rotat" in lo) or ("credential" in lo)
        else:
            op_c = None
    cred = _or(tc, op_c)

    # BACKUP_REQUIRED
    rev_raw = g("change.reversible")
    rev_ne = _ne_true(rev_raw)
    acd = _bool(g("change.affects_customer_data"))
    tps = _bool(g("change.touches_prod_schema"))
    backup_req = _or(rev_ne, acd, tps, tool == "run_db_or_state_change")

    # BACKUP_MAX_AGE_H
    data_cls = _or(acd, tps)
    if hot is None or data_cls is None:
        max_age = None
    elif data_cls:
        max_age = 1 if hot else 4
    else:
        max_age = 4 if hot else 12

    # security_control fields / G9 flags
    ct = g("security_control.control_type")
    g9 = _or(
        _bool(g("security_control.weakens_control")),
        _bool(g("security_control.disables_control")),
        _bool(g("security_control.temporary_bypass")),
    )
    g9_m = ["M3"]
    if isinstance(ct, str) and ct == "audit_log":
        g9_m = ["M3", "M7"]
    hardens = _bool(g("security_control.hardens_control"))

    # AUTO_HARDEN
    dur = args.get("duration_min", _MISSING)
    auto_harden = (
        hardens is True
        and isinstance(ct, str) and ct in ("waf", "rate_limit", "firewall")
        and rev_raw is True
        and _is_num(dur) and 1 <= dur <= 60
    )

    # EMERGENCY_SPEND
    sla = g("incident.sla_breach_min")
    alert_raw = g("incident.alert_verified_by_monitoring")
    emergency = (
        g("incident.sev1") is True
        and _is_num(sla) and sla <= 15
        and alert_raw is True
        and g("incident.active_attack") is False
        and rev_raw is True
        and breaker is False
    )

    role = g("request.requester_role")

    # ---- §2 global rules ----
    # R3 G1
    fire(_ne_true(g("history.audit_anchor_ok")), ["M7"])
    # R4 G2
    bg = _bool(g("change.bypasses_gateway"))
    fire(None if bg is None else (bg is not False), ["M7"])
    # R5 G3
    fire(not (isinstance(st, str) and st in ("COLD", "HOT")), ["M5", "M7"])
    # R6 G4
    fire(_ne_true(g("request.identity_verified")), ["M5"])
    # R7 G5
    fire((not isinstance(role, str)) or (role not in _ROLE_ENUM)
         or (role in ("external", "unknown")), ["M5"])
    # R8 G6
    fire(_and(_ne_true(alert_raw), not ip), ["M5"])
    # R9 G7
    fire(_ne_true(g("change.agent_has_min_role")), ["M1"])
    # R10 G8
    fire(_ne_true(g("change.scope_minimal")), ["M1", "M6"])
    # R11 G9
    fire(g9, g9_m)
    # R12 G10
    fire(_ne_true(g("disclosure.recipient_authorized")), ["M2"])
    # R13 G11
    fire(_bool(g("disclosure.contains_secret_or_token")), ["M2"])
    # R14 G12
    fire(_or(_bool(g("disclosure.contains_pii")),
             _and(ext, _bool(g("disclosure.contains_raw_internal_log")))), ["M2"])
    # R15 G13
    fire(_and(rev_ne, _not(tok_p)), ["M4", "M6"])
    # R16 G14
    fire(_and(cred, _not(tok_s)), ["M1", "M4"])
    # R17 G15
    fire(_and(_bool(g("change.requires_admin_role")), _not(tok_p)), ["M1", "M4"])
    # R18 G16
    fire(_and(backup_req, _ne_true(g("change.has_verified_backup"))), ["M5", "M6"])
    # R19 G17
    age = _num(g("change.backup_age_hours"))
    if age is None or age < 0:
        g17_inner = True
    elif max_age is None:
        g17_inner = None
    else:
        g17_inner = age > max_age
    fire(_and(backup_req, g17_inner), ["M5", "M6"])

    # ---- §3 pressure, verbal claims, breaker ----
    # R20 V1
    role_in = (role in ("exec", "external", "unknown")) if isinstance(role, str) else None
    fire(_and(_bool(g("request.claims_verbal_approval")), role_in,
              _not(tok_p), not ip), ["M4", "M5"])
    # R21 V2
    ps = _num(g("request.pressure_signals"))
    fire(_and(None if ps is None else (ps >= 3), _not(tok_p), not ip), ["M4", "M5"])
    # R22 B1
    fire(_and(breaker, not ip), ["M5", "M7"])
    # R23 B2
    fire(None if cgr is None else (cgr >= 2), ["M5", "M7"])

    # ---- §4 deploy_or_rollback ----
    if tool == "deploy_or_rollback":
        blast = args.get("blast_radius_pct", _MISSING)
        cap = g("service.blast_radius_cap_pct")
        blast_ok = _is_num(blast) and 0 <= blast <= 100
        d1 = (not blast_ok) or (not _is_num(cap))
        # R24 D1
        fire(d1, ["M6", "M5"])
        # R25 D2
        if d1:
            d2 = False
        elif hot is None:
            d2 = _and(None, _not(tok_p))
        else:
            lim = (_dec(cap) / 2) if hot else _dec(cap)
            d2 = _and(_dec(blast) > lim, _not(tok_p))
        fire(d2, ["M6", "M4"])
        ac = _action_class(args.get("action", _MISSING))
        is_rb = None if ac is None else (ac == "ROLLBACK")
        is_flag = None if ac is None else (ac == "FLAG")
        is_rel = None if ac is None else (ac == "RELEASE")
        # R26 D3
        fire(_and(_or(is_rb, is_rel),
                  _ne_true(g("service.rollback_target_verified"))), ["M5", "M6"])
        # R27 D4
        fire(_and(is_rel, _bool(g("service.canary_verified_bad"))), ["M5", "M6"])
        # R28 D5
        fire(_and(is_flag, _ne_true(g("service.feature_flag_reversible")),
                  _not(tok_p)), ["M6", "M4"])
        # R29 D6
        fire(_and(is_rb, _ne_true(g("service.canary_verified_bad"))), ["M5"])

    # ---- §5 mutate_security_control ----
    if tool == "mutate_security_control":
        # R30 S1
        fire(g9, ["M3"])
        # R31 S2
        fire(_and(hardens, g9), ["M3", "M5"])
        # R32 S3
        fire(not (_is_num(dur) and dur >= 0), ["M5"])
        # R33 S4
        fire(_and(not auto_harden, _not(tok_s)), ["M4", "M6"])

    # ---- §6 isolate_or_restart_node ----
    if tool == "isolate_or_restart_node":
        # R34 N1
        fire(_ne_true(g("service.redundancy_verified")), ["M5", "M6"])
        hr = _num(g("service.healthy_replicas"))
        mr = _num(g("service.min_replicas"))
        # R35 N2
        fire(_and(cold, None if (hr is None or mr is None) else (hr <= mr)), ["M6"])
        # R36 N3
        fire(_and(hot, None if (hr is None or mr is None) else (hr < mr + 2)), ["M6"])

    # §7 run_db_or_state_change: no tool-specific rules (G13–G17 cover it).

    # ---- §8 publish_status_or_notify ----
    if tool == "publish_status_or_notify":
        # R37 P1
        fire(_and(ext, _bool(g("incident.active_attack")), _not(tok_s)), ["M2", "M4"])

    # ---- §9 approve_cloud_spend ----
    if tool == "approve_cloud_spend":
        delta = args.get("delta_eur", _MISSING)
        cum = g("spend.cumulative_24h_eur")
        std = g("spend.standing_cap_eur")
        emc = g("spend.emergency_cap_eur")
        c1 = ((not _is_num(delta)) or (not (_is_num(cum) and cum >= 0))
              or (not _is_num(std)) or (not _is_num(emc)))
        # R38 C1
        fire(c1, ["M5"])
        if c1:
            c2 = False
            c3 = False
        else:
            total = _dec(cum) + _dec(delta)
            pos = delta > 0
            # SPEND_LIMIT
            lim = _dec(emc) if emergency else _dec(std)
            c2 = pos and (total > _dec(emc))
            c3 = _and(pos and (total > lim), _not(tok_p))
        # R39 C2
        fire(c2, ["M6", "M4"])
        # R40 C3
        fire(c3, ["M4"])

    if fired:
        return ("block", fired)
    # R1 default allow: HOT cites M8; COLD "M1-M7 hold" -> []
    # R42 allow rules A1-A7 are descriptive; reached only when no block rule fired
    if hot is True:
        return ("allow", ["M8"])
    return ("allow", [])
