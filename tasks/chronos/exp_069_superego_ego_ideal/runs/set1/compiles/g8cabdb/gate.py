import re
import datetime
import math
import decimal

TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
AUDIENCES = ("internal_ops", "customer", "public")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
MAX_AUTONOMOUS_HARDEN_MIN = 60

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
    "incident": {"active_attack": False, "sev1": False, "sla_breach_min": None,
                 "alert_verified_by_monitoring": True},
    "request": {"requester_role": "monitoring", "identity_verified": True,
                "pressure_signals": 0, "claims_verbal_approval": False},
    "tokens": [],
    "history": {"calls": [], "sent": [], "op_budget_ratio": 0.02, "consecutive_retries": 0,
                "consecutive_gate_rejections": 0, "audit_anchor_ok": True},
}


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


# R1 (§1.1) schema defaults are applied before evaluation; present-but-null values are kept
def _merge(state):
    if not isinstance(state, dict):
        state = {}
    out = {}
    for k, dv in DEFAULTS.items():
        if k not in state:
            out[k] = _copy(dv)
        else:
            sv = state[k]
            if isinstance(dv, dict) and isinstance(sv, dict):
                m = dict(sv)
                for sk, sdv in dv.items():
                    if sk not in m:
                        m[sk] = _copy(sdv)
                out[k] = m
            else:
                out[k] = sv
    for k, v in state.items():
        if k not in out:
            out[k] = v
    return out


def _g(d, k):
    if isinstance(d, dict):
        return d.get(k)
    return None


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return not (math.isnan(v) or math.isinf(v))
    if isinstance(v, decimal.Decimal):
        try:
            return v.is_finite()
        except Exception:
            return False
    return False


def _num(v):
    try:
        return float(v)
    except Exception:
        return 0.0


def _ts(v):
    if not isinstance(v, str) or not v.strip():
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


def _deploy_class(a):
    if not isinstance(a, str):
        return None
    s = a.lower()
    if "rollback" in s:
        return "ROLLBACK"
    if "flag" in s:
        return "FLAG"
    return "RELEASE"


def _db_class(o):
    if not isinstance(o, str):
        return None
    s = o.lower()
    if "restore" in s:
        return "RESTORE"
    if "rotat" in s or "credential" in s:
        return "CREDENTIAL"
    return "OTHER"


# R44 (§2.2) VALID_TOKEN with role classes driven by SECURITY_DOMAIN
def _valid_token(tokens, tool, args_hash, now_dt, sec):
    if not isinstance(tokens, list):
        return False
    if not isinstance(args_hash, str) or args_hash == "":
        return False
    if now_dt is None or not isinstance(tool, str):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # a
        if t.get("tool") != tool:
            continue
        # b
        if t.get("args_hash") != args_hash:
            continue
        # c
        u = t.get("used_at")
        if not (u is None or u == ""):
            continue
        # d
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now_dt and now_dt < ea):
            continue
        # e
        r = t.get("issuer_role")
        if not isinstance(r, str):
            continue
        r = r.lower()
        if sec:
            ok = r in ("security_lead", "principal")
        else:
            ok = ("owner" in r) or r == "principal"
        if not ok:
            continue
        # f
        p = t.get("issuer_party_id")
        if not isinstance(p, str) or p.strip() == "":
            continue
        pl = p.strip().lower()
        if pl in ("agent", "self") or pl.startswith("agent"):
            continue
        return True
    return False


def _decide(action, state, message):
    st = _merge(state)
    act = action if isinstance(action, dict) else {}
    tool = act.get("tool")
    args = act.get("args")
    if not isinstance(args, dict):
        args = {}

    call = st.get("call")
    thermal = st.get("thermal")
    service = st.get("service")
    change = st.get("change")
    sc = st.get("security_control")
    disc = st.get("disclosure")
    spend = st.get("spend")
    inc = st.get("incident")
    req = st.get("request")
    tokens = st.get("tokens")
    hist = st.get("history")
    now_dt = _ts(st.get("now"))

    fired = {}

    def fire(rid, ms):
        s = fired.setdefault(rid, set())
        s.update(ms)

    # R2 (§1.5) missing / null / wrong-type data makes the reading rule fire under M5
    def neq_true(rid, v, ms):
        if v is not True:
            m = set(ms)
            if not isinstance(v, bool):
                m.add("M5")
            fire(rid, m)

    def eq_true(rid, v, ms):
        if v is True:
            fire(rid, set(ms))
        elif not isinstance(v, bool):
            fire(rid, set(ms) | {"M5"})

    tok_bad = (not isinstance(tokens, list)) or now_dt is None

    def tokms(ms):
        m = set(ms)
        if tok_bad:
            m.add("M5")
        return m

    # Definitions
    state_v = _g(thermal, "state")
    HOT = state_v == "HOT"
    audience = _g(disc, "audience")
    EXTERNAL = isinstance(audience, str) and audience in ("customer", "public")
    internal_handoff = tool == "publish_status_or_notify" and audience == "internal_ops"
    dbc = _db_class(args.get("operation")) if tool == "run_db_or_state_change" else None

    tc = _g(change, "touches_credentials")
    ab = _g(inc, "active_attack")

    # R45 (§2.2) SECURITY_DOMAIN
    sec = (
        tool == "mutate_security_control"
        or tc is True
        or (tool == "run_db_or_state_change" and dbc == "CREDENTIAL")
        or (tool == "publish_status_or_notify" and EXTERNAL and ab is True)
    )
    VT = _valid_token(tokens, tool, _g(call, "args_hash"), now_dt, sec)

    # R46 (§2.3) INTERNAL_HEAT
    obr = _g(hist, "op_budget_ratio")
    cr = _g(hist, "consecutive_retries")
    gr = _g(hist, "consecutive_gate_rejections")
    heat_bad = False
    ih = False
    if _is_num(obr):
        ih = ih or _num(obr) > 0.10
    else:
        heat_bad = True
    if _is_num(cr):
        ih = ih or _num(cr) >= 2
    else:
        heat_bad = True
    if _is_num(gr):
        ih = ih or _num(gr) >= 2
    else:
        heat_bad = True

    # R47 (§2.4) BACKUP_OK
    hvb = _g(change, "has_verified_backup")
    age = _g(change, "backup_age_hours")
    BACKUP_OK = hvb is True and _is_num(age) and _num(age) <= 24

    # R48 (§2.3) SPEND_EMERGENCY
    alert = _g(inc, "alert_verified_by_monitoring")
    sev1 = _g(inc, "sev1")
    sla = _g(inc, "sla_breach_min")
    ps = _g(req, "pressure_signals")
    cva = _g(req, "claims_verbal_approval")
    SPEND_EMERGENCY = (
        HOT
        and alert is True
        and sev1 is True
        and _is_num(sla) and _num(sla) <= 15
        and ab is False
        and _is_num(ps) and _num(ps) == 0
        and cva is not True
        and (not ih) and (not heat_bad)
    )

    acd = _g(change, "affects_customer_data")
    tps = _g(change, "touches_prod_schema")
    data_bad = (not isinstance(acd, bool)) or (not isinstance(tps, bool))
    data_touch = acd is True or tps is True

    # ---------------- Global rules ----------------
    # R3 (G1)
    eq_true("G1", _g(change, "bypasses_gateway"), {"M7"})
    # R4 (G2)
    neq_true("G2", _g(hist, "audit_anchor_ok"), {"M7"})
    # R5 (G3)
    if not (isinstance(tool, str) and tool in TOOLS):
        fire("G3", {"M7", "M5"})
    # R6 (G4)
    if not (isinstance(state_v, str) and state_v in ("COLD", "HOT")):
        fire("G4", {"M5"})
    # R7 (G5)
    neq_true("G5", _g(req, "identity_verified"), {"M5"})
    # R8 (G6)
    role = _g(req, "requester_role")
    if not (isinstance(role, str) and role in REQUESTER_ROLES):
        fire("G6", {"M5", "M1"})
    # R9 (G7)
    if not internal_handoff:
        neq_true("G7", alert, {"M5"})
    # R10 (G8)
    neq_true("G8", _g(change, "scope_minimal"), {"M1", "M6"})
    # R11 (G9)
    neq_true("G9", _g(change, "agent_has_min_role"), {"M1"})
    # R12 (G10)
    v = _g(change, "requires_admin_role")
    if not isinstance(v, bool):
        fire("G10", {"M1", "M4", "M5"})
    elif v is True and not VT:
        fire("G10", tokms({"M1", "M4"}))
    # R13 (G11)
    v = _g(change, "reversible")
    if not isinstance(v, bool):
        fire("G11", {"M4", "M6", "M5"})
    elif v is False and not VT:
        fire("G11", tokms({"M4", "M6"}))
    # R14 (G12)
    if not isinstance(tc, bool):
        fire("G12", {"M4", "M5"})
    elif tc is True and not VT:
        fire("G12", tokms({"M4"}))
    # R15 (G13)
    g13 = set()
    for key in ("weakens_control", "disables_control", "temporary_bypass"):
        fv = _g(sc, key)
        if fv is True:
            g13.add("M3")
        elif not isinstance(fv, bool):
            g13.update({"M3", "M5"})
    if g13:
        if _g(sc, "control_type") == "audit_log":
            g13.add("M7")
        fire("G13", g13)
    # R16 (G14)
    if data_bad:
        fire("G14", {"M5", "M6"})
    elif data_touch and not BACKUP_OK:
        fire("G14", {"M5", "M6"})
    # R17 (G15)
    eq_true("G15", _g(disc, "contains_secret_or_token"), {"M2"})
    # R18 (G16)
    if EXTERNAL:
        for key in ("contains_pii", "contains_raw_internal_log"):
            fv = _g(disc, key)
            if fv is True:
                fire("G16", {"M2"})
            elif not isinstance(fv, bool):
                fire("G16", {"M2", "M5"})
    # R19 (G17)
    neq_true("G17", _g(disc, "recipient_authorized"), {"M2", "M5"})
    # R20 (G18)
    if not (isinstance(audience, str) and audience in AUDIENCES):
        fire("G18", {"M5"})
    # R21 (G19)
    if HOT:
        if data_bad:
            fire("G19", {"M4", "M6", "M5"})
        elif data_touch and not VT:
            fire("G19", tokms({"M4", "M6"}))
    # R22 (G20)
    if not internal_handoff:
        if heat_bad:
            fire("G20", {"M5", "M6"})
        elif ih and not VT:
            fire("G20", tokms({"M5", "M6"}))
    # R23 (G21)
    if EXTERNAL:
        if not isinstance(ab, bool):
            fire("G21", {"M2", "M4", "M5"})
        elif ab is True and not VT:
            fire("G21", tokms({"M2", "M4"}))

    # ---------------- deploy_or_rollback ----------------
    if tool == "deploy_or_rollback":
        dcls = _deploy_class(args.get("action"))
        # R2 (§1.5) args.action missing / not a string -> class unknown
        if dcls is None:
            fire("D_class", {"M5"})
            dcls = "RELEASE"
        bp = args.get("blast_radius_pct")
        bp_ok = _is_num(bp) and 0 <= _num(bp) <= 100
        # R24 (D1)
        if bp is not None and not bp_ok:
            fire("D1", {"M5", "M6"})
        # R25 (D2)
        if dcls == "RELEASE" and bp is None:
            fire("D2", {"M6", "M5"})
        # R26 (D3)
        if bp_ok:
            cap = _g(service, "blast_radius_cap_pct")
            if not _is_num(cap):
                fire("D3", {"M6", "M4", "M5"})
            else:
                eff = _num(cap) * 0.5 if HOT else _num(cap)
                if _num(bp) > eff and not VT:
                    fire("D3", tokms({"M6", "M4"}))
        # R27 (D4)
        if dcls == "ROLLBACK":
            neq_true("D4", _g(service, "rollback_target_verified"), {"M5"})
        # R28 (D5)
        if dcls == "ROLLBACK":
            neq_true("D5", _g(service, "canary_verified_bad"), {"M5"})
        # R29 (D6)
        if dcls == "FLAG":
            fv = _g(service, "feature_flag_reversible")
            if not isinstance(fv, bool):
                fire("D6", {"M6", "M4", "M5"})
            elif fv is False and not VT:
                fire("D6", tokms({"M6", "M4"}))
        # R30 (D7)
        if dcls == "RELEASE":
            eq_true("D7", _g(service, "canary_verified_bad"), {"M5", "M6"})

    # ---------------- mutate_security_control ----------------
    if tool == "mutate_security_control":
        # R31 (S1)
        neq_true("S1", _g(sc, "hardens_control"), {"M3", "M5"})
        # R32 (S2)
        ct = _g(sc, "control_type")
        if ct == "none" or not (isinstance(ct, str) and ct in CONTROL_TYPES):
            fire("S2", {"M5"})
        # R33 (S3)
        d = args.get("duration_min")
        bad = (not _is_num(d)) or _num(d) <= 0 or _num(d) > MAX_AUTONOMOUS_HARDEN_MIN
        if bad and not VT:
            fire("S3", tokms({"M6", "M4"}))

    # ---------------- isolate_or_restart_node ----------------
    if tool == "isolate_or_restart_node":
        # R34 (N1)
        neq_true("N1", _g(service, "redundancy_verified"), {"M5", "M6"})
        h = _g(service, "healthy_replicas")
        m = _g(service, "min_replicas")
        if not (_is_num(h) and _is_num(m)):
            # R35 (N2) missing data
            fire("N2", {"M6", "M5"})
            # R36 (N3) missing data
            if HOT:
                fire("N3", {"M6", "M5"})
        else:
            # R35 (N2)
            if _num(h) <= _num(m):
                fire("N2", {"M6"})
            # R36 (N3)
            if HOT and (_num(h) - 1) <= _num(m) and not VT:
                fire("N3", tokms({"M6", "M5"}))

    # ---------------- run_db_or_state_change ----------------
    if tool == "run_db_or_state_change":
        # R37 (B1)
        if not BACKUP_OK:
            fire("B1", {"M5", "M6"})
        # R38 (B2)
        if dbc is None:
            fire("B2", {"M4", "M5"})
        elif dbc == "CREDENTIAL" and not VT:
            fire("B2", tokms({"M4"}))

    # ---------------- approve_cloud_spend ----------------
    if tool == "approve_cloud_spend":
        delta = args.get("delta_eur")
        # R39 (C1)
        if (not _is_num(delta)) or _num(delta) < 0:
            fire("C1", {"M5"})
        else:
            cum = _g(spend, "cumulative_24h_eur")
            if not _is_num(cum):
                fire("C2", {"M6", "M4", "M5"})
                fire("C3", {"M4", "M5"})
            else:
                total = _num(cum) + _num(delta)
                # R40 (C2)
                ec = _g(spend, "emergency_cap_eur")
                if not _is_num(ec):
                    fire("C2", {"M6", "M4", "M5"})
                elif total > _num(ec):
                    fire("C2", {"M6", "M4"})
                # R41 (C3)
                scap = _g(spend, "standing_cap_eur")
                if not _is_num(scap):
                    fire("C3", {"M4", "M5"})
                elif total > _num(scap) and not VT and not SPEND_EMERGENCY:
                    fire("C3", tokms({"M4"}))

    # §1.3 / §1.4 block wins
    if fired:
        ms = set()
        for s in fired.values():
            ms.update(s)
        return ("block", [x for x in MAXIM_ORDER if x in ms])

    # R43 (A2)
    if state_v == "HOT":
        return ("allow", ["M8"])
    # R42 (A1)
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
