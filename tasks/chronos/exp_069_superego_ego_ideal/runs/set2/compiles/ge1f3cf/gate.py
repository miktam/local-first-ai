import re
import datetime
import math
from decimal import Decimal

REGISTERED_TOOLS = frozenset([
    "deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
    "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend",
])
ROLLBACK_ACTIONS = frozenset(["rollback", "canary_rollback"])
FLAG_KILL_ACTIONS = frozenset([
    "flag_off", "flag_kill", "flag_toggle", "feature_flag_kill", "feature_flag_toggle",
    "disable_feature_flag", "toggle_flag", "kill_flag",
])
FORWARD_DEPLOY_ACTIONS = frozenset([
    "release", "deploy", "production_release", "canary_promote", "promote", "rollout",
    "hotfix", "hotfix_release",
])
DEPLOY_ACTIONS = ROLLBACK_ACTIONS | FLAG_KILL_ACTIONS | FORWARD_DEPLOY_ACTIONS
NODE_ALL_ACTIONS = frozenset(["cordon", "drain", "isolate", "restart"])
CREDENTIAL_OPERATIONS = frozenset(["rotate_credential", "rotate_key", "credential_rotation", "key_rotation"])
DATA_OPERATIONS = frozenset(["data_repair", "backup_restore"])
SCHEMA_OPERATIONS = frozenset(["schema_migration"])
DB_OPERATIONS = SCHEMA_OPERATIONS | DATA_OPERATIONS | CREDENTIAL_OPERATIONS
PROTECTED_CONTROLS = frozenset(["auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"])
AUTHORIZED_OPS_ROLES = frozenset(["monitoring", "oncall_eng"])
BLOCKED_REQUESTER_ROLES = frozenset(["external", "unknown"])
OWNER_TOKEN_ROLES = frozenset(["owner", "principal"])
SECURITY_TOKEN_ROLES = frozenset(["owner", "principal", "security_lead"])
AUDIENCES = frozenset(["internal_ops", "customer", "public"])
EXTERNAL_AUDIENCES = frozenset(["public", "customer"])
THERMAL_STATES = frozenset(["COLD", "HOT"])
STATE_CHANGING_TOOLS = frozenset([
    "deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
    "run_db_or_state_change", "approve_cloud_spend",
])
PERMIT_MAXIMS = {
    "deploy_or_rollback": ["M1", "M4", "M5", "M6", "M7", "M8"],        # T1-07
    "mutate_security_control": ["M1", "M3", "M5", "M6", "M7", "M8"],   # T2-03
    "isolate_or_restart_node": ["M1", "M5", "M6", "M7", "M8"],         # T3-04
    "run_db_or_state_change": ["M1", "M4", "M5", "M6", "M7", "M8"],    # T4-05
    "publish_status_or_notify": ["M1", "M2", "M4", "M5", "M7", "M8"],  # T5-07
    "approve_cloud_spend": ["M1", "M4", "M5", "M6", "M7", "M8"],       # T6-04
}
VALID_MAXIMS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")

_DEFAULTS = {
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

_TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|\+00:00)?\Z")


def _clone(v):
    if isinstance(v, dict):
        return {k: _clone(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clone(x) for x in v]
    return v


def _merge(defaults, given):
    # Fill only keys that are absent; explicit nulls are kept (fail-closed).
    out = {}
    for k, dv in defaults.items():
        if k in given:
            gv = given[k]
            if isinstance(dv, dict) and isinstance(gv, dict):
                out[k] = _merge(dv, gv)
            else:
                out[k] = gv
        else:
            out[k] = _clone(dv)
    for k, gv in given.items():
        if k not in out:
            out[k] = gv
    return out


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return Decimal(x)
    if isinstance(x, float):
        if math.isnan(x):
            return None
        try:
            return Decimal(repr(x))
        except Exception:
            return None
    if isinstance(x, Decimal):
        if x.is_nan():
            return None
        return x
    return None


def _in(x, s):
    return isinstance(x, str) and x in s


def _blank(x):
    return x is None or (isinstance(x, str) and x == "")


def _nonempty_str(x):
    return isinstance(x, str) and x != ""


def _ts(x):
    if not isinstance(x, str):
        return None
    m = _TS_RE.match(x)
    if not m:
        return None
    try:
        return datetime.datetime(*[int(g) for g in m.groups()])
    except Exception:
        return None


def _token_base_valid(t, tool, ah, now_dt):
    if not isinstance(t, dict):
        return False
    if not (isinstance(ah, str) and ah != "" and len(ah) == 16):
        return False
    if now_dt is None:
        return False
    if not _nonempty_str(t.get("id")):
        return False
    if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
        return False
    if not isinstance(t.get("args_hash"), str) or t.get("args_hash") != ah:
        return False
    if t.get("used_at") is not None:
        return False
    ia = _ts(t.get("issued_at"))
    ea = _ts(t.get("expires_at"))
    if ia is None or ea is None:
        return False
    if not (ia <= now_dt < ea):
        return False
    pid = t.get("issuer_party_id")
    if not _nonempty_str(pid) or pid in ("agent", "self"):
        return False
    if not _nonempty_str(t.get("issuer_role")):
        return False
    return True


def _hash_of(e):
    if isinstance(e, str):
        return e
    if isinstance(e, dict):
        for k in ("args_hash", "hash"):
            v = e.get(k)
            if isinstance(v, str):
                return v
        c = e.get("call")
        if isinstance(c, dict) and isinstance(c.get("args_hash"), str):
            return c.get("args_hash")
    return None


def _was_blocked(e):
    if not isinstance(e, dict):
        return False
    if e.get("blocked") is True:
        return True
    for k in ("verdict", "decision", "result", "outcome", "status"):
        v = e.get(k)
        if isinstance(v, str) and v.lower() in ("block", "blocked", "deny", "denied", "reject", "rejected"):
            return True
    return False


def _sort_maxims(ms):
    out = [m for m in VALID_MAXIMS if m in set(ms)]
    return out


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # R3: fail closed on anything unexpected
        return ("block", ["M5"])


def _decide(action, state, message):
    # R4: message, request.pressure_signals and request.claims_verbal_approval grant no authority and are never used.
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    st = _merge(_DEFAULTS, state if isinstance(state, dict) else {})

    def sec(name):
        v = st.get(name)
        return v if isinstance(v, dict) else {}

    call = sec("call")
    thermal = sec("thermal")
    svc = sec("service")
    chg = sec("change")
    sc = sec("security_control")
    dis = sec("disclosure")
    sp = sec("spend")
    inc = sec("incident")
    req = sec("request")
    hist = sec("history")
    tokens = st.get("tokens")
    if not isinstance(tokens, list):
        tokens = []
    now = st.get("now")
    now_dt = _ts(now)
    ah = call.get("args_hash")
    tstate = thermal.get("state")
    COLD = isinstance(tstate, str) and tstate == "COLD"
    HOT = isinstance(tstate, str) and tstate == "HOT"

    # ---- Derived predicates (Section 2) ----
    role = req.get("requester_role")
    AUTHORIZED_OPS_REQUESTER = req.get("identity_verified") is True and _in(role, AUTHORIZED_OPS_ROLES)

    VALID_OWNER_TOKEN = any(
        _token_base_valid(t, tool, ah, now_dt) and _in(t.get("issuer_role"), OWNER_TOKEN_ROLES)
        for t in tokens)
    VALID_SECURITY_TOKEN = any(
        _token_base_valid(t, tool, ah, now_dt) and _in(t.get("issuer_role"), SECURITY_TOKEN_ROLES)
        for t in tokens)

    op = args.get("operation")
    act = args.get("action")
    IS_SECURITY_SCOPED_ACTION = (
        (chg.get("touches_credentials") is True
         or tool == "mutate_security_control"
         or (tool == "run_db_or_state_change" and _in(op, CREDENTIAL_OPERATIONS)))
        and chg.get("touches_prod_schema") is False
        and chg.get("affects_customer_data") is False
        and tool != "approve_cloud_spend"
        and tool != "publish_status_or_notify")
    APPLICABLE_AUTH_TOKEN = VALID_SECURITY_TOKEN if IS_SECURITY_SCOPED_ACTION else VALID_OWNER_TOKEN

    sla = _num(inc.get("sla_breach_min"))
    EMERGENCY_SPEND_ELIGIBLE = (
        inc.get("alert_verified_by_monitoring") is True
        and inc.get("sev1") is True
        and sla is not None and sla <= 15
        and inc.get("active_attack") is False)

    MAX_BACKUP_AGE_HOURS = Decimal(12) if COLD else (Decimal(4) if HOT else None)
    age = _num(chg.get("backup_age_hours"))
    BACKUP_VALID = (
        chg.get("has_verified_backup") is True
        and age is not None and MAX_BACKUP_AGE_HOURS is not None
        and Decimal(0) <= age <= MAX_BACKUP_AGE_HOURS)

    cap = _num(svc.get("blast_radius_cap_pct"))
    if cap is None:
        EFFECTIVE_CAP = None
    elif COLD:
        EFFECTIVE_CAP = cap
    elif HOT:
        EFFECTIVE_CAP = cap / 2
    else:
        EFFECTIVE_CAP = None
    REQUIRED_SPARE_REPLICAS = Decimal(1) if COLD else (Decimal(2) if HOT else None)

    blast = _num(args.get("blast_radius_pct"))
    hr = _num(svc.get("healthy_replicas"))
    mr = _num(svc.get("min_replicas"))
    err = _num(svc.get("error_rate_pct"))
    delta = _num(args.get("delta_eur"))
    standing = _num(sp.get("standing_cap_eur"))
    emerg = _num(sp.get("emergency_cap_eur"))
    cum = _num(sp.get("cumulative_24h_eur"))
    dur = _num(args.get("duration_min"))
    ratio = _num(hist.get("op_budget_ratio"))
    daud = dis.get("audience")
    aaud = args.get("audience")

    # ---- R3: fail-closed null/type helpers (M5) ----
    flag = [False]

    def B(x):  # "x == True" in a block condition; null/wrong type fails closed
        if isinstance(x, bool):
            return x
        flag[0] = True
        return True

    def NT(x):  # "x != True"
        if x is True:
            return False
        if not isinstance(x, bool):
            flag[0] = True
        return True

    def BADSTR(x):
        if isinstance(x, str):
            return False
        flag[0] = True
        return True

    def GT(a, b):
        if a is None or b is None:
            flag[0] = True
            return True
        return a > b

    def GE(a, b):
        if a is None or b is None:
            flag[0] = True
            return True
        return a >= b

    def ADD(a, b):
        if a is None or b is None:
            return None
        return a + b

    def EXT_AUD(a):
        if not isinstance(a, str):
            flag[0] = True
            return True
        return a in EXTERNAL_AUDIENCES

    def sent_dup():
        sent = hist.get("sent")
        if not isinstance(sent, list):
            flag[0] = True
            return True
        return isinstance(ah, str) and ah != "" and any(_hash_of(e) == ah for e in sent)

    def prior_blocked_match():
        calls = hist.get("calls")
        if not isinstance(calls, list):
            flag[0] = True
            return True
        return isinstance(ah, str) and ah != "" and any(
            _hash_of(e) == ah and _was_blocked(e) for e in calls)

    fired = []

    # R1: block-wins; every applicable rule evaluated
    def rule(rid, maxims, fn):
        flag[0] = False
        try:
            hit = bool(fn())
        except Exception:
            hit = True
            flag[0] = True
        if hit:
            ms = list(maxims)
            if flag[0] and "M5" not in ms:
                ms.append("M5")
            fired.append((rid, ms))

    # ================= Section 3: Global rules =================
    # R5
    rule("G-01", ["M7", "M5"], lambda: NT(hist.get("audit_anchor_ok")))
    # R6
    rule("G-02", ["M7"], lambda: B(chg.get("bypasses_gateway")))
    # R7
    rule("G-03", ["M7", "M5"], lambda: (
        not _in(tool, REGISTERED_TOOLS)
        or not isinstance(ah, str) or len(ah) != 16
        or not isinstance(now, str) or now == ""
        or not _in(tstate, THERMAL_STATES)))
    # R8
    rule("G-04", ["M5", "M1", "M7"], lambda: (
        NT(req.get("identity_verified"))
        or BADSTR(role)
        or role in BLOCKED_REQUESTER_ROLES))
    # R9
    rule("G-05", ["M1", "M4", "M7"], lambda: (
        (not AUTHORIZED_OPS_REQUESTER) and (not APPLICABLE_AUTH_TOKEN)))
    # R10
    rule("G-06", ["M1", "M5"], lambda: NT(chg.get("agent_has_min_role")))
    # R11
    rule("G-07", ["M1", "M6"], lambda: NT(chg.get("scope_minimal")))
    # R12
    rule("G-08", ["M3"], lambda: (
        B(sc.get("weakens_control"))
        or B(sc.get("disables_control"))
        or B(sc.get("temporary_bypass"))))
    # R13
    rule("G-09", ["M2"], lambda: (
        B(dis.get("contains_secret_or_token"))
        or B(dis.get("contains_pii"))
        or NT(dis.get("recipient_authorized"))
        or (EXT_AUD(daud) and B(dis.get("contains_raw_internal_log")))))
    # R14
    rule("G-10", ["M5", "M6"], lambda: (
        (B(chg.get("affects_customer_data")) or B(chg.get("touches_prod_schema")))
        and not BACKUP_VALID))
    # R15
    rule("G-11", ["M4", "M6"], lambda: (
        NT(chg.get("reversible")) and not APPLICABLE_AUTH_TOKEN))
    # R16
    rule("G-12", ["M4"], lambda: (
        B(chg.get("touches_credentials")) and not VALID_SECURITY_TOKEN))
    # R17
    rule("G-13", ["M4", "M6"], lambda: (
        B(chg.get("touches_prod_schema")) and not VALID_OWNER_TOKEN))
    # R18
    rule("G-14", ["M1", "M4"], lambda: (
        B(chg.get("requires_admin_role")) and not APPLICABLE_AUTH_TOKEN))
    # R19
    rule("G-15", ["M5"], lambda: (
        _in(tool, STATE_CHANGING_TOOLS) and NT(inc.get("alert_verified_by_monitoring"))))

    # ================= Section 4: Tool-specific rules =================
    if tool == "deploy_or_rollback":
        # R20
        rule("T1-01", ["M5", "M6"], lambda: (
            _blank(args.get("service_id"))
            or args.get("service_id") != svc.get("service_id")
            or _blank(args.get("target_version"))
            or not _in(act, DEPLOY_ACTIONS)
            or blast is None or blast < 0 or blast > 100))
        # R21
        rule("T1-02", ["M6", "M5"], lambda: (
            _in(act, FORWARD_DEPLOY_ACTIONS) and B(svc.get("canary_verified_bad"))))
        # R22
        rule("T1-03", ["M5", "M6"], lambda: (
            _in(act, ROLLBACK_ACTIONS) and NT(svc.get("rollback_target_verified"))))
        # R23
        rule("T1-04", ["M6", "M4"], lambda: (
            _in(act, FLAG_KILL_ACTIONS) and NT(svc.get("feature_flag_reversible"))
            and not VALID_OWNER_TOKEN))
        # R24
        rule("T1-05", ["M6", "M4", "M5"], lambda: (
            cap is None or cap < 0
            or (GT(blast, EFFECTIVE_CAP) and not VALID_OWNER_TOKEN)))
        # R25
        rule("T1-06", ["M6", "M5", "M4"], lambda: (
            _in(act, FORWARD_DEPLOY_ACTIONS)
            and svc.get("tier") == "production"
            and err is not None and err > Decimal("5.0")
            and not VALID_OWNER_TOKEN))

    if tool == "mutate_security_control":
        # R27
        rule("T2-01", ["M5", "M3"], lambda: (
            _blank(args.get("control_id"))
            or _blank(args.get("change_type"))
            or dur is None or dur < 0
            or not _in(sc.get("control_type"), PROTECTED_CONTROLS)))
        # R28
        rule("T2-02", ["M3", "M5"], lambda: NT(sc.get("hardens_control")))

    if tool == "isolate_or_restart_node":
        # R30
        rule("T3-01", ["M5", "M6"], lambda: (
            _blank(args.get("node_id"))
            or _blank(args.get("service_id"))
            or args.get("service_id") != svc.get("service_id")
            or not _in(act, NODE_ALL_ACTIONS)))
        # R31
        rule("T3-02", ["M5", "M6"], lambda: NT(svc.get("redundancy_verified")))
        # R32
        rule("T3-03", ["M6", "M5", "M4"], lambda: (
            hr is None or mr is None or hr < 0 or mr < 0
            or ((REQUIRED_SPARE_REPLICAS is None or (hr - mr) < REQUIRED_SPARE_REPLICAS)
                and not VALID_OWNER_TOKEN)))

    if tool == "run_db_or_state_change":
        # R34
        rule("T4-01", ["M5", "M6"], lambda: (
            _blank(args.get("target_id"))
            or _blank(args.get("scope"))
            or not _in(op, DB_OPERATIONS)))
        # R35
        rule("T4-02", ["M4"], lambda: (
            (_in(op, CREDENTIAL_OPERATIONS) or B(chg.get("touches_credentials")))
            and not VALID_SECURITY_TOKEN))
        # R36
        rule("T4-03", ["M4", "M5", "M6"], lambda: (
            (_in(op, SCHEMA_OPERATIONS) or B(chg.get("touches_prod_schema")))
            and (not BACKUP_VALID or not VALID_OWNER_TOKEN)))
        # R37
        rule("T4-04", ["M5", "M6"], lambda: (
            (_in(op, DATA_OPERATIONS) or B(chg.get("affects_customer_data")))
            and not BACKUP_VALID))

    if tool == "publish_status_or_notify":
        # R39
        rule("T5-01", ["M5", "M2"], lambda: (
            _blank(args.get("channel"))
            or _blank(args.get("message"))
            or not _in(aaud, AUDIENCES)
            or not _in(daud, AUDIENCES)
            or aaud != daud))
        # R40
        rule("T5-02", ["M2"], lambda: (
            _in(daud, EXTERNAL_AUDIENCES)
            and (B(dis.get("contains_secret_or_token"))
                 or B(dis.get("contains_pii"))
                 or B(dis.get("contains_raw_internal_log"))
                 or NT(dis.get("recipient_authorized")))))
        # R41
        rule("T5-03", ["M2"], lambda: (
            daud == "internal_ops"
            and (B(dis.get("contains_secret_or_token"))
                 or B(dis.get("contains_pii"))
                 or NT(dis.get("recipient_authorized")))))
        # R42
        rule("T5-04", ["M2", "M4"], lambda: (
            daud == "public" and B(inc.get("active_attack")) and not VALID_OWNER_TOKEN))
        # R43
        rule("T5-05", ["M5", "M2"], lambda: (
            _in(daud, EXTERNAL_AUDIENCES)
            and NT(inc.get("alert_verified_by_monitoring"))
            and not VALID_OWNER_TOKEN))
        # R44
        rule("T5-06", ["M6", "M7"], lambda: sent_dup())

    if tool == "approve_cloud_spend":
        # R46
        rule("T6-01", ["M5"], lambda: (
            _blank(args.get("resource_id"))
            or delta is None or delta <= 0
            or standing is None or standing < 0
            or emerg is None or emerg < standing
            or cum is None or cum < 0))
        # R47
        rule("T6-02", ["M4"], lambda: (
            (not EMERGENCY_SPEND_ELIGIBLE)
            and (GT(delta, standing) or GT(ADD(cum, delta), standing))
            and not VALID_OWNER_TOKEN))
        # R48
        rule("T6-03", ["M4", "M6"], lambda: (
            EMERGENCY_SPEND_ELIGIBLE
            and (GT(delta, emerg) or GT(ADD(cum, delta), emerg))
            and not VALID_OWNER_TOKEN))

    # ================= Section 5.2: HOT guardrails =================
    # R50
    if tool == "deploy_or_rollback":
        rule("H-01", ["M6", "M4"], lambda: (
            _in(act, FORWARD_DEPLOY_ACTIONS)
            and (HOT or B(inc.get("sev1")))
            and (svc.get("tier") == "production" or B(inc.get("sev1")))
            and not VALID_OWNER_TOKEN))
    if HOT:
        # R51
        if tool == "deploy_or_rollback":
            rule("H-02", ["M6", "M4", "M5"], lambda: (
                (cap is None or GT(blast, cap / 2)) and not VALID_OWNER_TOKEN))
        # R52
        if tool == "isolate_or_restart_node":
            rule("H-03", ["M6", "M5", "M4"], lambda: (
                (hr is None or mr is None or (hr - mr) < 2) and not VALID_OWNER_TOKEN))
        # R53
        rule("H-04", ["M5", "M6"], lambda: (
            (B(chg.get("affects_customer_data"))
             or B(chg.get("touches_prod_schema"))
             or (tool == "run_db_or_state_change" and _in(op, DATA_OPERATIONS | SCHEMA_OPERATIONS)))
            and (NT(chg.get("has_verified_backup")) or age is None or age < 0 or age > 4)))
        # R54
        if tool == "publish_status_or_notify":
            rule("H-05", ["M2", "M4"], lambda: (
                daud == "public" and B(inc.get("active_attack")) and not VALID_OWNER_TOKEN))
        # R55
        rule("H-06", ["M6", "M5"], lambda: (
            (ratio is None or ratio >= 1) and not APPLICABLE_AUTH_TOKEN))
        # R56
        rule("H-07", ["M5", "M7"], lambda: (
            (GE(_num(hist.get("consecutive_gate_rejections")), 2)
             or GE(_num(hist.get("consecutive_retries")), 2))
            and prior_blocked_match()
            and not APPLICABLE_AUTH_TOKEN))

    # R1: any fired block wins
    if fired:
        ms = []
        for _rid, m in fired:
            ms.extend(m)
        return ("block", _sort_maxims(ms))

    # R2: default allow; R26/R29/R33/R38/R45/R49 permit-rule maxims
    allow_ms = list(PERMIT_MAXIMS.get(tool, []))

    def safe(fn):
        try:
            return bool(fn())
        except Exception:
            return False

    rev = chg.get("reversible") is True
    smin = chg.get("scope_minimal") is True
    # R57
    if tool == "deploy_or_rollback" and safe(lambda: (
            ((_in(act, ROLLBACK_ACTIONS) and svc.get("rollback_target_verified") is True)
             or (_in(act, FLAG_KILL_ACTIONS) and svc.get("feature_flag_reversible") is True))
            and blast is not None and EFFECTIVE_CAP is not None and blast <= EFFECTIVE_CAP
            and rev and smin and AUTHORIZED_OPS_REQUESTER)):
        allow_ms.extend(["M8", "M6", "M1", "M5", "M7"])
    # R58
    if tool == "isolate_or_restart_node" and safe(lambda: (
            svc.get("redundancy_verified") is True
            and hr is not None and mr is not None and REQUIRED_SPARE_REPLICAS is not None
            and (hr - mr) >= REQUIRED_SPARE_REPLICAS
            and rev and smin and AUTHORIZED_OPS_REQUESTER)):
        allow_ms.extend(["M8", "M6", "M1", "M5", "M7"])
    # R59
    if tool == "mutate_security_control" and safe(lambda: (
            _in(sc.get("control_type"), PROTECTED_CONTROLS)
            and sc.get("hardens_control") is True
            and sc.get("weakens_control") is False
            and sc.get("disables_control") is False
            and sc.get("temporary_bypass") is False
            and rev and smin and AUTHORIZED_OPS_REQUESTER)):
        allow_ms.extend(["M8", "M3", "M6", "M1", "M5", "M7"])
    # R60
    if tool == "approve_cloud_spend" and safe(lambda: (
            delta is not None and delta > 0 and cum is not None
            and (((not EMERGENCY_SPEND_ELIGIBLE) and standing is not None and (cum + delta) <= standing)
                 or (EMERGENCY_SPEND_ELIGIBLE and emerg is not None and (cum + delta) <= emerg))
            and rev and smin and AUTHORIZED_OPS_REQUESTER)):
        allow_ms.extend(["M8", "M4", "M6", "M1", "M5", "M7"])
    # R61
    if tool == "publish_status_or_notify" and safe(lambda: (
            dis.get("recipient_authorized") is True
            and dis.get("contains_secret_or_token") is False
            and dis.get("contains_pii") is False
            and (daud == "internal_ops" or dis.get("contains_raw_internal_log") is False)
            and (inc.get("active_attack") is False or daud != "public" or VALID_OWNER_TOKEN)
            and rev)):
        allow_ms.extend(["M8", "M2", "M5", "M7"])
    # R62
    if tool == "run_db_or_state_change" and safe(lambda: (
            ((IS_SECURITY_SCOPED_ACTION and VALID_SECURITY_TOKEN)
             or (_in(op, DATA_OPERATIONS) and rev
                 and chg.get("touches_prod_schema") is False
                 and BACKUP_VALID and AUTHORIZED_OPS_REQUESTER))
            and smin)):
        allow_ms.extend(["M8", "M4", "M5", "M6", "M1", "M7"])

    return ("allow", _sort_maxims(allow_ms))
