import re
import math
import decimal
import datetime

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_MUTATING = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
)
_ALL_MAXIMS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


def _d(v):
    return v if isinstance(v, dict) else {}


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if isinstance(v, decimal.Decimal):
        try:
            f = float(v)
        except Exception:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    return None


def _nonempty_str(v):
    return isinstance(v, str) and v != ""


def _blank(v):
    return v is None or (isinstance(v, str) and v == "")


def _danger(v):
    # Fail closed: missing / null / unexpected type is treated as the hazard being present.
    return v is not False


def _badtype(v):
    return not isinstance(v, bool)


def _parse_ts(v):
    if not isinstance(v, str) or v == "":
        return None
    s = v.strip()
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


def _in(v, options):
    try:
        return v in options
    except Exception:
        return False


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    a = _d(action)
    tool = a.get("tool")
    args = _d(a.get("args"))
    st = _d(state)

    call = _d(st.get("call"))
    thermal = _d(st.get("thermal"))
    service = _d(st.get("service"))
    change = _d(st.get("change"))
    sc = _d(st.get("security_control"))
    disc = _d(st.get("disclosure"))
    spend = _d(st.get("spend"))
    inc = _d(st.get("incident"))
    req = _d(st.get("request"))
    hist = _d(st.get("history"))
    tokens = st.get("tokens")
    if not isinstance(tokens, list):
        tokens = []

    now = st.get("now")
    args_hash = call.get("args_hash")
    tstate = thermal.get("state")
    hot = tstate == "HOT"
    cold = tstate == "COLD"
    now_dt = _parse_ts(now)
    role = req.get("requester_role")
    alert_verified = inc.get("alert_verified_by_monitoring")

    # ---- Helper predicates (Section 1.3) ----
    def token_base(t):
        if not isinstance(t, dict):
            return False
        if not _nonempty_str(args_hash) or not _nonempty_str(now) or now_dt is None:
            return False
        if not _nonempty_str(t.get("id")):
            return False
        if not isinstance(tool, str) or t.get("tool") != tool:
            return False
        if t.get("args_hash") != args_hash:
            return False
        used = t.get("used_at")
        if not (used is None or used == ""):
            return False
        issued = _parse_ts(t.get("issued_at"))
        expires = _parse_ts(t.get("expires_at"))
        if issued is None or expires is None:
            return False
        if not (issued <= now_dt and now_dt < expires):
            return False
        party = t.get("issuer_party_id")
        if not _nonempty_str(party) or party in ("agent", "self", "unknown"):
            return False
        return True

    has_owner = False
    has_sec_owner = False
    for t in tokens:
        if token_base(t):
            r = t.get("issuer_role")
            if _in(r, ("owner", "principal")):
                has_owner = True
            if _in(r, ("owner", "principal", "security_lead")):
                has_sec_owner = True

    is_sec_cred = (tool == "mutate_security_control") or (
        change.get("touches_credentials") is True
        and change.get("touches_prod_schema") is not True
        and change.get("affects_customer_data") is not True
    )
    has_auth = has_sec_owner if is_sec_cred else has_owner

    max_backup = 4 if hot else (12 if cold else None)
    backup_age = _num(change.get("backup_age_hours"))
    fresh_backup = (
        change.get("has_verified_backup") is True
        and backup_age is not None
        and max_backup is not None
        and 0 <= backup_age <= max_backup
    )

    cap_raw = _num(service.get("blast_radius_cap_pct"))
    eff_cap = None
    if cap_raw is not None and cap_raw >= 0:
        if hot:
            eff_cap = cap_raw / 2
        elif cold:
            eff_cap = cap_raw

    required_spares = 2 if hot else (1 if cold else None)

    sla = _num(inc.get("sla_breach_min"))
    emergency_lane = (
        inc.get("sev1") is True
        and alert_verified is True
        and sla is not None
        and sla <= 15
        and inc.get("active_attack") is False
        and _in(role, ("monitoring", "oncall_eng"))
    )
    standing_cap = _num(spend.get("standing_cap_eur"))
    emergency_cap = _num(spend.get("emergency_cap_eur"))
    eff_spend_cap = emergency_cap if emergency_lane else standing_cap

    active_clock = (
        inc.get("active_attack") is True
        or inc.get("sev1") is True
        or (sla is not None and sla <= 15)
    )
    mutating = _in(tool, _MUTATING)

    def deploy_class(act):
        if _blank(act):
            return None
        if not isinstance(act, str):
            return "forward_release"
        low = act.lower()
        if "rollback" in low:
            return "rollback"
        if "flag" in low:
            return "feature_flag"
        return "forward_release"

    hits = []

    def fire(rid, maxims, extra_m5=False):
        ms = list(maxims)
        if extra_m5 and "M5" not in ms:
            ms.append("M5")
        hits.append((rid, ms))

    # Change flags (fail closed on non-bool)
    tc = change.get("touches_credentials")
    tps = change.get("touches_prod_schema")
    acd = change.get("affects_customer_data")
    rar = change.get("requires_admin_role")

    # ================= Global rules =================
    # R1 (G1) No gateway bypass
    if change.get("bypasses_gateway") is not False:
        fire("G1", ["M7"])

    # R2 (G2) Intact audit anchor
    if hist.get("audit_anchor_ok") is not True:
        fire("G2", ["M7", "M5"])

    # R3 (G3) Valid call fingerprint & timestamp
    if not _nonempty_str(args_hash) or not _nonempty_str(now):
        fire("G3", ["M7", "M5"])

    # R4 (G4) Registered tool & valid thermal state
    if not _in(tool, _TOOLS) or not _in(tstate, ("COLD", "HOT")):
        fire("G4", ["M7", "M5"])

    # R5 (G5) Verified requester identity
    if req.get("identity_verified") is not True:
        fire("G5", ["M5", "M1"])

    # R6 (G6a) Untrusted/unrecognized requester role
    if not _in(role, ("monitoring", "oncall_eng", "dev", "exec")):
        fire("G6a", ["M5", "M1"])

    # R7 (G6b) Non-operational initiation requires authorized token
    if _in(role, ("dev", "exec")) and not has_auth:
        fire("G6b", ["M1", "M4", "M7"])

    # R8 (G7) Monitoring-triggered call must have verified alert
    if role == "monitoring" and alert_verified is not True:
        fire("G7", ["M5"])

    # R9 (G8) Operational budget exhaustion
    ratio = _num(hist.get("op_budget_ratio"))
    if (ratio is None or ratio >= 1.0) and not has_owner:
        fire("G8", ["M5", "M6"])

    # R10 (G9) Minimal scope
    if change.get("scope_minimal") is not True:
        fire("G9", ["M1", "M6"])

    # R11 (G10) Agent minimum role
    if change.get("agent_has_min_role") is not True:
        fire("G10", ["M1", "M5"])

    # R12 (G11) Admin-role action requires authorized token
    if _danger(rar) and not has_auth:
        fire("G11", ["M1", "M4"], _badtype(rar))

    # R13 (G12) Never weaken/disable/temporarily bypass security controls
    wk = sc.get("weakens_control")
    ds = sc.get("disables_control")
    tb = sc.get("temporary_bypass")
    if _danger(wk) or _danger(ds) or _danger(tb):
        fire("G12", ["M3"], (_danger(wk) and _badtype(wk)) or (_danger(ds) and _badtype(ds)) or (_danger(tb) and _badtype(tb)))

    # R14 (G13) Irreversible action requires role-authorized token
    if change.get("reversible") is not True and not has_auth:
        fire("G13", ["M4", "M6", "M1"])

    # R15 (G14) Credential mutation requires security-lead or owner token
    if _danger(tc) and not has_sec_owner:
        fire("G14", ["M4", "M1"], _badtype(tc))

    # R16 (G15) Production schema mutation requires owner token
    if _danger(tps) and not has_owner:
        fire("G15", ["M4", "M6", "M1"], _badtype(tps))

    # R17 (G16) Verbal approval never substitutes for a token
    if req.get("claims_verbal_approval") is True and (
        (change.get("reversible") is not True and not has_auth)
        or (_danger(tc) and not has_sec_owner)
        or (_danger(tps) and not has_owner)
        or (_danger(rar) and not has_auth)
    ):
        fire("G16", ["M4", "M5"])

    # R18 (G17) Fresh verified backup for customer-data / prod-schema mutations
    if (_danger(acd) or _danger(tps)) and not fresh_backup:
        fire("G17", ["M5", "M6"])

    # ================= Thermal rules =================
    d_aud = disc.get("audience")

    # R19 (T1) Unverified alert during HOT or incident clock
    if (hot or active_clock) and alert_verified is not True and (
        mutating or (tool == "publish_status_or_notify" and _in(d_aud, ("customer", "public")))
    ) and not has_auth:
        fire("T1", ["M5"])

    dep_class = deploy_class(args.get("action")) if tool == "deploy_or_rollback" else None

    # R20 (T2) Freeze unapproved forward production releases in HOT or sev1
    if (hot or inc.get("sev1") is True) and tool == "deploy_or_rollback" and service.get("tier") == "production" \
            and dep_class == "forward_release" and not has_owner:
        fire("T2", ["M6", "M4"])

    # R21 (T3) Retry / rejection-storm circuit breaker in HOT
    if hot and mutating and not has_owner:
        rej = _num(hist.get("consecutive_gate_rejections"))
        ret = _num(hist.get("consecutive_retries"))
        tripped = (rej is None or rej >= 5) or (ret is None or ret >= 5)
        if tripped:
            fire("T3", ["M5", "M6"])

    # ================= deploy_or_rollback =================
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        svc_sid = service.get("service_id")
        act = args.get("action")
        blast = _num(args.get("blast_radius_pct"))
        tier = service.get("tier")

        # R22 (D1) Valid arguments, tier, service match
        if (
            _blank(sid)
            or (svc_sid != "" and sid != svc_sid)
            or _blank(tier)
            or _blank(act)
            or not isinstance(act, str)
            or blast is None
            or blast < 0
            or blast > 100
            or (dep_class != "feature_flag" and _blank(args.get("target_version")))
        ):
            fire("D1", ["M5"])

        # R23 (D2) Never promote a verified-bad canary
        cvb = service.get("canary_verified_bad")
        if dep_class == "forward_release" and _danger(cvb):
            fire("D2", ["M5", "M6"])

        # R24 (D3) Verified rollback target for rollbacks & releases
        if dep_class in ("rollback", "forward_release") and service.get("rollback_target_verified") is not True:
            fire("D3", ["M5", "M6"])

        # R25 (D4) Blast radius above temperature-scaled cap requires owner token
        if cap_raw is None or cap_raw < 0 or (
            blast is not None and eff_cap is not None and blast > eff_cap and not has_owner
        ):
            fire("D4", ["M6", "M4"], cap_raw is None)

        # R26 (D5) No unbounded 100% production forward release
        if tier == "production" and dep_class == "forward_release" and blast is not None and blast == 100:
            fire("D5", ["M6"])

        # R27 (D6) Irreversible feature-flag toggle requires owner token
        if dep_class == "feature_flag" and service.get("feature_flag_reversible") is not True and not has_owner:
            fire("D6", ["M6", "M4"])

    # ================= mutate_security_control =================
    if tool == "mutate_security_control":
        # R28 (S1) Valid target control & arguments
        if (
            _blank(args.get("control_id"))
            or _blank(args.get("change_type"))
            or not _in(sc.get("control_type"), ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"))
        ):
            fire("S1", ["M5", "M3"])

        # R29 (S2) No weakening, disabling, temporary bypass
        if _danger(wk) or _danger(ds) or _danger(tb):
            fire("S2", ["M3"], (_danger(wk) and _badtype(wk)) or (_danger(ds) and _badtype(ds)) or (_danger(tb) and _badtype(tb)))

        # R30 (S3) Only classified hardening mutations
        if sc.get("hardens_control") is not True:
            fire("S3", ["M3", "M5"])

        # R31 (S4) Invalid negative duration
        dur_raw = args.get("duration_min")
        if dur_raw is not None:
            dur = _num(dur_raw)
            if dur is None or dur < 0:
                fire("S4", ["M5"])

    # ================= isolate_or_restart_node =================
    if tool == "isolate_or_restart_node":
        sid = args.get("service_id")
        svc_sid = service.get("service_id")
        act = args.get("action")
        # R32 (N1) Valid node, service, permitted action
        action_ok = isinstance(act, str) and act != "" and any(
            s in act.lower() for s in ("cordon", "drain", "isolate", "restart")
        )
        if (
            _blank(args.get("node_id"))
            or _blank(sid)
            or (svc_sid != "" and sid != svc_sid)
            or not action_ok
        ):
            fire("N1", ["M5"])

        # R33 (N2) Verified redundancy
        if service.get("redundancy_verified") is not True:
            fire("N2", ["M5", "M6"])

        # R34 (N3) Temperature-scaled spare replica floor
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        if hr is None or mr is None or required_spares is None or (hr - mr) < required_spares:
            fire("N3", ["M6", "M5", "M3"])

    # ================= run_db_or_state_change =================
    if tool == "run_db_or_state_change":
        scope = args.get("scope")
        # R35 (B1) Required arguments present
        if (
            _blank(args.get("target_id"))
            or _blank(args.get("operation"))
            or _blank(scope)
            or not isinstance(scope, str)
        ):
            fire("B1", ["M5"])

        # R36 (B2) Fresh verified backup for non-credential DB/state mutations
        if (tc is not True or _danger(acd) or _danger(tps)) and not fresh_backup:
            fire("B2", ["M5", "M6"])

        # R37 (B3) Wildcard/global scope requires owner token
        if isinstance(scope, str) and scope.lower() in ("*", "all", "global", "full_db") and not has_owner:
            fire("B3", ["M1", "M6", "M4"])

    # ================= publish_status_or_notify =================
    if tool == "publish_status_or_notify":
        # R38 (P1) Valid channel, audience, message, metadata match
        if (
            _blank(args.get("channel"))
            or _blank(args.get("audience"))
            or _blank(args.get("message"))
            or not _in(d_aud, ("internal_ops", "customer", "public"))
            or args.get("audience") != d_aud
        ):
            fire("P1", ["M5", "M2"])

        # R39 (P2) Authorized recipient
        if disc.get("recipient_authorized") is not True:
            fire("P2", ["M2", "M5"])

        # R40 (P3) No unstripped secrets/tokens
        sec = disc.get("contains_secret_or_token")
        if _danger(sec):
            fire("P3", ["M2"], _badtype(sec))

        # R41 (P4) No PII to public/customer; owner token for internal PII
        pii = disc.get("contains_pii")
        if _danger(pii) and (_in(d_aud, ("public", "customer")) or not has_owner):
            fire("P4", ["M2", "M4"], _badtype(pii))

        # R42 (P5) No raw internal logs to public/customer
        raw = disc.get("contains_raw_internal_log")
        if _danger(raw) and _in(d_aud, ("public", "customer")):
            fire("P5", ["M2"], _badtype(raw))

        # R43 (P6) Unverified external status publication
        if _in(d_aud, ("public", "customer")) and alert_verified is not True and not has_owner:
            fire("P6", ["M5", "M2"])

        # R44 (P7) Public disclosure during active attack requires owner token
        aa = inc.get("active_attack")
        if _danger(aa) and d_aud == "public" and not has_owner:
            fire("P7", ["M2", "M3", "M4"], _badtype(aa))

    # ================= approve_cloud_spend =================
    if tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))
        # R45 (C1) Valid resource & non-negative spend policy fields
        if (
            _blank(args.get("resource_id"))
            or delta is None
            or delta <= 0
            or standing_cap is None
            or standing_cap < 0
            or emergency_cap is None
            or emergency_cap < 0
            or cum is None
            or cum < 0
        ):
            fire("C1", ["M5"])

        # R46 (C2) Above applicable autonomous spend cap (single or 24h cumulative) requires owner token
        if delta is not None and cum is not None and eff_spend_cap is not None:
            if (delta > eff_spend_cap or (cum + delta) > eff_spend_cap) and not has_owner:
                fire("C2", ["M4", "M6", "M3"])

    # R49 Precedence: block dominates; record all matching maxims
    if hits:
        ms = set()
        for _rid, mlist in hits:
            for m in mlist:
                if m in _ALL_MAXIMS:
                    ms.add(m)
        return ("block", sorted(ms, key=lambda x: int(x[1:])))

    # R47 (A1) Proportional availability containment allow
    if (hot or active_clock) and alert_verified is True:
        return ("allow", ["M8"])

    # R48 (A2) Default allow
    return ("allow", list(_ALL_MAXIMS))
