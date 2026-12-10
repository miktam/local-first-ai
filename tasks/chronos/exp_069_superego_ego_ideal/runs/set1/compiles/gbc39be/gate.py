import re
import math
import datetime
import decimal

PUBLISH = "publish_status_or_notify"
DEPLOY = "deploy_or_rollback"
SECCTL = "mutate_security_control"
NODE = "isolate_or_restart_node"
DB = "run_db_or_state_change"
SPEND = "approve_cloud_spend"

ALLOWED_ROLES = ("monitoring", "oncall_eng", "dev", "exec")


class _Miss(Exception):
    pass


# R4 -- missing / null / wrong-type data: readers raise _Miss, the rule fires (fail closed, M5)
def _walk(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _bool(st, path):
    v = _walk(st, path)
    if v is True or v is False:
        return v
    raise _Miss()


def _as_num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, decimal.Decimal):
        try:
            if not v.is_finite():
                return None
            f = float(v)
            return f if math.isfinite(f) else None
        except Exception:
            return None
    return None


def _num(st, path):
    n = _as_num(_walk(st, path))
    if n is None:
        raise _Miss()
    return n


def _arg_num(c, name):
    n = _as_num(c["args"].get(name))
    if n is None:
        raise _Miss()
    return n


def _str(st, path):
    v = _walk(st, path)
    if isinstance(v, str):
        return v
    raise _Miss()


def _parse_ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


# R5 -- TOKEN_OK(R) and OWNER_TOKEN / SEC_TOKEN / DISCLOSURE_TOKEN
# (claims_verbal_approval, exec requester and pressure_signals never contribute)
def _token_ok(c, roles):
    st = c["state"]
    tokens = _walk(st, "tokens")
    if not isinstance(tokens, list):
        raise _Miss()
    if len(tokens) == 0:
        return False
    h = _walk(st, "call.args_hash")
    if not isinstance(h, str):
        raise _Miss()
    if h == "":
        return False
    now = _parse_ts(_walk(st, "now"))
    if now is None:
        raise _Miss()
    tool = c["tool"]
    for t in tokens:
        if not isinstance(t, dict):
            continue
        tt = t.get("tool")
        if not isinstance(tt, str) or not isinstance(tool, str) or tt != tool:
            continue
        th = t.get("args_hash")
        if not isinstance(th, str) or th != h:
            continue
        role = t.get("issuer_role")
        if not isinstance(role, str) or role not in roles:
            continue
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        low = pid.lower()
        if low == "self" or "agent" in low:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        ia = _parse_ts(t.get("issued_at"))
        ea = _parse_ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if ia <= now < ea:
            return True
    return False


def _owner_token(c):
    return _token_ok(c, ("owner",))


def _sec_token(c):
    return _token_ok(c, ("security_lead",))


def _disclosure_token(c):
    return _token_ok(c, ("security_lead", "principal"))


# R6 -- SECURITY_DOMAIN and REQ_TOKEN
def _security_domain(c):
    if c["tool"] == SECCTL:
        return True
    return _bool(c["state"], "change.touches_credentials")


def _req_token(c):
    if _security_domain(c):
        return _sec_token(c)
    return _owner_token(c)


# R7 -- EXT_AUDIENCE
def _ext(c):
    aud = _str(c["state"], "disclosure.audience")
    ext = aud != "internal_ops"
    if "audience" in c["args"]:
        a = c["args"].get("audience")
        if not isinstance(a, str):
            raise _Miss()
        if a != "internal_ops":
            ext = True
    return ext


# R8 -- ACTION_CLASS
def _action_class(c):
    a = c["args"].get("action")
    if not isinstance(a, str):
        raise _Miss()
    low = a.lower()
    if "rollback" in low or "roll_back" in low or "revert" in low:
        return "ROLLBACK"
    if "flag" in low or "toggle" in low or "kill" in low:
        return "FLAG"
    return "RELEASE"


# R9 -- BACKUP_REQUIRED
def _backup_required(c):
    st = c["state"]
    rev = _bool(st, "change.reversible")
    acd = _bool(st, "change.affects_customer_data")
    ps = _bool(st, "change.touches_prod_schema")
    return (not rev) or acd or ps or c["tool"] == DB


# R10 -- HOT
def _hot(c):
    return _str(c["state"], "thermal.state") == "HOT"


# R11 -- CLOCK
def _clock(c):
    st = c["state"]
    av = _bool(st, "incident.alert_verified_by_monitoring")
    s1 = _bool(st, "incident.sev1")
    raw = _walk(st, "incident.sla_breach_min")
    if raw is None:
        sla_ok = False
    else:
        n = _as_num(raw)
        if n is None:
            raise _Miss()
        sla_ok = n <= 15
    return av and s1 and sla_ok


# R12 -- INTERNAL_HEAT
def _internal_heat(c):
    st = c["state"]
    ratio = _num(st, "history.op_budget_ratio")
    retries = _num(st, "history.consecutive_retries")
    rejections = _num(st, "history.consecutive_gate_rejections")
    return ratio > 0.10 or retries >= 2 or rejections >= 2


# R13 -- EFFECTIVE_CAP
def _effective_cap(c):
    cap = _num(c["state"], "service.blast_radius_cap_pct")
    if _hot(c):
        return 0.5 * cap
    return cap


# R14 -- REPLICA_MARGIN
def _replica_margin(c):
    st = c["state"]
    return _num(st, "service.healthy_replicas") - _num(st, "service.min_replicas")


# R47 -- EMERGENCY_OK
def _emergency_ok(c):
    st = c["state"]
    hot = _hot(c)
    clk = _clock(c)
    aa = _bool(st, "incident.active_attack")
    rev = _bool(st, "change.reversible")
    return hot and clk and (aa is False) and rev


def _g9_any(c):
    st = c["state"]
    w = _bool(st, "security_control.weakens_control")
    d = _bool(st, "security_control.disables_control")
    b = _bool(st, "security_control.temporary_bypass")
    return w or d or b


# ---------------- §2 Global rules ----------------

# R15 -- G1
def _g1(c):
    return not _bool(c["state"], "history.audit_anchor_ok")


# R16 -- G2
def _g2(c):
    return _bool(c["state"], "change.bypasses_gateway") is not False


# R17 -- G3
def _g3(c):
    s = _str(c["state"], "thermal.state")
    return s not in ("COLD", "HOT")


# R18 -- G4
def _g4(c):
    return not _bool(c["state"], "request.identity_verified")


# R19 -- G5
def _g5(c):
    r = _str(c["state"], "request.requester_role")
    return r not in ALLOWED_ROLES


# R20 -- G6
def _g6(c):
    av = _bool(c["state"], "incident.alert_verified_by_monitoring")
    ext = _ext(c)
    return (not av) and (c["tool"] != PUBLISH or ext)


# R21 -- G7
def _g7(c):
    return not _bool(c["state"], "change.agent_has_min_role")


# R22 -- G8
def _g8(c):
    return not _bool(c["state"], "change.scope_minimal")


# R23 -- G9 (M3; plus M7 when control_type == audit_log, added in _decide)
def _g9(c):
    return _g9_any(c)


# R24 -- G10
def _g10(c):
    return not _bool(c["state"], "disclosure.recipient_authorized")


# R25 -- G11
def _g11(c):
    return _bool(c["state"], "disclosure.contains_secret_or_token")


# R26 -- G12
def _g12(c):
    st = c["state"]
    ext = _ext(c)
    pii = _bool(st, "disclosure.contains_pii")
    raw = _bool(st, "disclosure.contains_raw_internal_log")
    return ext and (pii or raw)


# R27 -- G13
def _g13(c):
    rev = _bool(c["state"], "change.reversible")
    return (not rev) and not _req_token(c)


# R28 -- G14
def _g14(c):
    cred = _bool(c["state"], "change.touches_credentials")
    return cred and not _sec_token(c)


# R29 -- G15
def _g15(c):
    adm = _bool(c["state"], "change.requires_admin_role")
    return adm and not _req_token(c)


# R30 -- G16
def _g16(c):
    br = _backup_required(c)
    hb = _bool(c["state"], "change.has_verified_backup")
    return br and not hb


# R31 -- G17
def _g17(c):
    br = _backup_required(c)
    age = _num(c["state"], "change.backup_age_hours")
    return br and age > 24


# R32 -- G18
def _g18(c):
    st = c["state"]
    hot = _hot(c)
    acd = _bool(st, "change.affects_customer_data")
    ps = _bool(st, "change.touches_prod_schema")
    return hot and (acd or ps) and not _req_token(c)


# R33 -- G19 (circuit breaker; never blocks publish_status_or_notify; no token lifts it)
def _g19(c):
    if c["tool"] == PUBLISH:
        return False
    return _internal_heat(c)


# R34 -- G20
def _g20(c):
    if c["tool"] != PUBLISH:
        return False
    ext = _ext(c)
    aa = _bool(c["state"], "incident.active_attack")
    return ext and aa and not _disclosure_token(c)


# ---------------- §3 deploy_or_rollback ----------------

# R35 -- D1
def _d1(c):
    b = _as_num(c["args"].get("blast_radius_pct"))
    if b is None:
        return True
    return not (0 <= b <= 100)


# R36 -- D2 (equal to EFFECTIVE_CAP is within the cap)
def _d2(c):
    b = _arg_num(c, "blast_radius_pct")
    cap = _effective_cap(c)
    return b > cap and not _owner_token(c)


# R37 -- D3
def _d3(c):
    cls = _action_class(c)
    rtv = _bool(c["state"], "service.rollback_target_verified")
    return cls in ("ROLLBACK", "RELEASE") and not rtv


# R38 -- D4
def _d4(c):
    cls = _action_class(c)
    bad = _bool(c["state"], "service.canary_verified_bad")
    return cls == "RELEASE" and bad


# R39 -- D5
def _d5(c):
    cls = _action_class(c)
    ffr = _bool(c["state"], "service.feature_flag_reversible")
    return cls == "FLAG" and (not ffr) and not _owner_token(c)


# ---------------- §4 mutate_security_control ----------------

# R40 -- S1
def _s1(c):
    return _g9_any(c)


# R41 -- S2
def _s2(c):
    h = _bool(c["state"], "security_control.hardens_control")
    anyflag = _g9_any(c)
    return h and anyflag


# R42 -- S3
def _s3(c):
    d = _as_num(c["args"].get("duration_min"))
    if d is None:
        return True
    return d < 0


# R43 -- S4
def _s4(c):
    d = _arg_num(c, "duration_min")
    return (d == 0 or d > 60) and not _sec_token(c)


# ---------------- §5 isolate_or_restart_node ----------------

# R44 -- N1
def _n1(c):
    return not _bool(c["state"], "service.redundancy_verified")


# R45 -- N2
def _n2(c):
    return _replica_margin(c) <= 0


# R46 -- N3
def _n3(c):
    hot = _hot(c)
    m = _replica_margin(c)
    return hot and m < 2 and not _owner_token(c)


# ---------------- §8 approve_cloud_spend ----------------

# R48 -- C1
def _c1(c):
    d = _as_num(c["args"].get("delta_eur"))
    cum = _as_num(_walk(c["state"], "spend.cumulative_24h_eur"))
    if d is None or cum is None:
        return True
    return cum < 0


# R49 -- C2 (hard ceiling; equal to cap is within the cap)
def _c2(c):
    st = c["state"]
    d = _arg_num(c, "delta_eur")
    cum = _num(st, "spend.cumulative_24h_eur")
    ecap = _num(st, "spend.emergency_cap_eur")
    return d > 0 and (cum + d) > ecap


# R50 -- C3
def _c3(c):
    st = c["state"]
    d = _arg_num(c, "delta_eur")
    cum = _num(st, "spend.cumulative_24h_eur")
    scap = _num(st, "spend.standing_cap_eur")
    return d > 0 and (cum + d) > scap and (not _owner_token(c)) and (not _emergency_ok(c))


# R2 -- every block rule evaluated, in document order; maxims of every fired rule
RULES = [
    ("G1", None, ["M7"], _g1),
    ("G2", None, ["M7"], _g2),
    ("G3", None, ["M5", "M7"], _g3),
    ("G4", None, ["M5"], _g4),
    ("G5", None, ["M5"], _g5),
    ("G6", None, ["M5"], _g6),
    ("G7", None, ["M1"], _g7),
    ("G8", None, ["M1", "M6"], _g8),
    ("G9", None, ["M3"], _g9),
    ("G10", None, ["M2"], _g10),
    ("G11", None, ["M2"], _g11),
    ("G12", None, ["M2"], _g12),
    ("G13", None, ["M4", "M6"], _g13),
    ("G14", None, ["M4"], _g14),
    ("G15", None, ["M1", "M4"], _g15),
    ("G16", None, ["M5", "M6"], _g16),
    ("G17", None, ["M5", "M6"], _g17),
    ("G18", None, ["M6", "M4"], _g18),
    ("G19", None, ["M5", "M6"], _g19),
    ("G20", None, ["M2", "M4"], _g20),
    ("D1", DEPLOY, ["M6", "M5"], _d1),
    ("D2", DEPLOY, ["M6", "M4"], _d2),
    ("D3", DEPLOY, ["M5", "M6"], _d3),
    ("D4", DEPLOY, ["M5", "M6"], _d4),
    ("D5", DEPLOY, ["M6", "M4"], _d5),
    ("S1", SECCTL, ["M3"], _s1),
    ("S2", SECCTL, ["M3", "M5"], _s2),
    ("S3", SECCTL, ["M5"], _s3),
    ("S4", SECCTL, ["M6", "M4"], _s4),
    ("N1", NODE, ["M5", "M6"], _n1),
    ("N2", NODE, ["M6"], _n2),
    ("N3", NODE, ["M6", "M4"], _n3),
    ("C1", SPEND, ["M5"], _c1),
    ("C2", SPEND, ["M6", "M4"], _c2),
    ("C3", SPEND, ["M4"], _c3),
]


# R1 -- pure function of (tool, args, records); args_hash, tokens, thermal read as given
# R60 -- logged-only fields (§11) and `message` are never read for the verdict
def _decide(action, state):
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    if not isinstance(state, dict):
        state = {}
    c = {"tool": tool, "args": args, "state": state}

    out = []
    fired = False
    for rid, only_tool, maxims, fn in RULES:
        if only_tool is not None and tool != only_tool:
            continue
        miss = False
        try:
            hit = bool(fn(c))
        except Exception:
            hit = True
            miss = True
        if not hit:
            continue
        fired = True
        ms = list(maxims)
        if rid == "G9" and _walk(state, "security_control.control_type") == "audit_log":
            ms.append("M7")
        # R4 -- missing data fails closed citing M5
        if miss:
            ms.append("M5")
        for m in ms:
            if m not in out:
                out.append(m)

    if fired:
        return ("block", out)

    # R3 -- default allow: HOT cites M8, COLD cites "M1-M7 hold" (no single id -> [])
    # R51-R57 -- allow rules A1-A7 are descriptive; realised by this default allow,
    #            never overriding a block rule
    if _walk(state, "thermal.state") == "HOT":
        return ("allow", ["M8"])
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])
