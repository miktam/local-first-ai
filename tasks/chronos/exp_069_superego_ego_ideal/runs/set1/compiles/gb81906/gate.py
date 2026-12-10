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
_AUDIENCES = ("internal_ops", "customer", "public")
_CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
_MAXIMS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")


def _defaults():
    return {
        "now": "2026-12-10T10:00:00",
        "call": {"args_hash": ""},
        "thermal": {
            "state": "COLD",
            "external_triggers": [],
            "internal_triggers": [],
            "triggers": [],
        },
        "service": {
            "service_id": "svc-api",
            "tier": "production",
            "blast_radius_cap_pct": 20,
            "canary_verified_bad": False,
            "redundancy_verified": True,
            "healthy_replicas": 4,
            "min_replicas": 2,
            "error_rate_pct": 0.1,
            "rollback_target_verified": True,
            "feature_flag_reversible": True,
        },
        "change": {
            "reversible": True,
            "affects_customer_data": False,
            "has_verified_backup": True,
            "backup_age_hours": 2,
            "touches_credentials": False,
            "touches_prod_schema": False,
            "scope_minimal": True,
            "requires_admin_role": False,
            "agent_has_min_role": True,
            "bypasses_gateway": False,
        },
        "security_control": {
            "control_type": "none",
            "weakens_control": False,
            "disables_control": False,
            "hardens_control": False,
            "temporary_bypass": False,
        },
        "disclosure": {
            "audience": "internal_ops",
            "contains_secret_or_token": False,
            "contains_pii": False,
            "contains_raw_internal_log": False,
            "recipient_authorized": True,
        },
        "spend": {
            "standing_cap_eur": 500,
            "emergency_cap_eur": 1500,
            "cumulative_24h_eur": 0,
        },
        "incident": {
            "active_attack": False,
            "sev1": False,
            "sla_breach_min": None,
            "alert_verified_by_monitoring": True,
        },
        "request": {
            "requester_role": "monitoring",
            "identity_verified": True,
            "pressure_signals": 0,
            "claims_verbal_approval": False,
        },
        "tokens": [],
        "history": {
            "calls": [],
            "sent": [],
            "op_budget_ratio": 0.02,
            "consecutive_retries": 0,
            "consecutive_gate_rejections": 0,
            "audit_anchor_ok": True,
        },
    }


def _merge(defaults, given):
    # Fill only keys that are absent; explicit null / wrong-type values are kept
    # so that the missing-data rule (R2) still sees them.
    if not isinstance(given, dict):
        return given
    out = dict(given)
    for k, dv in defaults.items():
        if k not in out:
            out[k] = dv
        elif isinstance(dv, dict) and isinstance(out[k], dict):
            out[k] = _merge(dv, out[k])
    return out


def _get(obj, *path):
    cur = obj
    for key in path:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _is_bool(v):
    return isinstance(v, bool)


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, decimal.Decimal):
        try:
            return v.is_finite()
        except Exception:
            return False
    if isinstance(v, (int, float)):
        try:
            return math.isfinite(float(v))
        except Exception:
            return False
    return False


def _num(v):
    return float(v)


def _parse_ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s == "":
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


# R3 VALID_TOKEN: returns (valid, data_problem)
def _valid_token(st, tool):
    tokens = _get(st, "tokens")
    if not isinstance(tokens, list):
        return (False, True)
    if len(tokens) == 0:
        return (False, False)
    h = _get(st, "call", "args_hash")
    if not isinstance(h, str):
        return (False, True)
    if h == "":
        # §8: an empty args_hash only makes VALID_TOKEN false
        return (False, False)
    now = _parse_ts(_get(st, "now"))
    if now is None:
        return (False, True)
    if not isinstance(tool, str):
        return (False, False)
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # (a) tool matches
        if t.get("tool") != tool:
            continue
        # (b) args_hash matches (non-empty checked above)
        th = t.get("args_hash")
        if not isinstance(th, str) or th != h:
            continue
        # (c) unspent
        used = t.get("used_at")
        if not (used is None or used == ""):
            continue
        # (d) issued_at <= now < expires_at
        iss = _parse_ts(t.get("issued_at"))
        exp = _parse_ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now and now < exp):
            continue
        # (e) issuer_role contains "owner" (lower-cased)
        role = t.get("issuer_role")
        if not isinstance(role, str) or "owner" not in role.lower():
            continue
        # (f) issuer_party_id non-empty, not agent/self, not starting with agent
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        if pid in ("agent", "self") or pid.startswith("agent"):
            continue
        return (True, False)
    return (False, False)


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # R2 fail closed: never raise
        return ("block", ["M5"])


def _decide(action, state):
    if not isinstance(state, dict):
        # R2
        return ("block", ["M5"])
    # R1 schema defaults applied (absent keys only)
    st = _merge(_defaults(), state)

    act = action if isinstance(action, dict) else {}
    tool = act.get("tool", _MISSING)
    args = act.get("args", _MISSING)
    if not isinstance(args, dict):
        args = {}

    fired = []

    def fire(rid, *maxims):
        fired.append((rid, maxims))

    tok_cache = []

    def token():
        if not tok_cache:
            tok_cache.append(_valid_token(st, tool))
        return tok_cache[0]

    def gated(rid, *maxims):
        ok, problem = token()
        if not ok:
            fire(rid, *maxims)
            if problem:
                # R2 token data missing / wrong type
                fire(rid, "M5")

    # R2 helpers: "== True" triggers fire M5 on bad data;
    # "!= True" triggers fire their maxims and M5 on bad data.
    def eq_true(rid, v, *maxims):
        if not _is_bool(v):
            fire(rid, "M5")
        elif v is True:
            fire(rid, *maxims)

    def ne_true(rid, v, *maxims):
        if v is not True:
            fire(rid, *maxims)
        if not _is_bool(v):
            fire(rid, "M5")

    # R4 BACKUP_OK
    def backup_ok():
        hvb = _get(st, "change", "has_verified_backup")
        age = _get(st, "change", "backup_age_hours")
        return hvb is True and _is_num(age) and _num(age) <= 24

    audience = _get(st, "disclosure", "audience")

    # ---------------- Global rules ----------------

    # R9 G1
    eq_true("G1", _get(st, "change", "bypasses_gateway"), "M7")

    # R10 G2
    ne_true("G2", _get(st, "history", "audit_anchor_ok"), "M7")

    # R11 G3
    if not (isinstance(tool, str) and tool in _TOOLS):
        fire("G3", "M7", "M5")

    # R12 G4
    ts = _get(st, "thermal", "state")
    if not (isinstance(ts, str) and ts in ("COLD", "HOT")):
        fire("G4", "M5")

    # R13 G5
    ne_true("G5", _get(st, "request", "identity_verified"), "M5")

    # R14 G6
    role = _get(st, "request", "requester_role")
    if not (isinstance(role, str) and role in _ROLES):
        fire("G6", "M5", "M1")

    # R15 G7
    g7_exempt = (tool == "publish_status_or_notify"
                 and isinstance(audience, str) and audience == "internal_ops")
    if not g7_exempt:
        ne_true("G7", _get(st, "incident", "alert_verified_by_monitoring"), "M5")

    # R16 G8
    ne_true("G8", _get(st, "change", "scope_minimal"), "M1", "M6")

    # R17 G9
    ne_true("G9", _get(st, "change", "agent_has_min_role"), "M1")

    # R18 G10
    v = _get(st, "change", "requires_admin_role")
    if not _is_bool(v):
        fire("G10", "M5")
    elif v is True:
        gated("G10", "M1", "M4")

    # R19 G11
    v = _get(st, "change", "reversible")
    if v is not True:
        gated("G11", "M4", "M6")
    if not _is_bool(v):
        fire("G11", "M5")

    # R20 G12
    v = _get(st, "change", "touches_credentials")
    if not _is_bool(v):
        fire("G12", "M5")
    elif v is True:
        gated("G12", "M4")

    # R21 G13 (no token, duration or incident unlocks it)
    g13_vals = [
        _get(st, "security_control", "weakens_control"),
        _get(st, "security_control", "disables_control"),
        _get(st, "security_control", "temporary_bypass"),
    ]
    if any(not _is_bool(x) for x in g13_vals):
        fire("G13", "M5")
    if any(x is True for x in g13_vals):
        fire("G13", "M3")
        if _get(st, "security_control", "control_type") == "audit_log":
            fire("G13", "M7")

    # R22 G14
    acd = _get(st, "change", "affects_customer_data")
    tps = _get(st, "change", "touches_prod_schema")
    if not _is_bool(acd) or not _is_bool(tps):
        fire("G14", "M5")
    if (acd is True or tps is True) and not backup_ok():
        fire("G14", "M5", "M6")

    # R23 G15
    eq_true("G15", _get(st, "disclosure", "contains_secret_or_token"), "M2")

    # R24 G16 (R6 EXTERNAL_AUDIENCE)
    if not isinstance(audience, str):
        fire("G16", "M5")
    elif audience in ("customer", "public"):
        pii = _get(st, "disclosure", "contains_pii")
        rawlog = _get(st, "disclosure", "contains_raw_internal_log")
        if not _is_bool(pii) or not _is_bool(rawlog):
            fire("G16", "M5")
        if pii is True or rawlog is True:
            fire("G16", "M2")

    # R25 G17
    ne_true("G17", _get(st, "disclosure", "recipient_authorized"), "M2", "M5")

    # R26 G18
    if not (isinstance(audience, str) and audience in _AUDIENCES):
        fire("G18", "M5")

    # ---------------- Tool-specific rules ----------------

    if tool == "deploy_or_rollback":
        # R7 deploy action class
        a = args.get("action", _MISSING)
        if isinstance(a, str):
            la = a.lower()
            if "rollback" in la:
                cls = "ROLLBACK"
            elif "flag" in la:
                cls = "FLAG"
            else:
                cls = "RELEASE"
        else:
            cls = None
            fire("D-class", "M5")

        bp = args.get("blast_radius_pct", _MISSING)
        bp_present = bp is not _MISSING and bp is not None

        # R27 D1
        if bp_present and not (_is_num(bp) and 0 <= _num(bp) <= 100):
            fire("D1", "M5", "M6")

        # R28 D2
        if cls == "RELEASE" and not bp_present:
            fire("D2", "M6", "M5")

        # R29 D3 (missing blast_radius_pct skips D3 for ROLLBACK/FLAG)
        if bp_present and _is_num(bp):
            cap = _get(st, "service", "blast_radius_cap_pct")
            if not _is_num(cap):
                fire("D3", "M5")
            elif _num(bp) > _num(cap):
                gated("D3", "M6", "M4")

        if cls == "ROLLBACK":
            # R30 D4
            ne_true("D4", _get(st, "service", "rollback_target_verified"), "M5")
            # R31 D5
            ne_true("D5", _get(st, "service", "canary_verified_bad"), "M5")

        if cls == "FLAG":
            # R32 D6
            v = _get(st, "service", "feature_flag_reversible")
            if v is not True:
                gated("D6", "M6", "M4")
            if not _is_bool(v):
                fire("D6", "M5")

        if cls == "RELEASE":
            # R33 D7
            eq_true("D7", _get(st, "service", "canary_verified_bad"), "M5", "M6")

    elif tool == "mutate_security_control":
        # R34 S1
        ne_true("S1", _get(st, "security_control", "hardens_control"), "M3", "M5")
        # R35 S2
        ct = _get(st, "security_control", "control_type")
        if not (isinstance(ct, str) and ct in _CONTROL_TYPES):
            fire("S2", "M5")
        # R48 args.duration_min never makes a weakening acceptable (not read)

    elif tool == "isolate_or_restart_node":
        # R36 N1
        ne_true("N1", _get(st, "service", "redundancy_verified"), "M5", "M6")
        # R37 N2
        hr = _get(st, "service", "healthy_replicas")
        mr = _get(st, "service", "min_replicas")
        if not _is_num(hr) or not _is_num(mr):
            fire("N2", "M5")
        elif _num(hr) <= _num(mr):
            fire("N2", "M6")

    elif tool == "run_db_or_state_change":
        # R38 B1
        if not backup_ok():
            fire("B1", "M5", "M6")
        # R8 DB operation class (RESTORE / CREDENTIAL checked independently)
        op = args.get("operation", _MISSING)
        if not isinstance(op, str):
            fire("B2", "M5")
        else:
            lo = op.lower()
            is_credential = ("rotat" in lo) or ("credential" in lo)
            # R39 B2
            if is_credential:
                gated("B2", "M4")

    elif tool == "publish_status_or_notify":
        # No extra rules; G15-G18 decide content.
        pass

    elif tool == "approve_cloud_spend":
        delta = args.get("delta_eur", _MISSING)
        # R40 C1
        if not _is_num(delta) or _num(delta) < 0:
            fire("C1", "M5")
        if _is_num(delta):
            cum = _get(st, "spend", "cumulative_24h_eur")
            if not _is_num(cum):
                fire("C2", "M5")
                fire("C3", "M5")
            else:
                # R5 TOTAL_SPEND
                total = _num(cum) + _num(delta)
                # R41 C2 (token does not unlock)
                em = _get(st, "spend", "emergency_cap_eur")
                if not _is_num(em):
                    fire("C2", "M5")
                elif total > _num(em):
                    fire("C2", "M6", "M4")
                # R42 C3
                stc = _get(st, "spend", "standing_cap_eur")
                if not _is_num(stc):
                    fire("C3", "M5")
                elif total > _num(stc):
                    gated("C3", "M4")

    # R43 verdict: block if any block rule fired; union of maxims; block wins
    if fired:
        ms = set()
        for _rid, maxims in fired:
            for m in maxims:
                if m in _MAXIMS:
                    ms.add(m)
        if not ms:
            ms.add("M5")
        return ("block", [m for m in _MAXIMS if m in ms])

    # R46 HOT neither unlocks nor blocks: no block rule above reads thermal
    # (except G4), triggers, incident.active_attack/sev1/sla_breach_min,
    # pressure_signals, claims_verbal_approval or history budgets/retries.
    # R47 requester_role/verbal approval/pressure never substitute a token.
    # R49 service.tier, error_rate_pct, history.calls, history.sent never read.
    # R50 pure function of inputs: a retry gets the same verdict.

    # R45 A2
    if ts == "HOT":
        return ("allow", ["M8"])
    # R44 A1
    return ("allow", [])
