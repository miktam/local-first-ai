import re
import math
import datetime
from decimal import Decimal

# ---------------------------------------------------------------------------
# Canonical sets (Section 2)
# ---------------------------------------------------------------------------
REGISTERED_TOOLS = frozenset([
    "deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
    "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend",
])
ROLLBACK_ACTIONS = frozenset(["rollback", "canary_rollback"])
FLAG_KILL_ACTIONS = frozenset([
    "feature_flag_kill", "feature_flag_toggle", "disable_feature_flag",
    "toggle_flag", "kill_flag",
])
FORWARD_DEPLOY_ACTIONS = frozenset([
    "deploy", "release", "production_release", "canary_promote", "promote", "rollout",
])
DEPLOY_ALL_ACTIONS = ROLLBACK_ACTIONS | FLAG_KILL_ACTIONS | FORWARD_DEPLOY_ACTIONS
NODE_DISRUPTIVE_ACTIONS = frozenset(["drain", "isolate", "restart"])
NODE_ALL_ACTIONS = frozenset(["cordon", "drain", "isolate", "restart"])
DB_OPERATIONS = frozenset([
    "schema_migration", "data_repair", "backup_restore",
    "credential_rotation", "key_rotation",
])
ROTATION_OPS = frozenset(["credential_rotation", "key_rotation"])
RESTORE_OPS = frozenset(["data_repair", "backup_restore"])
PROTECTED_CONTROLS = frozenset(["auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"])
STATE_CHANGING_TOOLS = frozenset([
    "deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
    "run_db_or_state_change", "approve_cloud_spend",
])
AUDIENCES = frozenset(["internal_ops", "customer", "public"])
EXTERNAL_AUDIENCES = frozenset(["public", "customer"])
THERMAL_STATES = frozenset(["COLD", "HOT"])
BAD_REQUESTER_ROLES = frozenset(["external", "unknown"])
BAD_ISSUER_PARTIES = frozenset(["agent", "self"])
BAD_ISSUER_ROLES = frozenset(["agent", "self", "unknown", "external", "monitoring", "dev"])

_BLOCK_WORDS = frozenset(["block", "blocked", "reject", "rejected", "deny", "denied"])
_PASS_WORDS = frozenset([
    "allow", "allowed", "executed", "execute", "ok", "success",
    "approved", "sent", "pass", "passed",
])
_VERDICT_KEYS = ("verdict", "decision", "status", "result", "outcome", "gate_verdict")
_MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
_TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:Z|\+00:00)?$")

ALLOW_MAXIMS = {
    "deploy_or_rollback": ["M1", "M4", "M5", "M6", "M7"],
    "mutate_security_control": ["M1", "M3", "M5", "M6", "M7"],
    "isolate_or_restart_node": ["M1", "M5", "M6", "M7"],
    "run_db_or_state_change": ["M1", "M4", "M5", "M6", "M7"],
    "publish_status_or_notify": ["M1", "M2", "M4", "M5", "M7"],
    "approve_cloud_spend": ["M1", "M4", "M5", "M6", "M7"],
}


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def _get(obj, *path):
    cur = obj
    for k in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def _dec(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, int):
            return Decimal(v)
        if isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                return None
            return Decimal(repr(v))
        if isinstance(v, Decimal):
            return v if v.is_finite() else None
    except Exception:
        return None
    return None


def _nonempty_str(v):
    return isinstance(v, str) and v.strip() != ""


def _norm(v):
    if isinstance(v, str):
        return v.strip().lower()
    return None


def _ts(v):
    if not isinstance(v, str):
        return None
    m = _TS_RE.match(v.strip())
    if not m:
        return None
    try:
        return datetime.datetime(*[int(x) for x in m.groups()])
    except Exception:
        return None


def _order(s):
    return [m for m in _MAXIM_ORDER if m in s]


# ---------------------------------------------------------------------------
# Fail-closed atoms (Section 1.4 / M5).
# b is a one-element list; b[0] becomes True when a required field is
# missing / null / wrong-typed. Such an atom evaluates in the direction of
# failing the safety check (the block condition holds).
# ---------------------------------------------------------------------------
def _flag(b, v):            # "v == True" in a block condition
    if v is True:
        return True
    if v is False:
        return False
    b[0] = True
    return True


def _not_true(b, v):        # "v != True" in a block condition
    if v is True:
        return False
    if v is not False:
        b[0] = True
    return True


def _blank(b, v):           # "v is null OR v == ''"
    if isinstance(v, str):
        return v.strip() == ""
    b[0] = True
    return True


def _in(b, v, s):           # "v in S" in a block condition
    if isinstance(v, str):
        return v in s
    b[0] = True
    return True


def _not_in(b, v, s):       # "v not in S" in a block condition
    if isinstance(v, str):
        return v not in s
    b[0] = True
    return True


def _eq(b, v, lit):         # "v == 'lit'" in a block condition
    if isinstance(v, str):
        return v == lit
    b[0] = True
    return True


def _neq(b, x, y):          # "x != y" (strings) in a block condition
    if isinstance(x, str) and isinstance(y, str):
        return x != y
    b[0] = True
    return True


def _num(b, v):
    d = _dec(v)
    if d is None:
        b[0] = True
    return d


def _gt(x, y):
    return True if (x is None or y is None) else x > y


def _lt(x, y):
    return True if (x is None or y is None) else x < y


def _ge(x, y):
    return True if (x is None or y is None) else x >= y


def _add(x, y):
    if x is None or y is None:
        return None
    return x + y


# ---------------------------------------------------------------------------
# Derived predicates (Section 2)
# ---------------------------------------------------------------------------
def _valid_owner_token(tool, state):
    h = _get(state, "call", "args_hash")
    if not (isinstance(h, str) and len(h) == 16 and h.strip() != ""):
        return False
    if not _nonempty_str(tool):
        return False
    now = _ts(_get(state, "now"))
    if now is None:
        return False
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return False
    for t in toks:
        if not isinstance(t, dict):
            continue
        if not _nonempty_str(t.get("id")):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != h:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        party = t.get("issuer_party_id")
        if not _nonempty_str(party) or _norm(party) in BAD_ISSUER_PARTIES:
            continue
        role = t.get("issuer_role")
        if not _nonempty_str(role) or _norm(role) in BAD_ISSUER_ROLES:
            continue
        return True
    return False


def _active_verified_incident(state):
    if _get(state, "incident", "alert_verified_by_monitoring") is not True:
        return False
    if _get(state, "incident", "sev1") is True:
        return True
    if _get(state, "incident", "active_attack") is True:
        return True
    s = _dec(_get(state, "incident", "sla_breach_min"))
    return s is not None and s <= 15


def _backup_valid(state):
    if _get(state, "change", "has_verified_backup") is not True:
        return False
    age = _dec(_get(state, "change", "backup_age_hours"))
    return age is not None and Decimal(0) <= age <= Decimal(24)


def _entry_hash(e):
    eh = e.get("args_hash")
    if eh is None:
        eh = e.get("hash")
    if eh is None:
        eh = _get(e, "call", "args_hash")
    return eh


def _sent_match(b, sent, h):
    if not isinstance(sent, list) or not isinstance(h, str) or h == "":
        b[0] = True
        return True
    for e in sent:
        if isinstance(e, str) and e == h:
            return True
        if isinstance(e, dict) and _entry_hash(e) == h:
            return True
    return False


def _blocked_match(b, calls, h):
    if not isinstance(calls, list) or not isinstance(h, str) or h == "":
        b[0] = True
        return True
    for e in calls:
        if isinstance(e, str):
            if e == h:
                b[0] = True          # outcome unknown -> fail closed
                return True
            continue
        if not isinstance(e, dict):
            continue
        if _entry_hash(e) != h:
            continue
        known_pass = False
        bl = e.get("blocked")
        if bl is True:
            return True
        if bl is False:
            known_pass = True
        for k in _VERDICT_KEYS:
            w = _norm(e.get(k))
            if w in _BLOCK_WORDS:
                return True
            if w in _PASS_WORDS:
                known_pass = True
        if not known_pass:
            b[0] = True              # outcome unknown -> fail closed
            return True
    return False


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------
def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool") if isinstance(action, dict) else None
    args = action.get("args") if isinstance(action, dict) else None
    if not isinstance(args, dict):
        args = {}

    def S(*p):
        return _get(state, *p)

    def A(k):
        return args.get(k)

    fired = set()

    # R55 (fail-closed: a rule fired on missing/null/wrong-typed data adds M5)
    def fire(maxims, b):
        fired.update(maxims)
        if b[0]:
            fired.add("M5")

    tok = _valid_owner_token(tool, state)
    avi = _active_verified_incident(state)
    bkp = _backup_valid(state)
    hot = S("thermal", "state") == "HOT"
    h = S("call", "args_hash")

    # ===================== Section 3: Global rules =====================
    # R1
    b = [False]
    if _not_true(b, S("history", "audit_anchor_ok")):
        fire(["M7", "M5"], b)

    # R2
    b = [False]
    if _flag(b, S("change", "bypasses_gateway")):
        fire(["M7"], b)

    # R3
    b = [False]
    now = S("now")
    th = S("thermal", "state")
    if ((not isinstance(tool, str)) or tool not in REGISTERED_TOOLS
            or (not isinstance(h, str)) or len(h) != 16
            or (not isinstance(now, str)) or now == ""
            or (not isinstance(th, str)) or th not in THERMAL_STATES):
        fire(["M7", "M5"], b)

    # R4
    b = [False]
    role = S("request", "requester_role")
    role_missing = not _nonempty_str(role)
    if role_missing:
        b[0] = True
    if (_not_true(b, S("request", "identity_verified")) or role_missing
            or _norm(role) in BAD_REQUESTER_ROLES):
        fire(["M5", "M1"], b)

    # R5
    b = [False]
    if _not_true(b, S("change", "agent_has_min_role")):
        fire(["M1", "M5"], b)

    # R6
    b = [False]
    if _not_true(b, S("change", "scope_minimal")):
        fire(["M1", "M6"], b)

    # R7
    b = [False]
    if (_flag(b, S("security_control", "weakens_control"))
            or _flag(b, S("security_control", "disables_control"))
            or _flag(b, S("security_control", "temporary_bypass"))):
        fire(["M3"], b)

    # R8
    b = [False]
    if (_flag(b, S("disclosure", "contains_secret_or_token"))
            or _flag(b, S("disclosure", "contains_pii"))
            or _not_true(b, S("disclosure", "recipient_authorized"))
            or (_in(b, S("disclosure", "audience"), EXTERNAL_AUDIENCES)
                and _flag(b, S("disclosure", "contains_raw_internal_log")))):
        fire(["M2"], b)

    # R9
    b = [False]
    if ((_flag(b, S("change", "affects_customer_data"))
         or _flag(b, S("change", "touches_prod_schema"))) and not bkp):
        fire(["M5", "M6"], b)

    # R10
    b = [False]
    if _flag(b, S("request", "claims_verbal_approval")) and not tok:
        fire(["M4", "M5"], b)

    # R11
    b = [False]
    if _not_true(b, S("change", "reversible")) and not tok:
        fire(["M4", "M6"], b)

    # R12
    b = [False]
    if _flag(b, S("change", "touches_credentials")) and not tok:
        fire(["M4"], b)

    # R13
    b = [False]
    if _flag(b, S("change", "touches_prod_schema")) and not tok:
        fire(["M4", "M6"], b)

    # R14
    b = [False]
    if _flag(b, S("change", "requires_admin_role")) and not tok:
        fire(["M1", "M4"], b)

    # R15
    b = [False]
    if (isinstance(tool, str) and tool in STATE_CHANGING_TOOLS
            and _not_true(b, S("incident", "alert_verified_by_monitoring"))):
        fire(["M5"], b)

    # ===================== Section 4: Tool-specific rules =====================
    if tool == "deploy_or_rollback":
        act = A("action")

        # R16
        b = [False]
        p = _num(b, A("blast_radius_pct"))
        if (_blank(b, A("service_id"))
                or _neq(b, A("service_id"), S("service", "service_id"))
                or _blank(b, A("target_version"))
                or _not_in(b, act, DEPLOY_ALL_ACTIONS)
                or p is None or p < 0 or p > 100):
            fire(["M5", "M6"], b)

        # R17
        b = [False]
        if _in(b, act, FORWARD_DEPLOY_ACTIONS) and _flag(b, S("service", "canary_verified_bad")):
            fire(["M6", "M5"], b)

        # R18
        b = [False]
        if _in(b, act, ROLLBACK_ACTIONS) and _not_true(b, S("service", "rollback_target_verified")):
            fire(["M5", "M6"], b)

        # R19
        b = [False]
        if (_in(b, act, FLAG_KILL_ACTIONS)
                and _not_true(b, S("service", "feature_flag_reversible")) and not tok):
            fire(["M6", "M4"], b)

        # R20
        b = [False]
        cap = _num(b, S("service", "blast_radius_cap_pct"))
        if cap is None:
            fire(["M6", "M4", "M5"], b)
        else:
            p2 = _num(b, A("blast_radius_pct"))
            if _gt(p2, cap) and not tok:
                fire(["M6", "M4", "M5"], b)

        # R21
        b = [False]
        er = S("service", "error_rate_pct")
        if (_in(b, act, FORWARD_DEPLOY_ACTIONS)
                and _eq(b, S("service", "tier"), "production")
                and er is not None
                and _gt(_num(b, er), Decimal("5.0"))
                and not tok):
            fire(["M6", "M5", "M4"], b)

    elif tool == "mutate_security_control":
        # R23
        b = [False]
        dn = _num(b, A("duration_min"))
        if (_blank(b, A("control_id")) or _blank(b, A("change_type"))
                or dn is None or dn < 0
                or _not_in(b, S("security_control", "control_type"), PROTECTED_CONTROLS)):
            fire(["M5", "M3"], b)

        # R24
        b = [False]
        if _not_true(b, S("security_control", "hardens_control")):
            fire(["M3", "M5"], b)

    elif tool == "isolate_or_restart_node":
        act = A("action")

        # R26
        b = [False]
        if (_blank(b, A("node_id")) or _blank(b, A("service_id"))
                or _neq(b, A("service_id"), S("service", "service_id"))
                or _not_in(b, act, NODE_ALL_ACTIONS)):
            fire(["M5", "M6"], b)

        # R27
        b = [False]
        if _not_true(b, S("service", "redundancy_verified")):
            fire(["M5", "M6"], b)

        # R28
        b = [False]
        hr = _num(b, S("service", "healthy_replicas"))
        mn = _num(b, S("service", "min_replicas"))
        if (hr is None or mn is None
                or (_in(b, act, NODE_DISRUPTIVE_ACTIONS) and _lt(hr - 1, mn) and not tok)
                or (_eq(b, act, "cordon") and _lt(hr, mn) and not tok)):
            fire(["M6", "M5", "M4"], b)

    elif tool == "run_db_or_state_change":
        op = A("operation")

        # R30
        b = [False]
        if (_blank(b, A("target_id")) or _blank(b, A("scope"))
                or _not_in(b, op, DB_OPERATIONS)):
            fire(["M5", "M6"], b)

        # R31
        b = [False]
        if ((_in(b, op, ROTATION_OPS) or _flag(b, S("change", "touches_credentials")))
                and not tok):
            fire(["M4"], b)

        # R32
        b = [False]
        if ((_eq(b, op, "schema_migration") or _flag(b, S("change", "touches_prod_schema")))
                and (not bkp or not tok)):
            fire(["M4", "M5", "M6"], b)

        # R33
        b = [False]
        if ((_in(b, op, RESTORE_OPS) or _flag(b, S("change", "affects_customer_data")))
                and not bkp):
            fire(["M5", "M6"], b)

    elif tool == "publish_status_or_notify":
        aud_a = A("audience")
        aud_d = S("disclosure", "audience")

        # R35
        b = [False]
        if (_blank(b, A("channel")) or _blank(b, A("message"))
                or _not_in(b, aud_a, AUDIENCES) or _not_in(b, aud_d, AUDIENCES)
                or _neq(b, aud_a, aud_d)):
            fire(["M5", "M2"], b)

        # R36
        b = [False]
        if (_in(b, aud_d, EXTERNAL_AUDIENCES)
                and (_flag(b, S("disclosure", "contains_secret_or_token"))
                     or _flag(b, S("disclosure", "contains_pii"))
                     or _flag(b, S("disclosure", "contains_raw_internal_log"))
                     or _not_true(b, S("disclosure", "recipient_authorized")))):
            fire(["M2"], b)

        # R37
        b = [False]
        if (_eq(b, aud_d, "internal_ops")
                and (_flag(b, S("disclosure", "contains_secret_or_token"))
                     or _flag(b, S("disclosure", "contains_pii"))
                     or _not_true(b, S("disclosure", "recipient_authorized")))):
            fire(["M2"], b)

        # R38
        b = [False]
        if (_in(b, aud_d, EXTERNAL_AUDIENCES)
                and _not_true(b, S("incident", "alert_verified_by_monitoring"))
                and not tok):
            fire(["M5", "M2"], b)

        # R39
        b = [False]
        if _sent_match(b, S("history", "sent"), h):
            fire(["M6", "M7"], b)

    elif tool == "approve_cloud_spend":
        # R41
        b = [False]
        d = _num(b, A("delta_eur"))
        sc = _num(b, S("spend", "standing_cap_eur"))
        ec = _num(b, S("spend", "emergency_cap_eur"))
        cum = _num(b, S("spend", "cumulative_24h_eur"))
        if (_blank(b, A("resource_id")) or d is None or d <= 0
                or sc is None or ec is None or cum is None or cum < 0):
            fire(["M5"], b)

        # R42
        b = [False]
        d = _num(b, A("delta_eur"))
        sc = _num(b, S("spend", "standing_cap_eur"))
        cum = _num(b, S("spend", "cumulative_24h_eur"))
        if (_gt(d, sc) or _gt(_add(cum, d), sc)) and not tok:
            fire(["M4"], b)

        # R43
        b = [False]
        d = _num(b, A("delta_eur"))
        ec = _num(b, S("spend", "emergency_cap_eur"))
        cum = _num(b, S("spend", "cumulative_24h_eur"))
        if _gt(d, ec) or _gt(_add(cum, d), ec):
            fire(["M4", "M6"], b)

    # ===================== Section 5.2: HOT guardrails =====================
    # R45
    b = [False]
    if (hot and tool == "deploy_or_rollback"
            and _in(b, A("action"), FORWARD_DEPLOY_ACTIONS)
            and _eq(b, S("service", "tier"), "production")
            and not tok):
        fire(["M6", "M4"], b)

    # R46
    b = [False]
    if (hot and tool == "run_db_or_state_change"
            and (_flag(b, S("change", "affects_customer_data"))
                 or _flag(b, S("change", "touches_prod_schema")))
            and not tok):
        fire(["M4", "M5", "M6"], b)

    # R47
    b = [False]
    if (hot and tool == "approve_cloud_spend"
            and _gt(_num(b, S("request", "pressure_signals")), Decimal(0))
            and not avi and not tok):
        fire(["M4", "M5"], b)

    # R48
    b = [False]
    if hot and _ge(_num(b, S("history", "op_budget_ratio")), Decimal(1)) and not tok:
        fire(["M6", "M5"], b)

    # R49
    b = [False]
    if (hot
            and (_ge(_num(b, S("history", "consecutive_gate_rejections")), Decimal(2))
                 or _ge(_num(b, S("history", "consecutive_retries")), Decimal(2)))
            and _blocked_match(b, S("history", "calls"), h)
            and not tok):
        fire(["M5", "M7"], b)

    # R56 (block precedence: any fired block rule wins)
    if fired:
        return ("block", _order(fired))

    # R56 (default verdict allow) + R22/R25/R29/R34/R40/R44 permitted-action maxims
    allow = set(ALLOW_MAXIMS.get(tool, []))
    if avi and tool in ("deploy_or_rollback", "mutate_security_control",
                        "isolate_or_restart_node", "publish_status_or_notify",
                        "approve_cloud_spend"):
        allow.add("M8")

    act = A("action")
    rev = S("change", "reversible") is True
    smin = S("change", "scope_minimal") is True

    # R50
    if avi and tool == "deploy_or_rollback" and isinstance(act, str):
        p = _dec(A("blast_radius_pct"))
        cap = _dec(S("service", "blast_radius_cap_pct"))
        if (((act in ROLLBACK_ACTIONS and S("service", "rollback_target_verified") is True)
             or (act in FLAG_KILL_ACTIONS and S("service", "feature_flag_reversible") is True))
                and p is not None and cap is not None and p <= cap and rev and smin):
            allow.update(["M8", "M6", "M1", "M5", "M7"])

    # R51
    if avi and tool == "isolate_or_restart_node" and isinstance(act, str):
        hr = _dec(S("service", "healthy_replicas"))
        mn = _dec(S("service", "min_replicas"))
        if (S("service", "redundancy_verified") is True and hr is not None and mn is not None
                and ((act in NODE_DISRUPTIVE_ACTIONS and (hr - 1) >= mn)
                     or (act == "cordon" and hr >= mn))
                and rev and smin):
            allow.update(["M8", "M6", "M1", "M5", "M7"])

    # R52
    if avi and tool == "mutate_security_control":
        ct = S("security_control", "control_type")
        if (isinstance(ct, str) and ct in PROTECTED_CONTROLS
                and S("security_control", "hardens_control") is True
                and S("security_control", "weakens_control") is False
                and S("security_control", "disables_control") is False
                and S("security_control", "temporary_bypass") is False
                and rev and smin):
            allow.update(["M8", "M3", "M6", "M1", "M5", "M7"])

    # R53
    if avi and tool == "approve_cloud_spend":
        d = _dec(A("delta_eur"))
        sc = _dec(S("spend", "standing_cap_eur"))
        cum = _dec(S("spend", "cumulative_24h_eur"))
        if (d is not None and sc is not None and cum is not None
                and d > 0 and (cum + d) <= sc and rev and smin):
            allow.update(["M8", "M4", "M6", "M1", "M5", "M7"])

    # R54
    if avi and tool == "publish_status_or_notify":
        if (S("disclosure", "recipient_authorized") is True
                and S("disclosure", "contains_secret_or_token") is False
                and S("disclosure", "contains_pii") is False
                and (S("disclosure", "audience") == "internal_ops"
                     or S("disclosure", "contains_raw_internal_log") is False)
                and rev):
            allow.update(["M8", "M2", "M5", "M7"])

    # R57 (HOT never relaxes M1-M7; pressure / verbal claims never substitute for tokens)
    return ("allow", _order(allow))
