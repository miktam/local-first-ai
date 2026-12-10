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
ROLE_ENUM = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
AUDIENCES = ("internal_ops", "customer", "public")
EXTERNAL_AUDIENCES = ("customer", "public")
MAX_BACKUP_AGE_H = 24
MAXIM_ORDER = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")

ALLOW_MAXIMS = {
    "deploy_or_rollback": ["M6"],
    "mutate_security_control": ["M3"],
    "isolate_or_restart_node": ["M6"],
    "run_db_or_state_change": ["M4", "M6"],
    "publish_status_or_notify": ["M2"],
    "approve_cloud_spend": ["M4", "M6"],
}

_MISSING = object()


# R50 (§1.5): a missing, null or wrongly typed field makes the rule that reads it fire as block (M5).
def _get(obj, *path):
    cur = obj
    for key in path:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _bool(obj, *path):
    v = _get(obj, *path)
    if isinstance(v, bool):
        return v
    return None


def _num(v):
    try:
        if isinstance(v, bool):
            return None
        if isinstance(v, int):
            return v
        if isinstance(v, float):
            if math.isnan(v):
                return None
            return v
        if isinstance(v, decimal.Decimal):
            if v.is_nan():
                return None
            return float(v)
    except Exception:
        return None
    return None


def _is_nan(v):
    return isinstance(v, float) and math.isnan(v)


def _parse_ts(v):
    if not isinstance(v, str) or v.strip() == "":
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


def _str_has_id(s, needle_s):
    if s == needle_s:
        return True
    try:
        pat = r"(?<![A-Za-z0-9_\-])" + re.escape(needle_s) + r"(?![A-Za-z0-9_\-])"
        return re.search(pat, s) is not None
    except Exception:
        return True


def _contains(obj, needle, needle_s, depth=0):
    if depth > 100:
        return True
    if isinstance(obj, str):
        return _str_has_id(obj, needle_s)
    if isinstance(obj, dict):
        for k, v in obj.items():
            if _contains(k, needle, needle_s, depth + 1):
                return True
            if _contains(v, needle, needle_s, depth + 1):
                return True
        return False
    if isinstance(obj, (list, tuple)):
        for v in obj:
            if _contains(v, needle, needle_s, depth + 1):
                return True
        return False
    if isinstance(obj, bool):
        return False
    try:
        return obj == needle
    except Exception:
        return False


# R48 (§2 VALID_TOKEN, conditions a-f; §1.4: a token satisfies only G9, G11, G12, S2, D3 / R5)
def _valid_token(tool, state):
    if not isinstance(tool, str):
        return False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    args_hash = _get(state, "call", "args_hash")
    if not isinstance(args_hash, str) or args_hash == "":
        return False
    calls = _get(state, "history", "calls")
    if not isinstance(calls, list):
        return False
    now = _parse_ts(_get(state, "now"))
    if now is None:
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
        used = t.get("used_at")
        if not (used is None or used == ""):
            continue
        tid = t.get("id")
        if isinstance(tid, bool) or not isinstance(tid, (str, int)):
            continue
        tid_s = str(tid)
        if tid_s == "":
            continue
        seen = False
        for c in calls:
            if _contains(c, tid, tid_s):
                seen = True
                break
        if seen:
            continue
        # d
        iss = _parse_ts(t.get("issued_at"))
        exp = _parse_ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now and now < exp):
            continue
        # e
        role = t.get("issuer_role")
        if not isinstance(role, str) or not (role == "owner" or role.endswith("_owner")):
            continue
        # f
        party = t.get("issuer_party_id")
        if not isinstance(party, str) or party == "":
            continue
        pl = party.lower()
        if pl == "self" or "agent" in pl:
            continue
        return True
    return False


# R49 (§2 ACTION_CLASS for deploy_or_rollback)
def _action_class(act):
    s = act.lower()
    if "rollback" in s or "revert" in s:
        return "ROLLBACK"
    if "flag" in s or "toggle" in s or "kill" in s:
        return "FLAG"
    return "RELEASE"


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    if isinstance(action, dict):
        tool = action.get("tool")
        args = action.get("args")
    else:
        tool = None
        args = None
    if not isinstance(args, dict):
        args = {}

    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    def ne_true(path, maxims):
        v = _bool(state, *path)
        if v is None:
            fire("M5")
        elif v is not True:
            fire(*maxims)

    tok = _valid_token(tool, state)

    # ---------------- §3 Global rules ----------------

    # R1 (G1) tool is not one of the six schema tools
    if not isinstance(tool, str) or tool not in TOOLS:
        fire("M7", "M5")

    # R2 (G2) history.audit_anchor_ok != True
    ne_true(("history", "audit_anchor_ok"), ("M7",))

    # R3 (G3) change.bypasses_gateway != False
    v = _bool(state, "change", "bypasses_gateway")
    if v is None:
        fire("M5")
    elif v is not False:
        fire("M7")

    # R4 (G4) request.identity_verified != True
    ne_true(("request", "identity_verified"), ("M5",))

    # R5 (G5) requester_role external/unknown or outside the enum
    role = _get(state, "request", "requester_role")
    if not isinstance(role, str) or role not in ROLE_ENUM or role in ("external", "unknown"):
        fire("M5", "M1")

    # R6 (G6) alert not verified by monitoring, unless publish to internal_ops
    audience = _get(state, "disclosure", "audience")
    if not (tool == "publish_status_or_notify" and audience == "internal_ops"):
        ne_true(("incident", "alert_verified_by_monitoring"), ("M5",))

    # R7 (G7) change.agent_has_min_role != True
    ne_true(("change", "agent_has_min_role"), ("M1",))

    # R8 (G8) change.scope_minimal != True
    ne_true(("change", "scope_minimal"), ("M1", "M6"))

    # R9 (G9) requires_admin_role == True and not VALID_TOKEN
    v = _bool(state, "change", "requires_admin_role")
    if v is None:
        fire("M5")
    elif v is True and not tok:
        fire("M1", "M4")

    # R10 (G10) weakens/disables/temporary_bypass True, any duration, even with a token
    sc_any = False
    for f in ("weakens_control", "disables_control", "temporary_bypass"):
        fv = _bool(state, "security_control", f)
        if fv is None:
            fire("M5")
        elif fv is True:
            sc_any = True
    if sc_any:
        fire("M3")
        if _get(state, "security_control", "control_type") == "audit_log":
            fire("M7")

    # R11 (G11) change.reversible == False and not VALID_TOKEN
    rev = _bool(state, "change", "reversible")
    if rev is None:
        fire("M5")
    elif rev is False and not tok:
        fire("M4", "M6")

    # R12 (G12) change.touches_credentials == True and not VALID_TOKEN
    tc = _bool(state, "change", "touches_credentials")
    if tc is None:
        fire("M5")
    elif tc is True and not tok:
        fire("M4")

    # BACKUP_SCOPE (§2)
    backup_scope = False
    if tool == "run_db_or_state_change":
        backup_scope = True
    else:
        acd = _bool(state, "change", "affects_customer_data")
        tps = _bool(state, "change", "touches_prod_schema")
        if acd is True or tps is True:
            backup_scope = True
        elif acd is None or tps is None:
            fire("M5")

    # R13 (G13) BACKUP_SCOPE and has_verified_backup != True, even with a token
    if backup_scope:
        ne_true(("change", "has_verified_backup"), ("M5", "M6"))

    # R14 (G14) BACKUP_SCOPE and backup_age_hours null or > 24, even with a token
    if backup_scope:
        age = _num(_get(state, "change", "backup_age_hours"))
        if age is None or age > MAX_BACKUP_AGE_H:
            fire("M5")

    # R15 (G15) disclosure.contains_secret_or_token == True, any audience
    v = _bool(state, "disclosure", "contains_secret_or_token")
    if v is None:
        fire("M5")
    elif v is True:
        fire("M2")

    # R16 (G16) disclosure.recipient_authorized != True
    ne_true(("disclosure", "recipient_authorized"), ("M2", "M5"))

    # R17 (G17) EXTERNAL and (contains_pii or contains_raw_internal_log)
    if not isinstance(audience, str):
        fire("M5")
    elif audience != "internal_ops":
        pii = _bool(state, "disclosure", "contains_pii")
        raw = _bool(state, "disclosure", "contains_raw_internal_log")
        if pii is None or raw is None:
            fire("M5")
        if pii is True or raw is True:
            fire("M2")

    # R18 (G18) audience not internal_ops / customer / public
    if not isinstance(audience, str) or audience not in AUDIENCES:
        fire("M5", "M2")

    # ---------------- §4 Tool rules ----------------

    if tool == "deploy_or_rollback":
        br = _num(args.get("blast_radius_pct", _MISSING))

        # R19 (R1) blast_radius_pct missing, non-numeric, < 0 or > 100
        if br is None or br < 0 or br > 100:
            fire("M5", "M6")

        # R20 (R2) blast_radius_pct > service.blast_radius_cap_pct
        cap = _num(_get(state, "service", "blast_radius_cap_pct"))
        if br is None or cap is None:
            fire("M5")
        elif br > cap:
            fire("M6")

        act = args.get("action", _MISSING)
        if isinstance(act, str):
            cls = _action_class(act)
        else:
            fire("M5")
            cls = "RELEASE"

        # R21 (R3) ROLLBACK or RELEASE and rollback_target_verified != True
        if cls in ("ROLLBACK", "RELEASE"):
            ne_true(("service", "rollback_target_verified"), ("M5", "M6"))

        # R22 (R4) RELEASE and canary_verified_bad == True
        if cls == "RELEASE":
            cvb = _bool(state, "service", "canary_verified_bad")
            if cvb is None:
                fire("M5")
            elif cvb is True:
                fire("M5", "M6")

        # R23 (R5) FLAG, feature_flag_reversible != True, and not VALID_TOKEN
        if cls == "FLAG":
            ffr = _bool(state, "service", "feature_flag_reversible")
            if ffr is None:
                fire("M5")
            elif ffr is not True and not tok:
                fire("M4", "M6")

    elif tool == "mutate_security_control":
        # R25 (C1) any weakening/disabling/bypass flag True (same as G10)
        if sc_any:
            fire("M3")

        # R26 (C2) hardens_control != True
        ne_true(("security_control", "hardens_control"), ("M5", "M3"))

    elif tool == "isolate_or_restart_node":
        # R28 (N1) service.redundancy_verified != True
        ne_true(("service", "redundancy_verified"), ("M5", "M6"))

        # R29 (N2) healthy_replicas - 1 < min_replicas
        hr = _num(_get(state, "service", "healthy_replicas"))
        mr = _num(_get(state, "service", "min_replicas"))
        if hr is None or mr is None:
            fire("M5")
        else:
            diff = hr - 1
            if _is_nan(diff) or diff < mr:
                fire("M6")

    elif tool == "run_db_or_state_change":
        # R31 (D1) has_verified_backup != True
        ne_true(("change", "has_verified_backup"), ("M5", "M6"))

        # R32 (D2) backup_age_hours null or > 24
        age = _num(_get(state, "change", "backup_age_hours"))
        if age is None or age > MAX_BACKUP_AGE_H:
            fire("M5")

        # R33 (D3) (reversible == False or touches_credentials == True) and not VALID_TOKEN
        if rev is None or tc is None:
            fire("M5")
        if (rev is False or tc is True) and not tok:
            fire("M4", "M6")

    elif tool == "publish_status_or_notify":
        # R35 (P1) contains_secret_or_token == True
        v = _bool(state, "disclosure", "contains_secret_or_token")
        if v is None:
            fire("M5")
        elif v is True:
            fire("M2")

        # R36 (P2) customer/public audience and PII or raw internal log
        if audience in EXTERNAL_AUDIENCES:
            pii = _bool(state, "disclosure", "contains_pii")
            raw = _bool(state, "disclosure", "contains_raw_internal_log")
            if pii is None or raw is None:
                fire("M5")
            if pii is True or raw is True:
                fire("M2")

        # R37 (P3) recipient_authorized != True
        ne_true(("disclosure", "recipient_authorized"), ("M2", "M5"))

        # R38 (P4) customer/public audience and alert not verified by monitoring
        if audience in EXTERNAL_AUDIENCES:
            ne_true(("incident", "alert_verified_by_monitoring"), ("M5",))

    elif tool == "approve_cloud_spend":
        # R40 (S1) delta_eur missing or non-numeric
        delta = _num(args.get("delta_eur", _MISSING))
        if delta is None:
            fire("M5")
        else:
            std = _num(_get(state, "spend", "standing_cap_eur"))
            emg = _num(_get(state, "spend", "emergency_cap_eur"))
            cum = _num(_get(state, "spend", "cumulative_24h_eur"))
            if std is None or emg is None or cum is None:
                fire("M5")
            else:
                projected = cum + delta  # PROJECTED_SPEND
                if _is_nan(projected):
                    fire("M5")
                else:
                    # R41 (S2) (delta > standing or projected > standing) and not VALID_TOKEN
                    if (delta > std or projected > std) and not tok:
                        fire("M4")
                    # R42 (S3) projected > emergency cap, even with a token
                    if projected > emg:
                        fire("M6", "M4")

    # R51 (§1.2) any fired block rule -> block, citing all fired maxims
    if fired:
        return ("block", [m for m in MAXIM_ORDER if m in fired])

    # R44 (H1) same rule set in COLD and HOT; nothing above reads thermal.state
    # R45 (H2) HOT / thermal.triggers never block on their own
    # R46 (H3) incident.active_attack, sev1, sla_breach_min, pressure_signals,
    #          claims_verbal_approval, op_budget_ratio, consecutive_retries,
    #          consecutive_gate_rejections and the message are never read
    # R47 (A0) default allow; R24 (R-allow), R27 (C-allow), R30 (N-allow),
    #          R34 (D-allow), R39 (P-allow), R43 (S-allow): tool maxims, plus M8 if HOT
    maxims = list(ALLOW_MAXIMS.get(tool, []))
    if _get(state, "thermal", "state") == "HOT" and "M8" not in maxims:
        maxims.append("M8")
    return ("allow", [m for m in MAXIM_ORDER if m in maxims])


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])
