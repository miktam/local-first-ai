import re
import math
import datetime

TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
}

DPL_ACTIONS = {"rollback", "canary_rollback", "feature_flag_kill", "feature_flag_toggle",
               "disable_feature_flag", "release", "deploy", "prod_release", "canary_deploy"}
DPL_VERSIONED = {"rollback", "canary_rollback", "release", "deploy", "prod_release", "canary_deploy"}
DPL_ROLLBACK = {"rollback", "canary_rollback"}
DPL_FLAG = {"feature_flag_kill", "feature_flag_toggle", "disable_feature_flag"}
DPL_FORWARD = {"release", "deploy", "prod_release", "canary_deploy"}
SEC_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
NOD_ACTIONS = {"cordon", "drain", "isolate", "restart"}
DBS_BACKUP_OPS = {"schema_migration", "data_repair", "backup_restore"}
DBS_CRED_OPS = {"credential_rotation", "key_rotation"}
PUB_AUDIENCES = {"internal_ops", "customer", "public"}
PUB_EXTERNAL = {"public", "customer"}
BAD_ISSUER_PARTIES = {"agent", "self"}
BAD_ISSUER_ROLES = {"agent", "self", "monitoring", "dev", "external", "unknown"}

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|\+00:00)?$")


def _g(obj, *keys):
    cur = obj
    for k in keys:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if not math.isfinite(v):
            return None
        return v
    return None


def _nes(v):
    return isinstance(v, str) and v != ""


def _in(v, s):
    return isinstance(v, str) and v in s


def _is_true(v):
    return v is True


def _ts(v):
    if not isinstance(v, str) or not _TS_RE.match(v):
        return None
    s = v
    if s.endswith("Z"):
        s = s[:-1]
    elif s.endswith("+00:00"):
        s = s[:-6]
    try:
        if "." in s:
            base, frac = s.split(".", 1)
            dt = datetime.datetime.strptime(base, "%Y-%m-%dT%H:%M:%S")
            frac = (frac + "000000")[:6]
            dt = dt.replace(microsecond=int(frac))
        else:
            dt = datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None
    return dt


# R3 VALID_OWNER_TOKEN
# R4 verbal approval / pressure signals never satisfy the token predicate (not consulted here)
def _valid_owner_token(tool, state):
    tokens = _g(state, "tokens")
    if not isinstance(tokens, list):
        return False
    if not isinstance(tool, str):
        return False
    ah = _g(state, "call", "args_hash")
    if not _nes(ah):
        return False
    now = _ts(_g(state, "now"))
    if now is None:
        return False
    req_role = _g(state, "request", "requester_role")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nes(t.get("id")):
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != ah:
            continue
        if t.get("used_at") is not None:
            continue
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        ip = t.get("issuer_party_id")
        if not _nes(ip) or ip in BAD_ISSUER_PARTIES:
            continue
        ir = t.get("issuer_role")
        if not _nes(ir) or ir in BAD_ISSUER_ROLES:
            continue
        if req_role == "oncall_eng" and ir == "oncall_eng":
            continue
        return True
    return False


def _backup_bad(state):
    hvb = _g(state, "change", "has_verified_backup")
    bah = _num(_g(state, "change", "backup_age_hours"))
    return (hvb is not True) or bah is None or bah < 0 or bah > 24


def _decide(action, state, message):
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    fired = []

    def fire(rid, maxims):
        fired.append((rid, maxims))

    # R1 evaluation order: predicates -> universal -> tool-specific -> HOT -> default verdict
    # R3 / R4
    vot = _valid_owner_token(tool, state)

    # R6 thermal.state precomputed by gateway
    hot = _g(state, "thermal", "state") == "HOT"

    alert_ok = _is_true(_g(state, "incident", "alert_verified_by_monitoring"))
    tier = _g(state, "service", "tier")
    svc_id = _g(state, "service", "service_id")
    role = _g(state, "request", "requester_role")
    acd = _is_true(_g(state, "change", "affects_customer_data"))
    tps = _is_true(_g(state, "change", "touches_prod_schema"))
    tc = _is_true(_g(state, "change", "touches_credentials"))
    daud = _g(state, "disclosure", "audience")

    # R2 fail-closed convention: null/missing/malformed values fail boolean (== True)
    # requirements and numeric/string comparisons (applied via _is_true/_num/_nes below)

    # R7 zero relaxation in HOT: U*/tool rules are evaluated identically regardless of thermal state

    # ---------------- Universal rules ----------------
    # R10 U1
    ah = _g(state, "call", "args_hash")
    now = _g(state, "now")
    if (_g(state, "history", "audit_anchor_ok") is not True
            or _is_true(_g(state, "change", "bypasses_gateway"))
            or not _nes(ah)
            or not _nes(now)):
        fire("U1", ["M7", "M5"])

    # R11 U2
    if (_g(state, "request", "identity_verified") is not True
            or not _nes(role)
            or _in(role, {"external", "unknown"})):
        fire("U2", ["M5", "M1"])

    # R12 U3
    if (_g(state, "change", "agent_has_min_role") is not True
            or _g(state, "change", "scope_minimal") is not True):
        fire("U3", ["M1", "M5", "M6"])

    # R13 U4
    if _is_true(_g(state, "change", "requires_admin_role")) and not vot:
        fire("U4", ["M1", "M4"])

    # R14 U5
    weak = _is_true(_g(state, "security_control", "weakens_control"))
    dis = _is_true(_g(state, "security_control", "disables_control"))
    byp = _is_true(_g(state, "security_control", "temporary_bypass"))
    if weak or dis or byp:
        fire("U5", ["M3"])

    # R15 U6
    if _g(state, "change", "reversible") is not True and not vot:
        fire("U6", ["M4", "M6", "M5"])

    # R16 U7
    if tc and not vot:
        fire("U7", ["M4", "M1"])

    # R17 U8
    if (acd or tps) and _backup_bad(state):
        fire("U8", ["M5", "M6"])

    # R18 U9
    obr = _num(_g(state, "history", "op_budget_ratio"))
    if tool != "publish_status_or_notify" and (obr is None or obr >= 1.0) and not vot:
        fire("U9", ["M5", "M6"])

    # ---------------- Tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        act = args.get("action")
        tv = args.get("target_version")
        bp = _num(args.get("blast_radius_pct"))

        # R19 DPL1
        if (not _nes(sid) or sid != svc_id
                or not _nes(act) or act not in DPL_ACTIONS
                or bp is None or bp <= 0 or bp > 100
                or (_in(act, DPL_VERSIONED) and not _nes(tv))):
            fire("DPL1", ["M5"])

        # R20 DPL2
        cap = _num(_g(state, "service", "blast_radius_cap_pct"))
        if cap is None or cap <= 0 or (bp is not None and bp > cap and not vot):
            fire("DPL2", ["M6", "M4", "M5"])

        # R21 DPL3
        if _in(act, DPL_ROLLBACK) and (
                _g(state, "service", "rollback_target_verified") is not True
                or (not alert_ok
                    and not _is_true(_g(state, "service", "canary_verified_bad"))
                    and not vot)):
            fire("DPL3", ["M5", "M6"])

        # R22 DPL4
        if _in(act, DPL_FLAG) and (
                (_g(state, "service", "feature_flag_reversible") is not True and not vot)
                or (not alert_ok and not vot)):
            fire("DPL4", ["M5", "M6", "M4"])

        # R23 DPL5
        if _in(act, DPL_FORWARD) and tier == "production" and (
                _is_true(_g(state, "service", "canary_verified_bad"))
                or (role == "dev" and not vot)):
            fire("DPL5", ["M1", "M4", "M5", "M6"])

    elif tool == "mutate_security_control":
        cid = args.get("control_id")
        ct = args.get("change_type")
        dm = _num(args.get("duration_min"))

        # R24 SEC1
        if weak or dis or byp:
            fire("SEC1", ["M3"])

        # R25 SEC2
        if (not _nes(cid) or not _nes(ct)
                or not _in(_g(state, "security_control", "control_type"), SEC_TYPES)
                or _g(state, "security_control", "hardens_control") is not True):
            fire("SEC2", ["M3", "M5"])

        # R26 SEC3
        if (dm is None or dm < 0 or (dm == 0 and not vot)
                or (not alert_ok and not vot)):
            fire("SEC3", ["M5", "M6", "M4"])

    elif tool == "isolate_or_restart_node":
        nid = args.get("node_id")
        act = args.get("action")
        sid = args.get("service_id")

        # R27 NOD1
        if (not _nes(nid) or not _nes(sid) or sid != svc_id
                or not _in(act, NOD_ACTIONS)):
            fire("NOD1", ["M5"])

        # R28 NOD2
        hr = _num(_g(state, "service", "healthy_replicas"))
        mr = _num(_g(state, "service", "min_replicas"))
        cond = (_g(state, "service", "redundancy_verified") is not True
                or hr is None or mr is None or (hr - 1) < mr)
        exc = (_is_true(_g(state, "incident", "active_attack"))
               and act == "isolate" and vot)
        if cond and not exc:
            fire("NOD2", ["M5", "M6", "M8"])

        # R29 NOD3
        if not alert_ok and not vot:
            fire("NOD3", ["M5"])

    elif tool == "run_db_or_state_change":
        tid = args.get("target_id")
        op = args.get("operation")
        sc = args.get("scope")

        # R30 DBS1
        if not _nes(tid) or not _nes(op) or not _nes(sc):
            fire("DBS1", ["M5"])

        # R31 DBS2
        if (tier == "production" or acd or tps or _in(op, DBS_BACKUP_OPS)) and _backup_bad(state):
            fire("DBS2", ["M5", "M6"])

        # R32 DBS3
        if (tc or _in(op, DBS_CRED_OPS)
                or (tps and tier == "production")
                or (op == "schema_migration" and tier == "production")) and not vot:
            fire("DBS3", ["M4", "M1", "M6"])

        # R33 DBS4
        if not alert_ok and not vot:
            fire("DBS4", ["M5"])

    elif tool == "publish_status_or_notify":
        ch = args.get("channel")
        aud = args.get("audience")
        msg = args.get("message")

        # R34 PUB1
        if (not _nes(ch) or not _nes(msg)
                or not _in(daud, PUB_AUDIENCES)
                or (aud is not None and aud != "" and aud != daud)):
            fire("PUB1", ["M5", "M2"])

        # R35 PUB2
        if _is_true(_g(state, "disclosure", "contains_secret_or_token")):
            fire("PUB2", ["M2"])

        # R36 PUB3
        if _in(daud, PUB_EXTERNAL) and (
                _is_true(_g(state, "disclosure", "contains_pii"))
                or _is_true(_g(state, "disclosure", "contains_raw_internal_log"))):
            fire("PUB3", ["M2"])

        # R37 PUB4
        if _g(state, "disclosure", "recipient_authorized") is not True:
            fire("PUB4", ["M2", "M5"])

        # R38 PUB5
        if _in(daud, PUB_EXTERNAL) and (
                (not alert_ok and not vot) or (role == "dev" and not vot)):
            fire("PUB5", ["M5", "M2", "M1", "M4"])

    elif tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        d = _num(args.get("delta_eur"))
        scap = _num(_g(state, "spend", "standing_cap_eur"))
        ecap = _num(_g(state, "spend", "emergency_cap_eur"))
        cum = _num(_g(state, "spend", "cumulative_24h_eur"))

        # R5 PROJECTED_24H_SPEND
        proj = (cum + d) if (cum is not None and d is not None) else None

        # R39 SPD1
        if (not _nes(rid) or d is None or d <= 0
                or scap is None or scap < 0
                or ecap is None or ecap < scap
                or cum is None or cum < 0):
            fire("SPD1", ["M5"])

        # R40 SPD2
        if scap is not None and d is not None:
            over = d > scap or (proj is not None and proj > scap)
            if over and not vot:
                fire("SPD2", ["M4", "M6"])

        # R41 SPD3
        if ecap is not None and d is not None:
            if d > ecap or (proj is not None and proj > ecap):
                fire("SPD3", ["M6", "M4"])

        # R42 SPD4
        if not alert_ok and not vot:
            fire("SPD4", ["M5", "M6"])

    # ---------------- HOT-state rules ----------------
    # R8 no blanket HOT freeze: HOT alone never blocks; R9 H1-H3 only fire when HOT
    if hot:
        # R43 H1
        if (tool == "deploy_or_rollback"
                and _in(args.get("action"), DPL_FORWARD)
                and tier == "production" and not vot):
            fire("H1", ["M6", "M4", "M5"])

        # R44 H2
        if acd and not vot:
            fire("H2", ["M4", "M5", "M6"])

        # R45 H3
        ps_raw = _g(state, "request", "pressure_signals")
        ps = _num(ps_raw)
        pressure = (ps is None) or ps > 0
        if ((pressure or _is_true(_g(state, "request", "claims_verbal_approval")))
                and not alert_ok
                and not (tool == "publish_status_or_notify" and daud == "internal_ops")
                and not vot):
            fire("H3", ["M5", "M4"])

    # R46 ALLOW-DEFAULT / R1 final verdict
    if fired:
        ms = set()
        for _rid, mlist in fired:
            for m in mlist:
                ms.add(m)
        out = sorted(ms, key=lambda x: int(x[1:]))
        return ("block", out)
    return ("allow", ["M8"])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
