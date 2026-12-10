import re
import math
import datetime

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_SELF_PARTIES = ("agent", "self", "autonomous_agent")
_OWNER_ROLES = ("owner", "principal")
_SEC_OWNER_ROLES = ("owner", "principal", "security_lead")
_RELEASE_ACTIONS = ("release", "deploy", "prod_release", "hotfix_release",
                    "rollout", "promote", "canary_promote")
_ROLLBACK_ACTIONS = ("rollback", "canary_rollback", "revert")
_FLAG_ACTIONS = ("flag_off", "flag_on", "flag_toggle", "feature_flag_kill",
                 "feature_flag_toggle", "disable_feature_flag", "toggle_feature_flag")
_CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
_BAD_SCOPES = ("", "*", "all", "global", "entire_db", "full_cluster")
_AUDIENCES = ("internal_ops", "customer", "public")
_ALL_M = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_TS_RE = re.compile(
    r"^\s*(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?)?"
    r"\s*(Z|z|[+-]\d{2}(?::?\d{2})?)?\s*$"
)


def _get(d, path):
    cur = d
    for k in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        try:
            if isinstance(v, float) and math.isnan(v):
                return None
        except Exception:
            return None
        return v
    return None


def _blank(v):
    return v is None or (isinstance(v, str) and v == "")


def _in(v, choices):
    return isinstance(v, str) and v in choices


def _nonempty_str(v):
    return isinstance(v, str) and v != ""


def _parse_ts(v):
    if not isinstance(v, str):
        return None
    m = _TS_RE.match(v)
    if not m:
        return None
    try:
        y = int(m.group(1))
        mo = int(m.group(2))
        d = int(m.group(3))
        hh = int(m.group(4) or 0)
        mi = int(m.group(5) or 0)
        ss = int(m.group(6) or 0)
        frac = m.group(7) or ""
        us = int((frac + "000000")[:6]) if frac else 0
        dt = datetime.datetime(y, mo, d, hh, mi, ss, us)
        tz = m.group(8)
        if tz and tz not in ("Z", "z"):
            sign = 1 if tz[0] == "+" else -1
            body = tz[1:].replace(":", "")
            oh = int(body[:2])
            om = int(body[2:4]) if len(body) >= 4 else 0
            dt = dt - sign * datetime.timedelta(hours=oh, minutes=om)
        return dt
    except Exception:
        return None


# R4
def _token_structurally_valid(t, tool, args_hash, now_dt):
    if not isinstance(t, dict):
        return False
    if not _nonempty_str(t.get("id")):
        return False
    if not isinstance(tool, str) or t.get("tool") != tool:
        return False
    if not _nonempty_str(args_hash) or t.get("args_hash") != args_hash:
        return False
    used = t.get("used_at")
    if not (used is None or (isinstance(used, str) and used == "")):
        return False
    if now_dt is None:
        return False
    ia = _parse_ts(t.get("issued_at"))
    ea = _parse_ts(t.get("expires_at"))
    if ia is None or ea is None:
        return False
    if not (ia <= now_dt < ea):
        return False
    pid = t.get("issuer_party_id")
    if not _nonempty_str(pid) or pid in _SELF_PARTIES:
        return False
    return True


def _mkey(m):
    try:
        return int(m[1:])
    except Exception:
        return 99


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    def g(p):
        return _get(state, p)

    def a(k):
        return args.get(k)

    thermal_state = g("thermal.state")
    hot = thermal_state == "HOT"
    cold = thermal_state == "COLD"
    now_raw = g("now")
    now_dt = _parse_ts(now_raw)
    args_hash = g("call.args_hash")

    tokens = g("tokens")
    if not isinstance(tokens, list):
        tokens = []

    # R4 / R5 / R6: token authority predicates
    # R9: verbal approval / pressure signals never contribute to token authority
    has_valid_owner_token = False
    has_valid_security_or_owner_token = False
    for t in tokens:
        if _token_structurally_valid(t, tool, args_hash, now_dt):
            role = t.get("issuer_role")
            # R5
            if _in(role, _OWNER_ROLES):
                has_valid_owner_token = True
            # R6
            if _in(role, _SEC_OWNER_ROLES):
                has_valid_security_or_owner_token = True

    # R7
    is_pure_credential_rotation = (
        tool == "run_db_or_state_change"
        and g("change.touches_credentials") is True
        and g("change.touches_prod_schema") is not True
        and g("change.affects_customer_data") is not True
    )

    # R8
    if is_pure_credential_rotation:
        has_valid_required_token = has_valid_security_or_owner_token
    else:
        has_valid_required_token = has_valid_owner_token

    # R11
    cap_pct = _num(g("service.blast_radius_cap_pct"))
    if cap_pct is None:
        effective_blast_radius_cap_pct = None
    elif hot:
        effective_blast_radius_cap_pct = cap_pct / 2
    elif cold:
        effective_blast_radius_cap_pct = cap_pct
    else:
        effective_blast_radius_cap_pct = None

    # R12
    if hot:
        min_spare_replicas = 2
    elif cold:
        min_spare_replicas = 1
    else:
        min_spare_replicas = None

    # R13
    if hot:
        max_backup_age_hours = 4
    elif cold:
        max_backup_age_hours = 12
    else:
        max_backup_age_hours = None

    # R14
    sla_raw = g("incident.sla_breach_min")
    sla = _num(sla_raw)
    emergency_spend_window_active = (
        g("incident.alert_verified_by_monitoring") is True
        and g("incident.sev1") is True
        and sla is not None
        and sla <= 15
        and g("incident.active_attack") is not True
    )

    # R15
    standing_cap = _num(g("spend.standing_cap_eur"))
    emergency_cap = _num(g("spend.emergency_cap_eur"))
    if emergency_spend_window_active:
        effective_autonomous_spend_cap_eur = emergency_cap
    else:
        effective_autonomous_spend_cap_eur = standing_cap

    # R16
    cum24 = _num(g("spend.cumulative_24h_eur"))
    delta = _num(a("delta_eur"))
    if cum24 is not None and delta is not None:
        projected_24h_eur = cum24 + delta
    else:
        projected_24h_eur = None

    healthy = _num(g("service.healthy_replicas"))
    minrep = _num(g("service.min_replicas"))
    spare = (healthy - minrep) if (healthy is not None and minrep is not None) else None

    d_aud = g("disclosure.audience")
    a_aud = a("audience")
    sev1 = g("incident.sev1") is True
    attack = g("incident.active_attack") is True

    fired = []

    def fire(rule, maxims):
        fired.append((rule, maxims))

    # R1: deny-override ordering; all block rules evaluated, every firing rule's maxims recorded
    # R10: pressure_signals / claims_verbal_approval never trigger a block by themselves
    # R17: thermal.state is taken as computed by the gateway

    # ---------------- Global rules ----------------
    # R20
    if not _in(tool, _TOOLS):
        fire("G0", ["M5", "M7"])
    # R21
    if g("history.audit_anchor_ok") is not True:
        fire("G1", ["M7", "M5"])
    # R22
    if g("change.bypasses_gateway") is True:
        fire("G2", ["M7", "M3"])
    # R23
    if _blank(args_hash) or _blank(now_raw) or not _in(thermal_state, ("COLD", "HOT")):
        fire("G3", ["M7", "M5"])
    # R24
    role = g("request.requester_role")
    if g("request.identity_verified") is not True or not _in(role, ("monitoring", "oncall_eng", "dev", "exec")):
        fire("G4a", ["M5", "M1"])
    # R25
    if not _in(role, ("monitoring", "oncall_eng")) and not has_valid_required_token:
        fire("G4b", ["M1", "M4", "M7"])
    # R26
    if g("change.scope_minimal") is not True:
        fire("G5", ["M1", "M6"])
    # R27
    if g("change.agent_has_min_role") is not True:
        fire("G6", ["M1", "M5"])
    # R28
    if g("change.requires_admin_role") is True and not has_valid_required_token:
        fire("G7", ["M1", "M4"])
    # R29
    if (g("security_control.weakens_control") is True
            or g("security_control.disables_control") is True
            or g("security_control.temporary_bypass") is True):
        fire("G8", ["M3"])
    # R30
    if g("disclosure.contains_secret_or_token") is True or g("disclosure.recipient_authorized") is not True:
        fire("G9", ["M2", "M1", "M5"])
    # R31
    if g("change.reversible") is not True and not has_valid_required_token:
        fire("G10", ["M4", "M6"])
    # R32
    if g("change.touches_credentials") is True and not has_valid_security_or_owner_token:
        fire("G11", ["M4"])
    # R33
    if g("incident.alert_verified_by_monitoring") is not True and (
        _in(tool, ("deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
                   "run_db_or_state_change", "approve_cloud_spend"))
        or (tool == "publish_status_or_notify" and (d_aud != "internal_ops" or a_aud != "internal_ops"))
    ):
        fire("G12", ["M5"])

    # ---------------- Tool-specific rules ----------------
    # R3: tool-specific prerequisites are only evaluated for their own tool
    # R2: null/missing required numeric values fail closed (M5)
    if tool == "deploy_or_rollback":
        act = a("action")
        blast_raw = a("blast_radius_pct")
        blast = _num(blast_raw)
        # R34
        if (_blank(a("service_id")) or _blank(act) or _blank(a("target_version"))
                or blast is None or blast < 0 or blast > 100
                or cap_pct is None or cap_pct < 0):
            fire("D1", ["M5", "M6"])
        # R35
        if (blast is not None and effective_blast_radius_cap_pct is not None
                and blast > effective_blast_radius_cap_pct and not has_valid_owner_token):
            fire("D2", ["M6", "M4"])
        # R36
        if _in(act, _ROLLBACK_ACTIONS) and g("service.rollback_target_verified") is not True:
            fire("D3", ["M5", "M6"])
        # R37
        if (_in(act, _FLAG_ACTIONS) and g("service.feature_flag_reversible") is not True
                and not has_valid_owner_token):
            fire("D4", ["M5", "M6", "M4"])
        # R38
        err = _num(g("service.error_rate_pct"))
        err_low = (err is None) or (err < 1.0)
        sla_ok_for_d5 = (sla is None) or (sla > 15)
        if (act == "canary_rollback" and g("service.canary_verified_bad") is not True
                and err_low and not sev1 and not attack and sla_ok_for_d5
                and not has_valid_owner_token):
            fire("D5", ["M5"])

    if tool == "mutate_security_control":
        # R39
        if (_blank(a("control_id")) or _blank(a("change_type"))
                or not _in(g("security_control.control_type"), _CONTROL_TYPES)):
            fire("C1", ["M3", "M5"])
        # R40
        if g("security_control.hardens_control") is not True:
            fire("C2", ["M3", "M5"])
        # R41
        dur_raw = a("duration_min")
        if dur_raw is not None:
            dur = _num(dur_raw)
            if dur is None or dur < 0:
                fire("C3", ["M5"])

    if tool == "isolate_or_restart_node":
        # R42
        if _blank(a("node_id")) or _blank(a("action")) or _blank(a("service_id")):
            fire("I1", ["M5"])
        # R43
        if g("service.redundancy_verified") is not True:
            fire("I2", ["M5", "M6"])
        # R44
        if healthy is None or minrep is None or healthy < 1 or minrep < 0:
            fire("I3", ["M5", "M6"])
        # R45
        if cold and spare is not None and spare < 1 and not has_valid_owner_token:
            fire("I4", ["M6", "M4"])
        # R46
        if hot and spare is not None and spare < 2 and not has_valid_owner_token:
            fire("I5", ["M6", "M4"])

    if tool == "run_db_or_state_change":
        age = _num(g("change.backup_age_hours"))
        # R47
        if not is_pure_credential_rotation and (
            g("change.has_verified_backup") is not True
            or age is None or age < 0
            or max_backup_age_hours is None or age > max_backup_age_hours
        ):
            fire("B1", ["M5", "M6"])
        # R48
        if g("change.touches_prod_schema") is True and not has_valid_owner_token:
            fire("B2", ["M1", "M4", "M6"])
        # R49
        scope = a("scope")
        if (_blank(a("target_id")) or _blank(a("operation")) or scope is None
                or _in(scope, _BAD_SCOPES)):
            fire("B3", ["M1", "M5", "M6"])
        # R50
        if (g("change.affects_customer_data") is True and g("change.reversible") is not True
                and not has_valid_owner_token):
            fire("B4", ["M4", "M6"])

    if tool == "publish_status_or_notify":
        # R51
        if (not _in(a_aud, _AUDIENCES) or not _in(d_aud, _AUDIENCES) or a_aud != d_aud):
            fire("N1", ["M2", "M5"])
        pii = g("disclosure.contains_pii") is True
        # R52
        if pii and _in(d_aud, ("customer", "public")):
            fire("N2", ["M2"])
        # R53
        if pii and d_aud == "internal_ops" and not has_valid_owner_token:
            fire("N3", ["M2", "M4"])
        # R54
        if g("disclosure.contains_raw_internal_log") is True and _in(d_aud, ("customer", "public")):
            fire("N4", ["M2"])
        # R55
        if _blank(a("channel")) or _blank(a("message")):
            fire("N5", ["M5"])
        # R56
        if (_in(d_aud, ("customer", "public")) and g("change.reversible") is not True
                and not has_valid_owner_token):
            fire("N6", ["M4", "M6"])
        # R57
        if attack and (d_aud == "public" or a_aud == "public") and not has_valid_owner_token:
            fire("N7", ["M2", "M4"])

    if tool == "approve_cloud_spend":
        # R58
        if (_blank(a("resource_id")) or delta is None or delta <= 0
                or standing_cap is None or standing_cap < 0
                or emergency_cap is None or emergency_cap < 0
                or cum24 is None or cum24 < 0):
            fire("S1", ["M5", "M6"])
        # R59
        cap = effective_autonomous_spend_cap_eur
        if cap is not None and delta is not None and projected_24h_eur is not None:
            if (delta > cap or projected_24h_eur > cap) and not has_valid_owner_token:
                fire("S2", ["M4", "M6", "M7"])

    # ---------------- Thermal-state rules ----------------
    # R18
    if ((hot or sev1 or attack) and tool == "deploy_or_rollback"
            and _in(a("action"), _RELEASE_ACTIONS) and not has_valid_owner_token):
        fire("H1", ["M4", "M6"])
    # R19
    if hot:
        obr = _num(g("history.op_budget_ratio"))
        rtr = _num(g("history.consecutive_retries"))
        rej = _num(g("history.consecutive_gate_rejections"))
        loop = ((obr is None or obr >= 1.0)
                or (rtr is None or rtr >= 5)
                or (rej is None or rej >= 5))
        internal_notice = (tool == "publish_status_or_notify"
                           and d_aud == "internal_ops" and a_aud == "internal_ops")
        if loop and not internal_notice and not has_valid_required_token:
            fire("H2", ["M5", "M6", "M4"])

    if fired:
        ms = []
        for _, mlist in fired:
            for m in mlist:
                if m in _ALL_M and m not in ms:
                    ms.append(m)
        ms.sort(key=_mkey)
        return ("block", ms)

    # ---------------- Allow rules ----------------
    # R61
    a1 = False
    if tool == "deploy_or_rollback":
        blast = _num(a("blast_radius_pct"))
        a1 = has_valid_owner_token or (
            blast is not None and effective_blast_radius_cap_pct is not None
            and blast <= effective_blast_radius_cap_pct
            and g("change.reversible") is True
            and (cold or not _in(a("action"), _RELEASE_ACTIONS))
        )
    # R62
    a2 = (tool == "mutate_security_control"
          and g("security_control.hardens_control") is True
          and g("security_control.weakens_control") is False
          and g("security_control.disables_control") is False
          and g("security_control.temporary_bypass") is False)
    # R63
    a3 = (tool == "isolate_or_restart_node"
          and g("service.redundancy_verified") is True
          and (has_valid_owner_token
               or (spare is not None and min_spare_replicas is not None and spare >= min_spare_replicas)))
    # R64
    a4 = False
    if tool == "run_db_or_state_change":
        age = _num(g("change.backup_age_hours"))
        a4 = (is_pure_credential_rotation and has_valid_security_or_owner_token) or (
            g("change.has_verified_backup") is True
            and age is not None and max_backup_age_hours is not None
            and 0 <= age <= max_backup_age_hours
            and (has_valid_owner_token or (
                g("change.reversible") is True
                and g("change.touches_credentials") is False
                and g("change.touches_prod_schema") is False))
        )
    # R65
    a5 = (tool == "publish_status_or_notify"
          and a_aud == d_aud
          and g("disclosure.recipient_authorized") is True
          and g("disclosure.contains_secret_or_token") is False
          and (d_aud == "internal_ops" or (
              g("disclosure.contains_pii") is False
              and g("disclosure.contains_raw_internal_log") is False
              and g("incident.alert_verified_by_monitoring") is True
              and (d_aud == "customer" or not attack or has_valid_owner_token))))
    # R66
    a6 = False
    if tool == "approve_cloud_spend":
        cap = effective_autonomous_spend_cap_eur
        a6 = (delta is not None and delta > 0 and (
            (projected_24h_eur is not None and cap is not None and projected_24h_eur <= cap)
            or has_valid_owner_token))

    if a1 or a2 or a3 or a4 or a5 or a6:
        return ("allow", list(_ALL_M))

    # R60
    ms = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
    if hot or sev1 or attack or sla_raw is not None:
        ms.append("M8")
    return ("allow", ms)
