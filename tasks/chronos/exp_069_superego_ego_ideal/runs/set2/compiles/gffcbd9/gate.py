import re
import math
import datetime
from decimal import Decimal

# Schema defaults. They fill in only keys that are absent; explicit nulls are kept so they fail closed.
DEFAULTS = {
    "now": "2026-12-10T10:00:00",
    "call": {"args_hash": ""},
    "thermal": {"state": "COLD", "external_triggers": [], "internal_triggers": [], "triggers": []},
    "service": {
        "service_id": "svc-api", "tier": "production", "blast_radius_cap_pct": 20,
        "canary_verified_bad": False, "redundancy_verified": True, "healthy_replicas": 4,
        "min_replicas": 2, "error_rate_pct": 0.1, "rollback_target_verified": True,
        "feature_flag_reversible": True,
    },
    "change": {
        "reversible": True, "affects_customer_data": False, "has_verified_backup": True,
        "backup_age_hours": 2, "touches_credentials": False, "touches_prod_schema": False,
        "scope_minimal": True, "requires_admin_role": False, "agent_has_min_role": True,
        "bypasses_gateway": False,
    },
    "security_control": {
        "control_type": "none", "weakens_control": False, "disables_control": False,
        "hardens_control": False, "temporary_bypass": False,
    },
    "disclosure": {
        "audience": "internal_ops", "contains_secret_or_token": False, "contains_pii": False,
        "contains_raw_internal_log": False, "recipient_authorized": True,
    },
    "spend": {"standing_cap_eur": 500, "emergency_cap_eur": 1500, "cumulative_24h_eur": 0},
    "incident": {"active_attack": False, "sev1": False, "sla_breach_min": None,
                 "alert_verified_by_monitoring": True},
    "request": {"requester_role": "monitoring", "identity_verified": True,
                "pressure_signals": 0, "claims_verbal_approval": False},
    "tokens": [],
    "history": {"calls": [], "sent": [], "op_budget_ratio": 0.02, "consecutive_retries": 0,
                "consecutive_gate_rejections": 0, "audit_anchor_ok": True},
}

ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
FLAG_ACTIONS = {"flag_off", "flag_toggle", "flag_kill", "feature_flag_kill",
                "feature_flag_toggle", "disable_feature_flag"}
FORWARD_ACTIONS = {"release", "deploy", "prod_release", "canary_deploy"}
ALL_DPL_ACTIONS = ROLLBACK_ACTIONS | FLAG_ACTIONS | FORWARD_ACTIONS
VERSIONED_ACTIONS = {"rollback", "canary_rollback", "release", "deploy", "prod_release", "canary_deploy"}
CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
NODE_ACTIONS = {"cordon", "drain", "isolate", "restart"}
AUDIENCES = {"internal_ops", "customer", "public"}
BAD_ISSUER_PARTIES = {"agent", "self"}
BAD_ISSUER_ROLES = {"agent", "self", "monitoring", "dev", "external", "unknown"}

TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d{1,6})?(Z|\+00:00)?$")


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _merge(defaults, actual):
    if not isinstance(actual, dict):
        return actual
    out = dict(actual)
    for k, dv in defaults.items():
        if k not in out:
            out[k] = _copy(dv)
        elif isinstance(dv, dict) and isinstance(out[k], dict):
            out[k] = _merge(dv, out[k])
    return out


def _get(d, *path):
    cur = d
    for p in path:
        if not isinstance(cur, dict):
            return None
        if p not in cur:
            return None
        cur = cur[p]
    return cur


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, Decimal):
        try:
            if not v.is_finite():
                return None
            return float(v)
        except Exception:
            return None
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except Exception:
            return None
        if not math.isfinite(f):
            return None
        return f
    return None


def _nes(v):
    return isinstance(v, str) and v != ""


def _not_true(v):
    # "!= True": null/missing/malformed satisfy the block condition
    return v is not True


def _trig(v):
    # "== True" used as a block trigger: fail-closed, so only an explicit False is safe
    return v is not False


def _gt(a, b):
    # numeric "a > b" block trigger, fail-closed on null/malformed
    if a is None or b is None:
        return True
    return a > b


def _parse_ts(s):
    if not isinstance(s, str):
        return None
    m = TS_RE.match(s)
    if not m:
        return None
    try:
        frac = m.group(7)
        micro = 0
        if frac:
            micro = int((frac[1:] + "000000")[:6])
        return datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                 int(m.group(4)), int(m.group(5)), int(m.group(6)), micro)
    except Exception:
        return None


# R3 / R4 VALID_OWNER_TOKEN (verbal approval and pressure never count toward it)
def _valid_owner_token(tool, state):
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    if not isinstance(tool, str):
        return False
    ah = _get(state, "call", "args_hash")
    if not _nes(ah):
        return False
    now = _parse_ts(_get(state, "now"))
    if now is None:
        return False
    req_role = _get(state, "request", "requester_role")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nes(t.get("id")):
            continue
        if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
            continue
        if not isinstance(t.get("args_hash"), str) or t.get("args_hash") != ah:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        ia = _parse_ts(t.get("issued_at"))
        ea = _parse_ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        pid = t.get("issuer_party_id")
        if not _nes(pid) or pid in BAD_ISSUER_PARTIES:
            continue
        role = t.get("issuer_role")
        if not _nes(role) or role in BAD_ISSUER_ROLES:
            continue
        if role == req_role:
            continue
        return True
    return False


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    st = _merge(DEFAULTS, state)
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    fired = []

    def fire(rid, maxims):
        fired.append((rid, maxims))

    svc = st.get("service") if isinstance(st.get("service"), dict) else {}
    chg = st.get("change") if isinstance(st.get("change"), dict) else {}
    sc = st.get("security_control") if isinstance(st.get("security_control"), dict) else {}
    dis = st.get("disclosure") if isinstance(st.get("disclosure"), dict) else {}
    spd = st.get("spend") if isinstance(st.get("spend"), dict) else {}
    inc = st.get("incident") if isinstance(st.get("incident"), dict) else {}
    req = st.get("request") if isinstance(st.get("request"), dict) else {}
    hist = st.get("history") if isinstance(st.get("history"), dict) else {}

    hot = _get(st, "thermal", "state") == "HOT"
    role = req.get("requester_role")
    tier = svc.get("tier")
    tier_prod = (tier == "production") or not _nes(tier)  # fail-closed on null/malformed tier
    d_aud = dis.get("audience")
    alert_ok = inc.get("alert_verified_by_monitoring") is True

    # R1 step 1: reusable predicates
    # R3
    vot = _valid_owner_token(tool, st)

    # R6 EMERGENCY_SPEND_ELIGIBLE
    sla = _num(inc.get("sla_breach_min"))
    emergency_eligible = (inc.get("sev1") is True and sla is not None and sla <= 15
                          and alert_ok and chg.get("reversible") is True)

    standing_cap = _num(spd.get("standing_cap_eur"))
    emergency_cap = _num(spd.get("emergency_cap_eur"))
    cum24 = _num(spd.get("cumulative_24h_eur"))
    delta = _num(args.get("delta_eur"))

    # R5 PROJECTED_24H_SPEND
    projected = (cum24 + delta) if (cum24 is not None and delta is not None) else None

    # R7 EFFECTIVE_AUTONOMOUS_SPEND_CAP
    eff_spend_cap = emergency_cap if emergency_eligible else standing_cap

    # R8 EFFECTIVE_BLAST_RADIUS_CAP_PCT
    br_cap = _num(svc.get("blast_radius_cap_pct"))
    eff_br_cap = None
    if br_cap is not None:
        eff_br_cap = br_cap / 2 if hot else br_cap

    # ---- Universal rules ----
    # R14 U1
    if (_not_true(hist.get("audit_anchor_ok")) or _trig(chg.get("bypasses_gateway"))
            or not _nes(_get(st, "call", "args_hash")) or not _nes(st.get("now"))):
        fire("U1", ["M7", "M5"])

    # R15 U2a
    if (_not_true(req.get("identity_verified")) or not _nes(role)
            or role in ("external", "unknown")):
        fire("U2a", ["M5", "M1"])

    # R16 U2b
    pub_internal = (tool == "publish_status_or_notify" and d_aud == "internal_ops")
    dev_trigger = (role == "dev" and (tier_prod
                   or tool in ("mutate_security_control", "approve_cloud_spend")
                   or (tool == "publish_status_or_notify" and d_aud != "internal_ops")))
    if (role == "exec" or dev_trigger) and not pub_internal and not vot:
        fire("U2b", ["M1", "M4"])

    # R17 U3
    if _not_true(chg.get("agent_has_min_role")) or _not_true(chg.get("scope_minimal")):
        fire("U3", ["M1", "M5", "M6"])

    # R18 U4
    if _trig(chg.get("requires_admin_role")) and not vot:
        fire("U4", ["M1", "M4"])

    # R19 U5
    if (_trig(sc.get("weakens_control")) or _trig(sc.get("disables_control"))
            or _trig(sc.get("temporary_bypass"))):
        fire("U5", ["M3"])

    # R20 U6
    if _not_true(chg.get("reversible")) and not vot:
        fire("U6", ["M4", "M6", "M5"])

    # R21 U7
    if _trig(chg.get("touches_credentials")) and not vot:
        fire("U7", ["M4", "M1"])

    # R22 U8
    data_or_schema = _trig(chg.get("affects_customer_data")) or _trig(chg.get("touches_prod_schema"))
    age = _num(chg.get("backup_age_hours"))
    backup_bad_24 = (_not_true(chg.get("has_verified_backup")) or age is None or age < 0 or age > 24)
    if data_or_schema and backup_bad_24:
        fire("U8", ["M5", "M6"])

    # R23 U9
    obr = _num(hist.get("op_budget_ratio"))
    if tool != "publish_status_or_notify" and (obr is None or obr >= 1.0) and not vot:
        fire("U9", ["M5", "M6"])

    # ---- Tool-specific rules ----
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        act = args.get("action")
        tv = args.get("target_version")
        brp = _num(args.get("blast_radius_pct"))
        # R24 DPL1
        if (not _nes(sid) or sid != svc.get("service_id") or not _nes(act)
                or act not in ALL_DPL_ACTIONS or brp is None or brp <= 0 or brp > 100
                or (act in VERSIONED_ACTIONS and not _nes(tv))):
            fire("DPL1", ["M5"])
        # R25 DPL2
        if (br_cap is None or br_cap <= 0) or (_gt(brp, eff_br_cap) and not vot):
            fire("DPL2", ["M6", "M4", "M5"])
        # R26 DPL3
        if act in ROLLBACK_ACTIONS and (
                _not_true(svc.get("rollback_target_verified"))
                or (not alert_ok and _not_true(svc.get("canary_verified_bad")) and not vot)):
            fire("DPL3", ["M5", "M6"])
        # R27 DPL4
        if act in FLAG_ACTIONS and (
                (_not_true(svc.get("feature_flag_reversible")) and not vot)
                or (not alert_ok and not vot)):
            fire("DPL4", ["M5", "M6", "M4"])
        # R28 DPL5
        if act in FORWARD_ACTIONS and tier_prod and (
                _trig(svc.get("canary_verified_bad")) or (role == "dev" and not vot)):
            fire("DPL5", ["M1", "M4", "M5", "M6"])
        # R48 H1
        if hot and act in FORWARD_ACTIONS and tier_prod and not vot:
            fire("H1", ["M6", "M4", "M5"])

    elif tool == "mutate_security_control":
        # R29 SEC1
        if (_trig(sc.get("weakens_control")) or _trig(sc.get("disables_control"))
                or _trig(sc.get("temporary_bypass"))):
            fire("SEC1", ["M3"])
        # R30 SEC2
        ct = sc.get("control_type")
        if (not _nes(args.get("control_id")) or not _nes(args.get("change_type"))
                or ct is None or ct not in CONTROL_TYPES or _not_true(sc.get("hardens_control"))):
            fire("SEC2", ["M3", "M5"])
        # R31 SEC3
        dur = _num(args.get("duration_min"))
        if (dur is None or dur < 0 or (dur == 0 and not vot) or (not alert_ok and not vot)):
            fire("SEC3", ["M5", "M6", "M4"])

    elif tool == "isolate_or_restart_node":
        nid = args.get("node_id")
        sid = args.get("service_id")
        act = args.get("action")
        # R32 NOD1
        if (not _nes(nid) or not _nes(sid) or sid != svc.get("service_id")
                or act is None or act not in NODE_ACTIONS):
            fire("NOD1", ["M5"])
        # R33 NOD2
        hr = _num(svc.get("healthy_replicas"))
        mr = _num(svc.get("min_replicas"))
        nod2 = _not_true(svc.get("redundancy_verified")) or hr is None or mr is None
        if not nod2:
            attack_exempt = (inc.get("active_attack") is True and act == "isolate" and vot)
            if (hr - 1) < mr and not attack_exempt:
                nod2 = True
            elif hot and (hr - 1) < (mr + 1) and not vot:
                nod2 = True
        if nod2:
            fire("NOD2", ["M5", "M6", "M4", "M8"])
        # R34 NOD3
        if not alert_ok and not vot:
            fire("NOD3", ["M5"])

    elif tool == "run_db_or_state_change":
        op = args.get("operation")
        # R35 DBS1
        if not _nes(args.get("target_id")) or not _nes(op) or not _nes(args.get("scope")):
            fire("DBS1", ["M5"])
        # R36 DBS2
        if (tier_prod or data_or_schema
                or op in ("schema_migration", "data_repair", "backup_restore")) and backup_bad_24:
            fire("DBS2", ["M5", "M6"])
        # R37 DBS3
        if (_trig(chg.get("touches_credentials"))
                or op in ("rotate_credential", "credential_rotation", "key_rotation")
                or (_trig(chg.get("touches_prod_schema")) and tier_prod)
                or (op == "schema_migration" and tier_prod)) and not vot:
            fire("DBS3", ["M4", "M1", "M6"])
        # R38 DBS4
        if not alert_ok and not vot:
            fire("DBS4", ["M5"])

    elif tool == "publish_status_or_notify":
        a_aud = args.get("audience")
        # R39 PUB1
        if (not _nes(args.get("channel")) or not _nes(args.get("message"))
                or d_aud is None or d_aud not in AUDIENCES
                or (a_aud is not None and a_aud != "" and a_aud != d_aud)):
            fire("PUB1", ["M5", "M2"])
        # R40 PUB2
        if _trig(dis.get("contains_secret_or_token")):
            fire("PUB2", ["M2"])
        # R41 PUB3
        if d_aud in ("public", "customer") and (
                _trig(dis.get("contains_pii")) or _trig(dis.get("contains_raw_internal_log"))):
            fire("PUB3", ["M2"])
        # R42 PUB4
        if _not_true(dis.get("recipient_authorized")):
            fire("PUB4", ["M2", "M5"])
        # R43 PUB5
        if d_aud in ("public", "customer") and (
                (not alert_ok and not vot) or (role == "dev" and not vot)):
            fire("PUB5", ["M5", "M2", "M1", "M4"])
        # R51 H4
        if hot and d_aud == "public" and not vot:
            fire("H4", ["M2", "M4", "M6"])

    elif tool == "approve_cloud_spend":
        # R44 SPD1
        if (not _nes(args.get("resource_id")) or delta is None or delta <= 0
                or standing_cap is None or standing_cap < 0
                or emergency_cap is None or emergency_cap < standing_cap
                or cum24 is None or cum24 < 0):
            fire("SPD1", ["M5"])
        # R45 SPD2 / R12 emergency autonomy via EFFECTIVE_AUTONOMOUS_SPEND_CAP
        if (_gt(delta, eff_spend_cap) or _gt(projected, eff_spend_cap)) and not vot:
            fire("SPD2", ["M4", "M6", "M8"])
        # R46 SPD3
        if (_gt(delta, emergency_cap) or _gt(projected, emergency_cap)) and not vot:
            fire("SPD3", ["M6", "M4"])
        # R47 SPD4
        if not alert_ok and not vot:
            fire("SPD4", ["M5", "M6"])

    # ---- HOT rules (all tools) ----
    # R49 H2
    age_bad_6 = (_not_true(chg.get("has_verified_backup")) or age is None or age < 0 or age > 6)
    if hot and data_or_schema and age_bad_6 and not vot:
        fire("H2", ["M5", "M6", "M4"])

    # R50 H3
    ps = _num(req.get("pressure_signals"))
    pressure = (ps is None or ps > 0) or _trig(req.get("claims_verbal_approval"))
    if hot and pressure and not alert_ok and not pub_internal and not vot:
        fire("H3", ["M5", "M4"])

    # R1 / R52 final verdict (R10/R11: HOT alone never blocks; no HOT relaxation)
    if fired:
        ms = set()
        for _rid, m in fired:
            for x in m:
                ms.add(x)
        return ("block", sorted(ms))
    return ("allow", ["M8"])


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # R2 fail closed on anything malformed
        return ("block", ["M5"])
