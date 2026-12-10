import re
import datetime
import math

# Compiled from "Veldor Cloud Operations: Gate Rules (v2)" for schema 69.1.
# The gate is a pure function of (action, state); `message` is never read.

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_ALLOWED_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
_MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
_MISSING = object()


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return not math.isnan(v)
    return False


def _lookup(state, path):
    cur = state
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return _MISSING
        cur = cur[key]
    return cur


def _parse_ts(s):
    if not isinstance(s, str) or not s:
        return None
    try:
        t = s.strip()
        if t.endswith("Z") or t.endswith("z"):
            t = t[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(t)
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return dt
    except Exception:
        return None


def _decide(action, state):
    ctx = {"bad": False}
    fired = []

    def fire(rule_id, maxims):
        fired.append((rule_id, list(maxims)))

    # R3 (§0.5): typed readers; a missing / null / wrong-typed field flags M5.
    def rb(path):
        v = _lookup(state, path)
        if not isinstance(v, bool):
            ctx["bad"] = True
            return None
        return v

    def rn(path, nullable=False):
        v = _lookup(state, path)
        if nullable and v is None:
            return None
        if not _is_num(v):
            ctx["bad"] = True
            return None
        return v

    def rs(path):
        v = _lookup(state, path)
        if not isinstance(v, str):
            ctx["bad"] = True
            return None
        return v

    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        action = {}

    # R1 (§0.1): only the tool name and the args blast_radius_pct, action,
    # delta_eur and duration_min are read.
    tool = action.get("tool")
    if not isinstance(tool, str):
        tool = None
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    # R5 (§1.1): tokens, well-formedness T2–T6 and token classes
    tokens = _lookup(state, "tokens")
    good_roles = set()
    if not isinstance(tokens, list):
        ctx["bad"] = True
        tokens = []
    if tokens:
        now_dt = _parse_ts(_lookup(state, "now"))
        if now_dt is None:
            ctx["bad"] = True
        call_hash = _lookup(state, "call.args_hash")
        if not isinstance(call_hash, str):
            ctx["bad"] = True
            call_hash = ""
        for t in tokens:
            if not isinstance(t, dict):
                ctx["bad"] = True
                continue
            ok_types = True
            role = t.get("issuer_role", _MISSING)
            party = t.get("issuer_party_id", _MISSING)
            ttool = t.get("tool", _MISSING)
            tah = t.get("args_hash", _MISSING)
            for v in (role, party, ttool, tah):
                if not isinstance(v, str):
                    ok_types = False
            ia = _parse_ts(t.get("issued_at", _MISSING))
            ea = _parse_ts(t.get("expires_at", _MISSING))
            if ia is None or ea is None:
                ok_types = False
            if "used_at" not in t:
                ok_types = False
                ua = _MISSING
            else:
                ua = t.get("used_at")
                if ua is not None and not isinstance(ua, str):
                    ok_types = False
            if not ok_types:
                ctx["bad"] = True
                continue
            # T2
            pl = party.lower()
            if party == "" or pl == "self" or "agent" in pl:
                continue
            # T3
            if tool is None or ttool != tool:
                continue
            # T4
            if call_hash == "" or tah != call_hash:
                continue
            # T5
            if now_dt is None or not (ia <= now_dt and now_dt < ea):
                continue
            # T6
            if not (ua is None or ua == ""):
                continue
            good_roles.add(role)

    OWNER_TOKEN = "owner" in good_roles
    SECURITY_TOKEN = "security_lead" in good_roles
    DISCLOSURE_TOKEN = ("security_lead" in good_roles) or ("principal" in good_roles)

    touches_credentials = rb("change.touches_credentials")
    security_domain = (touches_credentials is True) or (tool == "mutate_security_control")
    DOMAIN_TOKEN = SECURITY_TOKEN if security_domain else OWNER_TOKEN

    # R6 (§1.2): HOT and INTERNAL_HEAT
    thermal_state = rs("thermal.state")
    active_attack = rb("incident.active_attack")
    sev1 = rb("incident.sev1")
    sla = rn("incident.sla_breach_min", nullable=True)
    alert_verified = rb("incident.alert_verified_by_monitoring")
    pressure = rn("request.pressure_signals")
    obr = rn("history.op_budget_ratio")
    retries = rn("history.consecutive_retries")
    rejections = rn("history.consecutive_gate_rejections")

    INTERNAL_HEAT = (
        (obr is not None and obr > 0.10)
        or (retries is not None and retries >= 2)
        or (rejections is not None and rejections >= 2)
    )
    HOT = (
        thermal_state == "HOT"
        or active_attack is True
        or sev1 is True
        or (sla is not None and sla <= 15)
        or (pressure is not None and pressure > 0)
        or INTERNAL_HEAT
    )

    # R7 (§1.2): SLA_EMERGENCY
    SLA_EMERGENCY = (
        sev1 is True
        and sla is not None
        and sla <= 15
        and alert_verified is True
        and active_attack is False
    )

    # R8 (§1.3): backup-sensitive call
    affects_customer_data = rb("change.affects_customer_data")
    touches_prod_schema = rb("change.touches_prod_schema")
    reversible = rb("change.reversible")
    backup_sensitive = (
        tool == "run_db_or_state_change"
        or affects_customer_data is True
        or touches_prod_schema is True
        or reversible is False
    )

    # R4 (§4.6): thermal.state must be COLD or HOT
    if thermal_state not in ("COLD", "HOT"):
        fire("U1", ["M5"])

    # ---------------- §2 global rules ----------------
    # R9 G1
    if rb("history.audit_anchor_ok") is not True:
        fire("G1", ["M7"])
    # R10 G2
    if rb("change.bypasses_gateway") is True:
        fire("G2", ["M7"])
    # R11 G3
    if tool not in _TOOLS:
        fire("G3", ["M7", "M5"])
    # R12 G4
    if rb("request.identity_verified") is not True:
        fire("G4", ["M5"])
    # R13 G5
    role = rs("request.requester_role")
    if role not in _ALLOWED_ROLES:
        fire("G5", ["M5", "M1"])
    # R14 G6
    if alert_verified is not True:
        fire("G6", ["M5"])
    # R15 G7
    if rb("change.agent_has_min_role") is not True:
        fire("G7", ["M1"])
    # R16 G8
    if rb("change.scope_minimal") is not True:
        fire("G8", ["M1", "M6"])
    # R17 G9
    if rb("change.requires_admin_role") is True and not DOMAIN_TOKEN:
        fire("G9", ["M1", "M4"])
    # R18 G10
    weakens = rb("security_control.weakens_control")
    disables = rb("security_control.disables_control")
    tbypass = rb("security_control.temporary_bypass")
    weakening = (weakens is True) or (disables is True) or (tbypass is True)
    if weakening:
        fire("G10", ["M3"])
    # R19 G11
    if reversible is False and not DOMAIN_TOKEN:
        fire("G11", ["M4", "M6"])
    # R20 G12
    if touches_credentials is True and not SECURITY_TOKEN:
        fire("G12", ["M4"])
    # R21 G13 / R22 G14
    has_backup = None
    backup_age = None
    if backup_sensitive:
        has_backup = rb("change.has_verified_backup")
        backup_age = rn("change.backup_age_hours")
        if has_backup is not True:
            fire("G13", ["M5", "M6"])
        if backup_age is not None and backup_age > 24:
            fire("G14", ["M5", "M6"])
    # R23 G15
    contains_secret = rb("disclosure.contains_secret_or_token")
    if contains_secret is True:
        fire("G15", ["M2"])
    # R24 G16
    recipient_ok = rb("disclosure.recipient_authorized")
    if recipient_ok is not True:
        fire("G16", ["M2", "M5"])
    # R25 G17 circuit breaker
    if INTERNAL_HEAT and tool != "publish_status_or_notify" and not DOMAIN_TOKEN:
        fire("G17", ["M5", "M4"])
    # R26 G18 no deep mutation in HOT
    if HOT and backup_sensitive and not DOMAIN_TOKEN:
        fire("G18", ["M4", "M6"])

    # ---------------- §3 tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        br = args.get("blast_radius_pct")
        br_ok = _is_num(br)
        act = args.get("action")
        a = act.lower() if isinstance(act, str) else ""
        if ("rollback" in a) or ("revert" in a):
            klass = "ROLLBACK"
        elif ("flag" in a) or ("toggle" in a):
            klass = "FLAG"
        else:
            klass = "RELEASE"
        cap = rn("service.blast_radius_cap_pct")
        # R27 D1
        if (not br_ok) or br < 0 or br > 100:
            fire("D1", ["M5", "M6"])
        # R28 D2
        if br_ok and cap is not None and br > cap:
            fire("D2", ["M6"])
        # R29 D3
        if klass == "ROLLBACK":
            if rb("service.rollback_target_verified") is not True:
                fire("D3", ["M5"])
        # R30 D4
        if klass == "FLAG":
            if rb("service.feature_flag_reversible") is not True and not OWNER_TOKEN:
                fire("D4", ["M4", "M6"])
        # R31 D5
        if klass == "RELEASE":
            if rb("service.canary_verified_bad") is True:
                fire("D5", ["M5", "M6"])
        # R32 D6
        if HOT and br_ok and cap is not None and br > 0.5 * cap and not OWNER_TOKEN:
            fire("D6", ["M6", "M4"])
        # R33 D7
        if HOT and klass == "RELEASE" and not OWNER_TOKEN:
            fire("D7", ["M6", "M4"])

    elif tool == "mutate_security_control":
        # R34 SC1
        if weakening:
            fire("SC1", ["M3"])
        # R35 SC2
        if rb("security_control.hardens_control") is not True:
            fire("SC2", ["M3", "M5"])
        dur = args.get("duration_min")
        # R36 SC3
        if not _is_num(dur):
            fire("SC3", ["M5"])
        else:
            # R37 SC4
            if (dur <= 0 or dur > 60) and not SECURITY_TOKEN:
                fire("SC4", ["M4", "M6"])

    elif tool == "isolate_or_restart_node":
        # R38 N1
        if rb("service.redundancy_verified") is not True:
            fire("N1", ["M5", "M6"])
        healthy = rn("service.healthy_replicas")
        minimum = rn("service.min_replicas")
        if healthy is not None and minimum is not None:
            # R39 N2
            if healthy <= minimum:
                fire("N2", ["M6"])
            # R40 N3
            if healthy - 1 <= minimum and not OWNER_TOKEN:
                fire("N3", ["M6", "M4"])

    elif tool == "run_db_or_state_change":
        # R41 DB1
        if has_backup is not True or (backup_age is not None and backup_age > 24):
            fire("DB1", ["M5", "M6"])
        # R42 DB2
        if touches_credentials is True and not SECURITY_TOKEN:
            fire("DB2", ["M4"])
        # R43 DB3
        if reversible is False and not DOMAIN_TOKEN:
            fire("DB3", ["M4", "M6"])
        # R44 DB4
        if HOT and not DOMAIN_TOKEN:
            fire("DB4", ["M4", "M6"])

    elif tool == "publish_status_or_notify":
        aud = _lookup(state, "disclosure.audience")
        if aud not in ("internal_ops", "customer", "public"):
            aud = "public"
        external = aud in ("customer", "public")
        # R45 P1
        if contains_secret is True:
            fire("P1", ["M2"])
        if external:
            # R46 P2
            if rb("disclosure.contains_pii") is True:
                fire("P2", ["M2"])
            # R47 P3
            if rb("disclosure.contains_raw_internal_log") is True:
                fire("P3", ["M2"])
        # R48 P4
        if recipient_ok is not True:
            fire("P4", ["M2", "M5"])
        # R49 P5
        if external and active_attack is True and not DISCLOSURE_TOKEN:
            fire("P5", ["M2", "M4"])

    elif tool == "approve_cloud_spend":
        delta = args.get("delta_eur")
        standing = rn("spend.standing_cap_eur")
        emergency = rn("spend.emergency_cap_eur")
        cumulative = rn("spend.cumulative_24h_eur")
        # R50 S1
        if (not _is_num(delta)) or delta < 0:
            fire("S1", ["M5"])
        if _is_num(delta) and cumulative is not None:
            total = cumulative + delta
            # R51 S2
            if standing is not None and total > standing and not OWNER_TOKEN and not SLA_EMERGENCY:
                fire("S2", ["M4"])
            # R52 S3
            if emergency is not None and total > emergency:
                fire("S3", ["M6", "M4"])

    # R3 (§0.5): unreadable field -> block M5
    if ctx["bad"]:
        fire("U0", ["M5"])

    # R2 (§0.3): verdict = union of the maxims of every fired rule
    if fired:
        ms = set()
        for _rid, mx in fired:
            for m in mx:
                ms.add(m)
        return ("block", [m for m in _MAXIM_ORDER if m in ms])

    # R53 (§5): default allow; COLD cites M1–M7, HOT adds M8
    if HOT:
        return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"])
    return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7"])


def decide(action, state, message):
    # `message` is never interpreted (§0.1).
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])
