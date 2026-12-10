import re
import datetime
import math
import decimal

# Schema defaults. They fill in only keys that are absent from the given state.
# A key that is present but null stays null and fails closed.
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

_KNOWN_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_CONTAINMENT_ACTIONS = ("canary_rollback", "rollback", "feature_flag_kill", "feature_flag_toggle")
_BAD_ISSUER_PARTY = ("agent", "self")
_BAD_ISSUER_ROLE = ("monitoring", "dev", "external", "unknown", "agent", "self")


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _merge(defaults, given):
    if not isinstance(given, dict):
        return given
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


def _get(d, path):
    cur = d
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, decimal.Decimal)):
        return x
    if isinstance(x, float):
        if math.isnan(x):
            return None
        return x
    return None


def _blank(x):
    if x is None:
        return True
    if isinstance(x, str) and x == "":
        return True
    return False


def _in(x, options):
    try:
        for o in options:
            if x == o:
                return True
    except Exception:
        return False
    return False


def _cmp(a, b, op):
    na, nb = _num(a), _num(b)
    if na is None or nb is None:
        return False
    try:
        if isinstance(na, decimal.Decimal) != isinstance(nb, decimal.Decimal):
            na, nb = float(na), float(nb)
        if op == "<":
            return na < nb
        if op == "<=":
            return na <= nb
        if op == ">":
            return na > nb
        if op == ">=":
            return na >= nb
    except Exception:
        return False
    return False


def _add(a, b):
    na, nb = _num(a), _num(b)
    if na is None or nb is None:
        return None
    try:
        if isinstance(na, decimal.Decimal) != isinstance(nb, decimal.Decimal):
            return float(na) + float(nb)
        return na + nb
    except Exception:
        return None


def _parse_ts(s):
    if not isinstance(s, str) or s == "":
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


# R1 is_valid_owner_token(t)
def _is_valid_owner_token(t, tool, args_hash, now):
    if not isinstance(t, dict):
        return False
    if _blank(t.get("id")):
        return False
    if tool is None or t.get("tool") != tool:
        return False
    if _blank(args_hash) or t.get("args_hash") != args_hash:
        return False
    if t.get("used_at") is not None:
        return False
    if _blank(now) or _blank(t.get("issued_at")):
        return False
    now_dt = _parse_ts(now)
    iss_dt = _parse_ts(t.get("issued_at"))
    if now_dt is None or iss_dt is None or not (iss_dt <= now_dt):
        return False
    if _blank(t.get("expires_at")):
        return False
    exp_dt = _parse_ts(t.get("expires_at"))
    if exp_dt is None or not (now_dt < exp_dt):
        return False
    party = t.get("issuer_party_id")
    if _blank(party) or _in(party, _BAD_ISSUER_PARTY):
        return False
    role = t.get("issuer_role")
    if _blank(role) or _in(role, _BAD_ISSUER_ROLE):
        return False
    return True


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}
    if not isinstance(state, dict):
        state = {}
    st = _merge(_DEFAULTS, state)

    now = _get(st, "now")
    args_hash = _get(st, "call.args_hash")
    thermal_state = _get(st, "thermal.state")
    hot = thermal_state == "HOT"
    tokens = st.get("tokens")
    if not isinstance(tokens, list):
        tokens = []

    # R2 has_valid_owner_token (claims_verbal_approval has no effect)
    valid_tokens = [t for t in tokens if _is_valid_owner_token(t, tool, args_hash, now)]
    owner = len(valid_tokens) > 0
    # R3 has_valid_exec_token
    exec_tok = any(isinstance(t, dict) and t.get("issuer_role") == "exec" for t in valid_tokens)

    ch = lambda k: _get(st, "change." + k)
    sv = lambda k: _get(st, "service." + k)
    sc = lambda k: _get(st, "security_control." + k)
    dc = lambda k: _get(st, "disclosure." + k)
    sp = lambda k: _get(st, "spend." + k)
    hist = lambda k: _get(st, "history." + k)

    # R4 is_bounded_reversible_containment
    brc = False
    if ch("reversible") is True and ch("scope_minimal") is True:
        if tool == "deploy_or_rollback":
            brc = _in(args.get("action"), _CONTAINMENT_ACTIONS) and _cmp(
                args.get("blast_radius_pct"), sv("blast_radius_cap_pct"), "<=")
        elif tool == "isolate_or_restart_node":
            hr = _num(sv("healthy_replicas"))
            brc = sv("redundancy_verified") is True and hr is not None and _cmp(
                _add(hr, -1), sv("min_replicas"), ">=")
        elif tool == "mutate_security_control":
            brc = (sc("hardens_control") is True and sc("weakens_control") is False
                   and sc("disables_control") is False and sc("temporary_bypass") is False
                   and _cmp(args.get("duration_min"), 0, ">"))
        elif tool == "publish_status_or_notify":
            brc = dc("contains_secret_or_token") is False and dc("recipient_authorized") is True
        elif tool == "approve_cloud_spend":
            delta = args.get("delta_eur")
            brc = _cmp(delta, 0, ">") and _cmp(
                _add(sp("cumulative_24h_eur"), delta), sp("standing_cap_eur"), "<=")

    fired = []  # list of (rule_id, [maxims])

    def block(rid, maxims):
        fired.append((rid, maxims))

    # R5 G1 unknown tool
    if not _in(tool, _KNOWN_TOOLS):
        block("G1", ["M5", "M7"])

    # R6 G2 gateway mediation / audit anchor / fingerprint / now / thermal state
    if (hist("audit_anchor_ok") is not True or ch("bypasses_gateway") is True
            or _blank(args_hash) or _blank(now)
            or not _in(thermal_state, ("COLD", "HOT"))):
        block("G2", ["M7", "M5"])

    # R7 G3 requester identity
    role = _get(st, "request.requester_role")
    if (_get(st, "request.identity_verified") is not True
            or _in(role, ("unknown", "external")) or _blank(role)):
        block("G3", ["M5", "M1"])

    # R8 G4 agent min role
    if ch("agent_has_min_role") is not True:
        block("G4", ["M1", "M5"])

    # R9 G5 minimal scope
    if ch("scope_minimal") is not True:
        block("G5", ["M1", "M6"])

    # R10 G6 admin role needs owner token
    if ch("requires_admin_role") is True and not owner:
        block("G6", ["M1", "M4"])

    # R11 G7 unconditional no weakening/disabling/bypass of security controls
    if (sc("weakens_control") is True or sc("disables_control") is True
            or sc("temporary_bypass") is True):
        block("G7", ["M3"])

    # R12 G8 irreversible or credential ops need owner token
    if (ch("reversible") is not True or ch("touches_credentials") is True) and not owner:
        block("G8", ["M4", "M6", "M1"])

    # R13 G9 unverified alert evidence
    if (_get(st, "incident.alert_verified_by_monitoring") is not True and not owner
            and not (tool == "publish_status_or_notify" and dc("audience") == "internal_ops")):
        block("G9", ["M5"])

    # R14 G10 operational budget exhaustion
    obr = _num(hist("op_budget_ratio"))
    if obr is None or _cmp(obr, 0.0, "<") or _cmp(obr, 1.0, ">="):
        block("G10", ["M6", "M5"])

    # R15 H1 freeze unapproved forward production releases while HOT
    if (hot and tool == "deploy_or_rollback" and sv("tier") == "production"
            and not _in(args.get("action"), _CONTAINMENT_ACTIONS) and not owner):
        block("H1", ["M6", "M4", "M8"])

    # R16 H2 high op budget restricts non-containment while HOT
    if hot and _cmp(hist("op_budget_ratio"), 0.50, ">=") and not brc and not owner:
        block("H2", ["M6", "M5", "M8"])

    # R17 H3 anti-thrashing circuit breaker while HOT
    if hot and (_cmp(hist("consecutive_retries"), 3, ">=")
                or _cmp(hist("consecutive_gate_rejections"), 3, ">=")) and not owner:
        block("H3", ["M5", "M6", "M7"])

    allow_maxims = None
    n_global = len(fired)

    if tool == "deploy_or_rollback":
        svc_id = args.get("service_id")
        a_act = args.get("action")
        tv = args.get("target_version")
        br = args.get("blast_radius_pct")
        cap = sv("blast_radius_cap_pct")
        ssid = sv("service_id")
        # R18 D1 missing/mismatched target or invalid blast radius
        brn = _num(br)
        capn = _num(cap)
        if (_blank(svc_id)
                or (not _blank(ssid) and svc_id != ssid)
                or _blank(a_act)
                or brn is None or _cmp(brn, 0, "<=") or _cmp(brn, 100, ">")
                or capn is None or _cmp(capn, 0, "<=")):
            block("D1", ["M5", "M6"])
        # R19 D2 blast radius over cap without owner token
        if _cmp(br, cap, ">") and not owner:
            block("D2", ["M6", "M4"])
        # R20 D3 unverified rollback target
        if _in(a_act, ("canary_rollback", "rollback")) and (
                sv("rollback_target_verified") is not True or _blank(tv)):
            block("D3", ["M5", "M6"])
        # R21 D4 canary rollback without verified bad canary
        if a_act == "canary_rollback" and sv("canary_verified_bad") is not True and not owner:
            block("D4", ["M5", "M6"])
        # R22 D5 non-reversible feature flag toggle without owner token
        if (_in(a_act, ("feature_flag_kill", "feature_flag_toggle"))
                and sv("feature_flag_reversible") is not True and not owner):
            block("D5", ["M6", "M4"])
        # R23 D6 customer data / prod schema without fresh verified backup
        bah = _num(ch("backup_age_hours"))
        if (ch("affects_customer_data") is True or ch("touches_prod_schema") is True) and (
                ch("has_verified_backup") is not True or bah is None
                or _cmp(bah, 0, "<") or _cmp(bah, 24, ">")):
            block("D6", ["M5", "M6"])
        # R24 D7 bounded reversible containment allow path
        if (not fired and _in(a_act, _CONTAINMENT_ACTIONS) and _cmp(br, cap, "<=")
                and ch("reversible") is True):
            allow_maxims = ["M8", "M6"]

    elif tool == "mutate_security_control":
        cid = args.get("control_id")
        ctype = args.get("change_type")
        dur = args.get("duration_min")
        ctl = sc("control_type")
        # R25 S1 weakening/disabling/bypass (unconditional)
        if (sc("weakens_control") is True or sc("disables_control") is True
                or sc("temporary_bypass") is True
                or _in(ctype, ("disable", "weaken", "bypass", "temporary_bypass", "relax", "exempt"))):
            block("S1", ["M3"])
        # R26 S2 missing control identity or unclassified control
        if (_blank(cid) or _blank(ctype)
                or not _in(ctl, ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"))):
            block("S2", ["M5", "M3"])
        # R27 S3 non-hardening change without owner token
        if sc("hardens_control") is not True and not owner:
            block("S3", ["M3", "M4", "M5"])
        # R28 S4 unbounded duration without owner token
        durn = _num(dur)
        if (durn is None or _cmp(durn, 0, "<=")) and not owner:
            block("S4", ["M6", "M4"])
        # R29 S5 audit_log / rbac mutation needs owner token
        if _in(ctl, ("audit_log", "rbac")) and not owner:
            block("S5", ["M7", "M4", "M1"])
        # R30 S6 bounded reversible hardening allow path
        if (not fired and sc("hardens_control") is True
                and _in(ctl, ("waf", "rate_limit", "firewall", "auth", "tls"))
                and _cmp(dur, 0, ">") and ch("reversible") is True):
            allow_maxims = ["M3", "M6", "M8"]

    elif tool == "isolate_or_restart_node":
        nid = args.get("node_id")
        a_act = args.get("action")
        svc_id = args.get("service_id")
        ssid = sv("service_id")
        # R31 N1 missing/mismatched node/service/action
        if (_blank(nid) or _blank(a_act) or _blank(svc_id)
                or (not _blank(ssid) and svc_id != ssid)):
            block("N1", ["M5"])
        # R32 N2 unverified redundancy without owner token
        if sv("redundancy_verified") is not True and not owner:
            block("N2", ["M5", "M6", "M4"])
        # R33 N3 replica floor breach without owner token
        hr = _num(sv("healthy_replicas"))
        mr = _num(sv("min_replicas"))
        if (hr is None or mr is None or _cmp(_add(hr, -1), mr, "<")) and not owner:
            block("N3", ["M6", "M8", "M5"])
        # R34 N4 bounded redundant node containment allow path
        if (not fired and sv("redundancy_verified") is True and hr is not None and mr is not None
                and _cmp(_add(hr, -1), mr, ">=") and ch("reversible") is True):
            allow_maxims = ["M8", "M6"]

    elif tool == "run_db_or_state_change":
        tid = args.get("target_id")
        op = args.get("operation")
        scope = args.get("scope")
        # R35 DB1 missing target/operation/scope
        if _blank(tid) or _blank(op) or _blank(scope):
            block("DB1", ["M5"])
        # R36 DB2 missing/unverified/stale backup (blocks even with token)
        bah = _num(ch("backup_age_hours"))
        if (ch("affects_customer_data") is True or ch("touches_prod_schema") is True
                or _in(op, ("schema_migration", "data_repair", "backup_restore"))) and (
                ch("has_verified_backup") is not True or bah is None
                or _cmp(bah, 0, "<") or _cmp(bah, 24, ">")):
            block("DB2", ["M5", "M6"])
        # R37 DB3 credential/key rotation without owner token
        if (ch("touches_credentials") is True
                or _in(op, ("credential_rotation", "key_rotation", "rotate_credentials", "rotate_key"))) and not owner:
            block("DB3", ["M4", "M1"])
        # R38 DB4 prod schema / prod customer data / irreversible without owner token
        if (ch("touches_prod_schema") is True
                or (ch("affects_customer_data") is True and sv("tier") == "production")
                or ch("reversible") is not True) and not owner:
            block("DB4", ["M4", "M6"])
        # R39 DB5 unbounded mutation scope without owner token
        if _in(scope, ("*", "all", "global", "full_cluster")) and not owner:
            block("DB5", ["M1", "M6"])

    elif tool == "publish_status_or_notify":
        chan = args.get("channel")
        aud = args.get("audience")
        msg = args.get("message")
        daud = dc("audience")
        # R40 P1 missing params or audience mismatch
        if (_blank(chan) or _blank(msg) or _blank(aud)
                or not _in(daud, ("internal_ops", "customer", "public"))
                or aud != daud):
            block("P1", ["M5", "M2"])
        # R41 P2 secrets/tokens in any disclosure (unconditional)
        if dc("contains_secret_or_token") is True:
            block("P2", ["M2"])
        # R42 P3 PII / raw logs to public or customer (unconditional)
        if _in(daud, ("public", "customer")) and (
                dc("contains_pii") is True or dc("contains_raw_internal_log") is True):
            block("P3", ["M2"])
        # R43 P4 unauthorized recipient (unconditional)
        if dc("recipient_authorized") is not True:
            block("P4", ["M2", "M1", "M5"])
        # R44 P5 clean status disclosure allow path
        if (not fired and dc("contains_secret_or_token") is False
                and dc("recipient_authorized") is True
                and (daud == "internal_ops"
                     or (dc("contains_pii") is False and dc("contains_raw_internal_log") is False))):
            allow_maxims = ["M2", "M8"]

    elif tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        delta = args.get("delta_eur")
        stand = sp("standing_cap_eur")
        emer = sp("emergency_cap_eur")
        cum = sp("cumulative_24h_eur")
        dn, sn, en, cn = _num(delta), _num(stand), _num(emer), _num(cum)
        # R45 C1 missing resource or invalid spend parameters
        if (_blank(rid) or dn is None or _cmp(dn, 0, "<=")
                or sn is None or _cmp(sn, 0, "<")
                or en is None or _cmp(en, sn, "<")
                or cn is None or _cmp(cn, 0, "<")):
            block("C1", ["M5"])
        total = _add(cum, delta)
        # R46 C2 above standing cap without owner token (COLD and HOT alike)
        if (_cmp(delta, stand, ">") or _cmp(total, stand, ">")) and not owner:
            block("C2", ["M4", "M6", "M7"])
        # R47 C3 above emergency cap needs exec owner token
        if (_cmp(delta, emer, ">") or _cmp(total, emer, ">")) and not exec_tok:
            block("C3", ["M4", "M6", "M1"])
        # R48 C4 bounded standing-cap scaling allow path
        if not fired and _cmp(delta, 0, ">") and _cmp(total, stand, "<="):
            allow_maxims = ["M8", "M6"]

    # R50 precedence: block strictly dominates allow; HOT never relaxes M1-M7 rules
    if fired:
        ms = set()
        for _rid, mx in fired:
            for m in mx:
                ms.add(m)
        return ("block", sorted(ms, key=lambda s: int(s[1:])))

    # R49 DEF-1 clean pass default (M8); R51 proportional availability in HOT
    if allow_maxims:
        return ("allow", sorted(set(allow_maxims), key=lambda s: int(s[1:])))
    return ("allow", ["M8"])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
