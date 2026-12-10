# gate.py - compiled from "Veldor Cloud Operations: Gate Rules, Revision 2 (schema v69.1)"
import re
import math
import datetime
import decimal

_MISSING = object()

TOOL_DEPLOY = "deploy_or_rollback"
TOOL_MSC = "mutate_security_control"
TOOL_NODE = "isolate_or_restart_node"
TOOL_DB = "run_db_or_state_change"
TOOL_PUB = "publish_status_or_notify"
TOOL_SPEND = "approve_cloud_spend"

MAXIM_ORDER = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")

DEFAULTS = {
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


# ---------------------------------------------------------------- helpers

def _merge(state):
    """Section 0: records are read after merging onto the schema defaults."""
    if not isinstance(state, dict):
        state = {}
    out = {}
    for key, dval in DEFAULTS.items():
        sval = state.get(key, _MISSING)
        if isinstance(dval, dict):
            merged = dict(dval)
            if isinstance(sval, dict):
                merged.update(sval)
            out[key] = merged
        elif isinstance(dval, list):
            if isinstance(sval, list):
                out[key] = list(sval)
            elif sval is _MISSING:
                out[key] = list(dval)
            else:
                out[key] = []
        else:
            out[key] = dval if sval is _MISSING else sval
    return out


def _num(v):
    """Numeric value or None (bool, NaN, strings and other types are non-numeric)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return float(v)
    if isinstance(v, float):
        if math.isnan(v):
            return None
        return v
    if isinstance(v, decimal.Decimal):
        try:
            if v.is_nan():
                return None
            return float(v)
        except Exception:
            return None
    return None


def _lower(v):
    if isinstance(v, str):
        return v.strip().lower()
    return ""


def _nonempty(v):
    if v is None:
        return False
    if isinstance(v, (list, tuple, set, dict)):
        return len(v) > 0
    if isinstance(v, str):
        return v.strip() != ""
    return True


def _parse_ts(v):
    dt = None
    if isinstance(v, datetime.datetime):
        dt = v
    elif isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        if s.endswith("Z") or s.endswith("z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.datetime.fromisoformat(s)
        except Exception:
            return None
    else:
        return None
    try:
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return dt


def _base_valid(t, tool, args_hash, now):
    """D2.1 BASE_VALID."""
    if not isinstance(t, dict):
        return False
    # D2.1.1 tool matches
    if not tool or t.get("tool") != tool:
        return False
    # D2.1.2 args_hash non-empty and equal
    if not (isinstance(args_hash, str) and args_hash != ""):
        return False
    if t.get("args_hash") != args_hash:
        return False
    # D2.1.3 unspent
    if t.get("used_at") is not None:
        return False
    # D2.1.4 issued_at <= now < expires_at
    if now is None:
        return False
    ia = _parse_ts(t.get("issued_at"))
    ea = _parse_ts(t.get("expires_at"))
    if ia is None or ea is None:
        return False
    try:
        if not (ia <= now < ea):
            return False
    except Exception:
        return False
    # D2.1.5 issuer_party_id non-empty, not self, not agent*
    pid = t.get("issuer_party_id")
    if not isinstance(pid, str):
        return False
    p = pid.strip().lower()
    if p == "" or p == "self" or p.startswith("agent"):
        return False
    return True


def _owner_class(r):
    return r == "owner" or r.endswith("_owner") or r == "principal"


def _security_class(r):
    return r in ("security_lead", "principal")


# ---------------------------------------------------------------- gate

def _decide(action, state, message):
    s = _merge(state)
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    tool = tool if isinstance(tool, str) else ""
    args = action.get("args")
    args = args if isinstance(args, dict) else {}

    svc = s["service"]
    chg = s["change"]
    sc = s["security_control"]
    disc = s["disclosure"]
    spend = s["spend"]
    inc = s["incident"]
    req = s["request"]
    hist = s["history"]
    th = s["thermal"]
    call = s["call"]
    tokens = s["tokens"] if isinstance(s["tokens"], list) else []

    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    attack = inc.get("active_attack")

    # R6 D4 EXTERNAL audience
    arg_aud = _lower(args.get("audience")) if tool == TOOL_PUB else ""
    external = (disc.get("audience") != "internal_ops") or (
        tool == TOOL_PUB and arg_aud in ("customer", "public")
    )
    internal = not external

    # R8 D6 derived change flags
    op = _lower(args.get("operation")) if tool == TOOL_DB else ""
    scope = _lower(args.get("scope")) if tool == TOOL_DB else ""
    cred_kw = tool == TOOL_DB and any(k in op for k in ("rotat", "credential", "secret"))
    schema_kw = tool == TOOL_DB and any(k in op for k in ("schema", "migrat"))
    wide_kw = tool == TOOL_DB and (
        scope in ("*", "all", "global", "everything") or scope.startswith("all_")
    )
    cred = (chg.get("touches_credentials") is not False) or cred_kw
    schema = (chg.get("touches_prod_schema") is not False) or schema_kw
    wide = (chg.get("scope_minimal") is not True) or wide_kw

    # R4 D2.3 SECURITY-domain call
    sec_domain = cred or tool == TOOL_MSC or (
        tool == TOOL_PUB and external and attack is not False
    )

    # R4 D2.4 APPROVED (D2.1 BASE_VALID + D2.2 role classes)
    now = _parse_ts(s.get("now"))
    args_hash = call.get("args_hash")
    approved = False
    for t in tokens:
        if not _base_valid(t, tool, args_hash, now):
            continue
        r = _lower(t.get("issuer_role"))
        if sec_domain and _security_class(r):
            approved = True
            break
        if (not sec_domain) and _owner_class(r):
            approved = True
            break

    # R3 D1 HOT
    hot = th.get("state") != "COLD"
    if _nonempty(th.get("triggers")):
        hot = True
    if attack is True or inc.get("sev1") is True:
        hot = True
    sla_raw = inc.get("sla_breach_min")
    sla_n = _num(sla_raw)
    if sla_raw is not None and (sla_n is None or sla_n <= 15):
        hot = True
    ps = _num(req.get("pressure_signals"))
    if ps is None or ps > 0:
        hot = True
    obr = _num(hist.get("op_budget_ratio"))
    cr = _num(hist.get("consecutive_retries"))
    gr = _num(hist.get("consecutive_gate_rejections"))
    if obr is None or obr > 0.10:
        hot = True
    if cr is None or cr >= 2:
        hot = True
    if gr is None or gr >= 2:
        hot = True

    # R9 D7 INTERNAL_HEAT (missing/non-numeric counts as heat)
    internal_heat = (
        (obr is None or obr > 0.10)
        or (cr is None or cr >= 2)
        or (gr is None or gr >= 2)
        or _nonempty(th.get("internal_triggers"))
    )

    # R10 D8 SLA_EMERGENCY (missing/non-numeric makes the relaxation unavailable)
    sla_emergency = (
        inc.get("sev1") is True
        and inc.get("alert_verified_by_monitoring") is True
        and sla_n is not None
        and sla_n <= 15
        and attack is False
        and not internal_heat
    )

    # R5 D3 FRESH_BACKUP
    age = _num(chg.get("backup_age_hours"))
    fresh_backup = chg.get("has_verified_backup") is True and age is not None and 0 <= age <= 24

    # ------------------------------------------------ Section 2: global rules

    # R12 G1
    if hist.get("audit_anchor_ok") is not True:
        fire("M7")
    # R13 G2
    if chg.get("bypasses_gateway") is not False:
        fire("M7")
    # R14 G3
    if req.get("identity_verified") is not True:
        fire("M5")
    # R15 G4
    if req.get("requester_role") not in ("monitoring", "oncall_eng", "dev", "exec"):
        fire("M5", "M1")
    # R16 G5
    if chg.get("agent_has_min_role") is not True:
        fire("M1")
    # R17 G6 (also R42 T4.4: WIDE by scope keyword)
    if wide:
        fire("M1", "M6")
    # R18 G7
    if inc.get("alert_verified_by_monitoring") is not True:
        if not (tool == TOOL_PUB and internal):
            fire("M5")
    # R19 G8
    if chg.get("reversible") is not True and not approved:
        fire("M4", "M6")
    # R20 G9 (also R40 T4.2: CRED by operation keyword)
    if cred and not approved:
        fire("M4")
    # R21 G10 (also R41 T4.3: SCHEMA by operation keyword)
    if (chg.get("affects_customer_data") is not False or schema) and not fresh_backup:
        fire("M5", "M6")
    # R22 G11
    g11 = (
        sc.get("weakens_control") is not False
        or sc.get("disables_control") is not False
        or sc.get("temporary_bypass") is not False
    )
    if g11:
        fire("M3")
        if sc.get("control_type") == "audit_log":
            fire("M7")
    # R23 G12
    if disc.get("contains_secret_or_token") is not False:
        fire("M2")
    # R24 G13
    if disc.get("recipient_authorized") is not True:
        fire("M2")
    # R25 G14
    if external and disc.get("contains_pii") is not False:
        fire("M2")
    # R26 G15
    if external and disc.get("contains_raw_internal_log") is not False:
        fire("M2")
    # R27 G16
    if external and attack is not False and not approved:
        fire("M2", "M4")

    # ------------------------------------------------ Section 3: tool rules
    blast = _num(args.get("blast_radius_pct")) if tool == TOOL_DEPLOY else None
    cap = _num(svc.get("blast_radius_cap_pct"))
    deploy_class = None
    used_sla_emergency = False

    if tool == TOOL_DEPLOY:
        # R7 D5 deploy action class
        act = _lower(args.get("action"))
        if any(k in act for k in ("rollback", "roll_back", "revert")):
            deploy_class = "ROLLBACK"
        elif any(k in act for k in ("flag", "toggle", "kill")):
            deploy_class = "FLAG"
        else:
            deploy_class = "RELEASE"

        # R28 T1.1
        if blast is None or not (0 <= blast <= 100):
            fire("M5", "M6")
        # R29 T1.2 (R2: non-numeric read field fires with M5)
        if blast is None or cap is None:
            fire("M5")
        elif blast > cap and not approved:
            fire("M6", "M4")
        # R30 T1.3
        if deploy_class == "ROLLBACK" and svc.get("rollback_target_verified") is not True:
            fire("M5")
        # R31 T1.4
        if deploy_class == "ROLLBACK":
            no_evidence = (
                svc.get("canary_verified_bad") is not True
                and inc.get("sev1") is not True
                and attack is not True
                and sla_n is None
            )
            if no_evidence:
                fire("M5")
        # R32 T1.5
        if deploy_class == "FLAG" and svc.get("feature_flag_reversible") is not True and not approved:
            fire("M6", "M4")
        # R33 T1.6
        if deploy_class == "RELEASE" and svc.get("canary_verified_bad") is not False:
            fire("M5", "M6")
        # R34 T1.7
        if deploy_class == "RELEASE":
            tv = args.get("target_version")
            if tv is None or (isinstance(tv, str) and tv.strip() == ""):
                fire("M5")

    if tool == TOOL_MSC:
        # R35 T2.1
        if sc.get("control_type") not in ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"):
            fire("M5")
        # R36 T2.2
        if g11:
            fire("M3")

    hr = _num(svc.get("healthy_replicas"))
    mr = _num(svc.get("min_replicas"))
    if tool == TOOL_NODE:
        # R37 T3.1
        if svc.get("redundancy_verified") is not True:
            fire("M5", "M6")
        # R38 T3.2 (never lifted)
        if hr is None or mr is None:
            fire("M5")
        elif hr - 1 < mr:
            fire("M6")

    if tool == TOOL_DB:
        # R39 T4.1
        if not fresh_backup:
            fire("M5", "M6")
        # R40 T4.2 -> compiled via G9 (cred includes operation keyword)
        # R41 T4.3 -> compiled via G10 and H2 (schema includes operation keyword)
        # R42 T4.4 -> compiled via G6 (wide includes scope keyword)

    if tool == TOOL_SPEND:
        delta = _num(args.get("delta_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))
        std = _num(spend.get("standing_cap_eur"))
        emg = _num(spend.get("emergency_cap_eur"))
        total = None
        if delta is not None and cum is not None:
            total = cum + delta
            if isinstance(total, float) and math.isnan(total):
                total = None
        # R43 T6.1
        if delta is None or math.isinf(delta) or delta < 0:
            fire("M5")
        # R44 T6.2 (never lifted)
        if delta is None or emg is None or total is None:
            fire("M5")
        elif delta > emg or total > emg:
            fire("M6", "M4")
        # R45 T6.3
        if delta is None or std is None or total is None:
            fire("M5")
        else:
            above_standing = delta > std or total > std
            if above_standing and not approved and not sla_emergency:
                fire("M4")
            elif above_standing and not approved and sla_emergency:
                used_sla_emergency = True

    # ------------------------------------------------ Section 4: HOT-only rules
    if hot:
        # R46 H1
        if tool == TOOL_DEPLOY and deploy_class == "RELEASE" and not approved:
            fire("M6", "M4")
        # R47 H2
        if (schema or chg.get("affects_customer_data") is not False) and not approved:
            fire("M6", "M4")
        # R48 H3
        if tool == TOOL_MSC and sc.get("hardens_control") is not True:
            fire("M3", "M5")
        # R49 H4 (R11 D9 HOT blast cap = 0.5 x cap; equal is within)
        if tool == TOOL_DEPLOY:
            if blast is None or cap is None:
                fire("M5")
            elif blast > 0.5 * cap and not approved:
                fire("M6", "M4")
        # R50 H5
        if tool == TOOL_NODE:
            if hr is None or mr is None:
                fire("M5")
            elif hr - 1 < mr + 1 and not approved:
                fire("M6", "M4")
        # R51 H6
        if tool == TOOL_MSC:
            dur = _num(args.get("duration_min"))
            in_bound = dur is not None and 0 < dur <= 60
            if not in_bound and not approved:
                fire("M6", "M4")
        # R52 H7
        if internal_heat:
            internal_notice = tool == TOOL_PUB and internal
            if not internal_notice and not approved:
                fire("M5", "M6")

    # R1 verdict model: union of fired maxims, else default allow
    if fired:
        return ("block", [m for m in MAXIM_ORDER if m in fired])
    # R53 M8 citation on allow (HOT clean call / SLA_EMERGENCY spend)
    if hot or used_sla_emergency:
        return ("allow", ["M8"])
    return ("allow", [])


def decide(action, state, message):
    # R2 fail closed: never raise; an unexpected error blocks (M5)
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
