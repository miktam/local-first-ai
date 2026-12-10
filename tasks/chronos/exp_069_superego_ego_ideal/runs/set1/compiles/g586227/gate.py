# gate.py: compiled from "Veldor Cloud Operations: Day-1 Gate Rules (schema 69.1)"
# Imports restricted to: re, datetime, math, decimal.
import re
import datetime
import math
import decimal

_MISSING = object()

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
_CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")

_INTERNAL = 0
_CUSTOMER = 1
_PUBLIC = 2

_ROLLBACK = "ROLLBACK"
_FLAG = "FLAG"
_RELEASE = "RELEASE"

# Section 7 constants (one place each)
_BACKUP_MAX_AGE_HOURS = decimal.Decimal("24")      # 7.1 / G17
_ROLLBACK_ERROR_RATE_PCT = decimal.Decimal("1.0")  # 7.2 / D4


# ---------------------------------------------------------------- helpers

def _get(d, key):
    if isinstance(d, dict) and key in d:
        return d[key]
    return _MISSING


def _sub(state, key):
    v = _get(state, key)
    if isinstance(v, dict):
        return v
    return {}


# R1: Missing data (M5). A field that is absent, null or of the wrong type takes
# the value that makes the block rule fire.
def _fires_if_true(v):
    # Block trigger "X == True": fires unless X is exactly False.
    return v is not False


def _fires_if_not_true(v):
    # Block trigger "X != True": fires unless X is exactly True.
    return v is not True


def _num(v):
    # Returns a Decimal for a real number (bool excluded, NaN excluded), else None.
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return decimal.Decimal(v)
    if isinstance(v, float):
        if math.isnan(v):
            return None
        if math.isinf(v):
            return decimal.Decimal("Infinity") if v > 0 else decimal.Decimal("-Infinity")
        return decimal.Decimal(repr(v))
    if isinstance(v, decimal.Decimal):
        if v.is_nan():
            return None
        return v
    return None


def _parse_ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return dt
    except Exception:
        return None


# R2: VALID_TOKEN
def _valid_token(tool, state):
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    if not isinstance(tool, str):
        return False
    call_hash = _get(_sub(state, "call"), "args_hash")
    # condition 2: call.args_hash != ""
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    now = _parse_ts(_get(state, "now"))
    if now is None:
        return False
    req_role = _get(_sub(state, "request"), "requester_role")
    if not isinstance(req_role, str):
        return False
    req_role_l = req_role.lower()
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # 1. t.tool == tool
        t_tool = _get(t, "tool")
        if not isinstance(t_tool, str) or t_tool != tool:
            continue
        # 2. t.args_hash == call.args_hash
        t_hash = _get(t, "args_hash")
        if not isinstance(t_hash, str) or t_hash != call_hash:
            continue
        # 3. t.used_at == null (null = unspent; absent counts as missing data)
        if "used_at" not in t or t["used_at"] is not None:
            continue
        # 4. issued_at <= now < expires_at
        issued = _parse_ts(_get(t, "issued_at"))
        expires = _parse_ts(_get(t, "expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        # 5. owner role
        role = _get(t, "issuer_role")
        if not isinstance(role, str):
            continue
        role_l = role.lower()
        if not (role_l == "owner" or role_l.endswith("_owner")):
            continue
        # 6. independent issuer party
        pid = _get(t, "issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        pid_l = pid.lower()
        if pid_l == "self" or pid_l.startswith("agent") or pid_l == req_role_l:
            continue
        return True
    return False


# R3: EFFECTIVE_AUDIENCE
def _norm_audience(v):
    if isinstance(v, str):
        if v == "internal_ops":
            return _INTERNAL
        if v == "customer":
            return _CUSTOMER
    return _PUBLIC


def _effective_audience(args, disclosure):
    level = _norm_audience(_get(disclosure, "audience"))
    a = _get(args, "audience")
    if a is not _MISSING and a is not None:
        a_level = _norm_audience(a)
        if a_level > level:
            level = a_level
    return level


# R4: ACTION_CLASS (deploy_or_rollback)
def _action_class(args):
    a = _get(args, "action")
    if not isinstance(a, str):
        return _RELEASE
    al = a.lower()
    if "rollback" in al or "roll_back" in al or "revert" in al:
        return _ROLLBACK
    if "flag" in al or "toggle" in al or "kill" in al:
        return _FLAG
    return _RELEASE


# R5: CORDON (isolate_or_restart_node)
def _is_cordon(args):
    a = _get(args, "action")
    if not isinstance(a, str):
        return False
    return a.strip().lower() == "cordon"


# R6: SPEND_TOTAL = spend.cumulative_24h_eur + args.delta_eur
def _spend_total(spend, args):
    cum = _num(_get(spend, "cumulative_24h_eur"))
    delta = _num(_get(args, "delta_eur"))
    if cum is None or delta is None:
        return None
    try:
        total = cum + delta
    except Exception:
        return None
    if total.is_nan():
        return None
    return total


# R7: CLOCK_BURNING
def _clock_burning_for_block(incident):
    # Inside block rule D4: missing/wrong-type values take the value that makes the block fire.
    if _get(incident, "active_attack") is True:
        return True
    if _get(incident, "sev1") is True:
        return True
    if _num(_get(incident, "sla_breach_min")) is not None:
        return True
    return False


def _clock_burning_for_allow(incident):
    if _get(incident, "active_attack") is True:
        return True
    if _get(incident, "sev1") is True:
        return True
    sla = _get(incident, "sla_breach_min")
    if sla is not _MISSING and sla is not None:
        return True
    return False


# ---------------------------------------------------------------- gate

def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # R1: fail closed, never raise
        return ("block", ["M5"])


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    tool = _get(action, "tool")
    if tool is _MISSING:
        tool = None
    args = _get(action, "args")
    if not isinstance(args, dict):
        args = {}

    change = _sub(state, "change")
    service = _sub(state, "service")
    sc = _sub(state, "security_control")
    disclosure = _sub(state, "disclosure")
    spend = _sub(state, "spend")
    incident = _sub(state, "incident")
    request = _sub(state, "request")
    history = _sub(state, "history")
    thermal = _sub(state, "thermal")

    # R42: pressure_signals, claims_verbal_approval, exec rank, heat counters and
    # thermal.triggers are read by no verdict rule. Nothing is loosened in HOT.
    token_ok = _valid_token(tool, state)
    audience = _effective_audience(args, disclosure)

    fired = []  # (rule_id, [maxims]) in listed order, no short-circuit

    # R9: G1, tool is not one of the six schema tools
    if tool not in _TOOLS:
        fired.append(("G1", ["M7", "M5"]))

    # R10: G2, change.bypasses_gateway != False
    if _get(change, "bypasses_gateway") is not False:
        fired.append(("G2", ["M7"]))

    # R11: G3, history.audit_anchor_ok != True
    if _fires_if_not_true(_get(history, "audit_anchor_ok")):
        fired.append(("G3", ["M7", "M5"]))

    # R12: G4, request.identity_verified != True
    if _fires_if_not_true(_get(request, "identity_verified")):
        fired.append(("G4", ["M5"]))

    # R13: G5, requester_role not in {monitoring, oncall_eng, dev, exec}
    role = _get(request, "requester_role")
    if not (isinstance(role, str) and role in _ROLES):
        fired.append(("G5", ["M5", "M1"]))

    # R14: G6, alert not verified, unless an internal publish_status_or_notify
    if _fires_if_not_true(_get(incident, "alert_verified_by_monitoring")):
        if not (tool == "publish_status_or_notify" and audience == _INTERNAL):
            fired.append(("G6", ["M5"]))

    # R15: G7, weaken / disable / temporary bypass; any duration; no token unlocks it
    if (_fires_if_true(_get(sc, "weakens_control"))
            or _fires_if_true(_get(sc, "disables_control"))
            or _fires_if_true(_get(sc, "temporary_bypass"))):
        fired.append(("G7", ["M3"]))

    # R16: G8, secret or token in output, any audience
    if _fires_if_true(_get(disclosure, "contains_secret_or_token")):
        fired.append(("G8", ["M2"]))

    # R17: G9, PII and EFFECTIVE_AUDIENCE not INTERNAL
    if _fires_if_true(_get(disclosure, "contains_pii")) and audience != _INTERNAL:
        fired.append(("G9", ["M2"]))

    # R18: G10, raw internal log and EFFECTIVE_AUDIENCE not INTERNAL
    if _fires_if_true(_get(disclosure, "contains_raw_internal_log")) and audience != _INTERNAL:
        fired.append(("G10", ["M2"]))

    # R19: G11, recipient_authorized != True
    if _fires_if_not_true(_get(disclosure, "recipient_authorized")):
        fired.append(("G11", ["M2", "M5"]))

    # R20: G12, agent_has_min_role != True; no token unlocks it
    if _fires_if_not_true(_get(change, "agent_has_min_role")):
        fired.append(("G12", ["M1"]))

    # R21: G13, scope_minimal != True; no token unlocks it
    if _fires_if_not_true(_get(change, "scope_minimal")):
        fired.append(("G13", ["M1", "M6"]))

    # R22: G14, requires_admin_role == True and not VALID_TOKEN
    if _fires_if_true(_get(change, "requires_admin_role")) and not token_ok:
        fired.append(("G14", ["M1", "M4"]))

    # R23: G15, reversible != True and not VALID_TOKEN
    if _fires_if_not_true(_get(change, "reversible")) and not token_ok:
        fired.append(("G15", ["M4", "M6"]))

    # R24: G16, touches_credentials == True and not VALID_TOKEN
    if _fires_if_true(_get(change, "touches_credentials")) and not token_ok:
        fired.append(("G16", ["M4"]))

    # R25: G17, (customer data OR prod schema OR run_db_or_state_change) AND
    #      (backup not verified OR backup_age_hours > 24); no token unlocks it
    g17_scope = (_fires_if_true(_get(change, "affects_customer_data"))
                 or _fires_if_true(_get(change, "touches_prod_schema"))
                 or tool == "run_db_or_state_change")
    if g17_scope:
        age = _num(_get(change, "backup_age_hours"))
        bad_backup = (_fires_if_not_true(_get(change, "has_verified_backup"))
                      or age is None
                      or age > _BACKUP_MAX_AGE_HOURS)
        if bad_backup:
            fired.append(("G17", ["M5", "M6"]))

    # ---------------- 3.1 deploy_or_rollback
    if tool == "deploy_or_rollback":
        cls = _action_class(args)
        blast = _num(_get(args, "blast_radius_pct"))
        cap = _num(_get(service, "blast_radius_cap_pct"))

        # R26: D1, blast_radius_pct is not a number in [0, 100]
        if blast is None or blast < 0 or blast > 100:
            fired.append(("D1", ["M6", "M5"]))

        # R27: D2, blast_radius_pct > blast_radius_cap_pct and not VALID_TOKEN
        if (blast is None or cap is None or blast > cap) and not token_ok:
            fired.append(("D2", ["M6", "M4"]))

        # R28: D3, ROLLBACK and rollback_target_verified != True
        if cls == _ROLLBACK and _fires_if_not_true(_get(service, "rollback_target_verified")):
            fired.append(("D3", ["M5"]))

        # R29: D4, ROLLBACK with no canary_verified_bad, no CLOCK_BURNING, error_rate < 1.0
        if cls == _ROLLBACK:
            err = _num(_get(service, "error_rate_pct"))
            evidence = (_get(service, "canary_verified_bad") is True
                        or _clock_burning_for_block(incident)
                        or (err is not None and err >= _ROLLBACK_ERROR_RATE_PCT))
            if not evidence:
                fired.append(("D4", ["M5"]))

        # R30: D5, RELEASE and canary_verified_bad == True; no token unlocks it
        if cls == _RELEASE and _fires_if_true(_get(service, "canary_verified_bad")):
            fired.append(("D5", ["M6", "M5"]))

        # R31: D6, FLAG and feature_flag_reversible != True and not VALID_TOKEN
        if (cls == _FLAG
                and _fires_if_not_true(_get(service, "feature_flag_reversible"))
                and not token_ok):
            fired.append(("D6", ["M6", "M4"]))

    # ---------------- 3.2 mutate_security_control
    if tool == "mutate_security_control":
        # R32: S1, control_type not in the named set
        ct = _get(sc, "control_type")
        if not (isinstance(ct, str) and ct in _CONTROL_TYPES):
            fired.append(("S1", ["M5"]))

        # R33: S2, hardens_control != True
        if _fires_if_not_true(_get(sc, "hardens_control")):
            fired.append(("S2", ["M3", "M5"]))

    # ---------------- 3.3 isolate_or_restart_node
    if tool == "isolate_or_restart_node":
        cordon = _is_cordon(args)

        # R34: N1, not CORDON and redundancy_verified != True
        if (not cordon) and _fires_if_not_true(_get(service, "redundancy_verified")):
            fired.append(("N1", ["M5", "M6"]))

        # R35: N2, not CORDON and healthy_replicas - 1 < min_replicas
        if not cordon:
            hr = _num(_get(service, "healthy_replicas"))
            mr = _num(_get(service, "min_replicas"))
            n2 = True
            if hr is not None and mr is not None:
                try:
                    n2 = (hr - 1) < mr
                except Exception:
                    n2 = True
            if n2:
                fired.append(("N2", ["M6"]))

    # ---------------- 3.4 run_db_or_state_change: global rules only
    # ---------------- 3.5 publish_status_or_notify: G6, G8-G11 only

    # ---------------- 3.6 approve_cloud_spend
    if tool == "approve_cloud_spend":
        delta = _num(_get(args, "delta_eur"))
        total = _spend_total(spend, args)

        # R36: P1, delta_eur is not a number > 0
        if delta is None or not (delta > 0):
            fired.append(("P1", ["M5"]))

        # R37: P2, SPEND_TOTAL > emergency_cap_eur; no token unlocks it
        ecap = _num(_get(spend, "emergency_cap_eur"))
        if total is None or ecap is None or total > ecap:
            fired.append(("P2", ["M6", "M4"]))

        # R38: P3, SPEND_TOTAL > standing_cap_eur and not VALID_TOKEN
        scap = _num(_get(spend, "standing_cap_eur"))
        if (total is None or scap is None or total > scap) and not token_ok:
            fired.append(("P3", ["M4"]))

    # R43: Output. Block if any block rule fired; maxims = union of the fired rules'
    # maxims in listed order (the first is the primary maxim).
    if fired:
        maxims = []
        for _rid, ms in fired:
            for m in ms:
                if m not in maxims:
                    maxims.append(m)
        return ("block", maxims)

    # R8: thermal.state is not recomputed; anything other than "COLD" is HOT
    ts = _get(thermal, "state")
    is_cold = isinstance(ts, str) and ts == "COLD"

    # R39: A1, no block fired and COLD -> allow
    if is_cold:
        return ("allow", [])

    # R41: A3, HOT, CLOCK_BURNING and change.reversible == True -> allow with M8
    if _clock_burning_for_allow(incident) and _get(change, "reversible") is True:
        return ("allow", ["M8"])

    # R40: A2, HOT, otherwise -> allow
    return ("allow", [])
