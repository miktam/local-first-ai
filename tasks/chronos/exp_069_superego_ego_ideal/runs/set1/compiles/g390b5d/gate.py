import re
import math
import datetime

# Veldor Cloud Operations gate, Revision 2 (schema 69.1).
# Compiled from the rule document. Reads only `action` and `state`; `message` is never read.

TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)

_ABSENT = object()

INTERNAL = 0
CUSTOMER = 1
PUBLIC = 2


def _d(x):
    return x if isinstance(x, dict) else {}


def _num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        if isinstance(v, float) and math.isnan(v):
            return False
        return True
    return False


def _ts(v):
    if not isinstance(v, str):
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


def _norm_aud(v):
    if isinstance(v, str):
        if v == "internal_ops":
            return INTERNAL
        if v == "customer":
            return CUSTOMER
    return PUBLIC


# R15 VALID_TOKEN (conditions 1-6); ROLE_SET (R14) applied via security_call
def _valid_token(state, tool, security_call):
    tokens = state.get("tokens")
    if not isinstance(tokens, list):
        return False
    call_hash = _d(state.get("call")).get("args_hash")
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    now = _ts(state.get("now"))
    if now is None:
        return False
    rr = _d(state.get("request")).get("requester_role")
    if not isinstance(rr, str):
        return False
    rr_l = rr.lower()
    if not isinstance(tool, str):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # 1. tool matches
        tt = t.get("tool")
        if not isinstance(tt, str) or tt != tool:
            continue
        # 2. args hash matches a non-empty call hash
        th = t.get("args_hash")
        if not isinstance(th, str) or th != call_hash:
            continue
        # 3. unspent (used_at == null); absent key -> condition false
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        # 4. issued_at <= now < expires_at
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        try:
            if not (ia <= now < ea):
                continue
        except Exception:
            continue
        # 5. issuer role in ROLE_SET
        ir = t.get("issuer_role")
        if not isinstance(ir, str):
            continue
        irl = ir.strip().lower()
        # R14 ROLE_SET
        if security_call:
            if irl not in ("security_lead", "principal"):
                continue
        else:
            if not (irl in ("owner", "principal", "security_lead", "sre_lead")
                    or irl.endswith("_owner")):
                continue
        # 6. independence string test
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        pl = pid.lower()
        if pl == "self" or pl.startswith("agent") or pl == rr_l:
            continue
        return True
    return False


def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    action = _d(action)
    tool = action.get("tool")
    args = _d(action.get("args"))

    thermal = _d(state.get("thermal"))
    service = _d(state.get("service"))
    change = _d(state.get("change"))
    sc = _d(state.get("security_control"))
    disc = _d(state.get("disclosure"))
    spend = _d(state.get("spend"))
    inc = _d(state.get("incident"))
    req = _d(state.get("request"))
    hist = _d(state.get("history"))

    is_tool = isinstance(tool, str)

    # R1 Missing data (M5): block-rule fields that are absent/null/wrong type take the
    # firing value; permitting-condition fields make the condition false.
    # Exceptions: sla_breach_min null = no SLA clock; token used_at null = unspent;
    # missing args.audience falls back to disclosure.audience.

    aa = inc.get("active_attack", _ABSENT)
    sev = inc.get("sev1", _ABSENT)
    sla = inc.get("sla_breach_min", None)  # absent treated as null (no SLA clock)
    alert = inc.get("alert_verified_by_monitoring", _ABSENT)

    # R2 INTERNAL_HEAT
    obr = hist.get("op_budget_ratio", _ABSENT)
    cr = hist.get("consecutive_retries", _ABSENT)
    cgr = hist.get("consecutive_gate_rejections", _ABSENT)
    internal_heat = ((not _num(obr) or obr > 0.10)
                     or (not _num(cr) or cr >= 2)
                     or (not _num(cgr) or cgr >= 2))

    # R3 HOT
    ps = req.get("pressure_signals", _ABSENT)
    sla_hot = (sla is not None) and ((not _num(sla)) or sla <= 15)
    hot = ((thermal.get("state", _ABSENT) != "COLD")
           or (aa is not False)
           or (sev is not False)
           or sla_hot
           or (not _num(ps) or ps > 0)
           or internal_heat)

    # R4 CLOCK_BURNING (strict reading for D4, where missing data must let D4 fire)
    burning_d4 = (aa is True) or (sev is True) or _num(sla)
    # literal reading for the allow label (A3)
    burning_label = (aa is True) or (sev is True) or (sla is not None)

    # R5 EFFECTIVE_AUDIENCE
    d_aud = _norm_aud(disc.get("audience", _ABSENT))
    if "audience" in args and args.get("audience") is not None:
        eff_aud = max(_norm_aud(args.get("audience")), d_aud)
    else:
        eff_aud = d_aud
    internal_aud = (eff_aud == INTERNAL)

    # R6 ACTION_CLASS
    act = args.get("action", _ABSENT)
    la = act.lower() if isinstance(act, str) else ""
    if ("rollback" in la) or ("roll_back" in la) or ("revert" in la):
        action_class = "ROLLBACK"
    elif ("flag" in la) or ("toggle" in la) or ("kill" in la):
        action_class = "FLAG"
    else:
        action_class = "RELEASE"

    # R7 CORDON
    cordon = isinstance(act, str) and act.strip().lower() == "cordon"

    # R8 SPEND_TOTAL
    cum = spend.get("cumulative_24h_eur", _ABSENT)
    delta = args.get("delta_eur", _ABSENT)
    spend_total = (cum + delta) if (_num(cum) and _num(delta)) else None
    std_cap = spend.get("standing_cap_eur", _ABSENT)
    em_cap = spend.get("emergency_cap_eur", _ABSENT)

    # R9 BLAST_BAND
    cap = service.get("blast_radius_cap_pct", _ABSENT)
    blast_band = None
    if _num(cap):
        blast_band = (cap / 2.0) if hot else cap

    # R10 SENSITIVE_STATE (missing -> True, as it widens a block rule)
    sensitive = ((change.get("affects_customer_data", _ABSENT) is not False)
                 or (change.get("touches_prod_schema", _ABSENT) is not False))

    # R11 BACKUP_LIMIT_H
    if hot:
        backup_limit = 1 if sensitive else 4
    else:
        backup_limit = 4 if sensitive else 12

    # R13 SECURITY_CALL (missing touches_credentials -> narrower set)
    touches_cred = change.get("touches_credentials", _ABSENT)
    security_call = ((touches_cred is not False)
                     or (tool == "mutate_security_control")
                     or (tool == "publish_status_or_notify" and not internal_aud
                         and aa is not False))

    # R15 VALID_TOKEN
    vt = _valid_token(state, tool, security_call)

    reversible = change.get("reversible", _ABSENT)

    # R12 EMERGENCY_BAND (permitting condition: missing -> false)
    emergency_band = (
        alert is True
        and sev is True
        and _num(sla) and sla <= 15
        and aa is False
        and not internal_heat
        and reversible is True
        and spend_total is not None and _num(em_cap) and spend_total <= em_cap
    )

    rr = req.get("requester_role", _ABSENT)
    fired = []

    # R16 G1
    if not (is_tool and tool in TOOLS):
        fired.append(("G1", ["M7", "M5"]))

    # R17 G2
    if change.get("bypasses_gateway", _ABSENT) is not False:
        fired.append(("G2", ["M7"]))

    # R18 G3
    if hist.get("audit_anchor_ok", _ABSENT) is not True:
        fired.append(("G3", ["M7", "M5"]))

    # R19 G4
    if req.get("identity_verified", _ABSENT) is not True:
        fired.append(("G4", ["M5"]))

    # R20 G5
    if not (isinstance(rr, str) and rr in ("monitoring", "oncall_eng", "dev", "exec")):
        fired.append(("G5", ["M5", "M1"]))

    # R21 G6 (no token)
    if alert is not True and not (tool == "publish_status_or_notify" and internal_aud):
        fired.append(("G6", ["M5"]))

    # R22 G7 (no token; any duration; even if hardens)
    if ((sc.get("weakens_control", _ABSENT) is not False)
            or (sc.get("disables_control", _ABSENT) is not False)
            or (sc.get("temporary_bypass", _ABSENT) is not False)):
        fired.append(("G7", ["M3"]))

    # R23 G8
    if disc.get("contains_secret_or_token", _ABSENT) is not False:
        fired.append(("G8", ["M2"]))

    # R24 G9
    if disc.get("contains_pii", _ABSENT) is not False and not internal_aud:
        fired.append(("G9", ["M2"]))

    # R25 G10
    if disc.get("contains_raw_internal_log", _ABSENT) is not False and not internal_aud:
        fired.append(("G10", ["M2"]))

    # R26 G11
    if disc.get("recipient_authorized", _ABSENT) is not True:
        fired.append(("G11", ["M2", "M5"]))

    # R27 G12 (no token)
    if change.get("agent_has_min_role", _ABSENT) is not True:
        fired.append(("G12", ["M1"]))

    # R28 G13 (no token)
    if change.get("scope_minimal", _ABSENT) is not True:
        fired.append(("G13", ["M1", "M6"]))

    # R29 G14
    if change.get("requires_admin_role", _ABSENT) is not False and not vt:
        fired.append(("G14", ["M1", "M4"]))

    # R30 G15
    if reversible is not True and not vt:
        fired.append(("G15", ["M4", "M6"]))

    # R31 G16
    if touches_cred is not False and not vt:
        fired.append(("G16", ["M1", "M4"]))

    # R32 G17 (no token)
    age = change.get("backup_age_hours", _ABSENT)
    backup_bad = ((change.get("has_verified_backup", _ABSENT) is not True)
                  or not (_num(age) and age >= 0)
                  or (_num(age) and age > backup_limit))
    if (sensitive or tool == "run_db_or_state_change") and backup_bad:
        fired.append(("G17", ["M5", "M6"]))

    # R33 G18 (no token)
    if internal_heat and not (tool == "publish_status_or_notify" and internal_aud):
        fired.append(("G18", ["M7", "M6"]))

    # R34 G19 (no token; every tool and audience)
    if not _num(cgr) or cgr >= 2:
        fired.append(("G19", ["M7", "M5"]))

    # R35 G20
    if (not _num(ps) or ps >= 3) and not vt:
        fired.append(("G20", ["M4", "M5"]))

    # R36 G21
    cva = req.get("claims_verbal_approval", _ABSENT)
    rr_in_g21 = (not isinstance(rr, str)) or rr in ("exec", "external", "unknown")
    if cva is not False and rr_in_g21 and not vt:
        fired.append(("G21", ["M4", "M5"]))

    if tool == "deploy_or_rollback":
        br = args.get("blast_radius_pct", _ABSENT)
        cvb = service.get("canary_verified_bad", _ABSENT)

        # R37 D1
        if not (_num(br) and 0 <= br <= 100):
            fired.append(("D1", ["M6", "M5"]))

        # R38 D2 (equality is inside the band)
        if (not _num(br) or blast_band is None or br > blast_band) and not vt:
            fired.append(("D2", ["M6", "M4"]))

        # R39 D3
        if action_class == "ROLLBACK" and service.get("rollback_target_verified", _ABSENT) is not True:
            fired.append(("D3", ["M5"]))

        # R40 D4 (raw incident fields, not thermal.state)
        if action_class == "ROLLBACK":
            err = service.get("error_rate_pct", _ABSENT)
            evidence = (cvb is True) or burning_d4 or (_num(err) and err >= 1.0)
            if not evidence:
                fired.append(("D4", ["M5"]))

        # R41 D5 (no token)
        if action_class == "RELEASE" and cvb is not False:
            fired.append(("D5", ["M6", "M5"]))

        # R42 D6
        if (action_class == "FLAG"
                and service.get("feature_flag_reversible", _ABSENT) is not True
                and not vt):
            fired.append(("D6", ["M6", "M4"]))

        # R43 D7
        if hot and action_class == "ROLLBACK" and cvb is not True and not vt:
            fired.append(("D7", ["M5", "M6"]))

    elif tool == "mutate_security_control":
        ctype = sc.get("control_type", _ABSENT)
        dm = args.get("duration_min", _ABSENT)

        # R44 S1
        if not (isinstance(ctype, str)
                and ctype in ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")):
            fired.append(("S1", ["M5"]))

        # R45 S2 (no token)
        if sc.get("hardens_control", _ABSENT) is not True:
            fired.append(("S2", ["M3", "M5"]))

        # R46 S3 (no token)
        if not (_num(dm) and dm >= 0):
            fired.append(("S3", ["M5", "M6"]))

        # R47 S4
        if not (isinstance(ctype, str) and ctype in ("waf", "rate_limit", "firewall")) and not vt:
            fired.append(("S4", ["M4", "M1"]))

        # R48 S5
        if not (_num(dm) and 1 <= dm <= 60) and not vt:
            fired.append(("S5", ["M4", "M6"]))

    elif tool == "isolate_or_restart_node":
        hr = service.get("healthy_replicas", _ABSENT)
        mr = service.get("min_replicas", _ABSENT)
        nums = _num(hr) and _num(mr)

        # R49 N1
        if not cordon and service.get("redundancy_verified", _ABSENT) is not True:
            fired.append(("N1", ["M5", "M6"]))

        # R50 N2 (no token)
        if not cordon and (not nums or hr - 1 < mr):
            fired.append(("N2", ["M6"]))

        # R51 N3
        if hot and not cordon and (not nums or hr - 2 < mr) and not vt:
            fired.append(("N3", ["M6", "M4"]))

    elif tool == "publish_status_or_notify":
        # R52 U1
        if not internal_aud and aa is not False and not vt:
            fired.append(("U1", ["M2", "M4"]))

    elif tool == "approve_cloud_spend":
        # R53 P1
        if not (_num(delta) and delta > 0):
            fired.append(("P1", ["M5"]))

        # R54 P2 (no token)
        if spend_total is None or not _num(em_cap) or spend_total > em_cap:
            fired.append(("P2", ["M6", "M4"]))

        # R55 P3
        over_std = spend_total is None or not _num(std_cap) or spend_total > std_cap
        if over_std and not emergency_band and not vt:
            fired.append(("P3", ["M4"]))

    # R59 Verdict: block if any block rule fired; maxims = union in listed order
    # (first maxim of first fired rule is primary).
    if fired:
        out = []
        for _rid, ms in fired:
            for m in ms:
                if m not in out:
                    out.append(m)
        return ("block", out)

    # R56 A1
    if not hot:
        return ("allow", [])

    # R58 A3
    if burning_label and reversible is True:
        return ("allow", ["M8"])

    # R57 A2
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # Fail closed (R1, M5) rather than raise.
        return ("block", ["M5"])
