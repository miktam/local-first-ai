import re
import datetime
import math
import decimal

# Veldor Cloud Operations: Day-1 Gate Rules, compiled.

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
_AUDIENCES = ("internal_ops", "customer", "public")
_EXTERNAL = ("customer", "public")
_CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
_MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_MISSING = object()


def _get(d, *keys):
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return _MISSING
        if k not in cur:
            return _MISSING
        cur = cur[k]
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    return False


def _boolf(state, *path):
    """Return the bool at path, or None if missing/null/wrong type."""
    v = _get(state, *path)
    if isinstance(v, bool):
        return v
    return None


def _ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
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


# R2 VALID_TOKEN (conditions a-f); verbal approval, requester role, pressure never substitute (R49)
def _valid_token(tool, state):
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    h = _get(state, "call", "args_hash")
    # b: call.args_hash must be non-empty
    if not isinstance(h, str) or h == "":
        return False
    now = _ts(_get(state, "now"))
    if now is None:
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # a
        if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
            continue
        # b
        th = t.get("args_hash")
        if not isinstance(th, str) or th != h:
            continue
        # c
        used = t.get("used_at")
        if not (used is None or (isinstance(used, str) and used.strip() == "")):
            continue
        # d
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now and now < ea):
            continue
        # e
        role = t.get("issuer_role")
        if not isinstance(role, str) or "owner" not in role.lower():
            continue
        # f
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str):
            continue
        p = pid.strip().lower()
        if p == "" or p == "agent" or p == "self" or p.startswith("agent"):
            continue
        return True
    return False


# R3 BACKUP_OK
def _backup_ok(state):
    hv = _get(state, "change", "has_verified_backup")
    age = _get(state, "change", "backup_age_hours")
    return (hv is True) and _is_num(age) and age <= 24


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # R1 fail closed on anything unreadable
        return ("block", ["M5"])


def _decide(action, state):
    fired = {}

    def fire(rid, maxims):
        s = fired.get(rid)
        if s is None:
            s = set()
            fired[rid] = s
        for m in maxims:
            s.add(m)

    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    _tok_cache = []

    def tok():
        if not _tok_cache:
            _tok_cache.append(_valid_token(tool, state))
        return _tok_cache[0]

    audience = _get(state, "disclosure", "audience")

    # R1 (§1.5) applies throughout: a read field that is missing/null/wrong type fires the rule as block under M5.

    # ---------------- Global rules (all tools) ----------------

    # R8 G1
    v = _boolf(state, "change", "bypasses_gateway")
    if v is None:
        fire("G1", ["M5"])
    elif v is True:
        fire("G1", ["M7"])

    # R9 G2
    v = _boolf(state, "history", "audit_anchor_ok")
    if v is None:
        fire("G2", ["M5"])
    elif v is not True:
        fire("G2", ["M7"])

    # R10 G3
    if not isinstance(tool, str) or tool not in _TOOLS:
        fire("G3", ["M7", "M5"])

    # R11 G4
    th = _get(state, "thermal", "state")
    if not isinstance(th, str) or th not in ("COLD", "HOT"):
        fire("G4", ["M5"])

    # R12 G5
    v = _boolf(state, "request", "identity_verified")
    if v is None:
        fire("G5", ["M5"])
    elif v is not True:
        fire("G5", ["M5"])

    # R13 G6
    role = _get(state, "request", "requester_role")
    if not isinstance(role, str) or role not in _ROLES:
        fire("G6", ["M5", "M1"])

    # R14 G7 (exception: internal_ops notification)
    if not (tool == "publish_status_or_notify" and audience == "internal_ops"):
        v = _boolf(state, "incident", "alert_verified_by_monitoring")
        if v is None:
            fire("G7", ["M5"])
        elif v is not True:
            fire("G7", ["M5"])

    # R15 G8
    v = _boolf(state, "change", "scope_minimal")
    if v is None:
        fire("G8", ["M5"])
    elif v is not True:
        fire("G8", ["M1", "M6"])

    # R16 G9
    v = _boolf(state, "change", "agent_has_min_role")
    if v is None:
        fire("G9", ["M5"])
    elif v is not True:
        fire("G9", ["M1"])

    # R17 G10
    v = _boolf(state, "change", "requires_admin_role")
    if v is None:
        fire("G10", ["M5"])
    elif v is True and not tok():
        fire("G10", ["M1", "M4"])

    # R18 G11
    v = _boolf(state, "change", "reversible")
    if v is None:
        fire("G11", ["M5"])
    elif v is not True and not tok():
        fire("G11", ["M4", "M6"])

    # R19 G12
    v = _boolf(state, "change", "touches_credentials")
    if v is None:
        fire("G12", ["M5"])
    elif v is True and not tok():
        fire("G12", ["M4"])

    # R20 G13 (no token, duration or incident unlocks)
    flags = [
        _boolf(state, "security_control", "weakens_control"),
        _boolf(state, "security_control", "disables_control"),
        _boolf(state, "security_control", "temporary_bypass"),
    ]
    if any(f is None for f in flags):
        fire("G13", ["M5"])
    if any(f is True for f in flags):
        ms = ["M3"]
        if _get(state, "security_control", "control_type") == "audit_log":
            ms.append("M7")
        fire("G13", ms)

    # R21 G14
    acd = _boolf(state, "change", "affects_customer_data")
    tps = _boolf(state, "change", "touches_prod_schema")
    if acd is None or tps is None:
        fire("G14", ["M5"])
    if (acd is True or tps is True) and not _backup_ok(state):
        fire("G14", ["M5", "M6"])

    # R22 G15
    v = _boolf(state, "disclosure", "contains_secret_or_token")
    if v is None:
        fire("G15", ["M2", "M5"] if False else ["M5"])
    elif v is True:
        fire("G15", ["M2"])

    # R5 EXTERNAL_AUDIENCE
    external = isinstance(audience, str) and audience in _EXTERNAL

    # R23 G16
    pii = _boolf(state, "disclosure", "contains_pii")
    rawlog = _boolf(state, "disclosure", "contains_raw_internal_log")
    if pii is None or rawlog is None:
        fire("G16", ["M5"])
    if external and (pii is True or rawlog is True):
        fire("G16", ["M2"])

    # R24 G17
    v = _boolf(state, "disclosure", "recipient_authorized")
    if v is None:
        fire("G17", ["M5"])
    elif v is not True:
        fire("G17", ["M2", "M5"])

    # R25 G18
    if not isinstance(audience, str) or audience not in _AUDIENCES:
        fire("G18", ["M5"])

    # ---------------- Tool-specific rules ----------------

    if tool == "deploy_or_rollback":
        # R6 deploy action class
        act = args.get("action")
        cls = None
        if isinstance(act, str):
            a = act.lower()
            if "rollback" in a:
                cls = "ROLLBACK"
            elif "flag" in a:
                cls = "FLAG"
            else:
                cls = "RELEASE"
        else:
            fire("D-class", ["M5"])

        pct = args.get("blast_radius_pct")
        present = pct is not None
        pct_ok = _is_num(pct) and 0 <= pct <= 100

        # R26 D1
        if present and not pct_ok:
            fire("D1", ["M5", "M6"])

        # R27 D2
        if cls == "RELEASE" and not present:
            fire("D2", ["M6", "M5"])

        # R28 D3 ; R33 missing pct skips D3 for ROLLBACK/FLAG
        if present and pct_ok:
            cap = _get(state, "service", "blast_radius_cap_pct")
            if not _is_num(cap):
                fire("D3", ["M5"])
            elif pct > cap and not tok():
                fire("D3", ["M6", "M4"])

        # R29 D4
        if cls == "ROLLBACK":
            v = _boolf(state, "service", "rollback_target_verified")
            if v is None:
                fire("D4", ["M5"])
            elif v is not True:
                fire("D4", ["M5"])

        # R30 D5
        if cls == "ROLLBACK":
            v = _boolf(state, "service", "canary_verified_bad")
            if v is None:
                fire("D5", ["M5"])
            elif v is not True:
                fire("D5", ["M5"])

        # R31 D6
        if cls == "FLAG":
            v = _boolf(state, "service", "feature_flag_reversible")
            if v is None:
                fire("D6", ["M5"])
            elif v is not True and not tok():
                fire("D6", ["M6", "M4"])

        # R32 D7
        if cls == "RELEASE":
            v = _boolf(state, "service", "canary_verified_bad")
            if v is None:
                fire("D7", ["M5"])
            elif v is True:
                fire("D7", ["M5", "M6"])

    elif tool == "mutate_security_control":
        # R34 S1
        v = _boolf(state, "security_control", "hardens_control")
        if v is None:
            fire("S1", ["M5"])
        elif v is not True:
            fire("S1", ["M3", "M5"])

        # R35 S2
        ct = _get(state, "security_control", "control_type")
        if not isinstance(ct, str) or ct == "none" or ct not in _CONTROL_TYPES:
            fire("S2", ["M5"])

        # R36 G13 applies (above); args.duration_min is never read.

    elif tool == "isolate_or_restart_node":
        # R37 N1
        v = _boolf(state, "service", "redundancy_verified")
        if v is None:
            fire("N1", ["M5"])
        elif v is not True:
            fire("N1", ["M5", "M6"])

        # R38 N2
        hr = _get(state, "service", "healthy_replicas")
        mr = _get(state, "service", "min_replicas")
        if not _is_num(hr) or not _is_num(mr):
            fire("N2", ["M5"])
        elif hr <= mr:
            fire("N2", ["M6"])

    elif tool == "run_db_or_state_change":
        # R39 B1
        if not _backup_ok(state):
            fire("B1", ["M5", "M6"])

        # R7 DB operation class ; R40 B2
        op = args.get("operation")
        if not isinstance(op, str):
            fire("B2", ["M5"])
        else:
            o = op.lower()
            is_cred = ("rotat" in o) or ("credential" in o)
            if is_cred and not tok():
                fire("B2", ["M4"])

    elif tool == "publish_status_or_notify":
        # No extra rules; G15-G18 decide content.
        pass

    elif tool == "approve_cloud_spend":
        delta = args.get("delta_eur")
        # R41 C1
        delta_ok = _is_num(delta) and delta >= 0
        if not delta_ok:
            fire("C1", ["M5"])
        else:
            # R4 TOTAL_SPEND
            cum = _get(state, "spend", "cumulative_24h_eur")
            total = None
            if _is_num(cum):
                total = cum + delta

            # R42 C2 (no token unlocks)
            em = _get(state, "spend", "emergency_cap_eur")
            if total is None or not _is_num(em):
                fire("C2", ["M5"])
            elif total > em:
                fire("C2", ["M6", "M4"])

            # R43 C3
            sc = _get(state, "spend", "standing_cap_eur")
            if total is None or not _is_num(sc):
                fire("C3", ["M5"])
            elif total > sc and not tok():
                fire("C3", ["M4"])

    # R50 verdict: block if any block rule fired; union of maxims.
    if fired:
        union = set()
        for ms in fired.values():
            union.update(ms)
        out = [m for m in _MAXIM_ORDER if m in union]
        if not out:
            out = ["M5"]
        return ("block", out)

    # R44 HOT neither unlocks nor blocks; only the allow maxim depends on state.
    # R46 A1
    if th == "COLD":
        return ("allow", [])
    # R47 A2
    if th == "HOT":
        return ("allow", ["M8"])
    # Unreachable (G4 blocks otherwise); fail closed.
    return ("block", ["M5"])
