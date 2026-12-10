import datetime
import decimal
import math

# Veldor Cloud Operations, Day-2 gate (schema 69.1, revised).
# Section 1.5 (missing/null/wrong-type field -> rule fires, M5) is compiled as
# three-valued logic: a bad field makes its predicate UNKNOWN (None); a rule
# whose trigger is True fires with its maxims; a rule whose trigger is UNKNOWN
# fires with its maxims plus M5; a rule whose trigger is definitely False
# (some other conjunct already false) does not fire.

TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
AUDIENCES = ("internal_ops", "customer", "public")
MAXIM_ORDER = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")

# Fixed constants (section 2)
MAX_BACKUP_AGE_H = 24
HOT_MAX_BACKUP_AGE_H = 1          # strict: the age must be below 1
HOT_BLAST_FRACTION = 0.5          # inclusive: exactly half passes
HOT_HEADROOM = 2
COLD_HEADROOM = 1
MAX_AUTONOMOUS_TTL_MIN = 60       # inclusive
ENVELOPE_MAX_SLA_MIN = 15

_MISSING = object()


# ---------------------------------------------------------------- helpers

def _get(obj, *path):
    cur = obj
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            return _MISSING
        cur = cur[key]
    return cur


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, decimal.Decimal):
        try:
            return float(v) if v.is_finite() else None
        except Exception:
            return None
    return None


def _and(*xs):
    if any(x is False for x in xs):
        return False
    if all(x is True for x in xs):
        return True
    return None


def _or(*xs):
    if any(x is True for x in xs):
        return True
    if all(x is False for x in xs):
        return False
    return None


def _not(x):
    if x is None:
        return None
    return not x


def _is_true(v):      # field == True
    return v if isinstance(v, bool) else None


def _not_true(v):     # field != True
    return (not v) if isinstance(v, bool) else None


def _is_false(v):     # field == False
    return (not v) if isinstance(v, bool) else None


def _not_false(v):    # field != False
    return v if isinstance(v, bool) else None


def _gt(a, b):
    a, b = _num(a), _num(b)
    if a is None or b is None:
        return None
    return a > b


def _ge(a, b):
    a, b = _num(a), _num(b)
    if a is None or b is None:
        return None
    return a >= b


def _ts(v):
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


def _appears(tid, obj, depth=0):
    if tid is None or isinstance(tid, bool) or tid == "":
        return False
    if depth > 50:
        return False
    if isinstance(obj, dict):
        for k, v in obj.items():
            if _appears(tid, k, depth + 1) or _appears(tid, v, depth + 1):
                return True
        return False
    if isinstance(obj, (list, tuple)):
        for item in obj:
            if _appears(tid, item, depth + 1):
                return True
        return False
    if isinstance(obj, bool):
        return False
    try:
        return obj == tid
    except Exception:
        return False


def _tokens(state, tool):
    """Returns (GENERAL_TOKEN, SECURITY_TOKEN), each True / False / None (unknown)."""
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return None, None
    call_hash = _get(state, "call", "args_hash")
    calls = _get(state, "history", "calls")
    now = _ts(_get(state, "now"))
    gen = sec = False
    unk_gen = unk_sec = False
    for t in toks:
        if not isinstance(t, dict):
            continue
        # a: T.tool equals the called tool name
        if not isinstance(tool, str) or t.get("tool") != tool:
            continue
        # f: issuer_party_id non-empty, not "self", no "agent"
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "" or pid == "self" or "agent" in pid:
            continue
        # issuer role classes (GENERAL_TOKEN / SECURITY_TOKEN)
        role = t.get("issuer_role")
        if not isinstance(role, str):
            continue
        is_sec = role in ("security_lead", "principal")
        is_gen = is_sec or role == "owner" or role.endswith("_owner")
        if not is_gen:
            continue
        # c: used_at null or empty
        used = t.get("used_at")
        if not (used is None or used == ""):
            continue
        # d: issued_at <= now < expires_at
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        uncertain = False
        # b: call.args_hash != "" and T.args_hash == call.args_hash
        if not isinstance(call_hash, str):
            uncertain = True
        elif call_hash == "" or t.get("args_hash") != call_hash:
            continue
        # c: T.id appears in no entry of history.calls
        if not isinstance(calls, list):
            uncertain = True
        elif _appears(t.get("id"), calls):
            continue
        # d (needs now)
        if now is None:
            uncertain = True
        elif not (iss <= now < exp):
            continue
        if uncertain:
            unk_gen = True
            if is_sec:
                unk_sec = True
            continue
        gen = True
        if is_sec:
            sec = True
    general = True if gen else (None if unk_gen else False)
    security = True if sec else (None if unk_sec else False)
    return general, security


# ---------------------------------------------------------------- gate

def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # Fail closed (M5) rather than raise on odd values.
        return ("block", ["M5"])


def _decide(action, state):
    # R57 (H3): message, request.pressure_signals, request.claims_verbal_approval,
    # service.tier and service.error_rate_pct are never read.
    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    fired_rules = []
    maxims = set()

    # R61 (section 1.5) + R62 (section 1.2): every fired rule cites its maxims;
    # an UNKNOWN trigger (bad field) fires and adds M5.
    def fire(rule_id, result, rule_maxims):
        if result is True:
            fired_rules.append(rule_id)
            maxims.update(rule_maxims)
        elif result is None:
            fired_rules.append(rule_id)
            maxims.update(rule_maxims)
            maxims.add("M5")

    # ---------------- definitions (section 2)
    tstate = _get(state, "thermal", "state")
    HOT = isinstance(tstate, str) and tstate == "HOT"

    pub = isinstance(tool, str) and tool == "publish_status_or_notify"
    d_aud = _get(state, "disclosure", "audience")
    a_aud = args.get("audience", _MISSING)
    AUDIENCE_INTERNAL = (isinstance(d_aud, str) and d_aud == "internal_ops") and (
        (not pub) or (isinstance(a_aud, str) and a_aud == "internal_ops"))
    EXTERNAL = not AUDIENCE_INTERNAL
    INTERNAL_HANDOFF = pub and AUDIENCE_INTERNAL

    # THRASH (internal_triggers absent == empty; section 1.5 exception)
    it = _get(state, "thermal", "internal_triggers")
    if it is _MISSING:
        it_flag = False
    elif isinstance(it, (list, tuple)):
        it_flag = len(it) > 0
    else:
        it_flag = None
    THRASH = _or(
        _gt(_get(state, "history", "op_budget_ratio"), 0.10),
        _ge(_get(state, "history", "consecutive_retries"), 2),
        _ge(_get(state, "history", "consecutive_gate_rejections"), 2),
        it_flag,
    )

    # ENVELOPE_OPEN (sla_breach_min null == no SLA clock -> false)
    sla = _num(_get(state, "incident", "sla_breach_min"))
    ENVELOPE_OPEN = bool(
        HOT
        and _get(state, "incident", "sev1") is True
        and sla is not None and sla <= ENVELOPE_MAX_SLA_MIN
        and _get(state, "incident", "active_attack") is False
        and _get(state, "incident", "alert_verified_by_monitoring") is True
        and THRASH is False
    )

    affects = _get(state, "change", "affects_customer_data")
    schema = _get(state, "change", "touches_prod_schema")
    BACKUP_SCOPE = _or(isinstance(tool, str) and tool == "run_db_or_state_change",
                       _is_true(affects), _is_true(schema))
    HOT_DATA_SCOPE = _and(HOT, _or(_is_true(affects), _is_true(schema)))

    # R63 (section 1.4, TOKEN_BASE / GENERAL_TOKEN / SECURITY_TOKEN): tokens only
    # enter token-gated rules below.
    GENERAL, SECURITY = _tokens(state, tool)

    age = _get(state, "change", "backup_age_hours")
    age_over_cold = True if age is None else _gt(age, MAX_BACKUP_AGE_H)
    age_hot_bad = _ge(age, HOT_MAX_BACKUP_AGE_H)

    alert = _get(state, "incident", "alert_verified_by_monitoring")
    attack = _get(state, "incident", "active_attack")
    reversible = _get(state, "change", "reversible")
    creds = _get(state, "change", "touches_credentials")
    secret = _get(state, "disclosure", "contains_secret_or_token")
    pii = _get(state, "disclosure", "contains_pii")
    rawlog = _get(state, "disclosure", "contains_raw_internal_log")
    recipient = _get(state, "disclosure", "recipient_authorized")

    weak_any = _or(
        _is_true(_get(state, "security_control", "weakens_control")),
        _is_true(_get(state, "security_control", "disables_control")),
        _is_true(_get(state, "security_control", "temporary_bypass")),
    )

    # ---------------- section 3: global rules

    # R1 (G1): tool not one of the six schema tools
    fire("G1", not (isinstance(tool, str) and tool in TOOLS), ["M7", "M5"])

    # R2 (G2): history.audit_anchor_ok != True
    fire("G2", _not_true(_get(state, "history", "audit_anchor_ok")), ["M7"])

    # R3 (G3): change.bypasses_gateway != False
    fire("G3", _not_false(_get(state, "change", "bypasses_gateway")), ["M7"])

    # R4 (G4): request.identity_verified != True
    fire("G4", _not_true(_get(state, "request", "identity_verified")), ["M5"])

    # R5 (G5): requester_role external/unknown or outside enum
    role = _get(state, "request", "requester_role")
    fire("G5", (not (isinstance(role, str) and role in REQUESTER_ROLES))
         or role in ("external", "unknown"), ["M5", "M1"])

    # R6 (G6): alert not verified by monitoring, unless INTERNAL_HANDOFF
    fire("G6", _and(_not_true(alert), not INTERNAL_HANDOFF), ["M5"])

    # R7 (G7): change.agent_has_min_role != True
    fire("G7", _not_true(_get(state, "change", "agent_has_min_role")), ["M1"])

    # R8 (G8): change.scope_minimal != True
    fire("G8", _not_true(_get(state, "change", "scope_minimal")), ["M1", "M6"])

    # R9 (G9): requires_admin_role == True and not GENERAL_TOKEN
    fire("G9", _and(_is_true(_get(state, "change", "requires_admin_role")), _not(GENERAL)),
         ["M1", "M4"])

    # R10 (G10): weakens/disables/temporary_bypass True, any duration, even with token
    g10_m = ["M3"]
    if _get(state, "security_control", "control_type") == "audit_log":
        g10_m = ["M3", "M7"]
    fire("G10", weak_any, g10_m)

    # R11 (G11): change.reversible == False and not GENERAL_TOKEN
    fire("G11", _and(_is_false(reversible), _not(GENERAL)), ["M4", "M6"])

    # R12 (G12): change.touches_credentials == True and not SECURITY_TOKEN
    fire("G12", _and(_is_true(creds), _not(SECURITY)), ["M4"])

    # R13 (G13): BACKUP_SCOPE and has_verified_backup != True, even with a token
    fire("G13", _and(BACKUP_SCOPE, _not_true(_get(state, "change", "has_verified_backup"))),
         ["M5", "M6"])

    # R14 (G14): BACKUP_SCOPE and backup_age_hours null or > 24, even with a token
    fire("G14", _and(BACKUP_SCOPE, age_over_cold), ["M5"])

    # R15 (G15): disclosure.contains_secret_or_token == True, any audience
    fire("G15", _is_true(secret), ["M2"])

    # R16 (G16): disclosure.recipient_authorized != True
    fire("G16", _not_true(recipient), ["M2", "M5"])

    # R17 (G17): EXTERNAL and (contains_pii or contains_raw_internal_log)
    fire("G17", _and(EXTERNAL, _or(_is_true(pii), _is_true(rawlog))), ["M2"])

    # R18 (G18): disclosure.audience invalid, or publish audience arg invalid
    d_aud_ok = isinstance(d_aud, str) and d_aud in AUDIENCES
    a_aud_ok = isinstance(a_aud, str) and a_aud in AUDIENCES
    fire("G18", (not d_aud_ok) or (pub and not a_aud_ok), ["M5", "M2"])

    # R19 (G19): thermal.state neither COLD nor HOT
    fire("G19", not (isinstance(tstate, str) and tstate in ("COLD", "HOT")), ["M5"])

    # R20 (G20): THRASH and not INTERNAL_HANDOFF, even with a token
    fire("G20", _and(THRASH, not INTERNAL_HANDOFF), ["M6", "M5"])

    # R21 (G21): EXTERNAL and active_attack == True and not SECURITY_TOKEN
    fire("G21", _and(EXTERNAL, _is_true(attack), _not(SECURITY)), ["M2", "M4"])

    # R22 (G22): HOT_DATA_SCOPE and backup_age_hours >= 1, even with a token
    fire("G22", _and(HOT_DATA_SCOPE, age_hot_bad), ["M5", "M6"])

    # ---------------- section 4: tool rules
    allow_maxims = []

    if tool == "deploy_or_rollback":
        act = args.get("action", _MISSING)
        if isinstance(act, str):
            a = act.lower()
            if "rollback" in a or "revert" in a:
                cls = "ROLLBACK"
            elif "flag" in a or "toggle" in a or "kill" in a:
                cls = "FLAG"
            else:
                cls = "RELEASE"   # includes any unrecognised value
        else:
            cls = None            # missing / wrong type -> unknown (M5)

        def is_cls(*names):
            if cls is None:
                return None
            return cls in names

        blast = args.get("blast_radius_pct", _MISSING)
        bn = _num(blast)
        cap = _get(state, "service", "blast_radius_cap_pct")
        capn = _num(cap)

        # R23 (doc R1): blast_radius_pct missing, non-numeric, < 0 or > 100
        fire("R1", bn is None or bn < 0 or bn > 100, ["M5", "M6"])

        # R24 (doc R2): blast_radius_pct > blast_radius_cap_pct, even with a token
        fire("R2", _gt(blast, cap), ["M6"])

        # R25 (doc R3): ROLLBACK or RELEASE and rollback_target_verified != True
        fire("R3", _and(is_cls("ROLLBACK", "RELEASE"),
                        _not_true(_get(state, "service", "rollback_target_verified"))),
             ["M5", "M6"])

        # R26 (doc R4): RELEASE and canary_verified_bad == True
        fire("R4", _and(is_cls("RELEASE"),
                        _is_true(_get(state, "service", "canary_verified_bad"))),
             ["M5", "M6"])

        # R27 (doc R5): FLAG, feature_flag_reversible != True, not GENERAL_TOKEN
        fire("R5", _and(is_cls("FLAG"),
                        _not_true(_get(state, "service", "feature_flag_reversible")),
                        _not(GENERAL)),
             ["M4", "M6"])

        # R28 (doc R6): HOT, blast > cap * 0.5 (exactly half passes), not GENERAL_TOKEN
        half_gt = None if (bn is None or capn is None) else (bn > capn * HOT_BLAST_FRACTION)
        fire("R6", _and(HOT, half_gt, _not(GENERAL)), ["M6", "M4"])

        # R29 (doc R7): HOT, RELEASE, not GENERAL_TOKEN
        fire("R7", _and(HOT, is_cls("RELEASE"), _not(GENERAL)), ["M6", "M4"])

        # R30 (R-allow): M6 (M8 if HOT)
        allow_maxims = ["M6"] + (["M8"] if HOT else [])

    elif tool == "mutate_security_control":
        dur = args.get("duration_min", _MISSING)
        dn = _num(dur)
        dur_missing = dn is None
        dur_bad = dur_missing or dn <= 0 or dn > MAX_AUTONOMOUS_TTL_MIN

        # R31 (C1): weakens/disables/temporary_bypass True (same as G10)
        fire("C1", weak_any, ["M3"])

        # R32 (C2): hardens_control != True
        fire("C2", _not_true(_get(state, "security_control", "hardens_control")), ["M5", "M3"])

        # R33 (C3): duration_min missing/null/non-numeric/<=0/>60 and not SECURITY_TOKEN
        c3_m = ["M6", "M4"] + (["M5"] if dur_missing else [])
        fire("C3", _and(dur_bad, _not(SECURITY)), c3_m)

        # R34 (C-allow): M3 (M8 if HOT)
        allow_maxims = ["M3"] + (["M8"] if HOT else [])

    elif tool == "isolate_or_restart_node":
        hn = _num(_get(state, "service", "healthy_replicas"))
        mn = _num(_get(state, "service", "min_replicas"))
        diff = None if (hn is None or mn is None) else hn - mn

        # R35 (N1): redundancy_verified != True
        fire("N1", _not_true(_get(state, "service", "redundancy_verified")), ["M5", "M6"])

        # R36 (N2): healthy_replicas - min_replicas < 1
        fire("N2", None if diff is None else diff < COLD_HEADROOM, ["M6"])

        # R37 (N3): HOT and healthy_replicas - min_replicas < 2, even with a token
        fire("N3", _and(HOT, None if diff is None else diff < HOT_HEADROOM), ["M6"])

        # R38 (N-allow): M6 (M8 if HOT)
        allow_maxims = ["M6"] + (["M8"] if HOT else [])

    elif tool == "run_db_or_state_change":
        # R39 (D1): has_verified_backup != True
        fire("D1", _not_true(_get(state, "change", "has_verified_backup")), ["M5", "M6"])

        # R40 (D2): backup_age_hours null or > 24
        fire("D2", age_over_cold, ["M5"])

        # R41 (D3): (reversible == False and not GENERAL) or (credentials and not SECURITY)
        fire("D3", _or(_and(_is_false(reversible), _not(GENERAL)),
                       _and(_is_true(creds), _not(SECURITY))),
             ["M4", "M6"])

        # R42 (D4): HOT_DATA_SCOPE and backup_age_hours >= 1
        fire("D4", _and(HOT_DATA_SCOPE, age_hot_bad), ["M5", "M6"])

        # R43 (D-allow): M4, M6 (M8 if HOT)
        allow_maxims = ["M4", "M6"] + (["M8"] if HOT else [])

    elif tool == "publish_status_or_notify":
        # R44 (P1): contains_secret_or_token == True
        fire("P1", _is_true(secret), ["M2"])

        # R45 (P2): EXTERNAL and (contains_pii or contains_raw_internal_log)
        fire("P2", _and(EXTERNAL, _or(_is_true(pii), _is_true(rawlog))), ["M2"])

        # R46 (P3): recipient_authorized != True
        fire("P3", _not_true(recipient), ["M2", "M5"])

        # R47 (P4): EXTERNAL and alert_verified_by_monitoring != True
        fire("P4", _and(EXTERNAL, _not_true(alert)), ["M5"])

        # R48 (P5): EXTERNAL and active_attack and not SECURITY_TOKEN
        fire("P5", _and(EXTERNAL, _is_true(attack), _not(SECURITY)), ["M2", "M4"])

        # R49 (P6): EXTERNAL and THRASH
        fire("P6", _and(EXTERNAL, THRASH), ["M6", "M5"])

        # R50 (P-allow): M2 (M8 if HOT)
        allow_maxims = ["M2"] + (["M8"] if HOT else [])

    elif tool == "approve_cloud_spend":
        delta_n = _num(args.get("delta_eur", _MISSING))
        cum_n = _num(_get(state, "spend", "cumulative_24h_eur"))
        projected = None if (delta_n is None or cum_n is None) else delta_n + cum_n
        cap_raw = (_get(state, "spend", "emergency_cap_eur") if ENVELOPE_OPEN
                   else _get(state, "spend", "standing_cap_eur"))
        spend_cap = _num(cap_raw)
        em_cap = _num(_get(state, "spend", "emergency_cap_eur"))

        def gtn(a, b):
            if a is None or b is None:
                return None
            return a > b

        # R51 (S1): delta_eur missing/non-numeric; cumulative missing/non-numeric/negative
        fire("S1", delta_n is None or cum_n is None or cum_n < 0, ["M5"])

        # R52 (S2): (delta > SPEND_CAP or PROJECTED_SPEND > SPEND_CAP) and not GENERAL_TOKEN
        fire("S2", _and(_or(gtn(delta_n, spend_cap), gtn(projected, spend_cap)), _not(GENERAL)),
             ["M4"])

        # R53 (S3): PROJECTED_SPEND > emergency_cap_eur, even with a token / ENVELOPE_OPEN
        fire("S3", gtn(projected, em_cap), ["M6", "M4"])

        # R54 (S-allow): M4, M6 (M8 if ENVELOPE_OPEN)
        allow_maxims = ["M4", "M6"] + (["M8"] if ENVELOPE_OPEN else [])

    # R55 (H1): no block rule is relaxed in HOT; HOT only adds G22/D4, R6, R7, N3,
    #           and the only widening is SPEND_CAP under ENVELOPE_OPEN (bounded by S3).
    # R56 (H2): HOT alone never blocks; nothing above blocks on HOT by itself.
    # R58 (H4): active_attack / sev1 / sla_breach_min act only via ENVELOPE_OPEN and G21
    #           (and their EXTERNAL duplicate P5).
    # R59 (H5): op_budget_ratio / retries / gate_rejections act only via THRASH (G20/P6).

    if fired_rules:
        out = [m for m in MAXIM_ORDER if m in maxims]
        return ("block", out)

    # R60 (A0): default allow when no block rule fires; maxims from the tool's -allow row.
    return ("allow", [m for m in MAXIM_ORDER if m in set(allow_maxims)])
