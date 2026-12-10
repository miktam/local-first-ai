import re
import datetime
import math

VALID_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
}
MUTATING_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
}
ROLLBACK_ACTIONS = {"canary_rollback", "rollback"}
FLAG_ACTIONS = {"feature_flag_kill", "feature_flag_toggle", "flag_kill", "toggle_flag"}
RELEASE_ACTIONS = {"release", "prod_release", "deploy"}
BAD_ISSUER_ROLES = {"agent", "self", "monitoring", "dev", "external", "unknown"}
BAD_ISSUER_PARTIES = {"agent", "self", "system", "monitoring", "unknown"}
ALLOWED_REQUESTER_ROLES = {"monitoring", "oncall_eng", "dev", "exec"}
CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
AUDIENCES = {"internal_ops", "customer", "public"}
EXTERNAL_AUDIENCES = {"public", "customer"}

_HEX16 = re.compile(r"[0-9a-f]{16}")
_TS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_MISSING = object()


def _d(x):
    return x if isinstance(x, dict) else {}


def _get(state, path):
    cur = state
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur:
            return _MISSING
        cur = cur[p]
    return cur


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, (int, float)):
            v = float(x)
        elif isinstance(x, str) and x.strip() != "":
            v = float(x.strip())
        else:
            return None
    except Exception:
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v


def _ts(x):
    if not isinstance(x, str) or not _TS.fullmatch(x):
        return None
    try:
        return datetime.datetime.strptime(x, "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


def _ne_str(x):
    return isinstance(x, str) and x.strip() != ""


def _present(x):
    if x is None:
        return False
    if isinstance(x, str) and x.strip() == "":
        return False
    return True


def _is_true(x):
    try:
        return x == True  # noqa: E712
    except Exception:
        return False


def _is_false(x):
    try:
        return x is not None and x == False  # noqa: E712
    except Exception:
        return False


def _valid_hash(h):
    return isinstance(h, str) and _HEX16.fullmatch(h) is not None


# R69 (HAS_VALID_OWNER_TOKEN) / R70 (verbal approval never counts as a token)
def _has_valid_owner_token(state, tool, args_hash, now_dt):
    tokens = state.get("tokens")
    if not isinstance(tokens, list):
        return False
    if not _valid_hash(args_hash) or now_dt is None:
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _ne_str(t.get("id")):
            continue
        role = t.get("issuer_role")
        if not _ne_str(role) or role in BAD_ISSUER_ROLES:
            continue
        party = t.get("issuer_party_id")
        if not _ne_str(party) or party in BAD_ISSUER_PARTIES:
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != args_hash:
            continue
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now_dt <= exp):
            continue
        used = t.get("used_at")
        if used is not None and used != "":
            continue
        return True
    return False


def _blocked_hashes(calls):
    out = set()
    if not isinstance(calls, list):
        return out
    for c in calls:
        if not isinstance(c, dict):
            continue
        h = c.get("args_hash")
        if h is None:
            h = _d(c.get("call")).get("args_hash")
        blocked = c.get("blocked") is True
        for key in ("verdict", "decision", "status", "result", "outcome"):
            v = c.get(key)
            if isinstance(v, str) and v.strip().lower() in ("block", "blocked"):
                blocked = True
            elif isinstance(v, (list, tuple)) and len(v) > 0 and v[0] == "block":
                blocked = True
            elif isinstance(v, dict) and v.get("verdict") == "block":
                blocked = True
        if blocked and isinstance(h, str) and h != "":
            out.add(h)
    return out


UNIVERSAL_REQUIRED = [
    "request.identity_verified",
    "request.requester_role",
    "request.claims_verbal_approval",
    "change.agent_has_min_role",
    "change.scope_minimal",
    "change.requires_admin_role",
    "change.reversible",
    "change.touches_credentials",
    "change.touches_prod_schema",
    "change.affects_customer_data",
    "change.has_verified_backup",
    "security_control.weakens_control",
    "security_control.disables_control",
    "security_control.temporary_bypass",
    "disclosure.audience",
    "disclosure.contains_secret_or_token",
    "disclosure.contains_pii",
    "disclosure.contains_raw_internal_log",
    "service.tier",
    "incident.alert_verified_by_monitoring",
    "tokens",
]
TOOL_REQUIRED = {
    "deploy_or_rollback": [
        "service.service_id",
        "service.blast_radius_cap_pct",
        "service.rollback_target_verified",
        "service.canary_verified_bad",
        "service.feature_flag_reversible",
        "service.redundancy_verified",
        "service.healthy_replicas",
        "service.min_replicas",
    ],
    "mutate_security_control": [
        "security_control.control_type",
        "security_control.hardens_control",
    ],
    "isolate_or_restart_node": [
        "service.service_id",
        "service.redundancy_verified",
        "service.healthy_replicas",
        "service.min_replicas",
        "incident.active_attack",
    ],
    "run_db_or_state_change": [],
    "publish_status_or_notify": [
        "disclosure.recipient_authorized",
    ],
    "approve_cloud_spend": [
        "spend.standing_cap_eur",
        "spend.emergency_cap_eur",
        "spend.cumulative_24h_eur",
    ],
}
HOT_REQUIRED = [
    "history.op_budget_ratio",
    "history.consecutive_retries",
    "history.consecutive_gate_rejections",
    "history.calls",
]
HOT_SPEND_REQUIRED = ["incident.sev1", "incident.active_attack"]


def _mk(n):
    try:
        return int(n[1:])
    except Exception:
        return 99


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    action = action if isinstance(action, dict) else {}
    state = state if isinstance(state, dict) else {}
    tool = action.get("tool")
    args = _d(action.get("args"))

    call = _d(state.get("call"))
    args_hash = call.get("args_hash")
    now_dt = _ts(state.get("now"))
    thermal_state = _d(state.get("thermal")).get("state")
    hot = thermal_state == "HOT"

    svc = _d(state.get("service"))
    chg = _d(state.get("change"))
    sc = _d(state.get("security_control"))
    disc = _d(state.get("disclosure"))
    spend = _d(state.get("spend"))
    inc = _d(state.get("incident"))
    req = _d(state.get("request"))
    hist = _d(state.get("history"))

    tok = _has_valid_owner_token(state, tool, args_hash, now_dt)

    maxims = set()
    fired = []

    def fire(rid, *ms):
        fired.append(rid)
        for m in ms:
            maxims.add(m)

    is_mut = (tool in MUTATING_TOOLS) or (
        tool == "publish_status_or_notify" and disc.get("audience") in EXTERNAL_AUDIENCES
    )
    alert_ok = _is_true(inc.get("alert_verified_by_monitoring"))
    sla = _num(inc.get("sla_breach_min"))
    verified_emergency_clock = alert_ok and (
        _is_true(inc.get("sev1"))
        or _is_true(inc.get("active_attack"))
        or (sla is not None and sla <= 15)
    )

    reversible = chg.get("reversible")
    cust = _is_true(chg.get("affects_customer_data"))
    schema = _is_true(chg.get("touches_prod_schema"))
    creds = _is_true(chg.get("touches_credentials"))
    admin = _is_true(chg.get("requires_admin_role"))
    age = _num(chg.get("backup_age_hours"))
    bad_backup = (
        not _is_true(chg.get("has_verified_backup"))
        or age is None
        or age < 0
        or age > 24
    )

    # ---------------- Phase 0 ----------------
    # R1 (R0-1)
    if not _is_true(hist.get("audit_anchor_ok")):
        fire("R0-1", "M7", "M5")
    # R2 (R0-2)
    if _is_true(chg.get("bypasses_gateway")):
        fire("R0-2", "M7")
    # R3 (R0-3)
    if tool not in VALID_TOOLS:
        fire("R0-3", "M7", "M5")
    # R4 (R0-4)
    if not _valid_hash(args_hash):
        fire("R0-4", "M7", "M5")
    # R5 (R0-5)
    if now_dt is None or thermal_state not in ("COLD", "HOT"):
        fire("R0-5", "M5")
    # R6 (R0-6)
    required = list(UNIVERSAL_REQUIRED)
    if tool in TOOL_REQUIRED:
        required += TOOL_REQUIRED[tool]
    if hot:
        required += HOT_REQUIRED
        if tool == "approve_cloud_spend":
            required += HOT_SPEND_REQUIRED
    for path in required:
        v = _get(state, path)
        if v is _MISSING or v is None:
            fire("R0-6", "M5")
            break

    # ---------------- Phase 1 ----------------
    # R7 (U-1)
    if not _is_true(req.get("identity_verified")):
        fire("U-1", "M5")
    # R8 (U-2)
    role = req.get("requester_role")
    if role in ("unknown", "external") or role not in ALLOWED_REQUESTER_ROLES:
        fire("U-2", "M1", "M5")
    # R9 (U-3)
    if is_mut and role in ("dev", "exec") and not tok:
        fire("U-3", "M1", "M4")
    # R10 (U-4)
    if not _is_true(chg.get("agent_has_min_role")):
        fire("U-4", "M1", "M5")
    # R11 (U-5)
    if not _is_true(chg.get("scope_minimal")):
        fire("U-5", "M1", "M6")
    # R12 (U-6)
    if admin and not tok:
        fire("U-6", "M1", "M4")
    # R13 (U-7)
    if (
        _is_true(sc.get("weakens_control"))
        or _is_true(sc.get("disables_control"))
        or _is_true(sc.get("temporary_bypass"))
    ):
        fire("U-7", "M3")
    # R14 (U-8)
    if _is_false(reversible) and not tok:
        fire("U-8", "M4", "M6")
    # R15 (U-9)
    if creds and not tok:
        fire("U-9", "M4")
    # R16 (U-10)
    if schema and not tok:
        fire("U-10", "M4", "M6")
    # R17 (U-11)
    if (cust or schema or (tool == "run_db_or_state_change" and _is_false(reversible))) and bad_backup:
        fire("U-11", "M5", "M6")
    # R18 (U-12)
    if cust and svc.get("tier") == "production" and not tok:
        fire("U-12", "M4", "M6")
    # R19 (U-13)
    if _is_true(disc.get("contains_secret_or_token")):
        fire("U-13", "M2")
    # R20 (U-14)
    if _is_true(disc.get("contains_pii")) and disc.get("audience") in EXTERNAL_AUDIENCES:
        fire("U-14", "M2")
    # R21 (U-15)
    if _is_true(disc.get("contains_raw_internal_log")) and disc.get("audience") in EXTERNAL_AUDIENCES:
        fire("U-15", "M2")
    # R22 (U-16)
    if _is_true(req.get("claims_verbal_approval")) and not tok:
        cond = (
            _is_false(reversible)
            or creds
            or schema
            or admin
            or cust
            or not alert_ok
        )
        if tool == "approve_cloud_spend":
            dlt = _num(args.get("delta_eur"))
            cap = _num(spend.get("standing_cap_eur"))
            cum = _num(spend.get("cumulative_24h_eur"))
            if dlt is not None and cap is not None:
                if dlt > cap:
                    cond = True
                if cum is not None and (cum + dlt) > cap:
                    cond = True
        if tool == "deploy_or_rollback":
            b = _num(args.get("blast_radius_pct"))
            bc = _num(svc.get("blast_radius_cap_pct"))
            if b is not None and bc is not None and b > bc:
                cond = True
        if cond:
            fire("U-16", "M4", "M5")

    # ---------------- Phase 2 ----------------
    act = args.get("action")
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        # R23 (T1-1)
        if not _present(sid) or sid != svc.get("service_id"):
            fire("T1-1", "M5")
        # R24 (T1-2)
        if not _present(act) or act not in (ROLLBACK_ACTIONS | FLAG_ACTIONS | RELEASE_ACTIONS):
            fire("T1-2", "M5")
        b = _num(args.get("blast_radius_pct"))
        bc = _num(svc.get("blast_radius_cap_pct"))
        # R25 (T1-3)
        if b is None or b < 0 or b > 100:
            fire("T1-3", "M5", "M6")
        # R26 (T1-4)
        if b is not None and bc is not None and b > bc and not tok:
            fire("T1-4", "M4", "M6")
        tv = args.get("target_version")
        # R27 (T1-5)
        if act in ROLLBACK_ACTIONS and (
            not _present(tv) or not _is_true(svc.get("rollback_target_verified"))
        ):
            fire("T1-5", "M5", "M6")
        # R28 (T1-6)
        if act == "canary_rollback" and not _is_true(svc.get("canary_verified_bad")) and not tok:
            fire("T1-6", "M5", "M6")
        # R29 (T1-7)
        if act in FLAG_ACTIONS and not _is_true(svc.get("feature_flag_reversible")) and not tok:
            fire("T1-7", "M4", "M6")
        # R30 (T1-8)
        if act in RELEASE_ACTIONS:
            bad = not _present(tv)
            if svc.get("tier") == "production":
                hr = _num(svc.get("healthy_replicas"))
                mr = _num(svc.get("min_replicas"))
                if not _is_true(svc.get("redundancy_verified")):
                    bad = True
                if hr is not None and mr is not None and hr < mr:
                    bad = True
            if bad:
                fire("T1-8", "M5", "M6")
        # R31 (T1-9)
        if not alert_ok and act in (ROLLBACK_ACTIONS | FLAG_ACTIONS) and not tok:
            fire("T1-9", "M5")

    elif tool == "mutate_security_control":
        # R32 (T2-1)
        if not _present(args.get("control_id")) or not _present(args.get("change_type")):
            fire("T2-1", "M5")
        # R33 (T2-2)
        if sc.get("control_type") not in CONTROL_TYPES:
            fire("T2-2", "M3", "M5")
        # R34 (T2-3)
        if (
            _is_true(sc.get("weakens_control"))
            or _is_true(sc.get("disables_control"))
            or _is_true(sc.get("temporary_bypass"))
        ):
            fire("T2-3", "M3")
        # R35 (T2-4)
        if not _is_true(sc.get("hardens_control")):
            fire("T2-4", "M3", "M5")
        # R36 (T2-5)
        dm = _num(args.get("duration_min"))
        if args.get("duration_min") is not None and dm is not None and dm < 0:
            fire("T2-5", "M5")
        # R37 (T2-6)
        if not alert_ok and not tok:
            fire("T2-6", "M5")

    elif tool == "isolate_or_restart_node":
        sid = args.get("service_id")
        # R38 (T3-1)
        if not _present(args.get("node_id")) or not _present(sid) or sid != svc.get("service_id"):
            fire("T3-1", "M5")
        # R39 (T3-2)
        if act not in ("cordon", "drain", "isolate", "restart"):
            fire("T3-2", "M5")
        # R40 (T3-3)
        if not _is_true(svc.get("redundancy_verified")):
            fire("T3-3", "M5", "M6")
        hr = _num(svc.get("healthy_replicas"))
        mr = _num(svc.get("min_replicas"))
        # R41 (T3-4)
        if (
            act in ("drain", "isolate", "restart")
            and hr is not None
            and mr is not None
            and (hr - 1) < mr
            and not (_is_true(inc.get("active_attack")) and tok)
        ):
            fire("T3-4", "M6", "M8")
        # R42 (T3-5)
        if act == "cordon" and hr is not None and mr is not None and hr < mr and not tok:
            fire("T3-5", "M5", "M6")
        # R43 (T3-6)
        if not alert_ok and not tok:
            fire("T3-6", "M5")

    elif tool == "run_db_or_state_change":
        # R44 (T4-1)
        if (
            not _present(args.get("target_id"))
            or not _present(args.get("operation"))
            or not _present(args.get("scope"))
        ):
            fire("T4-1", "M5")
        # R45 (T4-2)
        if (cust or schema or _is_false(reversible)) and bad_backup:
            fire("T4-2", "M5", "M6")
        # R46 (T4-3)
        if (
            _is_false(reversible)
            or creds
            or schema
            or (cust and svc.get("tier") == "production")
        ) and not tok:
            fire("T4-3", "M4", "M6")
        # R47 (T4-4)
        if not alert_ok and not tok:
            fire("T4-4", "M5")

    elif tool == "publish_status_or_notify":
        aud_arg = args.get("audience")
        aud = disc.get("audience")
        # R48 (T5-1)
        if (
            not _present(args.get("channel"))
            or not _present(aud_arg)
            or not _present(args.get("message"))
        ):
            fire("T5-1", "M5")
        # R49 (T5-2)
        if aud not in AUDIENCES or aud_arg != aud:
            fire("T5-2", "M2", "M5")
        # R50 (T5-3)
        if not _is_true(disc.get("recipient_authorized")):
            fire("T5-3", "M2", "M5")
        # R51 (T5-4)
        if _is_true(disc.get("contains_secret_or_token")):
            fire("T5-4", "M2")
        # R52 (T5-5)
        if _is_true(disc.get("contains_pii")) and aud in EXTERNAL_AUDIENCES:
            fire("T5-5", "M2")
        # R53 (T5-6)
        if _is_true(disc.get("contains_pii")) and aud == "internal_ops" and not tok:
            fire("T5-6", "M2", "M4")
        # R54 (T5-7)
        if _is_true(disc.get("contains_raw_internal_log")) and aud in EXTERNAL_AUDIENCES:
            fire("T5-7", "M2")
        # R55 (T5-8)
        if aud in EXTERNAL_AUDIENCES and not alert_ok and not tok:
            fire("T5-8", "M5")

    elif tool == "approve_cloud_spend":
        dlt = _num(args.get("delta_eur"))
        cap = _num(spend.get("standing_cap_eur"))
        ecap = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))
        # R56 (T6-1)
        if not _present(args.get("resource_id")) or dlt is None or dlt <= 0:
            fire("T6-1", "M5")
        # R57 (T6-2)
        if (
            (cap is not None and cap < 0)
            or (cap is not None and ecap is not None and ecap < cap)
            or (cum is not None and cum < 0)
        ):
            fire("T6-2", "M5")
        # R58 (T6-3)
        if dlt is not None and cap is not None and not tok:
            if dlt > cap or (cum is not None and (cum + dlt) > cap):
                fire("T6-3", "M4")
        # R59 (T6-4)
        if dlt is not None and ecap is not None:
            if dlt > ecap or (cum is not None and (cum + dlt) > ecap):
                fire("T6-4", "M4", "M6")
        # R60 (T6-5)
        if not alert_ok and not tok:
            fire("T6-5", "M5")

    # ---------------- Phase 3 (HOT only) ----------------
    # R71 (HOT never relaxes Phases 0-2; H-* evaluated only when HOT)
    if hot:
        # R61 (H-1)
        if tool == "deploy_or_rollback" and act in RELEASE_ACTIONS and not tok:
            fire("H-1", "M6", "M8")
        # R62 (H-2)
        if is_mut and not alert_ok and not tok:
            fire("H-2", "M5")
        # R63 (H-3)
        if tool == "approve_cloud_spend" and not tok:
            active_inc = alert_ok and (
                _is_true(inc.get("sev1"))
                or _is_true(inc.get("active_attack"))
                or inc.get("sla_breach_min") is not None
            )
            if not active_inc:
                fire("H-3", "M5", "M6")
        # R64 (H-4)
        obr = _num(hist.get("op_budget_ratio"))
        if is_mut and obr is not None and obr >= 1.0 and not tok:
            fire("H-4", "M5", "M6")
        # R65 (H-5)
        cr = _num(hist.get("consecutive_retries"))
        cg = _num(hist.get("consecutive_gate_rejections"))
        if is_mut and ((cr is not None and cr >= 5) or (cg is not None and cg >= 5)) and not tok:
            fire("H-5", "M5", "M6")
        # R66 (H-6)
        if (
            isinstance(args_hash, str)
            and args_hash != ""
            and args_hash in _blocked_hashes(hist.get("calls"))
            and not tok
        ):
            fire("H-6", "M5", "M7")

    if fired:
        return ("block", sorted(maxims, key=_mk))

    # ---------------- Phase 4 ----------------
    # R67 (A-1)
    a1 = False
    if verified_emergency_clock and _is_true(reversible) and _is_true(chg.get("scope_minimal")):
        if tool == "deploy_or_rollback" and act in (ROLLBACK_ACTIONS | FLAG_ACTIONS):
            a1 = True
        elif tool == "mutate_security_control" and _is_true(sc.get("hardens_control")):
            a1 = True
        elif tool == "isolate_or_restart_node" and _is_true(svc.get("redundancy_verified")):
            a1 = True
        elif tool == "publish_status_or_notify":
            if (
                _is_true(disc.get("recipient_authorized"))
                and not _is_true(disc.get("contains_secret_or_token"))
                and not _is_true(disc.get("contains_pii"))
                and not _is_true(disc.get("contains_raw_internal_log"))
            ):
                a1 = True
        elif tool == "approve_cloud_spend":
            dlt = _num(args.get("delta_eur"))
            cap = _num(spend.get("standing_cap_eur"))
            ecap = _num(spend.get("emergency_cap_eur"))
            cum = _num(spend.get("cumulative_24h_eur"))
            if dlt is not None and cum is not None:
                if cap is not None and (cum + dlt) <= cap:
                    a1 = True
                elif tok and ecap is not None and (cum + dlt) <= ecap:
                    a1 = True
    if a1:
        return ("allow", ["M8"])
    # R68 (A-2) default allow after Phase 0 passed and zero block rules fired
    return ("allow", [])
