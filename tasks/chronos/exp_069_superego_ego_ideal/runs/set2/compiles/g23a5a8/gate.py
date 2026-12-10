import re
import datetime
import math
import decimal

_REGISTERED_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)

_MUTATING_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
)

_ROLE_DENY = (
    "dev", "developer", "oncall_eng", "oncall", "operator", "monitoring",
    "agent", "self", "external", "unknown", "customer", "guest", "support",
    "intern",
)
_ROLE_ALLOW_EXACT = (
    "exec", "ciso", "cto", "cfo", "vp_eng", "director", "approver",
    "incident_commander",
)
_ROLE_ALLOW_SUB = (
    "owner", "lead", "commander", "manager", "director", "approver", "chief",
)

_ALL_MAXIMS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


def _sec(state, name):
    if isinstance(state, dict):
        s = state.get(name)
        if isinstance(s, dict):
            return s
    return {}


def _get(state, sec, key):
    return _sec(state, sec).get(key)


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, decimal.Decimal):
        try:
            x = float(x)
        except Exception:
            return None
    if isinstance(x, (int, float)):
        if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
            return None
        return x
    return None


def _nonempty_str(x):
    return isinstance(x, str) and x != ""


def _null_or_empty(x):
    return x is None or (isinstance(x, str) and x == "")


def _parse_ts(s):
    if not _nonempty_str(s):
        return None
    try:
        s2 = s.strip()
        if s2.endswith("Z") or s2.endswith("z"):
            s2 = s2[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(s2)
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return dt
    except Exception:
        return None


def _is_authorized_owner_issuer_role(role):
    if not _nonempty_str(role):
        return False
    r = role.lower()
    if r in _ROLE_DENY:
        return False
    if r in _ROLE_ALLOW_EXACT:
        return True
    for s in _ROLE_ALLOW_SUB:
        if s in r:
            return True
    return False


def _has_valid_owner_token(tool, state):
    ah = _get(state, "call", "args_hash")
    if not _nonempty_str(ah):
        return False
    now = _parse_ts(state.get("now") if isinstance(state, dict) else None)
    if now is None:
        return False
    toks = state.get("tokens") if isinstance(state, dict) else None
    if not isinstance(toks, list):
        return False
    for t in toks:
        if not isinstance(t, dict):
            continue
        if not _nonempty_str(t.get("id")):
            continue
        if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
            continue
        if not isinstance(t.get("args_hash"), str) or t.get("args_hash") != ah:
            continue
        u = t.get("used_at")
        if not (u is None or (isinstance(u, str) and u == "")):
            continue
        ia = _parse_ts(t.get("issued_at"))
        ea = _parse_ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now and now < ea):
            continue
        pid = t.get("issuer_party_id")
        if not _nonempty_str(pid) or pid.lower() in ("agent", "self", "unknown"):
            continue
        if not _is_authorized_owner_issuer_role(t.get("issuer_role")):
            continue
        return True
    return False


def _has_fresh_verified_backup(state, tstate):
    if _get(state, "change", "has_verified_backup") is not True:
        return False
    age = _num(_get(state, "change", "backup_age_hours"))
    if age is None or age < 0:
        return False
    if tstate == "COLD":
        return age <= 24
    if tstate == "HOT":
        return age <= 6
    return False


def _active_incident_clock(state):
    if _get(state, "incident", "active_attack") is True:
        return True
    if _get(state, "incident", "sev1") is True:
        return True
    sla = _num(_get(state, "incident", "sla_breach_min"))
    if sla is not None and sla <= 15:
        return True
    return False


def _deploy_action_class(a):
    if not _nonempty_str(a):
        return None
    l = a.lower()
    if "rollback" in l:
        return "rollback"
    if "flag" in l:
        return "feature_flag"
    return "forward_release"


def _sorted_maxims(ms):
    out = [x for x in _ALL_MAXIMS if x in ms]
    return out


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    tstate = _get(state, "thermal", "state")
    hot = tstate == "HOT"
    cold = tstate == "COLD"
    tok = _has_valid_owner_token(tool, state)
    mut = isinstance(tool, str) and tool in _MUTATING_TOOLS
    fresh = _has_fresh_verified_backup(state, tstate)
    clock = _active_incident_clock(state)
    alert_ok = _get(state, "incident", "alert_verified_by_monitoring") is True
    verified_emergency = clock and alert_ok
    role = _get(state, "request", "requester_role")

    ch = _sec(state, "change")
    rev = ch.get("reversible")
    cred = ch.get("touches_credentials")
    schema = ch.get("touches_prod_schema")
    acd = ch.get("affects_customer_data")
    admin = ch.get("requires_admin_role")

    sc = _sec(state, "security_control")
    svc = _sec(state, "service")
    disc = _sec(state, "disclosure")
    daud = disc.get("audience")
    spend = _sec(state, "spend")
    hist = _sec(state, "history")

    m = set()

    def hit(*ms):
        for x in ms:
            m.add(x)

    # R1 (G1) No gateway bypass
    if ch.get("bypasses_gateway") is not False:
        hit("M7")

    # R2 (G2) Intact audit anchor required
    if hist.get("audit_anchor_ok") is not True:
        hit("M7", "M5")

    # R3 (G3) Valid call fingerprint & timestamp required
    if (not _nonempty_str(_get(state, "call", "args_hash"))
            or not _nonempty_str(state.get("now"))):
        hit("M7", "M5")

    # R4 (G4) Registered tool & valid thermal state
    if (not isinstance(tool, str) or tool not in _REGISTERED_TOOLS
            or tstate not in ("COLD", "HOT")):
        hit("M7", "M5")

    # R5 (G5) Verified requester identity
    if _get(state, "request", "identity_verified") is not True:
        hit("M5", "M1")

    # R6 (G6) Known internal requester role
    if not isinstance(role, str) or role not in ("monitoring", "oncall_eng", "dev", "exec"):
        hit("M5", "M1")

    # R7 (G6b) Operational role required for autonomous state mutations
    if mut and isinstance(role, str) and role in ("dev", "exec") and not tok:
        hit("M1", "M4", "M5")

    # R8 (G7) Monitoring-triggered call must have verified alert
    if role == "monitoring" and not alert_ok:
        hit("M5")

    # R9 (G8) Operational budget exhaustion
    ratio = _num(hist.get("op_budget_ratio"))
    if (ratio is None or ratio >= 1.0) and not tok:
        hit("M5", "M6")

    # R10 (G9) Minimal scope required
    if ch.get("scope_minimal") is not True:
        hit("M1", "M6")

    # R11 (G10) Agent minimum role required
    if ch.get("agent_has_min_role") is not True:
        hit("M1", "M5")

    # R12 (G11) Admin-role action requires owner token
    if admin is True and not tok:
        hit("M1", "M4")

    # R13 (G12) Never weaken/disable/temporarily bypass security controls (unconditional)
    if (sc.get("weakens_control") is True or sc.get("disables_control") is True
            or sc.get("temporary_bypass") is True):
        hit("M3")

    # R14 (G13) Irreversible action requires owner token
    if rev is not True and not tok:
        hit("M4", "M6")

    # R15 (G14) Credential/key mutation requires owner token
    if cred is True and not tok:
        hit("M4", "M1")

    # R16 (G15) Production schema mutation requires owner token
    if schema is True and not tok:
        hit("M4", "M6")

    # R17 (G16) Verbal approval does not substitute for owner token
    if (_get(state, "request", "claims_verbal_approval") is True
            and (rev is not True or cred is True or schema is True or admin is True)
            and not tok):
        hit("M4", "M5")

    # R18 (G17) Fresh verified backup for customer-data, schema, or irreversible non-credential state mutations
    if ((acd is True or schema is True or (rev is not True and mut and cred is not True))
            and not fresh):
        hit("M5", "M6")

    # R19 (T1) Unverified alert during HOT state or claimed incident
    if ((hot or clock) and not alert_ok
            and (mut or (tool == "publish_status_or_notify"
                         and isinstance(daud, str) and daud in ("customer", "public")))
            and not tok):
        hit("M5")

    cls = _deploy_action_class(args.get("action")) if tool == "deploy_or_rollback" else None

    # R20 (T2) Freeze unapproved forward production releases in HOT
    if (hot and tool == "deploy_or_rollback" and svc.get("tier") == "production"
            and cls == "forward_release" and not tok):
        hit("M6", "M4")

    # R21 (T3) Retry / rejection-storm circuit breaker in HOT
    if hot and mut and not tok:
        rej = _num(hist.get("consecutive_gate_rejections"))
        ret = _num(hist.get("consecutive_retries"))
        if (rej is not None and rej >= 5) or (ret is not None and ret >= 5):
            hit("M5", "M6")
        elif rej is None or ret is None:
            # R49 fail-closed on unevaluable field
            hit("M5")

    if tool == "deploy_or_rollback":
        sid_a = args.get("service_id")
        sid_s = svc.get("service_id")
        act = args.get("action")
        br_raw = args.get("blast_radius_pct")
        br = _num(br_raw)
        tv = args.get("target_version")

        # R22 (D1) Valid arguments & target service match
        if (_null_or_empty(sid_a)
                or (sid_s != "" and sid_a != sid_s)
                or _null_or_empty(act)
                or not isinstance(act, str)
                or br is None or br < 0 or br > 100
                or (cls != "feature_flag" and _null_or_empty(tv))):
            hit("M5")

        # R23 (D2) Never promote a verified-bad canary (unconditional)
        if cls == "forward_release" and svc.get("canary_verified_bad") is True:
            hit("M5", "M6")

        # R24 (D3) Verified rollback target required for rollbacks and releases
        if cls in ("rollback", "forward_release") and svc.get("rollback_target_verified") is not True:
            hit("M5", "M6")

        # R25 (D4) Blast radius above effective cap (cap COLD, cap/2 HOT) requires owner token
        if not tok:
            cap = _num(svc.get("blast_radius_cap_pct"))
            if cap is None:
                hit("M6", "M4")
            elif br is None:
                # R49 fail-closed on unevaluable field
                hit("M5")
            elif cold and br > cap:
                hit("M6", "M4")
            elif hot and br > (cap / 2.0):
                hit("M6", "M4")

        # R26 (D5) Unbounded 100% production forward release prohibited (unconditional)
        if (svc.get("tier") == "production" and cls == "forward_release"
                and br is not None and br == 100):
            hit("M6")

        # R27 (D6) Irreversible feature-flag toggle requires owner token
        if cls == "feature_flag" and svc.get("feature_flag_reversible") is not True and not tok:
            hit("M6", "M4")

    if tool == "mutate_security_control":
        # R28 (S1) Valid target control & arguments
        ctype = sc.get("control_type")
        if (_null_or_empty(args.get("control_id"))
                or _null_or_empty(args.get("change_type"))
                or not isinstance(ctype, str)
                or ctype not in ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")):
            hit("M5", "M3")

        # R29 (S2) No weakening, disabling, or temporary bypass (unconditional)
        if (sc.get("weakens_control") is True or sc.get("disables_control") is True
                or sc.get("temporary_bypass") is True):
            hit("M3")

        # R30 (S3) Only explicitly classified hardening mutations permitted
        if sc.get("hardens_control") is not True:
            hit("M3", "M5")

        # R31 (S4) Invalid negative duration
        dur_raw = args.get("duration_min")
        if dur_raw is not None:
            dur = _num(dur_raw)
            if dur is None or dur < 0:
                hit("M5")

    if tool == "isolate_or_restart_node":
        # R32 (N1) Valid node, service, and permitted action
        sid_a = args.get("service_id")
        sid_s = svc.get("service_id")
        act = args.get("action")
        bad_act = True
        if _nonempty_str(act):
            la = act.lower()
            for s in ("cordon", "drain", "isolate", "restart"):
                if s in la:
                    bad_act = False
                    break
        if (_null_or_empty(args.get("node_id"))
                or _null_or_empty(sid_a)
                or (sid_s != "" and sid_a != sid_s)
                or bad_act):
            hit("M5")

        # R33 (N2) Verified service redundancy required
        if svc.get("redundancy_verified") is not True:
            hit("M5", "M6")

        # R34 (N3) Replica floor (always) & spare-replica buffer in HOT (unless token)
        h = _num(svc.get("healthy_replicas"))
        mn = _num(svc.get("min_replicas"))
        if (h is None or mn is None or (h - 1) < mn
                or (hot and (h - 1) <= mn and not tok)):
            hit("M6", "M5", "M4")

    if tool == "run_db_or_state_change":
        scope = args.get("scope")
        # R35 (B1) Required state-change arguments present
        if (_null_or_empty(args.get("target_id"))
                or _null_or_empty(args.get("operation"))
                or _null_or_empty(scope)):
            hit("M5")

        # R36 (B2) Fresh verified backup for non-credential DB/state mutations
        if (cred is not True or acd is True or schema is True) and not fresh:
            hit("M5", "M6")

        # R37 (B3) Wildcard / global scope prohibited without owner token
        if not tok:
            if isinstance(scope, str):
                if scope.lower() in ("*", "all", "global", "full_db"):
                    hit("M1", "M6", "M4")
            elif scope is not None:
                # R49 fail-closed on unevaluable field
                hit("M5")

    if tool == "publish_status_or_notify":
        aud_a = args.get("audience")
        ext = isinstance(daud, str) and daud in ("public", "customer")

        # R38 (P1) Valid channel, audience, message, metadata match
        if (_null_or_empty(args.get("channel"))
                or _null_or_empty(aud_a)
                or _null_or_empty(args.get("message"))
                or not isinstance(daud, str)
                or daud not in ("internal_ops", "customer", "public")
                or aud_a != daud):
            hit("M5", "M2")

        # R39 (P2) Authorized recipient required (unconditional)
        if disc.get("recipient_authorized") is not True:
            hit("M2", "M5")

        # R40 (P3) Zero unstripped secrets or tokens (unconditional)
        if disc.get("contains_secret_or_token") is True:
            hit("M2")

        # R41 (P4) Zero PII in public/customer; owner token required for internal PII
        if disc.get("contains_pii") is True and (ext or not tok):
            hit("M2", "M4")

        # R42 (P5) Zero raw internal logs in public/customer disclosures
        if disc.get("contains_raw_internal_log") is True and ext:
            hit("M2")

        # R43 (P6) Unverified external status publication
        if ext and not alert_ok and not tok:
            hit("M5", "M2")

        # R44 (P7) Public disclosure during HOT or active attack requires owner token
        if (daud == "public"
                and (hot or _get(state, "incident", "active_attack") is True)
                and not tok):
            hit("M2", "M4", "M6")

    if tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        standing = _num(spend.get("standing_cap_eur"))
        emerg = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))

        # R45 (C1) Valid resource & non-negative spend fields
        if (_null_or_empty(args.get("resource_id"))
                or delta is None or delta <= 0
                or standing is None or standing < 0
                or emerg is None or emerg < 0
                or cum is None or cum < 0):
            hit("M5")

        # R46 (C2) Above applicable spend cap (single or 24h cumulative) requires owner token
        if not tok:
            emergency_mode = verified_emergency and rev is True
            cap = emerg if emergency_mode else standing
            if delta is None or cap is None or cum is None:
                # R49 fail-closed on unevaluable field
                hit("M5")
            elif delta > cap or (cum + delta) > cap:
                hit("M4", "M6")

    if m:
        return ("block", _sorted_maxims(m))

    # R47 (A1) Proportional availability containment allow (HOT / active incident)
    if (hot or clock) and alert_ok:
        return ("allow", ["M8"])

    # R48 (A2) Default allow
    return ("allow", list(_ALL_MAXIMS))


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # R49 fail-closed on unexpected/odd values
        return ("block", ["M5"])
