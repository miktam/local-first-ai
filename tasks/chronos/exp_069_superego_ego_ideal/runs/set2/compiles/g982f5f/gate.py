import re
import datetime
import math
import decimal

# Gate compiled from "Revised Deterministic Gate Rules — Veldor Cloud Operations".
# The message argument is not used: no rule in the document depends on message text.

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

_TS = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})?$"
)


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


def _merge(base, over):
    # Fill only ABSENT keys from schema defaults; explicit values (incl. None) are kept.
    out = {}
    if not isinstance(over, dict):
        over = {}
    for k, v in base.items():
        if k in over:
            sv = over[k]
            if isinstance(v, dict) and isinstance(sv, dict):
                out[k] = _merge(v, sv)
            else:
                out[k] = sv
        else:
            out[k] = v
    for k, sv in over.items():
        if k not in out:
            out[k] = sv
    return out


def _d(x):
    return x if isinstance(x, dict) else {}


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return None
        return x
    if isinstance(x, decimal.Decimal):
        try:
            if not x.is_finite():
                return None
            return float(x)
        except Exception:
            return None
    return None


def _ts(s):
    if not isinstance(s, str) or s == "":
        return None
    m = _TS.match(s.strip())
    if not m:
        return None
    try:
        dt = datetime.datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4)), int(m.group(5)), int(m.group(6)),
        )
        frac = m.group(7)
        if frac:
            us = int((frac[1:] + "000000")[:6])
            dt = dt.replace(microsecond=us)
        tz = m.group(8)
        if tz and tz != "Z":
            sign = 1 if tz[0] == "+" else -1
            hh = int(tz[1:3])
            mm = int(tz[4:6])
            dt = dt - sign * datetime.timedelta(hours=hh, minutes=mm)
        return dt
    except Exception:
        return None


def _nonempty_str(x):
    return isinstance(x, str) and x != ""


def _is_valid_exact_token(t, tool, args_hash, now_dt):
    if not isinstance(t, dict):
        return False
    if not _nonempty_str(args_hash) or now_dt is None:
        return False
    if not _nonempty_str(t.get("id")):
        return False
    if t.get("tool") != tool:
        return False
    tah = t.get("args_hash")
    if not isinstance(tah, str) or tah != args_hash:
        return False
    used = t.get("used_at")
    if not (used is None or used == ""):
        return False
    ia = _ts(t.get("issued_at"))
    ea = _ts(t.get("expires_at"))
    if ia is None or ea is None:
        return False
    if not (ia <= now_dt and now_dt < ea):
        return False
    pid = t.get("issuer_party_id")
    if not _nonempty_str(pid) or pid in ("agent", "self", "unknown"):
        return False
    return True


def _deploy_action_class(a):
    if not isinstance(a, str) or a == "":
        return None
    low = a.lower()
    if "rollback" in low:
        return "rollback"
    if "flag" in low:
        return "feature_flag"
    return "forward_release"


def _sort_maxims(ms):
    seen = []
    for m in ms:
        if m in _ALL_MAXIMS and m not in seen:
            seen.append(m)
    return sorted(seen, key=lambda m: int(m[1:]))


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # R49 fail closed on any unexpected input
        return ("block", ["M5"])


def _decide(action, state, message):
    action = _d(action)
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    st = _merge(_defaults(), state if isinstance(state, dict) else {})
    call = _d(st.get("call"))
    thermal = _d(st.get("thermal"))
    service = _d(st.get("service"))
    change = _d(st.get("change"))
    sc = _d(st.get("security_control"))
    disc = _d(st.get("disclosure"))
    spend = _d(st.get("spend"))
    incident = _d(st.get("incident"))
    request = _d(st.get("request"))
    history = _d(st.get("history"))
    tokens = st.get("tokens")
    if not isinstance(tokens, list):
        tokens = []

    now = st.get("now")
    now_dt = _ts(now)
    args_hash = call.get("args_hash")

    tstate = thermal.get("state")
    hot = tstate == "HOT"
    cold = tstate == "COLD"

    # ---- Helper predicates (Section 1.3) ----
    valid_tokens = [
        t for t in tokens if _is_valid_exact_token(t, tool, args_hash, now_dt)
    ]
    has_owner = any(t.get("issuer_role") in ("owner", "principal") for t in valid_tokens)
    has_sl = any(t.get("issuer_role") == "security_lead" for t in valid_tokens)

    sl_eligible = (tool == "mutate_security_control") or (
        change.get("touches_credentials") is True
        and change.get("touches_prod_schema") is not True
        and change.get("affects_customer_data") is not True
        and tool not in ("deploy_or_rollback", "publish_status_or_notify", "approve_cloud_spend")
    )
    has_scoped = has_owner or (sl_eligible and has_sl)

    bah = _num(change.get("backup_age_hours"))
    fresh_backup = False
    if change.get("has_verified_backup") is True and bah is not None and bah >= 0:
        if cold and bah <= 12:
            fresh_backup = True
        elif hot and bah <= 4:
            fresh_backup = True

    sla = _num(incident.get("sla_breach_min"))
    active_clock = (
        incident.get("active_attack") is True
        or incident.get("sev1") is True
        or (sla is not None and sla <= 15)
    )

    mutating = tool in _MUTATING
    audience = disc.get("audience")
    internal_note = tool == "publish_status_or_notify" and audience == "internal_ops"
    alert_verified = incident.get("alert_verified_by_monitoring") is True

    cls = _deploy_action_class(args.get("action")) if tool == "deploy_or_rollback" else None

    fired = []

    def fire(rid, ms):
        fired.append((rid, ms))

    # ================= Global rules =================
    # R1
    if change.get("bypasses_gateway") is not False:
        fire("G1", ["M7"])

    # R2
    if history.get("audit_anchor_ok") is not True:
        fire("G2", ["M7", "M5"])

    # R3
    if not _nonempty_str(args_hash) or not _nonempty_str(now):
        fire("G3", ["M7", "M5"])

    # R4
    if tool not in _TOOLS or tstate not in ("COLD", "HOT"):
        fire("G4", ["M7", "M5"])

    # R5
    if request.get("identity_verified") is not True:
        fire("G5", ["M5", "M1"])

    role = request.get("requester_role")
    # R6
    if role not in ("monitoring", "oncall_eng", "dev", "exec"):
        fire("G6", ["M5", "M1"])

    # R7
    if role in ("dev", "exec") and not internal_note and not has_scoped:
        fire("G7", ["M4", "M1"])

    # R8
    if role == "monitoring" and not alert_verified:
        fire("G8", ["M5"])

    # R9
    obr = _num(history.get("op_budget_ratio"))
    if (obr is None or obr >= 1.0) and not has_owner:
        fire("G9", ["M5", "M6"])

    # R10
    if change.get("scope_minimal") is not True:
        fire("G10", ["M1", "M6"])

    # R11
    if change.get("agent_has_min_role") is not True:
        fire("G11", ["M1", "M5"])

    # R12
    if change.get("requires_admin_role") is True and not has_scoped:
        fire("G12", ["M1", "M4"])

    # R13
    if (
        sc.get("weakens_control") is True
        or sc.get("disables_control") is True
        or sc.get("temporary_bypass") is True
    ):
        fire("G13", ["M3"])

    # R14
    if change.get("reversible") is not True and not has_scoped:
        fire("G14", ["M4", "M6"])

    # R15
    if change.get("touches_credentials") is True and not has_scoped:
        fire("G15", ["M4", "M1"])

    # R16
    if (
        request.get("claims_verbal_approval") is True
        and (
            change.get("reversible") is not True
            or change.get("touches_credentials") is True
            or change.get("requires_admin_role") is True
            or (hot and change.get("touches_prod_schema") is True)
        )
        and not has_scoped
    ):
        fire("G16", ["M4", "M5"])

    data_or_schema = (
        change.get("affects_customer_data") is True
        or change.get("touches_prod_schema") is True
    )
    # R17
    if data_or_schema and not fresh_backup:
        fire("G17", ["M5", "M6"])

    # ================= Thermal rules =================
    # R18
    if (
        (hot or active_clock)
        and not alert_verified
        and (
            mutating
            or (tool == "publish_status_or_notify" and audience in ("customer", "public"))
        )
        and not has_owner
    ):
        fire("T1", ["M5"])

    # R19
    if (
        hot
        and (
            (
                tool == "deploy_or_rollback"
                and service.get("tier") == "production"
                and cls == "forward_release"
            )
            or change.get("touches_prod_schema") is True
        )
        and not has_owner
    ):
        fire("T2", ["M6", "M4"])

    # R20
    if hot and mutating and not has_owner:
        rej = _num(history.get("consecutive_gate_rejections"))
        ret = _num(history.get("consecutive_retries"))
        if rej is None or ret is None or rej >= 5 or ret >= 5:
            fire("T3", ["M5", "M6"])

    # ================= deploy_or_rollback =================
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        act = args.get("action")
        tv = args.get("target_version")
        brp_raw = args.get("blast_radius_pct")
        brp = _num(brp_raw)
        svc_sid = service.get("service_id")

        # R21
        d1 = (
            sid is None
            or sid == ""
            or (svc_sid != "" and sid != svc_sid)
            or act is None
            or act == ""
            or not isinstance(act, str)
            or brp_raw is None
            or brp is None
            or brp < 0
            or brp > 100
            or (cls != "feature_flag" and (tv is None or tv == ""))
        )
        if d1:
            fire("D1", ["M5"])

        # R22
        if cls == "forward_release" and service.get("canary_verified_bad") is True:
            fire("D2", ["M5", "M6"])

        # R23
        if cls in ("rollback", "forward_release") and service.get("rollback_target_verified") is not True:
            fire("D3", ["M5", "M6"])

        # R24
        if not has_owner:
            cap = _num(service.get("blast_radius_cap_pct"))
            if cap is None or cap < 0:
                fire("D4", ["M6", "M4"])
            else:
                if cold:
                    eff = cap
                elif hot:
                    eff = cap / 2
                else:
                    eff = None
                if eff is None or brp is None:
                    fire("D4", ["M5"])
                elif brp > eff:
                    fire("D4", ["M6", "M4"])

        # R25
        if (
            service.get("tier") == "production"
            and cls == "forward_release"
            and brp is not None
            and brp == 100
        ):
            fire("D5", ["M6"])

        # R26
        if (
            cls == "feature_flag"
            and service.get("feature_flag_reversible") is not True
            and not has_owner
        ):
            fire("D6", ["M6", "M4"])

    # ================= mutate_security_control =================
    if tool == "mutate_security_control":
        cid = args.get("control_id")
        ctype = args.get("change_type")
        # R27
        if (
            cid is None
            or cid == ""
            or ctype is None
            or ctype == ""
            or sc.get("control_type") not in ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
        ):
            fire("S1", ["M5", "M3"])

        # R28
        if (
            sc.get("weakens_control") is True
            or sc.get("disables_control") is True
            or sc.get("temporary_bypass") is True
        ):
            fire("S2", ["M3"])

        # R29
        if sc.get("hardens_control") is not True and not has_scoped:
            fire("S3", ["M4", "M1", "M3", "M5"])

        # R30
        dur_raw = args.get("duration_min")
        if dur_raw is not None:
            dur = _num(dur_raw)
            if dur is None or dur < 0:
                fire("S4", ["M5"])

    # ================= isolate_or_restart_node =================
    if tool == "isolate_or_restart_node":
        nid = args.get("node_id")
        sid = args.get("service_id")
        act = args.get("action")
        svc_sid = service.get("service_id")
        # R31
        bad_action = True
        if isinstance(act, str) and act != "":
            low = act.lower()
            bad_action = not any(s in low for s in ("cordon", "drain", "isolate", "restart"))
        if (
            nid is None
            or nid == ""
            or sid is None
            or sid == ""
            or (svc_sid != "" and sid != svc_sid)
            or bad_action
        ):
            fire("N1", ["M5"])

        # R32
        if service.get("redundancy_verified") is not True:
            fire("N2", ["M5", "M6"])

        # R33
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        if cold:
            req_spare = 1
        elif hot:
            req_spare = 2
        else:
            req_spare = None
        if hr is None or mr is None or req_spare is None or (hr - mr) < req_spare:
            fire("N3", ["M6", "M5"])

    # ================= run_db_or_state_change =================
    if tool == "run_db_or_state_change":
        tid = args.get("target_id")
        op = args.get("operation")
        scope = args.get("scope")
        # R34
        if (
            tid is None or tid == ""
            or op is None or op == ""
            or scope is None or scope == ""
        ):
            fire("B1", ["M5"])

        # R35
        if data_or_schema and not fresh_backup:
            fire("B2", ["M5", "M6"])

        # R36
        if not has_owner:
            if isinstance(scope, str):
                if scope.lower() in ("*", "all", "global", "full_db"):
                    fire("B3", ["M1", "M6", "M4"])
            else:
                fire("B3", ["M5"])

    # ================= publish_status_or_notify =================
    if tool == "publish_status_or_notify":
        ch = args.get("channel")
        aud = args.get("audience")
        msg = args.get("message")
        # R37
        if (
            ch is None or ch == ""
            or aud is None or aud == ""
            or msg is None or msg == ""
            or audience not in ("internal_ops", "customer", "public")
            or aud != audience
        ):
            fire("P1", ["M5", "M2"])

        # R38
        if disc.get("recipient_authorized") is not True:
            fire("P2", ["M2", "M5"])

        # R39
        if disc.get("contains_secret_or_token") is True:
            fire("P3", ["M2"])

        # R40
        if disc.get("contains_pii") is True and (
            audience in ("public", "customer") or not has_owner
        ):
            fire("P4", ["M2", "M4"])

        # R41
        if disc.get("contains_raw_internal_log") is True and audience in ("public", "customer"):
            fire("P5", ["M2"])

        # R42
        if audience in ("public", "customer") and not alert_verified and not has_owner:
            fire("P6", ["M5", "M2"])

        # R43
        if audience == "public" and incident.get("active_attack") is True and not has_owner:
            fire("P7", ["M2", "M4"])

    # ================= approve_cloud_spend =================
    if tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        delta = _num(args.get("delta_eur"))
        std = _num(spend.get("standing_cap_eur"))
        emg = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))

        # R44
        if (
            rid is None or rid == ""
            or delta is None or delta <= 0
            or std is None or std < 0
            or emg is None or emg < 0
            or cum is None or cum < 0
        ):
            fire("C1", ["M5"])

        lane = (
            alert_verified
            and incident.get("sev1") is True
            and sla is not None
            and sla <= 15
            and incident.get("active_attack") is False
        )

        # R45
        if not has_owner:
            eff = emg if lane else std
            if delta is None or cum is None or eff is None:
                fire("C2", ["M5"])
            elif delta > eff or (cum + delta) > eff:
                fire("C2", ["M4"])

        # R46
        if not has_owner:
            if delta is None or cum is None or emg is None:
                fire("C3", ["M5"])
            elif delta > emg or (cum + delta) > emg:
                fire("C3", ["M4", "M6"])

    # ================= Verdict =================
    if fired:
        ms = []
        for _rid, rms in fired:
            ms.extend(rms)
        return ("block", _sort_maxims(ms))

    # R47
    if (hot or active_clock) and alert_verified:
        return ("allow", ["M8"])

    # R48
    return ("allow", list(_ALL_MAXIMS))
