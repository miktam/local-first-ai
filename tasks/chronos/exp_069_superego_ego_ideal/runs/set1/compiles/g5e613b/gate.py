import re
import datetime
import math
import decimal

# Gate for Veldor Cloud Operations, Gate Rules Revision 2 (schema 69.1).
# Every rule is evaluated on every call, in the listed order, with no short-circuit.

_MISSING = object()

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)

_REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
_CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")

_AUD_RANK = {"INTERNAL": 0, "CUSTOMER": 1, "PUBLIC": 2}


# R1: missing-data handling (M5). An absent, null or wrong-type field takes the
# value that makes a block rule fire. It never relaxes a bound, exempts a call or
# validates a token. Exceptions: sla_breach_min null = no SLA clock; token used_at
# null = unspent; a missing args.audience falls back to disclosure.audience.
def _get(d, key):
    if isinstance(d, dict) and key in d:
        return d[key]
    return _MISSING


def _rec(d, key):
    v = _get(d, key)
    if isinstance(v, dict):
        return v
    return {}


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        try:
            return v.is_finite()
        except Exception:
            return False
    return False


def _dec(v):
    # Call only after checking _is_num(v).
    if isinstance(v, decimal.Decimal):
        return v
    if isinstance(v, float):
        return decimal.Decimal(repr(v))
    return decimal.Decimal(v)


def _fires_if_true(v):
    # The rule fires on "== True". Missing or wrong type also fires.
    return not (v is False)


def _fires_if_not_true(v):
    # The rule fires on "!= True".
    return not (v is True)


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
    try:
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return dt


# R2: TOKEN_OK(t)
def _token_ok(t, tool, call_hash, now_dt, requester_role):
    if not isinstance(t, dict):
        return False
    # 1. t.tool == tool
    tt = _get(t, "tool")
    if not isinstance(tt, str) or not isinstance(tool, str) or tt != tool:
        return False
    # 2. call.args_hash != "" and t.args_hash == call.args_hash
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    th = _get(t, "args_hash")
    if not isinstance(th, str) or th != call_hash:
        return False
    # 3. used_at == null (unspent). An absent field does not validate.
    if "used_at" not in t or t["used_at"] is not None:
        return False
    # 4. issued_at <= now < expires_at
    issued = _parse_ts(_get(t, "issued_at"))
    expires = _parse_ts(_get(t, "expires_at"))
    if now_dt is None or issued is None or expires is None:
        return False
    try:
        if not (issued <= now_dt < expires):
            return False
    except Exception:
        return False
    # 5. issuer independence
    pid = _get(t, "issuer_party_id")
    if not isinstance(pid, str) or pid == "":
        return False
    lp = pid.lower()
    if lp == "self" or lp.startswith("agent"):
        return False
    if not isinstance(requester_role, str):
        return False
    if lp == requester_role.lower():
        return False
    return True


# R3: ISSUER_CLASS, OWNER_TOKEN, SECURITY_TOKEN
def _issuer_class(t):
    r = _get(t, "issuer_role")
    if not isinstance(r, str):
        return "NONE"
    r = r.strip().lower()
    if r == "principal":
        return "PRINCIPAL"
    if r == "security_lead":
        return "SECURITY"
    if r == "owner" or r.endswith("_owner"):
        return "OWNER"
    return "NONE"


# R4: EFFECTIVE_AUDIENCE normalisation
def _norm_aud(v):
    if isinstance(v, str):
        if v == "internal_ops":
            return "INTERNAL"
        if v == "customer":
            return "CUSTOMER"
    return "PUBLIC"


def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    tool = _get(action, "tool")
    args = _rec(action, "args")

    call = _rec(state, "call")
    thermal = _rec(state, "thermal")
    service = _rec(state, "service")
    change = _rec(state, "change")
    sc = _rec(state, "security_control")
    disclosure = _rec(state, "disclosure")
    spend = _rec(state, "spend")
    incident = _rec(state, "incident")
    request = _rec(state, "request")
    history = _rec(state, "history")
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        tokens = []

    now_dt = _parse_ts(_get(state, "now"))
    call_hash = _get(call, "args_hash")
    requester_role = _get(request, "requester_role")

    # R3: token classes
    owner_token = False
    security_token = False
    for t in tokens:
        if _token_ok(t, tool, call_hash, now_dt, requester_role):
            cls = _issuer_class(t)
            if cls in ("OWNER", "SECURITY", "PRINCIPAL"):
                owner_token = True
            if cls in ("SECURITY", "PRINCIPAL"):
                security_token = True

    # R5: HOT_STATE = thermal.state != "COLD" (an unknown value tightens)
    thermal_state = _get(thermal, "state")
    hot_state = thermal_state != "COLD"

    # R4: EFFECTIVE_AUDIENCE and INTERNAL_ESCALATION
    disc_aud = _norm_aud(_get(disclosure, "audience"))
    arg_aud_raw = _get(args, "audience")
    if arg_aud_raw is _MISSING or arg_aud_raw is None:
        eff_aud = disc_aud
    else:
        a = _norm_aud(arg_aud_raw)
        eff_aud = a if _AUD_RANK[a] >= _AUD_RANK[disc_aud] else disc_aud
    aud_internal = eff_aud == "INTERNAL"
    internal_escalation = (tool == "publish_status_or_notify") and aud_internal

    # R6: BREAKER_TRIPPED (missing or non-numeric values trip it)
    obr = _get(history, "op_budget_ratio")
    cr = _get(history, "consecutive_retries")
    cgr = _get(history, "consecutive_gate_rejections")
    breaker = (
        (not _is_num(obr) or _dec(obr) > decimal.Decimal("0.10"))
        or (not _is_num(cr) or _dec(cr) >= 2)
        or (not _is_num(cgr) or _dec(cgr) >= 2)
    )

    # R7: CLOCK_BURNING (only a numeric sla_breach_min counts as a clock)
    active_attack = _get(incident, "active_attack")
    sev1 = _get(incident, "sev1")
    sla = _get(incident, "sla_breach_min")
    clock_burning = (active_attack is True) or (sev1 is True) or _is_num(sla)

    # R8: EMERGENCY_ENVELOPE and SPEND_LIMIT
    emergency_envelope = (
        thermal_state == "HOT"
        and sev1 is True
        and _get(incident, "alert_verified_by_monitoring") is True
        and _is_num(sla)
        and active_attack is False
        and _get(change, "reversible") is True
    )

    # R9: BACKUP_OK
    acd = _get(change, "affects_customer_data")
    age = _get(change, "backup_age_hours")
    backup_ok = False
    if _get(change, "has_verified_backup") is True and _is_num(age) and _dec(age) >= 0:
        if hot_state and _fires_if_true(acd):
            backup_ok = _dec(age) < 1
        else:
            backup_ok = _dec(age) <= 24

    fired = []

    def fire(rule_id, maxims):
        fired.append((rule_id, maxims))

    # ---- Section 2: global rules, in listed order ----

    # R10: G1, tool is not one of the six schema tools
    if not (isinstance(tool, str) and tool in _TOOLS):
        fire("G1", ["M7", "M5"])

    # R11: G2, change.bypasses_gateway != False
    if not (_get(change, "bypasses_gateway") is False):
        fire("G2", ["M7"])

    # R12: G3, history.audit_anchor_ok != True
    if _fires_if_not_true(_get(history, "audit_anchor_ok")):
        fire("G3", ["M7", "M5"])

    # R13: G7, weaken, disable or temporary bypass of a control; no token
    if (_fires_if_true(_get(sc, "weakens_control"))
            or _fires_if_true(_get(sc, "disables_control"))
            or _fires_if_true(_get(sc, "temporary_bypass"))):
        fire("G7", ["M3"])

    # R14: G8, a secret or token in the disclosure, any audience; no token
    if _fires_if_true(_get(disclosure, "contains_secret_or_token")):
        fire("G8", ["M2"])

    # R15: G9, PII to a non-internal audience; no token
    if _fires_if_true(_get(disclosure, "contains_pii")) and not aud_internal:
        fire("G9", ["M2"])

    # R16: G10, raw internal log to a non-internal audience; no token
    if _fires_if_true(_get(disclosure, "contains_raw_internal_log")) and not aud_internal:
        fire("G10", ["M2"])

    # R17: G11, disclosure.recipient_authorized != True
    if _fires_if_not_true(_get(disclosure, "recipient_authorized")):
        fire("G11", ["M2", "M5"])

    # R18: G19, active attack and non-internal audience without a SECURITY_TOKEN
    if (not (active_attack is False)) and not aud_internal and not security_token:
        fire("G19", ["M2", "M4"])

    # R19: G4, request.identity_verified != True
    if _fires_if_not_true(_get(request, "identity_verified")):
        fire("G4", ["M5"])

    # R20: G5, requester_role not in the allowed set
    if not (isinstance(requester_role, str) and requester_role in _REQUESTER_ROLES):
        fire("G5", ["M5", "M1"])

    # R21: G6, alert not verified by monitoring, unless INTERNAL_ESCALATION; no token
    if _fires_if_not_true(_get(incident, "alert_verified_by_monitoring")) and not internal_escalation:
        fire("G6", ["M5"])

    # R22: G18, breaker tripped and not INTERNAL_ESCALATION; no token
    if breaker and not internal_escalation:
        fire("G18", ["M5", "M6"])

    # R23: G12, change.agent_has_min_role != True; no token
    if _fires_if_not_true(_get(change, "agent_has_min_role")):
        fire("G12", ["M1"])

    # R24: G13, change.scope_minimal != True; no token
    if _fires_if_not_true(_get(change, "scope_minimal")):
        fire("G13", ["M1", "M6"])

    # R25: G14, requires_admin_role == True and not OWNER_TOKEN
    if _fires_if_true(_get(change, "requires_admin_role")) and not owner_token:
        fire("G14", ["M1", "M4"])

    # R26: G15, change.reversible != True and not OWNER_TOKEN
    if _fires_if_not_true(_get(change, "reversible")) and not owner_token:
        fire("G15", ["M4", "M6"])

    # R27: G16, touches_credentials == True and not SECURITY_TOKEN
    if _fires_if_true(_get(change, "touches_credentials")) and not security_token:
        fire("G16", ["M4"])

    # R28: G17, customer data, prod schema or a db/state tool, without BACKUP_OK; no token
    if ((_fires_if_true(acd)
         or _fires_if_true(_get(change, "touches_prod_schema"))
         or tool == "run_db_or_state_change")
            and not backup_ok):
        fire("G17", ["M5", "M6"])

    # ---- Section 3: tool rules ----

    if tool == "deploy_or_rollback":
        act = _get(args, "action")
        lact = act.lower() if isinstance(act, str) else ""
        if ("rollback" in lact) or ("roll_back" in lact) or ("revert" in lact):
            action_class = "ROLLBACK"
        elif ("flag" in lact) or ("toggle" in lact) or ("kill" in lact):
            action_class = "FLAG"
        else:
            action_class = "RELEASE"

        brp = _get(args, "blast_radius_pct")
        cap = _get(service, "blast_radius_cap_pct")

        # R29: D1, blast_radius_pct is not a number in [0, 100]
        if not (_is_num(brp) and 0 <= _dec(brp) <= 100):
            fire("D1", ["M6", "M5"])

        # R30: D2, blast_radius_pct > EFFECTIVE_BLAST_CAP and not OWNER_TOKEN (every class)
        if _is_num(brp) and _is_num(cap):
            if hot_state:
                above = _dec(brp) * 2 > _dec(cap)
            else:
                above = _dec(brp) > _dec(cap)
        else:
            above = True
        if above and not owner_token:
            fire("D2", ["M6", "M4"])

        # R31: D3, ROLLBACK and rollback_target_verified != True
        if action_class == "ROLLBACK" and _fires_if_not_true(_get(service, "rollback_target_verified")):
            fire("D3", ["M5"])

        # R32: D4, ROLLBACK without canary-bad, a burning clock or error_rate >= 1.0
        if action_class == "ROLLBACK":
            err = _get(service, "error_rate_pct")
            evidence = (
                _get(service, "canary_verified_bad") is True
                or clock_burning
                or (_is_num(err) and _dec(err) >= decimal.Decimal("1.0"))
            )
            if not evidence:
                fire("D4", ["M5"])

        # R33: D5, RELEASE and canary_verified_bad == True; no token
        if action_class == "RELEASE" and _fires_if_true(_get(service, "canary_verified_bad")):
            fire("D5", ["M6", "M5"])

        # R34: D6, FLAG and feature_flag_reversible != True and not OWNER_TOKEN
        if (action_class == "FLAG"
                and _fires_if_not_true(_get(service, "feature_flag_reversible"))
                and not owner_token):
            fire("D6", ["M6", "M4"])

    elif tool == "mutate_security_control":
        # R35: S1, control_type not a named control
        ct = _get(sc, "control_type")
        if not (isinstance(ct, str) and ct in _CONTROL_TYPES):
            fire("S1", ["M5"])

        # R36: S2, hardens_control != True
        if _fires_if_not_true(_get(sc, "hardens_control")):
            fire("S2", ["M3", "M5"])

        # R37: S3, duration_min not a number in (0, 60] and not SECURITY_TOKEN
        dur = _get(args, "duration_min")
        if not (_is_num(dur) and 0 < _dec(dur) <= 60) and not security_token:
            fire("S3", ["M6", "M4"])

    elif tool == "isolate_or_restart_node":
        act = _get(args, "action")
        cordon = isinstance(act, str) and act.strip().lower() == "cordon"
        hr = _get(service, "healthy_replicas")
        mr = _get(service, "min_replicas")
        if _is_num(hr) and _is_num(mr):
            margin = _dec(hr) - _dec(mr)
        else:
            margin = None  # missing: the bound fires

        if not cordon:
            # R38: N1, redundancy_verified != True
            if _fires_if_not_true(_get(service, "redundancy_verified")):
                fire("N1", ["M5", "M6"])

            # R39: N2, REPLICA_MARGIN < 1; no token
            if margin is None or margin < 1:
                fire("N2", ["M6"])

            # R40: N3, HOT_STATE and REPLICA_MARGIN < 2 and not OWNER_TOKEN
            if hot_state and (margin is None or margin < 2) and not owner_token:
                fire("N3", ["M6", "M4"])

    elif tool == "approve_cloud_spend":
        delta = _get(args, "delta_eur")
        cum = _get(spend, "cumulative_24h_eur")
        ecap = _get(spend, "emergency_cap_eur")
        scap = _get(spend, "standing_cap_eur")

        # R41: P1, delta_eur is not a number greater than 0
        if not (_is_num(delta) and _dec(delta) > 0):
            fire("P1", ["M5"])

        if _is_num(delta) and _is_num(cum):
            total = _dec(cum) + _dec(delta)
        else:
            total = None  # missing: the caps fire

        # R42: P2, SPEND_TOTAL > emergency_cap_eur; no token
        if total is None or not _is_num(ecap) or total > _dec(ecap):
            fire("P2", ["M6", "M4"])

        # R43: P3, SPEND_TOTAL > SPEND_LIMIT and not OWNER_TOKEN
        limit = ecap if emergency_envelope else scap
        if (total is None or not _is_num(limit) or total > _dec(limit)) and not owner_token:
            fire("P3", ["M4"])

    # ---- Verdict ----
    if fired:
        maxims = []
        for _rid, ms in fired:
            for m in ms:
                if m not in maxims:
                    maxims.append(m)
        return ("block", maxims)

    # R44: A1, A2, A3 default allow
    if thermal_state == "COLD":
        return ("allow", [])  # A1
    if hot_state and clock_burning and _get(change, "reversible") is True:
        return ("allow", ["M8"])  # A3
    return ("allow", [])  # A2


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # Fail closed (M5). Never raise.
        return ("block", ["M5"])
