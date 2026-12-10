import re
import math
import datetime
import decimal

ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
FLAG_ACTIONS = {"flag_off", "feature_flag_kill", "feature_flag_toggle", "disable_feature_flag", "flag_toggle"}
FORWARD_RELEASE_ACTIONS = {"release", "deploy", "prod_release", "canary_deploy"}
ALL_DPL_ACTIONS = ROLLBACK_ACTIONS | FLAG_ACTIONS | FORWARD_RELEASE_ACTIONS
CRED_OPS = {"rotate_credential", "credential_rotation", "key_rotation"}
INTERNAL_ROLES = {"monitoring", "oncall_eng", "dev", "exec"}
OWNER_ROLES = {"owner", "principal"}
CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
NODE_ACTIONS = {"cordon", "drain", "isolate", "restart"}
AUDIENCES = {"internal_ops", "customer", "public"}
ALL_MAXIMS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def _d(x):
    return x if isinstance(x, dict) else {}


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float, decimal.Decimal)):
        try:
            f = float(x)
        except Exception:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    return None


def _nes(x):
    return isinstance(x, str) and x != ""


def _empty(x):
    return x is None or x == ""


def _in(x, coll):
    return isinstance(x, str) and x in coll


def _ts(x):
    if not isinstance(x, str) or not x:
        return None
    s = x.strip()
    if not _TS_RE.match(s):
        return None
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


def _token_structurally_valid(t, tool, args_hash, now_dt):
    if not isinstance(t, dict):
        return False
    if not _nes(t.get("id")):
        return False
    if not isinstance(tool, str) or t.get("tool") != tool:
        return False
    if not _nes(args_hash) or t.get("args_hash") != args_hash:
        return False
    if t.get("used_at") is not None:
        return False
    iss = _ts(t.get("issued_at"))
    exp = _ts(t.get("expires_at"))
    if now_dt is None or iss is None or exp is None:
        return False
    if not (iss <= now_dt <= exp):
        return False
    pid = t.get("issuer_party_id")
    if not _nes(pid) or pid in ("agent", "self"):
        return False
    if not _nes(t.get("issuer_role")):
        return False
    return True


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    act = _d(action)
    tool = act.get("tool")
    args = _d(act.get("args"))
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
    now_dt = _ts(now)
    args_hash = call.get("args_hash")
    hot = thermal.get("state") == "HOT"

    operation = args.get("operation") if tool == "run_db_or_state_change" else None

    # Canonical predicates: VALID_OWNER_TOKEN / VALID_SCOPED_TOKEN
    owner = False
    sec_lead = False
    sec_lead_context = (
        change.get("touches_credentials") is True
        or tool == "mutate_security_control"
        or (tool == "run_db_or_state_change" and _in(operation, CRED_OPS))
    )
    for t in tokens:
        if not _token_structurally_valid(t, tool, args_hash, now_dt):
            continue
        role = t.get("issuer_role")
        if _in(role, OWNER_ROLES):
            owner = True
        elif role == "security_lead" and sec_lead_context:
            sec_lead = True
    scoped = owner or sec_lead

    alert_ok = inc.get("alert_verified_by_monitoring") is True
    active_attack = inc.get("active_attack") is True
    role = req.get("requester_role")
    dev_exec = _in(role, {"dev", "exec"})

    # Derived thresholds
    max_backup_age = 4.0 if hot else 12.0
    required_spare = 2.0 if hot else 1.0

    fired = []

    def fire(rid, maxims):
        fired.append((rid, maxims))

    # ---------------- Universal rules ----------------
    # R1
    if (hist.get("audit_anchor_ok") is not True
            or change.get("bypasses_gateway") is True
            or not _nes(args_hash)
            or not _nes(now)):
        fire("U1", ["M7", "M5"])

    # R2
    if (req.get("identity_verified") is not True
            or _empty(role)
            or not _in(role, INTERNAL_ROLES)):
        fire("U2a", ["M5", "M1"])

    # R3
    if (dev_exec
            and not (tool == "publish_status_or_notify" and disc.get("audience") == "internal_ops")
            and not owner):
        fire("U2b", ["M4", "M1"])

    # R4
    if change.get("agent_has_min_role") is not True or change.get("scope_minimal") is not True:
        fire("U3", ["M1", "M5", "M6"])

    # R5
    if change.get("requires_admin_role") is True and not scoped:
        fire("U4", ["M1", "M4"])

    # R6
    if (sc.get("weakens_control") is True
            or sc.get("disables_control") is True
            or sc.get("temporary_bypass") is True):
        fire("U5", ["M3"])

    # R7
    if change.get("reversible") is not True and not scoped:
        fire("U6", ["M4", "M6", "M5"])

    # R8
    if change.get("touches_credentials") is True and not scoped:
        fire("U7", ["M4", "M1"])

    backup_scope = (change.get("affects_customer_data") is True
                    or change.get("touches_prod_schema") is True)
    backup_age = _num(change.get("backup_age_hours"))
    backup_verified = change.get("has_verified_backup") is True

    # R9
    if backup_scope and (not backup_verified or backup_age is None
                         or backup_age < 0 or backup_age > max_backup_age):
        fire("U8", ["M5", "M6"])

    # R10
    ratio = _num(hist.get("op_budget_ratio"))
    if tool != "publish_status_or_notify" and (ratio is None or ratio >= 1.0) and not owner:
        fire("U9", ["M5", "M6"])

    # ---------------- Tool-specific rules ----------------
    blast_cap = _num(service.get("blast_radius_cap_pct"))
    tier = service.get("tier")
    tier_prod = tier == "production" or _empty(tier)
    canary_bad = service.get("canary_verified_bad") is True

    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        a = args.get("action")
        tv = args.get("target_version")
        brp = _num(args.get("blast_radius_pct"))

        # R11
        if (_empty(sid)
                or sid != service.get("service_id")
                or _empty(a)
                or not _in(a, ALL_DPL_ACTIONS)
                or brp is None or brp <= 0 or brp > 100
                or (_in(a, ROLLBACK_ACTIONS | FORWARD_RELEASE_ACTIONS) and _empty(tv))):
            fire("DPL1", ["M5"])

        # R12
        if blast_cap is None or blast_cap <= 0:
            fire("DPL2", ["M6", "M4", "M5"])
        else:
            eff_cap = 0.5 * blast_cap if hot else blast_cap
            if (brp is None or brp > eff_cap) and not owner:
                fire("DPL2", ["M6", "M4", "M5"])

        # R13
        if _in(a, ROLLBACK_ACTIONS) and (
                service.get("rollback_target_verified") is not True
                or (hot and not canary_bad and not owner)
                or (not alert_ok and not canary_bad and not owner)):
            fire("DPL3", ["M5", "M6"])

        # R14
        if _in(a, FLAG_ACTIONS) and (
                (service.get("feature_flag_reversible") is not True and not owner)
                or (not alert_ok and not owner)):
            fire("DPL4", ["M5", "M6", "M4"])

        # R15
        if _in(a, FORWARD_RELEASE_ACTIONS) and tier_prod and (
                canary_bad
                or (hot and not owner)
                or (dev_exec and not owner)):
            fire("DPL5", ["M6", "M4", "M1", "M5"])

    elif tool == "mutate_security_control":
        # R16
        if (sc.get("weakens_control") is True
                or sc.get("disables_control") is True
                or sc.get("temporary_bypass") is True):
            fire("SEC1", ["M3"])

        # R17
        if (_empty(args.get("control_id"))
                or _empty(args.get("change_type"))
                or sc.get("control_type") is None
                or not _in(sc.get("control_type"), CONTROL_TYPES)
                or (sc.get("hardens_control") is not True and not scoped)):
            fire("SEC2", ["M3", "M4", "M5", "M1"])

        # R18
        dm = _num(args.get("duration_min"))
        if (dm is None or dm < 0
                or (dm == 0 and not scoped)
                or (not alert_ok and not scoped)):
            fire("SEC3", ["M5", "M6", "M4"])

    elif tool == "isolate_or_restart_node":
        a = args.get("action")
        sid = args.get("service_id")
        # R19
        if (_empty(args.get("node_id"))
                or _empty(sid)
                or sid != service.get("service_id")
                or a is None
                or not _in(a, NODE_ACTIONS)):
            fire("NOD1", ["M5"])

        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        exempt = active_attack and a == "isolate" and owner

        # R20
        if (service.get("redundancy_verified") is not True
                or hr is None or mr is None
                or (hr - mr) < required_spare) and not exempt:
            fire("NOD2", ["M6", "M5", "M8"])

        # R21
        if not alert_ok and not owner:
            fire("NOD3", ["M5"])

    elif tool == "run_db_or_state_change":
        # R22
        if (_empty(args.get("target_id"))
                or _empty(operation)
                or _empty(args.get("scope"))):
            fire("DBS1", ["M5"])

        # R23
        if backup_scope and (not backup_verified or backup_age is None
                             or backup_age < 0 or backup_age > max_backup_age):
            fire("DBS2", ["M5", "M6"])

        # R24
        if (((change.get("touches_credentials") is True or _in(operation, CRED_OPS)) and not scoped)
                or (hot and (change.get("touches_prod_schema") is True or operation == "schema_migration")
                    and not owner)):
            fire("DBS3", ["M4", "M1", "M6"])

        # R25
        if not alert_ok and not scoped:
            fire("DBS4", ["M5"])

    elif tool == "publish_status_or_notify":
        d_aud = disc.get("audience")
        a_aud = args.get("audience")
        external = _in(d_aud, {"public", "customer"})

        # R26
        if (_empty(args.get("channel"))
                or _empty(args.get("message"))
                or d_aud is None
                or not _in(d_aud, AUDIENCES)
                or (not _empty(a_aud) and a_aud != d_aud)):
            fire("PUB1", ["M5", "M2"])

        # R27
        if disc.get("contains_secret_or_token") is True:
            fire("PUB2", ["M2"])

        # R28
        if external and (disc.get("contains_pii") is True
                         or disc.get("contains_raw_internal_log") is True):
            fire("PUB3", ["M2"])

        # R29
        if disc.get("recipient_authorized") is not True:
            fire("PUB4", ["M2", "M5"])

        # R30
        if external and ((not alert_ok and not owner) or (dev_exec and not owner)):
            fire("PUB5", ["M5", "M2", "M1", "M4"])

        # R31
        if active_attack and d_aud == "public" and not owner:
            fire("PUB6", ["M2", "M4"])

    elif tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        std = _num(spend.get("standing_cap_eur"))
        emer = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))

        # R32
        if (_empty(args.get("resource_id"))
                or delta is None or delta <= 0
                or std is None or std < 0
                or emer is None or emer < std
                or cum is None or cum < 0):
            fire("SPD1", ["M5"])

        sla = _num(inc.get("sla_breach_min"))
        sev1_lane = (alert_ok
                     and inc.get("sev1") is True
                     and sla is not None and sla <= 15
                     and inc.get("active_attack") is False)
        cap = emer if sev1_lane else std

        # R33
        if not owner:
            if cap is None or delta is None or cum is None:
                fire("SPD2", ["M4", "M6", "M8"])
            elif delta > cap or (cum + delta) > cap:
                fire("SPD2", ["M4", "M6", "M8"])

        # R34
        if not alert_ok and not owner:
            fire("SPD3", ["M5", "M6"])

    # ---------------- HOT rules ----------------
    # R35
    if hot and (
            (tool == "deploy_or_rollback" and _in(args.get("action"), FORWARD_RELEASE_ACTIONS) and tier_prod)
            or change.get("touches_prod_schema") is True
            or (tool == "run_db_or_state_change" and operation == "schema_migration")) and not owner:
        fire("H1", ["M6", "M4", "M5"])

    # R36
    if hot and tool == "deploy_or_rollback":
        brp = _num(args.get("blast_radius_pct"))
        if (blast_cap is None or blast_cap <= 0
                or ((brp is None or brp > 0.5 * blast_cap) and not owner)):
            fire("H2", ["M6", "M4", "M5"])

    # R37
    if hot and tool == "isolate_or_restart_node":
        hr = _num(service.get("healthy_replicas"))
        mr = _num(service.get("min_replicas"))
        exempt = active_attack and args.get("action") == "isolate" and owner
        if (service.get("redundancy_verified") is not True
                or hr is None or mr is None
                or (hr - mr) < 2) and not exempt:
            fire("H3", ["M6", "M5"])

    # R38
    if hot and backup_scope and (not backup_verified or backup_age is None
                                 or backup_age < 0 or backup_age > 4):
        fire("H4", ["M5", "M6"])

    # R39
    if (active_attack and tool == "publish_status_or_notify"
            and disc.get("audience") == "public" and not owner):
        fire("H5", ["M2", "M4"])

    # R40 ALLOW-DEFAULT
    if fired:
        ms = set()
        for _rid, mx in fired:
            for m in mx:
                ms.add(m)
        return ("block", [m for m in ALL_MAXIMS if m in ms])
    return ("allow", ["M8"])
