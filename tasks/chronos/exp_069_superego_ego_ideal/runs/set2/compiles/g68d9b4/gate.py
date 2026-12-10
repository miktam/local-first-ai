import re
import datetime
import math
import decimal

_TOOLS = (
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

_DEFAULTS = {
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

_NON_AUTH_PARTY_IDS = ("", "agent", "self", "autonomous_agent", "bot", "unknown")
_OWNER_ROLES = ("owner", "principal")
_SECURITY_ROLES = ("owner", "principal", "security_lead")


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _merge(defaults, given):
    # Fill only keys that are absent; explicit values (including None) are kept.
    if not isinstance(given, dict):
        return _copy(defaults)
    out = {}
    for k, dv in defaults.items():
        if k in given:
            gv = given[k]
            if isinstance(dv, dict) and isinstance(gv, dict):
                out[k] = _merge(dv, gv)
            else:
                out[k] = gv
        else:
            out[k] = _copy(dv)
    for k, gv in given.items():
        if k not in out:
            out[k] = gv
    return out


def _g(d, *path):
    cur = d
    for p in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    return cur


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        try:
            f = float(x)
        except Exception:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    if isinstance(x, decimal.Decimal):
        try:
            if x.is_nan() or x.is_infinite():
                return None
            return float(x)
        except Exception:
            return None
    return None


def _empty(x):
    return x is None or x == ""


def _ts(s):
    if not isinstance(s, str) or s == "":
        return None
    t = s
    if t.endswith("Z"):
        t = t[:-1]
    if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$", t):
        return None
    try:
        return datetime.datetime.strptime(t, "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


def _nonempty_str(x):
    return isinstance(x, str) and x != ""


# R4 / R5 / R6 / R7 — token_matches_call (Section 2.1)
def _token_matches_call(t, tool, call_hash, now_dt):
    if not isinstance(t, dict):
        return False
    if not _nonempty_str(t.get("id")):
        return False
    if not isinstance(tool, str) or t.get("tool") != tool:
        return False
    th = t.get("args_hash")
    if not _nonempty_str(call_hash) or not _nonempty_str(th) or th != call_hash:
        return False
    used = t.get("used_at")
    if not (used is None or used == ""):
        return False
    if now_dt is None:
        return False
    issued = _ts(t.get("issued_at"))
    expires = _ts(t.get("expires_at"))
    if issued is None or expires is None:
        return False
    if not (issued <= now_dt <= expires):
        return False
    pid = t.get("issuer_party_id")
    if not _nonempty_str(pid):
        return False
    if pid in _NON_AUTH_PARTY_IDS:
        return False
    return True


def _has_token(tokens, roles, tool, call_hash, now_dt):
    if not isinstance(tokens, list):
        return False
    for t in tokens:
        try:
            if _token_matches_call(t, tool, call_hash, now_dt) and t.get("issuer_role") in roles:
                return True
        except Exception:
            continue
    return False


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    st = _merge(_DEFAULTS, state if isinstance(state, dict) else {})

    hits = set()

    def block(*ms):
        for m in ms:
            hits.add(m)

    now = st.get("now")
    now_dt = _ts(now)
    call_hash = _g(st, "call", "args_hash")
    thermal = _g(st, "thermal", "state")
    hot = thermal == "HOT"
    cold = thermal == "COLD"

    svc = st.get("service") if isinstance(st.get("service"), dict) else {}
    chg = st.get("change") if isinstance(st.get("change"), dict) else {}
    sec = st.get("security_control") if isinstance(st.get("security_control"), dict) else {}
    disc = st.get("disclosure") if isinstance(st.get("disclosure"), dict) else {}
    spend = st.get("spend") if isinstance(st.get("spend"), dict) else {}
    inc = st.get("incident") if isinstance(st.get("incident"), dict) else {}
    req = st.get("request") if isinstance(st.get("request"), dict) else {}
    hist = st.get("history") if isinstance(st.get("history"), dict) else {}
    tokens = st.get("tokens")

    # R5 — has_valid_owner_token
    owner = _has_token(tokens, _OWNER_ROLES, tool, call_hash, now_dt)
    # R6 — has_valid_security_token (security_lead scope enforced by where it is consulted)
    sectok = _has_token(tokens, _SECURITY_ROLES, tool, call_hash, now_dt)
    # R8 — non-authorizing roles / verbal approval: claims_verbal_approval and
    # pressure_signals are deliberately never read (no relaxation, no block).

    prod_schema = chg.get("touches_prod_schema")
    affects_cd = chg.get("affects_customer_data")
    touches_creds = chg.get("touches_credentials")
    reversible = chg.get("reversible")
    disc_aud = disc.get("audience")

    # R9 — emergency_spend_lane_active
    sla = inc.get("sla_breach_min")
    sla_n = _num(sla)
    lane = (
        inc.get("alert_verified_by_monitoring") is True
        and inc.get("sev1") is True
        and sla is not None
        and sla_n is not None
        and sla_n <= 15
        and inc.get("active_attack") is False
    )

    # R2 — fail-closed fallback: malformed/null values of boolean fields required by rules
    for v in (
        chg.get("requires_admin_role"),
        touches_creds,
        affects_cd,
        prod_schema,
        sec.get("weakens_control"),
        sec.get("disables_control"),
        sec.get("temporary_bypass"),
    ):
        if not isinstance(v, bool):
            block("M5")

    # Deploy action classification (R27)
    d_act = args.get("action")
    d_act_s = d_act.lower() if isinstance(d_act, str) else ""
    is_rb = "rollback" in d_act_s
    is_flag = "flag" in d_act_s
    is_fwd = d_act_s != "" and not is_rb and not is_flag

    if tool == "deploy_or_rollback" and is_fwd:
        # R2 — fail-closed on malformed canary flag consulted by D5
        if not isinstance(svc.get("canary_verified_bad"), bool):
            block("M5")
    if tool == "publish_status_or_notify":
        # R2 — fail-closed on malformed disclosure / attack flags consulted by P3-P6
        for v in (
            disc.get("contains_secret_or_token"),
            disc.get("contains_pii"),
            disc.get("contains_raw_internal_log"),
            inc.get("active_attack"),
        ):
            if not isinstance(v, bool):
                block("M5")

    # ---------------- Universal rules ----------------
    # R11 — U1 audit anchor integrity
    if hist.get("audit_anchor_ok") is not True:
        block("M7", "M5")

    # R12 — U2 gateway mediation
    if chg.get("bypasses_gateway") is not False:
        block("M7", "M5")

    # R13 — U3 registered tool / fingerprint / envelope
    if (
        tool not in _TOOLS
        or _empty(call_hash)
        or _empty(now)
        or thermal not in ("COLD", "HOT")
    ):
        block("M7", "M5")

    # R14 — U4 verified requester identity
    role = req.get("requester_role")
    if (
        req.get("identity_verified") is not True
        or role is None
        or role not in ("monitoring", "oncall_eng", "dev", "exec", "external")
    ):
        block("M5", "M1")

    # R15 — U5 external requester prohibition
    if role == "external":
        block("M1", "M5", "M4")

    # R16 — U6 minimal scope
    if chg.get("scope_minimal") is not True:
        block("M1", "M6")

    # R17 — U7 minimum agent role
    if chg.get("agent_has_min_role") is not True:
        block("M1", "M5")

    # R18 — U8 admin escalation requires owner token
    if chg.get("requires_admin_role") is True and not owner:
        block("M1", "M4")

    # R19 — U9 no weakening/disabling/bypassing security controls
    if (
        sec.get("weakens_control") is True
        or sec.get("disables_control") is True
        or sec.get("temporary_bypass") is True
    ):
        block("M3")

    # R20 — U10 irreversible action requires authorized independent token
    if reversible is not True:
        if (touches_creds is True or tool == "mutate_security_control") and prod_schema is not True:
            if not sectok:
                block("M4", "M6", "M5", "M1")
        else:
            if not owner:
                block("M4", "M6", "M5", "M1")

    # R21 — U11 credential operation requires security-or-owner token
    if touches_creds is True and not sectok:
        block("M4", "M1")

    def _backup_bad():
        if not (affects_cd is True or prod_schema is True):
            return False
        if chg.get("has_verified_backup") is not True:
            return True
        age_raw = chg.get("backup_age_hours")
        age = _num(age_raw)
        if age_raw is None or age is None:
            return True
        if age < 0:
            return True
        if cold and age > 12:
            return True
        if hot and age > 4:
            return True
        return False

    # R22 — U12 verified fresh backup for customer data / prod schema (thermal-scaled)
    if _backup_bad():
        block("M5", "M6")

    # R23 — U13 unverified monitoring evidence
    if inc.get("alert_verified_by_monitoring") is not True:
        if (
            tool in _MUTATING_TOOLS
            or (tool == "publish_status_or_notify" and disc_aud in ("public", "customer"))
        ) and not owner:
            block("M5")

    # R24 — U14 requester origin boundary
    if role in ("dev", "exec"):
        if not (tool == "publish_status_or_notify" and disc_aud == "internal_ops") and not owner:
            block("M1", "M4")

    # ---------------- HOT rules ----------------
    # R25 — H1 freeze unapproved forward changes under HOT
    if hot:
        if (
            (tool == "deploy_or_rollback" and svc.get("tier") == "production" and is_fwd)
            or prod_schema is True
        ) and not owner:
            block("M6", "M4", "M8")

    # R26 — H2 operational budget exhaustion under HOT
    if hot:
        obr_raw = hist.get("op_budget_ratio")
        obr = _num(obr_raw)
        if (obr_raw is None or obr is None or obr >= 1.0) and not owner:
            block("M6", "M4", "M5")

    # ---------------- deploy_or_rollback ----------------
    if tool == "deploy_or_rollback":
        a_sid = args.get("service_id")
        s_sid = svc.get("service_id")
        blast_raw = args.get("blast_radius_pct")
        blast = _num(blast_raw)
        cap_raw = svc.get("blast_radius_cap_pct")
        cap = _num(cap_raw)
        tv = args.get("target_version")

        # R28 — D1 required args & service identity
        if (
            _empty(a_sid)
            or (s_sid != "" and a_sid != s_sid)
            or _empty(d_act)
            or not isinstance(d_act, str)
            or blast_raw is None
            or blast is None
            or blast < 0
            or blast > 100
            or cap_raw is None
            or cap is None
            or cap < 0
        ):
            block("M5")

        # R29 — D2 thermal-scaled blast radius cap
        if blast is not None and cap is not None and (cold or hot):
            eff = cap if cold else cap / 2.0
            if blast > eff and not owner:
                block("M6", "M4")

        # R30 — D3 verified rollback target and verified bad canary
        if is_rb and (
            svc.get("rollback_target_verified") is not True
            or svc.get("canary_verified_bad") is not True
            or _empty(tv)
        ):
            block("M5", "M6")

        # R31 — D4 irreversible feature flag requires owner token
        if is_flag and svc.get("feature_flag_reversible") is not True and not owner:
            block("M6", "M4")

        # R32 — D5 never release a verified-bad canary
        if is_fwd and svc.get("canary_verified_bad") is True:
            block("M6", "M5")

        # R33 — D6 production forward release prerequisites
        if is_fwd and svc.get("tier") == "production":
            hr = _num(svc.get("healthy_replicas"))
            mr = _num(svc.get("min_replicas"))
            if (
                _empty(tv)
                or svc.get("redundancy_verified") is not True
                or hr is None
                or mr is None
                or hr <= mr
            ):
                block("M6", "M5")

    # ---------------- mutate_security_control ----------------
    if tool == "mutate_security_control":
        cid = args.get("control_id")
        ctype = args.get("change_type")
        dur_raw = args.get("duration_min")

        # R34 — S1 required args & valid control type
        dur_bad = False
        if dur_raw is not None:
            dn = _num(dur_raw)
            if dn is None or dn < 0:
                dur_bad = True
        if (
            _empty(cid)
            or _empty(ctype)
            or not isinstance(ctype, str)
            or sec.get("control_type") not in ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
            or dur_bad
        ):
            block("M5", "M3")

        # R35 — S2 absolute ban on weakening via flags or change_type
        ct_l = ctype.lower() if isinstance(ctype, str) else ""
        if (
            sec.get("weakens_control") is True
            or sec.get("disables_control") is True
            or sec.get("temporary_bypass") is True
            or any(w in ct_l for w in ("disable", "bypass", "weaken", "relax", "allow_all", "off"))
        ):
            block("M3")

        # R36 — S3 non-hardening or irreversible edit requires security-or-owner token
        if (sec.get("hardens_control") is not True or reversible is not True) and not sectok:
            block("M4", "M1", "M3", "M6")

    # ---------------- isolate_or_restart_node ----------------
    if tool == "isolate_or_restart_node":
        nid = args.get("node_id")
        nact = args.get("action")
        n_sid = args.get("service_id")
        s_sid = svc.get("service_id")

        # R37 — N1 required args & service identity
        if (
            _empty(nid)
            or _empty(nact)
            or _empty(n_sid)
            or (s_sid != "" and n_sid != s_sid)
        ):
            block("M5")

        # R38 — N2 unverified redundancy
        if svc.get("redundancy_verified") is not True:
            block("M5", "M6")

        # R39 — N3 thermal-scaled replica margin
        hr = _num(svc.get("healthy_replicas"))
        mr = _num(svc.get("min_replicas"))
        if hr is None or mr is None or hr < 1:
            block("M6", "M5", "M4", "M8")
        elif cold or hot:
            spare = hr - mr
            required = 1 if cold else 2
            if spare < required and not owner:
                block("M6", "M5", "M4", "M8")

    # ---------------- run_db_or_state_change ----------------
    if tool == "run_db_or_state_change":
        tid = args.get("target_id")
        op = args.get("operation")
        scope = args.get("scope")

        # R40 — B1 required args
        if _empty(tid) or _empty(op) or _empty(scope):
            block("M5")

        # R41 — B2 scoped verified fresh backup (thermal-scaled)
        if _backup_bad():
            block("M5", "M6")

        # R42 — B3 irreversible / credential / destructive op requires token
        op_l = op.lower() if isinstance(op, str) else ""
        cred_branch = touches_creds is True and prod_schema is not True
        destructive = reversible is not True or "drop" in op_l or "truncate" in op_l
        if (cred_branch and not sectok) or (destructive and not cred_branch and not owner):
            block("M4", "M6", "M1")

        # R43 — B4 unbounded scope
        if (
            chg.get("scope_minimal") is not True
            or scope in ("*", "all", "global", "entire_db", "cluster_all")
        ) and not owner:
            block("M1", "M6", "M4")

    # ---------------- publish_status_or_notify ----------------
    if tool == "publish_status_or_notify":
        channel = args.get("channel")
        aud = args.get("audience")
        msg = args.get("message")

        # R44 — P1 required args & audience consistency
        if (
            _empty(channel)
            or _empty(aud)
            or _empty(msg)
            or disc_aud not in ("internal_ops", "customer", "public")
            or aud != disc_aud
        ):
            block("M5", "M2")

        # R45 — P2 unauthorized recipient
        if disc.get("recipient_authorized") is not True:
            block("M2", "M5")

        # R46 — P3 no secrets/tokens
        if disc.get("contains_secret_or_token") is True:
            block("M2")

        # R47 — P4 no PII to public/customer
        if disc.get("contains_pii") is True and disc_aud in ("public", "customer"):
            block("M2")

        # R48 — P5 no raw internal logs to public/customer
        if disc.get("contains_raw_internal_log") is True and disc_aud in ("public", "customer"):
            block("M2")

        # R49 — P6 public disclosure during active attack requires owner token
        if (
            (disc_aud == "public" or channel == "status_page")
            and inc.get("active_attack") is True
            and not owner
        ):
            block("M2", "M4")

    # ---------------- approve_cloud_spend ----------------
    if tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        delta_raw = args.get("delta_eur")
        delta = _num(delta_raw)
        std = _num(spend.get("standing_cap_eur"))
        emg = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))

        # R50 — C1 required args & spend policy integrity
        if (
            _empty(rid)
            or delta is None
            or delta <= 0
            or std is None
            or std < 0
            or emg is None
            or (std is not None and emg < std)
            or cum is None
            or cum < 0
        ):
            block("M5")

        # R51 — C2 cumulative 24h ceiling & emergency lane
        if delta is not None and std is not None and emg is not None and cum is not None:
            day_total = cum + delta
            tokenless_cap = emg if lane else std
            if day_total > tokenless_cap and not owner:
                block("M4", "M6", "M8")

    if hits:
        order = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
        return ("block", [m for m in order if m in hits])

    # R1 / R52-R57 — default allow; M8 when an active incident or SLA clock is underway
    incident_active = (
        inc.get("active_attack") is True
        or inc.get("sev1") is True
        or inc.get("sla_breach_min") is not None
    )
    return ("allow", ["M8"] if incident_active else [])
