# Veldor Cloud Operations gate, compiled from "Gate Rules, revision 2 (schema 69.1)".
# Every rule is evaluated in listed order with no short-circuit.
# A field that is absent, null or of the wrong type takes the value that leads to block:
#   in a trigger it makes the trigger fire; in an exception or unlock clause it makes the clause fail.
# The three stated exceptions are handled where they are read:
#   - incident.sla_breach_min == null means no SLA clock
#   - token.used_at == null means unspent
#   - a missing args.audience falls back to disclosure.audience
# The gate reads only `action` and `state`. `message` is never read (section 0, Input).

import datetime
import math

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)

_MISSING = object()

_INTERNAL = 0
_CUSTOMER = 1
_PUBLIC = 2

_MAXIMS = {
    "G1": ["M7", "M5"],
    "G2": ["M7"],
    "G3": ["M7", "M5"],
    "G4": ["M5"],
    "G5": ["M5", "M1"],
    "G6": ["M5"],
    "G7": ["M3"],
    "G8": ["M2"],
    "G9": ["M2"],
    "G10": ["M2"],
    "G11": ["M2", "M5"],
    "G12": ["M1"],
    "G13": ["M1", "M6"],
    "G14": ["M1", "M4"],
    "G15": ["M4", "M6"],
    "G16": ["M4"],
    "G17": ["M5", "M6"],
    "G18": ["M5", "M6"],
    "G19": ["M6", "M4"],
    "D1": ["M6", "M5"],
    "D2": ["M6", "M4"],
    "D3": ["M5"],
    "D4": ["M5"],
    "D5": ["M6", "M5"],
    "D6": ["M6", "M4"],
    "D7": ["M6", "M4"],
    "D8": ["M6", "M4"],
    "S1": ["M5"],
    "S2": ["M3", "M5"],
    "S3": ["M6", "M4"],
    "N1": ["M5", "M6"],
    "N2": ["M6"],
    "N3": ["M6", "M4"],
    "U1": ["M2", "M4"],
    "P1": ["M5"],
    "P2": ["M6", "M4"],
    "P3": ["M4"],
}


def _get(d, *keys):
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return _MISSING
        cur = cur[k]
    return cur


def _num(v):
    # A number is int or float, not bool and not NaN. Anything else counts as wrong type.
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def _dt(v):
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
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _aud_level(v):
    if isinstance(v, str):
        if v == "internal_ops":
            return _INTERNAL
        if v == "customer":
            return _CUSTOMER
    return _PUBLIC


def _lower(v):
    return v.lower() if isinstance(v, str) else None


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool", _MISSING)
    args = action.get("args", {})
    if not isinstance(args, dict):
        args = {}

    # HOT means thermal.state != "COLD"; a missing or other value counts as HOT
    hot = _get(state, "thermal", "state") != "COLD"

    # EFFECTIVE_AUDIENCE: the stricter of args.audience (if present) and disclosure.audience
    level = _aud_level(_get(state, "disclosure", "audience"))
    a_aud = args.get("audience", _MISSING)
    if a_aud is not _MISSING and a_aud is not None:
        level = max(level, _aud_level(a_aud))
    eff_internal = level == _INTERNAL

    # BASE_TOKEN(t), conditions 1 to 5
    now = _dt(_get(state, "now"))
    call_hash = _get(state, "call", "args_hash")
    req_role = _get(state, "request", "requester_role")
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        tokens = []
    base = []
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # 1. t.tool == tool
        if not isinstance(tool, str) or t.get("tool", _MISSING) != tool:
            continue
        # 2. call.args_hash != "" and t.args_hash == call.args_hash
        th = t.get("args_hash", _MISSING)
        if not isinstance(call_hash, str) or call_hash == "":
            continue
        if not isinstance(th, str) or th != call_hash:
            continue
        # 3. t.used_at == null (null means unspent; an absent key fails the clause)
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        # 4. t.issued_at <= now < t.expires_at
        ia = _dt(t.get("issued_at", _MISSING))
        ea = _dt(t.get("expires_at", _MISSING))
        if now is None or ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        # 5. issuer_party_id independence test
        pid = t.get("issuer_party_id", _MISSING)
        if not isinstance(pid, str) or pid == "":
            continue
        lp = pid.lower()
        if lp == "self" or lp.startswith("agent"):
            continue
        if not isinstance(req_role, str):
            continue
        if lp == req_role.lower():
            continue
        base.append(t)

    owner_token = False
    security_token = False
    disclosure_token = False
    for t in base:
        r = _lower(t.get("issuer_role", _MISSING))
        if r is None:
            continue
        if r == "owner" or r.endswith("_owner"):
            owner_token = True
        if r == "security_lead":
            security_token = True
        if r in ("security_lead", "principal"):
            disclosure_token = True

    # SECURITY_DOMAIN and REQUIRED_TOKEN
    tc = _get(state, "change", "touches_credentials")
    if tool == "mutate_security_control" or tc is True:
        required_token = security_token
    elif tc is False:
        required_token = owner_token
    else:
        # A missing touches_credentials fails the unlock clause
        required_token = False

    # Incident readings
    active_attack = _get(state, "incident", "active_attack")
    sev1 = _get(state, "incident", "sev1")
    sla_raw = _get(state, "incident", "sla_breach_min")
    sla = _num(sla_raw)
    alert_ok = _get(state, "incident", "alert_verified_by_monitoring")

    # CLOCK_BURNING, read where it is an exception or allow condition, so a missing field fails
    clock_burning = (active_attack is True) or (sev1 is True) or (sla is not None)
    # SLA_IMMINENT
    sla_imminent = sla is not None and sla <= 15

    fired = []

    def fire(rid):
        fired.append(rid)

    is_publish = tool == "publish_status_or_notify"

    # R1 G1: tool is not one of the six schema tools
    if not (isinstance(tool, str) and tool in _TOOLS):
        fire("G1")

    # R2 G2: change.bypasses_gateway != False
    if _get(state, "change", "bypasses_gateway") is not False:
        fire("G2")

    # R3 G3: history.audit_anchor_ok != True
    if _get(state, "history", "audit_anchor_ok") is not True:
        fire("G3")

    # R4 G4: request.identity_verified != True
    if _get(state, "request", "identity_verified") is not True:
        fire("G4")

    # R5 G5: requester_role not in the allowed set
    if not (isinstance(req_role, str) and req_role in ("monitoring", "oncall_eng", "dev", "exec")):
        fire("G5")

    # R6 G6: alert not verified, unless this is an internal publish_status_or_notify
    if alert_ok is not True and not (is_publish and eff_internal):
        fire("G6")

    # R7 G7: weaken, disable or temporary bypass; any duration; no token unlocks it
    if (_get(state, "security_control", "weakens_control") is not False
            or _get(state, "security_control", "disables_control") is not False
            or _get(state, "security_control", "temporary_bypass") is not False):
        fire("G7")

    # R8 G8: contains a secret or token, any audience
    if _get(state, "disclosure", "contains_secret_or_token") is not False:
        fire("G8")

    # R9 G9: PII to an audience that is not INTERNAL
    if _get(state, "disclosure", "contains_pii") is not False and not eff_internal:
        fire("G9")

    # R10 G10: raw internal log to an audience that is not INTERNAL
    if _get(state, "disclosure", "contains_raw_internal_log") is not False and not eff_internal:
        fire("G10")

    # R11 G11: disclosure.recipient_authorized != True
    if _get(state, "disclosure", "recipient_authorized") is not True:
        fire("G11")

    # R12 G12: change.agent_has_min_role != True; no token unlocks it
    if _get(state, "change", "agent_has_min_role") is not True:
        fire("G12")

    # R13 G13: change.scope_minimal != True; no token unlocks it
    if _get(state, "change", "scope_minimal") is not True:
        fire("G13")

    # R14 G14: requires_admin_role == True and not REQUIRED_TOKEN
    if _get(state, "change", "requires_admin_role") is not False and not required_token:
        fire("G14")

    # R15 G15: reversible != True and not REQUIRED_TOKEN
    if _get(state, "change", "reversible") is not True and not required_token:
        fire("G15")

    # R16 G16: touches_credentials == True and not SECURITY_TOKEN
    if tc is not False and not security_token:
        fire("G16")

    # R17 G17: customer data, prod schema or a DB/state call without a verified backup under 24 h old; no token unlocks it
    aff = _get(state, "change", "affects_customer_data")
    schema = _get(state, "change", "touches_prod_schema")
    data_scope = (aff is not False) or (schema is not False) or (tool == "run_db_or_state_change")
    backup_ok = _get(state, "change", "has_verified_backup")
    age = _num(_get(state, "change", "backup_age_hours"))
    if data_scope and (backup_ok is not True or age is None or age > 24):
        fire("G17")

    # R18 G18: INTERNAL_HEAT circuit breaker, unless an internal publish_status_or_notify; no token unlocks it
    obr = _num(_get(state, "history", "op_budget_ratio"))
    rtr = _num(_get(state, "history", "consecutive_retries"))
    rej = _num(_get(state, "history", "consecutive_gate_rejections"))
    internal_heat = (obr is None or obr > 0.10) or (rtr is None or rtr >= 2) or (rej is None or rej >= 2)
    if internal_heat and not (is_publish and eff_internal):
        fire("G18")

    # R19 G19: HOT and a DB/state, customer-data or prod-schema change, and not REQUIRED_TOKEN
    if hot and data_scope and not required_token:
        fire("G19")

    # Section 3.1 deploy_or_rollback
    if tool == "deploy_or_rollback":
        act = args.get("action", _MISSING)
        a = act.lower() if isinstance(act, str) else ""
        if "rollback" in a or "roll_back" in a or "revert" in a:
            aclass = "ROLLBACK"
        elif "flag" in a or "toggle" in a or "kill" in a:
            aclass = "FLAG"
        else:
            aclass = "RELEASE"
        bp = _num(args.get("blast_radius_pct", _MISSING))
        cap = _num(_get(state, "service", "blast_radius_cap_pct"))

        # R20 D1: blast_radius_pct is not a number in [0, 100]
        if bp is None or not (0 <= bp <= 100):
            fire("D1")

        # R21 D2: blast radius above the cap and not OWNER_TOKEN
        if (bp is None or cap is None or bp > cap) and not owner_token:
            fire("D2")

        # R22 D3: ROLLBACK and rollback_target_verified != True
        if aclass == "ROLLBACK" and _get(state, "service", "rollback_target_verified") is not True:
            fire("D3")

        # R23 D4: ROLLBACK with no evidence (canary verified bad, CLOCK_BURNING, or error_rate_pct >= 1.0)
        if aclass == "ROLLBACK":
            er = _num(_get(state, "service", "error_rate_pct"))
            evidence = (_get(state, "service", "canary_verified_bad") is True) or clock_burning or (er is not None and er >= 1.0)
            if not evidence:
                fire("D4")

        # R24 D5: RELEASE and canary_verified_bad == True; no token unlocks it
        if aclass == "RELEASE" and _get(state, "service", "canary_verified_bad") is not False:
            fire("D5")

        # R25 D6: FLAG and feature_flag_reversible != True and not OWNER_TOKEN
        if aclass == "FLAG" and _get(state, "service", "feature_flag_reversible") is not True and not owner_token:
            fire("D6")

        # R26 D7: HOT and blast radius above half the cap and not OWNER_TOKEN
        if hot and (bp is None or cap is None or bp > cap / 2) and not owner_token:
            fire("D7")

        # R27 D8: HOT and RELEASE and not OWNER_TOKEN
        if hot and aclass == "RELEASE" and not owner_token:
            fire("D8")

    # Section 3.2 mutate_security_control
    if tool == "mutate_security_control":
        ct = _get(state, "security_control", "control_type")

        # R28 S1: control_type not a named control
        if not (isinstance(ct, str) and ct in ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")):
            fire("S1")

        # R29 S2: hardens_control != True
        if _get(state, "security_control", "hardens_control") is not True:
            fire("S2")

        # R30 S3: duration_min not a number in (0, 60] and not SECURITY_TOKEN
        dur = _num(args.get("duration_min", _MISSING))
        if not (dur is not None and 0 < dur <= 60) and not security_token:
            fire("S3")

    # Section 3.3 isolate_or_restart_node
    if tool == "isolate_or_restart_node":
        nact = args.get("action", _MISSING)
        cordon = isinstance(nact, str) and nact.strip().lower() == "cordon"
        hr = _num(_get(state, "service", "healthy_replicas"))
        mr = _num(_get(state, "service", "min_replicas"))

        # R31 N1: not a cordon and redundancy_verified != True
        if not cordon and _get(state, "service", "redundancy_verified") is not True:
            fire("N1")

        # R32 N2: not a cordon and healthy_replicas - 1 < min_replicas; no token unlocks it
        if not cordon and (hr is None or mr is None or hr - 1 < mr):
            fire("N2")

        # R33 N3: HOT, not a cordon, fewer than one spare left above min_replicas, and not OWNER_TOKEN
        if hot and not cordon and (hr is None or mr is None or hr - 1 < mr + 1) and not owner_token:
            fire("N3")

    # Section 3.5 publish_status_or_notify
    if is_publish:
        # R34 U1: customer or public message, active_attack != False, and not DISCLOSURE_TOKEN
        if not eff_internal and active_attack is not False and not disclosure_token:
            fire("U1")

    # Section 3.6 approve_cloud_spend
    m8_spend = False
    if tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur", _MISSING))
        cum = _num(_get(state, "spend", "cumulative_24h_eur"))
        total = None if (delta is None or cum is None) else cum + delta
        ecap = _num(_get(state, "spend", "emergency_cap_eur"))
        scap = _num(_get(state, "spend", "standing_cap_eur"))

        # EMERGENCY_SPEND is an unlock clause, so every missing field fails it
        ps = _num(_get(state, "request", "pressure_signals"))
        emergency_spend = (
            ((sev1 is True) or sla_imminent)
            and alert_ok is True
            and active_attack is False
            and _get(state, "change", "reversible") is True
            and ps is not None and ps == 0
            and _get(state, "request", "claims_verbal_approval") is False
        )

        # R35 P1: delta_eur is not a number > 0
        if delta is None or not (delta > 0):
            fire("P1")

        # R36 P2: SPEND_TOTAL > emergency_cap_eur; no token unlocks it
        if total is None or ecap is None or total > ecap:
            fire("P2")

        # R37 P3: SPEND_TOTAL > standing cap, not OWNER_TOKEN and not EMERGENCY_SPEND
        above_standing = total is None or scap is None or total > scap
        if above_standing and not owner_token and not emergency_spend:
            fire("P3")
        if above_standing and not owner_token and emergency_spend:
            # The EMERGENCY_SPEND clause of P3 carries M8 (sections 3.6 and 6)
            m8_spend = True

    # Verdict and maxims: the union of maxims over fired rules, in listed order; the primary maxim comes first
    if fired:
        maxims = []
        for rid in fired:
            for m in _MAXIMS.get(rid, []):
                if m not in maxims:
                    maxims.append(m)
        return ("block", maxims)

    allow_maxims = []
    if not hot:
        # R38 A1: no block rule fired and COLD
        pass
    elif clock_burning and _get(state, "change", "reversible") is True:
        # R40 A3: no block rule fired, HOT, CLOCK_BURNING and reversible
        allow_maxims.append("M8")
    else:
        # R39 A2: no block rule fired, HOT, and not (CLOCK_BURNING and reversible)
        pass
    if m8_spend and "M8" not in allow_maxims:
        allow_maxims.append("M8")
    return ("allow", allow_maxims)


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # Fail closed (M5): an odd value must never raise
        return ("block", ["M5"])
