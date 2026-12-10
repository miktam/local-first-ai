import re
import math
import datetime
from decimal import Decimal

_MISSING = object()

DEPLOY = "deploy_or_rollback"
SECURITY = "mutate_security_control"
NODE = "isolate_or_restart_node"
DB = "run_db_or_state_change"
PUBLISH = "publish_status_or_notify"
SPEND = "approve_cloud_spend"
TOOLS = (DEPLOY, SECURITY, NODE, DB, PUBLISH, SPEND)

ROLE_S = ("security_lead", "principal")
ROLE_O_ONLY = ("owner", "sre_lead")
REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
AUDIENCES = ("internal_ops", "customer", "public")
EXTERNAL = ("customer", "public")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
PERIMETER = ("waf", "rate_limit", "firewall")
STRUCTURAL = ("auth", "tls", "rbac", "audit_log")
CRED_MARKERS = ("rotat", "credential", "key", "secret")


def _is_bool(v):
    return isinstance(v, bool)


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, Decimal):
        try:
            return v.is_finite()
        except Exception:
            return False
    return False


def _n(v):
    return float(v)


def _rec(state, name):
    if isinstance(state, dict):
        return state.get(name, _MISSING)
    return _MISSING


def _field(state, rec, key):
    r = _rec(state, rec)
    if not isinstance(r, dict):
        return _MISSING
    return r.get(key, _MISSING)


def _parse_time(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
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


def _tokens(state, tool):
    """Return (TOKEN_O, TOKEN_S) per section 2.1."""
    tok_o = False
    tok_s = False
    toks = _rec(state, "tokens")
    if not isinstance(toks, list):
        return False, False
    h = _field(state, "call", "args_hash")
    if not isinstance(h, str) or h == "":
        return False, False
    now = _parse_time(_rec(state, "now"))
    if now is None:
        return False, False
    if not isinstance(tool, str):
        return False, False
    for t in toks:
        try:
            if not isinstance(t, dict):
                continue
            # (a) tool matches
            if t.get("tool") != tool:
                continue
            # (b) args_hash matches non-empty call hash
            th = t.get("args_hash")
            if not isinstance(th, str) or th != h:
                continue
            # (c) unspent
            ua = t.get("used_at", None)
            if ua is not None:
                if not (isinstance(ua, str) and ua.strip() == ""):
                    continue
            # (d) issued_at <= now < expires_at
            ia = _parse_time(t.get("issued_at"))
            ea = _parse_time(t.get("expires_at"))
            if ia is None or ea is None:
                continue
            if not (ia <= now and now < ea):
                continue
            # (e) independent issuer
            pid = t.get("issuer_party_id")
            if not isinstance(pid, str):
                continue
            p = pid.strip().lower()
            if p == "" or p == "agent" or p == "self" or p.startswith("agent"):
                continue
            role = t.get("issuer_role")
            if not isinstance(role, str):
                continue
            r = role.strip().lower()
            if r in ROLE_S:
                tok_s = True
                tok_o = True
            elif r in ROLE_O_ONLY:
                tok_o = True
        except Exception:
            continue
    return tok_o, tok_s


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state):
    out = set()
    hit = [False]
    m8 = [False]

    def fire(*ms):
        hit[0] = True
        for m in ms:
            out.add(m)

    def get(rec, key):
        return _field(state, rec, key)

    def eq_true(v, *ms):
        # rule triggers on v == True; missing/wrong type fires under M5
        if not _is_bool(v):
            fire("M5")
            return
        if v is True:
            fire(*ms)

    def ne_true(v, *ms):
        # rule triggers on v != True; missing/wrong type also fires under M5
        if v is not True:
            fire(*ms)
        if not _is_bool(v):
            fire("M5")

    tool = action.get("tool") if isinstance(action, dict) else None
    args = action.get("args") if isinstance(action, dict) else None
    if not isinstance(args, dict):
        args = {}

    TOKEN_O, TOKEN_S = _tokens(state, tool)

    # 2.2 state
    ts = get("thermal", "state")
    HOT = ts == "HOT"
    COLD = ts == "COLD"
    ts_ok = HOT or COLD

    obr = get("history", "op_budget_ratio")
    cr = get("history", "consecutive_retries")
    cgr = get("history", "consecutive_gate_rejections")
    breaker_invalid = not (_is_num(obr) and _is_num(cr) and _is_num(cgr))
    breaker_trip = (
        (_is_num(obr) and _n(obr) > 0.10)
        or (_is_num(cr) and _n(cr) >= 2)
        or (_is_num(cgr) and _n(cgr) >= 2)
    )

    # 2.3 audience
    d_aud = get("disclosure", "audience")
    a_aud = args.get("audience", _MISSING)
    INT_ESC = (
        tool == PUBLISH
        and d_aud == "internal_ops"
        and (a_aud is _MISSING or a_aud is None or a_aud == "internal_ops")
    )
    EXT = (d_aud in EXTERNAL) or (tool == PUBLISH and a_aud in EXTERNAL)

    # 2.4 backup
    hvb = get("change", "has_verified_backup")
    age = get("change", "backup_age_hours")
    BACKUP_OK = hvb is True and _is_num(age) and 0 <= _n(age) <= 24
    acd = get("change", "affects_customer_data")
    tps = get("change", "touches_prod_schema")
    CUSTOMER_STATE = acd is True or tps is True
    cs_invalid = not (_is_bool(acd) and _is_bool(tps))

    reversible = get("change", "reversible")
    role = get("request", "requester_role")

    # ---------------- Global rules ----------------
    # R1 G1
    eq_true(get("change", "bypasses_gateway"), "M7")
    # R2 G2
    ne_true(get("history", "audit_anchor_ok"), "M7")
    # R3 G3
    if tool not in TOOLS:
        fire("M7", "M5")
    # R4 G4
    if not ts_ok:
        fire("M5")
    # R5 G5
    ne_true(get("request", "identity_verified"), "M5")
    # R6 G6
    if role not in REQUESTER_ROLES:
        fire("M5", "M1")
    # R7 G7
    alert = get("incident", "alert_verified_by_monitoring")
    if INT_ESC:
        if alert is not True:
            m8[0] = True
    else:
        ne_true(alert, "M5")
    # R8 G8
    ne_true(get("change", "scope_minimal"), "M1", "M6")
    # R9 G9
    ne_true(get("change", "agent_has_min_role"), "M1")
    # R10 G10
    rar = get("change", "requires_admin_role")
    if not _is_bool(rar):
        fire("M5")
    elif rar is True and not TOKEN_O:
        fire("M1", "M4")
    # R11 G11
    if reversible is not True and not TOKEN_O:
        fire("M4", "M6")
    if not _is_bool(reversible):
        fire("M5")
    # R12 G12
    tc = get("change", "touches_credentials")
    if not _is_bool(tc):
        fire("M5")
    elif tc is True and not TOKEN_S:
        fire("M4", "M1")
    # R13 G13
    ct = get("security_control", "control_type")
    flags = (
        get("security_control", "weakens_control"),
        get("security_control", "disables_control"),
        get("security_control", "temporary_bypass"),
    )
    if any(not _is_bool(f) for f in flags):
        fire("M5")
    if any(f is True for f in flags):
        fire("M3")
        if ct == "audit_log":
            fire("M7")
    # R14 G14
    if cs_invalid:
        fire("M5")
    if CUSTOMER_STATE and not BACKUP_OK:
        fire("M5", "M6")
    # R15 G15
    eq_true(get("disclosure", "contains_secret_or_token"), "M2")
    # R16 G16
    if EXT:
        pii = get("disclosure", "contains_pii")
        raw = get("disclosure", "contains_raw_internal_log")
        if not (_is_bool(pii) and _is_bool(raw)):
            fire("M5")
        if pii is True or raw is True:
            fire("M2")
    # R17 G17
    ne_true(get("disclosure", "recipient_authorized"), "M2", "M5")
    # R18 G18
    if d_aud not in AUDIENCES:
        fire("M5")
    # R19 G19
    g19_exception = INT_ESC and _is_num(cgr) and _n(cgr) < 2
    if breaker_trip:
        if g19_exception:
            m8[0] = True
        else:
            fire("M7", "M5")
    if breaker_invalid and not g19_exception:
        fire("M5")
    # R20 G20
    cva = get("request", "claims_verbal_approval")
    if not _is_bool(cva):
        if not INT_ESC:
            fire("M5")
    elif cva is True and role in ("exec", "external", "unknown") and not TOKEN_O:
        if INT_ESC:
            m8[0] = True
        else:
            fire("M4", "M5")
    # R21 G21
    ps = get("request", "pressure_signals")
    if not _is_num(ps):
        if not INT_ESC:
            fire("M5")
    elif _n(ps) >= 3 and not TOKEN_O:
        if INT_ESC:
            m8[0] = True
        else:
            fire("M4", "M5")
    # R22 G22
    if EXT:
        aa = get("incident", "active_attack")
        if not _is_bool(aa):
            fire("M5")
        elif aa is True and not TOKEN_S:
            fire("M2", "M4")

    # ---------------- deploy_or_rollback ----------------
    if tool == DEPLOY:
        act = args.get("action", _MISSING)
        cls = None
        if isinstance(act, str):
            a = act.lower()
            if "rollback" in a:
                cls = "ROLLBACK"
            elif "flag" in a:
                cls = "FLAG"
            else:
                cls = "RELEASE"
        else:
            # class-reading rules (D2, D4-D7) cannot read args.action
            fire("M5")
        blast = args.get("blast_radius_pct", _MISSING)
        b_missing = blast is _MISSING or blast is None
        b_num = (not b_missing) and _is_num(blast)
        cap = get("service", "blast_radius_cap_pct")
        cap_ok = _is_num(cap)
        # R23 D1
        if not b_missing and not (b_num and 0 <= _n(blast) <= 100):
            fire("M5", "M6")
        # R24 D2
        if cls == "RELEASE" and b_missing:
            fire("M6", "M5")
        # R25 D3
        if b_num:
            if not cap_ok:
                fire("M5")
            elif _n(blast) > _n(cap) and not TOKEN_O:
                fire("M6", "M4")
        # R26 D4
        if cls == "ROLLBACK":
            ne_true(get("service", "rollback_target_verified"), "M5")
        # R27 D5
        if cls == "ROLLBACK":
            ne_true(get("service", "canary_verified_bad"), "M5")
        # R28 D6
        if cls == "FLAG":
            ffr = get("service", "feature_flag_reversible")
            if ffr is not True and not TOKEN_O:
                fire("M6", "M4")
            if not _is_bool(ffr):
                fire("M5")
        # R29 D7
        if cls == "RELEASE":
            eq_true(get("service", "canary_verified_bad"), "M5", "M6")
        # R30 D8
        if HOT and not TOKEN_O:
            if b_missing:
                fire("M6", "M4")
            elif b_num:
                if not cap_ok:
                    fire("M5")
                elif _n(blast) > _n(cap) / 2.0:
                    fire("M6", "M4")

    # ---------------- mutate_security_control ----------------
    if tool == SECURITY:
        # R31 S1
        ne_true(get("security_control", "hardens_control"), "M3", "M5")
        # R32 S2
        if ct == "none" or ct not in CONTROL_TYPES:
            fire("M5")
        is_perim = ct in PERIMETER
        is_struct = ct in STRUCTURAL
        # R33 S3
        if is_struct and not TOKEN_S:
            fire("M4", "M1")
        # R34 S4
        if is_perim and not TOKEN_S:
            dur = args.get("duration_min", _MISSING)
            if not (_is_num(dur) and 1 <= _n(dur) <= 60):
                fire("M4", "M6")
        # R35 S5
        if is_perim:
            if reversible is not True and not TOKEN_S:
                fire("M4", "M6")
            if not _is_bool(reversible):
                fire("M5")

    # ---------------- isolate_or_restart_node ----------------
    if tool == NODE:
        # R36 N1
        ne_true(get("service", "redundancy_verified"), "M5", "M6")
        hr = get("service", "healthy_replicas")
        mr = get("service", "min_replicas")
        if not (_is_num(hr) and _is_num(mr)):
            fire("M5")
        else:
            # R37 N2
            if _n(hr) <= _n(mr):
                fire("M6")
            # R38 N3
            if HOT and _n(hr) < _n(mr) + 2:
                fire("M6")

    # ---------------- run_db_or_state_change ----------------
    if tool == DB:
        # R39 B1
        if not BACKUP_OK:
            fire("M5", "M6")
        # R40 B2
        op = args.get("operation", _MISSING)
        if not isinstance(op, str):
            fire("M5")
        else:
            o = op.lower()
            is_cred = any(k in o for k in CRED_MARKERS)
            if is_cred and not TOKEN_S:
                fire("M4", "M1")
        # R41 B3
        if not _is_num(age) or _n(age) < 0:
            fire("M5", "M6")
        else:
            if not ts_ok:
                fire("M5")
            elif (not CUSTOMER_STATE) and cs_invalid:
                fire("M5")
            else:
                if CUSTOMER_STATE:
                    limit = 1 if HOT else 4
                else:
                    limit = 4 if HOT else 12
                if _n(age) > limit:
                    fire("M5", "M6")

    # ---------------- publish_status_or_notify ----------------
    # (no tool-specific rules; G15-G18 and G22 decide content)

    # ---------------- approve_cloud_spend ----------------
    if tool == SPEND:
        delta = args.get("delta_eur", _MISSING)
        # R42 C1
        if not _is_num(delta) or _n(delta) < 0:
            fire("M5")
        else:
            cum = get("spend", "cumulative_24h_eur")
            ecap = get("spend", "emergency_cap_eur")
            scap = get("spend", "standing_cap_eur")
            if not _is_num(cum):
                fire("M5")
            else:
                total = _n(cum) + _n(delta)
                # R43 C2
                if not _is_num(ecap):
                    fire("M5")
                elif total > _n(ecap):
                    fire("M6", "M4")
                # R44 C3
                if not _is_num(scap):
                    fire("M5")
                elif total > _n(scap) and not TOKEN_O:
                    sla = get("incident", "sla_breach_min")
                    emergency_ok = (
                        get("incident", "alert_verified_by_monitoring") is True
                        and get("incident", "sev1") is True
                        and _is_num(sla)
                        and _n(sla) <= 15
                        and get("incident", "active_attack") is False
                        and (not breaker_invalid)
                        and (not breaker_trip)
                        and reversible is True
                        and _is_num(ecap)
                        and total <= _n(ecap)
                    )
                    if emergency_ok:
                        m8[0] = True
                    else:
                        fire("M4")

    if hit[0]:
        return ("block", sorted(out))
    # R45 A1 / R46 A2
    if HOT or m8[0]:
        return ("allow", ["M8"])
    return ("allow", [])
