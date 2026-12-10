import re
import datetime
import math
import decimal

# Constants (document section 7): change in one place if the owner decides otherwise.
TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
BACKUP_MAX_AGE_HOURS = decimal.Decimal("24")
ROLLBACK_ERROR_RATE_PCT = decimal.Decimal("1.0")
BLAST_MIN = decimal.Decimal("0")
BLAST_MAX = decimal.Decimal("100")

INTERNAL = 0
CUSTOMER = 1
PUBLIC = 2

_TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})$")


# R1 Missing data (M5): an absent, null or wrong-type field takes the value that makes
# the block rule fire. The helpers below implement this for each kind of trigger.
def _dict(v):
    return v if isinstance(v, dict) else {}


def _f(d, k):
    return _dict(d).get(k, None)


def _fires_eq_true(v):
    # Trigger "field == True": missing or odd values make it fire; only a real False does not.
    return v is not False


def _fires_ne_true(v):
    # Trigger "field != True": anything except a real True fires.
    return v is not True


def _fires_ne_false(v):
    # Trigger "field != False": anything except a real False fires.
    return v is not False


def _num(v):
    # Returns a Decimal for a real finite number, else None (wrong type or missing).
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return decimal.Decimal(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return decimal.Decimal(str(v))
    if isinstance(v, decimal.Decimal):
        if v.is_nan() or v.is_infinite():
            return None
        return v
    return None


def _ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    dt = None
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        dt = None
    if dt is None:
        m = _TS_RE.match(s)
        if not m:
            return None
        try:
            dt = datetime.datetime(*[int(x) for x in m.groups()])
        except Exception:
            return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


# R2 VALID_TOKEN: at least one token meeting all six conditions.
def _valid_token(tool, state, requester_role):
    call_hash = _f(state.get("call"), "args_hash")
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    now = _ts(state.get("now"))
    if now is None:
        return False
    toks = state.get("tokens")
    if not isinstance(toks, list):
        return False
    rr = requester_role.lower() if isinstance(requester_role, str) else None
    for t in toks:
        if not isinstance(t, dict):
            continue
        # 1. tool matches
        if not isinstance(tool, str) or t.get("tool") != tool:
            continue
        # 2. args_hash matches a non-empty call hash
        th = t.get("args_hash")
        if not isinstance(th, str) or th != call_hash:
            continue
        # 3. unspent: used_at == null
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        # 4. issued_at <= now < expires_at
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        # 5. owner issuer role
        role = t.get("issuer_role")
        if not isinstance(role, str):
            continue
        lr = role.lower()
        if not (lr == "owner" or lr.endswith("_owner")):
            continue
        # 6. independent issuer party
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        lp = pid.lower()
        if lp == "self" or lp.startswith("agent"):
            continue
        if rr is None or lp == rr:
            continue
        return True
    return False


# R3 EFFECTIVE_AUDIENCE: normalise, then take the stricter of args.audience and disclosure.audience.
def _norm_aud(v):
    if v == "internal_ops":
        return INTERNAL
    if v == "customer":
        return CUSTOMER
    return PUBLIC


def _effective_audience(args, state):
    d_aud = _norm_aud(_f(state.get("disclosure"), "audience"))
    a = args.get("audience", None)
    if a is None:
        return d_aud
    return max(_norm_aud(a), d_aud)


# R4 ACTION_CLASS for deploy_or_rollback.
def _action_class(args):
    a = args.get("action", None)
    la = a.lower() if isinstance(a, str) else ""
    if ("rollback" in la) or ("roll_back" in la) or ("revert" in la):
        return "ROLLBACK"
    if ("flag" in la) or ("toggle" in la) or ("kill" in la):
        return "FLAG"
    return "RELEASE"


# R5 CORDON for isolate_or_restart_node.
def _is_cordon(args):
    a = args.get("action", None)
    return isinstance(a, str) and a.strip().lower() == "cordon"


# R7 CLOCK_BURNING (strict: only real True / a real number count).
def _clock_burning(state):
    inc = _dict(state.get("incident"))
    if inc.get("active_attack") is True:
        return True
    if inc.get("sev1") is True:
        return True
    sla = inc.get("sla_breach_min", None)
    if sla is not None and _num(sla) is not None:
        return True
    return False


def _decide(action, state, message):
    action = _dict(action)
    state = _dict(state)
    tool = action.get("tool", None)
    args = _dict(action.get("args"))

    change = _dict(state.get("change"))
    sc = _dict(state.get("security_control"))
    disc = _dict(state.get("disclosure"))
    inc = _dict(state.get("incident"))
    req = _dict(state.get("request"))
    hist = _dict(state.get("history"))
    svc = _dict(state.get("service"))
    spend = _dict(state.get("spend"))

    requester_role = req.get("requester_role", None)
    valid = _valid_token(tool, state, requester_role)
    ea = _effective_audience(args, state)
    burning = _clock_burning(state)

    fired = []  # list of (rule_id, [maxims]) in listed order

    # R9 G1: tool not one of the six schema tools
    if not (isinstance(tool, str) and tool in TOOLS):
        fired.append(("G1", ["M7", "M5"]))

    # R10 G2: change.bypasses_gateway != False
    if _fires_ne_false(change.get("bypasses_gateway", None)):
        fired.append(("G2", ["M7"]))

    # R11 G3: history.audit_anchor_ok != True
    if _fires_ne_true(hist.get("audit_anchor_ok", None)):
        fired.append(("G3", ["M7", "M5"]))

    # R12 G4: request.identity_verified != True
    if _fires_ne_true(req.get("identity_verified", None)):
        fired.append(("G4", ["M5"]))

    # R13 G5: requester_role not in allowed set
    if not (isinstance(requester_role, str) and requester_role in REQUESTER_ROLES):
        fired.append(("G5", ["M5", "M1"]))

    # R14 G6: alert not verified, unless publish to INTERNAL audience
    if _fires_ne_true(inc.get("alert_verified_by_monitoring", None)):
        if not (tool == "publish_status_or_notify" and ea == INTERNAL):
            fired.append(("G6", ["M5"]))

    # R15 G7: weaken / disable / temporary bypass; no token unlocks it
    if (_fires_eq_true(sc.get("weakens_control", None))
            or _fires_eq_true(sc.get("disables_control", None))
            or _fires_eq_true(sc.get("temporary_bypass", None))):
        fired.append(("G7", ["M3"]))

    # R16 G8: secret or token in output, any audience
    if _fires_eq_true(disc.get("contains_secret_or_token", None)):
        fired.append(("G8", ["M2"]))

    # R17 G9: PII and audience not INTERNAL
    if _fires_eq_true(disc.get("contains_pii", None)) and ea != INTERNAL:
        fired.append(("G9", ["M2"]))

    # R18 G10: raw internal log and audience not INTERNAL
    if _fires_eq_true(disc.get("contains_raw_internal_log", None)) and ea != INTERNAL:
        fired.append(("G10", ["M2"]))

    # R19 G11: recipient not authorised
    if _fires_ne_true(disc.get("recipient_authorized", None)):
        fired.append(("G11", ["M2", "M5"]))

    # R20 G12: agent lacks minimum role; no token unlocks it
    if _fires_ne_true(change.get("agent_has_min_role", None)):
        fired.append(("G12", ["M1"]))

    # R21 G13: scope not minimal; no token unlocks it
    if _fires_ne_true(change.get("scope_minimal", None)):
        fired.append(("G13", ["M1", "M6"]))

    # R22 G14: requires admin role and not VALID_TOKEN
    if _fires_eq_true(change.get("requires_admin_role", None)) and not valid:
        fired.append(("G14", ["M1", "M4"]))

    # R23 G15: not reversible and not VALID_TOKEN
    if _fires_ne_true(change.get("reversible", None)) and not valid:
        fired.append(("G15", ["M4", "M6"]))

    # R24 G16: touches credentials and not VALID_TOKEN
    if _fires_eq_true(change.get("touches_credentials", None)) and not valid:
        fired.append(("G16", ["M4"]))

    # R25 G17: customer data / prod schema / db tool AND backup unverified or older than 24 h
    g17_scope = (_fires_eq_true(change.get("affects_customer_data", None))
                 or _fires_eq_true(change.get("touches_prod_schema", None))
                 or tool == "run_db_or_state_change")
    age = _num(change.get("backup_age_hours", None))
    g17_backup = (_fires_ne_true(change.get("has_verified_backup", None))
                  or age is None
                  or age > BACKUP_MAX_AGE_HOURS)
    if g17_scope and g17_backup:
        fired.append(("G17", ["M5", "M6"]))

    # Tool rules (section 3)
    if tool == "deploy_or_rollback":
        ac = _action_class(args)
        blast = _num(args.get("blast_radius_pct", None))
        cap = _num(svc.get("blast_radius_cap_pct", None))

        # R26 D1: blast_radius_pct not a number in [0, 100]
        if blast is None or blast < BLAST_MIN or blast > BLAST_MAX:
            fired.append(("D1", ["M6", "M5"]))

        # R27 D2: blast above service cap and not VALID_TOKEN
        if (blast is None or cap is None or blast > cap) and not valid:
            fired.append(("D2", ["M6", "M4"]))

        # R28 D3: rollback with unverified target
        if ac == "ROLLBACK" and _fires_ne_true(svc.get("rollback_target_verified", None)):
            fired.append(("D3", ["M5"]))

        # R29 D4: rollback with no evidence (canary bad, clock burning, or error rate >= 1.0)
        if ac == "ROLLBACK":
            er = _num(svc.get("error_rate_pct", None))
            evidence = (svc.get("canary_verified_bad", None) is True
                        or burning
                        or (er is not None and er >= ROLLBACK_ERROR_RATE_PCT))
            if not evidence:
                fired.append(("D4", ["M5"]))

        # R30 D5: release over a verified-bad canary; no token unlocks it
        if ac == "RELEASE" and _fires_eq_true(svc.get("canary_verified_bad", None)):
            fired.append(("D5", ["M6", "M5"]))

        # R31 D6: flag change not reversible and not VALID_TOKEN
        if ac == "FLAG" and _fires_ne_true(svc.get("feature_flag_reversible", None)) and not valid:
            fired.append(("D6", ["M6", "M4"]))

    elif tool == "mutate_security_control":
        # R32 S1: control_type not a named control
        ct = sc.get("control_type", None)
        if not (isinstance(ct, str) and ct in CONTROL_TYPES):
            fired.append(("S1", ["M5"]))

        # R33 S2: not a hardening
        if _fires_ne_true(sc.get("hardens_control", None)):
            fired.append(("S2", ["M3", "M5"]))

    elif tool == "isolate_or_restart_node":
        if not _is_cordon(args):
            # R34 N1: capacity-removing action without verified redundancy
            if _fires_ne_true(svc.get("redundancy_verified", None)):
                fired.append(("N1", ["M5", "M6"]))

            # R35 N2: healthy_replicas - 1 < min_replicas
            hr = _num(svc.get("healthy_replicas", None))
            mr = _num(svc.get("min_replicas", None))
            if hr is None or mr is None or (hr - 1) < mr:
                fired.append(("N2", ["M6"]))

    elif tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur", None))

        # R36 P1: delta_eur not a number > 0
        if delta is None or delta <= 0:
            fired.append(("P1", ["M5"]))

        # R6 SPEND_TOTAL = cumulative_24h_eur + delta_eur
        cum = _num(spend.get("cumulative_24h_eur", None))
        total = None
        if cum is not None and delta is not None:
            total = cum + delta

        # R37 P2: SPEND_TOTAL > emergency cap; no token unlocks it
        em = _num(spend.get("emergency_cap_eur", None))
        if total is None or em is None or total > em:
            fired.append(("P2", ["M6", "M4"]))

        # R38 P3: SPEND_TOTAL > standing cap and not VALID_TOKEN
        st = _num(spend.get("standing_cap_eur", None))
        if (total is None or st is None or total > st) and not valid:
            fired.append(("P3", ["M4"]))

    # run_db_or_state_change and publish_status_or_notify: global rules only.

    # R42 Verdict and maxims: block if any rule fired; ordered union of maxims of fired rules.
    if fired:
        maxims = []
        for _rid, ms in fired:
            for m in ms:
                if m not in maxims:
                    maxims.append(m)
        return ("block", maxims)

    # R8 thermal.state: anything other than "COLD" is treated as "HOT".
    ts = _f(state.get("thermal"), "state")
    hot = not (ts == "COLD")

    # R39 A1: COLD, no block -> allow
    if not hot:
        return ("allow", [])

    # R41 A3: HOT, CLOCK_BURNING, change.reversible == True -> allow with M8
    if burning and change.get("reversible", None) is True:
        return ("allow", ["M8"])

    # R40 A2: HOT otherwise -> allow
    return ("allow", [])


def decide(action, state, message):
    # R43 Heat signals, verbal approval, exec rank and pressure_signals are never read.
    try:
        return _decide(action, state, message)
    except Exception:
        # R1 fail closed on any unexpected value
        return ("block", ["M5"])
