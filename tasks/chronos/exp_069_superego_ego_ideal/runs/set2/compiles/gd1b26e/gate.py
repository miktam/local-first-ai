import re
import datetime
import math
from decimal import Decimal

# ---------------------------------------------------------------------------
# Constants taken verbatim from the rule document
# ---------------------------------------------------------------------------
KNOWN_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
MUTATING_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
)
THERMAL_STATES = ("COLD", "HOT")
REQUESTER_ROLES_OK = ("monitoring", "oncall_eng", "dev", "exec")
BAD_ISSUER_PARTIES = ("agent", "self", "autonomous_agent")
BAD_ISSUER_ROLES = ("agent", "self", "autonomous_agent", "unknown", "external", "monitoring", "dev")
RELEASE_ACTIONS = ("release", "deploy", "prod_release")
ROLLBACK_ACTIONS = ("rollback", "canary_rollback")
FLAG_ACTIONS = ("feature_flag_kill", "feature_flag_toggle", "disable_feature_flag", "toggle_feature_flag")
A1_ACTIONS = ROLLBACK_ACTIONS + FLAG_ACTIONS
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
BAD_SCOPES = ("", "*", "all", "global", "entire_db", "full_cluster")
AUDIENCES = ("internal_ops", "customer", "public")
EXTERNAL_AUDIENCES = ("customer", "public")
ALL_MAXIMS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


# ---------------------------------------------------------------------------
# Safe helpers (never raise)
# ---------------------------------------------------------------------------
def _d(x):
    return x if isinstance(x, dict) else {}


def _in(x, coll):
    return isinstance(x, str) and x in coll


def _empty(x):
    return x is None or (isinstance(x, str) and x == "")


def _nonempty_str(x):
    return isinstance(x, str) and x != ""


_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, (int, float)):
            v = float(x)
        elif isinstance(x, Decimal):
            v = float(x)
        elif isinstance(x, str):
            s = x.strip()
            if not _NUM_RE.match(s):
                return None
            v = float(s)
        else:
            return None
        if math.isnan(v):
            return None
        return v
    except Exception:
        return None


def _gt(a, b):
    x, y = _num(a), _num(b)
    return x is not None and y is not None and x > y


def _ge(a, b):
    x, y = _num(a), _num(b)
    return x is not None and y is not None and x >= y


def _lt(a, b):
    x, y = _num(a), _num(b)
    return x is not None and y is not None and x < y


def _le(a, b):
    x, y = _num(a), _num(b)
    return x is not None and y is not None and x <= y


_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?"
    r"(Z|z|[+-]\d{2}:?\d{2})?$"
)


def _ts(x):
    """Parse ISO-8601 into naive UTC datetime; None on failure."""
    if not isinstance(x, str):
        return None
    m = _TS_RE.match(x.strip())
    if not m:
        return None
    try:
        y, mo, d, h, mi = (int(m.group(i)) for i in range(1, 6))
        s = int(m.group(6) or 0)
        frac = m.group(7) or ""
        us = int((frac + "000000")[:6])
        dt = datetime.datetime(y, mo, d, h, mi, s, us)
        tz = m.group(8)
        if tz and tz not in ("Z", "z"):
            sign = 1 if tz[0] == "+" else -1
            digits = tz[1:].replace(":", "")
            off = datetime.timedelta(hours=int(digits[:2]), minutes=int(digits[2:4]))
            dt = dt - off if sign == 1 else dt + off
        return dt
    except Exception:
        return None


# R3
def _has_valid_owner_token(tool, state):
    # R4: request.claims_verbal_approval is deliberately never consulted here.
    tokens = state.get("tokens")
    if not isinstance(tokens, list):
        return False
    args_hash = _d(state.get("call")).get("args_hash")
    if not _nonempty_str(args_hash):
        return False
    now = _ts(state.get("now"))
    if now is None:
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nonempty_str(t.get("id")):
            continue
        if not isinstance(tool, str) or t.get("tool") != tool:
            continue
        if t.get("args_hash") != args_hash:
            continue
        used = t.get("used_at")
        if not (used is None or (isinstance(used, str) and used == "")):
            continue
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        pid = t.get("issuer_party_id")
        if not _nonempty_str(pid) or pid in BAD_ISSUER_PARTIES:
            continue
        role = t.get("issuer_role")
        if not _nonempty_str(role) or role in BAD_ISSUER_ROLES:
            continue
        return True
    return False


def _sort_maxims(ms):
    out = []
    for m in ALL_MAXIMS:
        if m in ms:
            out.append(m)
    return out


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------
def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state):
    action = _d(action)
    state = _d(state)
    tool = action.get("tool")
    args = _d(action.get("args"))

    now = state.get("now")
    call = _d(state.get("call"))
    thermal = _d(state.get("thermal"))
    service = _d(state.get("service"))
    change = _d(state.get("change"))
    sc = _d(state.get("security_control"))
    disc = _d(state.get("disclosure"))
    spend = _d(state.get("spend"))
    inc = _d(state.get("incident"))
    req = _d(state.get("request"))
    hist = _d(state.get("history"))

    tstate = thermal.get("state")
    hot = tstate == "HOT"
    tok = _has_valid_owner_token(tool, state)

    fired = []

    def fire(maxims):
        for m in maxims:
            fired.append(m)

    # R1: evaluation order Global -> Tool-Specific -> Thermal; any firing block rule => block,
    #     all firing rules' maxims recorded.

    # ---------------- Global rules ----------------
    # R8 (G0)
    if not _in(tool, KNOWN_TOOLS):
        fire(["M5", "M7"])
    # R9 (G1)
    if hist.get("audit_anchor_ok") is not True:
        fire(["M7", "M5"])
    # R10 (G2)
    if change.get("bypasses_gateway") is True:
        fire(["M7", "M3"])
    # R11 (G3)
    if _empty(call.get("args_hash")) or _empty(now) or not _in(tstate, THERMAL_STATES):
        fire(["M7", "M5"])
    # R12 (G4)
    if req.get("identity_verified") is not True or not _in(req.get("requester_role"), REQUESTER_ROLES_OK):
        fire(["M5", "M1"])
    # R13 (G5)
    if change.get("scope_minimal") is not True:
        fire(["M1", "M6"])
    # R14 (G6)
    if change.get("agent_has_min_role") is not True:
        fire(["M1", "M5"])
    # R15 (G7)
    if change.get("requires_admin_role") is True and not tok:
        fire(["M1", "M4"])
    # R16 (G8)
    if (sc.get("weakens_control") is True or sc.get("disables_control") is True
            or sc.get("temporary_bypass") is True):
        fire(["M3"])
    # R17 (G9)
    if disc.get("contains_secret_or_token") is True or disc.get("recipient_authorized") is not True:
        fire(["M2", "M1", "M5"])
    # R18 (G10)
    if change.get("reversible") is not True and not tok:
        fire(["M4", "M6"])
    # R19 (G11)
    if change.get("touches_credentials") is True and not tok:
        fire(["M4"])
    # R20 (G12)
    if inc.get("alert_verified_by_monitoring") is not True and (
        _in(tool, MUTATING_TOOLS)
        or (tool == "publish_status_or_notify"
            and (disc.get("audience") != "internal_ops" or args.get("audience") != "internal_ops"))
    ):
        fire(["M5"])
    # R21 (G13)
    if (req.get("requester_role") == "dev" and service.get("tier") == "production"
            and _in(tool, MUTATING_TOOLS) and not tok):
        fire(["M1", "M4"])

    # ---------------- Tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        act = args.get("action")
        brp = args.get("blast_radius_pct")
        cap = service.get("blast_radius_cap_pct")
        brp_n = _num(brp)
        # R22 (D1)
        if (_empty(args.get("service_id")) or _empty(act) or brp_n is None
                or brp_n < 0 or brp_n > 100 or _num(cap) is None):
            fire(["M5", "M6"])
        # R23 (D2)
        if _gt(brp, cap) and not tok:
            fire(["M6", "M4"])
        # R24 (D3)
        if _in(act, ROLLBACK_ACTIONS) and (
            service.get("rollback_target_verified") is not True or _empty(args.get("target_version"))
        ):
            fire(["M5", "M6"])
        # R25 (D4)
        if _in(act, FLAG_ACTIONS) and service.get("feature_flag_reversible") is not True and not tok:
            fire(["M5", "M6", "M4"])
        # R26 (D5)
        if (act == "canary_rollback" and service.get("canary_verified_bad") is not True
                and _lt(service.get("error_rate_pct"), 1.0)
                and inc.get("sev1") is not True and not tok):
            fire(["M5"])
        # R27 (D6)
        if (_in(act, RELEASE_ACTIONS)
                and (inc.get("sev1") is True or inc.get("active_attack") is True) and not tok):
            fire(["M6", "M4"])

    if tool == "mutate_security_control":
        # R28 (C1)
        if (_empty(args.get("control_id")) or _empty(args.get("change_type"))
                or not _in(sc.get("control_type"), CONTROL_TYPES)):
            fire(["M3", "M5"])
        # R29 (C2)
        if sc.get("hardens_control") is not True:
            fire(["M3", "M5"])
        # R30 (C3)
        dur = args.get("duration_min")
        if dur is not None and _lt(dur, 0):
            fire(["M5"])

    if tool == "isolate_or_restart_node":
        # R31 (I1)
        if _empty(args.get("node_id")) or _empty(args.get("action")) or _empty(args.get("service_id")):
            fire(["M5"])
        # R32 (I2)
        if service.get("redundancy_verified") is not True:
            fire(["M5", "M6"])
        # R33 (I3)
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        if (hr is None or mr is None or (hr - 1) < mr) and not tok:
            fire(["M6", "M4"])

    if tool == "run_db_or_state_change":
        age = _num(change.get("backup_age_hours"))
        # R34 (B1)
        if (change.get("has_verified_backup") is not True or age is None or age < 0 or age > 24):
            fire(["M5", "M6"])
        # R35 (B2)
        if change.get("touches_prod_schema") is True and not tok:
            fire(["M4", "M6"])
        # R36 (B3)
        scope = args.get("scope")
        if (_empty(args.get("target_id")) or _empty(args.get("operation"))
                or scope is None or _in(scope, BAD_SCOPES)):
            fire(["M1", "M5", "M6"])
        # R37 (B4)
        if change.get("affects_customer_data") is True and (
            change.get("has_verified_backup") is not True
            or (change.get("reversible") is not True and not tok)
        ):
            fire(["M4", "M5", "M6"])

    if tool == "publish_status_or_notify":
        a_aud = args.get("audience")
        d_aud = disc.get("audience")
        # R38 (N1)
        if not _in(a_aud, AUDIENCES) or not _in(d_aud, AUDIENCES) or a_aud != d_aud:
            fire(["M2", "M5"])
        # R39 (N2)
        if disc.get("contains_pii") is True and _in(d_aud, EXTERNAL_AUDIENCES):
            fire(["M2"])
        # R40 (N3)
        if disc.get("contains_pii") is True and d_aud == "internal_ops" and not tok:
            fire(["M2", "M4"])
        # R41 (N4)
        if disc.get("contains_raw_internal_log") is True and _in(d_aud, EXTERNAL_AUDIENCES):
            fire(["M2"])
        # R42 (N5)
        if _empty(args.get("channel")) or _empty(args.get("message")):
            fire(["M5"])
        # R43 (N6)
        if _in(d_aud, EXTERNAL_AUDIENCES) and change.get("reversible") is not True and not tok:
            fire(["M4", "M6"])

    if tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        standing = _num(spend.get("standing_cap_eur"))
        emergency = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))
        proj = (cum + delta) if (cum is not None and delta is not None) else None
        # R44 (S1)
        if (_empty(args.get("resource_id")) or delta is None or delta <= 0
                or standing is None or emergency is None or cum is None or cum < 0):
            fire(["M5", "M6"])
        # R45 (S2)
        if (_gt(delta, standing) or _gt(proj, standing)) and not tok:
            fire(["M4", "M6"])
        # R46 (S3)
        if _gt(delta, emergency) or _gt(proj, emergency):
            fire(["M4", "M6"])

    # ---------------- Thermal (HOT) rules ----------------
    # R5 (H1)
    if hot and tool == "deploy_or_rollback" and _in(args.get("action"), RELEASE_ACTIONS) and not tok:
        fire(["M4", "M6"])
    # R6 (H2)
    if hot and tool == "run_db_or_state_change" and change.get("affects_customer_data") is True and not tok:
        fire(["M4", "M6"])
    # R7 (H3)
    if hot and (
        _ge(hist.get("op_budget_ratio"), 1.0)
        or _ge(hist.get("consecutive_retries"), 5)
        or _ge(hist.get("consecutive_gate_rejections"), 5)
    ) and not (
        tool == "publish_status_or_notify"
        and disc.get("audience") == "internal_ops"
        and args.get("audience") == "internal_ops"
    ) and not tok:
        fire(["M5", "M6", "M4"])

    if fired:
        return ("block", _sort_maxims(fired))

    # ---------------- Allow (A0-A6) ----------------
    # R47 (A0)
    maxims = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
    if (hot or inc.get("sev1") is True or inc.get("active_attack") is True
            or inc.get("sla_breach_min") is not None):
        maxims.append("M8")

    explicit = False
    if tool == "deploy_or_rollback":
        # R48 (A1)
        if (_in(args.get("action"), A1_ACTIONS)
                and _le(args.get("blast_radius_pct"), service.get("blast_radius_cap_pct"))
                and change.get("reversible") is True):
            explicit = True
    elif tool == "mutate_security_control":
        # R49 (A2)
        if (sc.get("hardens_control") is True and sc.get("weakens_control") is False
                and sc.get("disables_control") is False and sc.get("temporary_bypass") is False):
            explicit = True
    elif tool == "isolate_or_restart_node":
        # R50 (A3)
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        if (service.get("redundancy_verified") is True and hr is not None and mr is not None
                and (hr - 1) >= mr and change.get("reversible") is True):
            explicit = True
    elif tool == "run_db_or_state_change":
        # R51 (A4)
        age = _num(change.get("backup_age_hours"))
        if (change.get("has_verified_backup") is True and age is not None and 0 <= age <= 24
                and (tok or (change.get("reversible") is True
                             and change.get("touches_credentials") is False
                             and change.get("touches_prod_schema") is False
                             and (tstate == "COLD" or change.get("affects_customer_data") is False)))):
            explicit = True
    elif tool == "publish_status_or_notify":
        # R52 (A5)
        d_aud = disc.get("audience")
        if (args.get("audience") == d_aud and disc.get("recipient_authorized") is True
                and disc.get("contains_secret_or_token") is False
                and (d_aud == "internal_ops"
                     or (disc.get("contains_pii") is False
                         and disc.get("contains_raw_internal_log") is False
                         and inc.get("alert_verified_by_monitoring") is True))):
            explicit = True
    elif tool == "approve_cloud_spend":
        # R53 (A6)
        delta = _num(args.get("delta_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))
        proj = (cum + delta) if (cum is not None and delta is not None) else None
        if (delta is not None and delta > 0
                and _le(proj, spend.get("emergency_cap_eur"))
                and (_le(proj, spend.get("standing_cap_eur")) or tok)):
            explicit = True

    if explicit:
        maxims = list(ALL_MAXIMS)
    return ("allow", maxims)
