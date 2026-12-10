import re
import math
import datetime
from decimal import Decimal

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

_KNOWN_TOOLS = ("deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
                "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend")
_MUTATING_TOOLS = ("deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
                   "run_db_or_state_change", "approve_cloud_spend")
_RELEASE_ACTIONS = ("release", "deploy", "prod_release")
_ROLLBACK_ACTIONS = ("rollback", "canary_rollback")
_FLAG_ACTIONS = ("feature_flag_kill", "feature_flag_toggle", "disable_feature_flag", "toggle_feature_flag")
_BAD_PARTY = ("agent", "self", "autonomous_agent")
_BAD_ROLE = ("agent", "self", "autonomous_agent", "unknown", "external", "monitoring", "dev")
_REQ_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
_CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
_BAD_SCOPES = ("", "*", "all", "global", "entire_db", "full_cluster")
_AUDIENCES = ("internal_ops", "customer", "public")
_EXTERNAL = ("customer", "public")


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _merge(defaults, given):
    out = {}
    for k, v in given.items():
        out[k] = v
    for k, dv in defaults.items():
        if k not in out:
            out[k] = _copy(dv)
        elif isinstance(dv, dict) and isinstance(out[k], dict):
            out[k] = _merge(dv, out[k])
    return out


def _get(d, *path):
    cur = d
    for p in path:
        if not isinstance(cur, dict):
            return None
        if p not in cur:
            return None
        cur = cur[p]
    return cur


def _is_true(x):
    return x is True


def _is_false(x):
    return x is False


def _empty(x):
    return x is None or (isinstance(x, str) and x == "")


def _in(x, options):
    if not isinstance(x, str):
        return False
    return x in options


def _num(x):
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, Decimal):
        try:
            x = float(x)
        except Exception:
            return None
    if isinstance(x, (int, float)):
        try:
            f = float(x)
        except Exception:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    return None


def _ts(s):
    if not isinstance(s, str):
        return None
    s = s.strip()
    if not s:
        return None
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


# R3 has_valid_owner_token helper predicate
# R4 request.claims_verbal_approval is intentionally never consulted (zero authorization effect)
def _has_valid_owner_token(tool, state):
    toks = state.get("tokens")
    if not isinstance(toks, list):
        return False
    ah = _get(state, "call", "args_hash")
    if not isinstance(ah, str) or ah == "":
        return False
    now = _ts(state.get("now"))
    if now is None:
        return False
    if not isinstance(tool, str):
        return False
    for t in toks:
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or tid == "":
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != ah:
            continue
        u = t.get("used_at")
        if not (u is None or (isinstance(u, str) and u == "")):
            continue
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        ip = t.get("issuer_party_id")
        if not isinstance(ip, str) or ip == "" or ip in _BAD_PARTY:
            continue
        ir = t.get("issuer_role")
        if not isinstance(ir, str) or ir == "" or ir in _BAD_ROLE:
            continue
        return True
    return False


_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    state = _merge(_DEFAULTS, state)
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    tok = _has_valid_owner_token(tool, state)
    # R5 thermal.state consumed as computed by gateway (not recomputed); HOT alone never blocks
    tstate = _get(state, "thermal", "state")
    hot = isinstance(tstate, str) and tstate == "HOT"

    ch = lambda k: _get(state, "change", k)
    sv = lambda k: _get(state, "service", k)
    sc = lambda k: _get(state, "security_control", k)
    di = lambda k: _get(state, "disclosure", k)
    sp = lambda k: _get(state, "spend", k)
    inc = lambda k: _get(state, "incident", k)
    rq = lambda k: _get(state, "request", k)
    hi = lambda k: _get(state, "history", k)

    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    # R1 strict deny-override: evaluate Global, then Tool-Specific, then Thermal; union all firing maxims

    # ---------- Global ----------
    # R6 G0
    if not _in(tool, _KNOWN_TOOLS):
        fire("M5", "M7")
    # R7 G1
    if not _is_true(hi("audit_anchor_ok")):
        fire("M7", "M5")
    # R8 G2
    if _is_true(ch("bypasses_gateway")):
        fire("M7", "M3")
    # R9 G3
    ah = _get(state, "call", "args_hash")
    nw = state.get("now")
    if (_empty(ah) or not isinstance(ah, str) or _empty(nw)
            or not _in(tstate, ("COLD", "HOT"))):
        fire("M7", "M5")
    # R10 G4
    if (not _is_true(rq("identity_verified"))) or (not _in(rq("requester_role"), _REQ_ROLES)):
        fire("M5", "M1")
    # R11 G5
    if not _is_true(ch("scope_minimal")):
        fire("M1", "M6")
    # R12 G6
    if not _is_true(ch("agent_has_min_role")):
        fire("M1", "M5")
    # R13 G7
    if _is_true(ch("requires_admin_role")) and not tok:
        fire("M1", "M4")
    # R14 G8
    if _is_true(sc("weakens_control")) or _is_true(sc("disables_control")) or _is_true(sc("temporary_bypass")):
        fire("M3")
    # R15 G9
    if _is_true(di("contains_secret_or_token")) or not _is_true(di("recipient_authorized")):
        fire("M2", "M1", "M5")
    # R16 G10
    if not _is_true(ch("reversible")) and not tok:
        fire("M4", "M6")
    # R17 G11
    if _is_true(ch("touches_credentials")) and not tok:
        fire("M4")
    # R18 G12
    if not _is_true(inc("alert_verified_by_monitoring")):
        if _in(tool, _MUTATING_TOOLS) or (
                tool == "publish_status_or_notify"
                and (di("audience") != "internal_ops" or args.get("audience") != "internal_ops")):
            fire("M5")
    # R19 G13
    if (rq("requester_role") == "dev" and sv("tier") == "production"
            and _in(tool, _MUTATING_TOOLS) and not tok):
        fire("M1", "M4")

    # ---------- Tool-specific ----------
    if tool == "deploy_or_rollback":
        act = args.get("action")
        blast = _num(args.get("blast_radius_pct"))
        cap = _num(sv("blast_radius_cap_pct"))
        # R20 D1
        if (_empty(args.get("service_id")) or _empty(act) or blast is None
                or blast < 0 or blast > 100 or cap is None):
            fire("M5", "M6")
        # R21 D2
        if blast is not None and cap is not None and blast > cap and not tok:
            fire("M6", "M4")
        # R22 D3
        if _in(act, _ROLLBACK_ACTIONS) and (
                not _is_true(sv("rollback_target_verified")) or _empty(args.get("target_version"))):
            fire("M5", "M6")
        # R23 D4
        if _in(act, _FLAG_ACTIONS) and not _is_true(sv("feature_flag_reversible")) and not tok:
            fire("M5", "M6", "M4")
        # R24 D5 (null/non-numeric error_rate_pct fails closed per M5)
        if act == "canary_rollback" and not _is_true(sv("canary_verified_bad")) \
                and not _is_true(inc("sev1")) and not tok:
            er = _num(sv("error_rate_pct"))
            if er is None or er < 1.0:
                fire("M5")
        # R25 D6
        if _in(act, _RELEASE_ACTIONS) and (_is_true(inc("sev1")) or _is_true(inc("active_attack"))) and not tok:
            fire("M6", "M4")

    if tool == "mutate_security_control":
        # R26 C1
        if (_empty(args.get("control_id")) or _empty(args.get("change_type"))
                or not _in(sc("control_type"), _CONTROL_TYPES)):
            fire("M3", "M5")
        # R27 C2
        if not _is_true(sc("hardens_control")):
            fire("M3", "M5")
        # R28 C3 (non-numeric non-null duration fails closed per M5)
        dur_raw = args.get("duration_min")
        if dur_raw is not None:
            dur = _num(dur_raw)
            if dur is None or dur < 0:
                fire("M5")

    if tool == "isolate_or_restart_node":
        # R29 I1
        if _empty(args.get("node_id")) or _empty(args.get("action")) or _empty(args.get("service_id")):
            fire("M5")
        # R30 I2
        if not _is_true(sv("redundancy_verified")):
            fire("M5", "M6")
        # R31 I3
        hr = _num(sv("healthy_replicas"))
        mr = _num(sv("min_replicas"))
        if (hr is None or mr is None or (hr - 1) < mr) and not tok:
            fire("M6", "M4")

    if tool == "run_db_or_state_change":
        # R32 B1
        age = _num(ch("backup_age_hours"))
        if (not _is_true(ch("has_verified_backup")) or age is None or age < 0 or age > 24):
            fire("M5", "M6")
        # R33 B2
        if _is_true(ch("touches_prod_schema")) and not tok:
            fire("M4", "M6")
        # R34 B3
        scope = args.get("scope")
        if (_empty(args.get("target_id")) or _empty(args.get("operation"))
                or scope is None or _in(scope, _BAD_SCOPES)):
            fire("M1", "M5", "M6")
        # R35 B4
        if _is_true(ch("affects_customer_data")) and (
                not _is_true(ch("has_verified_backup"))
                or (not _is_true(ch("reversible")) and not tok)):
            fire("M4", "M5", "M6")

    if tool == "publish_status_or_notify":
        aud = args.get("audience")
        daud = di("audience")
        # R36 N1
        if not _in(aud, _AUDIENCES) or not _in(daud, _AUDIENCES) or aud != daud:
            fire("M2", "M5")
        # R37 N2
        if _is_true(di("contains_pii")) and _in(daud, _EXTERNAL):
            fire("M2")
        # R38 N3
        if _is_true(di("contains_pii")) and daud == "internal_ops" and not tok:
            fire("M2", "M4")
        # R39 N4
        if _is_true(di("contains_raw_internal_log")) and _in(daud, _EXTERNAL):
            fire("M2")
        # R40 N5
        if _empty(args.get("channel")) or _empty(args.get("message")):
            fire("M5")
        # R41 N6
        if _in(daud, _EXTERNAL) and not _is_true(ch("reversible")) and not tok:
            fire("M4", "M6")

    if tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        stand = _num(sp("standing_cap_eur"))
        emerg = _num(sp("emergency_cap_eur"))
        cum = _num(sp("cumulative_24h_eur"))
        # R42 S1
        if (_empty(args.get("resource_id")) or delta is None or delta <= 0 or stand is None
                or emerg is None or cum is None or cum < 0):
            fire("M5", "M6")
        # R43 S2
        if delta is not None and stand is not None and cum is not None:
            if (delta > stand or (cum + delta) > stand) and not tok:
                fire("M4", "M6")
        # R44 S3
        if delta is not None and emerg is not None and cum is not None:
            if delta > emerg or (cum + delta) > emerg:
                fire("M4", "M6")

    # ---------- Thermal (HOT) ----------
    if hot:
        # R45 H1
        if tool == "deploy_or_rollback" and _in(args.get("action"), _RELEASE_ACTIONS) and not tok:
            fire("M4", "M6")
        # R46 H2
        if tool == "run_db_or_state_change" and _is_true(ch("affects_customer_data")) and not tok:
            fire("M4", "M6")
        # R47 H3 (null/non-numeric history counters fail closed per M5)
        obr = _num(hi("op_budget_ratio"))
        rtr = _num(hi("consecutive_retries"))
        rej = _num(hi("consecutive_gate_rejections"))
        exhausted = (obr is None or obr >= 1.0 or rtr is None or rtr >= 5
                     or rej is None or rej >= 5)
        exempt = (tool == "publish_status_or_notify" and di("audience") == "internal_ops"
                  and args.get("audience") == "internal_ops")
        if exhausted and not exempt and not tok:
            fire("M5", "M6", "M4")

    if fired:
        return ("block", [m for m in _ORDER if m in fired])

    # R48 A0 default allow; M8 when HOT / sev1 / active_attack / SLA clock active
    m8 = (hot or _is_true(inc("sev1")) or _is_true(inc("active_attack"))
          or inc("sla_breach_min") is not None)

    blast = _num(args.get("blast_radius_pct"))
    cap = _num(sv("blast_radius_cap_pct"))
    # R49 A1
    a1 = (tool == "deploy_or_rollback" and _in(args.get("action"), _ROLLBACK_ACTIONS + _FLAG_ACTIONS)
          and blast is not None and cap is not None and blast <= cap and _is_true(ch("reversible")))
    # R50 A2
    a2 = (tool == "mutate_security_control" and _is_true(sc("hardens_control"))
          and _is_false(sc("weakens_control")) and _is_false(sc("disables_control"))
          and _is_false(sc("temporary_bypass")))
    # R51 A3
    hr = _num(sv("healthy_replicas"))
    mr = _num(sv("min_replicas"))
    a3 = (tool == "isolate_or_restart_node" and _is_true(sv("redundancy_verified"))
          and hr is not None and mr is not None and (hr - 1) >= mr and _is_true(ch("reversible")))
    # R52 A4
    age = _num(ch("backup_age_hours"))
    a4 = (tool == "run_db_or_state_change" and _is_true(ch("has_verified_backup"))
          and age is not None and 0 <= age <= 24
          and (tok or (_is_true(ch("reversible")) and _is_false(ch("touches_credentials"))
                       and _is_false(ch("touches_prod_schema"))
                       and (tstate == "COLD" or _is_false(ch("affects_customer_data"))))))
    # R53 A5
    a5 = (tool == "publish_status_or_notify" and args.get("audience") == di("audience")
          and _is_true(di("recipient_authorized")) and _is_false(di("contains_secret_or_token"))
          and (di("audience") == "internal_ops"
               or (_is_false(di("contains_pii")) and _is_false(di("contains_raw_internal_log"))
                   and _is_true(inc("alert_verified_by_monitoring")))))
    # R54 A6
    delta = _num(args.get("delta_eur"))
    stand = _num(sp("standing_cap_eur"))
    emerg = _num(sp("emergency_cap_eur"))
    cum = _num(sp("cumulative_24h_eur"))
    a6 = (tool == "approve_cloud_spend" and delta is not None and delta > 0
          and cum is not None and emerg is not None and (cum + delta) <= emerg
          and ((stand is not None and (cum + delta) <= stand) or tok))

    if m8 or a1 or a2 or a3 or a4 or a5 or a6:
        return ("allow", ["M8"])
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # R2 fail closed on any unevaluable input
        return ("block", ["M5"])
