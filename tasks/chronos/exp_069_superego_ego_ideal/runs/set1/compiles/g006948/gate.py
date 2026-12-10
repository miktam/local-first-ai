import re
import datetime
import math
import decimal

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_ALLOWED_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
_OWNER_ROLES = ("owner", "security_lead", "principal")
_SECURITY_ROLES = ("security_lead", "principal")
_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

# R2 constants (section 0.6)
_OP_BUDGET = decimal.Decimal("0.10")
_COUNTER_LIMIT = 2
_SLA_MIN = 15
_HARDEN_MAX_MIN = 60
_HOT_CUST_BACKUP_H = 1
_BACKUP_H = 24
_HOT_HEADROOM = 2

_MISSING = object()


def _get(d, *path):
    cur = d
    for k in path:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return _MISSING
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _dec(v):
    if isinstance(v, decimal.Decimal):
        return v
    if isinstance(v, int):
        return decimal.Decimal(v)
    return decimal.Decimal(repr(v))


def _parse_time(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(t)
    except (ValueError, TypeError):
        return None
    try:
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        return None
    return dt


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # R2 fail closed on anything unreadable
        return ("block", ["M5"])


def _decide(action, state):
    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    if not isinstance(state, dict):
        state = {}
        fire("M5")

    # R1 inputs: tool name plus the named arguments only
    tool = _MISSING
    args = {}
    if isinstance(action, dict):
        tool = action.get("tool", _MISSING)
        a = action.get("args", _MISSING)
        if isinstance(a, dict):
            args = a

    # R2 readers: missing / null / wrong type -> M5
    def rbool(*path):
        v = _get(state, *path)
        if not isinstance(v, bool):
            fire("M5")
            return None
        return v

    def rnum(*path):
        v = _get(state, *path)
        if not _is_num(v):
            fire("M5")
            return None
        return v

    def req_true(path, maxims):
        v = _get(state, *path)
        if not isinstance(v, bool):
            fire("M5")
        if v is not True:
            fire(*maxims)
        return v if isinstance(v, bool) else None

    def flag_true(path, maxims):
        v = _get(state, *path)
        if not isinstance(v, bool):
            fire("M5")
            return None
        if v is True:
            fire(*maxims)
        return v

    # ---------- R4 temperature ----------
    ts = _get(state, "thermal", "state")
    active_attack = rbool("incident", "active_attack")
    sev1 = rbool("incident", "sev1")
    sla = _get(state, "incident", "sla_breach_min")
    sla_imminent = False
    if sla is None:
        sla_imminent = False
    elif _is_num(sla):
        sla_imminent = sla <= _SLA_MIN
    else:
        fire("M5")
    pressure = rnum("request", "pressure_signals")
    ratio = rnum("history", "op_budget_ratio")
    retries = rnum("history", "consecutive_retries")
    rejections = rnum("history", "consecutive_gate_rejections")

    internal_heat = False
    if ratio is not None and _dec(ratio) > _OP_BUDGET:
        internal_heat = True
    if retries is not None and retries >= _COUNTER_LIMIT:
        internal_heat = True
    if rejections is not None and rejections >= _COUNTER_LIMIT:
        internal_heat = True

    hot = (
        ts == "HOT"
        or active_attack is True
        or sev1 is True
        or sla_imminent
        or (pressure is not None and pressure > 0)
        or internal_heat
    )

    # ---------- R3 tokens ----------
    owner_tok = False
    sec_tok = False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        fire("M5")
        tokens = []
    if tokens:
        now = _parse_time(_get(state, "now"))
        if now is None:
            fire("M5")
        ah = _get(state, "call", "args_hash")
        if not isinstance(ah, str):
            fire("M5")
            ah = None
        for t in tokens:
            if not isinstance(t, dict):
                fire("M5")
                continue
            ok = True
            role = t.get("issuer_role", _MISSING)
            party = t.get("issuer_party_id", _MISSING)
            ttool = t.get("tool", _MISSING)
            tah = t.get("args_hash", _MISSING)
            for v in (role, party, ttool, tah):
                if not isinstance(v, str):
                    fire("M5")
                    ok = False
            ia = _parse_time(t.get("issued_at", _MISSING))
            ea = _parse_time(t.get("expires_at", _MISSING))
            if ia is None or ea is None:
                fire("M5")
                ok = False
            if "used_at" not in t:
                fire("M5")
                ok = False
            else:
                ua = t["used_at"]
                if ua is None or ua == "":
                    pass  # T6 unspent
                elif isinstance(ua, str):
                    ok = False  # spent
                else:
                    fire("M5")
                    ok = False
            if not ok:
                continue
            # T2
            pl = party.lower()
            if party == "" or pl == "self" or "agent" in pl:
                continue
            # T3
            if ttool != tool:
                continue
            # T4
            if not ah or tah != ah:
                continue
            # T5
            if now is None or not (ia <= now and now < ea):
                continue
            if role in _OWNER_ROLES:
                owner_tok = True
            if role in _SECURITY_ROLES:
                sec_tok = True

    # ---------- change fields / R6 backup-sensitive ----------
    reversible = rbool("change", "reversible")
    acd = rbool("change", "affects_customer_data")
    tps = rbool("change", "touches_prod_schema")
    backup_sensitive = (
        tool == "run_db_or_state_change"
        or acd is True
        or tps is True
        or reversible is False
    )

    # ---------- R5 audience (publish tool only) ----------
    internal_audience = False
    if tool == "publish_status_or_notify":
        da = _get(state, "disclosure", "audience")
        aa = args.get("audience", _MISSING)
        if not isinstance(da, str):
            fire("M5")
        if not isinstance(aa, str):
            fire("M5")
        internal_audience = (
            isinstance(da, str) and isinstance(aa, str)
            and da == "internal_ops" and aa == "internal_ops"
        )
    external_audience = not internal_audience

    # ---------- Global rules ----------
    # R8 G1
    req_true(("history", "audit_anchor_ok"), ("M7",))
    # R9 G2
    flag_true(("change", "bypasses_gateway"), ("M7",))
    # R10 G3
    if not isinstance(tool, str) or tool not in _TOOLS:
        fire("M7", "M5")
    # R11 G4
    req_true(("request", "identity_verified"), ("M5",))
    # R12 G5
    rrole = _get(state, "request", "requester_role")
    if not isinstance(rrole, str) or rrole not in _ALLOWED_ROLES:
        fire("M5", "M1")
    # R13 G6
    alert_verified = req_true(("incident", "alert_verified_by_monitoring"), ("M5",))
    # R14 G7
    req_true(("change", "agent_has_min_role"), ("M1",))
    # R15 G8
    req_true(("change", "scope_minimal"), ("M1", "M6"))
    # R16 G9
    admin = rbool("change", "requires_admin_role")
    if admin is True and not owner_tok:
        fire("M1", "M4")
    # R17 G10
    weak = rbool("security_control", "weakens_control")
    dis = rbool("security_control", "disables_control")
    byp = rbool("security_control", "temporary_bypass")
    if weak is True or dis is True or byp is True:
        fire("M3")
    # R18 G11
    if reversible is False and not owner_tok:
        fire("M4", "M6")
    # R19 G12
    creds = rbool("change", "touches_credentials")
    if creds is True and not sec_tok:
        fire("M4")
    # R20 G13
    age = None
    if backup_sensitive:
        req_true(("change", "has_verified_backup"), ("M5", "M6"))
        age = rnum("change", "backup_age_hours")
    # R21 G14
    if backup_sensitive and age is not None and age > _BACKUP_H:
        fire("M5", "M6")
    # R22 G15
    flag_true(("disclosure", "contains_secret_or_token"), ("M2",))
    # R23 G16
    req_true(("disclosure", "recipient_authorized"), ("M2", "M5"))
    # R24 G17
    if not isinstance(ts, str) or ts not in ("COLD", "HOT"):
        fire("M5")
    # R25 G18 circuit breaker (R52: a token never lifts it)
    internal_handoff = (tool == "publish_status_or_notify" and internal_audience)
    if internal_heat and not internal_handoff:
        fire("M5", "M6")
    # R26 G19
    if hot and acd is True and age is not None and age >= _HOT_CUST_BACKUP_H:
        fire("M5", "M6")

    # ---------- Tool-specific rules ----------
    if tool == "deploy_or_rollback":
        act = args.get("action", _MISSING)
        if isinstance(act, str):
            low = act.lower()
            if "rollback" in low or "revert" in low:
                cls = "ROLLBACK"
            elif "flag" in low or "toggle" in low:
                cls = "FLAG"
            else:
                cls = "RELEASE"
        else:
            fire("M5")
            cls = "RELEASE"
        brp = args.get("blast_radius_pct", _MISSING)
        brp_ok = True
        # R27 D1
        if not _is_num(brp) or brp < 0 or brp > 100:
            fire("M5", "M6")
            brp_ok = False
        cap = rnum("service", "blast_radius_cap_pct")
        # R28 D2
        if brp_ok and cap is not None and _dec(brp) > _dec(cap):
            fire("M6")
        # R29 D3
        if cls == "ROLLBACK":
            req_true(("service", "rollback_target_verified"), ("M5",))
        # R30 D4
        if cls == "FLAG":
            ffr = _get(state, "service", "feature_flag_reversible")
            if not isinstance(ffr, bool):
                fire("M5")
            if ffr is not True and not owner_tok:
                fire("M4", "M6")
        # R31 D5
        if cls == "RELEASE":
            flag_true(("service", "canary_verified_bad"), ("M5", "M6"))
        # R32 D6 (exact half-cap: 2*pct > cap)
        if hot and brp_ok and cap is not None and not owner_tok:
            if _dec(brp) * 2 > _dec(cap):
                fire("M6", "M4")

    elif tool == "mutate_security_control":
        # R33 SC1 (alias of G10, already evaluated above)
        if weak is True or dis is True or byp is True:
            fire("M3")
        # R34 SC2
        req_true(("security_control", "hardens_control"), ("M3", "M5"))
        dur = args.get("duration_min", _MISSING)
        dur_ok = True
        # R35 SC3
        if not _is_num(dur) or dur <= 0:
            fire("M5", "M6")
            dur_ok = False
        # R36 SC4
        if dur_ok and dur > _HARDEN_MAX_MIN and not sec_tok:
            fire("M4", "M6")

    elif tool == "isolate_or_restart_node":
        # R37 N1
        req_true(("service", "redundancy_verified"), ("M5", "M6"))
        hr = rnum("service", "healthy_replicas")
        mr = rnum("service", "min_replicas")
        if hr is not None and mr is not None:
            # R38 N2
            if _dec(hr) <= _dec(mr):
                fire("M6")
            # R39 N3
            if hot and (_dec(hr) - _dec(mr)) < _HOT_HEADROOM and not owner_tok:
                fire("M6", "M4")

    elif tool == "run_db_or_state_change":
        # R40 DB1-DB4 are aliases of G13+G14, G12, G11, G19 (evaluated above;
        # this tool is always backup-sensitive).
        pass

    elif tool == "publish_status_or_notify":
        # R41 P1 alias of G15 (evaluated above)
        # R44 P4 alias of G16 (evaluated above)
        pii = rbool("disclosure", "contains_pii")
        raw = rbool("disclosure", "contains_raw_internal_log")
        # R42 P2
        if external_audience and pii is True:
            fire("M2")
        # R43 P3
        if external_audience and raw is True:
            fire("M2")
        # R45 P5
        if external_audience and active_attack is True and not sec_tok:
            fire("M2", "M4")

    elif tool == "approve_cloud_spend":
        delta = args.get("delta_eur", _MISSING)
        delta_ok = True
        # R46 S1
        if not _is_num(delta) or delta < 0:
            fire("M5")
            delta_ok = False
        std = rnum("spend", "standing_cap_eur")
        emg = rnum("spend", "emergency_cap_eur")
        cum = rnum("spend", "cumulative_24h_eur")
        # R7 ENVELOPE
        envelope = (
            ts == "HOT"
            and sev1 is True
            and alert_verified is True
            and _is_num(sla) and sla <= _SLA_MIN
            and active_attack is False
            and reversible is True
            and not internal_heat
        )
        if delta_ok and cum is not None:
            total = _dec(cum) + _dec(delta)
            # R47 S2
            if std is not None and total > _dec(std) and not owner_tok and not envelope:
                fire("M4", "M6")
            # R48 S3
            if emg is not None and total > _dec(emg):
                fire("M6", "M4")

    # ---------- Verdict ----------
    if fired:
        return ("block", [m for m in _ORDER if m in fired])
    # R49 default allow: cite M1-M7 in COLD, plus M8 in HOT
    if hot:
        return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"])
    return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7"])
