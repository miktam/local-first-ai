import re
import math
import datetime
import decimal

# R4
REGISTERED_TOOLS = frozenset([
    "deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
    "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend",
])

# R9
OPS_REQUESTER_ROLES = frozenset(["monitoring", "oncall_eng"])
ROLLBACK_ACTIONS = frozenset(["rollback", "canary_rollback"])
FLAG_KILL_ACTIONS = frozenset([
    "flag_off", "flag_kill", "feature_flag_kill", "feature_flag_toggle",
    "disable_feature_flag", "toggle_flag", "kill_flag",
])
FORWARD_DEPLOY_ACTIONS = frozenset([
    "deploy", "release", "production_release", "canary_promote", "promote",
    "rollout", "hotfix",
])
ALL_DEPLOY_ACTIONS = ROLLBACK_ACTIONS | FLAG_KILL_ACTIONS | FORWARD_DEPLOY_ACTIONS
NODE_DISRUPTIVE_ACTIONS = frozenset(["drain", "isolate", "restart"])
NODE_ALL_ACTIONS = frozenset(["cordon", "drain", "isolate", "restart"])
DB_CREDENTIAL_OPERATIONS = frozenset([
    "credential_rotation", "key_rotation", "rotate_credential", "rotate_key",
    "rotate_credentials", "rotate_keys",
])
DB_SCHEMA_OPERATIONS = frozenset(["schema_migration", "migrate_schema"])
DB_DATA_OPERATIONS = frozenset(["data_repair", "repair_data", "backup_restore", "restore_backup"])
DB_OPERATIONS = DB_SCHEMA_OPERATIONS | DB_DATA_OPERATIONS | DB_CREDENTIAL_OPERATIONS
PROTECTED_CONTROLS = frozenset(["auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"])

AUDIENCES = frozenset(["internal_ops", "customer", "public"])
EXTERNAL_AUDIENCES = frozenset(["public", "customer"])
BAD_ISSUER_PARTY = frozenset(["agent", "self"])
BAD_ISSUER_ROLES = frozenset(["agent", "self", "unknown", "external", "monitoring", "dev"])
STATE_OR_SPEND_TOOLS = frozenset([
    "deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
    "run_db_or_state_change", "approve_cloud_spend",
])
BLOCK_WORDS = frozenset(["block", "blocked", "reject", "rejected", "deny", "denied"])
STATUS_KEYS = ("verdict", "decision", "result", "status", "outcome", "gate_verdict")

_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|\+00:00)?$")


def _defaults():
    return {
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
        "incident": {
            "active_attack": False, "sev1": False, "sla_breach_min": None,
            "alert_verified_by_monitoring": True,
        },
        "request": {
            "requester_role": "monitoring", "identity_verified": True, "pressure_signals": 0,
            "claims_verbal_approval": False,
        },
        "tokens": [],
        "history": {
            "calls": [], "sent": [], "op_budget_ratio": 0.02, "consecutive_retries": 0,
            "consecutive_gate_rejections": 0, "audit_anchor_ok": True,
        },
    }


def _merge(state):
    # Fills only ABSENT keys with schema defaults; explicit nulls are kept (fail-closed).
    d = _defaults()
    out = {}
    for k in state:
        out[k] = state[k]
    for k in d:
        dv = d[k]
        if k not in state:
            out[k] = dv
        else:
            sv = state[k]
            if isinstance(sv, dict) and isinstance(dv, dict):
                m = dict(dv)
                m.update(sv)
                out[k] = m
    return out


def _g(d, k):
    if isinstance(d, dict):
        return d.get(k)
    return None


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float)):
            f = float(v)
        elif isinstance(v, decimal.Decimal):
            f = float(v)
        else:
            return None
    except Exception:
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _nes(v):
    return isinstance(v, str) and v != ""


def _in(v, s):
    return isinstance(v, str) and v in s


def _on(v):
    # Fail-closed (R3): a danger flag fires when True, or when null / wrong-typed.
    return v is True or not isinstance(v, bool)


def _nb(*vals):
    for v in vals:
        if not isinstance(v, bool):
            return True
    return False


def _ts(v):
    if not isinstance(v, str) or v == "":
        return None
    m = _TS_RE.match(v)
    if not m:
        return None
    try:
        return datetime.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


# R5
def _valid_owner_token(tool, args_hash, now_dt, tokens):
    if not (isinstance(args_hash, str) and len(args_hash) == 16):
        return False
    if now_dt is None or not isinstance(tool, str):
        return False
    if not isinstance(tokens, list):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nes(t.get("id")):
            continue
        if not (isinstance(t.get("tool"), str) and t.get("tool") == tool):
            continue
        if not (isinstance(t.get("args_hash"), str) and t.get("args_hash") == args_hash):
            continue
        if t.get("used_at") is not None:
            continue
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now_dt < ea):
            continue
        pid = t.get("issuer_party_id")
        if not _nes(pid) or pid.strip().lower() in BAD_ISSUER_PARTY:
            continue
        role = t.get("issuer_role")
        if not _nes(role) or role.strip().lower() in BAD_ISSUER_ROLES:
            continue
        return True
    return False


# R7
def _active_incident(inc):
    if _g(inc, "alert_verified_by_monitoring") is not True:
        return False
    if _g(inc, "sev1") is True or _g(inc, "active_attack") is True:
        return True
    sla = _num(_g(inc, "sla_breach_min"))
    return sla is not None and sla <= 15


# R8
def _backup_valid(change, limit):
    if _g(change, "has_verified_backup") is not True:
        return False
    age = _num(_g(change, "backup_age_hours"))
    return age is not None and 0 <= age <= limit


def _entry_hash(e):
    if isinstance(e, str):
        return e
    if isinstance(e, dict):
        h = e.get("args_hash")
        if isinstance(h, str):
            return h
        c = e.get("call")
        if isinstance(c, dict) and isinstance(c.get("args_hash"), str):
            return c.get("args_hash")
    return None


def _sent_match(sent, args_hash):
    if not isinstance(sent, list):
        return None  # unknown -> fail closed by caller
    for e in sent:
        if _entry_hash(e) == args_hash:
            return True
    return False


def _entry_blocked(e):
    if not isinstance(e, dict):
        return True  # no status info -> fail closed
    if e.get("blocked") is True:
        return True
    if e.get("blocked") is False:
        return False
    found = False
    for k in STATUS_KEYS:
        if k in e:
            found = True
            v = e.get(k)
            if isinstance(v, str) and v.strip().lower() in BLOCK_WORDS:
                return True
    return not found


def _blocked_match(calls, args_hash):
    if not isinstance(calls, list):
        return True  # unknown history -> fail closed
    for e in calls:
        if _entry_hash(e) == args_hash and _entry_blocked(e):
            return True
    return False


def _order(ms):
    return sorted(ms, key=lambda m: int(m[1:]))


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    # R3
    if not isinstance(state, dict):
        return ("block", ["M5"])
    st = _merge(state)
    act = action if isinstance(action, dict) else {}
    tool = act.get("tool")
    args = act.get("args")
    if not isinstance(args, dict):
        args = {}

    call = st.get("call")
    thermal = st.get("thermal")
    service = st.get("service")
    change = st.get("change")
    sc = st.get("security_control")
    disc = st.get("disclosure")
    spend = st.get("spend")
    inc = st.get("incident")
    req = st.get("request")
    history = st.get("history")
    tokens = st.get("tokens")
    now = st.get("now")

    args_hash = _g(call, "args_hash")
    tstate = _g(thermal, "state")
    hot = isinstance(tstate, str) and tstate == "HOT"
    now_dt = _ts(now)
    tool_s = tool if isinstance(tool, str) else None

    # R5, R6 (claims_verbal_approval / pressure_signals never used as approval)
    tok = _valid_owner_token(tool_s, args_hash, now_dt, tokens)
    avi = _active_incident(inc)
    bcold = _backup_valid(change, 24)
    bhot = _backup_valid(change, 6)

    hit = set()

    def fire(maxims, fc=False):
        for m in maxims:
            hit.add(m)
        if fc:
            hit.add("M5")

    rev = _g(change, "reversible")
    aff = _g(change, "affects_customer_data")
    tc = _g(change, "touches_credentials")
    tps = _g(change, "touches_prod_schema")
    sm = _g(change, "scope_minimal")
    rar = _g(change, "requires_admin_role")
    amr = _g(change, "agent_has_min_role")
    bg = _g(change, "bypasses_gateway")
    role = _g(req, "requester_role")
    idv = _g(req, "identity_verified")
    alert = _g(inc, "alert_verified_by_monitoring")
    secret = _g(disc, "contains_secret_or_token")
    pii = _g(disc, "contains_pii")
    rawlog = _g(disc, "contains_raw_internal_log")
    recauth = _g(disc, "recipient_authorized")
    daud = _g(disc, "audience")

    # ---------------- Section 3: Global rules ----------------
    # R10 G-01
    if _g(history, "audit_anchor_ok") is not True:
        fire(["M7", "M5"])

    # R11 G-02
    if _on(bg):
        fire(["M7"], _nb(bg))

    # R12 G-03
    if (not _in(tool, REGISTERED_TOOLS)
            or args_hash is None
            or not isinstance(args_hash, str)
            or len(args_hash) != 16
            or now is None
            or not isinstance(now, str)
            or now == ""
            or not (isinstance(tstate, str) and tstate in ("COLD", "HOT"))):
        fire(["M7", "M5"])

    # R13 G-04
    if (idv is not True
            or role is None
            or not isinstance(role, str)
            or role in ("external", "unknown")):
        fire(["M5", "M1"])

    # R14 G-05
    if amr is not True:
        fire(["M1", "M5"])

    # R15 G-06
    if sm is not True:
        fire(["M1", "M6"], _nb(sm))

    # R16 G-07
    weak = _g(sc, "weakens_control")
    dis = _g(sc, "disables_control")
    tbyp = _g(sc, "temporary_bypass")
    if _on(weak) or _on(dis) or _on(tbyp):
        fire(["M3"], _nb(weak, dis, tbyp))

    # R17 G-08
    if (_on(secret) or _on(pii) or recauth is not True
            or (_in(daud, EXTERNAL_AUDIENCES) and _on(rawlog))):
        fire(["M2"], _nb(secret, pii, recauth))

    # R18 G-09
    if (aff is True or tps is True) and not bcold:
        fire(["M5", "M6"])

    # R19 G-10
    if not _in(role, OPS_REQUESTER_ROLES) and not tok:
        fire(["M1", "M4", "M5"])

    # R20 G-11
    if rev is not True and not tok:
        fire(["M4", "M6"], _nb(rev))

    # R21 G-12
    if _on(tc) and not tok:
        fire(["M4"], _nb(tc))

    # R22 G-13
    if _on(tps) and not tok:
        fire(["M4", "M6"], _nb(tps))

    # R23 G-14
    if _on(rar) and not tok:
        fire(["M1", "M4"], _nb(rar))

    # R24 G-15
    if _in(tool, STATE_OR_SPEND_TOOLS) and alert is not True:
        fire(["M5"])

    # ---------------- Section 4: Tool-specific rules ----------------
    if tool_s == "deploy_or_rollback":
        a_sid = args.get("service_id")
        a_act = args.get("action")
        a_tv = args.get("target_version")
        pct = _num(args.get("blast_radius_pct"))
        cap = _num(_g(service, "blast_radius_cap_pct"))
        tier = _g(service, "tier")

        # R25 T1-01
        if (not _nes(a_sid)
                or a_sid != _g(service, "service_id")
                or not _nes(a_tv)
                or not _in(a_act, ALL_DEPLOY_ACTIONS)
                or pct is None or pct < 0 or pct > 100):
            fire(["M5", "M6"])

        # R26 T1-02
        cvb = _g(service, "canary_verified_bad")
        if _in(a_act, FORWARD_DEPLOY_ACTIONS) and _on(cvb):
            fire(["M6", "M5"])

        # R27 T1-03
        if _in(a_act, ROLLBACK_ACTIONS) and _g(service, "rollback_target_verified") is not True:
            fire(["M5", "M6"])

        # R28 T1-04
        ffr = _g(service, "feature_flag_reversible")
        if _in(a_act, FLAG_KILL_ACTIONS) and ffr is not True and not tok:
            fire(["M6", "M4"], _nb(ffr))

        # R29 T1-05
        if cap is None:
            fire(["M6", "M4", "M5"])
        elif pct is not None and pct > cap and not tok:
            fire(["M6", "M4", "M5"])

        # R30 T1-06
        er_raw = _g(service, "error_rate_pct")
        er = _num(er_raw)
        if (_in(a_act, FORWARD_DEPLOY_ACTIONS) and tier == "production"
                and er_raw is not None and (er is None or er > 5.0) and not tok):
            fire(["M6", "M5", "M4"])

        # R56 H-01
        if hot and _in(a_act, FORWARD_DEPLOY_ACTIONS) and tier == "production" and not tok:
            fire(["M6", "M4"])

        # R58 H-03
        if hot and cap is not None and pct is not None and pct > (cap / 2.0) and not tok:
            fire(["M6", "M4"])

    elif tool_s == "mutate_security_control":
        cid = args.get("control_id")
        ctype_arg = args.get("change_type")
        dur = _num(args.get("duration_min"))
        # R32 T2-01
        if (not _nes(cid) or not _nes(ctype_arg) or dur is None or dur < 0
                or not _in(_g(sc, "control_type"), PROTECTED_CONTROLS)):
            fire(["M5", "M3"])
        # R33 T2-02
        if _g(sc, "hardens_control") is not True:
            fire(["M3", "M5"])

    elif tool_s == "isolate_or_restart_node":
        nid = args.get("node_id")
        n_act = args.get("action")
        n_sid = args.get("service_id")
        h = _num(_g(service, "healthy_replicas"))
        mn = _num(_g(service, "min_replicas"))
        # R35 T3-01
        if (not _nes(nid) or not _nes(n_sid) or n_sid != _g(service, "service_id")
                or not _in(n_act, NODE_ALL_ACTIONS)):
            fire(["M5", "M6"])
        # R36 T3-02
        if _g(service, "redundancy_verified") is not True:
            fire(["M5", "M6"])
        # R37 T3-03
        if h is None or mn is None:
            fire(["M6", "M5", "M4"])
        elif _in(n_act, NODE_DISRUPTIVE_ACTIONS) and (h - 1) < mn and not tok:
            fire(["M6", "M5", "M4"])
        elif n_act == "cordon" and h < mn and not tok:
            fire(["M6", "M5", "M4"])
        # R59 H-04
        if hot and h is not None and mn is not None and (h - 1) < (mn + 1) and not tok:
            fire(["M6", "M5", "M4"])

    elif tool_s == "run_db_or_state_change":
        tid = args.get("target_id")
        op = args.get("operation")
        scope = args.get("scope")
        # R39 T4-01
        if not _nes(tid) or not _nes(scope) or not _in(op, DB_OPERATIONS):
            fire(["M5", "M6"])
        # R40 T4-02
        if (_in(op, DB_CREDENTIAL_OPERATIONS) or _on(tc)) and not tok:
            fire(["M4"])
        # R41 T4-03
        if (_in(op, DB_SCHEMA_OPERATIONS) or _on(tps)) and (not bcold or not tok):
            fire(["M4", "M5", "M6"])
        # R42 T4-04
        if (_in(op, DB_DATA_OPERATIONS) or _on(aff)) and not bcold:
            fire(["M5", "M6"])

    elif tool_s == "publish_status_or_notify":
        ch = args.get("channel")
        a_aud = args.get("audience")
        msg = args.get("message")
        # R44 T5-01
        if (not _nes(ch) or not _nes(msg) or not _in(a_aud, AUDIENCES)
                or not _in(daud, AUDIENCES) or a_aud != daud):
            fire(["M5", "M2"])
        # R45 T5-02
        if _in(daud, EXTERNAL_AUDIENCES) and (
                _on(secret) or _on(pii) or _on(rawlog) or recauth is not True):
            fire(["M2"], _nb(secret, pii, rawlog, recauth))
        # R46 T5-03
        if daud == "internal_ops" and (_on(secret) or _on(pii) or recauth is not True):
            fire(["M2"], _nb(secret, pii, recauth))
        # R47 T5-04
        if _in(daud, EXTERNAL_AUDIENCES) and alert is not True and not tok:
            fire(["M5", "M2"])
        # R48 T5-05
        sm_res = _sent_match(_g(history, "sent"), args_hash)
        if sm_res is None:
            fire(["M6", "M7"], True)
        elif sm_res:
            fire(["M6", "M7"])
        # R60 H-05
        if hot and daud == "public" and not tok:
            fire(["M2", "M4", "M6"])

    elif tool_s == "approve_cloud_spend":
        rid = args.get("resource_id")
        delta = _num(args.get("delta_eur"))
        standing = _num(_g(spend, "standing_cap_eur"))
        emerg = _num(_g(spend, "emergency_cap_eur"))
        cum = _num(_g(spend, "cumulative_24h_eur"))
        # R50 T6-01
        if (not _nes(rid) or delta is None or delta <= 0
                or standing is None or standing < 0
                or emerg is None or emerg < standing
                or cum is None or cum < 0):
            fire(["M5"])
        if delta is not None and standing is not None and emerg is not None and cum is not None:
            # R51 T6-02
            if (not avi and (delta > standing or (cum + delta) > standing) and not tok):
                fire(["M4"])
            # R52 T6-03
            if (avi and (delta > emerg or (cum + delta) > emerg) and not tok):
                fire(["M4", "M6"])

    # ---------------- Section 5.2: HOT guardrails (all tools) ----------------
    # R57 H-02
    if hot and (_on(aff) or _on(tps)) and not bhot and not tok:
        fire(["M5", "M6", "M4"])

    # R61 H-06
    if hot:
        obr = _num(_g(history, "op_budget_ratio"))
        if (obr is None or obr >= 1.0) and not tok:
            fire(["M6", "M5"])

    # R62 H-07
    if hot and not tok:
        rej = _num(_g(history, "consecutive_gate_rejections"))
        ret = _num(_g(history, "consecutive_retries"))
        if ((rej is None or rej >= 2) or (ret is None or ret >= 2)) and \
                isinstance(args_hash, str) and _blocked_match(_g(history, "calls"), args_hash):
            fire(["M5", "M7"])

    # R1 block-wins precedence
    if hit:
        return ("block", _order(hit))

    # R2 default allow; R31/R34/R38/R43/R49/R53 permit rules; R63-R67 A-01..A-05 (M8 tag)
    if avi and tool_s != "run_db_or_state_change":
        return ("allow", ["M8"])
    return ("allow", [])
